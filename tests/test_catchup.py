"""Live catch-up: moments from the already-aired part are found, stored in stream time and rendered from the DVR."""
import subprocess
import threading
from typing import ClassVar

import numpy as np
import pytest

from clipmind import feedback, live
from clipmind.config import Settings
from clipmind.models import Candidate, SourceInfo, Word
from clipmind.store import Store

SR = 16000
AIRED_FROM = 1000.0   # the DVR window starts here in stream time
SHOUT_AT = 600        # seconds into the window


class FakeDvr:
    sections: ClassVar[list] = []

    def __init__(self, url, max_height, workers=8):
        pass

    def head(self):
        return 999, AIRED_FROM + 900.0

    def audio_wav(self, start, end, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        x = np.random.default_rng(0).normal(0, 0.01, int((end - start) * SR)).astype(np.float32)
        x[SHOUT_AT * SR:(SHOUT_AT + 3) * SR] *= 40
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-", str(dest)],
                       input=x.tobytes(), check=True)
        return dest, start

    def section(self, start, end, dest):
        FakeDvr.sections.append((start, end))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        return dest, start - 1.0


def fake_understand(cands, pcm, info, s, judge, progress=None, learner=None):
    for c in cands:
        c.transcript, c.words = "bhai kya hua", [Word(c.peak_s - 1, c.peak_s, "bhai")]
        c.llm_score = 9.0
        learner.score(c, info.channel)


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = Settings(data_dir=tmp_path)
    s.feedback.explore_per_job = 0
    monkeypatch.setattr(live, "LiveDvr", FakeDvr)
    monkeypatch.setattr(live, "understand", fake_understand)
    monkeypatch.setattr(live, "safe_facecam", lambda p, s=None: (None, (1080, 1920)))
    rendered = []

    def fake_render(c, src, off, cam, size, out_dir, s):
        rendered.append((c.start_s, off))
        c.clip_path = str(out_dir / "x.mp4")
    monkeypatch.setattr(live, "render_one", fake_render)
    store = Store(tmp_path / "db.sqlite")
    job = store.create_job("u", "live")
    FakeDvr.sections = []
    return s, store, job, rendered


def test_catch_up_finds_aired_moment_in_stream_time(env, tmp_path):
    s, store, job, rendered = env
    info = SourceInfo(url="u", video_id="v", title="t", channel="ch", is_live=True, duration_s=None, language="hi")
    state = {"msg": "", "rec_offset": AIRED_FROM + 900.0}
    s.live.catchup_max_hours = 900 / 3600   # window = 900 s before the recording began
    lr = feedback.get_learner(store, s)
    live._catch_up(job, info, s, store, threading.Event(), None, lr, tmp_path / "job", tmp_path / "clips", state, [])
    clips = store.list_clips(job)
    top = max(clips, key=lambda c: c["signal_score"])
    assert abs(top["peak_s"] - (AIRED_FROM + SHOUT_AT)) <= 5, top["peak_s"]
    assert "aired before recording (DVR)" in top["data"]["reasons"]
    assert top["data"]["words"][0]["start"] > AIRED_FROM            # words moved to stream time too
    assert top["clip_path"] and rendered
    start, off = rendered[0]
    assert start == pytest.approx(top["start_s"]) and off == pytest.approx(FakeDvr.sections[0][0] - 1.0)
    assert state["msg"].startswith("catch-up done")


def test_catch_up_skips_a_stream_that_just_started(env, tmp_path):
    s, store, job, _ = env
    info = SourceInfo(url="u", video_id="v", title="t", channel="ch", is_live=True, duration_s=None, language="en")
    state = {"msg": "", "rec_offset": 60.0}
    live._catch_up(job, info, s, store, threading.Event(), None, feedback.get_learner(store, s),
                   tmp_path / "job", tmp_path / "clips", state, [])
    assert store.list_clips(job) == [] and "nothing aired" in state["msg"]


def test_catch_up_failure_is_contained(env, tmp_path, monkeypatch):
    s, store, job, _ = env

    class Broken(FakeDvr):
        def __init__(self, *a, **kw):
            raise RuntimeError("this live stream has no rewindable (DVR) formats")
    monkeypatch.setattr(live, "LiveDvr", Broken)
    state = {"msg": ""}
    info = SourceInfo(url="u", video_id="v", title="t", channel="ch", is_live=True, duration_s=None, language="en")
    live._catch_up(job, info, s, store, threading.Event(), None, feedback.get_learner(store, s),
                   tmp_path / "job", tmp_path / "clips", state, [])
    assert state["msg"].startswith("catch-up failed") and "DVR" in state["msg"]


def test_shift_moves_all_times():
    c = Candidate(peak_s=10, start_s=0, end_s=20, signal_score=5, words=[Word(1, 2, "a")])
    d = live._shift(c, 100)
    assert (d["peak_s"], d["start_s"], d["end_s"]) == (110, 100, 120) and d["words"][0]["start"] == 101
    assert c.peak_s == 10  # the live loop keeps rendering in recording time


def test_facecam_box_is_json_safe():
    import json

    import numpy as np

    from clipmind.facecam import Box
    b = Box(1, 2, 3, 4)
    b.face_cx, b.face_cy = round(float(np.float64(1.234)), 1), round(float(np.float64(2.0)), 1)
    json.dumps(b.__dict__)


def test_cam_crop_keeps_the_face_in_view():
    from clipmind.facecam import Box
    from clipmind.render import _cam_fit
    low_face = Box(0, 0, 276, 296, face_cx=188.0, face_cy=60.0)   # face near the top of a tall box
    f = _cam_fit(low_face, 1080, 806)
    w, h, x, y = (int(v) for v in f.split("crop=")[1].split(":"))
    k = max(1080 / 276, 806 / 296)
    assert y <= 60 * k <= y + h and x <= 188 * k <= x + w
