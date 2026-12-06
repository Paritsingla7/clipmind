"""HTTP API + the review page."""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import feedback, guard, llm, sources
from .config import IN_DOCKER, REASONS, Settings
from .jobs import JobManager
from .providers import resolve
from .settings_store import SettingsStore
from .store import Store

log = logging.getLogger(__name__)
config = SettingsStore()


def cfg() -> Settings:
    """The current settings. Read per request; never cache in a module global."""
    return config.get()


store = Store(cfg().db_path)
manager = JobManager(cfg, store)
learner = feedback.get_learner(store, cfg())


def _apply(s: Settings) -> None:
    """Push a saved change into the shared parts. Jobs already running keep their own settings."""
    sources.configure(s.downloads.cookies_from_browser)
    llm.limiter_for(s)
    learner.reconfigure(s)


_apply(cfg())
config.subscribe(_apply)
for _j in store.list_jobs():  # threads do not survive a restart
    if _j["status"] in ("queued", "running"):
        store.update_job(_j["id"], status="interrupted", message="server restarted while this was running")
app = FastAPI(title="clipmind")


@app.middleware("http")
async def _guard(request: Request, call_next) -> Response:
    """Refuse requests another website makes through the user's browser (see guard.py)."""
    s = cfg()
    why = guard.refusal(request.method, request.headers.get("host", ""), request.headers.get("origin"),
                        request.headers.get("sec-fetch-site"), s.host, s.allowed_hosts, IN_DOCKER)
    if why:
        log.warning("refused %s %s: %s", request.method, request.url.path, why)
        return JSONResponse({"detail": why}, status_code=403)
    return await call_next(request)

WEB = Path(__file__).parent / "web"
app.mount("/static", StaticFiles(directory=WEB), name="static")


class NewJob(BaseModel):
    url: str
    mode: str = "auto"  # auto | live | vod


class Review(BaseModel):
    review: str  # approved | rejected | pending
    reason: str = ""  # one of REASONS; render problems are logged but not learned from


class Activate(BaseModel):
    version: int | None = None  # None = back to the plain rule


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB / "icon.png", media_type="image/png")


@app.get("/settings", response_class=HTMLResponse)
def settings_page() -> str:
    return (WEB / "settings.html").read_text(encoding="utf-8")


@app.get("/api/settings")
def get_cfg() -> dict:
    """Short summary for the review page header."""
    s = cfg()
    ai = resolve(s)
    return {"threshold": s.score.threshold, "transcriber": s.transcriber,
            "llm_model": ai.model, "llm_provider": ai.provider.label, "llm_key_url": ai.provider.key_url,
            "llm": ai.ready, "llm_key_field": "Mistral API key" if ai.name == "mistral" else "AI API key",
            "assemblyai": bool(s.assemblyai_api_key), "reasons": REASONS[1:],
            "learn_reasons": s.feedback.learn_reasons, "settings_problem": config.problem}


# ---------------------------------------------------------------- the Settings page
class SaveSettings(BaseModel):
    changes: dict[str, Any] = {}
    reset: list[str] = []


class Secret(BaseModel):
    value: str = ""


@app.get("/api/config")
def config_schema() -> dict:
    """Every setting with its label, help, limits, current value and where that value comes from."""
    return config.schema()


@app.post("/api/config")
def config_save(body: SaveSettings) -> dict:
    r = config.save(body.changes, body.reset)
    if not r["ok"]:
        raise HTTPException(422, {"errors": r["errors"]})
    return r


@app.post("/api/config/secret/{field}")
def config_secret(field: str, body: Secret) -> dict:
    r = config.set_secret(field, body.value)
    if not r["ok"]:
        raise HTTPException(400, r["message"])
    return r


@app.post("/api/config/secret/{field}/test")
def config_secret_test(field: str, body: Secret) -> dict:
    return config.test_secret(field, body.value)


@app.post("/api/jobs")
def create_job(body: NewJob) -> dict:
    try:
        return {"id": manager.start(body.url.strip(), body.mode)}
    except Exception as e:
        raise HTTPException(400, f"could not start: {e}")


@app.get("/api/jobs")
def list_jobs() -> list[dict]:
    jobs = store.list_jobs()
    for j in jobs:
        j["meta"] = json.loads(j.get("meta") or "{}")
        j["running"] = manager.running(j["id"])
        clips = store.list_clips(j["id"])
        j["n_candidates"] = len(clips)
        target = [c for c in clips if c["decision"] == "keep" or c["data"].get("explore")]
        j["n_kept"] = sum(c["decision"] == "keep" for c in clips)
        j["n_explore"] = sum(bool(c["data"].get("explore")) and c["decision"] != "keep" for c in clips)
        j["n_target"] = len(target)
        j["n_approved"] = sum(c["review"] == "approved" for c in clips)
        j["n_rendered"] = sum(bool(c["clip_path"] and Path(c["clip_path"]).exists()) for c in target)
    return jobs


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str) -> dict:
    """Delete a stream: its clips, reviews and files. Approved copies in data/approved/ are kept."""
    if not store.get_job(jid):
        raise HTTPException(404)
    if manager.running(jid):
        raise HTTPException(409, "stop the job before deleting it")
    n = store.delete_job(jid)
    shutil.rmtree(cfg().jobs_dir / jid, ignore_errors=True)
    return {"deleted": jid, "clips": n}


@app.post("/api/jobs/{jid}/stop")
def stop_job(jid: str) -> dict:
    return {"stopped": manager.stop(jid)}


@app.post("/api/jobs/{jid}/rerender")
def rerender(jid: str, only_missing: bool = False) -> dict:
    job = store.get_job(jid)
    if not job:
        raise HTTPException(404)
    try:
        manager.rerender(jid, only_missing)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.get("/api/jobs/{jid}/clips")
def job_clips(jid: str) -> list[dict]:
    clips = store.list_clips(jid)
    for c in clips:
        c["has_video"] = bool(c["clip_path"] and Path(c["clip_path"]).exists())
        c["data"].pop("words", None)
    return clips


@app.get("/api/clips/{cid}/video")
def clip_video(cid: str):
    c = store.get_clip(cid)
    if not c or not c["clip_path"] or not Path(c["clip_path"]).exists():
        raise HTTPException(404)
    return FileResponse(c["clip_path"], media_type="video/mp4")


@app.post("/api/clips/{cid}/review")
def review(cid: str, body: Review) -> dict:
    if body.review not in {"approved", "rejected", "pending"}:
        raise HTTPException(400, "review must be approved|rejected|pending")
    if body.reason not in REASONS:
        raise HTTPException(400, f"reason must be one of {REASONS[1:]}")
    c = store.get_clip(cid)
    if not c:
        raise HTTPException(404)
    store.set_review(cid, body.review, body.reason if body.review == "rejected" else "")
    learner.notify()
    _export(cid)
    return {"ok": True}


def _export(cid: str) -> None:
    """Approved clips are copied (with their metadata) to one folder: the hand-off to the upload side."""
    c = store.get_clip(cid)
    if not c:
        return
    out = cfg().data_dir / "approved"
    out.mkdir(exist_ok=True)
    stem = f"{c['job_id']}_{cid}"
    if c["review"] == "approved" and c["clip_path"] and Path(c["clip_path"]).exists():
        if not (out / f"{stem}.mp4").exists():
            shutil.copy2(c["clip_path"], out / f"{stem}.mp4")
        job = store.get_job(c["job_id"]) or {}
        data = json.loads(c["data"] or "{}")
        meta = {"title": c["title"], "hook": data.get("hook"), "title_options": data.get("title_options") or [],
                "tags": json.loads(c["tags"] or "[]"), "score": c["final_score"],
                "reason": c["reason"], "language": c["language"], "source_url": job.get("url"),
                "source_title": job.get("title"), "channel": job.get("channel"),
                "source_start_s": c["start_s"], "source_end_s": c["end_s"], "transcript": c["transcript"]}
        (out / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    else:
        (out / f"{stem}.mp4").unlink(missing_ok=True)
        (out / f"{stem}.json").unlink(missing_ok=True)


class Title(BaseModel):
    title: str


@app.post("/api/clips/{cid}/title")
def set_title(cid: str, body: Title) -> dict:
    from .titles import sanitize
    t = sanitize(body.title)
    hard_max = cfg().titles.hard_max
    if not t or len(t) > hard_max:
        raise HTTPException(400, f"title must be 1-{hard_max} characters")
    if not store.get_clip(cid):
        raise HTTPException(404)
    store.set_clip_title(cid, t)
    _export(cid)  # keep the hand-off JSON in step if the clip is already approved
    return {"title": t}


@app.post("/api/jobs/{jid}/retitle")
def retitle(jid: str) -> dict:
    if not store.get_job(jid):
        raise HTTPException(404)
    try:
        manager.retitle(jid)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


# ---------------------------------------------------------------- learning from reviews
@app.get("/api/learning")
def learning_status() -> dict:
    return learner.status()


@app.post("/api/learning/retrain")
def learning_retrain() -> dict:
    try:
        return learner.retrain(force=True)
    except Exception as e:
        log.exception("manual retrain failed")
        raise HTTPException(500, f"retrain failed: {e}")


@app.post("/api/learning/activate")
def learning_activate(body: Activate) -> dict:
    try:
        learner.activate(body.version)
    except KeyError:
        raise HTTPException(404, "no such model version")
    except Exception as e:
        raise HTTPException(400, f"that model cannot be used: {e}")
    return {"active_version": learner.model().version}


@app.post("/api/jobs/{jid}/rescore")
def rescore(jid: str) -> dict:
    if not store.get_job(jid):
        raise HTTPException(404)
    if manager.running(jid):
        raise HTTPException(409, "job is still running")
    return learner.rescore_job(jid)
