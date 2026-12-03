"""YouTube's 'most replayed' heatmap (finished videos only): a free audience-reaction signal."""
from __future__ import annotations

import numpy as np


def heatmap_to_seconds(heatmap: list[dict[str, float]], total_s: int) -> np.ndarray:
    """Resample the ~100 heatmap segments to a per-second 0..1 array."""
    out = np.zeros(total_s)
    for seg in heatmap:
        a, b = int(seg["start"]), int(np.ceil(seg["end"]))
        out[a:min(b, total_s)] = seg["value"]
    return out
