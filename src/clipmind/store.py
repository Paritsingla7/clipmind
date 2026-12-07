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
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id TEXT, label TEXT, reason TEXT DEFAULT '',
  source TEXT DEFAULT 'review', created REAL
);
CREATE INDEX IF NOT EXISTS idx_feedback_clip ON feedback(clip_id);
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id TEXT, platform TEXT, status TEXT, remote_id TEXT DEFAULT '',
  url TEXT DEFAULT '', error TEXT DEFAULT '', created REAL, posted_at REAL DEFAULT 0, retry_at REAL DEFAULT 0,
  stats TEXT DEFAULT '{}', stats_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_posts_clip ON posts(clip_id);
CREATE TABLE IF NOT EXISTS scorer_models (
  version INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, status TEXT, n_labels INTEGER, n_pos INTEGER,
  label_hash TEXT, model TEXT, metrics TEXT, note TEXT DEFAULT ''
);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(clips)")}
            if "review_reason" not in cols:  # databases created before the feedback loop
                self._db.execute("ALTER TABLE clips ADD COLUMN review_reason TEXT DEFAULT ''")
                self._db.commit()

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

    def delete_job(self, jid: str) -> int:
        """Remove a job, its clips and their review history. Returns how many clips went with it."""
        with self._lock:
            ids = [r[0] for r in self._db.execute("SELECT id FROM clips WHERE job_id=?", (jid,))]
            self._db.executemany("DELETE FROM feedback WHERE clip_id=?", [(i,) for i in ids])
            self._db.executemany("UPDATE posts SET status='cancelled', error='stream deleted' "
                                 "WHERE clip_id=? AND status='queued'", [(i,) for i in ids])
            self._db.execute("DELETE FROM clips WHERE job_id=?", (jid,))
            self._db.execute("DELETE FROM jobs WHERE id=?", (jid,))
            self._db.commit()
            return len(ids)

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
             c.get("final_score"), c["decision"], cid, c.get("yt_title") or c.get("llm_title"), c.get("llm_reason"),
             json.dumps(c.get("llm_tags") or []), c.get("language"), c.get("transcript"),
             c.get("clip_path"), json.dumps({"reasons": c.get("reasons"), "components": c.get("components"),
                        "words": c.get("words") or [], "explore": bool(c.get("explore")),
                        "scorer_version": int(c.get("scorer_version") or 0), "fewshot": bool(c.get("fewshot")),
                        "hook": c.get("llm_title"), "title_options": c.get("title_options") or [],
                        "edges": c.get("edges") or "window"},
                       ensure_ascii=False)))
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

    def set_review(self, clip_id: str, review: str, reason: str = "", source: str = "review") -> None:
        """Current label on the clip + an append-only event (the history is never rewritten)."""
        with self._lock:
            self._db.execute("UPDATE clips SET review=?, review_reason=? WHERE id=?", (review, reason, clip_id))
            self._db.execute("INSERT INTO feedback(clip_id,label,reason,source,created) VALUES(?,?,?,?,?)",
                             (clip_id, review, reason, source, time.time()))
            self._db.commit()

    def labeled_clips(self, ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Every approved/rejected clip with its job's channel, newest review first.
        With ids: exactly those clips, whatever their review (labels from views)."""
        where = ("c.id IN (" + ",".join("?" * len(ids)) + ")") if ids is not None else \
            "c.review IN ('approved','rejected')"
        if ids == []:
            return []
        rows = self._all(
            "SELECT c.*, j.channel AS channel, "
            "(SELECT MAX(created) FROM feedback f WHERE f.clip_id=c.id) AS reviewed_at "
            f"FROM clips c LEFT JOIN jobs j ON j.id=c.job_id WHERE {where} "
            "ORDER BY reviewed_at DESC", tuple(ids or ()))
        for r in rows:
            r["tags"] = json.loads(r["tags"] or "[]")
            r["data"] = json.loads(r["data"] or "{}")
        return rows

    def feedback_events(self, clip_id: str | None = None) -> list[dict[str, Any]]:
        if clip_id:
            return self._all("SELECT * FROM feedback WHERE clip_id=? ORDER BY id", (clip_id,))
        return self._all("SELECT * FROM feedback ORDER BY id")

    def set_clip_title(self, clip_id: str, title: str, options: list[str] | None = None,
                       hook: str | None = None) -> None:
        """Set the YouTube title; `options`/`hook` (when given) are stored alongside in the clip's data."""
        with self._lock:
            row = self._db.execute("SELECT title, data FROM clips WHERE id=?", (clip_id,)).fetchone()
            if not row:
                return
            data = json.loads(row["data"] or "{}")
            if not data.get("hook"):
                data["hook"] = hook or row["title"]  # the judge's phrase survives as the hook
            if options is not None:
                data["title_options"] = options
            self._db.execute("UPDATE clips SET title=?, data=? WHERE id=?",
                             (title, json.dumps(data, ensure_ascii=False), clip_id))
            self._db.commit()

    def set_clip_score(self, clip_id: str, final_score: float, decision: str, scorer_version: int) -> None:
        with self._lock:
            row = self._db.execute("SELECT data FROM clips WHERE id=?", (clip_id,)).fetchone()
            if not row:
                return
            data = json.loads(row["data"] or "{}")
            data["scorer_version"] = scorer_version
            self._db.execute("UPDATE clips SET final_score=?, decision=?, data=? WHERE id=?",
                             (final_score, decision, json.dumps(data, ensure_ascii=False), clip_id))
            self._db.commit()

    # scorer models ----------------------------------------------------
    def save_model(self, status: str, n_labels: int, n_pos: int, label_hash: str, model: dict, metrics: dict,
                   note: str = "") -> int:
        with self._lock:
            if status == "active":
                self._db.execute("UPDATE scorer_models SET status='retired' WHERE status='active'")
            cur = self._db.execute(
                "INSERT INTO scorer_models(created,status,n_labels,n_pos,label_hash,model,metrics,note) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (time.time(), status, n_labels, n_pos, label_hash, json.dumps(model), json.dumps(metrics), note))
            self._db.commit()
            return int(cur.lastrowid or 0)

    def list_models(self) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM scorer_models ORDER BY version DESC LIMIT 50")
        for r in rows:
            r["model"] = json.loads(r["model"] or "{}")
            r["metrics"] = json.loads(r["metrics"] or "{}")
        return rows

    def _one_model(self, where: str, args: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(f"SELECT * FROM scorer_models WHERE {where} ORDER BY version DESC LIMIT 1", args)
        if not rows:
            return None
        r = rows[0]
        r["model"] = json.loads(r["model"] or "{}")  # may raise on a corrupt row: callers fall back to the rule
        r["metrics"] = json.loads(r["metrics"] or "{}")
        return r

    def get_model(self, version: int) -> dict[str, Any] | None:
        return self._one_model("version=?", (version,))

    def active_model(self) -> dict[str, Any] | None:
        return self._one_model("status='active'")

    def latest_model(self) -> dict[str, Any] | None:
        return self._one_model("1=1")

    def activate_model(self, version: int | None) -> None:
        """Make `version` the active scorer; None = back to the plain rule."""
        with self._lock:
            self._db.execute("UPDATE scorer_models SET status='retired' WHERE status='active'")
            if version is not None:
                self._db.execute("UPDATE scorer_models SET status='active' WHERE version=?", (version,))
            self._db.commit()

    # posts (a clip posted to YouTube or Instagram: posting.py) ---------------
    POST_STATUSES = ("queued", "posting", "posted", "failed", "cancelled")

    def add_post(self, clip_id: str, platform: str) -> int:
        cur = self._exec("INSERT INTO posts(clip_id,platform,status,created) VALUES(?,?,?,?)",
                         (clip_id, platform, "queued", time.time()))
        return int(cur.lastrowid or 0)

    def update_post(self, post_id: int, **kw: Any) -> None:
        if "stats" in kw:
            kw["stats"] = json.dumps(kw["stats"])
        cols = ", ".join(f"{k}=?" for k in kw)
        self._exec(f"UPDATE posts SET {cols} WHERE id=?", (*kw.values(), post_id))

    def list_posts(self, clip_id: str | None = None, platform: str | None = None,
                   status: str | None = None) -> list[dict[str, Any]]:
        where, args = [], []
        for col, val in (("clip_id", clip_id), ("platform", platform), ("status", status)):
            if val is not None:
                where.append(f"{col}=?")
                args.append(val)
        rows = self._all("SELECT * FROM posts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id",
                         tuple(args))
        for r in rows:
            r["stats"] = json.loads(r["stats"] or "{}")
        return rows

    def get_post(self, post_id: int) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM posts WHERE id=?", (post_id,))
        if rows:
            rows[0]["stats"] = json.loads(rows[0]["stats"] or "{}")
        return rows[0] if rows else None

    def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM clips WHERE id=?", (clip_id,))
        return rows[0] if rows else None
