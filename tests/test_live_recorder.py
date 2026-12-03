"""Live recorder: restarts keep one timeline, and a hung download is noticed."""
import subprocess
import time

from clipmind import live
from clipmind.config import Settings


class FakeProc:
    def __init__(self):
        self.code = None
        self.stdout = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.code = -9


def fake_popen(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProc())


def write_list(path, rows):
    path.write_text("".join(f"{n},{a:.6f},{b:.6f}\n" for n, a, b in rows))


def test_parts_share_one_timeline(tmp_path, monkeypatch):
    fake_popen(monkeypatch)
    rec = live.Recorder("u", tmp_path, Settings(data_dir=tmp_path))
    rec.start()
    write_list(rec.parts[0][0], [(f"seg_{i:06d}.ts", i * 10.0, i * 10.0 + 10) for i in range(6)])
    segs = rec.segments()
    assert segs[-1][2] == 60.0 and rec.wall0 is not None
    rec.wall0 -= 40  # pretend the recording started 40 s earlier than measured: the stall lasted 40 s
    rec.restart()
    assert rec.restarts == 1 and rec.parts[1][1] == "p01_" and rec.parts[1][2] >= 99.0
    write_list(rec.parts[1][0], [("p01_000000.ts", 0.0, 10.0), ("p01_000001.ts", 10.0, 20.0)])
    segs = rec.segments()
    names = [p.name for p, _, _ in segs]
    assert names[-2:] == ["p01_000000.ts", "p01_000001.ts"] and len(set(names)) == len(names)
    starts = [a for _, a, _ in segs]
    assert starts == sorted(starts) and segs[6][1] >= 99.0  # the gap stays a gap, nothing overlaps


def test_stall_is_detected_and_reset_by_new_chunks(tmp_path, monkeypatch):
    fake_popen(monkeypatch)
    rec = live.Recorder("u", tmp_path, Settings(data_dir=tmp_path))
    rec.start()
    write_list(rec.parts[0][0], [("seg_000000.ts", 0.0, 10.0)])
    rec.segments()
    assert not rec.stalled(90)
    rec._last_growth = time.time() - 120
    rec.segments()                       # no new chunk
    assert rec.stalled(90)
    write_list(rec.parts[0][0], [("seg_000000.ts", 0.0, 10.0), ("seg_000001.ts", 10.0, 20.0)])
    rec.segments()                       # a new chunk arrived
    assert not rec.stalled(90)


def test_dead_recorder_is_not_called_stalled(tmp_path, monkeypatch):
    fake_popen(monkeypatch)
    rec = live.Recorder("u", tmp_path, Settings(data_dir=tmp_path))
    rec.start()
    rec._last_growth = time.time() - 999
    rec.ffmpeg.code = 1
    assert not rec.alive() and not rec.stalled(90)
