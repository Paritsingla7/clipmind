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
    assert c.decision == "drop" and c.reasons[-1].startswith("menu, map or waiting screen for 100%")


def test_moving_video_is_kept(tmp_path):
    src = video(tmp_path / "game.mp4", "mandelbrot=s=640x360:r=30")  # zooms: the whole picture changes
    c = cand()
    assert scenes.keep(c, src, 100, None, (640, 360), Settings(data_dir=tmp_path)) and c.decision == "keep"


def test_off_and_errors_keep_the_clip(tmp_path):
    src = video(tmp_path / "brb.mp4", "color=c=black:s=640x360:r=30")
    assert scenes.keep(cand(), src, 100, None, (640, 360), Settings(data_dir=tmp_path, detect={"scene_filter": "off"}))
    assert scenes.keep(cand(), tmp_path / "missing.mp4", 100, None, (640, 360), Settings(data_dir=tmp_path))


def test_animated_waiting_screen_is_a_screen():
    rng = np.random.default_rng(2)
    fr = np.full((10, scenes.H, scenes.W), 40, np.uint8)
    fr[:, 20:60, 20:60] = rng.integers(0, 255, (10, 40, 40))   # a small looping animation
    assert scenes.judge(fr, "screens", None, 1920, 1080) == (1.0, "menu, map or waiting screen")


def test_camera_scenes_and_shots(monkeypatch):
    rng = np.random.default_rng(1)
    moving = rng.integers(0, 255, (8, scenes.H, scenes.W), dtype=np.uint8)      # gameplay
    chatting = np.full((8, scenes.H, scenes.W), 40, np.uint8)
    chatting[:, 30:90, 120:200] = rng.integers(0, 255, (8, 60, 80))            # only the camera area moves
    monkeypatch.setattr(scenes, "faces", lambda g, m: [(120, 40, 80, 80)])     # a big face mid-frame
    assert scenes.judge(moving, "screens", None, 1920, 1080) == (0.0, "")
    assert scenes.judge(chatting, "screens", None, 1920, 1080) == (0.0, "camera scene")   # kept by default
    assert scenes.judge(chatting, "gameplay", None, 1920, 1080)[0] == 1.0
    assert scenes.judge(moving, "gameplay", None, 1920, 1080) == (1.0, "camera shot")
    # the same face inside the facecam overlay is the facecam, not a camera shot
    cam = Box(x=600, y=150, w=500, h=500)
    assert scenes.judge(moving, "gameplay", cam, 1920, 1080)[0] == 0.0
