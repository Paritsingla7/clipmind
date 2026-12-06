#!/usr/bin/env bash
# Tests a built Linux package end to end: install, start, stop, update, uninstall.
# Usage: packaging/test-linux.sh dist/clipmind-<version>-linux.tar.gz   (the port, 8765 or CLIPMIND_HOST_PORT, must be free)
set -euo pipefail
PKG="$(realpath "$1")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export CLIPMIND_HOME="$WORK/home" XDG_DATA_HOME="$WORK/xdg" CLIPMIND_NO_WINDOW=1
URL="http://127.0.0.1:${CLIPMIND_HOST_PORT:-8765}"

tar -C "$WORK" -xzf "$PKG"
SRC="$(find "$WORK" -maxdepth 1 -name 'clipmind-*-linux' -type d)"
"$SRC/install.sh"
test -f "$XDG_DATA_HOME/applications/clipmind.desktop"

"$CLIPMIND_HOME/start.sh"
curl -sf "$URL/settings" > /dev/null
"$CLIPMIND_HOME/stop.sh"
if curl -sf "$URL/" > /dev/null; then echo "still running after stop.sh"; exit 1; fi

# an update keeps keys and settings
echo "MISTRAL_API_KEY=keep" > "$CLIPMIND_HOME/.env"
echo '{"score": {"threshold": 8}}' > "$CLIPMIND_HOME/data/settings.json"
"$SRC/install.sh" > /dev/null
grep -q keep "$CLIPMIND_HOME/.env" && grep -q 8 "$CLIPMIND_HOME/data/settings.json"

"$CLIPMIND_HOME/uninstall.sh"
test ! -f "$XDG_DATA_HOME/applications/clipmind.desktop"
test -f "$CLIPMIND_HOME/.env"
echo "Linux package OK"
