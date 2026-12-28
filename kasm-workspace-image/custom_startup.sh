#!/usr/bin/env bash
# Kasm session-start hook. Never blocks the desktop.
mkdir -p "$HOME/.cache"
/usr/local/bin/dotfiles-link --if-absent >> "$HOME/.cache/dotfiles-link.log" 2>&1 || true
# Kasm vnc_startup tracks this script's PID: it must stay alive, otherwise the service is reported 'Unknown Service' and DLP fails secure.
exec sleep infinity
