import numpy as np

from clipmind import captions, detect, romanize, score
from clipmind.config import CaptionSettings, DetectSettings, ScoreSettings
from clipmind.models import Candidate, Word
from clipmind.store import Store


def test_detect_finds_shout_and_chat_spike():
    cfg = DetectSettings()
    total = 900
    db = np.full(total, -30.0)
    db[500:504] = -15.0                      # +15 dB shout at 500 s
    chat = [(float(t), "hello") for t in range(0, total, 5)]
    chat += [(505.0 + i * 0.2, "LOL clip it") for i in range(40)]   # spike right after
    tl = detect.build_timeline(total, cfg, db, chat, None)
    cands = detect.pick_candidates(tl, cfg, total)
    assert cands, "expected at least one candidate"
    top = max(cands, key=lambda c: c.signal_score)
    assert 490 <= top.peak_s <= 510
    assert top.start_s == top.peak_s - cfg.pre_s
    assert any("chat" in r for r in top.reasons) and any("dB" in r for r in top.reasons)


def test_warmup_is_ignored():
    cfg = DetectSettings()
    db = np.full(600, -30.0)
    db[30:33] = -10.0
    tl = detect.build_timeline(600, cfg, db, [], None)
    assert all(c.peak_s >= cfg.warmup_s for c in detect.pick_candidates(tl, cfg, 600))


def test_captions_ass_timing_relative_to_clip():
    words = [Word(100.0, 100.4, "kya"), Word(100.4, 100.8, "baat"), Word(100.8, 101.2, "hai")]
    ass = captions.build_ass(words, 99.0, 1080, 1920, CaptionSettings())
    assert "Dialogue: 0,0:00:01.00" in ass and "KYA" in ass and "PlayResY: 1920" in ass


def test_romanize_fallback():
    assert romanize.rule_based("क्या") == "kya"
    assert romanize.rule_based("भाई") == "bhai"
    c = Candidate(10, 0, 20, 5, words=[Word(1, 2, "क्या"), Word(2, 3, "game")])
    assert romanize.romanize_candidates([c], judge=None)
    assert c.transcript == "kya game"


def test_score_threshold():
    cfg = ScoreSettings(threshold=6)
    c = Candidate(10, 0, 20, 8.0, transcript="x", llm_score=7.0)
    assert score.finalize(c, cfg).decision == "keep"
    c2 = Candidate(10, 0, 20, 8.0, transcript="", llm_score=None)
    assert score.finalize(c2, cfg).decision == "keep"  # 6.8 from signals alone
    c3 = Candidate(10, 0, 20, 4.0, transcript="", llm_score=None)
    assert score.finalize(c3, cfg).decision == "drop"


def test_store_roundtrip(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    jid = st.create_job("https://youtu.be/x", "vod")
    c = Candidate(60, 32, 74, 7.5, final_score=7.0, decision="keep", words=[Word(40, 41, "hi")])
    cid = st.save_clip(jid, c.to_dict())
    st.set_review(cid, "approved")
    st.save_clip(jid, {**c.to_dict(), "id": cid})       # re-save keeps the review
    row = st.list_clips(jid)[0]
    assert row["review"] == "approved" and row["data"]["words"][0]["text"] == "hi"


def test_romanize_nukta_and_cleanup():
    decomposed = "पड़ेगा"   # पड़ेगा written as ड + nukta
    assert not romanize.DEV.search(romanize.rule_based(decomposed))
    assert romanize.clean_word(".right") == "right"
    assert romanize.clean_word("laड़ki") == "larki" or not romanize.DEV.search(romanize.clean_word("laड़ki"))
    assert romanize.clean_word("don⁇t") == "dont"


def test_romanize_never_leaves_devanagari():
    # precomposed nukta letter (U+095C), as some speech-to-text output spells it
    assert romanize.rule_based("पड़ेगा") == "padega"
    words = [Word(0, 1, "Oफ"), Word(1, 2, "लड़की"), Word(2, 3, "thappaड़!")]

    class HalfAI:  # an AI answer that is itself only half romanized
        enabled = True

        def romanize_words(self, chunk):
            return {w: ("laड़ki" if w == "लड़की" else "") for w in chunk}

    c = Candidate(peak_s=10, start_s=0, end_s=20, signal_score=1, words=words, transcript="")
    assert romanize.romanize_candidates([c], judge=HalfAI())
    assert not romanize.DEV.search(c.transcript)
    assert c.words[0].text.startswith("O")          # Latin letters stay where they were
    assert c.words[1].text == "ladki" and c.words[2].text == "thappad!"
