"""Learning from Approve/Reject. Design and reasoning: docs/feedback-loop.md.

The scorer is a Bayesian (MAP) logistic regression whose prior is the hand-tuned rule
    final = w_signal * signal + w_llm * AI
so with no labels it reproduces the rule exactly, and every label moves it only as far as the evidence allows.
Scores keep their 0-10 meaning: final = T + z / k, where z is the model's logit.
Nothing here may break a job: every public entry point falls back to the plain rule.
"""
from __future__ import annotations

import hashlib
import logging
import math
import random
import threading
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import FeedbackSettings, ScoreSettings, Settings
from .models import Candidate, Word
from .store import Store

log = logging.getLogger(__name__)

# fixed scales: a weight means the same thing whatever data it was trained on
FEATURES = ["bias", "signal", "ai", "audio", "chat", "heat", "speech", "words_per_s", "length", "hindi", "ai_missing"]
_IX = {n: i for i, n in enumerate(FEATURES)}
MONOTONE = ("signal", "ai")  # more signal or a better AI verdict may never lower a score


# ---------------------------------------------------------------- features
def feature_vector(signal: float, ai: float | None, comps: dict[str, float] | None, transcript: str,
                   n_words: int, length_s: float, language: str | None) -> np.ndarray:
    comps = comps or {}
    ai_missing = ai is None
    if ai is None:  # the rule scores a clip without AI verdict as 0.85 x signal: 0.4 s + 0.6 a = 0.85 s
        ai = 0.75 * signal
    length_s = max(1.0, float(length_s))
    return np.array([
        1.0,
        float(signal) / 10.0,
        float(ai) / 10.0,
        min(2.0, max(0.0, float(comps.get("audio", 0.0)))) / 2.0,
        min(2.0, max(0.0, float(comps.get("chat", 0.0)))) / 2.0,
        min(1.5, max(0.0, float(comps.get("heat", 0.0)))) / 1.5,
        1.0 if (transcript or "").strip() else 0.0,
        min(4.0, n_words / length_s) / 4.0,
        min(120.0, length_s) / 60.0,
        1.0 if (language or "").startswith("hi") else 0.0,
        1.0 if ai_missing else 0.0,
    ])


def candidate_features(c: Candidate) -> np.ndarray:
    return feature_vector(c.signal_score, c.llm_score, c.components, c.transcript, len(c.words),
                          c.end_s - c.start_s, c.language)


def row_features(r: dict[str, Any]) -> np.ndarray:
    d = r.get("data") or {}
    return feature_vector(r["signal_score"] or 0.0, r.get("llm_score"), d.get("components"), r.get("transcript") or "",
                          len(d.get("words") or []), (r["end_s"] or 0) - (r["start_s"] or 0), r.get("language"))


def row_to_candidate(r: dict[str, Any]) -> Candidate:
    d = r.get("data") or {}
    return Candidate(peak_s=r["peak_s"], start_s=r["start_s"], end_s=r["end_s"], signal_score=r["signal_score"] or 0.0,
                     reasons=d.get("reasons") or [], components=d.get("components") or {},
                     transcript=r.get("transcript") or "",
                     words=[Word(**w) for w in d.get("words") or []], language=r.get("language"),
                     llm_score=r.get("llm_score"), llm_title=d.get("hook") or r.get("title"), llm_reason=r.get("reason"),
                     yt_title=r.get("title") if d.get("hook") else None, title_options=d.get("title_options") or [],
                     final_score=r.get("final_score"), decision=r.get("decision") or "",
                     explore=bool(d.get("explore")), scorer_version=int(d.get("scorer_version") or 0))


# ---------------------------------------------------------------- the model
@dataclass
class Model:
    """Logit z = w.x + channel_offset; final score = threshold + z / k."""
    w: np.ndarray
    k: float
    threshold: float
    channels: dict[str, float] = field(default_factory=dict)
    version: int = 0  # 0 = plain rule

    def z(self, x: np.ndarray, channel: str | None = None) -> float:
        return float(self.w @ x) + self.channels.get(channel or "", 0.0)

    def final(self, x: np.ndarray, channel: str | None = None) -> float:
        f = self.threshold + self.z(x, channel) / self.k
        if not math.isfinite(f):
            raise ValueError("non-finite score")
        return round(min(10.0, max(0.0, f)), 2)

    def to_json(self) -> dict[str, Any]:
        return {"features": FEATURES, "w": [round(float(v), 6) for v in self.w], "k": self.k,
                "threshold": self.threshold, "channels": {c: round(v, 6) for c, v in self.channels.items()}}

    @classmethod
    def from_json(cls, d: dict[str, Any], version: int) -> Model:
        if d.get("features") != FEATURES:
            raise ValueError("model was trained on a different feature set")
        w = np.asarray(d["w"], dtype=float)
        if w.shape != (len(FEATURES),) or not np.all(np.isfinite(w)):
            raise ValueError("bad weights")
        chans = {str(c): float(v) for c, v in (d.get("channels") or {}).items() if math.isfinite(float(v))}
        return cls(w=w, k=float(d["k"]), threshold=float(d["threshold"]), channels=chans, version=version)


def rule_model(score: ScoreSettings, fb: FeedbackSettings) -> Model:
    """The hand-tuned rule written as a logistic model: z = k (w_s * signal + w_a * AI - T)."""
    k = fb.prior_scale
    w = np.zeros(len(FEATURES))
    w[_IX["bias"]] = -k * score.threshold
    w[_IX["signal"]] = k * 10.0 * score.w_signal
    w[_IX["ai"]] = k * 10.0 * score.w_llm
    return Model(w=w, k=k, threshold=score.threshold)


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -35, 35)))


def fit(X: np.ndarray, y: np.ndarray, channels: list[str], prior: Model, fb: FeedbackSettings,
        iters: int = 50) -> Model:
    """MAP logistic regression around the prior (Newton steps), with signal/AI weights kept >= 0."""
    chan_names = sorted({c for c in channels if c})
    n, d = X.shape
    C = np.zeros((n, len(chan_names)))
    for i, c in enumerate(channels):
        if c:
            C[i, chan_names.index(c)] = 1.0
    A = np.hstack([X, C])
    mu = np.concatenate([prior.w, np.zeros(len(chan_names))])
    sd = np.concatenate([np.full(d, fb.prior_sd), np.full(len(chan_names), fb.channel_sd)])
    sd[_IX["bias"]] = fb.prior_sd * 2  # the overall bar may move more freely than any single feature
    prec = 1.0 / sd ** 2
    theta = mu.copy()
    fixed = np.zeros(len(theta), dtype=bool)
    for _ in range(3):  # projected Newton: pin monotone weights that want to go negative, refit the rest
        free = ~fixed
        for _ in range(iters):
            p = _sigmoid(A @ theta)
            g = A.T @ (p - y) + prec * (theta - mu)
            H = (A * (p * (1 - p))[:, None]).T @ A + np.diag(prec)
            step = np.zeros_like(theta)
            step[free] = np.linalg.solve(H[np.ix_(free, free)], g[free])
            theta -= step
            if np.max(np.abs(step)) < 1e-8:
                break
        neg = [_IX[f] for f in MONOTONE if theta[_IX[f]] < 0]
        if not neg:
            break
        for i in neg:
            theta[i], fixed[i] = 0.0, True
    w = theta[:d]
    chans = {c: float(theta[d + j]) for j, c in enumerate(chan_names)}
    return Model(w=w, k=prior.k, threshold=prior.threshold, channels=chans)


def _metrics(y: np.ndarray, z: np.ndarray) -> dict[str, float]:
    p = np.clip(_sigmoid(z), 1e-6, 1 - 1e-6)
    ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    n_pos, n_neg = int(y.sum()), int(len(y) - y.sum())
    if n_pos and n_neg:  # Mann-Whitney U with average ranks for ties
        order = np.argsort(z, kind="mergesort")
        ranks = np.empty(len(z))
        zs = z[order]
        i = 0
        while i < len(zs):
            j = i
            while j + 1 < len(zs) and zs[j + 1] == zs[i]:
                j += 1
            ranks[order[i:j + 1]] = (i + j) / 2 + 1
            i = j + 1
        auc = float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))
    else:
        auc = 0.5
    acc = float(np.mean((z >= 0) == (y == 1)))
    return {"log_loss": round(ll, 4), "auc": round(auc, 4), "accuracy": round(acc, 4)}


def cross_validate(X: np.ndarray, y: np.ndarray, channels: list[str], prior: Model, fb: FeedbackSettings,
                   seed: int = 7) -> dict[str, dict[str, float]]:
    """Repeated stratified k-fold: out-of-fold logits of the learned recipe vs the plain rule."""
    rng = np.random.default_rng(seed)
    learned, rule = [], []
    for _ in range(fb.cv_repeats):
        folds = np.zeros(len(y), dtype=int)
        for cls in (0, 1):
            idx = np.flatnonzero(y == cls)
            rng.shuffle(idx)
            folds[idx] = np.arange(len(idx)) % fb.cv_folds
        z = np.zeros(len(y))
        for f in range(fb.cv_folds):
            tr, te = folds != f, folds == f
            if not te.any():
                continue
            m = fit(X[tr], y[tr], [c for c, t in zip(channels, tr) if t], prior, fb)
            z[te] = [m.z(X[i], channels[i]) for i in np.flatnonzero(te)]
        learned.append(_metrics(y, z))
        rule.append(_metrics(y, np.array([prior.z(x) for x in X])))
    def avg(ms: list[dict]) -> dict:
        return {k: round(float(np.mean([m[k] for m in ms])), 4) for k in ms[0]}
    return {"learned": avg(learned), "rule": avg(rule)}


# ---------------------------------------------------------------- labels from views (posting.py reads them)
def view_labels(store: Store, fb: FeedbackSettings) -> dict[str, float]:
    """clip id -> 1.0 (did well) or 0.0 (a miss), from its views at `views_age_days`, ranked among your other
    posted clips of that age on the same platform. A platform counts once it has `views_min_posts` such clips;
    a clip posted to several platforms gets its average rank."""
    if not fb.learn_from_views:
        return {}
    age = str(fb.views_age_days)
    by_platform: dict[str, list[tuple[str, int]]] = {}
    for p in store.list_posts(status="posted"):
        v = (p["stats"].get("at_day") or {}).get(age)
        if v is not None:
            by_platform.setdefault(p["platform"], []).append((p["clip_id"], int(v)))
    ranks: dict[str, list[float]] = {}
    for items in by_platform.values():
        if len(items) < fb.views_min_posts:
            continue
        vals = [v for _, v in items]
        for cid, v in items:  # share of the others below it, ties counted half
            below, same = sum(x < v for x in vals), sum(x == v for x in vals) - 1
            ranks.setdefault(cid, []).append((below + 0.5 * same) / max(1, len(vals) - 1))
    cut = fb.views_miss_pct / 100
    return {cid: 1.0 if sum(r) / len(r) >= cut else 0.0 for cid, r in ranks.items()}


# ---------------------------------------------------------------- the learner (one per database)
class Learner:
    def __init__(self, store: Store, s: Settings):
        self.store, self.s = store, s
        self._lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._model: Model | None = None
        self.last_result: dict[str, Any] = {}

    def reconfigure(self, s: Settings) -> None:
        """New settings from the Settings page: the rule (and so the prior) may have changed."""
        with self._lock:
            self.s, self._model = s, None

    # ---- scoring
    def model(self) -> Model:
        """Active learned model, or the plain rule. Never raises."""
        with self._lock:
            if self._model is not None:
                return self._model
            rule = rule_model(self.s.score, self.s.feedback)
            m = rule
            if self.s.feedback.enabled:
                try:
                    row = self.store.active_model()
                    if row:
                        m = Model.from_json(row["model"], row["version"])
                except Exception as e:
                    log.warning("stored scorer unusable, using the plain rule: %s", e)
                    m = rule
            self._model = m
            return m

    def score(self, c: Candidate, channel: str | None) -> None:
        """Set final_score / decision / scorer_version on `c`, falling back to the rule on any problem."""
        from . import score as score_mod
        m = self.model()
        if m.version == 0:
            score_mod.finalize(c, self.s.score)
            return
        try:
            c.final_score = m.final(candidate_features(c), channel)
            c.scorer_version = m.version
        except Exception as e:
            log.warning("learned scorer failed on a clip, using the rule: %s", e)
            score_mod.finalize(c, self.s.score)
            return
        score_mod.apply_guards(c, self.s.score)

    # ---- training
    def dataset(self) -> tuple[np.ndarray, np.ndarray, list[str], list[dict[str, Any]]]:
        """Your verdicts, with how posted clips actually did in place of the verdict where that is known.
        Each row's label is in r["label"], and where it came from in r["label_source"] (review / views)."""
        learn = set(self.s.feedback.learn_reasons)
        views = view_labels(self.store, self.s.feedback)
        rows = [r for r in self.store.labeled_clips()
                if r["id"] in views or (r.get("review_reason") or "") in learn]
        have = {r["id"] for r in rows}
        rows += self.store.labeled_clips(sorted(set(views) - have))  # posted, then un-approved: views still count
        for r in rows:
            if r["id"] in views:
                r["label"], r["label_source"] = views[r["id"]], "views"
            else:
                r["label"], r["label_source"] = (1.0 if r["review"] == "approved" else 0.0), "review"
        if not rows:
            return np.zeros((0, len(FEATURES))), np.zeros(0), [], []
        X = np.vstack([row_features(r) for r in rows])
        y = np.array([r["label"] for r in rows])
        return X, y, [r.get("channel") or "" for r in rows], rows

    def status(self) -> dict[str, Any]:
        fb = self.s.feedback
        _, y, _, rows = self.dataset()
        n_pos, n = int(y.sum()), len(y)
        from_views = [r for r in rows if r["label_source"] == "views"]
        m = self.model()
        need = max(0, fb.min_labels - n, fb.min_per_class - n_pos, fb.min_per_class - (n - n_pos))
        active = self.store.active_model() if m.version else None
        return {"enabled": fb.enabled, "active_version": m.version, "labels": n, "approved": n_pos,
                "rejected": n - n_pos, "labels_needed": need, "from_views": len(from_views),
                "views_wins": sum(r["label"] == 1.0 for r in from_views),
                "active_metrics": active["metrics"] if active else None, "last": self.last_result,
                "models": [{k: r[k] for k in ("version", "created", "status", "n_labels", "n_pos", "metrics", "note")}
                           for r in self.store.list_models()]}

    def notify(self) -> None:
        """A label changed: retrain after a quiet period (a burst of clicks makes one model)."""
        if not self.s.feedback.enabled:
            return
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self.s.feedback.retrain_debounce_s, self._safe_retrain)
            self._timer.daemon = True
            self._timer.start()

    def _safe_retrain(self) -> None:
        try:
            self.retrain()
        except Exception as e:  # the learner must never take the app down
            log.exception("retrain failed")
            self.last_result = {"outcome": "error", "detail": str(e)[:200]}

    def retrain(self, force: bool = False) -> dict[str, Any]:
        fb = self.s.feedback
        with self._lock:
            X, y, chans, rows = self.dataset()
            n, n_pos = len(y), int(y.sum())
            h = hashlib.sha1("|".join(sorted(f"{r['id']}:{r['label']}" for r in rows)).encode()).hexdigest()[:16]
            if n < fb.min_labels or min(n_pos, n - n_pos) < fb.min_per_class:
                self.last_result = {"outcome": "waiting", "labels": n, "approved": n_pos,
                                    "detail": f"needs {fb.min_labels} learnable labels with at least "
                                              f"{fb.min_per_class} approved and {fb.min_per_class} rejected"}
                return self.last_result
            latest = self.store.latest_model()
            if not force and latest and latest.get("label_hash") == h:
                self.last_result = {"outcome": "unchanged", "version": latest["version"]}
                return self.last_result
            prior = rule_model(self.s.score, fb)
            cv = cross_validate(X, y, chans, prior, fb)
            model = fit(X, y, chans, prior, fb)
            gain = cv["rule"]["log_loss"] - cv["learned"]["log_loss"]
            ok = (gain > fb.min_gain and cv["learned"]["auc"] >= fb.min_auc
                  and cv["learned"]["auc"] >= cv["rule"]["auc"] - 0.02)
            note = (f"cross-validated log-loss {cv['learned']['log_loss']} vs rule {cv['rule']['log_loss']}, "
                    f"AUC {cv['learned']['auc']} vs {cv['rule']['auc']}")
            version = self.store.save_model("active" if ok else "rejected", n, n_pos, h, model.to_json(),
                                            {**cv, "gain": round(gain, 4)}, note)
            self._model = None  # reload on next use
            self.last_result = {"outcome": "activated" if ok else "kept_previous", "version": version,
                                "detail": note}
            log.info("scorer v%d %s: %s", version, self.last_result["outcome"], note)
            return self.last_result

    def activate(self, version: int | None) -> None:
        with self._lock:
            if version is not None:
                row = self.store.get_model(version)
                if not row:
                    raise KeyError(version)
                Model.from_json(row["model"], version)  # refuse a model that cannot be used
            self.store.activate_model(version)
            self._model = None

    # ---- applying to stored clips
    def rescore_job(self, job_id: str) -> dict[str, int]:
        job = self.store.get_job(job_id) or {}
        changed = newly_kept = 0
        for r in self.store.list_clips(job_id):
            c = row_to_candidate(r)
            before = (r["final_score"], r["decision"])
            self.score(c, job.get("channel"))
            if (c.final_score, c.decision) != before or c.scorer_version != int(r["data"].get("scorer_version") or 0):
                changed += 1
                newly_kept += c.decision == "keep" and r["decision"] != "keep"
                self.store.set_clip_score(r["id"], c.final_score or 0.0, c.decision, c.scorer_version)
        return {"changed": changed, "newly_kept": newly_kept}

    # ---- exploration and judge examples
    def pick_exploration(self, cands: list[Candidate], n: int | None = None,
                         rng: random.Random | None = None) -> list[Candidate]:
        """Up to n random borderline drops (just under the threshold) to render anyway and learn from."""
        fb = self.s.feedback
        n = fb.explore_per_job if n is None else n
        if not fb.enabled or n <= 0:
            return []
        t = self.s.score.threshold
        pool = [c for c in cands if c.decision != "keep" and c.final_score is not None
                and t - fb.explore_band <= c.final_score < t]
        picks = (rng or random.Random()).sample(pool, min(n, len(pool)))
        for c in picks:
            c.explore = True
        return picks

    def is_borderline(self, c: Candidate) -> bool:
        t = self.s.score.threshold
        return c.decision != "keep" and c.final_score is not None and t - self.s.feedback.explore_band <= c.final_score < t

    def examples(self, channel: str | None, language: str | None) -> list[dict[str, Any]]:
        """Past verdicts for the AI judge: same channel first, then same language; approved/rejected alternating."""
        fb = self.s.feedback
        if not fb.enabled or fb.fewshot_examples <= 0:
            return []
        learn = set(fb.learn_reasons)
        rows = [r for r in self.store.labeled_clips() if (r.get("review_reason") or "") in learn]
        if len(rows) < fb.fewshot_min_labels:
            return []
        lang = (language or "")[:2]
        rows.sort(key=lambda r: (r.get("channel") != channel, (r.get("language") or "")[:2] != lang))
        pos = [r for r in rows if r["review"] == "approved"]
        neg = [r for r in rows if r["review"] == "rejected"]
        out: list[dict[str, Any]] = []
        while len(out) < fb.fewshot_examples and (pos or neg):
            for bucket in (pos, neg):
                if bucket and len(out) < fb.fewshot_examples:
                    r = bucket.pop(0)
                    out.append({"verdict": "approved" if r["review"] == "approved" else "rejected",
                                "why": r.get("review_reason") or "", "title": r.get("title") or "",
                                "transcript": (r.get("transcript") or "")[:fb.fewshot_transcript_chars]})
        return out


_LEARNERS: dict[int, Learner] = {}
_REG_LOCK = threading.Lock()


def get_learner(store: Store, s: Settings) -> Learner:
    with _REG_LOCK:
        lr = _LEARNERS.get(id(store))
        if lr is None:
            lr = _LEARNERS[id(store)] = Learner(store, s)
        return lr
