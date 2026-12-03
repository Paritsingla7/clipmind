"""YouTube titles: local checks rank searchable, accurate titles first; failures never cost a clip its title."""
import threading

from clipmind import pipeline, titles
from clipmind.config import Settings, TitleSettings
from clipmind.llm import MistralJudge
from clipmind.models import Candidate, SourceInfo
from clipmind.store import Store

CFG = TitleSettings()


def ctx(**kw):
    return titles.Context(names=["CarryMinati", "CarryisLive"], game="GTA 6", language="hi", **kw)


def test_searchable_title_beats_reel_hook():
    hook = "Bhai thappaad maar diya!"
    good = "CarryMinati Gets Slapped by a Random NPC in GTA 6"
    ranked = titles.rank([hook, good], ctx(), CFG)
    assert ranked[0][0] == good
    assert "streamer name missing" in ranked[1][2]


def test_hard_rules_and_soft_penalties():
    assert titles.check("कैरी का GTA 6", ctx(), CFG)[0] < 0                     # Devanagari
    assert titles.check("x" * 101, ctx(), CFG)[0] < 0                            # over YouTube's cap
    s_ok, _ = titles.check("CarryMinati Ka GTA 6 Mein Sabse Funny Glitch Moment", ctx(), CFG)
    s_caps, p = titles.check("CARRYMINATI GOES CRAZY IN GTA 6 SHOCKING MOMENT", ctx(), CFG)
    assert s_ok > s_caps and "too many ALL-CAPS words" in p
    s_late, p = titles.check("The Funniest Glitch Ever Seen Today Happened To CarryMinati in GTA 6", ctx(), CFG)
    assert "streamer name comes late" in p and s_late < s_ok
    assert "game not mentioned" in titles.check("CarryMinati Gets Slapped by an NPC Out of Nowhere", ctx(), CFG)[1]
    assert titles.check("CarryMinati Gets Slapped in GTA VI by an NPC Out of Nowhere", ctx(), CFG)[1] == []  # VI == 6


def test_sanitize_strips_hashtags_and_quotes():
    assert titles.sanitize('"CarryMinati vs NPC in GTA 6 #shorts #gta6"') == "CarryMinati vs NPC in GTA 6"


def test_duplicate_titles_in_one_stream_are_penalised():
    c = ctx(taken=["CarryMinati Gets Slapped by a Random NPC in GTA 6"])
    assert "nearly the same as another clip's title" in titles.check(
        "CarryMinati Gets Slapped by Random NPC in GTA 6!", c, CFG)[1]


def test_alias_maps_handle_to_known_name():
    assert titles.streamer_name("CarryisLive", CFG) == "CarryMinati"
    assert titles.streamer_name("Some New Streamer", CFG) == "Some New Streamer"


def _judge(tmp_path, monkeypatch, reply=None, fail=False):
    s = Settings(data_dir=tmp_path, mistral_api_key="test-key-000000")
    j = MistralJudge(s)
    calls = []

    def fake(system, user, max_tokens=0, temperature=0):
        calls.append((system, user))
        if fail:
            raise RuntimeError("429 forever")
        return reply

    monkeypatch.setattr(j, "chat_json", fake)
    return s, j, calls


def _cands():
    return [Candidate(peak_s=p, start_s=p - 28, end_s=p + 14, signal_score=7, llm_title="Bhai kya hua!", language="hi",
                      transcript="bhai ye kya ho gaya") for p in (300, 900)]


INFO = SourceInfo(url="u", video_id="v", title="CARRYMINATI PLAYS GTA VI", channel="CarryisLive", is_live=False,
                  duration_s=None, language="hi")


def test_refine_picks_best_valid_option(tmp_path, monkeypatch):
    reply = {"game": "GTA 6", "clips": [
        {"id": 0, "titles": ["Bhai kya hua!", "CarryMinati Ka GTA 6 Mein Sabse Funny Glitch",
                             "कैरी GTA 6"]},
        {"id": 1, "titles": ["CarryMinati Gets Chased by Cops in GTA 6 Again"]}]}
    s, j, calls = _judge(tmp_path, monkeypatch, reply)
    cs = _cands()
    assert titles.refine_titles(cs, INFO, j, s) == 2
    assert cs[0].yt_title == "CarryMinati Ka GTA 6 Mein Sabse Funny Glitch"
    assert "कैरी GTA 6" not in cs[0].title_options and cs[0].llm_title == "Bhai kya hua!"
    assert "Hinglish" in calls[0][0] and "Streamer: CarryMinati" in calls[0][1]


def test_refine_failure_keeps_existing_titles(tmp_path, monkeypatch):
    s, j, _ = _judge(tmp_path, monkeypatch, fail=True)
    cs = _cands()
    assert titles.refine_titles(cs, INFO, j, s) == 0
    assert all(c.yt_title is None and c.llm_title == "Bhai kya hua!" for c in cs)
    s2, j2, _ = _judge(tmp_path, monkeypatch, {"clips": [{"id": 7, "titles": ["x"]}, {"id": 0}, "junk"]})
    assert titles.refine_titles(_cands(), INFO, j2, s2) == 0


def test_store_keeps_hook_and_options(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    job = st.create_job("u", "vod")
    c = _cands()[0]
    cid = st.save_clip(job, c.to_dict())
    assert st.get_clip(cid)["title"] == "Bhai kya hua!"
    st.set_clip_title(cid, "CarryMinati Ka GTA 6 Mein Sabse Funny Glitch", ["CarryMinati Ka GTA 6 Mein Sabse Funny Glitch", "B"])
    st.set_clip_title(cid, "B")  # choosing an alternative later keeps hook and options
    row = st.list_clips(job)[0]
    assert row["title"] == "B" and row["data"]["hook"] == "Bhai kya hua!" and len(row["data"]["title_options"]) == 2


def test_retitle_job_on_saved_clips(tmp_path, monkeypatch):
    reply = {"game": "GTA 6", "clips": [{"id": 0, "titles": ["CarryMinati Ka GTA 6 Mein Sabse Funny Glitch"]},
                                        {"id": 1, "titles": ["CarryMinati Gets Chased by Cops in GTA 6 Again"]}]}
    s = Settings(data_dir=tmp_path, mistral_api_key="test-key-000000")
    monkeypatch.setattr(MistralJudge, "chat_json", lambda self, *a, **k: reply)
    st = Store(tmp_path / "db.sqlite")
    job = st.create_job("u", "vod")
    st.update_job(job, title=INFO.title, channel="CarryisLive", meta={"language": "hi"})
    for c in _cands():
        c.decision = "keep"
        st.save_clip(job, c.to_dict())
    pipeline.run_retitle_job(job, s, st, threading.Event())
    rows = st.list_clips(job)
    assert st.get_job(job)["status"] == "done"
    assert {r["title"] for r in rows} == {"CarryMinati Ka GTA 6 Mein Sabse Funny Glitch",
                                          "CarryMinati Gets Chased by Cops in GTA 6 Again"}
    assert all(r["data"]["hook"] == "Bhai kya hua!" for r in rows)


def test_risky_filler_and_quote_checks():
    c = ctx()
    clean, _ = titles.check("CarryMinati Ki GTA 6 Mein ‘Ye Kya Ho Raha Hai?’ Moment", c, CFG)
    risky, p = titles.check("CarryMinati Ka GTA 6 Race Mein ‘GTS Sex Collab’ Tease", c, CFG)
    assert risky < clean and any("risky" in x for x in p)
    assert "calls itself viral/epic" in titles.check("CarryMinati Ka GTA 6 Mein Glitch Jo Viral Ho Gaya", c, CFG)[1]
    assert "unbalanced quote marks" in titles.check("CarryMinati GTA 6 Mein ‘Phatafat Batao Moment", c, CFG)[1]
    assert "unbalanced quote marks" not in titles.check("CarryMinati’s Best GTA 6 Moment Ever Today", c, CFG)[1]
    assert "game not mentioned" not in titles.check("CarryMinati Flips a Car in GTA6 Traffic Again", c, CFG)[1]
    assert titles.sanitize("‘CarryMinati GTA 6 Funny Moment’") == "CarryMinati GTA 6 Funny Moment"
    assert titles.sanitize("Rome wasn’t built in a day’") == "Rome wasn’t built in a day’"  # not wrapped: left alone


def test_refine_never_raises(tmp_path, monkeypatch):
    s, j, _ = _judge(tmp_path, monkeypatch, {"game": 5, "clips": [{"id": 0, "titles": ["CarryMinati GTA 6 Glitch Moment Today Again"]}]})
    monkeypatch.setattr(titles, "rank", lambda *a: 1 / 0)
    assert titles.refine_titles(_cands(), INFO, j, s) == 0
    assert titles.refine_titles(_cands(), INFO, None, s) == 0


def test_misheard_run_on_word_is_ranked_down():
    c = ctx()
    p = titles.check("CarryMinati GTA 6 Mein ‘Mithpaatkobhai’ Bol Kar Confuse Ho Gaya", c, CFG)[1]
    assert "contains a word that looks misheard" in p
    assert "contains a word that looks misheard" not in titles.check(
        "CarryMinati Ka GTA 6 Mein Weird Glitch Jo Sabko Confuse Kar Gaya", c, CFG)[1]  # long name is fine


def test_swears_inside_words_and_filler_are_ranked_down():
    c = titles.Context(names=["BobbyPoffGaming"], game="GTA 6")
    assert any("risky" in p for p in titles.check("BobbyPoffGaming Robs Rich Motherfuckers in GTA 6 Heist", c, CFG)[1])
    assert not any("risky" in p for p in titles.check("BobbyPoffGaming Passes the Class in GTA 6 Heist Prep", c, CFG)[1])
    viral = titles.check("BobbyPoffGaming Throws an Alien Egg in GTA 6 (Viral Moment)", c, CFG)[0]
    plain = titles.check("BobbyPoffGaming Throws an Alien Egg at a Cop in GTA 6", c, CFG)[0]
    assert plain - viral >= 2.5
