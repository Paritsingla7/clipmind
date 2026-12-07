#!/usr/bin/env bash
# Tests a built Linux package end to end: install, start, stop, update, uninstall.
# Usage: packaging/test-linux.sh dist/clipmind-<version>-linux.tar.gz   (the port, 8765 or CLIPMIND_HOST_PORT, must be free)
set -euo pipefail
PKG="$(realpath "$1")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export CLIPMIND_HOME="$WORK/home" XDG_DATA_HOME="$WORK/xdg" CLIPMIND_NO_WINDOW=1 CLIPMIND_NO_NOTIFY=1  # quiet: no desktop pop-ups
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

# one-click update from the app: a fake "GitHub" offers a newer package; the app updates itself and keeps your
# keys; then a broken release must roll back to the version before it
REL="$WORK/release"; mkdir -p "$REL"
UP=8798
make_release() {  # version [break]: the same package under another version number (broken: the app can't start)
  local v="$1" d="$WORK/mk/clipmind-$1-linux"
  rm -rf "$WORK/mk"; mkdir -p "$WORK/mk"; cp -a "$SRC" "$d"
  sed -i "s/^version = .*/version = \"$v\"/" "$d/pyproject.toml"
  [ "${2:-}" = break ] && echo 'raise SystemExit("broken on purpose")' >> "$d/src/clipmind/app.py"
  tar -C "$WORK/mk" -czf "$REL/clipmind-$v-linux.tar.gz" "clipmind-$v-linux"
  local sum; sum="$(sha256sum "$REL/clipmind-$v-linux.tar.gz" | cut -d' ' -f1)"
  printf '{"tag_name": "v%s", "html_url": "http://example.invalid/v%s", "assets": [{"name": "clipmind-%s-linux.tar.gz", "browser_download_url": "http://127.0.0.1:%s/clipmind-%s-linux.tar.gz", "digest": "sha256:%s"}]}' \
    "$v" "$v" "$v" "$UP" "$v" "$sum" > "$REL/latest.json"
}
version_now() { curl -sf "$URL/api/update" | python3 -c 'import json,sys; print(json.load(sys.stdin)["current"])' 2>/dev/null || true; }
update_to() {  # version: press "Update now", then wait for that version to answer
  curl -sf -X POST "$URL/api/update/install" > /dev/null
  local r="$CLIPMIND_HOME/data/.update/result.json"
  # the new version answers first; the updater writes its result right after
  for _ in $(seq 150); do [ "$(version_now)" = "$1" ] && [ -f "$r" ] && return 0; sleep 2; done
  echo "never came back as $1"; cat "$CLIPMIND_HOME/data/.update/update.log"; return 1
}
(cd "$REL" && exec python3 -m http.server "$UP" --bind 127.0.0.1 >/dev/null 2>&1) & FAKE=$!
export CLIPMIND_UPDATE_API="http://127.0.0.1:$UP/latest.json"
make_release 99.0.0
"$CLIPMIND_HOME/start.sh"
curl -sf -X POST "$URL/api/update/check" | grep -q '"can_install": *true'
update_to 99.0.0
grep -q '"ok": true' "$CLIPMIND_HOME/data/.update/result.json"
grep -q keep "$CLIPMIND_HOME/.env" && grep -q 8 "$CLIPMIND_HOME/data/settings.json"
make_release 99.0.1 break
curl -sf -X POST "$URL/api/update/check" > /dev/null
curl -sf -X POST "$URL/api/update/install" > /dev/null
for _ in $(seq 150); do grep -q '"ok": false' "$CLIPMIND_HOME/data/.update/result.json" 2>/dev/null && break; sleep 2; done
for _ in $(seq 60); do [ "$(version_now)" = 99.0.0 ] && break; sleep 2; done
[ "$(version_now)" = 99.0.0 ] || { echo "no rollback"; cat "$CLIPMIND_HOME/data/.update/update.log"; exit 1; }
"$CLIPMIND_HOME/stop.sh" > /dev/null
kill "$FAKE"
unset CLIPMIND_UPDATE_API

"$CLIPMIND_HOME/uninstall.sh"
test ! -f "$XDG_DATA_HOME/applications/clipmind.desktop"
test -f "$CLIPMIND_HOME/.env"
echo "Linux package OK"
