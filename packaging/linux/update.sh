#!/usr/bin/env bash
# Updates this installed clipmind to another release and starts it again. The app's "Update now" runs it
# (updates.py); it also works by hand: ./update.sh VERSION PACKAGE_URL [SHA256]
# Your clips, settings and keys are kept. If the new version doesn't start, the old one is put back.
# What happened is written to data/.update/result.json (the app shows it) and data/.update/update.log.
set -euo pipefail
# the install it updates (the app runs a copy of this script from data/.update, as the install replaces this file)
ROOT="${CLIPMIND_ROOT:-$(cd "$(dirname "$0")" && pwd)}"
VERSION="$1" URL="$2" SUM="${3:-}"
WORK="$ROOT/data/.update"
mkdir -p "$WORK"
ICON="$ROOT/src/clipmind/web/icon.png"
say() { echo "$1"; [ -z "${CLIPMIND_NO_NOTIFY:-}" ] && command -v notify-send >/dev/null 2>&1 && notify-send -i "$ICON" "clipmind" "$1" || true; }
result() { printf '{"ok": %s, "version": "%s", "detail": "%s", "at": %s}\n' "$1" "$VERSION" "$2" "$(date +%s)" \
             > "$WORK/result.json"; }
echo "---- $(date) updating to $VERSION from $URL"
T="$(mktemp -d)"
trap 'rm -rf "$T"; rm -f "$ROOT/data/.updating"' EXIT

fail() { say "The update to clipmind $VERSION failed: $1"; result false "$1"; exit 1; }
curl -fsSL --retry 2 "$URL" -o "$T/pkg.tar.gz" || fail "the download failed"
if [ -n "$SUM" ]; then
  echo "$SUM  $T/pkg.tar.gz" | sha256sum -c --status - || fail "the download is damaged (checksum mismatch)"
fi
tar -C "$T" -xzf "$T/pkg.tar.gz" || fail "the package could not be unpacked"
NEW="$(find "$T" -maxdepth 1 -name 'clipmind-*-linux' -type d | head -1)"
[ -n "$NEW" ] && [ -x "$NEW/install.sh" ] || fail "the package has no installer"

say "Updating clipmind to $VERSION..."
# the program files as they are now, to go back to if the new version won't start
tar -C "$ROOT" --exclude=./data --exclude=./.env --exclude=./.venv -czf "$WORK/previous.tar.gz" .
# while this runs, the launcher of the old version must not stop clipmind when its window closes
touch "$ROOT/data/.updating"

started() { CLIPMIND_NO_WINDOW=1 CLIPMIND_NO_SHORTCUT=1 "$ROOT/start.sh"; }
if CLIPMIND_HOME="$ROOT" "$NEW/install.sh" && started; then
  result true ""
  say "clipmind is updated to $VERSION."
else
  echo "---- the new version did not start: putting the old one back"
  "$ROOT/stop.sh" || true
  rm -rf "$ROOT/src" "$ROOT/launcher" "$ROOT/docs"
  tar -C "$ROOT" -xzf "$WORK/previous.tar.gz"
  CLIPMIND_HOME="$ROOT" "$ROOT/install.sh" || true   # back to the old version's Python packages
  started || true
  result false "the new version did not start; see data/.update/update.log"
  say "The update to $VERSION didn't work, so clipmind is back on the old version."
fi
rm -f "$ROOT/data/.updating"
# open the window again (it waits there until you close it, like a normal start)
setsid "$ROOT/start.sh" >/dev/null 2>&1 < /dev/null &
