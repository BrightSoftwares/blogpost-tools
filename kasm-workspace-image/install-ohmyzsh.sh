#!/usr/bin/env bash
# Install oh-my-zsh read-only to $1 (default /opt/oh-my-zsh). No .zshrc is written: the user's dotfiles provide it.
set -euo pipefail
DEST="${1:-/opt/oh-my-zsh}"
git clone --depth 1 https://github.com/ohmyzsh/ohmyzsh.git "$DEST"
rm -rf "$DEST/.git"
chmod -R go-w "$DEST"
install -d -m 0755 /etc/zsh
cat > /etc/zsh/zshenv <<EOF
export ZSH=$DEST
export ZSH_CUSTOM="\${ZSH_CUSTOM:-\$HOME/.oh-my-zsh-custom}"
EOF
