# Public image: tools only. NO dotfiles, NO secrets, NO COPY of anything outside this folder.
ARG BASE_IMAGE=kasmweb/ubuntu-noble-desktop
ARG BASE_TAG=1.18.0
# Digest of kasmweb/ubuntu-noble-desktop:1.18.0 (manifest list), resolved read-only from Docker Hub 2026-12-26.
# With tag@digest the digest wins (the tag is informational). Update BASE_TAG and BASE_DIGEST together by hand;
# the base-drift job in kasm-workspace-image.yml prints when the tag has moved.
ARG BASE_DIGEST=sha256:7cfcb25c6418426a35bd663a7545e3cdc55f3e1ff942663ba8c1b4970995fd8a
FROM ${BASE_IMAGE}:${BASE_TAG}@${BASE_DIGEST}
USER root
ENV HOME=/home/kasm-default-profile STARTUPDIR=/dockerstartup DEBIAN_FRONTEND=noninteractive
WORKDIR $HOME
# 1) pull fixed security updates of the pinned base (Trivy gate), then packages (apt only; no snap, no flatpak, no GNOME: Kasm desktop is XFCE)
RUN apt-get update && apt-get -y upgrade && apt-get install -y --no-install-recommends \
      zsh git tmux vim curl wget ca-certificates gnupg net-tools htop jq unzip fontconfig \
      locales tzdata python3 python3-venv \
 && sed -i 's/^# *fr_FR.UTF-8/fr_FR.UTF-8/' /etc/locale.gen && locale-gen \
 && rm -rf /var/lib/apt/lists/*
# 2) Google Chrome stable (arch-aware), gh CLI, oh-my-zsh
COPY install-chrome.sh install-gh.sh install-ohmyzsh.sh /tmp/inst/
RUN bash /tmp/inst/install-chrome.sh && bash /tmp/inst/install-gh.sh && bash /tmp/inst/install-ohmyzsh.sh /opt/oh-my-zsh \
 && rm -rf /tmp/inst
# 3) Chrome managed policy (no secrets): disables default-browser nag, sets fr-FR, keeps profile; no automation flags
# Smoke test (amd64 only): Kasm's Chrome wrapper keeps --no-sandbox after apt upgrade
RUN if [ "$(dpkg --print-architecture)" = amd64 ]; then google-chrome-stable --version && grep -q -- --no-sandbox /usr/bin/google-chrome; fi
COPY chrome-policy.json /etc/opt/chrome/policies/managed/10-kasm.json
# 4) session-start hook: links the allowlisted dotfiles from /opt/dotfiles (ro bind, mounted at runtime) into $HOME if absent
COPY dotfiles-link.sh /usr/local/bin/dotfiles-link
COPY custom_startup.sh $STARTUPDIR/custom_startup.sh
RUN chmod 0755 /usr/local/bin/dotfiles-link $STARTUPDIR/custom_startup.sh \
 && getent passwd kasm-user >/dev/null && usermod -s /usr/bin/zsh kasm-user \
 && test "$(getent passwd kasm-user | cut -d: -f7)" = /usr/bin/zsh
RUN chown 1000:0 $HOME && $STARTUPDIR/set_user_permission.sh $HOME
ENV HOME=/home/kasm-user
WORKDIR $HOME
RUN mkdir -p $HOME && chown -R 1000:0 $HOME
LABEL org.opencontainers.image.source="https://github.com/BrightSoftwares/blogpost-tools" \
      org.opencontainers.image.description="Kasm Ubuntu desktop, generic tools; dotfiles are mounted at runtime"
USER 1000
