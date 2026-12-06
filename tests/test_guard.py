"""Requests another website makes through the browser are refused; the app's own pages and scripts are not."""
import importlib
import sys

from clipmind.guard import host_ok, refusal

LOCAL = "127.0.0.1:8765"


def r(method="POST", host=LOCAL, origin=None, site=None, listen="127.0.0.1", extra="", docker=False):
    return refusal(method, host, origin, site, listen, extra, docker)


def test_own_pages_and_scripts_pass():
    assert r(origin="http://127.0.0.1:8765") is None          # the app's own page
    assert r(host="localhost:8765", origin="http://localhost:8765") is None
    assert r(host="[::1]:8765", origin="http://[::1]:8765") is None
    assert r() is None                                         # curl / start.sh / stop.sh: no Origin
    assert r(site="same-origin") is None and r(site="none") is None
    assert r("GET", origin="https://evil.example") is None     # reads are safe: the browser hides the answer


def test_writes_from_other_sites_are_refused():
    assert r(origin="https://evil.example")
    assert r(origin="http://127.0.0.1:9999")                   # another local app on another port
    assert r(origin="null")                                    # sandboxed frame / file://
    assert r(site="cross-site")                                # old browsers without Origin on some requests


def test_dns_rebinding_host_is_refused():
    assert r("GET", host="evil.example:8765")
    assert r("GET", host="evil.example:8765", docker=True, listen="0.0.0.0")  # Docker listens on all, publishes local
    assert r("GET", host="192.168.1.20:8765", extra="192.168.1.20") is None
    assert r("GET", host="anything", extra="*") is None


def test_opened_to_network_on_purpose_accepts_any_name():
    assert host_ok("192.168.1.20:8765", "0.0.0.0", "", in_docker=False)
    assert not host_ok("192.168.1.20:8765", "127.0.0.1", "", in_docker=False)
    # still no writes from other websites
    assert r(host="192.168.1.20:8765", origin="https://evil.example", listen="0.0.0.0")
    assert r(host="192.168.1.20:8765", origin="http://192.168.1.20:8765", listen="0.0.0.0") is None


def test_app_refuses_cross_site_writes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("CLIPMIND_DATA_DIR", str(tmp_path))
    sys.modules.pop("clipmind.app", None)
    app_mod = importlib.import_module("clipmind.app")
    c = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
    jid = app_mod.store.create_job("https://youtu.be/x", "vod")
    app_mod.store.update_job(jid, status="done")
    assert c.delete(f"/api/jobs/{jid}", headers={"origin": "https://evil.example"}).status_code == 403
    assert app_mod.store.get_job(jid)                                       # not deleted
    assert TestClient(app_mod.app).get("/api/jobs").status_code == 403      # Host: testserver
    assert c.delete(f"/api/jobs/{jid}", headers={"origin": "http://127.0.0.1:8765"}).status_code == 200
