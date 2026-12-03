"""Audio excitement: sudden loudness vs the streamer's own rolling baseline."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np


def load_pcm(path: Path, sr: int = 16000) -> np.ndarray:
    """Decode any media file to mono float32 PCM via ffmpeg."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def rms_db(pcm: np.ndarray, sr: int, window_s: float = 1.0) -> np.ndarray:
    """RMS level in dBFS per window."""
    n = int(sr * window_s)
    if len(pcm) < n:
        return np.array([])
    frames = len(pcm) // n
    x = pcm[: frames * n].reshape(frames, n)
    rms = np.sqrt(np.mean(x * x, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def rolling_baseline(x: np.ndarray, win: int) -> np.ndarray:
    """Causal rolling median. Robust to the very peaks we are hunting."""
    out = np.empty_like(x, dtype=np.float64)
    for i in range(len(x)):
        lo = max(0, i - win)
        seg = x[lo:i] if i > 0 else x[:1]
        out[i] = np.median(seg) if len(seg) else x[i]
    return out


def audio_excess_db(db: np.ndarray, baseline_s: float, window_s: float,
                    min_sustain_s: float = 0.3) -> np.ndarray:
    """How many dB above the rolling baseline each second is, with short blips suppressed."""
    if len(db) == 0:
        return db
    base = rolling_baseline(db, int(baseline_s / window_s))
    excess = np.clip(db - base, 0, None)
    k = max(1, int(round(min_sustain_s / window_s)))
    if k > 1:  # require the jump to hold for k windows
        kernel = np.ones(k)
        sustained = np.convolve((excess > 0).astype(float), kernel, mode="same") >= k
        excess = excess * sustained
    return excess
