"""Combine detector strength and LLM judgement into one 0-10 score and a keep/drop decision.

This is the plain rule. The learned scorer (feedback.py) starts from it and shares `apply_guards`.
"""
from __future__ import annotations

from .config import ScoreSettings
from .models import Candidate


def finalize(c: Candidate, cfg: ScoreSettings) -> Candidate:
    if c.llm_score is not None:
        c.final_score = round(cfg.w_signal * c.signal_score + cfg.w_llm * c.llm_score, 2)
    else:
        # no LLM verdict: lean on signals but do not let them alone clear the bar
        c.final_score = round(c.signal_score * 0.85, 2)
    c.scorer_version = 0
    return apply_guards(c, cfg)


def apply_guards(c: Candidate, cfg: ScoreSettings) -> Candidate:
    """Rules no learned weight may override, then the keep/drop decision."""
    # a clip with no speech and no strong signal is dead air whatever the score says
    if not c.transcript and c.signal_score < 5:
        c.final_score = min(c.final_score or 0.0, cfg.threshold - 0.5)
    c.decision = "keep" if (c.final_score or 0.0) >= cfg.threshold else "drop"
    return c
