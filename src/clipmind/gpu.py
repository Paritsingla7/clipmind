"""Make the pip-installed CUDA 12 libraries (cublas/cudnn) visible to ctranslate2.

ctranslate2 dlopen()s these at runtime; the system CUDA here is v13, so we preload the
bundled v12 libs globally before the first model load.
"""
from __future__ import annotations

import ctypes
import glob
import site
from pathlib import Path

_done = False


def preload_cuda_libs() -> list[str]:
    global _done
    loaded: list[str] = []
    if _done:
        return loaded
    roots = [Path(p) for p in site.getsitepackages()]
    patterns = ["nvidia/cublas/lib/libcublasLt.so.12", "nvidia/cublas/lib/libcublas.so.12",
                "nvidia/cudnn/lib/libcudnn.so.9"]
    for root in roots:
        for pat in patterns:
            for path in glob.glob(str(root / pat)):
                try:
                    ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)
                    loaded.append(path)
                except OSError:
                    pass
    _done = True
    return loaded


def cuda_available() -> bool:
    try:
        import ctranslate2
        preload_cuda_libs()
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False
