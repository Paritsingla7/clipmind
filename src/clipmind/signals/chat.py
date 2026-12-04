"""Chat excitement: message-rate spikes plus hype keywords, per time bucket."""
from __future__ import annotations

import re

import numpy as np

HYPE = re.compile(
    r"\b(clip it|clip that|clip|lol+|lmao+|lmfao|omg+|wtf+|bruh+|pog+|poggers|kekw|lul|"
    r"no way|insane|crazy|let'?s go+|w+tf|sheesh|holy|dead|rip|haha+|hahaha+|"
    r"bhai+|are+ bhai|kya baat|pagal|zabardast|jabardast|mast|op|gg)\b", re.IGNORECASE)
EMOJI = re.compile("[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F900-\U0001F9FF\U0001FA70-\U0001FAFF]")


def bucketize(messages: list[tuple[float, str]], total_s: float, bucket_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (message_count, hype_weighted_count) per bucket."""
    n = int(np.ceil(total_s / bucket_s)) if total_s > 0 else 0
    counts = np.zeros(n)
    hype = np.zeros(n)
    for t, text in messages:
        b = int(t // bucket_s)
        if 0 <= b < n:
            counts[b] += 1
            w = 1.0
            if HYPE.search(text):
                w += 1.0
            if EMOJI.search(text):
                w += 0.3
            hype[b] += w
    return counts, hype


def chat_spike_ratio(counts: np.ndarray, hype: np.ndarray, baseline_s: float, bucket_s: float,
                     min_messages: int) -> np.ndarray:
    """Ratio of hype-weighted rate to the rolling median rate (>=2.5 means a spike)."""
    win = max(3, int(baseline_s / bucket_s))
    ratio = np.zeros(len(hype))
    for i in range(len(hype)):
        lo = max(0, i - win)
        hist = hype[lo:i]
        base = max(np.median(hist), 1.0) if len(hist) else 1.0
        if counts[i] >= min_messages:
            ratio[i] = hype[i] / base
    return ratio
