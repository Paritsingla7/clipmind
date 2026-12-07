"""clipmind: find, score and cut the best moments of live or finished streams."""
from __future__ import annotations

from pathlib import Path


def _version() -> str:
    """The version in pyproject.toml next to this code (source checkout, the Linux install and the Docker image all
    have it), else the installed package's. Package info alone can be stale in an editable install."""
    try:
        import tomllib
        d = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
        if d.get("project", {}).get("name") == "clipmind":
            return str(d["project"]["version"])
    except (OSError, ValueError, KeyError):
        pass
    try:
        from importlib.metadata import version
        return version("clipmind")
    except Exception:
        return "0.0.0"


__version__ = _version()
