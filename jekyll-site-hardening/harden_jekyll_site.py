#!/usr/bin/env python3
"""Harden a Jekyll site repo against accidental publication of private files.

Why: Jekyll publishes every file that is not hidden (leading . or _) and not listed in `exclude:`.
Root-level CSV/log/script/key files, internal docs and data exports end up public (2026-12 incident).

What it does (dry-run by default, pass --apply to write):
  1. Lists root files that must not be public (by extension or name) and adds each EXACT name to `exclude:`
     (exact names, never `*.csv`: `_data/*.csv` must keep working).
  2. Moves root markdown files WITHOUT front matter (internal docs) to docs/ when no other file refers to
     them by name, then excludes `docs`.
  3. Excludes known private directories (migration, scripts, tests, build, ...) when they exist.
  4. Makes sure .gitignore ignores secrets (*.secret.json, .env*).
  5. Prints files with a private-looking extension found deeper in the tree, for a human decision.
Never deletes anything. Usage: harden_jekyll_site.py REPO_DIR [--apply]
"""
import argparse, os, re, subprocess, sys

DENY_EXT = {'.csv', '.tsv', '.log', '.sh', '.py', '.gpg', '.pem', '.key', '.sql', '.bkp', '.env'}
DENY_NAMES = {'Makefile', 'Dockerfile', 'Pipfile', 'Pipfile.lock', 'package.json', 'package-lock.json', 'playwright.config.js',
              'README.md', 'SHOP.md', 'generated.txt', '.actrc', 'netlify.toml', 'Colors.md'}
KEEP_JSON = {'manifest.json', 'search.json', 'feed.json', 'composer.json', 'products.json_public'}
DENY_DIRS = ['migration', 'migrated_cloudinary_data', 'exported_woocommerce_data', 'commerce_layer_import', 'build', 'tests', 'test',
             'bin', 'scripts', 'blog-management', 'netlify', '.obsidian']
BASE_EXCLUDE = ['.sass-cache/', '.jekyll-cache/', 'gemfiles/', 'Gemfile', 'Gemfile.lock', 'node_modules/', 'vendor/']
KEEP_MD = {'CLAUDE.md', 'LICENSE', 'LICENSE.txt', 'LICENSE.md', 'CNAME'}


def has_front_matter(path):
    try:
        with open(path, encoding='utf-8-sig', errors='ignore') as f:
            return f.readline().strip() == '---'
    except OSError:
        return True


def referenced_elsewhere(repo, name, siblings):
    """Files (workflow, script, page) that mention this name, ignoring docs moving together and build copies."""
    out = subprocess.run(['git', '-C', repo, 'grep', '-l', '-F', '--', name], capture_output=True, text=True).stdout.split('\n')
    return [f for f in out if f and f != name and f not in siblings and not f.startswith(('docs/', 'build/'))]


def read_exclude(text):
    """Return (style, items, span). style: block | inline | none."""
    m = re.search(r'^exclude:[ \t]*\[(.*?)\][ \t]*(?:#.*)?$', text, re.M | re.S)
    if m:
        items = [x.strip().strip('"\'') for x in m.group(1).split(',') if x.strip()]
        return 'inline', items, m.span()
    m = re.search(r'^exclude:[ \t]*\n((?:[ \t]*-[ \t].*\n?|[ \t]*#.*\n?|[ \t]*\n)*)', text, re.M)
    if m:
        items = [re.sub(r'^[ \t]*-[ \t]+', '', l).split(' #')[0].strip().strip('"\'') for l in m.group(1).splitlines() if re.match(r'[ \t]*-[ \t]', l)]
        return 'block', items, m.span()
    if re.search(r'^[ \t]*exclude[ \t]*:', text, re.M) and not re.search(r'^[ \t]*#[ \t]*exclude', text, re.M | re.I) or re.search(r'^[ \t]+exclude[ \t]*:', text, re.M):
        sys.exit('ABORT: an exclude: key exists in a form this script cannot parse (indented or unusual). Edit by hand, nothing was changed.')
    return 'none', [], None


def write_exclude(text, style, span, items):
    block = 'exclude:\n' + ''.join(f'  - "{i}"\n' for i in items)
    if style == 'none':
        return text.rstrip('\n') + '\n\n# Files and folders that must NEVER be published (see blogpost-tools/jekyll-site-hardening)\n' + block
    return text[:span[0]] + block + text[span[1]:] if style == 'block' else text[:span[0]] + block.rstrip('\n') + text[span[1]:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('repo')
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    cfg_path = os.path.join(repo, '_config.yml')
    if not os.path.isfile(cfg_path):
        sys.exit('no _config.yml: not a Jekyll root')
    cfg = open(cfg_path, encoding='utf-8').read()
    style, existing, span = read_exclude(cfg)
    add, moves, manual = [], [], []
    md_candidates = {n for n in os.listdir(repo) if n.endswith('.md') and n not in KEEP_MD and n not in DENY_NAMES
                     and os.path.isfile(os.path.join(repo, n)) and not has_front_matter(os.path.join(repo, n))}
    for n in sorted(os.listdir(repo)):
        p = os.path.join(repo, n)
        if n == '.git' or os.path.isdir(p):
            continue
        ext = os.path.splitext(n)[1].lower()
        if n.startswith('.') and n not in {'.actrc'} and ext not in DENY_EXT:
            continue  # Jekyll already ignores dotfiles
        if n.endswith('.secret.json') or ext in DENY_EXT or n in DENY_NAMES or n.startswith('.env'):
            add.append(n)
        elif ext == '.json' and n not in KEEP_JSON:
            if re.search(r'secret|credential|analysis|export|products|orders|customers|package', n, re.I):
                add.append(n)
            else:
                manual.append(f'root json kept public, check: {n}')
        elif ext == '.md' and n not in KEEP_MD and not has_front_matter(p):
            refs = referenced_elsewhere(repo, n, md_candidates)
            if refs:
                add.append(n)
                manual.append(f'{n} not moved (referenced by {refs[:3]}), excluded in place')
            else:
                moves.append(n)
    for d in DENY_DIRS:
        if os.path.isdir(os.path.join(repo, d)):
            add.append(d + '/')
    final = list(existing)
    for it in BASE_EXCLUDE + add + (['docs/'] if moves or os.path.isdir(os.path.join(repo, 'docs')) else []):
        if it not in final and it.rstrip('/') not in final:
            final.append(it)
    print(f'[{os.path.basename(repo)}] exclude style={style}; +{len(final) - len(existing)} entries; move to docs/: {moves}')
    for m in manual:
        print('  MANUAL:', m)
    # deeper private-looking files
    deep = subprocess.run(['git', '-C', repo, 'ls-files'], capture_output=True, text=True).stdout.split('\n')
    for f in deep:
        top = f.split('/')[0]
        hidden = any(part.startswith(('_', '.')) for part in f.split('/'))  # Jekyll never publishes these at any depth
        if '/' in f and not hidden and top not in final and os.path.splitext(f)[1].lower() in DENY_EXT and 'assets' not in f.split('/')[:1]:
            print('  MANUAL: private-looking file in public folder:', f)
    if not a.apply:
        return
    open(cfg_path, 'w', encoding='utf-8').write(write_exclude(cfg, style, span, final))  # config first: a failed move must never leave docs published
    for n in moves:
        os.makedirs(os.path.join(repo, 'docs'), exist_ok=True)
        if os.path.exists(os.path.join(repo, 'docs', n)):
            print('  SKIP move, target exists:', n)
            continue
        subprocess.run(['git', '-C', repo, 'mv', n, f'docs/{n}'], check=True)
    gi = os.path.join(repo, '.gitignore')
    cur = open(gi).read() if os.path.exists(gi) else ''
    miss = [x for x in ['*.secret.json', '.env', '.env.*'] if x not in cur.split('\n')]
    if miss:
        open(gi, 'a').write(('' if cur.endswith('\n') or not cur else '\n') + '\n'.join(miss) + '\n')


if __name__ == '__main__':
    main()
