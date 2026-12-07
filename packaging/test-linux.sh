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

# another app on clipmind's usual port: it moves to a free port, remembers it, and stop.sh finds it
# (the clipmind stopped above may still be letting go of its port: give it time first)
taken() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
for _ in $(seq 20); do taken 8765 || break; sleep 0.5; done   # still taken after 10 s: another app has it
DUMMY=""
if ! taken 8765; then
  python3 -m http.server 8765 --bind 127.0.0.1 >/dev/null 2>&1 & DUMMY=$!
  for _ in $(seq 20); do taken 8765 && break; sleep 0.5; done
fi
taken 8765
( unset CLIPMIND_HOST_PORT; "$CLIPMIND_HOME/start.sh" )
P="$(cat "$CLIPMIND_HOME/data/.port")"
test "$P" != 8765
curl -sf "http://127.0.0.1:$P/api/settings" | grep -q '"threshold"'
( unset CLIPMIND_HOST_PORT; "$CLIPMIND_HOME/stop.sh" )
if curl -sf "http://127.0.0.1:$P/" > /dev/null; then echo "still running on $P after stop.sh"; exit 1; fi
# a port chosen on purpose is never swapped: a clear failure instead
if CLIPMIND_HOST_PORT=8765 "$CLIPMIND_HOME/start.sh"; then echo "started on a port another app uses"; exit 1; fi
[ -n "$DUMMY" ] && kill "$DUMMY"
rm -f "$CLIPMIND_HOME/data/.port"

# an update keeps keys and settings
echo "MISTRAL_API_KEY=keep" > "$CLIPMIND_HOME/.env"
echo '{"score": {"threshold": 8}}' > "$CLIPMIND_HOME/data/settings.json"
"$SRC/install.sh" > /dev/null
grep -q keep "$CLIPMIND_HOME/.env" && grep -q 8 "$CLIPMIND_HOME/data/settings.json"

"$CLIPMIND_HOME/uninstall.sh"
test ! -f "$XDG_DATA_HOME/applications/clipmind.desktop"
test -f "$CLIPMIND_HOME/.env"
echo "Linux package OK"
