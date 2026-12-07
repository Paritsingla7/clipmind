"""The hand-off folder: approved clips come with a description, subtitles and a thumbnail; un-approving removes them."""
import json
import shutil
import subprocess

import pytest

from clipmind import publish
from clipmind.config import PublishSettings
from clipmind.models import Word


def test_srt_is_timed_from_the_clip_start():
    words = [Word(100.0, 100.4, "bhai"), Word(100.5, 100.9, ".kya"), Word(101.0, 101.4, "hua?"),
             Word(103.0, 103.5, "bach"), Word(103.6, 104.0, "gaya"), Word(130.0, 130.5, "after")]
    s = publish.srt(words, 99.5, 120.0)
    assert s.startswith("1\n00:00:00,500 --> 00:00:01,900\nbhai kya hua?\n")
    assert "2\n00:00:03,500 --> 00:00:04,500\nbach gaya\n" in s and "after" not in s


@pytest.mark.parametrize("url,want", [
    ("https://www.youtube.com/watch?v=abc", "https://www.youtube.com/watch?v=abc&t=3725s"),
    ("https://youtu.be/abc", "https://youtu.be/abc?t=3725s"),
    ("https://youtu.be/abc?t=10s", "https://youtu.be/abc?t=3725s"),
    ("https://www.youtube.com/watch?v=abc&t=10", "https://www.youtube.com/watch?v=abc&t=3725s"),
])
def test_moment_link(url, want):
    assert publish.moment_link(url, 3725.9) == want


def test_hashtags_are_clean_unique_and_capped():
    assert publish.hashtags(["GTA6", "#Funny", "gta6", "carry minati"], "#shorts #GTA6") == [
        "#GTA6", "#Funny", "#carryminati", "#shorts"]
    assert len(publish.hashtags([f"t{i}" for i in range(20)], "")) == 8


def test_description_credits_the_streamer():
    meta = {"title": "CarryMinati Loses It in GTA 6", "channel": "CarryisLive", "source_title": "GTA VI",
            "source_url": "https://youtu.be/x", "source_start_s": 61, "tags": ["GTA6"]}
    d = publish.description(meta, PublishSettings())
    assert d == ('CarryMinati Loses It in GTA 6\n\nClipped from CarryisLive\'s stream "GTA VI": '
                 "https://youtu.be/x?t=61s\n\n#GTA6 #shorts\n")
    assert "Clipped" not in publish.description(meta, PublishSettings(credit=False))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_export_and_remove(tmp_path):
    clip_file = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=108x192:r=10", "-t", "4",
                    "-pix_fmt", "yuv420p", str(clip_file)], check=True)
    row = {"id": "c1", "job_id": "j1", "clip_path": str(clip_file), "review": "approved", "title": "T",
           "final_score": 8.0, "reason": "r", "language": "hi", "start_s": 10.0, "end_s": 14.0, "peak_s": 12.0,
           "transcript": "bhai", "tags": '["GTA6"]',
           "data": json.dumps({"words": [{"start": 10.5, "end": 11.0, "text": "bhai"}], "hook": "h"})}
    out = tmp_path / "approved"
    publish.export(row, {"url": "https://youtu.be/x", "channel": "Ch", "title": "S"}, out, PublishSettings())
    files = sorted(p.name for p in out.iterdir())
    assert files == ["j1_c1.jpg", "j1_c1.json", "j1_c1.mp4", "j1_c1.srt", "j1_c1.txt"]
    meta = json.loads((out / "j1_c1.json").read_text())
    assert meta["files"] == files and meta["description"].startswith("T\n")
    publish.export({**row, "review": "rejected"}, {}, out, PublishSettings())
    assert not list(out.iterdir())
    publish.export(row, {}, out, PublishSettings(srt=False, thumbnail=False, description=False))
    assert sorted(p.name for p in out.iterdir()) == ["j1_c1.json", "j1_c1.mp4"]
