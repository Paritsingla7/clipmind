"""Reading the already-aired part of a YouTube live stream (its DVR), by fragment number.

yt-dlp can record a live stream from its start but cannot cut a *section* out of it ("This format cannot be
partially downloaded"). YouTube serves the live stream as numbered fragments of `target_duration` seconds
(`<base url>&sq=N`; fragment N covers roughly N*d .. (N+1)*d of stream time, and carries its real timestamps).
So any aired range can be fetched directly: only the fragments that cover it, a few in parallel.
"""
from __future__ import annotations

import logging
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import yt_dlp

from . import sources

log = logging.getLogger(__name__)


def _probe_start(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=False).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


class LiveDvr:
    """Fragment access to one live stream. URLs are refreshed when they get old or stop working."""

    REFRESH_S = 1800

    def __init__(self, url: str, max_height: int = 1080, workers: int = 8, timeout: float = 30.0):
        self.url, self.max_height, self.workers, self.timeout = url, max_height, workers, timeout
        self.audio: dict = {}
        self.video: dict = {}
        self.fragment_s = 5.0
        self._fetched_at = 0.0
        self.refresh()

    # ---- formats
    def refresh(self) -> None:
        def extract() -> dict:
            with yt_dlp.YoutubeDL(sources._opts(skip_download=True, live_from_start=True)) as y:
                return y.extract_info(self.url, download=False, process=False)
        info = sources._with_bot_retry(extract)
        fs = [f for f in info.get("formats") or [] if f.get("is_from_start") and f.get("url")]
        audio = [f for f in fs if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
        def short_side(f: dict) -> int:  # 1080p means 1080 on the short side, also for vertical streams
            return min(f.get("height") or 0, f.get("width") or f.get("height") or 0)
        video = [f for f in fs if f.get("vcodec") not in (None, "none") and short_side(f) <= self.max_height]
        if not audio or not video:
            raise RuntimeError("this live stream has no rewindable (DVR) formats")
        # AAC 128k if present; H.264 preferred over VP9 (faster to decode), then highest resolution
        self.audio = max(audio, key=lambda f: (f.get("format_id") == "140", f.get("abr") or 0))
        self.video = max(video, key=lambda f: (str(f.get("vcodec", "")).startswith("avc1"), short_side(f),
                                               f.get("fps") or 0))
        self.fragment_s = float(self.audio.get("target_duration") or 5)
        self._fetched_at = time.time()

    def _fresh(self) -> None:
        if time.time() - self._fetched_at > self.REFRESH_S:
            self.refresh()

    # ---- the live edge
    def head(self) -> tuple[int, float]:
        """(last fragment number, stream seconds) at the live edge."""
        self._fresh()
        r = httpx.head(self.audio["url"], follow_redirects=True, timeout=self.timeout)
        seq, sec = r.headers.get("x-head-seqnum"), r.headers.get("x-head-time-sec")
        if seq is None:
            raise RuntimeError(f"live edge unknown (HTTP {r.status_code})")
        return int(seq), float(sec) if sec is not None else int(seq) * self.fragment_s

    # ---- fetching
    def _fragment(self, client: httpx.Client, fmt_key: str, sq: int) -> bytes:
        for attempt in range(4):
            fmt = self.audio if fmt_key == "audio" else self.video
            u = fmt["url"] + ("&" if "?" in fmt["url"] else "?") + f"sq={sq}"
            try:
                r = client.get(u)
                if r.status_code == 200 and r.content:
                    return r.content
                if r.status_code in (403, 404) and attempt == 1:
                    self.refresh()  # expired URL
            except httpx.HTTPError:
                pass
            time.sleep(1.5 * (attempt + 1))
        log.warning("DVR fragment %s sq=%d missing", fmt_key, sq)
        return b""

    def _fetch(self, fmt_key: str, first: int, last: int, dest: Path) -> Path:
        self._fresh()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(follow_redirects=True, timeout=self.timeout) as client, \
                ThreadPoolExecutor(self.workers) as pool, open(dest, "wb") as out:
            missing = 0
            for chunk in pool.map(lambda sq: self._fragment(client, fmt_key, sq), range(first, last + 1)):
                missing += not chunk
                out.write(chunk)
        if missing > (last - first + 1) * 0.2:
            raise RuntimeError(f"{missing} of {last - first + 1} DVR fragments could not be fetched")
        return dest

    def _range(self, start_s: float, end_s: float) -> tuple[int, int]:
        first = max(0, int(start_s // self.fragment_s) - 1)
        last = int(end_s // self.fragment_s) + 1
        return first, last

    def audio_wav(self, start_s: float, end_s: float, dest: Path, sr: int = 16000) -> tuple[Path, float]:
        """16 kHz mono wav of [start_s, end_s]; returns (path, stream time of the wav's first sample)."""
        raw = self._fetch("audio", *self._range(start_s, end_s), dest.with_suffix(".frag.mp4"))
        offset = _probe_start(raw)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-ac", "1", "-ar", str(sr), str(dest)], check=True)
        raw.unlink(missing_ok=True)
        return dest, offset

    def section(self, start_s: float, end_s: float, dest: Path) -> tuple[Path, float]:
        """Video+audio mp4 covering [start_s, end_s]; returns (path, stream time where the file starts)."""
        first, last = self._range(start_s, end_s)
        v = self._fetch("video", first, last, dest.with_suffix(".v.mp4"))
        a = self._fetch("audio", first, last, dest.with_suffix(".a.mp4"))
        offset = _probe_start(v)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(v), "-i", str(a), "-map", "0:v:0", "-map", "1:a:0",
                        "-c", "copy", "-avoid_negative_ts", "make_zero", str(dest)], check=True)
        v.unlink(missing_ok=True)
        a.unlink(missing_ok=True)
        return dest, offset
