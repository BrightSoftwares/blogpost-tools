# jekyll-site-hardening

`harden_jekyll_site.py REPO [--apply]` adds exact private file names to `exclude:` of `_config.yml`, moves internal
markdown docs (no front matter) to `docs/` and excludes `docs`, and lists anything suspicious for a human.
Pair it with the `jekyll-leak-guard` action (fails the build if a private file reaches `_site/`).

## Uniform layout rule for every Jekyll site
- Public: pages, `_posts`, `assets/`, `robots.txt`, `CNAME`, feeds, `manifest.json`.
- Never at the root: CSV, logs, scripts, keys, `.gpg`, exports, internal docs. Put docs in `docs/`, scripts in `scripts/`,
  data and reports in `data/`; all three are in `exclude:`.
- A file that must be public but looks private: list its path in `.leak-guard-allow`.
