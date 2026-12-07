"""New versions: a daily check, and the one-click update.

The check asks GitHub for the latest release, at most once a day (Settings > App > Check for updates). The request
carries nothing about you: no settings, keys or clips, only clipmind's version in the User-Agent.

How a copy updates depends on how it was installed:
  linux    the Linux package (install.sh leaves a .installed marker): update.sh downloads the new package, checks its
           SHA-256, keeps the old program files for a rollback, runs the new install.sh and starts clipmind again.
  windows  the Windows package (Docker; the compose file sets CLIPMIND_PACKAGE=windows): the app can't touch the
           files outside its container, so it leaves data/.update-to for the launcher, which closes the window, runs
           launcher/update.ps1 (download, check, swap the files, new Docker image) and opens clipmind again.
  manual   anything else (a source checkout, your own Docker setup): the notice links to the release.
Your clips, settings and keys stay where they are in every case.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .config import IN_DOCKER, ROOT, Settings

log = logging.getLogger(__name__)

LATEST_API = os.environ.get("CLIPMIND_UPDATE_API",
                            "https://api.github.com/repos/Paritsingla7/clipmind/releases/latest")
CHECK_EVERY_S = 86400
REQUEST_FILE = ".update-to"  # in the data folder: the Windows launcher applies it


def parse(v: str) -> tuple[int, ...]:
    """'v0.10.2' -> (0, 10, 2). Anything after the numbers (-rc1) is ignored."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def newer(latest: str, current: str) -> bool:
    a, b = parse(latest), parse(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def install_mode(root: Path = ROOT, in_docker: bool = IN_DOCKER) -> str:
    if os.environ.get("CLIPMIND_PACKAGE") == "windows":
        return "windows"
    if not in_docker and (root / ".installed").exists() and (root / "update.sh").exists():
        return "linux"
    return "manual"


class Updates:
    def __init__(self, settings: Callable[[], Settings], http: httpx.Client | None = None,
                 current: str = __version__, root: Path = ROOT):
        self._settings = settings
        self._http = http or httpx.Client(timeout=20, headers={"User-Agent": f"clipmind/{current}",
                                                               "Accept": "application/vnd.github+json"})
        self.current = current
        self.root = root
        self._lock = threading.Lock()
        self._latest: dict[str, Any] | None = None
        self._checked = 0.0
        self.error = ""

    @property
    def _work(self) -> Path:
        return self._settings().data_dir / ".update"

    def mode(self) -> str:
        return install_mode(self.root)

    def latest(self, force: bool = False) -> dict[str, Any] | None:
        """The newest release: {version, page, assets: {name: {url, sha256}}}, cached for a day."""
        if not self._settings().check_updates:  # off = clipmind never contacts GitHub, not even on request
            return None
        with self._lock:
            if not force and self._latest is not None and time.time() - self._checked < CHECK_EVERY_S:
                return self._latest
            self._checked = time.time()
            try:
                r = self._http.get(LATEST_API)
                r.raise_for_status()
                d = r.json()
            except (httpx.HTTPError, ValueError) as e:
                self.error = f"could not check for updates ({type(e).__name__})"
                log.info("%s", self.error)
                return self._latest
            assets = {}
            for a in d.get("assets") or []:
                digest = a.get("digest") or ""
                assets[a["name"]] = {"url": a["browser_download_url"],
                                     "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else ""}
            self._latest = {"version": str(d.get("tag_name", "")).lstrip("v"), "page": d.get("html_url", ""),
                            "assets": assets}
            self.error = ""
            return self._latest

    def _asset(self, version: str) -> dict[str, str] | None:
        lt = self._latest or {}
        kind = {"linux": "linux.tar.gz", "windows": "windows.zip"}.get(self.mode())
        return lt.get("assets", {}).get(f"clipmind-{version}-{kind}") if kind else None

    def status(self, busy_jobs: int = 0) -> dict[str, Any]:
        lt = self.latest()
        out: dict[str, Any] = {"current": self.current, "mode": self.mode(), "enabled": self._settings().check_updates,
                               "latest": None, "newer": False, "page": "", "can_install": False, "busy": busy_jobs,
                               "error": self.error, "pending": (self._settings().data_dir / REQUEST_FILE).exists()}
        if lt and lt.get("version"):
            out.update(latest=lt["version"], page=lt["page"], newer=newer(lt["version"], self.current))
            out["can_install"] = bool(out["newer"] and self._asset(lt["version"]))
        last = self._work / "result.json"
        if last.exists():  # what the last update did (written by update.sh / update.ps1)
            try:
                out["last_update"] = json.loads(last.read_text())
            except ValueError:
                pass
        return out

    def install(self, busy_jobs: int) -> dict[str, Any]:
        """Start updating to the latest release. Refused while jobs run (they would be cut off)."""
        if busy_jobs:
            raise RuntimeError(f"{busy_jobs} job(s) still running: update when they are done, or stop them first")
        if not self._settings().check_updates:
            raise RuntimeError("update checks are off (Settings > App)")
        lt = self.latest(force=True)
        if not lt or not newer(lt.get("version", ""), self.current):
            raise RuntimeError("this is already the latest version")
        asset = self._asset(lt["version"])
        if not asset:
            raise RuntimeError("this copy can't update itself: download the new version from the release page")
        work = self._work
        work.mkdir(parents=True, exist_ok=True)
        (work / "result.json").unlink(missing_ok=True)
        if self.mode() == "windows":
            (self._settings().data_dir / REQUEST_FILE).write_text(
                f"{lt['version']}\n{asset['url']}\n{asset['sha256']}\n", encoding="ascii")
            return {"started": True, "version": lt["version"],
                    "message": "clipmind closes and opens again with the new version in a minute or two"}
        # a copy runs: the install it does replaces update.sh, and bash reads a script as it goes
        script = work / "update-run.sh"
        shutil.copy2(self.root / "update.sh", script)
        log_file = (work / "update.log").open("ab")
        subprocess.Popen([str(script), lt["version"], asset["url"], asset["sha256"]],
                         stdout=log_file, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env={**os.environ, "CLIPMIND_ROOT": str(self.root)},
                         start_new_session=True, cwd=self.root)  # its own session: it outlives this app
        return {"started": True, "version": lt["version"],
                "message": "clipmind closes and opens again with the new version in a minute or two"}
