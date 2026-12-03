"""Mistral client with a polite rate limiter, used for judging clips (text-only batches)."""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import httpx

from .config import Settings
from .models import Candidate

log = logging.getLogger(__name__)

RUBRIC = """You judge moments cut from a gaming/entertainment live stream for YouTube Shorts.
Score each clip 0-10 on how likely a stranger would watch it to the end and share it:
 - 9-10: unmistakable viral moment (huge reaction, clear funny/shocking/skillful event, self-contained)
 - 7-8: strong, entertaining, easy to follow without context
 - 5-6: okay but needs context or has a slow start
 - 0-4: dead air, setup only, chatter, menu/loading, or cut mid-sentence
Judge the TRANSCRIPT plus the detector signals. The clip starts ~28 s before the peak, so a good clip has a
quick setup and a payoff at the end. Penalise rambling, silence, and moments that only make sense with context.
Write the title in the SAME language/style as the streamer: English for English streams;
Hinglish in Roman script (e.g. "Bhai ye kya ho gaya") for Hindi/Hinglish streams. Max 70 characters, no quotes.
Return ONLY JSON: {"clips":[{"id":<int>,"score":<number>,"title":<string>,"reason":<short string>,"tags":[<up to 4 hashtags without #>]}]}"""


class RateLimiter:
    def __init__(self, per_minute: int):
        self.interval = 60.0 / max(1, per_minute)
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            gap = self._last + self.interval - now
            if gap > 0:
                time.sleep(gap)
            self._last = time.monotonic()


_LIMITERS: dict[str, RateLimiter] = {}


class MistralJudge:
    def __init__(self, settings: Settings):
        self.s = settings
        # one limiter per API key, shared by every job (the free tier limit is per key)
        self.limiter = _LIMITERS.setdefault(settings.mistral_api_key[-6:],
                                            RateLimiter(settings.score.llm_requests_per_minute))
        self.enabled = bool(settings.mistral_api_key)

    def _post(self, payload: dict) -> dict:
        headers = {"Authorization": f"Bearer {self.s.mistral_api_key}"}
        for attempt in range(5):
            self.limiter.wait()
            r = httpx.post(f"{self.s.mistral_base_url}/chat/completions", json=payload,
                           headers=headers, timeout=90)
            if r.status_code == 429:
                time.sleep(min(60, 15 * (attempt + 1)))
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError("Mistral rate limit not clearing after retries")

    def chat_json(self, system: str, user: str, max_tokens: int = 1500, temperature: float = 0.4) -> dict:
        """One JSON-mode request through the shared rate limiter. Raises on failure; callers decide the fallback."""
        if not self.enabled:
            raise RuntimeError("no Mistral key")
        payload = {"model": self.s.score.llm_model, "temperature": temperature, "max_tokens": max_tokens,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        text = self._post(payload)["choices"][0]["message"]["content"]
        return json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip())

    def romanize_words(self, words: list[str]) -> dict[str, str]:
        """Devanagari -> casual Roman Hinglish spelling, as used in YouTube comments."""
        prompt = ("Transliterate each Hindi word into casual Roman-script Hinglish as Indian YouTubers write it "
                  "(e.g. क्या->kya, भाई->bhai, गाड़ी->gaadi, नहीं->nahi, है->hai). English words written in "
                  "Devanagari go back to normal English spelling (e.g. गेम->game). Return ONLY JSON "
                  '{"map": {"<word>": "<roman>"}} with every input word.')
        payload = {"model": self.s.score.llm_model, "temperature": 0, "max_tokens": 6000,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": prompt},
                                {"role": "user", "content": json.dumps(words, ensure_ascii=False)}]}
        try:
            data = self._post(payload)
            text = data["choices"][0]["message"]["content"]
            m = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()).get("map", {})
            return {k: str(v).strip() for k, v in m.items() if isinstance(v, (str, int)) and str(v).strip()}
        except Exception as e:
            log.warning("LLM romanization failed: %s", e)
            return {}

    def score_batch(self, cands: list[Candidate], channel: str, title: str,
                    examples: list[dict] | None = None, _depth: int = 0) -> None:
        """Fill llm_* fields in place. On any failure the candidates keep llm_score=None.

        `examples` are the reviewer's past verdicts (feedback.Learner.examples); without them the request is
        exactly the original one.
        """
        if not self.enabled or not cands:
            return
        items = []
        for i, c in enumerate(cands):
            items.append({"id": i, "language": c.language, "length_s": round(c.end_s - c.start_s),
                          "detector_signals": c.reasons, "transcript": c.transcript[:1500] or "(no speech)"})
        user = f"Stream: {title} (channel: {channel})\nClips:\n" + json.dumps(items, ensure_ascii=False)
        if examples:
            try:
                user = ("The person reviewing these clips approved or rejected these earlier ones. Score the new "
                        "clips the way THEY would, using the rubric as the baseline:\n"
                        + json.dumps(examples, ensure_ascii=False)[:4000] + "\n\n" + user)
            except (TypeError, ValueError) as e:
                log.warning("could not add reviewer examples, judging without them: %s", e)
                examples = None
        payload = {"model": self.s.score.llm_model, "temperature": 0.2, "max_tokens": 1400,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": RUBRIC}, {"role": "user", "content": user}]}
        try:
            data = self._post(payload)
            text = data["choices"][0]["message"]["content"]
            text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
            parsed = json.loads(text)
        except Exception as e:
            # broken/truncated JSON or a timeout: smaller requests usually succeed, so split and retry
            if _depth < 3 and len(cands) > 1:
                log.warning("LLM scoring failed for a batch of %d (%s); retrying in halves", len(cands), e)
                half = (len(cands) + 1) // 2
                self.score_batch(cands[:half], channel, title, examples, _depth + 1)
                self.score_batch(cands[half:], channel, title, examples, _depth + 1)
            elif _depth < 2:
                log.warning("LLM scoring failed for one clip (%s); retrying once", e)
                self.score_batch(cands, channel, title, examples, 2)
            else:
                log.warning("LLM scoring failed, %d clip(s) keep no AI verdict: %s", len(cands), e)
            return
        for row in parsed.get("clips", []):
            try:
                c = cands[int(row["id"])]
                c.llm_score = max(0.0, min(10.0, float(row["score"])))
                c.llm_title = str(row.get("title", ""))[:90] or None
                c.llm_reason = str(row.get("reason", ""))[:240] or None
                c.llm_tags = [str(t).lstrip("#") for t in row.get("tags", [])][:4]
                c.fewshot = bool(examples)
            except (KeyError, ValueError, IndexError):
                continue
