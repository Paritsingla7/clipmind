"""Sentence-exact edges: units, the judge's pick, and the checks that keep a bad pick from being used."""
import json

import pytest

from clipmind import edges, llm
from clipmind.config import Settings
from clipmind.models import Candidate, Word


def words(text_at):
    """[(start, 'word'), ...] -> Words of 0.3 s each."""
    return [Word(t, t + 0.3, w) for t, w in text_at]


def clip():
    # window 100-142, peak at 128
    ws = words([(100.5, "so"), (100.9, "anyway"), (101.3, "chat."),           # unit 0: filler
                (104.0, "watch"), (104.4, "this"), (104.8, "car."),          # unit 1: setup
                (115.0, "bro"), (115.4, "what"), (115.8, "happened?"),       # unit 2
                (127.5, "NOOO"), (128.0, "no"), (128.4, "way!"),             # unit 3: the peak
                (139.0, "okay"), (139.4, "next")])                           # unit 4: after
    return Candidate(peak_s=128, start_s=100, end_s=142, signal_score=7, words=ws,
                     transcript=" ".join(w.text for w in ws))


def test_units_split_at_sentences_and_pauses():
    us = edges.units(clip().words)
    assert [u.text for u in us] == ["so anyway chat.", "watch this car.", "bro what happened?", "NOOO no way!",
                                    "okay next"]
    long_talk = words([(i * 0.35, "w") for i in range(30)])
    assert all(len(u.text.split()) <= edges.MAX_UNIT_WORDS for u in edges.units(long_talk))


def test_good_pick_moves_edges_and_trims_words():
    c = clip()
    assert edges.apply(c, edges.units(c.words), 1, 3, 12, 60)
    assert (c.start_s, c.end_s, c.edges) == (103.85, 129.15, "sentences")
    assert c.transcript == "watch this car. bro what happened? NOOO no way!"


@pytest.mark.parametrize("su,eu", [
    (2, 1),          # backwards
    (1, 2),          # ends before the peak
    (3, 3),          # too short (1.2 s)
    (9, 3), ("x", 3), (None, 3), (-1, 3),
])
def test_bad_pick_keeps_the_window(su, eu):
    c = clip()
    assert not edges.apply(c, edges.units(c.words), su, eu, 12, 60)
    assert (c.start_s, c.end_s, c.edges, len(c.words)) == (100, 142, "window", 14)


def test_judge_sends_units_and_applies_the_pick(tmp_path, monkeypatch):
    s = Settings(data_dir=tmp_path, mistral_api_key="k")
    j = llm.LLMJudge(s)
    sent = {}

    def fake(system, user, max_tokens, temperature):
        sent["system"], sent["user"] = system, user
        return json.dumps({"clips": [{"id": 0, "score": 8, "start_unit": 1, "end_unit": 3, "title": "t",
                                      "reason": "r", "tags": []}]})

    monkeypatch.setattr(j, "_complete", fake)
    c = clip()
    j.score_batch([c], "Ch", "Stream")
    item = json.loads(sent["user"].split("Clips:\n", 1)[1])[0]
    assert item["peak_at_s"] == 28 and item["units"][1] == {"u": 1, "t": 4.0, "text": "watch this car."}
    assert "transcript" not in item and "start_unit" in sent["system"]
    assert c.llm_score == 8 and c.edges == "sentences" and c.start_s == 103.85


def test_off_means_the_old_request(tmp_path, monkeypatch):
    s = Settings(data_dir=tmp_path, mistral_api_key="k", detect={"smart_edges": False})
    j = llm.LLMJudge(s)
    sent = {}

    def fake(system, user, max_tokens, temperature):
        sent["system"], sent["user"] = system, user
        return json.dumps({"clips": [{"id": 0, "score": 8, "start_unit": 1, "end_unit": 3}]})

    monkeypatch.setattr(j, "_complete", fake)
    c = clip()
    j.score_batch([c], "Ch", "Stream")
    assert "transcript" in sent["user"] and "start_unit" not in sent["system"]
    assert c.edges == "window" and c.start_s == 100


def test_no_speech_keeps_the_window(tmp_path, monkeypatch):
    j = llm.LLMJudge(Settings(data_dir=tmp_path, mistral_api_key="k"))
    monkeypatch.setattr(j, "_complete", lambda *a: json.dumps({"clips": [{"id": 0, "score": 5, "start_unit": 0,
                                                                          "end_unit": 0}]}))
    c = Candidate(peak_s=128, start_s=100, end_s=142, signal_score=7)
    j.score_batch([c], "Ch", "Stream")
    assert c.edges == "window" and c.llm_score == 5
