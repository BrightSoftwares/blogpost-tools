#!/usr/bin/env bash
# Link allowlisted dotfiles from the read-only runtime mount /opt/dotfiles into $HOME.
# Never copied into the image. Never overwrites a user file.
# Usage: dotfiles-link [--if-absent|--refresh]
set -uo pipefail
MODE="${1:---if-absent}"
SRC="${DOTFILES_DIR:-/opt/dotfiles}"
DST="${HOME:?}"
MANIFEST="$SRC/MANIFEST"
if [ ! -r "$MANIFEST" ]; then
  echo "missing: $MANIFEST (dotfiles not mounted)"
  exit 0
fi
while IFS= read -r rel || [ -n "$rel" ]; do
  case "$rel" in ''|'#'*) continue ;; /*|*..*) echo "skipped: $rel"; continue ;; esac
  src="$SRC/$rel"; dst="$DST/$rel"
  # the parent directory must resolve inside $HOME (no symlinked parent escaping the profile)
  parent=$(realpath -m "$(dirname "$dst")")
  case "$parent" in "$(realpath -m "$DST")"|"$(realpath -m "$DST")"/*) ;; *) echo "skipped: $rel"; continue ;; esac
  if [ ! -e "$src" ]; then echo "missing: $rel"; continue; fi
  if [ -L "$dst" ]; then
    tgt=$(readlink "$dst")
    if [ "$MODE" = "--refresh" ] && case "$tgt" in "$SRC"/*) true ;; *) false ;; esac; then
      ln -sfn "$src" "$dst"; echo "linked: $rel"
    else
      echo "kept: $rel"
    fi
  elif [ -e "$dst" ]; then
    echo "kept: $rel"
  else
    mkdir -p "$(dirname "$dst")" && ln -s "$src" "$dst" && echo "linked: $rel"
  fi
done < "$MANIFEST"
