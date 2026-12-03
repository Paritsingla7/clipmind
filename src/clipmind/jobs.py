"""Runs jobs in background threads and lets the API stop them."""
from __future__ import annotations

import threading
from collections.abc import Callable

from . import sources
from .config import Settings
from .live import run_live_job
from .pipeline import run_rerender_job, run_retitle_job, run_vod_job
from .store import Store


class JobManager:
    def __init__(self, s: Settings | Callable[[], Settings], store: Store):
        """`s`: fixed settings, or a getter for the current ones. Each job keeps the settings it started with."""
        self._settings = s if callable(s) else (lambda: s)
        self.store = store
        self._stops: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}

    def start(self, url: str, mode: str = "auto") -> str:
        if mode == "auto":
            mode = "live" if sources.probe(url).is_live else "vod"
        jid = self.store.create_job(url, mode)
        stop = threading.Event()
        fn = run_live_job if mode == "live" else run_vod_job
        t = threading.Thread(target=fn, args=(jid, url, self._settings(), self.store, stop), daemon=True,
                             name=f"job-{jid}")
        self._stops[jid], self._threads[jid] = stop, t
        t.start()
        return jid

    def rerender(self, jid: str, only_missing: bool = False) -> None:
        self._follow_up(jid, run_rerender_job, only_missing)

    def retitle(self, jid: str) -> None:
        self._follow_up(jid, run_retitle_job)

    def _follow_up(self, jid: str, fn, *extra) -> None:
        """Run a follow-up task on a finished job in the background (one task per job at a time)."""
        if self.running(jid):
            raise RuntimeError("job is still running")
        stop = threading.Event()
        t = threading.Thread(target=fn, args=(jid, self._settings(), self.store, stop, *extra), daemon=True)
        self._stops[jid], self._threads[jid] = stop, t
        t.start()

    def stop(self, jid: str) -> bool:
        ev = self._stops.get(jid)
        if ev:
            ev.set()
        return ev is not None

    def running(self, jid: str) -> bool:
        t = self._threads.get(jid)
        return bool(t and t.is_alive())

    def join(self, jid: str) -> None:
        t = self._threads.get(jid)
        if t:
            t.join()
