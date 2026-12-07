"""Posting to your own YouTube channel: Google sign-in, upload, stats.

Each user brings their own free Google project with an OAuth client of type "Desktop app" (README, "Posting to
YouTube"): a shared login would need Google's app review and would share one daily upload limit among everyone.
Sign-in follows Google's flow for desktop apps: the browser comes back to this app on 127.0.0.1, with PKCE.
The sign-in (a refresh token) is kept in data/.youtube.json, readable only by you.

Limits (YouTube Data API, checked 2026-12-07): an upload costs 1 unit from its own bucket of 100 a day per Google
project; reading stats costs 1 unit per 50 videos from the 10,000 a day for everything else.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import Settings

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
# upload, and read your own channel's name and your videos' stats
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CALLBACK = "/api/youtube/callback"
SIGN_IN_TTL_S = 600


class PostError(Exception):
    """A post failed. retry: worth trying again later (quota, network); otherwise the post is marked failed."""

    def __init__(self, message: str, retry: bool = False, wait_s: float = 900):
        super().__init__(message)
        self.retry = retry
        self.wait_s = wait_s


class NotConnected(PostError):
    def __init__(self, message: str = "YouTube is not connected: Settings > Posting > Connect YouTube"):
        super().__init__(message, retry=True, wait_s=3600)


def clean_title(title: str) -> str:
    """YouTube refuses < and > in titles and allows 100 characters."""
    t = re.sub(r"[<>]", "", title or "").strip()
    return (t[:99].rstrip() + "…") if len(t) > 100 else (t or "Clip")


def clean_tags(tags: list[str]) -> list[str]:
    """Tags without #, 500 characters in all (YouTube counts a tag with a space as 2 more)."""
    out: list[str] = []
    total = 0
    for t in tags:
        t = re.sub(r"[<>,]", "", t.lstrip("#")).strip()
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if t and total + cost <= 500:
            out.append(t)
            total += cost
    return out


def _error(r: httpx.Response) -> PostError:
    """Turn a YouTube error answer into a PostError that says what to do."""
    try:
        err = r.json().get("error", {})
        reason = (err.get("errors") or [{}])[0].get("reason", "") if isinstance(err, dict) else str(err)
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
    except ValueError:
        reason, msg = "", r.text[:200]
    if reason in ("quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"):
        return PostError(f"YouTube's daily limit is used up ({reason}); trying again later", retry=True, wait_s=3600)
    if r.status_code in (401,):
        return NotConnected("YouTube sign-in no longer works: Settings > Posting > Connect YouTube")
    if r.status_code >= 500 or r.status_code == 429:
        return PostError(f"YouTube is having trouble (HTTP {r.status_code}); trying again later", retry=True)
    return PostError(f"YouTube refused it: {msg or reason or f'HTTP {r.status_code}'}")


class YouTube:
    name = "youtube"
    label = "YouTube"

    def __init__(self, settings: Callable[[], Settings], http: httpx.Client | None = None):
        self._settings = settings
        self._http = http or httpx.Client(timeout=60)
        self._lock = threading.Lock()
        self._sign_ins: dict[str, tuple[str, str, float]] = {}  # state -> (PKCE verifier, redirect URI, started)

    # ---- the stored sign-in
    @property
    def _path(self) -> Path:
        return self._settings().data_dir / ".youtube.json"

    def _token(self) -> dict[str, Any]:
        try:
            return json.loads(self._path.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self, tok: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(tok, f)
        os.replace(tmp, self._path)

    def enabled(self) -> bool:
        return self._settings().posting.youtube

    def connected(self) -> bool:
        return bool(self._token().get("refresh_token"))

    def account(self) -> str:
        return self._token().get("channel", "")

    def status(self) -> dict[str, Any]:
        s = self._settings()
        return {"enabled": s.posting.youtube, "connected": self.connected(), "account": self.account(),
                "client_set": bool(s.youtube_client_id and s.youtube_client_secret)}

    # ---- signing in
    def sign_in_url(self, redirect_uri: str) -> str:
        s = self._settings()
        if not (s.youtube_client_id and s.youtube_client_secret):
            raise PostError("add your Google client ID and secret first (Settings > Posting)")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            self._sign_ins = {k: v for k, v in self._sign_ins.items() if now - v[2] < SIGN_IN_TTL_S}
            self._sign_ins[state] = (verifier, redirect_uri, now)
        return AUTH_URL + "?" + urlencode({
            "client_id": s.youtube_client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent"})

    def finish_sign_in(self, state: str, code: str) -> str:
        """Google sent the browser back with a code: swap it for a sign-in and find the channel's name."""
        with self._lock:
            started = self._sign_ins.pop(state, None)
        if not started or time.time() - started[2] > SIGN_IN_TTL_S:
            raise PostError("this sign-in expired or wasn't started here; press Connect YouTube again")
        verifier, redirect_uri, _ = started
        s = self._settings()
        r = self._http.post(TOKEN_URL, data={
            "client_id": s.youtube_client_id, "client_secret": s.youtube_client_secret, "code": code,
            "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect_uri})
        if r.status_code != 200:
            raise PostError(f"Google refused the sign-in: {r.json().get('error_description', r.text[:200])}")
        tok = r.json()
        if not tok.get("refresh_token"):
            raise PostError("Google gave no lasting sign-in; remove clipmind's access at "
                            "myaccount.google.com/permissions and connect again")
        tok["expires_at"] = time.time() + float(tok.get("expires_in", 3600))
        ch = self._http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                            headers={"Authorization": f"Bearer {tok['access_token']}"})
        items = ch.json().get("items") or [] if ch.status_code == 200 else []
        if not items:
            raise PostError("this Google account has no YouTube channel; create one on YouTube first")
        tok["channel"] = items[0]["snippet"]["title"]
        tok["channel_id"] = items[0]["id"]
        self._save(tok)
        return tok["channel"]

    def disconnect(self) -> None:
        tok = self._token()
        if tok.get("refresh_token"):
            try:
                self._http.post(REVOKE_URL, data={"token": tok["refresh_token"]})
            except httpx.HTTPError:
                pass  # forgetting it here is what matters
        self._path.unlink(missing_ok=True)

    def _access(self) -> str:
        tok = self._token()
        if not tok.get("refresh_token"):
            raise NotConnected()
        if tok.get("access_token") and tok.get("expires_at", 0) > time.time() + 60:
            return tok["access_token"]
        s = self._settings()
        try:
            r = self._http.post(TOKEN_URL, data={
                "client_id": s.youtube_client_id, "client_secret": s.youtube_client_secret,
                "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        except httpx.HTTPError as e:
            raise PostError(f"could not reach Google ({type(e).__name__})", retry=True) from e
        if r.status_code != 200:
            if r.json().get("error") == "invalid_grant":  # revoked, or 7 days passed on a test-mode consent screen
                raise NotConnected("YouTube sign-in expired: Settings > Posting > Connect YouTube (and set the "
                                   "Google consent screen to 'In production' so it lasts)")
            raise PostError(f"Google refused to renew the sign-in (HTTP {r.status_code})", retry=True)
        new = r.json()
        tok.update(access_token=new["access_token"], expires_at=time.time() + float(new.get("expires_in", 3600)))
        self._save(tok)
        return tok["access_token"]

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._access()}"}

    # ---- posting
    def upload(self, video: Path, meta: dict[str, Any], thumb: Path | None = None) -> tuple[str, str]:
        """Post one clip. Returns (video id, link)."""
        s = self._settings()
        body = {"snippet": {"title": clean_title(meta.get("title") or ""),
                            "description": (meta.get("description") or "")[:5000].replace("<", "").replace(">", ""),
                            "tags": clean_tags(meta.get("hashtags") or meta.get("tags") or []),
                            "categoryId": s.posting.category},
                "status": {"privacyStatus": s.posting.privacy, "selfDeclaredMadeForKids": False}}
        size = video.stat().st_size
        try:
            r = self._http.post(f"{UPLOAD_API}/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                                json=body, headers={**self._auth(), "X-Upload-Content-Type": "video/mp4",
                                                    "X-Upload-Content-Length": str(size)})
            if r.status_code != 200 or "location" not in r.headers:
                raise _error(r)
            with video.open("rb") as f:
                up = self._http.put(r.headers["location"], content=f.read(), timeout=900,
                                    headers={**self._auth(), "Content-Type": "video/mp4"})
        except httpx.HTTPError as e:
            raise PostError(f"the upload was cut off ({type(e).__name__}); trying again later", retry=True) from e
        if up.status_code not in (200, 201):
            raise _error(up)
        vid = up.json()["id"]
        if thumb and s.posting.thumbnail and thumb.exists():
            try:
                t = self._http.post(f"{UPLOAD_API}/thumbnails/set", params={"videoId": vid},
                                    content=thumb.read_bytes(), headers={**self._auth(), "Content-Type": "image/jpeg"})
                if t.status_code != 200:
                    log.info("YouTube kept its own thumbnail for %s (HTTP %s)", vid, t.status_code)
            except httpx.HTTPError as e:
                log.info("thumbnail not set for %s: %s", vid, e)
        return vid, f"https://www.youtube.com/shorts/{vid}"

    def stats(self, ids: list[str]) -> dict[str, dict[str, int]]:
        """Views, likes and comments now, per video id (missing = deleted or private to others)."""
        out: dict[str, dict[str, int]] = {}
        for i in range(0, len(ids), 50):
            r = self._http.get(f"{API}/videos", params={"part": "statistics", "id": ",".join(ids[i:i + 50])},
                               headers=self._auth())
            if r.status_code != 200:
                raise _error(r)
            for it in r.json().get("items") or []:
                st = it.get("statistics") or {}
                out[it["id"]] = {k: int(st.get(src, 0) or 0) for k, src in
                                 (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount"))}
        return out
