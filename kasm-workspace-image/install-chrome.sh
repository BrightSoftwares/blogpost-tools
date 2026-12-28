#!/usr/bin/env bash
# Google Chrome stable is published for amd64 only. Other arch: install nothing, leave a note, exit 0.
set -euo pipefail
ARCH=$(dpkg --print-architecture)
if [ "$ARCH" != "amd64" ]; then
  echo "chrome: not available on $ARCH" > /etc/kasm-image-note
  echo "install-chrome: skipped on $ARCH"
  exit 0
fi
if command -v google-chrome-stable >/dev/null 2>&1; then
  echo "install-chrome: already present in base"
  exit 0
fi
# The Kasm base ships Chrome with a --no-sandbox wrapper (required inside the container). A fresh apt install would
# not have that wrapper, so refuse instead of publishing a Chrome that cannot start.
echo "install-chrome: base lacks Chrome; add the Kasm --no-sandbox wrapper before installing from the Google repo"
exit 1
