"""Fuse audio / chat / heatmap signals into candidate moments."""
from __future__ import annotations

import numpy as np

from .config import DetectSettings
from .models import Candidate
from .signals import audio as sig_audio
from .signals import chat as sig_chat
from .signals import heatmap as sig_heat


def _spread_chat(ratio: np.ndarray, bucket_s: float, total_s: int, delay_s: float,
                 spike_ratio: float) -> tuple[np.ndarray, np.ndarray]:
    """Per-second chat excitement (0..~2) and the raw ratio, shifted back by the chat delay."""
    sec = np.zeros(total_s)
    raw = np.zeros(total_s)
    for b, r in enumerate(ratio):
        if r <= 0:
            continue
        # a bucket's messages describe the bucket's start minus the reaction delay
        a = int(max(0, b * bucket_s - delay_s))
        z = int(min(total_s, a + bucket_s))
        v = r / spike_ratio
        sec[a:z] = np.maximum(sec[a:z], v)
        raw[a:z] = np.maximum(raw[a:z], r)
    return sec, raw


def build_timeline(total_s: int, cfg: DetectSettings, audio_db: np.ndarray | None,
                   chat_msgs: list[tuple[float, str]] | None,
                   heatmap: list[dict[str, float]] | None) -> dict[str, np.ndarray]:
    """Return per-second arrays: audio, chat, heat (normalised ~0..2) and fused."""
    audio = np.zeros(total_s)
    audio_db_excess = np.zeros(total_s)
    if audio_db is not None and len(audio_db):
        ex = sig_audio.audio_excess_db(audio_db, cfg.audio_baseline_s, cfg.audio_window_s)
        n = min(total_s, len(ex))
        audio_db_excess[:n] = ex[:n]
        audio = audio_db_excess / cfg.audio_jump_db

    chat = np.zeros(total_s)
    chat_ratio = np.zeros(total_s)
    if chat_msgs:
        counts, hype = sig_chat.bucketize(chat_msgs, total_s, cfg.chat_bucket_s)
        ratio = sig_chat.chat_spike_ratio(counts, hype, cfg.chat_baseline_s, cfg.chat_bucket_s,
                                          cfg.chat_min_messages)
        chat, chat_ratio = _spread_chat(ratio, cfg.chat_bucket_s, total_s, cfg.chat_delay_s,
                                        cfg.chat_spike_ratio)

    heat = np.zeros(total_s)
    if heatmap:
        h = sig_heat.heatmap_to_seconds(heatmap, total_s)
        # only the above-average part of the heatmap is informative
        heat = np.clip((h - np.median(h)) / max(1e-6, 1 - np.median(h)), 0, 1) * 1.5

    fused = cfg.w_audio * np.clip(audio, 0, 2) + cfg.w_chat * np.clip(chat, 0, 2) + cfg.w_heatmap * heat
    fused[: int(cfg.warmup_s)] = 0  # baselines are not trustworthy yet
    return {"audio": audio, "audio_db": audio_db_excess, "chat": chat, "chat_ratio": chat_ratio,
            "heat": heat, "fused": fused}


def pick_candidates(tl: dict[str, np.ndarray], cfg: DetectSettings, total_s: int,
                    min_fused: float | None = None) -> list[Candidate]:
    """Greedy non-maximum suppression over the fused timeline."""
    fused = tl["fused"].copy()
    ceiling = cfg.w_audio * 2 + cfg.w_chat * 2 + cfg.w_heatmap * 1.5
    cands: list[Candidate] = []
    while len(cands) < cfg.max_candidates:
        p = int(np.argmax(fused))
        v = float(fused[p])
        if v < (cfg.min_strength if min_fused is None else min_fused):
            break
        start = max(0.0, p - cfg.pre_s)
        end = min(float(total_s), p + cfg.post_s)
        comps = {k: float(tl[k][max(0, p - 8): p + 3].max()) for k in ("audio", "chat", "heat")}
        reasons = []
        db = float(tl["audio_db"][max(0, p - 8): p + 3].max())
        if db >= 6:
            reasons.append(f"voice/game audio +{db:.0f} dB over normal")
        cr = float(tl["chat_ratio"][max(0, p - 8): p + 3].max())
        if cr >= 1.5:
            reasons.append(f"chat {cr:.1f}x normal rate")
        if comps["heat"] > 0.2:
            reasons.append(f"'most replayed' {comps['heat'] / 1.5:.0%}")
        cands.append(Candidate(
            peak_s=float(p), start_s=start, end_s=end,
            signal_score=round(min(10.0, 10.0 * v / ceiling * 1.8), 2),
            reasons=reasons or ["weak combined signal"], components=comps))
        lo, hi = int(max(0, p - cfg.min_gap_s)), int(min(len(fused), p + cfg.min_gap_s))
        fused[lo:hi] = 0
    cands.sort(key=lambda c: c.peak_s)
    return cands
