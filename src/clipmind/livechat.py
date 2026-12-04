"""Minimal YouTube live-chat reader (the same internal endpoint the web player uses). No API quota."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable

import httpx

log = logging.getLogger(__name__)
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


def _text(renderer: dict) -> str:
    runs = (renderer.get("message") or {}).get("runs") or []
    return "".join(r.get("text") or ((r.get("emoji") or {}).get("shortcuts") or [""])[0] for r in runs)


def _extract(actions: list, on_message: Callable[[float, str], None]) -> int:
    n = 0
    for act in actions or []:
        item = (act.get("addChatItemAction") or {}).get("item") or {}
        r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
        if not r:
            continue
        try:
            ts = int(r.get("timestampUsec", 0)) / 1e6 or time.time()
        except ValueError:
            ts = time.time()
        txt = _text(r).strip()
        if txt:
            on_message(ts, txt)
            n += 1
    return n


def _next_cont(holder: dict) -> tuple[str | None, float]:
    for c in holder.get("continuations") or []:
        for v in c.values():
            if isinstance(v, dict) and v.get("continuation"):
                return v["continuation"], float(v.get("timeoutMs", 5000)) / 1000.0
    return None, 5.0


class LiveChatReader(threading.Thread):
    """Calls on_message(unix_ts, text) for every chat message until stop is set or chat ends."""

    def __init__(self, video_id: str, on_message: Callable[[float, str], None], stop: threading.Event):
        super().__init__(daemon=True, name=f"chat-{video_id}")
        self.video_id, self.on_message, self.stop = video_id, on_message, stop
        self.count = 0
        self.error: str | None = None

    def run(self) -> None:
        backoff = 2.0
        while not self.stop.is_set():
            try:
                self._session()
                return
            except Exception as e:  # reconnect: chat is a bonus signal, never fatal
                self.error = str(e)
                log.warning("live chat error, retrying: %s", e)
                self.stop.wait(backoff)
                backoff = min(60.0, backoff * 2)

    def _session(self) -> None:
        with httpx.Client(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                          cookies={"SOCS": "CAI", "CONSENT": "YES+1"}, timeout=20, follow_redirects=True) as cl:
            html = cl.get("https://www.youtube.com/live_chat", params={"is_popout": 1, "v": self.video_id}).text
            key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
            ver = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html)
            m = re.search(r'(?:window\["ytInitialData"\]|var ytInitialData)\s*=\s*(\{.+?\});\s*</script>', html, re.DOTALL)
            if not (key and m):
                raise RuntimeError("live chat page did not contain chat data (chat disabled or members-only?)")
            data = json.loads(m.group(1))
            lcr = (data.get("contents") or {}).get("liveChatRenderer") or {}
            cont, wait = _next_cont(lcr)
            if not cont:
                raise RuntimeError("no chat continuation token")
            ctx = {"client": {"clientName": "WEB", "clientVersion": ver.group(1) if ver else "2.20251201.00.00",
                              "hl": "en", "gl": "US"}}
            url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?key={key.group(1)}&prettyPrint=false"
            empty_polls = 0
            while not self.stop.is_set():
                r = cl.post(url, json={"context": ctx, "continuation": cont})
                r.raise_for_status()
                lcc = (r.json().get("continuationContents") or {}).get("liveChatContinuation")
                if not lcc:
                    empty_polls += 1
                    if empty_polls > 5:
                        log.info("live chat ended")
                        return
                    self.stop.wait(5)
                    continue
                empty_polls = 0
                self.count += _extract(lcc.get("actions"), self.on_message)
                nxt, wait = _next_cont(lcc)
                if not nxt:
                    return
                cont = nxt
                self.stop.wait(min(max(wait, 1.0), 8.0))
