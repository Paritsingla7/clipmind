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
CHANGE = 30           # a pixel "changes" if its brightness moves this much (0-255) at some point in the clip
SCREEN_SHARE = 0.2    # less of the picture than this ever changes: a menu, map, or (animated) waiting screen
BIG_FACE = 0.11       # a face this wide (share of the frame) is a camera shot
FACE = 0.06           # a face this wide makes a low-motion scene a camera scene (just chatting), not a screen


def frames(src: Path, start: float, length: float) -> np.ndarray:
    """Gray W x H frames every STEP_S seconds of [start, start + length] inside `src`."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{length:.2f}", "-i", str(src), "-an",
           "-vf", f"fps=1/{STEP_S},scale={W}:{H},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=False, timeout=120).stdout
    f = np.frombuffer(raw, np.uint8)
    return f[: len(f) // (W * H) * (W * H)].reshape(-1, H, W)


_cascade: cv2.CascadeClassifier | None = None


def faces(gray: np.ndarray, min_share: float) -> list[tuple[int, int, int, int]]:
    global _cascade
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(cv2.data.haarcascades +  # type: ignore[attr-defined]
                                         "haarcascade_frontalface_default.xml")
    side = int(W * min_share)
    return [tuple(int(v) for v in f) for f in  # type: ignore[misc]
            _cascade.detectMultiScale(cv2.equalizeHist(gray), 1.1, 5, minSize=(side, side))]


def _face_outside_cam(fr: np.ndarray, min_share: float, cam: Box | None, src_w: int, src_h: int) -> np.ndarray:
    """Per frame: a face at least `min_share` wide that is not the facecam overlay."""
    out = np.zeros(len(fr), bool)
    for i, g in enumerate(fr):
        for x, y, w, h in faces(g, min_share):
            cx, cy = (x + w / 2) * src_w / W, (y + h / 2) * src_h / H
            if not (cam is not None and cam.x <= cx <= cam.x + cam.w and cam.y <= cy <= cam.y + cam.h):
                out[i] = True
                break
    return out


def judge(fr: np.ndarray, mode: str, cam: Box | None, src_w: int, src_h: int) -> tuple[float, str]:
    """(share of the clip that is not gameplay, what it is).

    A screen (menu, map, starting soon, BRB, even animated): less than SCREEN_SHARE of the picture ever changes,
    while gameplay moves the camera and changes nearly all of it. A low-motion scene with a face in it is a
    camera scene (just chatting): dropped only in "gameplay" mode. "gameplay" mode also drops camera shots
    (a big face outside the facecam overlay) frame by frame.
    """
    n = len(fr)
    if n < 3 or mode == "off":
        return 0.0, ""
    changing = float(((fr.max(axis=0).astype(np.int16) - fr.min(axis=0)) > CHANGE).mean())
    if changing < SCREEN_SHARE:
        if mode == "gameplay":
            return 1.0, "menu, map or waiting screen"
        with_face = _face_outside_cam(fr, FACE, cam, src_w, src_h).mean() >= 0.3
        return (0.0, "camera scene") if with_face else (1.0, "menu, map or waiting screen")
    if mode == "gameplay":
        return float(_face_outside_cam(fr, BIG_FACE, cam, src_w, src_h).mean()), "camera shot"
    return 0.0, ""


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
