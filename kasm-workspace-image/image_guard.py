#!/usr/bin/env python3
"""Leak guard for the public kasm image.

Subcommands:
  context <dir>                      static check of the build context (pre-build)
  layers [--platform P] <image>      scan every layer of an image (docker save | tar)
  files <dir>                        scan file CONTENT of a directory (dotfiles copy)

Exit 0 clean, 1 hit, 2 usage error. Reports show file:line and pattern id, never the matched text.
"""
import argparse
import fnmatch
import io
import json
import lzma
import os
import re
import subprocess
import sys
import tarfile
import zlib

FORBIDDEN_NAMES = ["*.gpg", ".ssh", "id_rsa*", ".env", ".env.*", ".ftj*", "*.pem", "*.key", ".gitsecrets", ".secrets.baseline"]
SECRET_PATTERNS = {
    "gh_token": re.compile(r"gh[opsur]_[A-Za-z0-9]{36}"),
    "github_pat": re.compile(r"github_pat_[A-Za-z0-9_]{22,}"),
    "dockerhub_pat": re.compile(r"dckr_pat_[A-Za-z0-9_-]{20,}"),
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "slack_token": re.compile(r"xox[bp]-[A-Za-z0-9-]{10,}"),
    "aws_akia": re.compile(r"AKIA[0-9A-Z]{16}"),
    # header AND real base64 body: documentation that merely quotes the header is not a key
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[ \t]*\r?\n(?:[ \t]*[A-Za-z-]+:[^\n]*\n)*(?:[ \t]*\r?\n)?[ \t]{0,64}[A-Za-z0-9+/=]{40,}"),
    # key inside a JSON string: literal backslash-n escapes between header and body
    "private_key_json": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:\\n|\s)+[A-Za-z0-9+/=]{40,}"),
    "password_assign": re.compile(r"(?i)\bpassword\s*=\s*\S+"),
    "token_assign": re.compile(r"(?i)\btoken\s*=\s*\S+"),
}
# layers: only high-confidence patterns (system files legitimately contain "password =" etc.)
TOKEN_IDS = ["gh_token", "github_pat", "dockerhub_pat", "anthropic_key", "slack_token", "aws_akia", "private_key", "private_key_json"]
LAYER_PATTERNS = TOKEN_IDS
ENV_ARG_RE = re.compile(r"^\s*(ARG|ENV)\s+([A-Za-z0-9_]*(TOKEN|SECRET|PASSWORD)[A-Za-z0-9_]*)", re.I)
COPY_RE = re.compile(r"^\s*(COPY|ADD)\s+(.*)$", re.I)
CHUNK = 4_000_000
OVERLAP = 8192  # > any token or key header+body span we match
# forbidden NAMES in layers only count where user data lives (system keyrings are legitimately *.gpg)
USER_AREAS = ("home/", "root/", "opt/", "tmp/", "var/tmp/", "srv/", "dockerstartup/", "usr/local/", "etc/", "app/", "data/", "workspace/")
ROOT_FILE = re.compile(r"^[^/]+$")  # files directly at the image root
SYSTEM_SKIP = ("etc/ssl/", "etc/ca-certificates")
SSH_PART = re.compile(r"(^|/)\.ssh/.+")


def _name_hit(name):
    base = os.path.basename(name.rstrip("/"))
    for pat in FORBIDDEN_NAMES:
        if fnmatch.fnmatch(base, pat):
            return pat
    return None


def _scan_text(text, ids, min_pos=0):
    """Hits as (line, id) whose match ENDS after min_pos: a match wholly inside the overlap carry was already
    reported by the previous chunk, while one straddling the chunk boundary is first complete here. Lines split on \n only. The EXAMPLE exclusion looks
    only inside the matched span."""
    hits = []
    for pid in ids:
        pat = SECRET_PATTERNS[pid]
        if pid.startswith("private_key"):  # multi-line: header plus body
            for m in pat.finditer(text):
                if m.end() > min_pos:
                    hits.append((text.count("\n", 0, m.start()) + 1, pid))
            continue
        pos = 0
        for n, line in enumerate(text.split("\n"), 1):
            for m in pat.finditer(line):
                if pos + m.end() > min_pos and "EXAMPLE" not in m.group():  # AWS docs use ...EXAMPLE keys
                    hits.append((n, pid))
            pos += len(line) + 1
    return sorted(hits)


def scan_stream(f, ids, red=(), skip_binary=False):
    """Chunked scan of a binary file object: no size cap, overlap between chunks, errors=replace
    (patterns are ASCII). Returns sorted unique [(line, kind)]. RED terms are matched
    case-insensitively on each chunk."""
    hits = []
    carry = b""
    offset = 0
    first = True
    while True:
        chunk = f.read(CHUNK)
        if not chunk:
            break
        if first and skip_binary and b"\0" in chunk[:4096]:
            break
        data = carry + chunk
        text = data.decode("utf-8", "replace")
        min_pos = 0 if first else len(carry.decode("utf-8", "replace"))
        for n, pid in _scan_text(text, ids, min_pos):
            hits.append((offset + n, "private_key" if pid.startswith("private_key") else pid))
        for i, term in enumerate(red):
            # match on the original text (str.lower() can change lengths and shift offsets)
            for m in re.finditer(re.escape(term), text, re.I):
                if m.end() > min_pos:
                    hits.append((offset + text.count("\n", 0, m.start()) + 1, f"red-term #{i}"))
        carry = data[-OVERLAP:]
        offset += data[:-OVERLAP].count(b"\n")
        first = False
    return sorted(set(hits))


def check_dockerfile(text):
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if ENV_ARG_RE.match(line):
            problems.append((n, "secret-like-arg-env"))
        m = COPY_RE.match(line)
        if m:
            args = [a for a in m.group(2).split() if not a.startswith("--")]
            for src in args[:-1]:
                if src.startswith("/") or ".." in src.split("/") or src.startswith("http"):
                    problems.append((n, "copy-outside-context"))
    return problems


def cmd_context(path):
    bad = 0
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            pat = _name_hit(name)
            if pat:
                print(f"{os.path.join(root, name)}: forbidden-name {pat}")
                bad += 1
        for name in files:
            fp = os.path.join(root, name)
            try:
                with open(fp, "rb") as fh:
                    hits = scan_stream(fh, TOKEN_IDS)
                    dtext = ""
                    if name == "Dockerfile" or name.startswith("Dockerfile."):
                        fh.seek(0)
                        dtext = fh.read().decode("utf-8", "replace")
            except OSError as e:
                print(f"{fp}: unreadable ({type(e).__name__})")  # unreadable counts as a hit, never a skip
                bad += 1
                continue
            for n, pid in hits:
                print(f"{fp}:{n}: secret {pid}")
                bad += 1
            if dtext:
                for n, pid in check_dockerfile(dtext):
                    print(f"{fp}:{n}: {pid}")
                    bad += 1
    return 1 if bad else 0


def scan_tar(fileobj, label):
    """Scan one layer tarball. Names: user-data areas only (system keyrings/CA bundles are legitimately
    *.gpg/*.pem). Content: user-data areas only, never packaged system code/docs under usr/."""
    bad = 0
    with tarfile.open(fileobj=fileobj, mode="r:*") as tf:
        for m in tf:
            if not m.isfile():
                continue
            name = m.name.removeprefix("./")
            if name.startswith(SYSTEM_SKIP) or not (name.startswith(USER_AREAS) or ROOT_FILE.match(name)):  # usr/local and var/tmp are user areas
                continue
            base = os.path.basename(name)
            hit = None
            if SSH_PART.search(name):
                hit = ".ssh/*"
            else:
                for pat in ("*.gpg", "id_rsa*", ".env", ".env.*", ".ftj*", ".gitsecrets", ".secrets.baseline"):
                    if fnmatch.fnmatch(base, pat) and not name.startswith("etc/apt/"):
                        hit = pat
            if hit:
                print(f"{label}:{name}: forbidden-name {hit}")
                bad += 1
            for n, pid in scan_stream(tf.extractfile(m), LAYER_PATTERNS, skip_binary=True):
                print(f"{label}:{name}:~{n}: secret {pid}")
                bad += 1
    return bad


def cmd_layers(image, platform):
    """Save the image to a temp FILE (images are multi-GB, never held in memory) and scan each layer."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "image.tar")
        cmd = ["docker", "save", "-o", out]
        if platform:
            cmd += ["--platform", platform]
        r = subprocess.run(cmd + [image], check=False)
        if r.returncode != 0 and platform:
            print("docker save --platform failed; pulling that platform first", file=sys.stderr)
            subprocess.run(["docker", "pull", "--platform", platform, image], check=True)
            r = subprocess.run(["docker", "save", "-o", out, image], check=False)
        if r.returncode != 0:
            return 2
        return scan_saved_archive(out)


def layer_members(outer):
    """Names of layer blobs from manifest.json (docker save) or index.json (OCI layout)."""
    names = []
    try:
        names_in = set(outer.getnames())
        if "manifest.json" in names_in:
            for entry in json.load(outer.extractfile("manifest.json")):
                names += entry.get("Layers", [])
        elif "index.json" in names_in:
            idx = json.load(outer.extractfile("index.json"))
            for d in idx.get("manifests", []):
                mf = json.load(outer.extractfile("blobs/" + d["digest"].replace(":", "/")))
                if "manifests" in mf:  # nested index
                    continue
                for l in mf.get("layers", []):
                    names.append("blobs/" + l["digest"].replace(":", "/"))
    except (KeyError, ValueError, tarfile.TarError):
        return []
    return names


def scan_saved_archive(path):
    """0 clean, 1 hit or unreadable layer or zero layers scanned (fail closed)."""
    bad = scanned = 0
    with tarfile.open(path, mode="r:") as outer:
        layers = layer_members(outer)
        for name in layers:
            try:
                bad += scan_tar(outer.extractfile(name), name)
                scanned += 1
            except (tarfile.TarError, KeyError, AttributeError, OSError, EOFError, zlib.error, lzma.LZMAError) as e:
                print(f"{name}: unreadable layer ({type(e).__name__})")
                bad += 1
    if scanned == 0:
        print("no layers scanned: refusing (fail closed)")
        return 1
    return 1 if bad else 0


def cmd_files(path, red_file=None):
    red = []
    if red_file:
        if not os.path.isfile(red_file):
            print(f"red patterns file not found: {red_file}", file=sys.stderr)
            return 2
        with open(red_file, errors="replace") as fh:
            red = [l.strip() for l in fh if l.strip() and not l.startswith("#")]
    bad = 0
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            pat = _name_hit(name)
            if pat:
                print(f"{os.path.join(root, name)}: forbidden-name {pat}")
                bad += 1
        for name in files:
            fp = os.path.join(root, name)
            try:
                with open(fp, "rb") as fh:
                    hits = scan_stream(fh, list(SECRET_PATTERNS), red)
            except OSError as e:
                print(f"{fp}: unreadable ({type(e).__name__})")
                bad += 1
                continue
            for n, kind in hits:
                print(f"{fp}:{n}: " + (kind if kind.startswith("red-term") else f"secret {kind}"))
                bad += 1
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("context").add_argument("path")
    p = sub.add_parser("layers")
    p.add_argument("--platform")
    p.add_argument("image")
    p = sub.add_parser("files")
    p.add_argument("--red-patterns")
    p.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "context":
        return cmd_context(a.path)
    if a.cmd == "layers":
        return cmd_layers(a.image, a.platform)
    return cmd_files(a.path, a.red_patterns)


if __name__ == "__main__":
    sys.exit(main())
