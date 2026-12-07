"""Plain data shapes shared across the pipeline."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class SourceInfo:
    url: str
    video_id: str
    title: str
    channel: str
    is_live: bool
    duration_s: float | None
    language: str | None            # ISO-ish hint from the platform, may be None
    heatmap: list[dict[str, float]] = field(default_factory=list)
    has_chat_replay: bool = False
    extractor: str = "youtube"
    started_at: float | None = None  # unix time a live stream started (for its already-aired part)


@dataclass
class Word:
    start: float
    end: float
    text: str


@dataclass
class Candidate:
    peak_s: float                   # moment the excitement peaks (stream time)
    start_s: float
    end_s: float
    signal_score: float             # 0-10 from detectors
    reasons: list[str] = field(default_factory=list)
    components: dict[str, float] = field(default_factory=dict)
    transcript: str = ""
    words: list[Word] = field(default_factory=list)
    language: str | None = None
    llm_score: float | None = None
    llm_title: str | None = None
    llm_reason: str | None = None
    llm_tags: list[str] = field(default_factory=list)
    final_score: float | None = None
    decision: str = "pending"       # pending | keep | drop
    clip_path: str | None = None
    explore: bool = False           # rendered although below the threshold, to learn from (see feedback.py)
    scorer_version: int = 0         # 0 = the plain rule; >0 = a learned model version
    fewshot: bool = False           # the AI judge saw the reviewer's past verdicts
    yt_title: str | None = None     # YouTube title (titles.py); llm_title stays as the short on-screen hook
    title_options: list[str] = field(default_factory=list)
    edges: str = "window"           # window = the detector's fixed window; sentences = edges.py moved it

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
