"""Everything that talks to YouTube (and friends) through yt-dlp / chat-downloader."""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

import yt_dlp
from yt_dlp.utils import download_range_func

from .models import SourceInfo

log = logging.getLogger(__name__)

# YouTube needs a JS runtime for signature/n-challenge solving. node is on PATH via mise.
_BASE_OPTS: dict = {
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    "js_runtimes": {"node": {}},
    "remote_components": ["ejs:github"],
    "retries": 5,
    "fragment_retries": 10,
}


_COOKIES_BROWSER = ""


def configure(cookies_from_browser: str = "") -> None:
    """Apply app settings that every yt-dlp call should use."""
    global _COOKIES_BROWSER
    _COOKIES_BROWSER = cookies_from_browser.strip()


def _with_bot_retry(fn, *args, waits=(60, 180, 420), **kw):
    """YouTube sometimes answers bursts of downloads with 'confirm you're not a bot'. Wait it out."""
    import time
    for i in range(len(waits) + 1):
        try:
            return fn(*args, **kw)
        except yt_dlp.utils.DownloadError as e:
            if "not a bot" not in str(e) or i == len(waits):
                raise
            log.warning("YouTube bot check, waiting %ss before retry %d", waits[i], i + 1)
            time.sleep(waits[i])


def _opts(**extra) -> dict:
    o = dict(_BASE_OPTS)
    if _COOKIES_BROWSER:
        o["cookiesfrombrowser"] = (_COOKIES_BROWSER,)
    o.update(extra)
    if not shutil.which("node"):
        o.pop("js_runtimes", None)
    return o


def probe(url: str) -> SourceInfo:
    """Cheap metadata lookup. No media is downloaded."""
    with yt_dlp.YoutubeDL(_opts(skip_download=True)) as y:
        i = y.extract_info(url, download=False)
    subs = i.get("subtitles") or {}
    live_status = i.get("live_status")
    return SourceInfo(
        url=i.get("webpage_url") or url,
        video_id=i["id"],
        title=i.get("title") or i["id"],
        channel=i.get("channel") or i.get("uploader") or "unknown",
        is_live=live_status == "is_live",
        duration_s=i.get("duration"),
        language=i.get("language"),
        heatmap=[{"start": h["start_time"], "end": h["end_time"], "value": h["value"]}
                 for h in (i.get("heatmap") or [])],
        has_chat_replay="live_chat" in subs,
        extractor=(i.get("extractor_key") or "youtube").lower(),
        started_at=i.get("release_timestamp"),
    )


def download_audio(url: str, dest: Path, start_s: float | None = None,
                   end_s: float | None = None) -> Path:
    """Audio-only pull (tiny) used for the analysis passes. Returns the wav path."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = dest.with_suffix("")
    opts = _opts(
        format="bestaudio/best",
        outtmpl=str(stem) + ".%(ext)s",
        postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
        postprocessor_args={"extractaudio": ["-ar", "16000", "-ac", "1"]},
    )
    if start_s is not None or end_s is not None:
        opts["download_ranges"] = download_range_func(None, [(start_s or 0, end_s or 10**7)])
        opts["force_keyframes_at_cuts"] = False
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    out = stem.with_suffix(".wav")
    if not out.exists():
        raise FileNotFoundError(f"audio download produced nothing at {out}")
    return out


def download_video_section(url: str, dest: Path, start_s: float, end_s: float,
                           max_height: int = 1080) -> Path:
    return _with_bot_retry(_download_video_section, url, dest, start_s, end_s, max_height)


def _download_video_section(url: str, dest: Path, start_s: float, end_s: float,
                            max_height: int = 1080) -> Path:
    """Fetch only [start_s, end_s] of the video at full quality. Used for candidates only."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = dest.with_suffix("")
    opts = _opts(
        format=f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={max_height}]/best",
        outtmpl=str(stem) + ".%(ext)s",
        merge_output_format="mp4",
        download_ranges=download_range_func(None, [(max(0, start_s), end_s)]),
        force_keyframes_at_cuts=True,
    )
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    out = stem.with_suffix(".mp4")
    if not out.exists():
        raise FileNotFoundError(f"video section download produced nothing at {out}")
    return out


_CLEAN_RE = re.compile(r"\s+")


def _iter_chat_actions(obj: dict):
    """Yield (offset_ms, text) from one yt-dlp live_chat JSON line."""
    rc = obj.get("replayChatItemAction")
    if not rc:
        return
    try:
        off = int(rc.get("videoOffsetTimeMsec", 0))
    except (TypeError, ValueError):
        return
    for act in rc.get("actions", []):
        item = (act.get("addChatItemAction") or {}).get("item") or {}
        r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
        if not r:
            continue
        runs = (r.get("message") or {}).get("runs") or []
        text = "".join(x.get("text") or x.get("emoji", {}).get("shortcuts", [""])[0] for x in runs)
        if text.strip():
            yield off, text


def fetch_chat_replay(url: str, workdir: Path, start_s: float | None = None,
                      end_s: float | None = None) -> list[tuple[float, str]]:
    """Chat replay of a finished stream as [(stream_time_s, text)]. Empty list if unavailable.

    Uses yt-dlp's live_chat 'subtitle' (a JSON-lines file of the whole replay). The window is
    applied after download because the replay API cannot be range-limited.
    """
    import json

    workdir.mkdir(parents=True, exist_ok=True)
    opts = _opts(skip_download=True, writesubtitles=True, subtitleslangs=["live_chat"],
                 outtmpl=str(workdir / "chat.%(ext)s"))
    out: list[tuple[float, str]] = []
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([url])
        f = next(iter(sorted(workdir.glob("chat.*live_chat.json"))), None)
        if f is None:
            return []
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for off, text in _iter_chat_actions(obj):
                    t = off / 1000.0
                    if (start_s is not None and t < start_s) or (end_s is not None and t > end_s):
                        continue
                    out.append((t, _CLEAN_RE.sub(" ", text).strip()))
    except Exception as e:  # chat is a bonus signal; never fail the job over it
        log.warning("chat replay unavailable: %s", e)
    out.sort(key=lambda x: x[0])
    return out
