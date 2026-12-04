#!/usr/bin/env bash
# Removes clipmind and its launcher entry. Your clips, settings and keys are kept unless you pass --purge.
set -euo pipefail
DEST="$(cd "$(dirname "$0")" && pwd)"
[ -f "$DEST/pyproject.toml" ] && [ -d "$DEST/src/clipmind" ] || { echo "This does not look like a clipmind install: $DEST"; exit 1; }

"$DEST/stop.sh" >/dev/null 2>&1 || true
entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/clipmind.desktop"
if [ -f "$entry" ] && grep -qF "Exec=\"$DEST/start.sh\"" "$entry"; then rm -f "$entry"; fi

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$DEST"
  echo "clipmind and all its data are removed."
else
  find "$DEST" -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} +
  echo "clipmind is removed. Your clips, settings and keys are still in $DEST (data/ and .env)."
  echo "Delete them too: rm -rf \"$DEST\""
fi
