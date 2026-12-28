# kasm-workspace-image

Public, generic Kasm Ubuntu desktop image (`<DOCKER_USERNAME>/kasm-ubuntu-dotfiles` on Docker Hub): browser, gh CLI, zsh, tmux.
No dotfiles and no secrets in the image: dotfiles are bind-mounted read-only at `/opt/dotfiles` at runtime by the Kasm role of
`sweethome33/infra-automation` and linked into `$HOME` by `dotfiles-link`.

| Item | Where |
|---|---|
| Build, guard, publish | `.github/workflows/kasm-workspace-image.yml` (uses `build_and_publish_docker.yml` and the repo secrets `DOCKER_USERNAME`, `DOCKER_PASSWORD`) |
| Pre-push guard | `image_guard.py context` (forbidden files, COPY outside this folder, secret-like ARG/ENV), `layers` (layer scan) + Trivy CRITICAL |
| Tests | `python3 -m pytest kasm-workspace-image/tests -q` |
| Base image | pinned by digest (`BASE_DIGEST` in the Dockerfile); change `BASE_TAG` and `BASE_DIGEST` together |
| Consumer | infra-automation `kasm-image-digest.yml` opens a PR that pins the new digest for the Josue host |

Pull requests run tests and the guard; only `main`, manual dispatch and the weekly schedule publish.
`image_guard.py` also lives in infra-automation (`scripts/kasm/`), where its `files` subcommand scans the dotfiles; keep the two copies in sync when the guard rules change.
