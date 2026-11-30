import json
import os
import sqlite3
import subprocess
import sys

import pytest

from scripts import portable_update as port


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def cli(*args):
    env = {**os.environ, "PATH": "", "PYTHONUTF8": "1"}
    result = subprocess.run([sys.executable, "-I", "-S", "-B", port.__file__, *map(str, args)],
                            env=env, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    return json.loads(result.stdout)


def test_text_transfer_conflict_repeat_and_rollback(tmp_path):
    target = tmp_path / "Working copy"
    bundle = tmp_path / "Text parts"
    backup = tmp_path / "Backup"
    merge = tmp_path / "Private merge"
    custom = "agent_harness/custom.py"
    write(target, "docs/example.md", b"old\r\n")
    write(target, custom, b"local change\r\n")
    incoming = {"docs/example.md": (b"old\n", b"new\n"),
                "agent_harness/custom.py": (b"old\n", b"upstream\n"),
                "scripts/new.py": (None, b"print(42)")}
    port.write_bundle(bundle, "a" * 40, "b" * 40, incoming)
    result = port.preview(bundle, target)
    assert result["files"]["agent_harness/custom.py"] == "conflict"
    with pytest.raises(ValueError, match="conflict"):
        port.apply(bundle, target, backup)
    assert not (target / "scripts/new.py").exists()
    with pytest.raises(ValueError, match="conflict"):
        port.apply(bundle, target, backup, merged=[custom])
    assert cli("stage", bundle, target, "--merge-dir", merge)["conflicts"] == [custom]
    assert (merge / "files" / custom).read_bytes() == b"local change\r\n"
    write(merge / "files", custom, b"local change\r\nupstream\r\n")
    assert (target / custom).read_bytes() == b"local change\r\n"
    assert cli("preview", bundle, target, "--merge-dir", merge)["files"][custom] == "staged change"
    with pytest.raises(ValueError, match="confirm"):
        port.apply(bundle, target, backup, merge_dir=merge)
    cli("apply", bundle, target, "--backup", backup, "--merge-dir", merge, "--merged", custom)
    assert (target / "docs/example.md").read_bytes() == b"new\r\n"
    assert (target / "scripts/new.py").read_bytes() == b"print(42)"
    assert (target / custom).read_bytes() == b"local change\r\nupstream\r\n"
    assert (backup / "original" / custom).read_bytes() == b"local change\r\n"
    assert not port.apply(bundle, target, backup, merged=[custom], merge_dir=merge)["applied"]
    write(target, custom, b"local change\nupstream\n")
    with pytest.raises(ValueError, match="changed"):
        port.rollback(backup, target)
    assert (target / "docs/example.md").read_bytes() == b"new\r\n"
    write(target, custom, b"local change\r\nupstream\r\n")
    assert port.preview(bundle, target)["files"]["scripts/new.py"] == "already applied"
    cli("rollback", backup, target)
    assert (target / "docs/example.md").read_bytes() == b"old\r\n"
    assert (target / custom).read_bytes() == b"local change\r\n"
    assert not (target / "scripts/new.py").exists()


def test_staged_merge_cannot_replace_edits_made_after_staging_or_cross_targets(tmp_path):
    target, other, bundle, merge, backup = [tmp_path / p for p in ("project", "other", "parts", "merge", "backup")]
    name = "scripts/shared.py"
    for project in (target, other):
        write(project, name, b"local")
    port.write_bundle(bundle, "a"*40, "b"*40, {name: (b"old", b"new"), "docs/new.md": (None, b"new")})
    port.stage(bundle, target, merge)
    write(merge / "files", name, b"reviewed")
    with pytest.raises(ValueError, match="another"):
        port.apply(bundle, other, backup, merged=[name], merge_dir=merge)
    write(target, name, b"newer local edit")
    with pytest.raises(ValueError, match="changed"):
        port.apply(bundle, target, backup, merged=[name], merge_dir=merge)
    assert (target / name).read_bytes() == b"newer local edit"
    assert not (target / "docs/new.md").exists()
    assert not backup.exists()


def test_missing_local_files_can_be_restored_or_deleted_as_reviewed(tmp_path):
    target, bundle, merge, backup = [tmp_path / p for p in ("project", "parts", "merge", "backup")]
    deleted, restored = "docs/retired.md", "docs/changed.md"
    write(target, deleted, b"custom retired\r\n")
    port.write_bundle(bundle, "a"*40, "b"*40, {deleted: (b"old", None), restored: (b"old", b"new")})
    port.stage(bundle, target, merge)
    (merge / "files" / deleted).unlink()
    write(merge / "files", restored, b"restored with approval")
    port.apply(bundle, target, backup, merged=[deleted, restored], merge_dir=merge)
    assert not (target / deleted).exists()
    assert (target / restored).read_bytes() == b"restored with approval"
    port.rollback(backup, target)
    assert (target / deleted).read_bytes() == b"custom retired\r\n"
    assert not (target / restored).exists()


def test_missing_staged_tree_cannot_be_treated_as_a_reviewed_deletion(tmp_path):
    target, bundle, merge, backup = [tmp_path / p for p in ("project", "parts", "merge", "backup")]
    name = "docs/custom.md"
    write(target, name, b"custom")
    port.write_bundle(bundle, "a"*40, "b"*40, {name: (b"old", b"new")})
    port.stage(bundle, target, merge)
    (merge / "files").rename(merge / "misplaced")
    with pytest.raises(ValueError, match="staged files"):
        port.apply(bundle, target, backup, merged=[name], merge_dir=merge)
    assert (target / name).read_bytes() == b"custom"
    assert not backup.exists()


def test_changed_or_missing_part_never_touches_destination(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    bundle = tmp_path / "parts"
    port.write_bundle(bundle, "a"*40, "b"*40, {"docs/notes.md": (None, b"hello\n")})
    part = next(bundle.glob("*.patch"))
    part.write_text("broken")
    with pytest.raises(ValueError, match="checksum"):
        port.preview(bundle, target)
    part.unlink()
    with pytest.raises(ValueError, match="Missing"):
        port.preview(bundle, target)
    assert list(target.iterdir()) == []


def test_single_pasted_text_unpacks_and_applies_from_an_empty_path_environment(tmp_path):
    original, parts, transfer, target = [tmp_path / n for n in ("original", "M0.txt", "Transfer", "project")]
    target.mkdir()
    port.write_bundle(original, "a"*40, "b"*40, {"docs/new.md": (None, "Example café\n".encode())})
    payload = {file.name: file.read_text(encoding="utf-8").replace("\n", "\r\n")
               for file in original.iterdir()}
    parts.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode())
    cli("unpack", parts, transfer)
    assert {file.name: file.read_bytes() for file in transfer.iterdir()} == {
        file.name: file.read_bytes() for file in original.iterdir()}
    assert cli("preview", transfer, target)["files"] == {"docs/new.md": "ready"}
    cli("apply", transfer, target, "--backup", tmp_path / "backup")
    assert (target / "docs/new.md").read_bytes() == "Example café\n".encode()
    with pytest.raises(ValueError, match="new"):
        port.unpack(parts, transfer)


@pytest.mark.parametrize("fault", ["missing", "extra", "duplicate", "checksum", "nonsequential", "path"])
def test_invalid_single_text_never_creates_a_partial_transfer(tmp_path, fault):
    original, incoming, transfer = [tmp_path / n for n in ("original", "M0.txt", "unpacked")]
    port.write_bundle(original, "a"*40, "b"*40, {"docs/a.md": (None, b"first"), "docs/b.md": (None, b"second")})
    payload = {file.name: file.read_text(encoding="utf-8") for file in original.iterdir()}
    if fault == "missing":
        del payload["002.patch"]
    if fault == "extra":
        payload["../unrelated"] = "extra"
    if fault == "checksum":
        payload["002.patch"] += "edited"
    if fault in {"nonsequential", "path"}:
        index = json.loads(payload["UPDATE.json"])
        if fault == "nonsequential":
            index["files"][1]["part"] = "003.patch"
            payload["003.patch"] = payload.pop("002.patch")
        else:
            index["files"][1]["path"] = "config/model.yaml"
        payload["UPDATE.json"] = json.dumps(index)
    body = json.dumps(payload)
    if fault == "duplicate":
        body = '{"002.patch":"first copy",' + body[1:]
    incoming.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        port.unpack(incoming, transfer)
    assert not transfer.exists()


def test_archive_rejects_private_or_traversal_paths(tmp_path):
    for index, name in enumerate(("../outside", "config/model.yaml", ".harness/runs.sqlite3",
                                  "docs/../private", "scripts/file:stream", "scripts/CON")):
        with pytest.raises(ValueError):
            port.write_bundle(tmp_path / str(index), "a"*40, "b"*40, {name: (None, b"data")})


def test_rollback_declines_to_overwrite_later_edits(tmp_path):
    bundle, target, backup = (tmp_path / p for p in ("bundle", "project", "backup"))
    target.mkdir()
    port.write_bundle(bundle, "a"*40, "b"*40, {"docs/a.md":(None, b"initial")})
    port.apply(bundle, target, backup)
    write(target, "docs/a.md", b"edited after port")
    with pytest.raises(ValueError, match="changed"):
        port.rollback(backup, target)
    assert (target / "docs/a.md").read_bytes() == b"edited after port"


def test_database_snapshot_is_local_and_explicitly_restorable(tmp_path):
    bundle, target, backup = (tmp_path / p for p in ("bundle", "project", "backup"))
    state = target / ".harness"
    state.mkdir(parents=True)
    db = state / "runs.sqlite3"
    with sqlite3.connect(db) as con:
        con.execute("create table local_notes (note text)")
    port.write_bundle(bundle, "a"*40, "b"*40, {"docs/info.md":(None, b"doc")})
    port.apply(bundle, target, backup, database=True)
    with sqlite3.connect(db) as con:
        con.execute("create table new_schema (id integer)")
    port.rollback(backup, target, database=True)
    with sqlite3.connect(db) as con:
        assert [r[0] for r in con.execute("select name from sqlite_master")] == ["local_notes"]
    assert (backup / "database-before-rollback.sqlite3").is_file()
