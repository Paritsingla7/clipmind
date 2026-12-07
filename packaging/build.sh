#!/usr/bin/env bash
# Builds the release packages into dist/ from the committed tree (HEAD):
#   clipmind-<version>-linux.tar.gz    the app + install.sh (runs without Docker)
#   clipmind-<version>-windows.zip     start.bat + a compose file that pulls the published Docker image
# Usage: packaging/build.sh [version]   (default: the version in pyproject.toml)
#   CLIPMIND_IMAGE   image the Windows package runs (default ghcr.io/paritsingla7/clipmind)
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:-$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)}"
IMAGE="${CLIPMIND_IMAGE:-ghcr.io/paritsingla7/clipmind}"
OUT="$PWD/dist"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
rm -rf "$OUT" && mkdir -p "$OUT"

# the committed files, with the line endings .gitattributes asks for (.bat/.ps1 CRLF, .sh LF)
TREE="$WORK/tree"
mkdir -p "$TREE"
git archive --format=tar HEAD | tar -C "$TREE" -xf -

# ---- Linux
L="$WORK/clipmind-$VERSION-linux"
mkdir -p "$L/data"
cp -r "$TREE/src" "$TREE/docs" "$TREE/pyproject.toml" "$TREE/README.md" "$TREE/LICENSE" "$TREE/.env.example" \
      "$TREE/start.sh" "$TREE/stop.sh" "$L/"
cp "$TREE/packaging/linux/install.sh" "$TREE/packaging/linux/uninstall.sh" "$TREE/packaging/linux/update.sh" "$L/"
cp "$TREE/data/.gitkeep" "$L/data/"
tar -C "$WORK" -czf "$OUT/clipmind-$VERSION-linux.tar.gz" "clipmind-$VERSION-linux"

# ---- Windows
W="$WORK/clipmind-$VERSION-windows"
mkdir -p "$W/launcher" "$W/data"
cp "$TREE/start.bat" "$TREE/stop.bat" "$TREE/packaging/windows/README.txt" "$TREE/LICENSE" "$W/"
cp "$TREE/launcher/make-shortcut.ps1" "$TREE/launcher/window.ps1" "$TREE/launcher/port.ps1" "$TREE/launcher/update.ps1" "$TREE/launcher/clipmind.ico" "$W/launcher/"
cp "$TREE/data/.gitkeep" "$W/data/"
# the compose file runs the published image instead of building from source, and only while the app is
# open (no restart after a reboot: the app window starts and stops it)
sed -e '/^ *build: \.$/d' -e "s|^\( *image:\).*|\1 $IMAGE:$VERSION|" \
    -e 's|^\( *restart:\).*|\1 "no"|' \
    -e 's|^\( *\)CLIPMIND_DATA_DIR: /data$|&\n\1CLIPMIND_PACKAGE: windows   # the app may ask the launcher to update it|' \
    "$TREE/docker-compose.yml" > "$W/docker-compose.yml"
grep -q "CLIPMIND_PACKAGE: windows" "$W/docker-compose.yml" || { echo "compose package marker failed"; exit 1; }
grep -q "image: $IMAGE:$VERSION" "$W/docker-compose.yml" || { echo "compose image rewrite failed"; exit 1; }
(cd "$WORK" && zip -qr "$OUT/clipmind-$VERSION-windows.zip" "clipmind-$VERSION-windows")

ls -l "$OUT"
