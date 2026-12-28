import importlib.util
import io
import pathlib
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load("image_guard")


def test_context_clean(tmp_path, capsys):
    (tmp_path / "Dockerfile").write_text("FROM x\nCOPY a.sh /tmp/a.sh\n")
    (tmp_path / "a.sh").write_text("echo hi\n")
    assert guard.main(["context", str(tmp_path)]) == 0


def test_context_fails_on_gpg(tmp_path, capsys):
    (tmp_path / "Dockerfile").write_text("FROM x\n")
    (tmp_path / "secret.gpg").write_text("x")
    assert guard.main(["context", str(tmp_path)]) == 1
    assert "forbidden-name" in capsys.readouterr().out


def test_context_fails_on_copy_outside(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM x\nCOPY ../dotfiles /opt/d\n")
    assert guard.main(["context", str(tmp_path)]) == 1


def test_context_fails_on_token_arg(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM x\nARG GH_TOKEN\n")
    assert guard.main(["context", str(tmp_path)]) == 1


def test_context_never_prints_secret(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("k=ghp_" + "A" * 36 + "\n")
    assert guard.main(["context", str(tmp_path)]) == 1
    assert "ghp_AAAA" not in capsys.readouterr().out


def test_files_scan_and_red(tmp_path, capsys):
    (tmp_path / ".zshrc").write_text("export X=1\npassword = hunter2\n")
    red = tmp_path / "red.txt"
    red.write_text("acmecorp\n")
    (tmp_path / "n").write_text("works at AcmeCorp\n")
    assert guard.main(["files", "--red-patterns", str(red), str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "hunter2" not in out and "acmecorp" not in out.lower()


def test_scan_tar_detects_key():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"-----BEGIN OPENSSH PRIVATE KEY-----\n" + b"A" * 70 + b"\n"
        ti = tarfile.TarInfo("home/u/x.txt")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    assert guard.scan_tar(buf, "L") == 1


def test_scan_tar_ignores_docs_quoting_header_and_system_paths():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in [("opt/x/README.md", b"-----BEGIN RSA PRIVATE KEY-----\nsee docs\n"),
                           ("usr/lib/y.py", b"-----BEGIN RSA PRIVATE KEY-----\n" + b"A" * 70),
                           ("usr/share/keyrings/k.gpg", b"x")]:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    assert guard.scan_tar(buf, "L") == 0


import json
import pytest

# one test per token pattern (values are synthetic, built at runtime so no literal token sits in the repo)
TOKEN_SAMPLES = {
    "gh_token": "ghp_" + "a" * 36,
    "github_pat": "github_pat_" + "A" * 30,
    "dockerhub_pat": "dckr_pat_" + "b" * 24,
    "anthropic_key": "sk-ant-" + "c" * 30,
    "slack_token": "xoxb-" + "1" * 12,
    "aws_akia": "AKIA" + "A" * 16,
}


@pytest.mark.parametrize("pid", sorted(TOKEN_SAMPLES))
def test_token_pattern_detected_in_layer(pid):
    assert guard.SECRET_PATTERNS[pid].search(TOKEN_SAMPLES[pid])
    assert guard._scan_text("x=" + TOKEN_SAMPLES[pid] + "\n", guard.TOKEN_IDS)[0][1] == pid


def _layer(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    return buf


@pytest.mark.parametrize("name", ["home/u/.ssh/id_ed25519", "opt/x/.env", "root/.ssh/config"])
def test_forbidden_name_only_files_flagged(name):
    assert guard.scan_tar(_layer({name: b"harmless"}), "L") == 1


def test_usr_local_and_var_tmp_are_scanned():
    for name in ("usr/local/bin/x.sh", "var/tmp/x.txt"):
        assert guard.scan_tar(_layer({name: ("t=" + TOKEN_SAMPLES["gh_token"]).encode()}), "L") == 1


def _archive(tmp_path, layers, listed=None, corrupt=None):
    """docker-save style archive: manifest.json listing layer tar blobs."""
    path = tmp_path / "img.tar"
    with tarfile.open(path, "w") as tf:
        def add(name, data):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        names = []
        for i, files in enumerate(layers):
            n = f"l{i}/layer.tar"
            add(n, _layer(files).getvalue())
            names.append(n)
        if corrupt:
            add("bad/layer.tar", b"not a tar" * 100)
            names.append("bad/layer.tar")
        add("manifest.json", json.dumps([{"Layers": names if listed is None else listed}]).encode())
    return str(path)


def test_archive_clean(tmp_path):
    assert guard.scan_saved_archive(_archive(tmp_path, [{"home/u/a": b"hi"}])) == 0


def test_archive_zero_layers_fails_closed(tmp_path):
    assert guard.scan_saved_archive(_archive(tmp_path, [], listed=[])) == 1


def test_archive_unlistable_manifest_fails_closed(tmp_path):
    p = tmp_path / "x.tar"
    with tarfile.open(p, "w"):
        pass
    assert guard.scan_saved_archive(str(p)) == 1


def test_archive_unreadable_listed_layer_fails(tmp_path):
    assert guard.scan_saved_archive(_archive(tmp_path, [{"home/u/a": b"hi"}], corrupt=True)) == 1


def _oci(tmp_path, layers, nested_only=False):
    path = tmp_path / "oci.tar"
    with tarfile.open(path, "w") as tf:
        def add(name, data):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        layer_digests = []
        for i, files in enumerate(layers):
            data = _layer(files).getvalue()
            h = f"{i:064x}"
            add(f"blobs/sha256/{h}", data)
            layer_digests.append({"digest": "sha256:" + h})
        if nested_only:
            inner = json.dumps({"manifests": []}).encode()
            add("blobs/sha256/" + "f" * 64, inner)
            add("index.json", json.dumps({"manifests": [{"digest": "sha256:" + "f" * 64}]}).encode())
        else:
            mf = json.dumps({"layers": layer_digests}).encode()
            add("blobs/sha256/" + "e" * 64, mf)
            add("index.json", json.dumps({"manifests": [{"digest": "sha256:" + "e" * 64}]}).encode())
    return str(path)


def test_oci_index_layers_scanned(tmp_path):
    assert guard.scan_saved_archive(_oci(tmp_path, [{"home/u/a": b"hi"}])) == 0
    assert guard.scan_saved_archive(_oci(tmp_path, [{"home/u/a": TOKEN_SAMPLES["gh_token"].encode()}])) == 1


def test_oci_nested_index_only_fails_closed(tmp_path):
    assert guard.scan_saved_archive(_oci(tmp_path, [], nested_only=True)) == 1


def test_large_file_middle_is_scanned():
    # 9 MB file, secret in the middle: neither head nor tail window would see it
    data = b"A" * 4_500_000 + b"\nk=" + TOKEN_SAMPLES["gh_token"].encode() + b"\n" + b"B" * 4_500_000
    assert guard.scan_tar(_layer({"home/u/big.log": data}), "L") >= 1


def test_secret_split_across_chunk_boundary():
    pad = guard.CHUNK - 10
    data = b"A" * pad + TOKEN_SAMPLES["gh_token"].encode() + b"\n" + b"B" * 100
    assert guard.scan_tar(_layer({"home/u/b.log": data}), "L") >= 1


def test_latin1_file_with_token_is_flagged():
    data = "caf\xe9 \xe0 la carte\n".encode("latin-1") + b"t=" + TOKEN_SAMPLES["gh_token"].encode() + b"\n"
    assert guard.scan_tar(_layer({"home/u/notes.txt": data}), "L") == 1


def test_multibyte_char_split_by_chunk_cut_still_scanned():
    # a 2-byte character straddles the chunk boundary; the token after it must still be found
    pad = guard.CHUNK - 1
    data = b"A" * pad + "\u00e9".encode() + b"\n" + TOKEN_SAMPLES["gh_token"].encode() + b"\n"
    assert guard.scan_tar(_layer({"home/u/m.log": data}), "L") >= 1


def test_private_key_header_regex_has_no_catastrophic_backtracking():
    import time
    text = "-----BEGIN RSA PRIVATE KEY-----\n" + "a: \n" * 40 + "!"
    t0 = time.time()
    guard._scan_text(text, guard.TOKEN_IDS)
    assert time.time() - t0 < 1.0


def test_private_key_with_header_lines():
    body = "-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,ABCDEF\n\n" + "A" * 64 + "\n"
    assert guard._scan_text(body, guard.TOKEN_IDS)


def test_dot_slash_prefix_and_root_level_and_app_areas():
    assert guard.scan_tar(_layer({"./home/u/.ssh/id_rsa": b"x"}), "L") == 1
    assert guard.scan_tar(_layer({".env": b"x"}), "L") == 1
    assert guard.scan_tar(_layer({"app/.env": b"x"}), "L") == 1
    assert guard.scan_tar(_layer({"workspace/x.gpg": b"x"}), "L") == 1


def test_files_latin1_file_flagged(tmp_path):
    (tmp_path / "notes").write_bytes("caf\xe9\n".encode("latin-1") + b"t=" + TOKEN_SAMPLES["gh_token"].encode() + b"\n")
    assert guard.main(["files", str(tmp_path)]) == 1


def test_context_latin1_file_flagged(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM x\n")
    (tmp_path / "a.txt").write_bytes("caf\xe9\n".encode("latin-1") + TOKEN_SAMPLES["gh_token"].encode() + b"\n")
    assert guard.main(["context", str(tmp_path)]) == 1


def test_files_secret_past_5mb_flagged(tmp_path):
    (tmp_path / "big").write_bytes(b"A" * 6_000_000 + b"\n" + TOKEN_SAMPLES["gh_token"].encode() + b"\n")
    assert guard.main(["files", str(tmp_path)]) == 1


def test_files_red_term_in_late_chunk_and_report_hides_term(tmp_path, capsys):
    red = tmp_path / "red.txt"
    red.write_text("zorglub\n")
    d = tmp_path / "d"
    d.mkdir()
    (d / "big").write_bytes(b"A" * 5_000_000 + b"\nworks at ZORGLUB inc\n")
    assert guard.main(["files", "--red-patterns", str(red), str(d)]) == 1
    assert "zorglub" not in capsys.readouterr().out.lower()


def test_files_missing_red_patterns_file_exits_2(tmp_path):
    assert guard.main(["files", "--red-patterns", str(tmp_path / "nope.txt"), str(tmp_path)]) == 2


def test_unreadable_file_counts_as_hit(tmp_path, monkeypatch):
    f = tmp_path / "x"
    f.write_text("hi")
    real_open = open

    def boom(path, *a, **k):
        if str(path) == str(f):
            raise PermissionError("no")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", boom)
    assert guard.main(["files", str(tmp_path)]) == 1


def test_overlap_match_reported_once_per_chunk_boundary():
    pad = guard.CHUNK - 20
    data = b"A" * pad + TOKEN_SAMPLES["gh_token"].encode() + b"\n" + b"B" * 5000
    hits = guard.scan_stream(io.BytesIO(data), ["gh_token"])
    assert len(hits) == 1


def test_example_exclusion_only_inside_match():
    line = "AKIA" + "B" * 16 + "  # see EXAMPLE docs\n"
    assert guard._scan_text(line, ["aws_akia"]) != []
    assert guard._scan_text("AKIAIOSFODNN7EXAMPLE\n", ["aws_akia"]) == []


def test_private_key_pattern_1mb_whitespace_is_fast():
    import time
    text = "-----BEGIN RSA PRIVATE KEY-----\n" + " " * 1_000_000 + "!"
    t0 = time.time()
    guard._scan_text(text, ["private_key"])
    assert time.time() - t0 < 1.0


def test_pgp_private_key_block_detected():
    body = "-----BEGIN PGP PRIVATE KEY BLOCK-----\nVersion: GnuPG v2\n\n" + "A" * 64 + "\n"
    assert guard._scan_text(body, ["private_key"])


def test_indented_yaml_private_key_detected():
    body = "ssh_key: |\n      -----BEGIN OPENSSH PRIVATE KEY-----\n      " + "A" * 64 + "\n"
    assert guard._scan_text(body, ["private_key"])


def test_tab_indented_header_lines_detected():
    body = "-----BEGIN RSA PRIVATE KEY-----\n\tProc-Type: 4,ENCRYPTED\n\tDEK-Info: AES-128-CBC,AB\n\n\t" + "A" * 64 + "\n"
    assert guard._scan_text(body, ["private_key"])


def test_json_escaped_private_key_detected():
    body = '{"key": "-----BEGIN PRIVATE KEY-----\\n' + "A" * 64 + '\\n-----END PRIVATE KEY-----\\n"}'
    assert guard._scan_text(body, guard.TOKEN_IDS)


def test_private_key_straddling_chunk_boundary_reported_once():
    key = b"-----BEGIN RSA PRIVATE KEY-----\n" + b"A" * 64 + b"\n"
    data = b"x\n" * ((guard.CHUNK - 40) // 2) + key + b"y\n" * 10
    hits = guard.scan_stream(io.BytesIO(data), ["private_key"])
    assert len(hits) == 1


def test_red_term_straddling_chunk_boundary_found_once():
    data = b"A" * (guard.CHUNK - 3) + b"ZorGlub" + b"\n" + b"B" * 100
    hits = guard.scan_stream(io.BytesIO(data), [], ["zorglub"])
    assert len(hits) == 1


def test_line_numbers_after_boundary_following_multibyte_text():
    line = "café ééé\n".encode()
    n = guard.CHUNK // len(line) + 5
    data = line * n + TOKEN_SAMPLES["gh_token"].encode() + b"\n"
    hits = guard.scan_stream(io.BytesIO(data), ["gh_token"])
    assert hits == [(n + 1, "gh_token")]


def test_corrupt_layer_is_hit_and_other_layers_still_scanned(tmp_path, capsys):
    path = _archive(tmp_path, [{"home/u/a": TOKEN_SAMPLES["gh_token"].encode()}], corrupt=True)
    assert guard.scan_saved_archive(path) == 1
    out = capsys.readouterr().out
    assert "unreadable layer" in out and "secret gh_token" in out
