"""Word-by-word captions as an ASS subtitle file (burned in with ffmpeg/libass)."""
from __future__ import annotations

import re
from pathlib import Path

from .config import CaptionSettings
from .models import Word

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    return re.sub(r"[{}\\]", "", text)


_VOWEL = re.compile(r"[aeiouy]", re.IGNORECASE)


def plausible(word: str) -> bool:
    """Drop transcription junk (run-together syllable soup) that would overflow the frame."""
    core = re.sub(r"[^\w']", "", word)
    if not core:
        return False
    if len(core) > 13 and not core.isdigit():
        return False
    return bool(_VOWEL.search(core)) or len(core) <= 3 or core.isdigit()


def group_words(words: list[Word], max_words: int = 3, max_gap: float = 0.7,
                max_chars: int = 16) -> list[list[Word]]:
    """Short readable chunks; a long pause, sentence end or a too-long line starts a new chunk."""
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in (w for w in words if plausible(w.text)):
        chars = sum(len(x.text) + 1 for x in cur) + len(w.text)
        if cur and (len(cur) >= max_words or chars > max_chars or w.start - cur[-1].end > max_gap
                    or cur[-1].text.endswith((".", "?", "!"))):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def ass_color(hex_rgb: str) -> str:
    """#RRGGBB -> ASS &HBBGGRR& (ASS stores blue first)."""
    h = hex_rgb.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def build_ass(words: list[Word], clip_start: float, width: int, height: int, cfg: CaptionSettings,
              with_cam: bool = False) -> str:
    """Active word highlighted, the others in the base colour; height and style come from the caption settings."""
    margin_v = int(height * (cfg.position_cam if with_cam else cfg.position_full))
    base, hi = ass_color(cfg.color), ass_color(cfg.highlight_color)
    hdr = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
        "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,"
        "MarginV,Encoding\n"
        f"Style: Cap,{cfg.font},{cfg.size},{base[:-1].replace('&H', '&H00')},{base[:-1].replace('&H', '&H00')},"
        f"&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,{cfg.outline:g},2,2,60,60,{margin_v},1\n\n"
        "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
    lines = []
    sc = cfg.highlight_scale
    for g in group_words(words, cfg.max_words, cfg.max_gap_s, cfg.max_chars):
        for i, active in enumerate(g):
            start = active.start - clip_start
            end = (g[i + 1].start if i + 1 < len(g) else active.end) - clip_start
            if end <= start:
                end = start + 0.12
            parts = []
            for j, w in enumerate(g):
                txt = _clean(w.text).upper() if cfg.uppercase else _clean(w.text)
                if j == i:
                    parts.append(rf"{{\c{hi}\fscx{sc}\fscy{sc}}}" + txt + rf"{{\c{base}\fscx100\fscy100}}")
                else:
                    parts.append(txt)
            lines.append(f"Dialogue: 0,{_t(start)},{_t(end)},Cap,,0,0,0,,{' '.join(parts)}")
    return hdr + "\n".join(lines) + "\n"


def has_devanagari(words: list[Word]) -> bool:
    return any(_DEVANAGARI.search(w.text) for w in words)


def write_ass(path: Path, words: list[Word], clip_start: float, width: int, height: int, cfg: CaptionSettings,
              with_cam: bool = False) -> Path:
    path.write_text(build_ass(words, clip_start, width, height, cfg, with_cam), encoding="utf-8")
    return path
