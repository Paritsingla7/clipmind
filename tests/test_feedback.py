"""Feedback loop: the learned scorer starts as the rule, learns real taste, ignores noise, and never breaks a job."""
import importlib
import json
import random
import sqlite3
import sys

import numpy as np
import pytest

from clipmind import feedback, score
from clipmind.config import Settings
from clipmind.llm import MistralJudge
from clipmind.models import Candidate, Word
from clipmind.store import Store


def settings(tmp_path, **fb):
    s = Settings(data_dir=tmp_path, mistral_api_key="test-key-000000")
    for k, v in fb.items():
        setattr(s.feedback, k, v)
    return s


def cand(signal, ai, chat=0.0, transcript="bhai kya hua", lang="hi", n_words=20):
    return Candidate(peak_s=500, start_s=472, end_s=514, signal_score=signal, llm_score=ai,
                     components={"audio": 1.0, "chat": chat, "heat": 0.2}, transcript=transcript,
                     words=[Word(i, i + 0.4, "w") for i in range(n_words)], language=lang)


def add_labeled(store, job, c, label, reason=""):
    cid = store.save_clip(job, c.to_dict())
    store.set_review(cid, label, reason)
    return cid


def new_store(tmp_path, channel="CarryisLive"):
    store = Store(tmp_path / "db.sqlite")
    job = store.create_job("https://youtu.be/x", "vod")
    store.update_job(job, channel=channel)
    return store, job


# ------------------------------------------------------------------ the prior is the rule
def test_rule_model_reproduces_the_rule_exactly(tmp_path):
    s = settings(tmp_path)
    m = feedback.rule_model(s.score, s.feedback)
    rng = random.Random(1)
    for _ in range(300):
        ai = None if rng.random() < 0.2 else round(rng.uniform(0, 10), 1)
        c = cand(round(rng.uniform(0, 10), 2), ai, chat=rng.uniform(0, 2))
        ref = score.finalize(Candidate(**c.to_dict() | {"words": c.words}), s.score)
        assert m.final(feedback.candidate_features(c)) == pytest.approx(ref.final_score, abs=0.011)


def test_no_labels_means_plain_rule(tmp_path):
    s = settings(tmp_path)
    store, _ = new_store(tmp_path)
    lr = feedback.Learner(store, s)
    c = cand(7, 6)
    lr.score(c, "CarryisLive")
    assert c.scorer_version == 0 and c.final_score == pytest.approx(0.4 * 7 + 0.6 * 6)
    assert lr.retrain()["outcome"] == "waiting"


# ------------------------------------------------------------------ learning real taste
def taste_data(store, job, n=80, seed=3):
    """This reviewer loves chat explosions and is lukewarm on the AI's favourites without chat."""
    rng = random.Random(seed)
    for _ in range(n):
        chat = rng.choice([0.0, 0.0, 1.6, 1.9])
        ai = rng.uniform(4, 9)
        sig = rng.uniform(4, 8)
        p = 0.85 if chat > 1 else 0.15
        add_labeled(store, job, cand(sig, ai, chat=chat), "approved" if rng.random() < p else "rejected")


def test_learns_taste_and_activates(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    lr = feedback.Learner(store, s)
    res = lr.retrain()
    assert res["outcome"] == "activated", res
    m = lr.model()
    assert m.version == res["version"]
    hype, flat = cand(5.5, 6, chat=1.8), cand(5.5, 6, chat=0.0)
    lr.score(hype, "CarryisLive")
    lr.score(flat, "CarryisLive")
    assert hype.final_score > flat.final_score
    assert hype.decision == "keep" and flat.decision == "drop"
    metrics = store.active_model()["metrics"]
    assert metrics["learned"]["auc"] > metrics["rule"]["auc"]


def test_random_verdicts_never_activate(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    rng = random.Random(11)
    for _ in range(80):
        add_labeled(store, job, cand(rng.uniform(3, 9), rng.uniform(3, 9), chat=rng.uniform(0, 2)),
                    rng.choice(["approved", "rejected"]))
    lr = feedback.Learner(store, s)
    assert lr.retrain()["outcome"] == "kept_previous"
    assert lr.model().version == 0
    assert store.list_models()[0]["status"] == "rejected"


def test_monotone_weights_stay_non_negative(tmp_path):
    s = settings(tmp_path, prior_sd=3.0)
    store, job = new_store(tmp_path)
    rng = random.Random(5)
    for _ in range(60):  # perverse reviewer: rejects what the AI loves
        ai = rng.uniform(0, 10)
        add_labeled(store, job, cand(5, ai), "approved" if ai < 5 else "rejected")
    X, y, ch, _ = feedback.Learner(store, s).dataset()
    m = feedback.fit(X, y, ch, feedback.rule_model(s.score, s.feedback), s.feedback)
    assert m.w[feedback.FEATURES.index("ai")] >= 0 and m.w[feedback.FEATURES.index("signal")] >= 0


def test_render_problems_are_not_learned(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    add_labeled(store, job, cand(8, 8), "rejected", "bad_captions")
    add_labeled(store, job, cand(8, 8), "rejected", "bad_cut")
    add_labeled(store, job, cand(8, 8), "rejected", "boring")
    add_labeled(store, job, cand(8, 8), "approved")
    _X, y, _, _ = feedback.Learner(store, s).dataset()
    assert len(y) == 2 and sorted(y) == [0.0, 1.0]


def test_same_labels_do_not_retrain_and_events_are_logged(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    lr = feedback.Learner(store, s)
    v = lr.retrain()["version"]
    assert lr.retrain() == {"outcome": "unchanged", "version": v}
    cid = store.list_clips(job)[0]["id"]
    store.set_review(cid, "pending")
    assert [e["label"] for e in store.feedback_events(cid)][-1] == "pending"
    assert lr.retrain()["outcome"] in ("activated", "kept_previous")


# ------------------------------------------------------------------ resilience
def test_corrupt_stored_model_falls_back_to_rule(tmp_path):
    s = settings(tmp_path)
    store, _ = new_store(tmp_path)
    store.save_model("active", 30, 10, "h", {"features": ["something", "else"], "w": [1], "k": 1, "threshold": 6}, {})
    lr = feedback.Learner(store, s)
    c = cand(7, 6)
    lr.score(c, None)
    assert lr.model().version == 0 and c.final_score == pytest.approx(6.4)
    with sqlite3.connect(tmp_path / "db.sqlite") as db:
        db.execute("UPDATE scorer_models SET model='{not json'")
    lr2 = feedback.Learner(store, s)
    assert lr2.model().version == 0


def test_bad_number_on_one_clip_falls_back(tmp_path, monkeypatch):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    lr = feedback.Learner(store, s)
    lr.retrain()
    monkeypatch.setattr(feedback, "candidate_features", lambda c: np.full(len(feedback.FEATURES), np.nan))
    c = cand(7, 6)
    lr.score(c, None)
    assert c.scorer_version == 0 and c.final_score == pytest.approx(6.4)


def test_activate_and_rollback(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    lr = feedback.Learner(store, s)
    v = lr.retrain()["version"]
    lr.activate(None)
    assert lr.model().version == 0 and store.active_model() is None
    lr.activate(v)
    assert lr.model().version == v
    with pytest.raises(KeyError):
        lr.activate(999)


def test_rescore_job_moves_clips_and_keeps_reviews(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    job2 = store.create_job("https://youtu.be/y", "vod")
    store.update_job(job2, channel="CarryisLive")
    hype = score.finalize(cand(5.5, 6, chat=1.8), s.score)  # rule: 5.8 -> drop
    cid = store.save_clip(job2, hype.to_dict())
    store.set_review(cid, "rejected", "bad_cut")
    lr = feedback.Learner(store, s)
    lr.retrain()
    out = lr.rescore_job(job2)
    row = store.get_clip(cid)
    assert out["newly_kept"] == 1 and row["decision"] == "keep" and row["review"] == "rejected"


def test_debounced_notify_retrains_once(tmp_path):
    s = settings(tmp_path, retrain_debounce_s=0.05)
    store, job = new_store(tmp_path)
    taste_data(store, job)
    lr = feedback.Learner(store, s)
    for _ in range(5):
        lr.notify()
    lr._timer.join(5)
    assert len(store.list_models()) == 1


# ------------------------------------------------------------------ exploration and judge examples
def test_exploration_picks_only_borderline(tmp_path):
    s = settings(tmp_path)
    store, _ = new_store(tmp_path)
    lr = feedback.Learner(store, s)
    cs = [score.finalize(cand(sig, ai), s.score) for sig, ai in [(9, 9), (5, 5.5), (5, 5), (4, 4), (1, 1), (5, 5.9)]]
    picks = lr.pick_exploration(cs, 2, random.Random(0))
    assert len(picks) == 2
    assert all(c.decision == "drop" and 4.5 <= c.final_score < 6 and c.explore for c in picks)
    assert lr.pick_exploration(cs, 0) == []


def test_examples_balanced_and_channel_first(tmp_path):
    s = settings(tmp_path)
    store, job = new_store(tmp_path, channel="CarryisLive")
    other = store.create_job("https://youtu.be/z", "vod")
    store.update_job(other, channel="IShowSpeed")
    lr = feedback.Learner(store, s)
    for i in range(3):
        add_labeled(store, other, cand(7, 7, transcript=f"speed {i}", lang="en"), "approved")
    assert lr.examples("CarryisLive", "hi") == []  # fewer than fewshot_min_labels
    for i in range(4):
        add_labeled(store, job, cand(7, 7, transcript=f"carry good {i}"), "approved")
        add_labeled(store, job, cand(7, 7, transcript=f"carry bad {i}"), "rejected", "boring")
    add_labeled(store, job, cand(7, 7, transcript="x" * 999), "rejected", "bad_captions")
    ex = lr.examples("CarryisLive", "hi")
    assert len(ex) == 6
    assert [e["verdict"] for e in ex] == ["approved", "rejected"] * 3
    assert all(e["transcript"].startswith("carry") for e in ex)
    assert all(len(e["transcript"]) <= s.feedback.fewshot_transcript_chars for e in ex)


def test_judge_prompt_with_and_without_examples(tmp_path, monkeypatch):
    s = settings(tmp_path)
    judge = MistralJudge(s)
    sent = []

    def fake(system, user, max_tokens, temperature):
        sent.append(user)
        return json.dumps({"clips": [{"id": 0, "score": 8, "title": "t", "reason": "r", "tags": []}]})

    monkeypatch.setattr(judge, "_complete", fake)
    a, b = cand(6, None), cand(6, None)
    judge.score_batch([a], "Ch", "Title")
    judge.score_batch([b], "Ch", "Title", [{"verdict": "approved", "why": "", "title": "x", "transcript": "y"}])
    assert sent[0].startswith("Stream: Title") and "reviewing" not in sent[0]
    assert "reviewing these clips approved or rejected" in sent[1] and sent[1].endswith(sent[0][-40:])
    assert a.llm_score == 8 and not a.fewshot and b.fewshot


# ------------------------------------------------------------------ storage and API
def test_old_database_is_upgraded(tmp_path):
    db = tmp_path / "old.sqlite"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE clips (id TEXT PRIMARY KEY, job_id TEXT, peak_s REAL, start_s REAL, end_s REAL,"
                  " signal_score REAL, llm_score REAL, final_score REAL, decision TEXT, review TEXT DEFAULT 'pending',"
                  " title TEXT, reason TEXT, tags TEXT, language TEXT, transcript TEXT, clip_path TEXT, data TEXT)")
        c.execute("INSERT INTO clips(id,job_id,peak_s,start_s,end_s,signal_score,decision,review,data)"
                  " VALUES('a','j',1,0,2,5,'keep','approved','{}')")
    store = Store(db)
    store.set_review("a", "rejected", "boring")
    assert store.get_clip("a")["review_reason"] == "boring"
    assert Store(db).get_clip("a")["review"] == "rejected"  # reopening is harmless


def test_api_end_to_end(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    monkeypatch.setenv("CLIPMIND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLIPMIND_FEEDBACK__RETRAIN_DEBOUNCE_S", "3600")
    sys.modules.pop("clipmind.app", None)
    app_mod = importlib.import_module("clipmind.app")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")  # as the browser opens it
    store = app_mod.store
    job = store.create_job("https://youtu.be/x", "vod")
    store.update_job(job, channel="CarryisLive", status="done")
    rng = random.Random(3)
    ids = []
    for _ in range(80):
        chat = rng.choice([0.0, 0.0, 1.6, 1.9])
        c = score.finalize(cand(rng.uniform(4, 8), rng.uniform(4, 9), chat=chat), app_mod.cfg().score)
        cid = store.save_clip(job, c.to_dict())
        ids.append((cid, "approved" if rng.random() < (0.85 if chat > 1 else 0.15) else "rejected"))
    assert client.post(f"/api/clips/{ids[0][0]}/review", json={"review": "rejected", "reason": "nope"}).status_code == 400
    for cid, label in ids:
        r = client.post(f"/api/clips/{cid}/review", json={"review": label, "reason": "boring" if label == "rejected" else ""})
        assert r.status_code == 200
    st = client.get("/api/learning").json()
    assert st["labels"] == 80 and st["active_version"] == 0
    res = client.post("/api/learning/retrain").json()
    assert res["outcome"] == "activated"
    assert client.get("/api/learning").json()["active_version"] == res["version"]
    out = client.post(f"/api/jobs/{job}/rescore").json()
    assert out["changed"] > 0
    jobs = client.get("/api/jobs").json()
    assert jobs[0]["n_target"] >= jobs[0]["n_kept"]
    assert client.post("/api/learning/activate", json={"version": None}).json()["active_version"] == 0
    assert client.post("/api/learning/activate", json={"version": 999}).status_code == 404
    clips = client.get(f"/api/jobs/{job}/clips").json()
    assert all("review_reason" in c for c in clips)
    app_mod.learner._timer and app_mod.learner._timer.cancel()


def test_judge_splits_a_failing_batch(tmp_path, monkeypatch):
    s = settings(tmp_path)
    judge = MistralJudge(s)
    sizes = []

    def flaky(system, user, max_tokens, temperature):
        items = json.loads(user.split("Clips:\n", 1)[1])
        sizes.append(len(items))
        if len(items) > 2:
            return '{"clips": [{"id": 0, "score": 8,'  # truncated
        return json.dumps({"clips": [{"id": i, "score": 7, "title": "t", "reason": "r", "tags": []}
                                     for i in range(len(items))]})

    monkeypatch.setattr(judge, "_complete", flaky)
    cs = [cand(6, None) for _ in range(8)]
    judge.score_batch(cs, "Ch", "Title")
    assert all(c.llm_score == 7 for c in cs)
    assert sizes == [8, 4, 2, 2, 4, 2, 2]


def test_judge_gives_up_cleanly(tmp_path, monkeypatch):
    s = settings(tmp_path)
    judge = MistralJudge(s)
    calls = []

    def dead(system, user, max_tokens, temperature):
        calls.append(1)
        raise TimeoutError("read timed out")

    monkeypatch.setattr(judge, "_complete", dead)
    cs = [cand(6, None) for _ in range(3)]
    judge.score_batch(cs, "Ch", "Title")
    assert all(c.llm_score is None for c in cs) and len(calls) <= 12


def test_delete_job_removes_its_clips_and_reviews_only(tmp_path):
    store, job = new_store(tmp_path)
    other = store.create_job("https://youtu.be/y", "vod")
    gone = add_labeled(store, job, cand(8, 8), "approved")
    kept = add_labeled(store, other, cand(7, 7), "rejected", "boring")
    assert store.delete_job(job) == 1
    assert store.get_job(job) is None and store.get_job(other)
    assert [c["id"] for c in store.list_clips()] == [kept]
    assert store.feedback_events(gone) == [] and len(store.feedback_events(kept)) == 1


# ------------------------------------------------------------------ labels from real views
def posted(store, job, c, views_at_3, approved=True):
    cid = store.save_clip(job, c.to_dict())
    store.set_review(cid, "approved" if approved else "pending")
    pid = store.add_post(cid, "youtube")
    store.update_post(pid, status="posted", posted_at=1.0, stats={"views": views_at_3, "at_day": {"3": views_at_3}})
    return cid


def test_views_turn_into_labels_once_there_are_enough(tmp_path):
    s = settings(tmp_path, views_min_posts=4, views_miss_pct=33)
    store, job = new_store(tmp_path)
    ids = [posted(store, job, cand(7, 7), v) for v in (50, 400, 900, 3000)]
    labels = feedback.view_labels(store, s.feedback)
    assert labels == {ids[0]: 0.0, ids[1]: 1.0, ids[2]: 1.0, ids[3]: 1.0}   # the bottom third is a miss
    s.feedback.views_min_posts = 5
    assert feedback.view_labels(store, s.feedback) == {}                     # not enough posted clips yet
    s.feedback.views_min_posts, s.feedback.learn_from_views = 4, False
    assert feedback.view_labels(store, s.feedback) == {}


def test_views_win_over_the_verdict_in_training(tmp_path):
    s = settings(tmp_path, views_min_posts=3)
    store, job = new_store(tmp_path)
    flop = posted(store, job, cand(8, 8), 10)                 # approved, but nobody watched it
    unapproved = posted(store, job, cand(6, 6), 5000, approved=False)  # posted, then un-approved: still counts
    posted(store, job, cand(7, 7), 700)
    add_labeled(store, job, cand(3, 3), "rejected")
    lr = feedback.Learner(store, s)
    _, _, _, rows = lr.dataset()
    by = {r["id"]: (r["label"], r["label_source"]) for r in rows}
    assert by[flop] == (0.0, "views") and by[unapproved] == (1.0, "views") and len(rows) == 4
    st = lr.status()
    assert st["from_views"] == 3 and st["views_wins"] == 2 and st["labels"] == 4
