"""AssemblyAI backend: one upload per job (all candidate windows joined), words mapped back per clip."""
from __future__ import annotations

import io
import logging
import time
import wave

import httpx
import numpy as np

from .models import Candidate, Word

log = logging.getLogger(__name__)
API = "https://api.assemblyai.com/v2"
SR = 16000
GAP_S = 1.5  # silence between windows so words never straddle two clips


def _wav_bytes(pcm: np.ndarray) -> bytes:
    pcm16 = (np.clip(pcm, -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm16.tobytes())
    return buf.getvalue()


def transcribe_all(cands: list[Candidate], pcm: np.ndarray, api_key: str,
                   lang_hint: str | None = None, timeout_s: float = 900) -> bool:
    """Fill words/transcript/language for every candidate. Returns False if the service failed."""
    if not cands or not api_key:
        return False
    pieces, offsets, cursor = [], [], 0.0
    gap = np.zeros(int(GAP_S * SR), dtype=np.float32)
    for c in cands:
        seg = pcm[int(c.start_s * SR): int(c.end_s * SR)]
        offsets.append((cursor, cursor + len(seg) / SR, c))
        pieces += [seg, gap]
        cursor += len(seg) / SR + GAP_S
    audio = _wav_bytes(np.concatenate(pieces))
    h = {"authorization": api_key}
    try:
        with httpx.Client(timeout=120) as cl:
            up = cl.post(f"{API}/upload", headers=h, content=audio)
            up.raise_for_status()
            body: dict = {"audio_url": up.json()["upload_url"],
                          "speech_models": ["universal-3-pro", "universal-2"], "punctuate": True}
            hint = (lang_hint or "").split("-")[0].lower()
            if hint in {"en", "hi"}:
                body["language_code"] = hint
            else:
                body["language_detection"] = True
            r = cl.post(f"{API}/transcript", headers=h, json=body)
            r.raise_for_status()
            tid = r.json()["id"]
            t0 = time.monotonic()
            while True:
                d = cl.get(f"{API}/transcript/{tid}", headers=h).json()
                if d["status"] in ("completed", "error"):
                    break
                if time.monotonic() - t0 > timeout_s:
                    raise TimeoutError("AssemblyAI took too long")
                time.sleep(3)
        if d["status"] == "error":
            raise RuntimeError(d.get("error"))
    except Exception as e:
        log.warning("AssemblyAI failed, falling back: %s", e)
        return False
    lang = d.get("language_code")
    for c in cands:
        c.words, c.language = [], lang
    for w in d.get("words") or []:
        t = w["start"] / 1000.0
        for a, b, c in offsets:
            if a <= t < b:
                c.words.append(Word(round(c.start_s + t - a, 3),
                                    round(c.start_s + min(w["end"] / 1000.0, b) - a, 3), w["text"]))
                break
    for c in cands:
        c.transcript = " ".join(w.text for w in c.words)
    return True
