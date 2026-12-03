"""SQLite persistence for jobs, clips and the user's review decisions (stdlib only)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, url TEXT, title TEXT, channel TEXT, mode TEXT, status TEXT,
  progress REAL DEFAULT 0, message TEXT DEFAULT '', created REAL, updated REAL, meta TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS clips (
  id TEXT PRIMARY KEY, job_id TEXT, peak_s REAL, start_s REAL, end_s REAL,
  signal_score REAL, llm_score REAL, final_score REAL, decision TEXT, review TEXT DEFAULT 'pending',
  title TEXT, reason TEXT, tags TEXT, language TEXT, transcript TEXT, clip_path TEXT, data TEXT,
  FOREIGN KEY(job_id) REFERENCES jobs(id)
);
CREATE INDEX IF NOT EXISTS idx_clips_job ON clips(job_id);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # jobs -------------------------------------------------------------
    def create_job(self, url: str, mode: str) -> str:
        jid = uuid.uuid4().hex[:10]
        now = time.time()
        self._exec("INSERT INTO jobs(id,url,mode,status,created,updated) VALUES(?,?,?,?,?,?)",
                   (jid, url, mode, "queued", now, now))
        return jid

    def update_job(self, jid: str, **kw: Any) -> None:
        kw["updated"] = time.time()
        if "meta" in kw and not isinstance(kw["meta"], str):
            kw["meta"] = json.dumps(kw["meta"])
        cols = ", ".join(f"{k}=?" for k in kw)
        self._exec(f"UPDATE jobs SET {cols} WHERE id=?", (*kw.values(), jid))

    def get_job(self, jid: str) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM jobs WHERE id=?", (jid,))
        return rows[0] if rows else None

    def list_jobs(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM jobs ORDER BY created DESC LIMIT 100")

    # clips ------------------------------------------------------------
    def save_clip(self, job_id: str, c: dict[str, Any]) -> str:
        cid = c.get("id") or uuid.uuid4().hex[:10]
        self._exec(
            "INSERT OR REPLACE INTO clips(id,job_id,peak_s,start_s,end_s,signal_score,llm_score,final_score,"
            "decision,review,title,reason,tags,language,transcript,clip_path,data) "
            "VALUES(?,?,?,?,?,?,?,?,?,COALESCE((SELECT review FROM clips WHERE id=?),'pending'),?,?,?,?,?,?,?)",
            (cid, job_id, c["peak_s"], c["start_s"], c["end_s"], c["signal_score"], c.get("llm_score"),
             c.get("final_score"), c["decision"], cid, c.get("llm_title"), c.get("llm_reason"),
             json.dumps(c.get("llm_tags") or []), c.get("language"), c.get("transcript"),
             c.get("clip_path"), json.dumps({"reasons": c.get("reasons"), "components": c.get("components"),
                        "words": c.get("words") or []}, ensure_ascii=False)))
        return cid

    def list_clips(self, job_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM clips" + (" WHERE job_id=?" if job_id else "") + " ORDER BY final_score DESC"
        rows = self._all(sql, (job_id,) if job_id else ())
        for r in rows:
            r["tags"] = json.loads(r["tags"] or "[]")
            r["data"] = json.loads(r["data"] or "{}")
        return rows

    def set_clip_path(self, clip_id: str, path: str | None) -> None:
        self._exec("UPDATE clips SET clip_path=? WHERE id=?", (path, clip_id))

    def set_review(self, clip_id: str, review: str) -> None:
        self._exec("UPDATE clips SET review=? WHERE id=?", (review, clip_id))

    def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM clips WHERE id=?", (clip_id,))
        return rows[0] if rows else None
