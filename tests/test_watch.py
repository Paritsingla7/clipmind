"""Watch channels: a channel going live starts one live job, once."""
import pytest

from clipmind import watch
from clipmind.config import Settings
from clipmind.models import SourceInfo
from clipmind.store import Store


@pytest.mark.parametrize("entry,want", [
    ("@CarryisLive", "https://www.youtube.com/@CarryisLive/live"),
    ("https://www.youtube.com/@CarryisLive/streams", "https://www.youtube.com/@CarryisLive/live"),
    ("youtube.com/channel/UCj22tfcQrWG7EMEKS0qLeEg", "https://www.youtube.com/channel/UCj22tfcQrWG7EMEKS0qLeEg/live"),
    ("https://m.youtube.com/c/Name/", "https://www.youtube.com/c/Name/live"),
    ("https://www.youtube.com/watch?v=abc", None),         # a video, not a channel
    ("# a comment", None), ("", None), ("not a channel", None),
])
def test_live_url(entry, want):
    assert watch.live_url(entry) == want


def test_channels_dedupes():
    assert watch.channels("@a\nhttps://www.youtube.com/@a\n@b\n") == [
        "https://www.youtube.com/@a/live", "https://www.youtube.com/@b/live"]


def info(vid, live=True):
    return SourceInfo(url=f"https://www.youtube.com/watch?v={vid}", video_id=vid, title="GTA 6", channel="Ch",
                      is_live=live, duration_s=None, language=None)


def test_starts_once_and_never_restarts(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    s = Settings(data_dir=tmp_path, live={"watch_channels": "@live1\n@off\n@upcoming"},
                 downloads={"pause_s": 0})

    def probe(url):
        if "off" in url:
            raise RuntimeError("ERROR: [youtube:tab] @off: The channel is not currently live")
        return info("vid1") if "live1" in url else info("vid2", live=False)

    started = []

    def start(url, mode):
        started.append((url, mode))
        return store.create_job(url, mode)

    w = watch.Watcher(lambda: s, store, start, probe)
    assert len(w.check_once()) == 1 and started == [("https://www.youtube.com/watch?v=vid1", "live")]
    assert w.status["https://www.youtube.com/@off/live"] == "not live"
    assert w.status["https://www.youtube.com/@upcoming/live"].startswith("not live")
    # the same stream again (e.g. after you stopped its job): left alone
    assert w.check_once() == [] and len(started) == 1
    assert w.status["https://www.youtube.com/@live1/live"].startswith("live, already clipped")


def test_a_failing_lookup_is_reported_not_fatal(tmp_path):
    s = Settings(data_dir=tmp_path, live={"watch_channels": "@x"})
    w = watch.Watcher(lambda: s, Store(tmp_path / "db.sqlite"), lambda u, m: "j",
                      lambda u: (_ for _ in ()).throw(RuntimeError("Sign in to confirm you're not a bot")))
    assert w.check_once() == [] and w.status["https://www.youtube.com/@x/live"].startswith("could not check")
