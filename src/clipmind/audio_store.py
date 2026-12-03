"""Random access to a long mono 16 kHz wav without loading it into RAM (a 10 h stream is ~1.1 GB)."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 16000


class WavPcm:
    def __init__(self, path: Path):
        self.path = path
        with wave.open(str(path), "rb") as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != SR:
                raise ValueError("expected mono 16-bit 16 kHz wav")
            self.n = w.getnframes()

    def __len__(self) -> int:
        return self.n

    @property
    def duration_s(self) -> float:
        return self.n / SR

    def read(self, start_s: float, end_s: float) -> np.ndarray:
        a = max(0, int(start_s * SR))
        b = min(self.n, int(end_s * SR))
        if b <= a:
            return np.zeros(0, dtype=np.float32)
        with wave.open(str(self.path), "rb") as w:
            w.setpos(a)
            raw = w.readframes(b - a)
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0

    def __getitem__(self, sl: slice) -> np.ndarray:  # sample-index slicing, used by STT backends
        return self.read((sl.start or 0) / SR, (sl.stop if sl.stop is not None else self.n) / SR)

    def rms_db(self, window_s: float = 1.0, chunk_s: float = 600.0) -> np.ndarray:
        """Per-window loudness for the whole file, streamed in chunks."""
        out = []
        t = 0.0
        n = int(SR * window_s)
        while t < self.duration_s:
            x = self.read(t, t + chunk_s)
            k = len(x) // n
            if k:
                fr = x[: k * n].reshape(k, n)
                out.append(20 * np.log10(np.sqrt(np.mean(fr * fr, axis=1) + 1e-12) + 1e-9))
            t += chunk_s
        return np.concatenate(out) if out else np.zeros(0)


class RawPcm:
    """Append-only raw int16 mono 16 kHz file for live sessions; same read API as WavPcm."""

    def __init__(self, path: Path):
        self.path = path
        path.touch()

    @property
    def n(self) -> int:
        return self.path.stat().st_size // 2

    def __len__(self) -> int:
        return self.n

    @property
    def duration_s(self) -> float:
        return self.n / SR

    def write_at(self, start_s: float, samples: np.ndarray) -> None:
        """Write samples at stream time start_s, zero-filling any gap before it."""
        pos = int(start_s * SR)
        cur = self.n
        data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        with self.path.open("r+b") as f:
            if pos > cur:
                f.seek(cur * 2)
                f.write(b"\x00\x00" * (pos - cur))
            f.seek(max(0, pos) * 2)
            f.write(data)

    def read(self, start_s: float, end_s: float) -> np.ndarray:
        a = max(0, int(start_s * SR))
        b = min(self.n, int(end_s * SR))
        if b <= a:
            return np.zeros(0, dtype=np.float32)
        with self.path.open("rb") as f:
            f.seek(a * 2)
            raw = f.read((b - a) * 2)
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0

    def __getitem__(self, sl: slice) -> np.ndarray:
        return self.read((sl.start or 0) / SR, (sl.stop if sl.stop is not None else self.n) / SR)
