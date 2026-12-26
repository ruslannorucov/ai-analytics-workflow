#!/usr/bin/env bash
# Make the file that is handed over: the images of one package for one kind of processor, with
# everything of install/. The server that gets it needs Docker, and no internet to install.
#
#   packages/release.sh bank amd64 dist      # a usual server (Intel, AMD)
#   packages/release.sh bank arm64 dist      # a Mac with an Apple chip
#
# Result: dist/analytics-<package>-<version>-<arch>.tar.gz and its checksum (.sha256).
# Build on a machine with that processor (GitHub has both, see install-package.yml).
set -euo pipefail

PACKAGE="${1:?package: bank, bank-trial or commercial}"
ARCH="${2:?processor: amd64 or arm64}"
OUT="${3:?output folder}"
DB_IMAGE=postgres:16.16
cd "$(dirname "$0")/.."
[ -f "packages/$PACKAGE.toml" ] || { echo "[FAIL] no packages/$PACKAGE.toml" >&2; exit 1; }
case "$ARCH" in amd64 | arm64) ;; *) echo "[FAIL] processor: amd64 or arm64" >&2; exit 1 ;; esac

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' backend/app/__init__.py)-$(git rev-parse --short=8 HEAD)"
APP_IMAGE="analytics-$PACKAGE:$VERSION"
NAME="analytics-$PACKAGE"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/$NAME"

# APP_IMAGE_READY: this image exists already, only pack it.
if [ -n "${APP_IMAGE_READY:-}" ]; then
  docker tag "$APP_IMAGE_READY" "$APP_IMAGE"
else
  docker build --platform "linux/$ARCH" --build-arg "PACKAGE=$PACKAGE" --tag "$APP_IMAGE" .
fi
docker pull --quiet --platform "linux/$ARCH" "$DB_IMAGE"
for image in "$APP_IMAGE" "$DB_IMAGE"; do
  found="$(docker image inspect --format '{{.Architecture}}' "$image")"
  [ "$found" = "$ARCH" ] || { echo "[FAIL] $image is for $found, not $ARCH" >&2; exit 1; }
done
docker save "$APP_IMAGE" "$DB_IMAGE" | gzip >"$WORK/$NAME/images.tar.gz"

cp install/analytics.sh install/backup.sh install/compose.yml install/settings.env.example \
  install/connections.env.example install/README.md "$WORK/$NAME/"
cp -r install/data-sources install/certificates install/documents "$WORK/$NAME/"
{
  echo "# What this package is. Written by packages/release.sh; not for editing."
  echo "APP_IMAGE=$APP_IMAGE"
  echo "DB_IMAGE=$DB_IMAGE"
} >"$WORK/$NAME/package.env"

FILE="$NAME-$VERSION-$ARCH.tar.gz"
tar -czf "$OUT/$FILE" -C "$WORK" "$NAME"
(cd "$OUT" && { command -v sha256sum >/dev/null && sha256sum "$FILE" || shasum -a 256 "$FILE"; } >"$FILE.sha256")
echo "[ OK ] $OUT/$FILE ($(du -h "$OUT/$FILE" | cut -f1))"
