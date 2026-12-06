"""Live mode: record a running stream in short chunks, watch audio + chat, clip moments as they happen."""
from __future__ import annotations

import csv
import logging
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import detect, feedback, scenes, sources, titles
from .audio_store import SR, RawPcm, WavPcm
from .config import Settings
from .dvr import LiveDvr
from .livechat import LiveChatReader
from .llm import LLMJudge
from .models import Candidate, SourceInfo
from .pipeline import render_one, safe_facecam, understand
from .signals import audio as sig_audio
from .store import Store

log = logging.getLogger(__name__)


class Recorder:
    """yt-dlp (handles YouTube's HLS + token refresh) piped into ffmpeg's segment muxer.

    It restarts itself: each (re)start writes a new numbered part, and every part's chunk times are shifted by
    the wall-clock time at which it began, so the session keeps one timeline across restarts (a gap stays a gap).
    """

    def __init__(self, url: str, seg_dir: Path, s: Settings):
        self.url, self.seg_dir, self.s = url, seg_dir, s
        seg_dir.mkdir(parents=True, exist_ok=True)
        self.list_path = seg_dir / "segments.csv"  # list of the first part (kept for compatibility)
        self.ytdlp: subprocess.Popen | None = None
        self.ffmpeg: subprocess.Popen | None = None
        self.wall0: float | None = None          # unix time corresponding to recording t=0
        self.parts: list[tuple[Path, str, float]] = []  # (segment list, file prefix, offset in recording time)
        self.restarts = 0
        self._last_count = 0
        self._last_growth = time.time()

    def start(self) -> None:
        n = len(self.parts)
        prefix = "seg_" if n == 0 else f"p{n:02d}_"
        lst = self.list_path if n == 0 else self.seg_dir / f"segments_{n:02d}.csv"
        offset = 0.0 if self.wall0 is None else time.time() - self.wall0
        self.parts.append((lst, prefix, offset))
        ytdlp = str(Path(sys.executable).with_name("yt-dlp"))
        h = self.s.downloads.max_height
        cmd = [ytdlp, "-q", "--no-warnings", "--js-runtimes", "node", "--remote-components", "ejs:github",
               "-f", f"best[height<={h}]/bestvideo[height<={h}]+bestaudio/best", "--hls-use-mpegts",
               "-o", "-", self.url]
        self.ytdlp = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.ffmpeg = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
             "-f", "segment", "-segment_time", str(self.s.live.segment_s), "-segment_list", str(lst),
             "-segment_list_type", "csv", "-reset_timestamps", "1", str(self.seg_dir / f"{prefix}%06d.ts")],
            stdin=self.ytdlp.stdout, stderr=subprocess.DEVNULL)
        if self.ytdlp.stdout:
            self.ytdlp.stdout.close()  # ffmpeg owns the pipe now
        self._last_growth = time.time()

    def restart(self) -> None:
        self.stop()
        self.restarts += 1
        self.start()

    def segments(self) -> list[tuple[Path, float, float]]:
        """Finished chunks as (path, start_s, end_s) in recording time, across all parts."""
        rows = []
        for lst, _prefix, offset in self.parts:
            if not lst.exists():
                continue
            with lst.open() as f:
                for row in csv.reader(f):
                    if len(row) >= 3:
                        rows.append((self.seg_dir / row[0], float(row[1]) + offset, float(row[2]) + offset))
        if rows and self.wall0 is None:
            self.wall0 = time.time() - rows[0][2] - (rows[-1][2] - rows[0][2])
        if len(rows) != self._last_count:
            self._last_count, self._last_growth = len(rows), time.time()
        return rows

    def stalled(self, after_s: float) -> bool:
        """Processes alive but no new chunk for `after_s` seconds (a hung download)."""
        return self.alive() and time.time() - self._last_growth > after_s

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


def _shift(c: Candidate, off: float) -> dict:
    """The candidate as stored: times moved from a local timeline to stream time."""
    d = c.to_dict()
    for k in ("peak_s", "start_s", "end_s"):
        d[k] = round(d[k] + off, 2)
    d["words"] = [{**w, "start": w["start"] + off, "end": w["end"] + off} for w in d["words"]]
    return d


def _catch_up(job_id: str, info: SourceInfo, s: Settings, store: Store, stop: threading.Event,
              judge: LLMJudge, learner: feedback.Learner, job_dir: Path, clips_dir: Path,
              state: dict, used_titles: list[str]) -> None:
    """Clip the part of the stream that aired before this job started, from YouTube's DVR.

    Runs beside the live recorder and never fails the live job: problems end up in state["msg"].
    """
    work = job_dir / "catchup"
    try:
        state["msg"] = "catch-up: opening the aired part"
        dvr = LiveDvr(info.url, s.downloads.max_height, workers=s.live.dvr_workers)
        _, head_s = dvr.head()
        end = state.get("rec_offset") or head_s
        start = max(0.0, end - s.live.catchup_max_hours * 3600)
        if end - start < s.detect.warmup_s + 120:
            state["msg"] = "catch-up: stream only just started, nothing aired before"
            return
        state["msg"] = f"catch-up: reading {int((end - start) // 60)} aired minutes"
        wav, off = dvr.audio_wav(start, end, work / "aired.wav")
        pcm = WavPcm(wav)
        total = int(pcm.duration_s)
        if stop.is_set():
            return
        tl = detect.build_timeline(total, s.detect, pcm.rms_db(s.detect.audio_window_s), [], None)
        cands = detect.pick_candidates(tl, s.detect, total)
        state["msg"] = f"catch-up: judging {len(cands)} moments from the aired part"
        understand(cands, pcm, info, s, judge, learner=learner)
        explore = learner.pick_exploration(cands)
        to_render = sorted([c for c in cands if c.decision == "keep"], key=lambda c: -(c.final_score or 0)) + explore
        titles.refine_titles(to_render, info, judge, s, taken=used_titles)
        used_titles += [c.yt_title for c in to_render if c.yt_title]
        ids = {}
        for c in cands:  # from here on, times are stream time (the wav starts at `off`)
            c.reasons.append("aired before recording (DVR)")
            ids[id(c)] = store.save_clip(job_id, _shift(c, off))
            c.peak_s, c.start_s, c.end_s = c.peak_s + off, c.start_s + off, c.end_s + off
            for w in c.words:
                w.start, w.end = w.start + off, w.end + off
        cam = None
        cam_tries = 0
        done = 0
        for n, c in enumerate(to_render):
            if stop.is_set():
                return
            state["msg"] = f"catch-up: rendering {n + 1}/{len(to_render)}"
            try:
                src, src_off = dvr.section(c.start_s - 2, c.end_s + 2, work / f"src_{int(c.peak_s)}.mp4")
                if cam is None or (cam[0] is None and cam_tries < s.facecam.tries):
                    cam_tries += 1
                    cam = safe_facecam(src, s)
                if scenes.keep(c, src, src_off, cam[0], cam[1], s):
                    render_one(c, src, src_off, cam[0], cam[1], clips_dir, s)
                    done += 1
                src.unlink(missing_ok=True)
                store.save_clip(job_id, {**c.to_dict(), "id": ids[id(c)]})
            except Exception as e:  # one bad clip must not end the catch-up
                log.warning("catch-up render failed at %ss: %s", int(c.peak_s), e)
        kept = sum(c.decision == "keep" for c in cands)
        state["msg"] = (f"catch-up done: {kept} of {len(cands)} earlier moments kept, {done} rendered")
        state["kept"] = kept
    except Exception as e:
        log.exception("catch-up for %s failed", job_id)
        state["msg"] = f"catch-up failed: {type(e).__name__}: {e}"[:200]
    finally:
        shutil.rmtree(work, ignore_errors=True)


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
        judge = LLMJudge(s)
        learner = feedback.get_learner(store, s)
        rng = random.Random()
        cam_info: tuple | None = None
        lang_votes: list[str] = []
        used_titles: list[str] = []
        catch: dict = {"msg": ""}
        catch_thread: threading.Thread | None = None
        if s.live.catchup:
            if info.started_at:  # stream time at which our recording begins
                catch["rec_offset"] = max(0.0, time.time() - info.started_at)
            catch_thread = threading.Thread(
                target=_catch_up, name=f"catchup-{job_id}", daemon=True,
                args=(job_id, info, s, store, stop, judge, learner, job_dir, clips_dir, catch, used_titles))
            catch_thread.start()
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
                    if c.signal_score < s.live.min_signal:
                        continue
                    fresh.append(c)
                    processed.append(c.peak_s)
                if fresh:
                    lang = info.language or (max(set(lang_votes), key=lang_votes.count) if lang_votes else None)
                    info.language = lang
                    understand(fresh, pcm, info, s, judge, learner=learner)
                    for c in fresh:
                        if learner.is_borderline(c) and rng.random() < s.feedback.explore_live_prob:
                            c.explore = True  # rendered anyway so the reviewer's verdict can teach the scorer
                    titles.refine_titles([c for c in fresh if c.decision == "keep" or c.explore], info, judge, s,
                                         taken=used_titles)
                    used_titles += [c.yt_title for c in fresh if c.yt_title]
                    for c in fresh:
                        total += 1
                        if c.language:
                            lang_votes.append(c.language)
                        rec_off = float(catch.get("rec_offset") or 0.0)
                        cid = store.save_clip(job_id, _shift(c, rec_off))
                        if c.decision != "keep" and not c.explore:
                            continue
                        need = [sg for sg in segs if sg[2] > c.start_s - 1 and sg[1] < c.end_s + 1 and sg[0].exists()]
                        if not need:
                            continue
                        try:
                            src = _concat(need, job_dir / f"src_{int(c.peak_s)}.ts")
                            if cam_info is None or cam_info[0] is None:
                                cam_info = safe_facecam(src, s)
                            if scenes.keep(c, src, need[0][1], cam_info[0], cam_info[1], s):
                                render_one(c, src, need[0][1], cam_info[0], cam_info[1], clips_dir, s)
                            src.unlink(missing_ok=True)
                            kept += c.decision == "keep"
                            store.save_clip(job_id, {**_shift(c, rec_off), "id": cid})
                        except Exception as e:
                            log.warning("live render failed at %ss: %s", int(c.peak_s), e)

            # 4) rolling buffer: drop chunks older than the buffer
            horizon = total_s - s.live.buffer_min * 60
            for p, a, b in segs:
                if b < horizon and p.exists():
                    p.unlink(missing_ok=True)

            store.update_job(
                job_id, status="running", progress=0.5,
                message=(f"live: {total_s // 60} min recorded, chat msgs {chat_reader.count}, "
                         f"{total} moments judged, {kept} clips kept" + (f" · {catch['msg']}" if catch["msg"] else "")))

            if rec.stalled(s.live.stall_s) and rec.restarts < s.live.max_restarts:
                log.warning("live recorder stalled for %ss, restarting it", int(s.live.stall_s))
                rec.restart()
            elif not rec.alive() and ended_at is None:
                still_live = False
                if rec.restarts < s.live.max_restarts:
                    try:
                        still_live = sources.probe(url).is_live
                    except Exception as e:
                        log.warning("could not check whether the stream is still live: %s", e)
                if still_live:
                    log.warning("live recorder exited while the stream is still live, restarting it")
                    rec.restart()
                else:
                    ended_at = time.time()
            if ended_at is not None and time.time() - ended_at > s.live.poll_s * 2:  # one more pass after the end
                break
            if time.time() - t_start > s.live.max_hours * 3600:
                break
            stop.wait(s.live.poll_s)

        if catch_thread and catch_thread.is_alive() and not stop.is_set():
            store.update_job(job_id, message=f"stream over, finishing the earlier part · {catch['msg']}")
            catch_thread.join(timeout=3 * 3600)
        status = "stopped" if stop.is_set() else "done"
        store.update_job(job_id, status=status, progress=1.0,
                         message=f"{status}: {kept} clips kept out of {total} moments judged"
                                 + (f" · {catch['msg']}" if catch["msg"] else ""))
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
