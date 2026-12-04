"""Find the streamer's facecam box in a video, or report that there is none.

Strategy: sample frames, detect faces (OpenCV Haar, bundled with cv2) and keep a box only if a face
shows up at a stable position in most frames. The facecam overlay is then the face box grown to a
plausible rectangle and snapped to the nearest corner/edge of the frame.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# webcam faces measured on real streams: 3.8-8.4% of the frame width; a "starting soon" portrait: 24%
MAX_FACE_FRAC = 0.15  # default for settings.facecam.max_face_frac


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int
    face_cx: float | None = None   # face centre inside the box (box pixels), to aim the crop at the face
    face_cy: float | None = None

    def as_filter(self) -> str:
        return f"{self.w}:{self.h}:{self.x}:{self.y}"


def _sample_frames(video: Path, n: int = 8, scale_w: int = 960) -> list[np.ndarray]:
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True).stdout.strip() or 0)
    frames = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
             "-vf", f"scale={scale_w}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, check=False).stdout
        if raw:
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                frames.append(img)
    return frames


def probe_size(video: Path) -> tuple[int, int]:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0:s=x", str(video)], capture_output=True, text=True, check=True).stdout.strip()
    w, h = (int(v) for v in probe.splitlines()[0].split("x")[:2])
    return w, h


def _cluster(hits: list[tuple[float, float, float, float]], tol: float) -> list[tuple[float, float, float, float]]:
    """Biggest group of face boxes sitting at (almost) the same spot: the webcam, not a passing alert."""
    best: list = []
    for h in hits:
        cx, cy = h[0] + h[2] / 2, h[1] + h[3] / 2
        grp = [g for g in hits if abs(g[0] + g[2] / 2 - cx) < tol and abs(g[1] + g[3] / 2 - cy) < tol]
        if len(grp) > len(best):
            best = grp
    return best


def _persistent_edges(frames: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Median edge strength over time: overlay borders stay, moving gameplay edges average out."""
    mags = []
    for img in frames:
        g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
        gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
        mags.append((gx, gy))
    return np.median([m[0] for m in mags], axis=0), np.median([m[1] for m in mags], axis=0)


def _find_edge(profile: np.ndarray, start: int, stop: int, floor: float) -> int | None:
    """Strongest persistent line between start and stop (exclusive), if it beats the floor."""
    lo, hi = sorted((start, stop))
    lo, hi = max(lo, 0), min(hi, len(profile))
    if hi - lo < 2:
        return None
    seg = profile[lo:hi]
    k = int(np.argmax(seg))
    return lo + k if seg[k] > floor else None


def _face_cluster(frames: list[np.ndarray]) -> list[tuple[float, float, float, float]]:
    """Face detections that stay in the same place across frames (the biggest such group)."""
    fw = frames[0].shape[1]
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades +  # type: ignore[attr-defined]
                                     "haarcascade_frontalface_default.xml")
    hits: list[tuple[float, float, float, float]] = []
    for img in frames:
        gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
        for f in cascade.detectMultiScale(gray, 1.08, 5, minSize=(int(fw * 0.022), int(fw * 0.022))):
            x, y, w, h = (float(v) for v in f)
            hits.append((x, y, w, h))
    return _cluster(hits, tol=fw * 0.04)


def detect_facecam(video: Path, min_hits_ratio: float = 0.5,
                   max_face_frac: float = MAX_FACE_FRAC) -> tuple[Box | None, tuple[int, int]]:
    """Return (webcam box in source pixels or None, (src_w, src_h)).

    Clear evidence (a face in the same spot in >= half of 12 frames) is accepted at once. Weak but consistent
    evidence (2+ hits in one spot: small, side-on or glasses-wearing faces) earns a closer look at 36 frames,
    where the same spot must hold in >= 25% of them.
    """
    sw, sh = probe_size(video)
    frames = _sample_frames(video, n=12, scale_w=1280)
    if len(frames) < 4:
        return None, (sw, sh)
    fh, fw = frames[0].shape[:2]
    grp = _face_cluster(frames)
    if len(grp) < max(3, min_hits_ratio * len(frames)):
        if len(grp) < 2:
            return None, (sw, sh)
        frames = _sample_frames(video, n=36, scale_w=1280)
        if len(frames) < 12:
            return None, (sw, sh)
        grp = _face_cluster(frames)
        if len(grp) < max(5, 0.25 * len(frames)):
            return None, (sw, sh)
    fx, fy, fwid, fhei = np.median(np.array(grp), axis=0)
    if fwid > max_face_frac * fw:
        return None, (sw, sh)  # a huge still face is artwork or a cutscene, not a webcam overlay
    cx, cy = fx + fwid / 2, fy + fhei / 2
    if 0.3 * fw < cx < 0.7 * fw and 0.3 * fh < cy < 0.7 * fh:
        return None, (sw, sh)  # a face mid-screen is a game character, not a webcam overlay

    ex, ey = _persistent_edges(frames)
    span_y = slice(int(max(0, fy - 0.3 * fhei)), int(min(fh, fy + 1.3 * fhei)))
    col = ex[span_y, :].mean(axis=0)            # vertical borders -> strong x-gradient columns
    floor_x = float(np.percentile(col, 90)) * 1.5
    reach_x, reach_y = fwid * 4.5, fhei * 4.0
    left = _find_edge(col, int(fx - reach_x), int(fx - fwid * 0.25), floor_x)
    right = _find_edge(col, int(fx + fwid * 1.25), int(fx + fwid + reach_x), floor_x)
    x0 = left if left is not None else (0 if fx - reach_x < 0 else fx - fwid * 1.4)
    x1 = right if right is not None else (fw if fx + fwid + reach_x > fw else fx + fwid * 2.4)
    span_x = slice(int(max(0, x0 + 2)), int(min(fw, x1 - 2)))
    row = ey[:, span_x].mean(axis=1)
    floor_y = float(np.percentile(row, 90)) * 1.5
    top = _find_edge(row, int(fy - reach_y), int(fy - fhei * 0.2), floor_y)
    bot = _find_edge(row, int(fy + fhei * 1.3), int(fy + fhei + reach_y), floor_y)
    y0 = top if top is not None else (0 if fy - reach_y < 0 else fy - fhei * 1.0)
    y1 = bot if bot is not None else (fh if fy + fhei + reach_y > fh else fy + fhei * 2.2)
    bw, bh = x1 - x0, y1 - y0
    # sanity: a webcam is wider than the face and not most of the screen
    if not (fwid * 1.3 < bw < fw * 0.6 and fhei * 1.3 < bh < fh * 0.7):
        bw, bh = fwid * 2.6, fhei * 2.3
        x0 = float(np.clip(cx - bw / 2, 0, fw - bw))
        y0 = float(np.clip(cy - bh / 2, 0, fh - bh))
    k = sw / fw
    def even(v: float) -> int:
        return int(round(v * k / 2) * 2)
    box = Box(even(x0), even(y0), even(bw), even(bh))
    box.x, box.y = max(0, min(box.x, sw - box.w)), max(0, min(box.y, sh - box.h))
    box.face_cx, box.face_cy = round(float(cx * k - box.x), 1), round(float(cy * k - box.y), 1)  # JSON-safe
    return box, (sw, sh)
