"""Sentence-exact clip edges: the AI judge picks the first and last sentence of each clip, and this module checks
the answer before using it. A clip then starts at its setup and ends after its payoff, never mid-sentence.

The transcript is split into numbered units (sentences, or shorter pieces at long pauses); the judge's reply names
a start and an end unit. The pick is used only if it still holds the peak and fits the length limits; otherwise the
clip keeps its detector window. (Idea from SheeshifyClipz; no code from it.)
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Candidate, Word

LEAD_S = 0.15    # start a hair before the first word
TAIL_S = 0.45    # and let the last word ring out
MAX_UNIT_WORDS = 14
PAUSE_S = 0.8


@dataclass
class Unit:
    id: int
    start: float
    end: float
    text: str


def units(words: list[Word]) -> list[Unit]:
    """Words → sentence units: a unit ends at . ? ! , at a pause, or when it gets long."""
    out: list[Unit] = []
    cur: list[Word] = []

    def close() -> None:
        if cur:
            out.append(Unit(len(out), cur[0].start, cur[-1].end, " ".join(w.text for w in cur)))
            cur.clear()

    for w in words:
        if cur and (w.start - cur[-1].end > PAUSE_S or len(cur) >= MAX_UNIT_WORDS):
            close()
        cur.append(w)
        if w.text.rstrip("\"')»").endswith((".", "?", "!", "।")):
            close()
    close()
    return out


def for_prompt(c: Candidate, us: list[Unit], max_chars: int) -> list[dict]:
    """Units as the judge sees them: id, seconds from the clip start, text (cut to fit the budget)."""
    rows, used = [], 0
    for u in us:
        text = u.text[: max(20, max_chars - used)]
        rows.append({"u": u.id, "t": round(u.start - c.start_s, 1), "text": text})
        used += len(text)
        if used >= max_chars:
            break
    return rows


def apply(c: Candidate, us: list[Unit], start_unit: object, end_unit: object, min_len: float,
          max_len: float) -> bool:
    """Move the clip's edges to the chosen units if the pick is sound. Returns whether it moved."""
    try:
        a, b = us[int(start_unit)], us[int(end_unit)]  # type: ignore[call-overload]
    except (TypeError, ValueError, IndexError):
        return False
    if int(start_unit) < 0 or int(end_unit) < 0 or b.id < a.id:  # type: ignore[call-overload]
        return False
    start = max(c.start_s, a.start - LEAD_S)
    end = min(c.end_s, b.end + TAIL_S)
    if not (min_len <= end - start <= max_len and start <= c.peak_s <= end):
        return False
    c.start_s, c.end_s = round(start, 2), round(end, 2)
    c.words = [w for w in c.words if w.start >= start - 0.05 and w.end <= end + 0.05]
    c.transcript = " ".join(w.text for w in c.words)
    c.edges = "sentences"
    return True
