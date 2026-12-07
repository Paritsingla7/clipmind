"""Posting approved clips: the queue (limits, never twice, retries) and the YouTube client (sign-in, upload, stats)
against a fake Google, so no real account is touched."""
import importlib
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from clipmind import posting
from clipmind.config import Settings
from clipmind.instagram import Instagram
from clipmind.models import Candidate, Word
from clipmind.store import Store
from clipmind.youtube import PostError, YouTube, clean_tags, clean_title


def settings(tmp_path, **posting_kw):
    s = Settings(data_dir=tmp_path, youtube_client_id="cid.apps.googleusercontent.com",
                 youtube_client_secret="secret-xyz")
    s.posting.youtube = True
    for k, v in posting_kw.items():
        setattr(s.posting, k, v)
    return s


def approved_clip(store, tmp_path, job=None):
    job = job or store.create_job("https://youtu.be/src", "vod")
    store.update_job(job, channel="CarryisLive", title="GTA VI")
    c = Candidate(peak_s=500, start_s=472, end_s=514, signal_score=7, llm_score=8, transcript="bhai kya hua",
                  words=[Word(473, 473.4, "bhai")], language="hi", llm_title="Carry Gets Wrecked in GTA 6")
    cid = store.save_clip(job, c.to_dict())
    video = tmp_path / f"{cid}.mp4"
    video.write_bytes(b"\x00" * 1000)
    store.set_clip_path(cid, str(video))
    store.set_review(cid, "approved")
    return cid, job


class FakePlatform:
    name, label = "fake", "Fake"

    def __init__(self, fail=None):
        self.uploads, self.fail, self.on, self.conn = [], fail, True, True

    def enabled(self):
        return self.on

    def auto(self):
        return True

    def connected(self):
        return self.conn

    def status(self):
        return {"connected": self.conn}

    def upload(self, video, meta, thumb=None):
        if self.fail:
            raise self.fail
        self.uploads.append((video, meta))
        return f"v{len(self.uploads)}", f"https://example.com/v{len(self.uploads)}"

    def stats(self, ids):
        return {i: {"views": 100, "likes": 5, "comments": 1} for i in ids}


def poster(tmp_path, fake=None, **kw):
    s = settings(tmp_path, **kw)
    store = Store(tmp_path / "db.sqlite")
    fake = fake or FakePlatform()
    return posting.Poster(lambda: s, store, {"fake": fake}), store, fake


# ------------------------------------------------------------------ the queue
def test_a_clip_is_posted_once_with_the_kit_text(tmp_path):
    p, store, fake = poster(tmp_path)
    cid, _ = approved_clip(store, tmp_path)
    first = p.queue(cid, "fake")
    assert p.queue(cid, "fake")["id"] == first["id"]          # queuing again changes nothing
    done = p.post_one("fake")
    assert done["status"] == "posted" and done["url"] == "https://example.com/v1"
    meta = fake.uploads[0][1]
    assert meta["title"] == "Carry Gets Wrecked in GTA 6" and "Clipped from CarryisLive" in meta["description"]
    assert p.queue(cid, "fake")["status"] == "posted"           # posted: never again
    assert p.post_one("fake") is None and len(fake.uploads) == 1


def test_only_approved_rendered_clips_on_connected_platforms(tmp_path):
    p, store, fake = poster(tmp_path)
    cid, _job = approved_clip(store, tmp_path)
    store.set_review(cid, "pending")
    with pytest.raises(ValueError, match="approve"):
        p.queue(cid, "fake")
    store.set_review(cid, "approved")
    fake.conn = False
    with pytest.raises(ValueError, match="not connected"):
        p.queue(cid, "fake")
    fake.conn, fake.on = True, False
    with pytest.raises(ValueError, match="off"):
        p.queue(cid, "fake")


def test_daily_limit_and_gap(tmp_path):
    p, store, _fake = poster(tmp_path, per_day=2, gap_min=30)
    ids = [approved_clip(store, tmp_path)[0] for _ in range(4)]
    for cid in ids:
        p.queue(cid, "fake")
    t0 = time.time()
    assert p.post_one("fake", now=t0)["status"] == "posted"
    assert p.post_one("fake", now=t0 + 60) is None                 # within the 30 min gap
    # posted_at is the real clock; pretend the gap has passed
    assert p.post_one("fake", now=time.time() + 31 * 60)["status"] == "posted"
    assert p.post_one("fake", now=time.time() + 120 * 60) is None   # 2 in 24 h: the rest wait
    assert p.post_one("fake", now=time.time() + 25 * 3600)["status"] == "posted"


def test_a_passing_failure_retries_later_and_a_hard_one_fails(tmp_path):
    fake = FakePlatform(fail=PostError("daily limit", retry=True, wait_s=600))
    p, store, _ = poster(tmp_path, fake)
    cid, _ = approved_clip(store, tmp_path)
    post = p.queue(cid, "fake")
    out = p.post_one("fake")
    assert out["status"] == "queued" and "daily limit" in out["error"] and out["retry_at"] > time.time()
    assert p.post_one("fake") is None                              # waits until retry_at
    fake.fail = PostError("bad title")
    assert p.post_one("fake", now=time.time() + 700)["status"] == "failed"
    fake.fail = None
    assert p.retry(post["id"]) and p.post_one("fake", now=time.time() + 800)["status"] == "posted"


def test_unapproving_takes_it_out_of_the_queue_and_a_restart_requeues(tmp_path):
    p, store, _ = poster(tmp_path)
    cid, _ = approved_clip(store, tmp_path)
    post = p.queue(cid, "fake")
    p.unqueue_clip(cid)
    assert store.get_post(post["id"])["status"] == "cancelled"
    cid2, _ = approved_clip(store, tmp_path)
    post2 = p.queue(cid2, "fake")
    store.update_post(post2["id"], status="posting")                 # the app died mid-upload
    p.recover()
    assert store.get_post(post2["id"])["status"] == "queued"


def test_a_crash_in_upload_never_leaves_it_stuck(tmp_path):
    fake = FakePlatform(fail=RuntimeError("boom"))
    p, store, _ = poster(tmp_path, fake)
    cid, _ = approved_clip(store, tmp_path)
    p.queue(cid, "fake")
    assert p.post_one("fake")["status"] == "failed"


# ------------------------------------------------------------------ YouTube against a fake Google
class FakeGoogle:
    def __init__(self):
        self.calls, self.uploaded, self.refresh_status = [], None, 200

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url))
        if url.startswith("https://oauth2.googleapis.com/token"):
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["code_verifier"][0] and form["client_secret"] == ["secret-xyz"]
                return httpx.Response(200, json={"access_token": "at1", "refresh_token": "rt1", "expires_in": 3600})
            if self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "at2", "expires_in": 3600})
        if "/youtube/v3/channels" in url:
            return httpx.Response(200, json={"items": [{"id": "UC1", "snippet": {"title": "My Clips"}}]})
        if "/upload/youtube/v3/videos" in url and req.method == "POST":
            self.uploaded = json.loads(req.content)
            return httpx.Response(200, headers={"Location": "https://upload.example/session1"})
        if url == "https://upload.example/session1":
            assert req.headers["content-type"] == "video/mp4" and len(req.content) == 1000
            return httpx.Response(200, json={"id": "abc123"})
        if "/thumbnails/set" in url:
            return httpx.Response(403, json={"error": {"message": "not verified"}})
        if "/youtube/v3/videos" in url and req.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "abc123", "statistics": {
                "viewCount": "1520", "likeCount": "80", "commentCount": "7"}}]})
        return httpx.Response(404)


def connected_youtube(tmp_path, google=None, **kw):
    s = settings(tmp_path, **kw)
    google = google or FakeGoogle()
    yt = YouTube(lambda: s, httpx.Client(transport=httpx.MockTransport(google)))
    url = yt.sign_in_url("http://127.0.0.1:8765/api/youtube/callback")
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert "youtube.upload" in q["scope"][0]
    assert yt.finish_sign_in(q["state"][0], "code1") == "My Clips"
    return yt, google, s


def test_sign_in_keeps_a_private_token_file(tmp_path):
    yt, _, s = connected_youtube(tmp_path)
    f = Path(s.data_dir) / ".youtube.json"
    assert yt.connected() and yt.account() == "My Clips"
    assert f.stat().st_mode & 0o077 == 0                          # only you can read it
    with pytest.raises(PostError, match="expired"):
        yt.finish_sign_in("not-a-state", "x")                     # a sign-in not started here is refused
    yt.disconnect()
    assert not yt.connected() and not f.exists()


def test_upload_sends_metadata_then_the_video(tmp_path):
    yt, google, _ = connected_youtube(tmp_path, privacy="unlisted")
    video = tmp_path / "c.mp4"
    video.write_bytes(b"\x00" * 1000)
    thumb = tmp_path / "c.jpg"
    thumb.write_bytes(b"jpg")
    vid, url = yt.upload(video, {"title": "Carry <Wins>", "description": "d", "hashtags": ["#GTA6", "#shorts"]}, thumb)
    assert (vid, url) == ("abc123", "https://www.youtube.com/shorts/abc123")    # a refused thumbnail is fine
    sn, st = google.uploaded["snippet"], google.uploaded["status"]
    assert sn["title"] == "Carry Wins" and sn["tags"] == ["GTA6", "shorts"] and sn["categoryId"] == "20"
    assert st == {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False}
    assert yt.stats(["abc123"]) == {"abc123": {"views": 1520, "likes": 80, "comments": 7}}


def test_an_expired_sign_in_says_reconnect(tmp_path):
    google = FakeGoogle()
    yt, _, s = connected_youtube(tmp_path, google)
    tok = json.loads((Path(s.data_dir) / ".youtube.json").read_text())
    tok["expires_at"] = 0                                          # force a renewal
    (Path(s.data_dir) / ".youtube.json").write_text(json.dumps(tok))
    google.refresh_status = 400
    with pytest.raises(PostError, match="Connect YouTube") as e:
        yt.stats(["abc123"])
    assert e.value.retry


def test_titles_and_tags_fit_youtubes_rules():
    assert clean_title("a" * 150).endswith("…") and len(clean_title("a" * 150)) == 100
    assert clean_title("<>") == "Clip"
    assert sum(len(t) + 1 for t in clean_tags(["x" * 60] * 20)) <= 501


# ------------------------------------------------------------------ the API
def test_api_post_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("CLIPMIND_DATA_DIR", str(tmp_path))
    sys.modules.pop("clipmind.app", None)
    app_mod = importlib.import_module("clipmind.app")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
    fake = FakePlatform()
    app_mod.poster.platforms = {"fake": fake, "youtube": app_mod.poster.platforms["youtube"]}
    cid, job = approved_clip(app_mod.store, tmp_path)
    assert client.get("/api/settings").json()["platforms"] == {"fake": {"label": "Fake", "ready": True},
                                                              "youtube": {"label": "YouTube", "ready": False}}
    post = client.post(f"/api/clips/{cid}/post", json={"platform": "fake"}).json()
    assert post["status"] == "queued"
    clip = next(c for c in client.get(f"/api/jobs/{job}/clips").json() if c["id"] == cid)
    assert clip["posts"][0]["status"] == "queued"
    assert client.post(f"/api/posts/{post['id']}/cancel").status_code == 200
    assert client.post(f"/api/posts/{post['id']}/cancel").status_code == 409
    assert client.post(f"/api/clips/{cid}/post", json={"platform": "nope"}).status_code == 400
    # without a client ID, Connect goes back to Settings with the reason
    r = client.get("/api/youtube/connect", follow_redirects=False)
    assert r.status_code == 307 and "posting_error" in r.headers["location"]


# ------------------------------------------------------------------ stats
def test_stats_are_read_back_and_kept_at_fixed_ages(tmp_path):
    p, store, fake = poster(tmp_path)
    cid, _ = approved_clip(store, tmp_path)
    p.queue(cid, "fake")
    post = p.post_one("fake")
    day = 86400
    assert p.refresh_stats(now=post["posted_at"] + 0.5 * day) == 1
    st = store.get_post(post["id"])["stats"]
    assert st["views"] == 100 and st["at_day"] == {}
    fake.stats = lambda ids: {i: {"views": 250, "likes": 9, "comments": 2} for i in ids}
    p.refresh_stats(now=post["posted_at"] + 1.2 * day)
    fake.stats = lambda ids: {i: {"views": 900, "likes": 30, "comments": 4} for i in ids}
    p.refresh_stats(now=post["posted_at"] + 1.6 * day)          # day 1 is already recorded: kept
    p.refresh_stats(now=post["posted_at"] + 9 * day)            # day 3 window passed while the app was off
    st = store.get_post(post["id"])["stats"]
    assert st["at_day"] == {"1": 250, "7": 900} and st["views"] == 900
    fake.stats = lambda ids: {}
    p.refresh_stats(now=post["posted_at"] + 10 * day)            # deleted on the platform
    assert store.get_post(post["id"])["stats"]["missing"] is True
    assert p.refresh_stats(now=post["posted_at"] + 31 * day) == 0  # only the last 30 days are checked


def test_a_new_age_mark_tells_the_learner(tmp_path):
    called = []
    s = settings(tmp_path)
    store = Store(tmp_path / "db.sqlite")
    p = posting.Poster(lambda: s, store, {"fake": FakePlatform()}, on_new_views=lambda: called.append(1))
    cid, _ = approved_clip(store, tmp_path)
    p.queue(cid, "fake")
    post = p.post_one("fake")
    p.refresh_stats(now=post["posted_at"] + 0.5 * 86400)
    assert called == []
    p.refresh_stats(now=post["posted_at"] + 1.1 * 86400)
    assert called == [1]


# ------------------------------------------------------------------ Instagram against a fake Meta


class FakeMeta:
    def __init__(self, processing=("IN_PROGRESS", "FINISHED"), views_ok=True):
        self.calls, self.processing, self.views_ok, self.uploaded = [], list(processing), views_ok, None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url, body = str(req.url), req.content.decode(errors="replace")
        self.calls.append((req.method, url))
        if req.method == "POST" and url.endswith("/1784/media"):
            assert "media_type=REELS" in body and "upload_type=resumable" in body and "Clipped+from" in body
            return httpx.Response(200, json={"id": "c9", "uri": "https://rupload.facebook.com/ig-api-upload/v27.0/c9"})
        if url.startswith("https://rupload.facebook.com/"):
            assert req.headers["authorization"] == "OAuth tok" and req.headers["offset"] == "0"
            assert req.headers["file_size"] == "1000" and len(req.content) == 1000
            return httpx.Response(200, json={"success": True})
        if "/c9?" in url:
            return httpx.Response(200, json={"status_code": self.processing.pop(0)})
        if url.endswith("/media_publish"):
            assert "creation_id=c9" in body
            return httpx.Response(200, json={"id": "m1"})
        if "/m1?" in url and "permalink" in url:
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/XYZ/"})
        if "/m1/insights" in url:
            if "views" in url and not self.views_ok:
                return httpx.Response(400, json={"error": {"code": 100, "message": "metric not supported"}})
            first = "views" if "views" in url else "reach"
            return httpx.Response(200, json={"data": [
                {"name": first, "values": [{"value": 4200}]}, {"name": "likes", "total_value": {"value": 300}},
                {"name": "comments", "values": [{"value": 12}]}]})
        if "/1784?" in url:
            return httpx.Response(200, json={"username": "myclips"})
        return httpx.Response(404, json={"error": {"code": 100, "message": "unknown"}})


def instagram(tmp_path, meta):
    s = settings(tmp_path, instagram=True)
    s = s.model_copy(update={"instagram_user_id": "1784", "instagram_access_token": "tok"})
    return Instagram(lambda: s, httpx.Client(transport=httpx.MockTransport(meta)), sleep=lambda _: None)


def test_instagram_posts_a_reel_from_a_local_file(tmp_path):
    meta = FakeMeta()
    ig = instagram(tmp_path, meta)
    video = tmp_path / "c.mp4"
    video.write_bytes(b"\x00" * 1000)
    assert ig.connected() and ig.check() == "myclips"
    mid, url = ig.upload(video, {"title": "t", "description": "Carry\n\nClipped from CarryisLive's stream"})
    assert (mid, url) == ("m1", "https://www.instagram.com/reel/XYZ/")
    assert ig.stats(["m1"]) == {"m1": {"views": 4200, "likes": 300, "comments": 12, "shares": 0, "saved": 0}}


def test_instagram_falls_back_to_reach_and_reports_processing_errors(tmp_path):
    meta = FakeMeta(processing=["ERROR"], views_ok=False)
    ig = instagram(tmp_path, meta)
    assert ig.stats(["m1"])["m1"]["views"] == 4200                   # reach stands in for views
    video = tmp_path / "c.mp4"
    video.write_bytes(b"\x00" * 1000)
    with pytest.raises(PostError, match="could not process") as e:
        ig.upload(video, {"description": "Clipped from x"})
    assert not e.value.retry


def test_an_expired_instagram_token_waits_for_a_new_one(tmp_path):
    def expired(req):
        return httpx.Response(400, json={"error": {"code": 190, "message": "Error validating access token"}})
    ig = instagram(tmp_path, expired)
    with pytest.raises(PostError, match="expired") as e:
        ig.check()
    assert e.value.retry
