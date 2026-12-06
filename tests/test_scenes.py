"""Non-gameplay screens are skipped before rendering; gameplay and errors are never blocked."""
import shutil
import subprocess

import numpy as np
import pytest

from clipmind import scenes
from clipmind.config import Settings
from clipmind.facecam import Box
from clipmind.models import Candidate

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def video(path, source):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-t", "20", "-pix_fmt", "yuv420p",
                    str(path)], check=True)
    return path


def cand():
    return Candidate(peak_s=110, start_s=102, end_s=118, signal_score=7, decision="keep")


def test_still_screen_is_dropped(tmp_path):
    src = video(tmp_path / "brb.mp4", "color=c=0x2b1055:s=640x360:r=30")
    c = cand()
    assert not scenes.keep(c, src, 100, None, (640, 360), Settings(data_dir=tmp_path))
    assert c.decision == "drop" and c.reasons[-1].startswith("still screen for 100%")


def test_moving_video_is_kept(tmp_path):
    src = video(tmp_path / "game.mp4", "testsrc2=s=640x360:r=30")
    c = cand()
    assert scenes.keep(c, src, 100, None, (640, 360), Settings(data_dir=tmp_path)) and c.decision == "keep"


def test_off_and_errors_keep_the_clip(tmp_path):
    src = video(tmp_path / "brb.mp4", "color=c=black:s=640x360:r=30")
    assert scenes.keep(cand(), src, 100, None, (640, 360), Settings(data_dir=tmp_path, detect={"scene_filter": "off"}))
    assert scenes.keep(cand(), tmp_path / "missing.mp4", 100, None, (640, 360), Settings(data_dir=tmp_path))


def test_camera_shot_only_in_gameplay_mode(monkeypatch):
    rng = np.random.default_rng(1)
    fr = rng.integers(0, 255, (8, scenes.H, scenes.W), dtype=np.uint8)   # moving picture
    monkeypatch.setattr(scenes, "big_faces", lambda g: [(120, 40, 80, 80)])  # a big face mid-frame
    assert scenes.judge(fr, "screens", None, 1920, 1080) == (0.0, "still screen")
    share, kind = scenes.judge(fr, "gameplay", None, 1920, 1080)
    assert share == 1.0 and kind == "camera shot"
    # the same face inside the facecam overlay is the facecam, not a camera shot
    cam = Box(x=600, y=150, w=500, h=500)
    assert scenes.judge(fr, "gameplay", cam, 1920, 1080)[0] == 0.0
