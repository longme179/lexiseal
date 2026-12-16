#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$ROOT_DIR/dist"

rm -rf "$DIST_DIR"
mkdir -p "$DIST_DIR"

cd "$ROOT_DIR"

LDFLAGS="-s -w"

build_target() {
  local goos="$1"
  local goarch="$2"
  local ext="$3"
  local out="$DIST_DIR/lexiseal-${goos}-${goarch}${ext}"
  echo "Building $out..."
  CGO_ENABLED=0 GOOS="$goos" GOARCH="$goarch" go build -trimpath -ldflags="$LDFLAGS" -o "$out" .
}

build_target linux amd64 ""
build_target linux arm64 ""
build_target darwin amd64 ""
build_target darwin arm64 ""
build_target windows amd64 ".exe"
build_target windows arm64 ".exe"

python3 "$ROOT_DIR/scripts/make_macos_universal.py" \
  "$DIST_DIR/lexiseal-darwin-amd64" \
  "$DIST_DIR/lexiseal-darwin-arm64" \
  "$DIST_DIR/lexiseal-darwin-universal"

if command -v sha256sum >/dev/null 2>&1; then
  (cd "$DIST_DIR" && sha256sum lexiseal-* > SHA256SUMS.txt)
else
  (cd "$DIST_DIR" && shasum -a 256 lexiseal-* > SHA256SUMS.txt)
fi
echo "Release build complete:"
ls -lh "$DIST_DIR"
