"""Vertical 9:16 render with ffmpeg: gameplay on top + facecam below, or blurred-background fallback."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .config import RenderSettings
from .facecam import Box


def _esc(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def build_filter(src_w: int, src_h: int, cam: Box | None, cfg: RenderSettings,
                 ass: Path | None) -> str:
    W, H = cfg.width, cfg.height
    if cam:
        top_h = int(H * cfg.gameplay_ratio) // 2 * 2
        bot_h = H - top_h
        # gameplay: the full frame with the facecam area kept (streamers' overlays are small), fit to top slot
        parts = [
            "[0:v]split=2[g][c]",
            f"[g]scale={W}:{top_h}:force_original_aspect_ratio=increase,crop={W}:{top_h}[top]",
            f"[c]crop={cam.as_filter()},scale={W}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={W}:{bot_h}[bot]",
            "[top][bot]vstack=inputs=2[v]",
        ]
    else:
        parts = [
            "[0:v]split=2[bg][fg]",
            f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:6,eq=brightness=-0.06[b]",
            f"[fg]scale={W}:-2[f]",
            "[b][f]overlay=(W-w)/2:(H-h)/2[v]",
        ]
    last = "v"
    if ass is not None:
        parts.append(f"[{last}]subtitles='{_esc(ass)}'[vs]")
        last = "vs"
    parts.append(f"[{last}]format=yuv420p[out]")
    return ";".join(parts)


def render_clip(src: Path, out: Path, start: float, end: float, src_size: tuple[int, int],
                cam: Box | None, cfg: RenderSettings, ass: Path | None = None) -> Path:
    """Cut [start,end] (seconds inside `src`) and render the vertical clip."""
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = build_filter(src_size[0], src_size[1], cam, cfg, ass)
    venc = (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", str(cfg.crf)] if cfg.use_nvenc else
            ["-c:v", "libx264", "-preset", cfg.preset, "-crf", str(cfg.crf)])
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src),
           "-filter_complex", vf, "-map", "[out]", "-map", "0:a:0?", *venc, "-r", str(cfg.fps),
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out
