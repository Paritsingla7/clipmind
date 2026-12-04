"""CLI: `python -m clipmind serve` or `python -m clipmind run <url>`."""
from __future__ import annotations

import argparse
import logging
import time


def main() -> None:
    ap = argparse.ArgumentParser(prog="clipmind")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="start the web app")
    sv.add_argument("--host")
    sv.add_argument("--port", type=int)
    rn = sub.add_parser("run", help="process one stream headless")
    rn.add_argument("url")
    rn.add_argument("--mode", default="auto", choices=["auto", "live", "vod"])
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if a.cmd == "serve":
        import uvicorn

        from .config import get_settings
        s = get_settings()  # includes host/port saved on the Settings page
        uvicorn.run("clipmind.app:app", host=a.host or s.host, port=a.port or s.port, log_level="info")
    else:
        from .app import manager, store
        jid = manager.start(a.url, a.mode)
        last = ""
        while manager.running(jid):
            j = store.get_job(jid)
            assert j is not None
            line = f"[{j['status']}] {j['progress']:.0%} {j['message']}"
            if line != last:
                print(line, flush=True)
                last = line
            time.sleep(2)
        j = store.get_job(jid)
        assert j is not None
        print(f"[{j['status']}] {j['message']}")
        for c in store.list_clips(jid):
            print(f"{c['final_score']:>5} {c['decision']:4} {int(c['peak_s'] // 60):4d}m  {c['title']}  {c['clip_path'] or ''}")


if __name__ == "__main__":
    main()
