"""Posting Reels to your own Instagram account, and reading their views.

Instagram only allows this for Business or Creator accounts linked to a Facebook Page, through your own Meta app
with Facebook Login (README, "Posting to Instagram"). Uploading a file straight from this computer ("resumable
upload") exists only on that route (graph.facebook.com + rupload.facebook.com); the newer Instagram-only login
needs the video at a public web address, which a desktop app doesn't have.

Flow (Meta docs, checked 2026-12-07): create a REELS container with upload_type=resumable -> send the file to the
container's rupload address -> wait until its status_code is FINISHED -> media_publish. Instagram allows 50 posts
through the API in any 24 hours. Insights (views, likes, ...) can lag up to 48 hours.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .config import Settings
from .post_errors import PostError

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"
CAPTION_MAX = 2200
POLL_EVERY_S = 10
POLL_FOR_S = 600


def _error(r: httpx.Response, what: str) -> PostError:
    try:
        err = r.json().get("error") or {}
    except ValueError:
        err = {}
    code, msg = err.get("code"), err.get("error_user_msg") or err.get("message") or f"HTTP {r.status_code}"
    if code == 190 or r.status_code == 401:  # expired or revoked token
        return PostError("Instagram access token expired: paste a new one in Settings > Posting",
                         retry=True, wait_s=3600)
    if code in (4, 17, 32, 613) or r.status_code == 429 or err.get("error_subcode") == 2207042:
        return PostError(f"Instagram's limit is reached ({msg}); trying again later", retry=True, wait_s=3600)
    if r.status_code >= 500 or err.get("is_transient"):
        return PostError(f"Instagram is having trouble ({msg}); trying again later", retry=True)
    return PostError(f"Instagram refused the {what}: {msg}")


class Instagram:
    name = "instagram"
    label = "Instagram"

    def __init__(self, settings: Callable[[], Settings], http: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self._settings = settings
        self._http = http or httpx.Client(timeout=60)
        self._sleep = sleep
        self._username = ""

    def _base(self) -> str:
        return f"{GRAPH}/{self._settings().posting.graph_version}"

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._settings().instagram_access_token}"}

    def enabled(self) -> bool:
        return self._settings().posting.instagram

    def auto(self) -> bool:
        return self._settings().posting.instagram_auto

    def connected(self) -> bool:
        s = self._settings()
        return bool(s.instagram_access_token and s.instagram_user_id)

    def check(self) -> str:
        """The account's @name, which also proves the token and the account ID work."""
        s = self._settings()
        try:
            r = self._http.get(f"{self._base()}/{s.instagram_user_id}", params={"fields": "username"},
                               headers=self._auth())
        except httpx.HTTPError as e:
            raise PostError(f"could not reach Instagram ({type(e).__name__})", retry=True) from e
        if r.status_code != 200:
            raise _error(r, "token")
        self._username = r.json().get("username", "")
        return self._username

    def status(self) -> dict[str, Any]:
        s = self._settings()
        return {"enabled": s.posting.instagram, "connected": self.connected(),
                "account": f"@{self._username}" if self._username else (
                    f"account {s.instagram_user_id}" if s.instagram_user_id else ""),
                "client_set": self.connected()}

    def upload(self, video: Path, meta: dict[str, Any], thumb: Path | None = None) -> tuple[str, str]:
        """Post one clip as a Reel. Returns (media id, link)."""
        s = self._settings()
        caption = (meta.get("description") or meta.get("title") or "")[:CAPTION_MAX]
        size = video.stat().st_size
        try:
            r = self._http.post(f"{self._base()}/{s.instagram_user_id}/media", headers=self._auth(),
                                data={"media_type": "REELS", "upload_type": "resumable", "caption": caption})
            if r.status_code != 200:
                raise _error(r, "post")
            container, uri = r.json()["id"], r.json()["uri"]
            with video.open("rb") as f:
                up = self._http.post(uri, content=f.read(), timeout=900, headers={
                    "Authorization": f"OAuth {s.instagram_access_token}", "offset": "0", "file_size": str(size)})
            if up.status_code != 200:
                raise _error(up, "video")
            self._wait(container)
            pub = self._http.post(f"{self._base()}/{s.instagram_user_id}/media_publish", headers=self._auth(),
                                  data={"creation_id": container})
            if pub.status_code != 200:
                raise _error(pub, "post")
            mid = pub.json()["id"]
            link = self._http.get(f"{self._base()}/{mid}", params={"fields": "permalink"}, headers=self._auth())
            url = link.json().get("permalink", "") if link.status_code == 200 else ""
        except httpx.HTTPError as e:
            raise PostError(f"the upload was cut off ({type(e).__name__}); trying again later", retry=True) from e
        return mid, url or "https://www.instagram.com/"

    def _wait(self, container: str) -> None:
        """Instagram processes the video before it can be published."""
        waited = 0.0
        while True:
            r = self._http.get(f"{self._base()}/{container}", params={"fields": "status_code,status"},
                               headers=self._auth())
            if r.status_code != 200:
                raise _error(r, "video")
            code = r.json().get("status_code")
            if code in ("FINISHED", "PUBLISHED"):
                return
            if code in ("ERROR", "EXPIRED"):
                raise PostError(f"Instagram could not process the video: {r.json().get('status') or code}")
            if waited >= POLL_FOR_S:
                raise PostError("Instagram is still processing the video after 10 minutes; trying again later",
                                retry=True)
            self._sleep(POLL_EVERY_S)
            waited += POLL_EVERY_S

    def _metrics(self, mid: str, metrics: str) -> dict[str, int] | None:
        r = self._http.get(f"{self._base()}/{mid}/insights", params={"metric": metrics}, headers=self._auth())
        if r.status_code != 200:
            if r.status_code in (401,) or (r.json().get("error") or {}).get("code") == 190:
                raise _error(r, "token")
            return None
        out: dict[str, int] = {}
        for m in r.json().get("data") or []:
            v = (m.get("total_value") or {}).get("value")
            if v is None and m.get("values"):
                v = m["values"][-1].get("value")
            out[m["name"]] = int(v or 0)
        return out

    def stats(self, ids: list[str]) -> dict[str, dict[str, int]]:
        """Views, likes and comments per Reel. "views" is still marked in development by Meta; if it is refused,
        reach (accounts that saw it) stands in. A Reel that can't be read is left out (deleted)."""
        out: dict[str, dict[str, int]] = {}
        for mid in ids:
            try:
                got = self._metrics(mid, "views,likes,comments,shares,saved")
                if got is None:
                    got = self._metrics(mid, "reach,likes,comments,shares,saved")
                    if got is not None:
                        got["views"] = got.pop("reach", 0)
            except httpx.HTTPError as e:
                raise PostError(f"could not reach Instagram ({type(e).__name__})", retry=True) from e
            if got is not None:
                out[mid] = {k: got.get(k, 0) for k in ("views", "likes", "comments", "shares", "saved")}
        return out
