"""AI client (any provider in providers.py) with a polite shared rate limiter, used for judging clips, writing
titles and romanizing Hindi. Every request is text in, JSON out."""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import httpx

from . import edges
from .config import Settings, fill
from .models import Candidate
from .providers import Resolved, resolve

log = logging.getLogger(__name__)

REPLY_FORMAT = """Return ONLY JSON: {"clips":[{"id":<int>,"score":<number>,"title":<string>,"reason":<short string>,"tags":[<up to 4 hashtags without #>]}]}"""
EDGES_RULE = """EDGES: each clip's speech is given as numbered units ("u", "t" = seconds from the clip start). Also pick
start_unit and end_unit: the clip should start at the first unit of the setup (no dead air or unrelated talk before
it) and end right after the payoff or reaction. The clip must include the moment at peak_at_s and should last
{min_len}-{max_len} s. If the whole window is right, use the first and last unit."""
REPLY_FORMAT_EDGES = """Return ONLY JSON: {"clips":[{"id":<int>,"score":<number>,"start_unit":<int>,"end_unit":<int>,"title":<string>,"reason":<short string>,"tags":[<up to 4 hashtags without #>]}]}"""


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


def limiter_for(s: Settings) -> RateLimiter:
    """The shared limiter for this provider and key, at the currently configured rate."""
    r = resolve(s)
    lim = _LIMITERS.setdefault(f"{r.name}:{r.key[-6:]}", RateLimiter(r.rpm))
    lim.interval = 60.0 / max(1, r.rpm)
    return lim


def parse_json(text: str) -> dict:
    """The JSON object in a reply, also when the model wrapped it in a code fence or a sentence."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        a, b = text.find("{"), text.rfind("}")
        if a < 0 or b <= a:
            raise
        out = json.loads(text[a:b + 1])
    if not isinstance(out, dict):
        raise TypeError("reply is not a JSON object")
    return out


class LLMJudge:
    def __init__(self, settings: Settings):
        self.s = settings
        self.p: Resolved = resolve(settings)
        # one limiter per provider and key, shared by every job (free-tier limits are per key)
        self.limiter = limiter_for(settings)
        self.enabled = self.p.ready

    def rubric(self) -> str:
        """The user-editable judging guidelines plus the reply format the parser relies on."""
        d = self.s.detect
        guidance = fill(self.s.score.judge_guidance, pre_s=round(d.pre_s))
        if d.smart_edges:
            return (guidance + "\n" + fill(EDGES_RULE, min_len=round(d.min_len_s), max_len=round(d.max_len_s))
                    + "\n" + REPLY_FORMAT_EDGES)
        return guidance + "\n" + REPLY_FORMAT

    def _request(self, system: str, user: str, max_tokens: int, temperature: float,
                 json_mode: bool) -> httpx.Response:
        p = self.p
        if p.provider.style == "anthropic":
            # temperature is left at the model's default: newer Claude models refuse some sampling settings
            return httpx.post(f"{p.base_url}/messages", timeout=120, json={
                "model": p.model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": user}]},
                headers={"x-api-key": p.key, "anthropic-version": "2023-06-01"})
        payload: dict = {"model": p.model, "temperature": temperature, "max_tokens": max_tokens,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {p.key}"} if p.key else {}
        return httpx.post(f"{p.base_url}/chat/completions", json=payload, headers=headers, timeout=120)

    def _complete(self, system: str, user: str, max_tokens: int, temperature: float) -> str:
        """One request through the shared limiter, with waits on rate limits. Returns the reply text."""
        json_mode = self.p.provider.json_mode
        for attempt in range(5):
            self.limiter.wait()
            r = self._request(system, user, max_tokens, temperature, json_mode)
            if r.status_code == 429:
                time.sleep(min(60, 15 * (attempt + 1)))
                continue
            if r.status_code == 400 and json_mode and "response_format" in r.text:
                json_mode = False  # a model without JSON mode: the prompt still asks for JSON only
                continue
            r.raise_for_status()
            d = r.json()
            if self.p.provider.style == "anthropic":
                return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
            return d["choices"][0]["message"]["content"] or ""
        raise RuntimeError(f"{self.p.provider.label} rate limit not clearing after retries")

    def chat_json(self, system: str, user: str, max_tokens: int = 1500, temperature: float = 0.4) -> dict:
        """One JSON request through the shared rate limiter. Raises on failure; callers decide the fallback."""
        if not self.enabled:
            raise RuntimeError(f"no {self.p.provider.label} key")
        return parse_json(self._complete(system, user, max_tokens, temperature))

    def romanize_words(self, words: list[str]) -> dict[str, str]:
        """Devanagari -> casual Roman Hinglish spelling, as used in YouTube comments."""
        prompt = ("Transliterate each Hindi word into casual Roman-script Hinglish as Indian YouTubers write it "
                  "(e.g. क्या->kya, भाई->bhai, गाड़ी->gaadi, नहीं->nahi, है->hai). English words written in "
                  "Devanagari go back to normal English spelling (e.g. गेम->game). Return ONLY JSON "
                  '{"map": {"<word>": "<roman>"}} with every input word.')
        try:
            m = self.chat_json(prompt, json.dumps(words, ensure_ascii=False), max_tokens=6000, temperature=0).get("map", {})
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
        smart = self.s.detect.smart_edges
        unit_lists = [edges.units(c.words) if smart else [] for c in cands]
        for i, c in enumerate(cands):
            item: dict = {"id": i, "language": c.language, "length_s": round(c.end_s - c.start_s),
                          "detector_signals": c.reasons}
            if unit_lists[i]:
                item["peak_at_s"] = round(c.peak_s - c.start_s, 1)
                item["units"] = edges.for_prompt(c, unit_lists[i], 1500)
            else:
                item["transcript"] = c.transcript[:1500] or "(no speech)"
            items.append(item)
        user = f"Stream: {title} (channel: {channel})\nClips:\n" + json.dumps(items, ensure_ascii=False)
        if examples:
            try:
                user = ("The person reviewing these clips approved or rejected these earlier ones. Score the new "
                        "clips the way THEY would, using the rubric as the baseline:\n"
                        + json.dumps(examples, ensure_ascii=False)[:4000] + "\n\n" + user)
            except (TypeError, ValueError) as e:
                log.warning("could not add reviewer examples, judging without them: %s", e)
                examples = None
        try:
            parsed = self.chat_json(self.rubric(), user, max_tokens=1400, temperature=0.2)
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
                if unit_lists[int(row["id"])] and "start_unit" in row:
                    edges.apply(c, unit_lists[int(row["id"])], row.get("start_unit"), row.get("end_unit"),
                                self.s.detect.min_len_s, self.s.detect.max_len_s)
            except (KeyError, ValueError, IndexError):
                continue


MistralJudge = LLMJudge  # the name it had when Mistral was the only provider
