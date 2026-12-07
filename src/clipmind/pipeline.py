"""Shared stages + the finished-stream (VOD) job. Live mode (live.py) reuses the shared stages."""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import captions, detect, feedback, render, romanize, scenes, score, sources, titles, transcribe
from .audio_store import WavPcm
from .config import Settings
from .facecam import Box, detect_facecam
from .llm import LLMJudge
from .models import Candidate, SourceInfo
from .store import Store

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- shared stages
def understand(cands: list[Candidate], pcm, info: SourceInfo, s: Settings, judge: LLMJudge,
               progress: Progress | None = None, learner: feedback.Learner | None = None) -> None:
    """Transcribe -> romanize Hindi -> LLM judge -> final score & keep/drop, in place.

    With a learner, the judge sees the reviewer's past verdicts and the learned scorer decides keep/drop.
    """
    if not cands:
        return
    backend = transcribe.transcribe_candidates(cands, pcm, s, info.language)
    log.info("transcribed %d candidates with %s", len(cands), backend)
    if romanize.romanize_candidates(cands, judge):
        log.info("romanized Hindi words to Hinglish")
    if progress:
        progress(0.7, "judging clips")
    examples: list[dict] = []
    if learner:
        try:
            examples = learner.examples(info.channel, info.language)
        except Exception as e:
            log.warning("could not load reviewer examples: %s", e)
    bs = s.score.llm_batch_size
    for i in range(0, len(cands), bs):
        judge.score_batch(cands[i:i + bs], info.channel, info.title, examples or None)
    for c in cands:
        if learner:
            learner.score(c, info.channel)
        else:
            score.finalize(c, s.score)


def render_one(c: Candidate, src: Path, src_offset_s: float, cam: Box | None, size: tuple[int, int],
               out_dir: Path, s: Settings) -> Path:
    """Render candidate `c` from a local file that starts at stream time `src_offset_s`."""
    work = out_dir / ".work"
    work.mkdir(parents=True, exist_ok=True)
    ass = None
    if c.words and s.captions.enabled:
        ass = captions.write_ass(work / f"{int(c.peak_s)}.ass", c.words, c.start_s, s.render.width,
                                 s.render.height, s.captions, with_cam=cam is not None)
    out = out_dir / f"{int(c.peak_s):06d}_{c.final_score or 0:.1f}.mp4"
    render.render_clip(src, out, c.start_s - src_offset_s, c.end_s - src_offset_s, size, cam, s.render, ass)
    if ass:
        ass.unlink(missing_ok=True)
    c.clip_path = str(out)
    return out


def safe_facecam(video: Path, s: Settings) -> tuple[Box | None, tuple[int, int]]:
    """Facecam detection that degrades to 'no facecam' (blurred layout) instead of failing."""
    try:
        if not s.facecam.enabled:
            from .facecam import probe_size
            return None, probe_size(video)
        return detect_facecam(video, s.facecam.min_hits_ratio, s.facecam.max_face_frac)
    except Exception as e:
        log.warning("facecam detection failed, using blurred layout: %s", e)
        from .facecam import probe_size
        return None, probe_size(video)


# ---------------------------------------------------------------- VOD job
def run_vod_job(job_id: str, url: str, s: Settings, store: Store, stop: threading.Event) -> None:
    job_dir = s.jobs_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    def progress(p: float, msg: str) -> None:
        if stop.is_set():
            raise Cancelled()
        store.update_job(job_id, progress=round(p, 3), message=msg, status="running")

    try:
        progress(0.01, "reading stream info")
        info = sources.probe(url)
        if info.is_live:
            raise RuntimeError("stream is live: start it in live mode")
        store.update_job(job_id, title=info.title, channel=info.channel, mode="vod",
                         meta={"language": info.language, "duration_s": info.duration_s,
                               "chat_replay": info.has_chat_replay, "heatmap": bool(info.heatmap)})

        progress(0.03, "downloading audio for analysis")
        pcm = WavPcm(sources.download_audio(info.url, job_dir / "audio.wav"))
        total_s = int(pcm.duration_s)

        chat = []
        if info.has_chat_replay:
            progress(0.15, "reading chat replay")
            chat = sources.fetch_chat_replay(info.url, job_dir / "chat")

        progress(0.25, "finding exciting moments")
        tl = detect.build_timeline(total_s, s.detect, pcm.rms_db(s.detect.audio_window_s), chat, info.heatmap)
        cands = detect.pick_candidates(tl, s.detect, total_s)
        signals = [n for n, ok in (("audio", True), ("chat", bool(chat)), ("most-replayed", bool(info.heatmap))) if ok]
        progress(0.35, f"{len(cands)} candidate moments from {', '.join(signals)}; transcribing")

        judge = LLMJudge(s)
        learner = feedback.get_learner(store, s)
        understand(cands, pcm, info, s, judge, progress, learner)
        explore = learner.pick_exploration(cands)
        to_title = [c for c in cands if c.decision == "keep"] + explore
        if to_title:
            progress(0.76, f"writing YouTube titles for {len(to_title)} clips")
            titles.refine_titles(to_title, info, judge, s)
        for c in cands:
            c_id = store.save_clip(job_id, c.to_dict())
            c.__dict__["_id"] = c_id

        keep = sorted([c for c in cands if c.decision == "keep"], key=lambda c: -(c.final_score or 0)) + explore
        clips_dir = job_dir / "clips"
        cam_info: tuple | None = None
        cam_tries = 0
        for n, c in enumerate(keep):
            progress(0.78 + 0.2 * n / max(1, len(keep)), f"rendering clip {n + 1}/{len(keep)}")
            a, b = max(0.0, c.start_s - 2), c.end_s + 2
            if n:
                time.sleep(s.downloads.pause_s)
            try:
                raw = sources.download_video_section(info.url, job_dir / "raw" / f"{int(c.peak_s)}.mp4", a, b,
                                                     s.downloads.max_height)
                if cam_info is None or (cam_info[0] is None and cam_tries < s.facecam.tries):
                    cam_tries += 1  # the streamer may be off-cam in one clip: look again in the next ones
                    cam_info = safe_facecam(raw, s)
                    store.update_job(job_id, meta={**json.loads((store.get_job(job_id) or {}).get("meta") or "{}"),
                                                   "facecam": cam_info[0].__dict__ if cam_info[0] else None})
                if scenes.keep(c, raw, a, cam_info[0], cam_info[1], s):
                    render_one(c, raw, a, cam_info[0], cam_info[1], clips_dir, s)
                raw.unlink(missing_ok=True)
                store.save_clip(job_id, {**c.to_dict(), "id": c.__dict__["_id"]})
            except Cancelled:
                raise
            except Exception as e:  # one bad clip must not sink the job
                log.warning("render failed for clip at %ss: %s", int(c.peak_s), e)
        skipped = sum(any(r.endswith("not gameplay") for r in c.reasons) for c in keep)
        shutil.rmtree(job_dir / "raw", ignore_errors=True)
        shutil.rmtree(clips_dir / ".work", ignore_errors=True)
        (job_dir / "result.json").write_text(json.dumps([c.to_dict() for c in cands], ensure_ascii=False))
        (job_dir / "audio.wav").unlink(missing_ok=True)
        shutil.rmtree(job_dir / "chat", ignore_errors=True)
        store.update_job(job_id, status="done", progress=1.0,
                         message=f"{len(keep) - len(explore)} clips scored ≥ {s.score.threshold} out of "
                                 f"{len(cands)} candidates" + (f", plus {len(explore)} borderline to learn from"
                                                               if explore else "")
                                 + (f"; {skipped} skipped as non-gameplay screens" if skipped else ""))
    except Cancelled:
        store.update_job(job_id, status="stopped", message="stopped by user")
    except Exception as e:
        log.exception("job %s failed", job_id)
        store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:300])


def _section_source(url: str, mode: str, s: Settings) -> Callable[[float, float, Path], tuple[Path, float]]:
    """fetch(start_s, end_s, dest) -> (file, stream time where the file starts)."""
    if mode == "live":
        try:
            if sources.probe(url).is_live:
                from .dvr import LiveDvr
                dvr = LiveDvr(url, s.downloads.max_height, workers=s.live.dvr_workers)
                return dvr.section
        except Exception as e:
            log.warning("live stream not readable from its DVR (%s); trying the finished video", e)

    def vod(a: float, b: float, dest: Path) -> tuple[Path, float]:
        return sources.download_video_section(url, dest, a, b, s.downloads.max_height), a
    return vod


def run_rerender_job(job_id: str, s: Settings, store: Store, stop: threading.Event,
                     only_missing: bool = False) -> None:
    """Re-render a stream's kept clips from saved transcripts with the current layout/captions.

    Clip times are stream time for every job, so sections come from the finished video, or, while a live stream
    is still on air, from its DVR.
    """
    from .models import Word
    from .romanize import clean_word

    job = store.get_job(job_id)
    if not job:
        return
    job_dir = s.jobs_dir / job_id
    clips_dir = job_dir / "clips"
    rows = [r for r in store.list_clips(job_id) if r["decision"] == "keep" or r["data"].get("explore")]
    try:
        url = job["url"]
        fetch = _section_source(url, job.get("mode") or "vod", s)
        cam_info: tuple | None = None
        cam_tries = 0
        done = 0
        for n, r in enumerate(rows):
            if stop.is_set():
                raise Cancelled()
            if only_missing and r["clip_path"] and Path(r["clip_path"]).exists():
                continue
            store.update_job(job_id, status="running", progress=round(n / max(1, len(rows)), 3),
                             message=f"re-rendering clip {n + 1}/{len(rows)}")
            time.sleep(s.downloads.pause_s)
            words = [Word(w["start"], w["end"], clean_word(w["text"])) for w in r["data"].get("words", [])]
            c = Candidate(peak_s=r["peak_s"], start_s=r["start_s"], end_s=r["end_s"], signal_score=r["signal_score"],
                          words=[w for w in words if w.text], final_score=r["final_score"], decision=r["decision"])
            a, b = max(0.0, c.start_s - 2), c.end_s + 2
            try:
                raw, raw_off = fetch(a, b, job_dir / "raw" / f"{int(c.peak_s)}.mp4")
                if cam_info is None or (cam_info[0] is None and cam_tries < s.facecam.tries):
                    cam_tries += 1  # the streamer may be off-cam in one clip: look again in the next ones
                    cam_info = safe_facecam(raw, s)
                    meta = json.loads(job.get("meta") or "{}")
                    meta["facecam"] = cam_info[0].__dict__ if cam_info[0] else None
                    store.update_job(job_id, meta=meta)
                if r["clip_path"]:
                    Path(r["clip_path"]).unlink(missing_ok=True)
                render_one(c, raw, raw_off, cam_info[0], cam_info[1], clips_dir, s)
                raw.unlink(missing_ok=True)
                store.set_clip_path(r["id"], c.clip_path)
                done += 1
            except Cancelled:
                raise
            except Exception as e:
                log.warning("re-render failed for clip at %ss: %s", int(c.peak_s), e)
        shutil.rmtree(job_dir / "raw", ignore_errors=True)
        shutil.rmtree(clips_dir / ".work", ignore_errors=True)
        store.update_job(job_id, status="done", progress=1.0, message=f"rendered {done} clips" + (" (missing ones only)" if only_missing else ""))
    except Cancelled:
        store.update_job(job_id, status="stopped", message="stopped by user")
    except Exception as e:
        log.exception("re-render %s failed", job_id)
        store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:300])


# ---------------------------------------------------------------- re-title an existing stream
def run_retitle_job(job_id: str, s: Settings, store: Store, stop: threading.Event) -> None:
    """Write YouTube titles for a stream's kept/exploration clips from their saved transcripts (text only)."""
    job = store.get_job(job_id)
    if not job:
        return
    try:
        meta = json.loads(job.get("meta") or "{}")
        rows = [r for r in store.list_clips(job_id) if r["decision"] == "keep" or r["data"].get("explore")]
        cands = [feedback.row_to_candidate(r) for r in rows]
        info = SourceInfo(url=job["url"], video_id="", title=job.get("title") or "", channel=job.get("channel") or "",
                          is_live=False, duration_s=None, language=meta.get("language"))
        store.update_job(job_id, status="running", progress=0.1,
                         message=f"writing YouTube titles for {len(cands)} clips")
        if stop.is_set():
            raise Cancelled()
        n = titles.refine_titles(cands, info, LLMJudge(s), s)
        for r, c in zip(rows, cands):
            if c.yt_title:
                store.set_clip_title(r["id"], c.yt_title, c.title_options, hook=c.llm_title)
        store.update_job(job_id, status="done", progress=1.0,
                         message=f"YouTube titles written for {n} of {len(cands)} clips")
    except Cancelled:
        store.update_job(job_id, status="stopped", message="stopped by user")
    except Exception as e:
        log.exception("re-title %s failed", job_id)
        store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:300])
