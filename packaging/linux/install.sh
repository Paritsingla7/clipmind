#!/usr/bin/env bash
# Installs clipmind for this user (no Docker, no sudo) and adds it to the app launcher.
# Run it again from a newer download to update: your clips, settings and keys are kept.
#   CLIPMIND_HOME   where to install (default ~/.local/share/clipmind)
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${CLIPMIND_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/clipmind}"

need() { echo "clipmind needs $1."; echo "  Arch: sudo pacman -S $2   Ubuntu/Debian: sudo apt install $3   Fedora: sudo dnf install $4"; exit 1; }

# Python 3.11 to 3.14
PY=""
for c in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 14)))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || need "Python 3.11 to 3.14" python python3 python3
"$PY" -c 'import venv, ensurepip' 2>/dev/null || need "Python's venv module" python python3-venv python3
command -v ffmpeg >/dev/null 2>&1 || need ffmpeg ffmpeg ffmpeg ffmpeg
command -v node >/dev/null 2>&1 || need "Node.js (YouTube downloads use it)" nodejs nodejs nodejs
command -v curl >/dev/null 2>&1 || need curl curl curl curl

echo "Installing clipmind to $DEST"
mkdir -p "$DEST"
if [ -x "$DEST/stop.sh" ]; then "$DEST/stop.sh" >/dev/null 2>&1 || true; fi

if [ "$SRC" != "$DEST" ]; then
  # replace the program files; keep data/ (clips, database, settings), .env (keys) and the Python environment
  rm -rf "$DEST/src" "$DEST/launcher" "$DEST/docs"
  tar -C "$SRC" --exclude=./data --exclude=./.env --exclude=./.venv -cf - . | tar -C "$DEST" -xf -
fi
mkdir -p "$DEST/data"
echo "linux" > "$DEST/.installed"   # this copy came from the Linux package: it may update itself (updates.py)

# the Python environment, rebuilt when the Python version changed
want="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
have="$("$DEST/.venv/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
if [ "$want" != "$have" ]; then
  rm -rf "$DEST/.venv"
  "$PY" -m venv "$DEST/.venv"
fi
echo "Installing Python packages (the first time takes a few minutes)..."
"$DEST/.venv/bin/python" -m pip install -q --upgrade pip
"$DEST/.venv/bin/python" -m pip install -q -e "$DEST"

"$DEST/start.sh" --shortcut
command -v update-desktop-database >/dev/null 2>&1 && \
  update-desktop-database "${XDG_DATA_HOME:-$HOME/.local/share}/applications" >/dev/null 2>&1 || true

echo
echo "clipmind is installed. Open it from your app launcher (search \"clipmind\"), or run: $DEST/start.sh"
echo "First time: Settings -> Speech & AI, paste your free Mistral and AssemblyAI keys."
echo "Uninstall: $DEST/uninstall.sh"
