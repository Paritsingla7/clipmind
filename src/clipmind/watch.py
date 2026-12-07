"""Watch channels: when a listed channel goes live, a live job starts by itself.

Every few minutes each channel's /live page is looked up (metadata only, nothing is downloaded). A stream is
started once: if any job already exists for that video (running, finished or stopped by you), it is left alone.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable

from . import sources
from .config import Settings
from .models import SourceInfo
from .store import Store

log = logging.getLogger(__name__)


def live_url(entry: str) -> str | None:
    """'@handle', 'youtube.com/@handle', a /channel/ID or /c/name URL → its /live page. Anything else: None."""
    e = entry.strip().rstrip("/")
    if not e or e.startswith("#"):
        return None
    if re.fullmatch(r"@[\w.\-]+", e):
        return f"https://www.youtube.com/{e}/live"
    m = re.match(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com/(@[\w.\-]+|channel/[\w\-]+|c/[\w.\-]+|user/[\w.\-]+)"
                 r"(?:/(?:live|streams|videos|featured))?$", e)
    return f"https://www.youtube.com/{m.group(1)}/live" if m else None


def channels(text: str) -> list[str]:
    """The setting's lines as /live URLs (bad lines are skipped and logged)."""
    out = []
    for line in text.splitlines():
        url = live_url(line)
        if url:
            out.append(url)
        elif line.strip() and not line.strip().startswith("#"):
            log.warning("watch list: %r is not a YouTube channel (use @handle or the channel's URL)", line.strip())
    return list(dict.fromkeys(out))


class Watcher:
    def __init__(self, settings: Callable[[], Settings], store: Store, start: Callable[[str, str], str],
                 probe: Callable[[str], SourceInfo] = sources.probe):
        self.settings, self.store, self.start, self.probe = settings, store, start, probe
        self.status: dict[str, str] = {}      # channel /live URL → last result, for the page
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def known(self, video_id: str) -> bool:
        return any(video_id in (j.get("url") or "") for j in self.store.list_jobs())

    def check_once(self) -> list[str]:
        """Look at every watched channel once. Returns the job ids started."""
        s = self.settings()
        started = []
        for url in channels(s.live.watch_channels):
            if self._stop.is_set():
                break
            try:
                info = self.probe(url)
            except Exception as e:  # yt-dlp raises when the channel is not live
                msg = str(e).lower()
                self.status[url] = "not live" if "not currently live" in msg or "not live" in msg else \
                    f"could not check: {str(e)[:120]}"
                continue
            if not info.is_live:
                self.status[url] = "not live (upcoming or ended)"
                continue
            if self.known(info.video_id):
                self.status[url] = f"live, already clipped: {info.title[:60]}"
                continue
            jid = self.start(info.url, "live")
            started.append(jid)
            self.status[url] = f"live, started a job: {info.title[:60]}"
            log.info("watch: %s went live, started job %s", info.channel, jid)
            time.sleep(s.downloads.pause_s)
        return started

    def _loop(self) -> None:
        while not self._stop.is_set():
            s = self.settings()
            if s.live.watch_channels.strip():
                try:
                    self.check_once()
                except Exception:
                    log.exception("watch check failed")
            self._stop.wait(max(1.0, s.live.watch_every_min) * 60)

    def run(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="watch")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
