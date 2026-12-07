"""Word-by-word captions as an ASS subtitle file (burned in with ffmpeg/libass)."""
from __future__ import annotations

import re
from pathlib import Path

from .config import CaptionSettings
from .models import Word

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
FONTS_DIR = Path(__file__).parent / "fonts"   # bundled open-licence fonts (OFL), used by the styles below

# Named looks (idea from SheeshifyClipz). A style overrides the look fields of the caption settings; position,
# timing and on/off stay the user's. "custom" = the caption settings exactly as set.
# Extra keys: outline_color, box (opaque box behind the words), pop (the spoken word pops in), glow.
STYLES: dict[str, dict] = {
    "custom": {},
    "bold-pop": {"font": "Anton", "size": 112, "uppercase": True, "color": "#FFFFFF", "highlight_color": "#FFE600",
                 "highlight_scale": 112, "outline": 7.0, "max_words": 3, "max_chars": 16, "pop": True},
    "headline": {"font": "Bebas Neue", "size": 122, "uppercase": True, "color": "#FFFFFF",
                 "highlight_color": "#FF4FA3", "highlight_scale": 108, "outline": 6.0, "max_words": 3,
                 "max_chars": 18, "outline_color": "#2A0B3B", "pop": True},
    "clean": {"font": "Poppins ExtraBold", "size": 90, "uppercase": False, "color": "#FFFFFF",
              "highlight_color": "#FFD60A", "highlight_scale": 104, "outline": 5.0, "max_words": 4, "max_chars": 20},
    "boxed": {"font": "Poppins Bold", "size": 84, "uppercase": False, "color": "#FFFFFF",
              "highlight_color": "#FFD60A", "highlight_scale": 100, "outline": 14.0, "max_words": 5,
              "max_chars": 24, "box": True},
    "neon": {"font": "Poppins ExtraBold", "size": 96, "uppercase": True, "color": "#E8FFFF",
             "highlight_color": "#00F0FF", "highlight_scale": 110, "outline": 4.0, "max_words": 3, "max_chars": 16,
             "outline_color": "#007A8C", "glow": True, "pop": True},
    "minimal": {"font": "Poppins Bold", "size": 76, "uppercase": False, "color": "#FFFFFF",
                "highlight_color": "#FFFFFF", "highlight_scale": 100, "outline": 3.0, "max_words": 6,
                "max_chars": 28},
}


def effective(cfg: CaptionSettings) -> tuple[CaptionSettings, dict]:
    """The caption settings with the chosen style applied, and the style's extras."""
    style = dict(STYLES.get(cfg.style, {}))
    extras = {k: style.pop(k) for k in ("outline_color", "box", "pop", "glow") if k in style}
    return cfg.model_copy(update=style), extras


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    """Text safe for ASS, without punctuation stuck to the front of a word (".wrench" from speech-to-text)."""
    return re.sub(r"[{}\\]", "", text).lstrip(".,;:!?-")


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
    cfg, ex = effective(cfg)
    margin_v = int(height * (cfg.position_cam if with_cam else cfg.position_full))
    base, hi = ass_color(cfg.color), ass_color(cfg.highlight_color)
    outline_c = ass_color(ex.get("outline_color", "#000000"))[:-1].replace("&H", "&H00")
    if ex.get("box"):   # BorderStyle 3: an opaque box (in the outline colour) behind the words
        border, outline_c, back, shadow = 3, "&H50000000", "&H50000000", 0
    else:
        border, back, shadow = 1, "&H80000000", 2
    glow = r"{\blur3}" if ex.get("glow") else ""
    hdr = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
        "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,"
        "MarginV,Encoding\n"
        f"Style: Cap,{cfg.font},{cfg.size},{base[:-1].replace('&H', '&H00')},{base[:-1].replace('&H', '&H00')},"
        f"{outline_c},{back},1,0,0,0,100,100,0,0,{border},{cfg.outline:g},{shadow},2,60,60,{margin_v},1\n\n"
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
                if j == i and ex.get("pop"):   # starts bigger and settles in 0.1 s
                    parts.append(rf"{{\c{hi}\fscx{sc + 16}\fscy{sc + 16}\t(0,100,\fscx{sc}\fscy{sc})}}" + txt
                                 + rf"{{\c{base}\fscx100\fscy100}}")
                elif j == i:
                    parts.append(rf"{{\c{hi}\fscx{sc}\fscy{sc}}}" + txt + rf"{{\c{base}\fscx100\fscy100}}")
                else:
                    parts.append(txt)
            lines.append(f"Dialogue: 0,{_t(start)},{_t(end)},Cap,,0,0,0,,{glow}{' '.join(parts)}")
    return hdr + "\n".join(lines) + "\n"


def has_devanagari(words: list[Word]) -> bool:
    return any(_DEVANAGARI.search(w.text) for w in words)


def write_ass(path: Path, words: list[Word], clip_start: float, width: int, height: int, cfg: CaptionSettings,
              with_cam: bool = False) -> Path:
    path.write_text(build_ass(words, clip_start, width, height, cfg, with_cam), encoding="utf-8")
    return path
