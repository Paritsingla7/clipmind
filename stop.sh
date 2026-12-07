#!/usr/bin/env bash
# Stops clipmind completely, whichever way start.sh started it: the app, every download, recording or render
# it started, and its window. Your clips, settings and keys stay in ./data. A job cut off here shows as
# "interrupted" next time.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
stopped=""

# native: the server start.sh started (pid file), or any `clipmind serve` running from this folder
pids=""
if [ -f data/clipmind.pid ]; then pids="$(cat data/clipmind.pid)"; fi
for p in $(pgrep -f "python -m clipmind serve" || true); do
  [ "$(readlink "/proc/$p/cwd" 2>/dev/null || true)" = "$ROOT" ] && pids="$pids $p"
done
# tell the user if this cuts off a job
port="${CLIPMIND_HOST_PORT:-$(cat data/.port 2>/dev/null || echo 8765)}"
running="$(curl -sf "http://127.0.0.1:${port}/api/jobs" 2>/dev/null \
  | grep -o '"status": *"\(running\|queued\)"' | wc -l || true)"
if [ "${running:-0}" -gt 0 ] && [ -z "${CLIPMIND_NO_NOTIFY:-}" ] && command -v notify-send >/dev/null 2>&1; then
  notify-send -i "$ROOT/src/clipmind/web/icon.png" "clipmind" \
    "Stopped with $running job(s) still running. They show as interrupted; start them again from the Clips page." || true
fi

# start.sh starts the app as the leader of its own process group, so killing the group also ends the
# yt-dlp and ffmpeg processes it started
for p in $pids; do
  pg="$(ps -o pgid= -p "$p" 2>/dev/null | tr -d ' ' || true)"
  if [ -n "$pg" ] && [ "$pg" = "$p" ]; then
    kill -- "-$pg" 2>/dev/null && stopped=1
  else
    kill "$p" 2>/dev/null && stopped=1
  fi
done
# wait until it has really exited (and let go of its port), so a start right after this works; force after 10 s
for _ in $(seq 20); do
  alive=""
  for p in $pids; do kill -0 "$p" 2>/dev/null && alive=1; done
  [ -z "$alive" ] && break
  sleep 0.5
done
for p in $pids; do kill -9 "$p" 2>/dev/null || true; done
rm -f data/clipmind.pid

# the app window, if it is still open (stop.sh run by hand)
pkill -f -- "--user-data-dir=$ROOT/data/.window" 2>/dev/null || true

# docker
if command -v docker >/dev/null 2>&1 && docker compose ps -q 2>/dev/null | grep -q .; then
  docker compose down && stopped=1
fi

if [ -n "$stopped" ]; then echo "clipmind stopped."; else echo "clipmind was not running."; fi
