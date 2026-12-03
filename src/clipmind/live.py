"""Live mode: record a running stream in short chunks, watch audio + chat, clip moments as they happen."""
from __future__ import annotations

import csv
import random
import logging
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import detect, feedback, sources
from .audio_store import SR, RawPcm
from .config import Settings
from .livechat import LiveChatReader
from .llm import MistralJudge
from .models import Candidate
from .pipeline import render_one, safe_facecam, understand
from .signals import audio as sig_audio
from .store import Store

log = logging.getLogger(__name__)


class Recorder:
    """yt-dlp (handles YouTube's HLS + token refresh) piped into ffmpeg's segment muxer."""

    def __init__(self, url: str, seg_dir: Path, s: Settings):
        self.url, self.seg_dir, self.s = url, seg_dir, s
        seg_dir.mkdir(parents=True, exist_ok=True)
        self.list_path = seg_dir / "segments.csv"
        self.ytdlp: subprocess.Popen | None = None
        self.ffmpeg: subprocess.Popen | None = None
        self.wall0: float | None = None          # unix time corresponding to recording t=0

    def start(self) -> None:
        ytdlp = str(Path(sys.executable).with_name("yt-dlp"))
        h = self.s.live_max_height
        cmd = [ytdlp, "-q", "--no-warnings", "--js-runtimes", "node", "--remote-components", "ejs:github",
               "-f", f"best[height<={h}]/bestvideo[height<={h}]+bestaudio/best", "--hls-use-mpegts",
               "-o", "-", self.url]
        self.ytdlp = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.ffmpeg = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
             "-f", "segment", "-segment_time", str(self.s.live_segment_s), "-segment_list", str(self.list_path),
             "-segment_list_type", "csv", "-reset_timestamps", "1", str(self.seg_dir / "seg_%06d.ts")],
            stdin=self.ytdlp.stdout, stderr=subprocess.DEVNULL)
        if self.ytdlp.stdout:
            self.ytdlp.stdout.close()  # ffmpeg owns the pipe now

    def segments(self) -> list[tuple[Path, float, float]]:
        """Finished chunks as (path, start_s, end_s) in recording time."""
        if not self.list_path.exists():
            return []
        rows = []
        with self.list_path.open() as f:
            for row in csv.reader(f):
                if len(row) >= 3:
                    rows.append((self.seg_dir / row[0], float(row[1]), float(row[2])))
        if rows and self.wall0 is None:
            self.wall0 = time.time() - rows[0][2] - (rows[-1][2] - rows[0][2])
        return rows

    def alive(self) -> bool:
        return self.ffmpeg is not None and self.ffmpeg.poll() is None

    def stop(self) -> None:
        for p in (self.ytdlp, self.ffmpeg):
            if p and p.poll() is None:
                p.terminate()
        for p in (self.ytdlp, self.ffmpeg):
            if not p:
                continue
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


def _concat(segs: list[tuple[Path, float, float]], out: Path) -> Path:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p, _, _ in segs))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    str(out)], check=True)
    lst.unlink(missing_ok=True)
    return out


def run_live_job(job_id: str, url: str, s: Settings, store: Store, stop: threading.Event) -> None:
    job_dir = s.jobs_dir / job_id
    seg_dir = job_dir / "segments"
    clips_dir = job_dir / "clips"
    job_dir.mkdir(parents=True, exist_ok=True)
    rec: Recorder | None = None
    try:
        info = sources.probe(url)
        if not info.is_live:
            raise RuntimeError("stream is not live: start it as a finished stream instead")
        store.update_job(job_id, title=info.title, channel=info.channel, mode="live", status="running",
                         message="starting recorder", meta={"language": info.language})
        rec = Recorder(info.url, seg_dir, s)
        rec.start()

        chat_raw: list[tuple[float, str]] = []      # (unix_ts, text)
        chat_lock = threading.Lock()

        def on_msg(ts: float, txt: str) -> None:
            with chat_lock:
                chat_raw.append((ts, txt))

        chat_reader = LiveChatReader(info.video_id, on_msg, stop)
        chat_reader.start()

        pcm = RawPcm(job_dir / "audio.pcm")
        decoded: set[str] = set()
        db = np.zeros(0)
        processed: list[float] = []
        judge = MistralJudge(s)
        learner = feedback.get_learner(store, s)
        rng = random.Random()
        cam_info: tuple | None = None
        lang_votes: list[str] = []
        t_start = time.time()
        kept = total = 0
        ended_at: float | None = None

        while True:
            if stop.is_set():
                break
            segs = rec.segments()
            # 1) decode audio of new chunks into the session pcm
            for p, a, b in segs:
                if p.name in decoded or not p.exists():
                    continue
                try:
                    x = sig_audio.load_pcm(p, SR)
                    pcm.write_at(a, x)
                except subprocess.CalledProcessError:
                    pass
                decoded.add(p.name)
            total_s = int(pcm.duration_s)
            if total_s > len(db):
                tail = pcm.read(len(db), total_s)
                db = np.concatenate([db, sig_audio.rms_db(tail, SR, s.detect.audio_window_s)])

            # 2) chat in recording time
            with chat_lock:
                chat = [(ts - rec.wall0, t) for ts, t in chat_raw] if rec.wall0 else []
            chat = [(t, m) for t, m in chat if 0 <= t <= total_s]

            # 3) detection over the whole session; only peaks whose after-part is already recorded
            if total_s > s.detect.warmup_s:
                tl = detect.build_timeline(total_s, s.detect, db[:total_s], chat, None)
                fresh: list[Candidate] = []
                for c in detect.pick_candidates(tl, s.detect, total_s):
                    if c.peak_s + s.detect.post_s + 2 > total_s:
                        continue
                    if any(abs(c.peak_s - p) < s.detect.min_gap_s for p in processed):
                        continue
                    if c.signal_score < s.live_min_signal:
                        continue
                    fresh.append(c)
                    processed.append(c.peak_s)
                if fresh:
                    lang = info.language or (max(set(lang_votes), key=lang_votes.count) if lang_votes else None)
                    info.language = lang
                    understand(fresh, pcm, info, s, judge, learner=learner)
                    for c in fresh:
                        total += 1
                        if c.language:
                            lang_votes.append(c.language)
                        if learner.is_borderline(c) and rng.random() < s.feedback.explore_live_prob:
                            c.explore = True  # rendered anyway so the reviewer's verdict can teach the scorer
                        cid = store.save_clip(job_id, c.to_dict())
                        if c.decision != "keep" and not c.explore:
                            continue
                        need = [sg for sg in segs if sg[2] > c.start_s - 1 and sg[1] < c.end_s + 1 and sg[0].exists()]
                        if not need:
                            continue
                        try:
                            src = _concat(need, job_dir / f"src_{int(c.peak_s)}.ts")
                            if cam_info is None or cam_info[0] is None:
                                cam_info = safe_facecam(src)
                            render_one(c, src, need[0][1], cam_info[0], cam_info[1], clips_dir, s)
                            src.unlink(missing_ok=True)
                            kept += c.decision == "keep"
                            store.save_clip(job_id, {**c.to_dict(), "id": cid})
                        except Exception as e:
                            log.warning("live render failed at %ss: %s", int(c.peak_s), e)

            # 4) rolling buffer: drop chunks older than the buffer
            horizon = total_s - s.live_buffer_min * 60
            for p, a, b in segs:
                if b < horizon and p.exists():
                    p.unlink(missing_ok=True)

            store.update_job(
                job_id, status="running", progress=0.5,
                message=(f"live: {total_s // 60} min recorded, chat msgs {chat_reader.count}, "
                         f"{total} moments judged, {kept} clips kept"))

            if not rec.alive():
                ended_at = ended_at or time.time()
                if time.time() - ended_at > s.live_poll_s * 2:  # one more pass after the stream ended
                    break
            if time.time() - t_start > s.live_max_hours * 3600:
                break
            stop.wait(s.live_poll_s)

        status = "stopped" if stop.is_set() else "done"
        store.update_job(job_id, status=status, progress=1.0,
                         message=f"{status}: {kept} clips kept out of {total} moments judged")
    except Exception as e:
        log.exception("live job %s failed", job_id)
        store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:300])
    finally:
        stop.set()
        if rec:
            rec.stop()
        shutil.rmtree(seg_dir, ignore_errors=True)
        (job_dir / "audio.pcm").unlink(missing_ok=True)
        shutil.rmtree(clips_dir / ".work", ignore_errors=True)
