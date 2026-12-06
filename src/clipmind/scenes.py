"""Drop moments that happen on a non-gameplay screen, before they are rendered (idea from SheeshifyClipz).

clipmind finds moments from audio alone, so a loud moment can land on a "starting soon", BRB or loading screen,
or (for gaming channels) on a camera-only shot. Each kept moment's video is downloaded for rendering anyway, so it
is checked here first, from a few small gray frames:
 - a still screen: the picture barely changes between frames two seconds apart;
 - a camera shot (filter "gameplay" only): a big face fills the frame, outside the facecam overlay.
If most frames are like that, the moment is dropped instead of rendered.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .config import Settings
from .facecam import Box
from .models import Candidate

log = logging.getLogger(__name__)

W, H = 320, 180
STEP_S = 2.0
STATIC_DIFF = 1.2     # mean change (0-255) between frames 2 s apart below which the screen is still
BIG_FACE = 0.11       # a face this wide (share of the frame) is a camera shot


def frames(src: Path, start: float, length: float) -> np.ndarray:
    """Gray W x H frames every STEP_S seconds of [start, start + length] inside `src`."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{length:.2f}", "-i", str(src), "-an",
           "-vf", f"fps=1/{STEP_S},scale={W}:{H},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=False, timeout=120).stdout
    f = np.frombuffer(raw, np.uint8)
    return f[: len(f) // (W * H) * (W * H)].reshape(-1, H, W)


_cascade: cv2.CascadeClassifier | None = None


def big_faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    global _cascade
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(cv2.data.haarcascades +  # type: ignore[attr-defined]
                                         "haarcascade_frontalface_default.xml")
    side = int(W * BIG_FACE)
    return [tuple(int(v) for v in f) for f in  # type: ignore[misc]
            _cascade.detectMultiScale(cv2.equalizeHist(gray), 1.1, 5, minSize=(side, side))]


def judge(fr: np.ndarray, mode: str, cam: Box | None, src_w: int, src_h: int) -> tuple[float, str]:
    """(share of frames that are not gameplay, what they mostly are)."""
    n = len(fr)
    if n < 3 or mode == "off":
        return 0.0, ""
    still = np.zeros(n, bool)
    diffs = np.abs(np.diff(fr.astype(np.int16), axis=0)).mean(axis=(1, 2))
    for i, d in enumerate(diffs):          # a frame is still if it barely differs from its neighbour
        if d < STATIC_DIFF:
            still[i] = still[i + 1] = True
    camera = np.zeros(n, bool)
    if mode == "gameplay":
        for i, g in enumerate(fr):
            for x, y, w, h in big_faces(g):
                cx, cy = (x + w / 2) * src_w / W, (y + h / 2) * src_h / H
                in_cam = cam is not None and cam.x <= cx <= cam.x + cam.w and cam.y <= cy <= cam.y + cam.h
                if not in_cam:
                    camera[i] = True
                    break
    bad = still | camera
    share = float(bad.mean())
    kind = "still screen" if still.sum() >= camera.sum() else "camera shot"
    return share, kind


def keep(c: Candidate, src: Path, src_offset_s: float, cam: Box | None, size: tuple[int, int],
         s: Settings) -> bool:
    """False (and the moment marked dropped) when it is mostly not gameplay. Never fails a render: errors keep it."""
    mode = s.detect.scene_filter
    if mode == "off":
        return True
    try:
        share, kind = judge(frames(src, c.start_s - src_offset_s, c.end_s - c.start_s), mode, cam, *size)
    except Exception as e:
        log.warning("scene check failed at %ss, keeping the clip: %s", int(c.peak_s), e)
        return True
    if share < s.detect.scene_max_share:
        return True
    c.decision = "drop"
    c.explore = False
    c.reasons.append(f"{kind} for {share:.0%} of the clip, not gameplay")
    log.info("dropped moment at %ss: %s %.0f%%", int(c.peak_s), kind, share * 100)
    return False
