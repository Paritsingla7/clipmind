"""The hand-off folder (data/approved): every approved clip with what an upload needs (idea from SheeshifyClipz).

  <stem>.mp4   the clip
  <stem>.json  everything known about it (title, options, tags, score, source, transcript)
  <stem>.txt   a ready-to-paste description: title, a link to the moment in the original stream, hashtags
  <stem>.srt   subtitles, for platforms that take a caption file (the captions are also burned in)
  <stem>.jpg   a thumbnail from the peak of the clip
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .captions import _clean, group_words, plausible
from .config import PublishSettings
from .models import Word

log = logging.getLogger(__name__)
KIT = (".mp4", ".json", ".txt", ".srt", ".jpg")


def srt(words: list[Word], clip_start: float, clip_end: float) -> str:
    """Subtitle lines of up to 7 words, timed from the clip's start."""
    def ts(t: float) -> str:
        ms = round(max(0.0, t) * 1000)
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    inside = [w for w in words if clip_start - 0.05 <= w.start < clip_end and plausible(w.text)]
    blocks = []
    for n, g in enumerate(group_words(inside, max_words=7, max_gap=0.9, max_chars=42), 1):
        text = " ".join(t for t in (_clean(w.text) for w in g) if t)
        blocks.append(f"{n}\n{ts(g[0].start - clip_start)} --> {ts(g[-1].end - clip_start)}\n{text}\n")
    return "\n".join(blocks)


def moment_link(url: str | None, at_s: float) -> str:
    """The source URL at the clip's moment (YouTube t= parameter)."""
    if not url:
        return ""
    url = re.sub(r"([?&])t=\d+s?&?", r"\1", url).rstrip("?&")
    return f"{url}{'&' if '?' in url else '?'}t={int(at_s)}s"


def hashtags(tags: list[str], extra: str, limit: int = 8) -> list[str]:
    out: list[str] = []
    for t in [*(f"#{t.lstrip('#')}" for t in tags), *extra.split()]:
        t = "#" + re.sub(r"[^\w]", "", t.lstrip("#"))
        if len(t) > 1 and t.lower() not in (x.lower() for x in out):
            out.append(t)
    return out[:limit]


def description(meta: dict[str, Any], cfg: PublishSettings) -> str:
    parts = [meta.get("title") or ""]
    if cfg.credit and meta.get("channel"):
        src = f" \"{meta['source_title']}\"" if meta.get("source_title") else ""
        link = moment_link(meta.get("source_url"), meta.get("source_start_s") or 0)
        parts.append(f"Clipped from {meta['channel']}'s stream{src}" + (f": {link}" if link else "."))
    tags = hashtags(meta.get("tags") or [], cfg.hashtags)
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(p for p in parts if p) + "\n"


def thumbnail(clip: Path, out: Path, at_s: float) -> bool:
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, at_s):.2f}", "-i", str(clip),
                        "-frames:v", "1", "-q:v", "2", str(out)], capture_output=True, check=False, timeout=60)
    return r.returncode == 0 and out.exists()


def kit_meta(clip: dict[str, Any], job: dict[str, Any], cfg: PublishSettings) -> dict[str, Any]:
    """Everything known about one clip, with its description: the hand-off JSON and what a post uses."""
    data = clip["data"] if isinstance(clip["data"], dict) else json.loads(clip["data"] or "{}")
    tags = clip["tags"] if isinstance(clip["tags"], list) else json.loads(clip["tags"] or "[]")
    meta = {"title": clip["title"], "hook": data.get("hook"), "title_options": data.get("title_options") or [],
            "tags": tags, "score": clip["final_score"], "reason": clip["reason"], "language": clip["language"],
            "source_url": job.get("url"), "source_title": job.get("title"), "channel": job.get("channel"),
            "source_start_s": clip["start_s"], "source_end_s": clip["end_s"], "transcript": clip["transcript"]}
    meta["description"] = description(meta, cfg)
    meta["hashtags"] = hashtags(tags, cfg.hashtags)
    return meta


def export(clip: dict[str, Any], job: dict[str, Any], out: Path, cfg: PublishSettings) -> None:
    """Write (approved) or remove (anything else) one clip's files in the hand-off folder."""
    stem = f"{clip['job_id']}_{clip['id']}"
    src = Path(clip["clip_path"]) if clip.get("clip_path") else None
    if clip.get("review") != "approved" or src is None or not src.exists():
        for ext in KIT:
            (out / f"{stem}{ext}").unlink(missing_ok=True)
        return
    out.mkdir(parents=True, exist_ok=True)
    if not (out / f"{stem}.mp4").exists():
        shutil.copy2(src, out / f"{stem}.mp4")
    data = clip["data"] if isinstance(clip["data"], dict) else json.loads(clip["data"] or "{}")
    meta = kit_meta(clip, job, cfg)
    if not cfg.description:
        meta.pop("description")
    else:
        (out / f"{stem}.txt").write_text(meta["description"], encoding="utf-8")
    if cfg.srt:
        words = [Word(w["start"], w["end"], w["text"]) for w in data.get("words") or []]
        (out / f"{stem}.srt").write_text(srt(words, clip["start_s"], clip["end_s"]), encoding="utf-8")
    at = (clip.get("peak_s") or clip["start_s"]) - clip["start_s"]
    if cfg.thumbnail and not (out / f"{stem}.jpg").exists() and not thumbnail(src, out / f"{stem}.jpg", at):
        log.warning("thumbnail failed for %s", stem)
    meta["files"] = sorted({p.name for p in out.glob(f"{stem}.*")} | {f"{stem}.json"})
    (out / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
