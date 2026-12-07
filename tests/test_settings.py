"""The Settings page backend: every knob documented, validated, layered, persisted safely, applied to new jobs."""
import json
import os
import stat
import threading

import pytest

from clipmind import feedback, llm, settings_store, titles
from clipmind.config import GROUPS, REASONS, Settings, fill
from clipmind.jobs import JobManager
from clipmind.settings_store import FIELDS, SettingsStore, meta, write_env_var
from clipmind.store import Store


@pytest.fixture
def cs(tmp_path):
    return SettingsStore(data_dir=tmp_path)


def test_every_setting_is_documented_for_the_page():
    for path, f in FIELDS.items():
        m = meta(f)
        assert f.title and f.description and len(f.description) > 10, path
        assert m.get("group") in GROUPS, path
        if m.get("complement"):
            assert m["complement"] in FIELDS, path


def test_defaults_are_consistent():
    assert Settings().problems() == {}


def test_schema_lists_every_field_with_value_and_source(cs):
    sc = cs.schema()
    paths = [f["path"] for f in sc["fields"]]
    assert set(paths) == set(FIELDS)
    by = {f["path"]: f for f in sc["fields"]}
    assert by["score.threshold"]["min"] == 0 and by["score.threshold"]["max"] == 10
    assert by["render.preset"]["type"] == "choice" and "veryfast" in by["render.preset"]["choices"]
    assert by["downloads.max_height"]["choices"] == [480, 720, 1080, 1440, 2160]
    assert by["captions.color"]["type"] == "color" and by["score.judge_guidance"]["type"] == "text"
    assert by["titles.aliases"]["type"] == "map" and by["feedback.learn_reasons"]["choices"] == REASONS
    assert by["data_dir"]["readonly"] and by["port"]["restart"]
    assert by["score.threshold"]["source"] == "default"


def test_api_keys_never_leave_the_server(cs):
    text = json.dumps(cs.schema())
    for field in settings_store.SECRETS:
        key = getattr(cs.get(), field)
        leaked = bool(key) and key in text
        assert not leaked, field
    by = {f["path"]: f for f in cs.schema()["fields"]}
    assert "value" not in by["mistral_api_key"] and "set" in by["mistral_api_key"]


def test_saved_value_beats_environment_and_reset_restores_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_DETECT__PRE_S", "20")
    cs = SettingsStore(data_dir=tmp_path)
    assert cs.get().detect.pre_s == 20
    by = {f["path"]: f for f in cs.schema()["fields"]}
    assert by["detect.pre_s"]["source"] == "env"
    assert cs.save({"detect.pre_s": 33})["ok"]
    assert cs.get().detect.pre_s == 33 and {f["path"]: f for f in cs.schema()["fields"]}["detect.pre_s"]["source"] == "saved"
    assert SettingsStore(data_dir=tmp_path).get().detect.pre_s == 33          # survives a restart
    assert cs.save({}, reset=["detect.pre_s"])["ok"]
    assert cs.get().detect.pre_s == 20


def test_only_differences_are_stored_and_previous_file_is_kept(cs):
    assert cs.save({"score.threshold": 7.5, "captions.size": 74})["ok"]       # 74 is the default
    doc = json.loads(cs.path.read_text())
    assert doc == {"version": 1, "settings": {"score": {"threshold": 7.5}}}
    assert cs.save({"captions.uppercase": False})["ok"]
    assert json.loads(cs.path.with_name("settings.json.bak").read_text())["settings"] == {"score": {"threshold": 7.5}}


@pytest.mark.parametrize("changes, bad", [
    ({"score.threshold": 11}, "score.threshold"),
    ({"captions.color": "red"}, "captions.color"),
    ({"render.preset": "turbo"}, "render.preset"),
    ({"score.w_signal": 0.5}, "score.w_llm"),                                 # weights must add up to 1
    ({"titles.ideal_min": 70, "titles.ideal_max": 60}, "titles.ideal_max"),
    ({"detect.pre_s": 120, "detect.post_s": 90}, "detect.post_s"),           # longer than a Short
    ({"feedback.learn_reasons": ["boring", "made_up"]}, "feedback.learn_reasons"),
    ({"nope.field": 1}, "nope.field"),
    ({"data_dir": "/tmp/x"}, "data_dir"),                                     # read-only
    ({"mistral_api_key": "abc"}, "mistral_api_key"),                          # keys have their own endpoint
])
def test_invalid_save_changes_nothing(cs, changes, bad):
    before = cs.get()
    r = cs.save(changes)
    assert not r["ok"] and bad in r["errors"], r
    assert cs.get() is before and not cs.path.exists()


def test_paired_weights_save_together(cs):
    assert cs.save({"score.w_signal": 0.3, "score.w_llm": 0.7})["ok"]
    assert (cs.get().score.w_signal, cs.get().score.w_llm) == (0.3, 0.7)


def test_corrupt_file_starts_on_defaults(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    cs = SettingsStore(data_dir=tmp_path)
    assert cs.get().score.threshold == Settings().score.threshold and "could not be read" in cs.problem
    assert (tmp_path / "settings.json").read_text() == "{not json"          # left for the user to inspect


def test_partly_invalid_file_keeps_the_good_values(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps(
        {"version": 1, "settings": {"score": {"threshold": 99}, "captions": {"size": 90}, "gone": {"x": 1}}}))
    cs = SettingsStore(data_dir=tmp_path)
    assert cs.get().captions.size == 90 and cs.get().score.threshold == Settings().score.threshold
    assert "score.threshold" in cs.problem and "gone.x" in cs.problem


def test_restart_flag_and_listeners(cs):
    seen = []
    cs.subscribe(lambda s: seen.append(s.port))
    cs.subscribe(lambda s: 1 / 0)                                             # a broken listener can't block a save
    r = cs.save({"port": 9000})
    assert r["ok"] and r["restart"] == ["port"] and seen == [9000]


def test_running_job_keeps_its_settings_new_job_gets_new_ones(cs, tmp_path, monkeypatch):
    got, gate = [], threading.Event()

    def fake_job(jid, url, s, store, stop):
        got.append(s.score.threshold)
        gate.wait(2)
    from clipmind import jobs
    monkeypatch.setattr(jobs, "run_vod_job", fake_job)
    store = Store(tmp_path / "db.sqlite")
    jm = JobManager(cs.get, store)
    a = jm.start("u", "vod")
    old = cs.get()
    assert cs.save({"score.threshold": 8.0})["ok"]
    b = jm.start("u", "vod")
    gate.set()
    jm.join(a), jm.join(b)
    assert got == [6.0, 8.0] and old.score.threshold == 6.0


def test_learner_follows_new_scoring_rule(cs, tmp_path):
    lr = feedback.Learner(Store(tmp_path / "db.sqlite"), cs.get())
    assert lr.model().threshold == 6.0
    assert cs.save({"score.threshold": 7.0})["ok"]
    lr.reconfigure(cs.get())
    assert lr.model().threshold == 7.0


def test_rate_limit_setting_applies_to_the_shared_limiter(cs):
    assert cs.save({"score.llm_requests_per_minute": 30})["ok"]
    assert llm.limiter_for(cs.get()).interval == 2.0


def test_edited_guidance_cannot_break_the_reply_format(cs):
    assert cs.save({"score.judge_guidance": "Only score clips with {pre_s} s of setup. Braces {like this} are fine.",
                    "titles.guidance": "Short titles, {ideal_min}-{ideal_max} chars. {unknown} stays."})["ok"]
    s = cs.get()
    rubric = llm.MistralJudge(s).rubric()
    assert "28 s of setup" in rubric and "{like this}" in rubric and rubric.rstrip().endswith("}]}")
    assert fill(s.titles.guidance, ideal_min=45, ideal_max=65) == "Short titles, 45-65 chars. {unknown} stays."
    assert '"titles"' in titles.REPLY_FORMAT


def test_env_file_writing_keeps_other_lines_and_is_private(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# keys\nOTHER=1\nexport MISTRAL_API_KEY=old\n")
    write_env_var(p, "MISTRAL_API_KEY", "newkey123")
    assert p.read_text() == "# keys\nOTHER=1\nMISTRAL_API_KEY=newkey123\n"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    write_env_var(p, "MISTRAL_API_KEY", "")
    assert p.read_text() == "# keys\nOTHER=1\n"


def test_secret_goes_to_the_env_file_not_settings_json(cs, tmp_path, monkeypatch):
    env = tmp_path / "secrets.env"
    env.write_text("OTHER=1\n")
    monkeypatch.setattr(settings_store, "_env_files", lambda: [env])
    monkeypatch.setattr(settings_store, "_keys_file", lambda: env)
    monkeypatch.delenv("ASSEMBLYAI_API_KEY", raising=False)
    assert cs.set_secret("assemblyai_api_key", "abc123")["ok"]
    assert "ASSEMBLYAI_API_KEY=abc123" in env.read_text() and not cs.path.exists()
    assert not cs.set_secret("assemblyai_api_key", "has space")["ok"]
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "fromenv")
    r = cs.set_secret("assemblyai_api_key", "abc")
    assert not r["ok"] and "environment variable" in r["message"]


def test_api_save_and_errors(tmp_path, monkeypatch):
    import importlib
    import sys

    from fastapi.testclient import TestClient
    monkeypatch.setenv("CLIPMIND_DATA_DIR", str(tmp_path))
    sys.modules.pop("clipmind.app", None)
    app_mod = importlib.import_module("clipmind.app")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")  # as the browser opens it
    assert client.get("/settings").status_code == 200 and client.get("/static/app.css").status_code == 200
    assert client.get("/favicon.ico").headers["content-type"] == "image/png"          # app icon (window, taskbar)
    assert 'href="/static/icon.svg"' in client.get("/").text and client.get("/static/icon.svg").status_code == 200
    assert len(client.get("/api/config").json()["fields"]) == len(FIELDS)
    r = client.post("/api/config", json={"changes": {"score.threshold": 42}})
    assert r.status_code == 422 and "score.threshold" in r.json()["detail"]["errors"]
    r = client.post("/api/config", json={"changes": {"score.threshold": 7}})
    assert r.status_code == 200 and app_mod.cfg().score.threshold == 7
    assert client.get("/api/settings").json()["threshold"] == 7
    assert app_mod.learner.s.score.threshold == 7                             # shared learner was told
    sys.modules.pop("clipmind.app", None)


def test_new_key_goes_to_the_keys_file_existing_key_stays_where_it_is(tmp_path, monkeypatch):
    legacy, keys = tmp_path / "parent.env", tmp_path / "data" / ".env"     # keys folder does not exist yet
    legacy.write_text("MISTRAL_API_KEY=old\n")
    monkeypatch.setattr(settings_store, "_env_files", lambda: [legacy, keys])
    monkeypatch.setattr(settings_store, "_keys_file", lambda: keys)
    assert settings_store.env_file_for("MISTRAL_API_KEY") == legacy         # an existing setup keeps working
    assert settings_store.env_file_for("ASSEMBLYAI_API_KEY") == keys        # a fresh setup writes here
    write_env_var(keys, "ASSEMBLYAI_API_KEY", "k1")
    assert keys.read_text() == "ASSEMBLYAI_API_KEY=k1\n"


def test_docker_note_only_inside_docker(cs, monkeypatch):
    def note():
        return {f["path"]: f for f in cs.schema()["fields"]}["downloads.cookies_from_browser"].get("note")
    monkeypatch.setattr(settings_store, "IN_DOCKER", False)
    assert note() is None
    monkeypatch.setattr(settings_store, "IN_DOCKER", True)
    assert "Docker" in note()
