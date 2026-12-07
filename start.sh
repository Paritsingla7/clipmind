#!/usr/bin/env bash
# One-click start for Linux and Mac: starts clipmind and opens it in its own window.
# If clipmind is already open it just brings up the window.
# Closing the window stops clipmind completely (the app and every download, recording or render it started),
# when the window is a Chromium-based app window. CLIPMIND_KEEP_RUNNING=1 keeps it running in the background.
#
# How it runs (CLIPMIND_LAUNCH, default auto):
#   native  the app's own Python in .venv (a developer setup); keys come from .env as usual
#   docker  the Docker image (needs nothing but Docker)
#   auto    native when .venv exists, else docker
#
# On Linux it also adds clipmind (with its icon) to your app launcher; CLIPMIND_NO_SHORTCUT=1 skips that.
# ./start.sh --shortcut only (re)writes that launcher entry. CLIPMIND_NO_WINDOW=1 starts it without a window
# (servers, tests); CLIPMIND_NO_NOTIFY=1 skips desktop notifications. Stop: ./stop.sh
# Port: 8765, or the next free one if another app has it (remembered in data/.port). CLIPMIND_HOST_PORT=N
# forces a port.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
ICON="$ROOT/src/clipmind/web/icon.png"
PORT_FILE="$ROOT/data/.port"
PORT="${CLIPMIND_HOST_PORT:-$(cat "$PORT_FILE" 2>/dev/null || echo 8765)}"
URL="http://127.0.0.1:${PORT}"
MODE="${CLIPMIND_LAUNCH:-auto}"
if [ "$MODE" = "auto" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then MODE=native; else MODE=docker; fi
fi

# started from the app launcher there is no terminal, so messages also go to a desktop notification
say() {
  echo "$1"
  if [ -z "${CLIPMIND_NO_NOTIFY:-}" ] && command -v notify-send >/dev/null 2>&1; then notify-send -i "$ICON" "clipmind" "$1" || true; fi
}
fail() { say "$1"; exit 1; }
# clipmind is answering at $URL (not just anything: another app may use the same port)
up() { curl -sf "$URL/api/settings" 2>/dev/null | grep -q '"threshold"'; }
# something is listening on port $1
taken() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# another app has the port: use the next free one and remember it (a port set with CLIPMIND_HOST_PORT is kept)
pick_port() {
  up && return 0
  taken "$PORT" || return 0
  [ -n "${CLIPMIND_HOST_PORT:-}" ] && fail "Port $PORT is used by another app. Choose another: CLIPMIND_HOST_PORT=8766 ./start.sh"
  local p
  for p in $(seq 8765 8799); do
    PORT=$p URL="http://127.0.0.1:$p"
    up && { echo "$p" > "$PORT_FILE"; return 0; }   # clipmind already runs there
    if ! taken "$p"; then
      mkdir -p "$ROOT/data"; echo "$p" > "$PORT_FILE"
      say "Another app uses clipmind's usual port, so clipmind uses port $p."
      return 0
    fi
  done
  fail "No free port between 8765 and 8799. Close another app, or choose one: CLIPMIND_HOST_PORT=N ./start.sh"
}

wait_up() {
  for _ in $(seq "$1"); do up && return 0; sleep 1; done
  return 1
}

install_shortcut() {
  [ "$(uname)" = "Darwin" ] && return 0
  [ -n "${CLIPMIND_NO_SHORTCUT:-}" ] && return 0
  local apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  local entry="$apps/clipmind.desktop"
  # an entry for another clipmind copy (e.g. the installed app vs. a source checkout) is left alone,
  # unless forced (--shortcut, used by install.sh)
  if [ -f "$entry" ] && [ "${1:-}" != force ] && ! grep -qF "Exec=\"$ROOT/start.sh\"" "$entry"; then
    return 0
  fi
  mkdir -p "$apps"
  # rewritten on every start, so the entry follows the folder if it moves
  cat > "$entry" <<DESKTOP
[Desktop Entry]
Type=Application
Name=clipmind
Comment=Clip, score and shortlist moments from YouTube streams
Exec="$ROOT/start.sh"
Icon=$ICON
Terminal=false
Categories=AudioVideo;Video;
DESKTOP
}

# the app window uses its own browser profile, so it is its own process: when that process ends,
# the window was closed. (A normal browser window can't be watched that way.)
PROFILE="$ROOT/data/.window"

window_open() { pgrep -f -- "--user-data-dir=$PROFILE" >/dev/null 2>&1; }

find_browser() {
  for b in chromium chromium-browser google-chrome google-chrome-stable brave brave-browser microsoft-edge; do
    if command -v "$b" >/dev/null 2>&1; then echo "$b"; return 0; fi
  done
  return 1
}

open_window() {
  local b
  if [ -n "${CLIPMIND_NO_WINDOW:-}" ]; then return 0; fi
  if ! b="$(find_browser)"; then
    # no Chromium-based browser: a normal tab, and clipmind keeps running until ./stop.sh
    if [ "$(uname)" = "Darwin" ]; then open "$URL"
    elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true
    else echo "Open $URL in your browser."
    fi
    return 0
  fi
  local args=(--app="$URL" --user-data-dir="$PROFILE" --no-first-run --no-default-browser-check)
  if window_open || [ -n "${CLIPMIND_KEEP_RUNNING:-}" ]; then
    # already open (this just shows it), or asked to keep running: nothing to watch
    nohup "$b" "${args[@]}" >/dev/null 2>&1 &
    return 0
  fi
  echo "clipmind is open. Closing its window stops it."
  "$b" "${args[@]}" >/dev/null 2>&1 || true
  # the window is closed: stop everything (unless an update closed it: it starts clipmind again itself)
  [ -f "$ROOT/data/.updating" ] || "$ROOT/stop.sh"
}

start_native() {
  mkdir -p "$ROOT/data"
  say "Starting clipmind..."
  # its own session, so it keeps running after this script (and the launcher) exits
  CLIPMIND_PORT="$PORT" setsid nohup "$ROOT/.venv/bin/python" -m clipmind serve \
    >"$ROOT/data/serve.log" 2>&1 </dev/null &
  echo $! >"$ROOT/data/clipmind.pid"
  wait_up 60 || fail "clipmind did not start. See data/serve.log."
}

start_docker() {
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed. Install Docker Desktop (https://www.docker.com/products/docker-desktop/), or on Linux Docker Engine with the compose plugin, then start clipmind again."
  if ! docker info >/dev/null 2>&1; then
    if [ "$(uname)" = "Darwin" ]; then
      say "Starting Docker Desktop..."
      open -a Docker || true
    else
      fail "Docker is installed but not running. Start it (e.g. sudo systemctl start docker), then start clipmind again."
    fi
    for _ in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
    docker info >/dev/null 2>&1 || fail "Docker did not start in 2 minutes. Start Docker Desktop, then start clipmind again."
  fi
  # files the app writes into ./data belong to you, not root
  export CLIPMIND_UID="${CLIPMIND_UID:-$(id -u)}" CLIPMIND_GID="${CLIPMIND_GID:-$(id -g)}"
  say "Starting clipmind (the first time takes a few minutes)..."
  export CLIPMIND_HOST_PORT="$PORT"
  docker compose up -d --build || fail "Starting failed. Run ./start.sh in a terminal to see why."
  wait_up 120 || fail "The app did not answer at $URL. Logs: docker compose logs -f"
}

main() {
  if [ "${1:-}" = "--shortcut" ]; then
    install_shortcut force
    return 0
  fi
  case "$MODE" in
    native|docker) ;;
    *) fail "CLIPMIND_LAUNCH must be auto, native or docker (got '$MODE')." ;;
  esac
  pick_port
  if ! up; then
    "start_$MODE"
  fi
  install_shortcut
  echo "clipmind is running at $URL ($MODE)"
  # first run without keys: point the way (the page shows key status as "mistral":true/false)
  if curl -sf "$URL/api/settings" | grep -q '"llm":false\|"assemblyai":false'; then
    say "Add your API keys: Settings -> Speech & AI (free Mistral, or another AI provider, and AssemblyAI keys)."
  fi
  open_window
}

# all of it in one function called from one line: an update may replace this file while it waits for the
# window, and bash reads a script as it goes; this way nothing more is read from the file
main "$@"; exit $?
