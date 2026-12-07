"""New versions: comparing versions, the daily check (against a fake GitHub), and how each kind of install updates."""
import json

import httpx
import pytest

from clipmind import updates
from clipmind.config import Settings


def release(version="0.5.0", sha="ab" * 32):
    return {"tag_name": f"v{version}", "html_url": f"https://github.com/x/y/releases/tag/v{version}", "assets": [
        {"name": f"clipmind-{version}-linux.tar.gz", "browser_download_url": f"https://dl/{version}.tar.gz",
         "digest": f"sha256:{sha}"},
        {"name": f"clipmind-{version}-windows.zip", "browser_download_url": f"https://dl/{version}.zip"}]}


def checker(tmp_path, body=None, current="0.4.0", status=200, root=None, **kw):
    calls = []

    def github(req):
        calls.append(str(req.url))
        return httpx.Response(status, json=body if body is not None else release())
    s = Settings(data_dir=tmp_path / "data", **kw)
    u = updates.Updates(lambda: s, httpx.Client(transport=httpx.MockTransport(github)), current=current,
                        root=root or tmp_path)
    return u, calls, s


@pytest.mark.parametrize("a,b,want", [("0.5.0", "0.4.0", True), ("0.10.0", "0.9.9", True), ("v0.4.1", "0.4.0", True),
                                      ("0.4.0", "0.4.0", False), ("0.4", "0.4.0", False), ("0.3.9", "0.4.0", False),
                                      ("1.0.0-rc1", "0.9", True), ("", "0.1", False)])
def test_version_compare(a, b, want):
    assert updates.newer(a, b) is want


def test_install_kinds(tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPMIND_PACKAGE", raising=False)
    assert updates.install_mode(tmp_path, in_docker=False) == "manual"          # a source checkout
    (tmp_path / ".installed").write_text("linux")
    (tmp_path / "update.sh").write_text("#!/bin/sh")
    assert updates.install_mode(tmp_path, in_docker=False) == "linux"
    assert updates.install_mode(tmp_path, in_docker=True) == "manual"           # your own Docker setup
    monkeypatch.setenv("CLIPMIND_PACKAGE", "windows")
    assert updates.install_mode(tmp_path, in_docker=True) == "windows"


def test_check_once_a_day_and_offer(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_PACKAGE", "windows")
    u, calls, _ = checker(tmp_path)
    st = u.status()
    assert st["latest"] == "0.5.0" and st["newer"] and st["can_install"] and st["mode"] == "windows"
    u.status()
    assert len(calls) == 1                                                      # cached for a day
    u.latest(force=True)
    assert len(calls) == 2


def test_off_means_no_request(tmp_path):
    u, calls, _ = checker(tmp_path, check_updates=False)
    assert u.status()["latest"] is None and calls == []


def test_github_down_is_quiet(tmp_path):
    u, _, _ = checker(tmp_path, status=503)
    st = u.status()
    assert st["latest"] is None and not st["newer"] and "could not check" in st["error"]


def test_up_to_date_and_manual_installs_dont_install(tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPMIND_PACKAGE", raising=False)
    u, _, _ = checker(tmp_path, current="0.5.0")
    assert not u.status()["newer"]
    with pytest.raises(RuntimeError, match="already the latest"):
        u.install(0)
    u, _, _ = checker(tmp_path)                                                 # a source checkout
    st = u.status()
    assert st["newer"] and not st["can_install"]
    with pytest.raises(RuntimeError, match="can't update itself"):
        u.install(0)


def test_windows_install_leaves_a_request_for_the_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_PACKAGE", "windows")
    u, _, s = checker(tmp_path)
    with pytest.raises(RuntimeError, match="still running"):
        u.install(busy_jobs=1)                                                  # never cuts off a job
    r = u.install(0)
    assert r["started"] and r["version"] == "0.5.0"
    assert (s.data_dir / ".update-to").read_text().splitlines() == ["0.5.0", "https://dl/0.5.0.zip", ""]
    assert u.status()["pending"]


def test_linux_install_runs_a_copy_of_the_updater(tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPMIND_PACKAGE", raising=False)
    monkeypatch.setattr(updates, "install_mode", lambda root=None, in_docker=None: "linux")
    (tmp_path / "update.sh").write_text("#!/bin/sh\n")
    ran = {}
    monkeypatch.setattr(updates.subprocess, "Popen", lambda args, **kw: ran.update(args=args, env=kw["env"]))
    u, _, s = checker(tmp_path)
    u.install(0)
    assert ran["args"] == [str(s.data_dir / ".update" / "update-run.sh"), "0.5.0", "https://dl/0.5.0.tar.gz", "ab" * 32]
    assert ran["env"]["CLIPMIND_ROOT"] == str(tmp_path)


def test_a_failed_update_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_PACKAGE", "windows")
    u, _, s = checker(tmp_path, current="0.5.0")
    (s.data_dir / ".update").mkdir(parents=True)
    (s.data_dir / ".update" / "result.json").write_text(json.dumps({"ok": False, "version": "0.6.0", "detail": "x"}))
    assert u.status()["last_update"]["ok"] is False


def test_api(tmp_path, monkeypatch):
    import importlib
    import sys

    from fastapi.testclient import TestClient
    monkeypatch.setenv("CLIPMIND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLIPMIND_CHECK_UPDATES", "false")
    sys.modules.pop("clipmind.app", None)
    app_mod = importlib.import_module("clipmind.app")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
    st = client.get("/api/update").json()
    assert st["current"] == updates.__version__ and st["latest"] is None
    r = client.post("/api/update/install")
    assert r.status_code == 409 and "off" in r.json()["detail"]
