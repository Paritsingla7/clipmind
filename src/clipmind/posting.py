"""The posting queue: approved clips go out one at a time to the platforms you connected, and their stats are
read back. Plan: docs/roadmap.md, Part 2.

- A clip joins the queue by its Post button, or by itself on Approve ("Post when I approve").
- One background thread posts the oldest queued clip per platform, at most `per_day` in any 24 hours and `gap_min`
  apart. A failure that may pass (daily limit, network) keeps the clip queued and tries later; any other marks it
  failed, with the reason shown on the clip.
- A clip is posted at most once per platform. Un-approving it takes it out of the queue; a posted video stays up.
- Every few hours the stats (views, likes, comments) of recent posts are read back (learning: feedback.py).
Nothing here may crash the app: every step catches its own errors.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from . import publish
from .config import Settings
from .instagram import Instagram
from .post_errors import PostError
from .store import Store
from .youtube import YouTube

__all__ = ["Platform", "PostError", "Poster"]

log = logging.getLogger(__name__)
TICK_S = 30
DAY_S = 86400
ACTIVE = ("queued", "posting", "posted")
STATS_WINDOW_S = 30 * DAY_S
AGE_MARKS = (1, 3, 7)  # days: views are also kept at these ages, so clips are compared at the same age


class Platform(Protocol):
    name: str
    label: str

    def enabled(self) -> bool: ...
    def auto(self) -> bool: ...
    def connected(self) -> bool: ...
    def status(self) -> dict[str, Any]: ...
    def upload(self, video: Path, meta: dict[str, Any], thumb: Path | None = None) -> tuple[str, str]: ...
    def stats(self, ids: list[str]) -> dict[str, dict[str, int]]: ...


class Poster:
    def __init__(self, settings: Callable[[], Settings], store: Store,
                 platforms: dict[str, Platform] | None = None, on_new_views: Callable[[], None] | None = None):
        self._settings = settings
        self.store = store
        self.platforms: dict[str, Platform] = platforms if platforms is not None else {
            "youtube": YouTube(settings), "instagram": Instagram(settings)}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_stats = 0.0
        self.last_error: dict[str, str] = {}
        self._on_new_views = on_new_views  # a clip reached an age mark: the learner may retrain

    # ---- the queue
    def queue(self, clip_id: str, platform: str) -> dict[str, Any]:
        p = self.platforms.get(platform)
        if p is None:
            raise ValueError(f"unknown platform {platform}")
        if not p.enabled():
            raise ValueError(f"posting to {p.label} is off: Settings > Posting")
        if not p.connected():
            raise ValueError(f"{p.label} is not connected: Settings > Posting")
        clip = self.store.get_clip(clip_id)
        if not clip:
            raise ValueError("no such clip")
        if clip.get("review") != "approved":
            raise ValueError("approve the clip first")
        if not clip.get("clip_path") or not Path(clip["clip_path"]).exists():
            raise ValueError("the clip has no video file (render it first)")
        with self._lock:
            mine = [x for x in self.store.list_posts(clip_id=clip_id, platform=platform) if x["status"] in ACTIVE]
            if mine:
                return mine[-1]  # already queued or posted: never twice
            pid = self.store.add_post(clip_id, platform)
        return self.store.get_post(pid) or {}

    def cancel(self, post_id: int) -> bool:
        with self._lock:
            post = self.store.get_post(post_id)
            if not post or post["status"] != "queued":
                return False
            self.store.update_post(post_id, status="cancelled", error="")
        return True

    def unqueue_clip(self, clip_id: str) -> None:
        """The clip is no longer approved: whatever hasn't gone out yet stays home."""
        for post in self.store.list_posts(clip_id=clip_id, status="queued"):
            self.cancel(post["id"])

    def retry(self, post_id: int) -> bool:
        with self._lock:
            post = self.store.get_post(post_id)
            if not post or post["status"] != "failed":
                return False
            self.store.update_post(post_id, status="queued", error="", retry_at=0)
        return True

    # ---- posting
    def _due(self, platform: str, now: float) -> dict[str, Any] | None:
        """The next post for this platform, if the daily limit and the gap allow one now."""
        s = self._settings().posting
        posts = self.store.list_posts(platform=platform)
        recent = [x["posted_at"] for x in posts if x["status"] == "posted" and now - x["posted_at"] < DAY_S]
        if len(recent) >= s.per_day or (recent and now - max(recent) < s.gap_min * 60):
            return None
        waiting = [x for x in posts if x["status"] == "queued" and x["retry_at"] <= now]
        return waiting[0] if waiting else None

    def post_one(self, platform: str, now: float | None = None) -> dict[str, Any] | None:
        """Post the next due clip for one platform. Returns the post, or None if nothing was due."""
        now = time.time() if now is None else now
        p = self.platforms[platform]
        if not (p.enabled() and p.connected()):
            return None
        with self._lock:
            post = self._due(platform, now)
            if post is None:
                return None
            self.store.update_post(post["id"], status="posting")
        try:
            clip = self.store.get_clip(post["clip_id"])
            if not clip or clip.get("review") != "approved":
                raise PostError("the clip is no longer approved")
            video = Path(clip["clip_path"] or "")
            if not video.exists():
                raise PostError("the clip's video file is gone")
            meta = publish.kit_meta(clip, self.store.get_job(clip["job_id"]) or {}, self._settings().publish)
            thumb = self._settings().data_dir / "approved" / f"{clip['job_id']}_{clip['id']}.jpg"
            rid, url = p.upload(video, meta, thumb)
        except PostError as e:
            if e.retry:
                self.store.update_post(post["id"], status="queued", error=str(e), retry_at=now + e.wait_s)
            else:
                self.store.update_post(post["id"], status="failed", error=str(e))
            log.warning("posting clip %s to %s: %s", post["clip_id"], platform, e)
            self.last_error[platform] = str(e)
            return self.store.get_post(post["id"])
        except Exception as e:  # a bug must not leave the post stuck in "posting"
            log.exception("posting clip %s to %s failed", post["clip_id"], platform)
            self.store.update_post(post["id"], status="failed", error=f"unexpected error: {e}")
            return self.store.get_post(post["id"])
        self.store.update_post(post["id"], status="posted", remote_id=rid, url=url, error="", posted_at=time.time())
        self.last_error.pop(platform, None)
        log.info("posted clip %s to %s: %s", post["clip_id"], platform, url)
        return self.store.get_post(post["id"])

    # ---- stats
    def refresh_stats(self, now: float | None = None) -> int:
        """Read views, likes and comments of posts from the last 30 days. Returns how many were updated."""
        now = time.time() if now is None else now
        self.last_stats = now
        n = 0
        new_marks = False
        for name, p in self.platforms.items():
            if not p.connected():
                continue
            posts = [x for x in self.store.list_posts(platform=name, status="posted")
                     if x["remote_id"] and now - x["posted_at"] < STATS_WINDOW_S]
            if not posts:
                continue
            try:
                got = p.stats([x["remote_id"] for x in posts])
            except PostError as e:
                log.warning("stats from %s: %s", name, e)
                self.last_error[name] = f"stats: {e}"
                continue
            for x in posts:
                st = dict(x["stats"])
                if x["remote_id"] not in got:  # deleted, or made private on the platform
                    st["missing"] = True
                else:
                    st.update(got[x["remote_id"]], missing=False)
                    age_d = (now - x["posted_at"]) / DAY_S
                    marks = st.setdefault("at_day", {})
                    for d in AGE_MARKS:  # first reading at or past each age (later readings don't overwrite it)
                        if age_d >= d and str(d) not in marks and age_d < d * 1.5 + 0.5:
                            marks[str(d)] = st["views"]
                            new_marks = True
                self.store.update_post(x["id"], stats=st, stats_at=now)
                n += 1
        if new_marks and self._on_new_views:
            try:
                self._on_new_views()
            except Exception:
                log.exception("learning from new views failed")
        return n

    # ---- the thread
    def tick(self) -> None:
        for name in list(self.platforms):
            try:
                self.post_one(name)
            except Exception:
                log.exception("posting tick failed for %s", name)
        if time.time() - self.last_stats >= self._settings().posting.stats_every_h * 3600:
            try:
                self.refresh_stats()
            except Exception:
                log.exception("stats refresh failed")

    def recover(self) -> None:
        """A post cut off by a restart goes back to the queue (YouTube may have it already: the user can check)."""
        for post in self.store.list_posts(status="posting"):
            self.store.update_post(post["id"], status="queued",
                                   error="interrupted by a restart; check your channel for a duplicate")

    def run(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.recover()
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(TICK_S):
                self.tick()

        self._thread = threading.Thread(target=loop, name="poster", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- what the page shows
    def status(self) -> dict[str, Any]:
        s = self._settings().posting
        out: dict[str, Any] = {"per_day": s.per_day, "gap_min": s.gap_min, "privacy": s.privacy, "platforms": {}}
        now = time.time()
        for name, p in self.platforms.items():
            posts = self.store.list_posts(platform=name)
            out["platforms"][name] = {
                **p.status(), "label": p.label,
                "queued": sum(x["status"] == "queued" for x in posts),
                "posted": sum(x["status"] == "posted" for x in posts),
                "posted_24h": sum(x["status"] == "posted" and now - x["posted_at"] < DAY_S for x in posts),
                "failed": sum(x["status"] == "failed" for x in posts),
                "last_error": self.last_error.get(name, "")}
        return out

    def for_clips(self, clip_ids: set[str]) -> dict[str, list[dict[str, Any]]]:
        """The posts of these clips (cancelled ones left out), for the clip cards."""
        out: dict[str, list[dict[str, Any]]] = {}
        for post in self.store.list_posts():
            if post["clip_id"] in clip_ids and post["status"] != "cancelled":
                out.setdefault(post["clip_id"], []).append(
                    {k: post[k] for k in ("id", "platform", "status", "url", "error", "posted_at", "stats", "stats_at")})
        return out
