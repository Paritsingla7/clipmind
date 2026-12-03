"""HTTP API + the review page."""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .config import get_settings
from .jobs import JobManager
from .store import Store

log = logging.getLogger(__name__)
settings = get_settings()
store = Store(settings.db_path)
from . import sources as _sources  # noqa: E402
_sources.configure(settings.ytdlp_cookies_from_browser)
manager = JobManager(settings, store)
for _j in store.list_jobs():  # threads do not survive a restart
    if _j["status"] in ("queued", "running"):
        store.update_job(_j["id"], status="interrupted", message="server restarted while this was running")
app = FastAPI(title="clipmind")
WEB = Path(__file__).parent / "web"


class NewJob(BaseModel):
    url: str
    mode: str = "auto"  # auto | live | vod


class Review(BaseModel):
    review: str  # approved | rejected | pending


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


@app.get("/api/settings")
def get_cfg() -> dict:
    return {"threshold": settings.score.threshold, "transcriber": settings.transcriber,
            "llm_model": settings.score.llm_model, "mistral": bool(settings.mistral_api_key),
            "assemblyai": bool(settings.assemblyai_api_key)}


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
        j["n_kept"] = sum(c["decision"] == "keep" for c in clips)
        j["n_approved"] = sum(c["review"] == "approved" for c in clips)
        j["n_rendered"] = sum(bool(c["clip_path"] and Path(c["clip_path"]).exists()) for c in clips)
    return jobs


@app.post("/api/jobs/{jid}/stop")
def stop_job(jid: str) -> dict:
    return {"stopped": manager.stop(jid)}


@app.post("/api/jobs/{jid}/rerender")
def rerender(jid: str, only_missing: bool = False) -> dict:
    job = store.get_job(jid)
    if not job or job["mode"] != "vod":
        raise HTTPException(400, "re-render works for finished-stream jobs")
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
    c = store.get_clip(cid)
    if not c:
        raise HTTPException(404)
    store.set_review(cid, body.review)
    # approved clips are copied (with their metadata) to one folder: the hand-off to the upload side
    out = settings.data_dir / "approved"
    out.mkdir(exist_ok=True)
    stem = f"{c['job_id']}_{cid}"
    if body.review == "approved" and c["clip_path"] and Path(c["clip_path"]).exists():
        shutil.copy2(c["clip_path"], out / f"{stem}.mp4")
        job = store.get_job(c["job_id"]) or {}
        meta = {"title": c["title"], "tags": json.loads(c["tags"] or "[]"), "score": c["final_score"],
                "reason": c["reason"], "language": c["language"], "source_url": job.get("url"),
                "source_title": job.get("title"), "channel": job.get("channel"),
                "source_start_s": c["start_s"], "source_end_s": c["end_s"], "transcript": c["transcript"]}
        (out / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    else:
        (out / f"{stem}.mp4").unlink(missing_ok=True)
        (out / f"{stem}.json").unlink(missing_ok=True)
    return {"ok": True}
