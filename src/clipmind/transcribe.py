"""Local word-level transcription (faster-whisper) of candidate windows only."""
from __future__ import annotations

import logging
import threading

import numpy as np

from .config import WhisperSettings
from .gpu import cuda_available, preload_cuda_libs
from .models import Candidate, Word

log = logging.getLogger(__name__)
SR = 16000

# Nudges Whisper to write Hindi in Roman script (Hinglish) instead of Devanagari.
HINGLISH_PROMPT = "Yaar ye kya hai bhai, are bhai ye toh next level hai, chalo dekhte hain kya hota hai."

_lock = threading.Lock()
_model = None
_model_key: tuple | None = None


def _get_model(cfg: WhisperSettings):
    global _model, _model_key
    with _lock:
        key = (cfg.model, cfg.device, cfg.compute_type)
        if _model is not None and _model_key == key:
            return _model
        from faster_whisper import WhisperModel
        preload_cuda_libs()
        device = cfg.device if cfg.device != "auto" else ("cuda" if cuda_available() else "cpu")
        compute = cfg.compute_type if cfg.compute_type != "auto" else (
            "int8_float16" if device == "cuda" else "int8")
        log.info("loading whisper %s on %s (%s)", cfg.model, device, compute)
        _model = WhisperModel(cfg.model, device=device, compute_type=compute)
        _model_key = key
        return _model


def free_model() -> None:
    """Release GPU memory (the 4 GB card is shared with rendering)."""
    global _model, _model_key
    with _lock:
        _model = None
        _model_key = None
    import gc
    gc.collect()


def whisper_lang(hint: str | None) -> str | None:
    """Map the platform's language hint to a Whisper code; None lets Whisper detect."""
    if not hint:
        return None
    h = hint.lower().split("-")[0]
    return h if h in {"en", "hi"} else None


def transcribe_candidate(cand: Candidate, pcm: np.ndarray, cfg: WhisperSettings,
                         lang_hint: str | None = None) -> Candidate:
    """Fill transcript/words/language on a candidate from the full-stream PCM."""
    a, b = int(cand.start_s * SR), int(cand.end_s * SR)
    seg = pcm[a:b]
    if len(seg) < SR:
        return cand
    model = _get_model(cfg)
    lang = whisper_lang(lang_hint)
    segments, info = model.transcribe(
        seg, language=lang, beam_size=cfg.beam_size, word_timestamps=True,
        vad_filter=True, condition_on_previous_text=False, temperature=0.0,
        no_repeat_ngram_size=3,
        initial_prompt=HINGLISH_PROMPT if lang == "hi" else None)
    words: list[Word] = []
    for s in segments:
        for w in (s.words or []):
            t = w.word.strip()
            if t:
                words.append(Word(round(cand.start_s + w.start, 3), round(cand.start_s + w.end, 3), t))
    cand.words = words
    cand.transcript = " ".join(w.text for w in words)
    cand.language = lang or info.language
    return cand


def transcribe_candidates(cands: list[Candidate], pcm, settings, lang_hint: str | None = None) -> str:
    """Transcribe all candidates with the configured backend; fall back to local Whisper.

    Returns the backend that produced the words.
    """
    from . import stt_assemblyai
    if settings.transcriber == "assemblyai" and settings.assemblyai_api_key:
        if stt_assemblyai.transcribe_all(cands, pcm, settings.assemblyai_api_key, lang_hint):
            return "assemblyai"
    for c in cands:
        transcribe_candidate(c, pcm, settings.whisper, lang_hint)
    free_model()
    return "whisper"
