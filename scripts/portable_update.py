"""Build or apply a reviewable Agentlab source update. Applying uses only the standard library."""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sqlite3
import subprocess
import tempfile


def clean_path(root, name):
    path = PurePosixPath(name)
    if (not name or name != path.as_posix() or path.is_absolute() or "\\" in name
            or ":" in name or any(p in (".", "..") or p.rstrip(". ") != p
                                  or PureWindowsPath(p).is_reserved() for p in path.parts)):
        raise ValueError("Invalid transfer path: " + name)
    dest = Path(root).absolute() / path
    for item in (dest, *dest.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Linked paths are not accepted: " + str(item))
    return dest


def source_path(root, name):
    dest = clean_path(root, name)
    parts = PurePosixPath(name).parts
    top_files = {"AGENTS.md", "CHANGELOG.md", "COPILOT_SETUP.md", "README.md", "README_AGENT.md", "SECURITY.md",
                 "SOURCE-MANIFEST.json", "pyproject.toml", "uv.lock", ".python-version",
                 ".gitignore", ".gitattributes"}
    if (name in top_files or name in {"workspace/README.md", "skills/local-coding/SKILL.md"}
            or (len(parts) == 2 and parts[0] == "config" and name.endswith(".yaml.example"))
            or (len(parts) >= 2 and parts[0] in {"agent_harness", "scripts", "docs", "web"}
                and all(not p.startswith(".") for p in parts))):
        return dest
    raise ValueError("Outside release sources: " + name)


def normalized(data):
    if b"\0" in data:
        raise ValueError("Only UTF-8 text can be transferred.")
    return data.decode("utf-8").replace("\r\n", "\n")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None


def file_hash(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def separate(folder, *others):
    folder = Path(folder).resolve()
    for other in others:
        other = Path(other).resolve()
        if folder.is_relative_to(other) or other.is_relative_to(folder):
            raise ValueError("Use separate project, transfer, merge and backup directories.")


def update_id(manifest):
    return sha(json.dumps(manifest, sort_keys=True, separators=(",", ":")))


def read_object(text):
    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate JSON key in transferred text.")
        return fields
    value = json.loads(text.removeprefix("\ufeff"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


def read_index(content, root):
    manifest = read_object(content)
    if type(manifest.get("format")) is not int or manifest["format"] != 1 or not isinstance(manifest.get("files"), list):
        raise ValueError("Unknown or incomplete update format.")
    for key in ("base", "revision"):
        if not isinstance(manifest.get(key), str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", manifest[key]):
            raise ValueError("Invalid update revision.")
    seen = set()
    for index, entry in enumerate(manifest["files"], 1):
        if not isinstance(entry, dict) or set(entry) != {"path", "part", "checksum", "before", "after"}:
            raise ValueError("Invalid file entry in update index.")
        name = entry["path"]
        if not isinstance(name, str):
            raise ValueError("Invalid path in update index.")
        source_path(root, name)
        if name.casefold() in seen or entry["part"] != f"{index:03d}.patch":
            raise ValueError("Duplicate file or incorrect part number.")
        seen.add(name.casefold())
        for key in ("checksum", "before", "after"):
            value = entry[key]
            if key != "checksum" and value is None:
                continue
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
                raise ValueError("Invalid checksum in update index.")
    return manifest


def unpack(source, out):
    out = Path(out).absolute()
    clean_path(out.parent, out.name)
    if out.exists():
        raise ValueError("Choose a new folder for the unpacked files.")
    payload = read_object(Path(source).read_text(encoding="utf-8-sig"))
    if not isinstance(payload.get("UPDATE.json"), str) or not all(isinstance(value, str) for value in payload.values()):
        raise ValueError("Supply UPDATE.json and its numbered parts as text values.")
    files = {name: normalized(value.removeprefix("\ufeff").encode("utf-8")) for name, value in payload.items()}
    manifest = read_index(files["UPDATE.json"], out)
    if set(files) != {"UPDATE.json", *(entry["part"] for entry in manifest["files"])}:
        raise ValueError("Missing or unexpected file in the single-text update.")
    for entry in manifest["files"]:
        if sha(files[entry["part"]]) != entry["checksum"]:
            raise ValueError("Patch checksum mismatch: " + entry["part"])
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        contents = Path(tmp) / "transfer"
        contents.mkdir()
        for name, content in files.items():
            (contents / name).write_bytes(content.encode("utf-8"))
        contents.rename(out)
    return {"base": manifest["base"], "revision": manifest["revision"], "parts": len(manifest["files"]),
            "folder": str(out)}


def lines(text):
    # Split only on LF: Unicode paragraph separators in source strings are data.
    parts = text.split("\n")
    return [line + "\n" for line in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def make_patch(name, old, new):
    diff = difflib.unified_diff(lines(old or ""), lines(new or ""),
                                "a/" + name if old is not None else "/dev/null",
                                "b/" + name if new is not None else "/dev/null")
    return "".join(row if row.endswith("\n") else row + "\n\\ No newline at end of file\n"
                   for row in diff)


def write_json(path, value):
    raw = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()
    replace_file(path, raw)


def write_bundle(directory, base, revision, changes):
    directory = Path(directory)
    directory.mkdir(exist_ok=False, parents=True)
    records = []
    for index, (name, pair) in enumerate(sorted(changes.items()), 1):
        source_path(directory, name)
        old, new = (normalized(value) if value is not None else None for value in pair)
        patch = make_patch(name, old, new)
        part = f"{index:03d}.patch"
        (directory / part).write_bytes(patch.encode())
        records.append({"path": name, "before": sha(old), "after": sha(new),
                        "part": part, "checksum": sha(patch)})
    write_json(directory / "UPDATE.json", {"format": 1, "base": base, "revision": revision, "files": records})


def build(repo, base, revision, out):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])
    base, revision = [git("rev-parse", "--verify", ref + "^{commit}").decode().strip()
                      for ref in (base, revision)]
    changes = {}
    fields = git("diff", "--no-renames", "--name-status", "-z", base, revision, "--").split(b"\0")
    for status, path in zip(fields[0::2], fields[1::2]):
        name = path.decode()
        if status not in {b"A", b"M", b"D"}:
            raise ValueError("Unsupported change for " + name)
        changes[name] = (None if status == b"A" else git("show", base + ":" + name),
                         None if status == b"D" else git("show", revision + ":" + name))
    write_bundle(out, base, revision, changes)


HEADER = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:.*)\n")


def patched(old, patch):
    old_lines, result, cursor = lines(old or ""), [], 0
    chunks = []
    for line in lines(patch)[2:]:
        if line == "\\ No newline at end of file\n":
            if not chunks or chunks[-1][:1] not in " +-":
                raise ValueError("Invalid patch newline marker")
            chunks[-1] = chunks[-1].removesuffix("\n")
        else:
            chunks.append(line)
    for line in chunks:
        if header := HEADER.fullmatch(line):
            start = int(header[1]) - (0 if header[2] == "0" else 1)
            if not cursor <= start <= len(old_lines):
                raise ValueError("Invalid patch offset")
            result.extend(old_lines[cursor:start])
            cursor = start
        elif line.startswith((" ", "-")):
            if cursor >= len(old_lines) or old_lines[cursor] != line[1:]:
                raise ValueError("Source differs from patch context")
            cursor += 1
            if line[0] == " ":
                result.append(line[1:])
        elif line.startswith("+"):
            result.append(line[1:])
        else:
            raise ValueError("Invalid patch line")
    return "".join(result + old_lines[cursor:])


def inspect(directory, target):
    if Path(target).resolve().is_relative_to(Path(directory).resolve()) or Path(directory).resolve().is_relative_to(Path(target).resolve()):
        raise ValueError("Keep the transfer folder outside the destination project.")
    if not Path(target).is_dir() or Path(target).resolve() == Path(Path(target).resolve().anchor):
        raise ValueError("Choose an existing project directory.")
    manifest = read_index(clean_path(directory, "UPDATE.json").read_text(encoding="utf-8-sig"), target)
    records = []
    for entry in manifest["files"]:
        name = entry["path"]
        dest = source_path(target, name)
        part = clean_path(directory, entry["part"])
        if not part.is_file():
            raise ValueError("Missing patch part: " + part.name)
        patch = normalized(part.read_bytes()).removeprefix("\ufeff")
        if sha(patch) != entry["checksum"]:
            raise ValueError("Patch checksum mismatch: " + part.name)
        raw = dest.read_bytes() if dest.exists() else None
        old = normalized(raw) if raw is not None else None
        before, after = entry["before"], entry["after"]
        status, new = "conflict", None
        if sha(old) == after:
            status = "already applied"
        elif sha(old) == before:
            body = patched(old, patch)
            if sha(body if after is not None else None) != after or (after is None and body):
                raise ValueError("Reconstructed file checksum mismatch: " + name)
            if raw is not None and b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""):
                body = body.replace("\n", "\r\n")
            status, new = "ready", body.encode() if after is not None else None
        records.append((name, status, raw, new))
    return manifest, records


def stage(directory, target, merge_dir):
    separate(merge_dir, directory, target)
    merge_dir = Path(merge_dir).absolute()
    clean_path(merge_dir.parent, merge_dir.name)
    manifest, records = inspect(directory, target)
    conflicts = [(name, raw) for name, status, raw, _ in records if status == "conflict"]
    merge_dir.mkdir(parents=True, exist_ok=False)
    (merge_dir / "files").mkdir()
    for name, raw in conflicts:
        if raw is not None:
            replace_file(source_path(merge_dir / "files", name), raw)
    write_json(merge_dir / "MERGE.json", {
        "target": str(Path(target).resolve()), "update": update_id(manifest),
        "original": {name: file_hash(raw) for name, raw in conflicts},
    })
    return {"conflicts": [name for name, _ in conflicts], "edit_in": str(merge_dir / "files")}


def inspect_staging(directory, target, merge_dir):
    manifest, records = inspect(directory, target)
    if merge_dir is None:
        return manifest, records
    separate(merge_dir, directory, target)
    stage_root = Path(merge_dir)
    draft = json.loads(clean_path(stage_root, "MERGE.json").read_text(encoding="utf-8"))
    if Path(draft["target"]).resolve() != Path(target).resolve() or draft["update"] != update_id(manifest):
        raise ValueError("The staged merge belongs to another project or update.")
    originals = draft["original"]
    if not isinstance(originals, dict) or not originals.keys() <= {row[0] for row in records}:
        raise ValueError("Invalid staged conflict inventory.")
    file_root = clean_path(stage_root, "files")
    if not file_root.is_dir():
        raise ValueError("The staged files directory is missing. Restore the review folder or stage again.")
    resolved = []
    for name, status, old, new in records:
        if name in originals:
            staged = source_path(file_root, name)
            new = staged.read_bytes() if staged.exists() else None
            if new is not None:
                normalized(new)
            if file_hash(old) != originals[name]:
                if old != new:
                    raise ValueError("Destination changed since staging: " + name)
                status = "staged matches destination"
            else:
                status = "staged change" if old != new else "staged unchanged"
        resolved.append((name, status, old, new))
    return manifest, resolved


def preview(directory, target, merge_dir=None):
    manifest, records = inspect_staging(directory, target, merge_dir)
    return {"base": manifest["base"], "revision": manifest["revision"],
            "files": {name: status for name, status, _, _ in records}}


def replace_file(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def backup_db(source, target):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as db:
        with sqlite3.connect(target) as copy:
            db.backup(copy)


def apply(directory, target, backup, merged=(), database=False, merge_dir=None):
    directory, target, backup = map(lambda p: Path(p).absolute(), (directory, target, backup))
    separate(backup, target, directory)
    if merge_dir is not None:
        separate(backup, merge_dir)
    clean_path(backup.parent, backup.name)
    manifest, records = inspect_staging(directory, target, merge_dir)
    conflicts = {name for name, status, _, _ in records if status == "conflict"}
    if conflicts:
        raise ValueError("Stage and resolve all conflicts outside the destination: " + ", ".join(sorted(conflicts)))
    reviewed = {name for name, status, _, _ in records if status.startswith("staged ")}
    if reviewed != set(merged):
        raise ValueError("Use --merged to confirm each staged conflict: " + ", ".join(sorted(reviewed)))
    ready = [(name, old, new) for name, status, old, new in records if status in ("ready", "staged change")]
    retained = sorted(name for name, status, _, _ in records if status == "staged unchanged")
    matches = {name: file_hash(old) for name, status, old, _ in records if status == "staged matches destination"}
    db = clean_path(target, ".harness/runs.sqlite3") if database else None
    snapshot_needed = db is not None and db.is_file()
    if backup.exists() or matches:
        journal_path = clean_path(backup, "ROLLBACK.json")
        previous = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.is_file() else {}
        reusable = (previous.get("complete") and previous.get("update") == update_id(manifest)
                    and Path(previous["target"]).resolve() == target.resolve())
        prior_hashes = {name: entry["after"] for name, entry in previous.get("files", {}).items()}
        if matches and (not reusable or not matches.items() <= prior_hashes.items()):
            raise ValueError("Destination changed since staging. Use the original backup for a repeat or stage again.")
        if not ready and reusable and (not snapshot_needed or clean_path(backup, "database.sqlite3").is_file()):
            return {"applied": [], "retained": retained, "backup": str(backup)}
        raise ValueError("Use a new backup folder, or roll back an interrupted update before retrying.")
    if not ready and not snapshot_needed:
        return {"applied": [], "retained": retained}
    backup.mkdir(parents=True, exist_ok=False)
    journal = {"format": 2, "target": str(target.resolve()), "revision": manifest["revision"],
               "update": update_id(manifest), "files": {}, "complete": False}
    for name, old, new in ready:
        if old is not None:
            replace_file(source_path(backup / "original", name), old)
        journal["files"][name] = {"before": file_hash(old), "after": file_hash(new)}
    if snapshot_needed:
        backup_db(db, backup / "database.sqlite3")
    write_json(backup / "ROLLBACK.json", journal)
    updated = []
    try:
        for name, old, new in ready:
            dest = source_path(target, name)
            if (dest.read_bytes() if dest.exists() else None) != old:
                raise ValueError("File changed during update: " + name)
            replace_file(dest, new)
            updated.append((dest, old))
        journal["complete"] = True
        write_json(backup / "ROLLBACK.json", journal)
    except BaseException:
        for dest, old in reversed(updated):
            replace_file(dest, old)
        raise
    return {"applied": [name for name, _, _ in ready], "retained": retained,
            "backup": str(backup)}


def rollback(backup, target, database=False):
    backup, target = Path(backup), Path(target)
    journal = json.loads(clean_path(backup, "ROLLBACK.json").read_text(encoding="utf-8"))
    if Path(journal["target"]).resolve() != target.resolve():
        raise ValueError("Backup belongs to another target")
    def recorded_hash(data):
        if journal.get("format") == 2 or data is None:
            return file_hash(data)
        return sha(normalized(data))

    restore = []
    for name, entry in journal["files"].items():
        dest = source_path(target, name)
        current = recorded_hash(dest.read_bytes()) if dest.exists() else None
        if current == entry["before"]:
            continue
        if current != entry["after"]:
            raise ValueError("Destination changed after update: " + name)
        saved = source_path(backup / "original", name)
        original = saved.read_bytes() if entry["before"] is not None else None
        if recorded_hash(original) != entry["before"]:
            raise ValueError("Damaged backup: " + name)
        restore.append((dest, original))
    snapshot = clean_path(backup, "database.sqlite3")
    if database and snapshot.is_file():
        db = clean_path(target, ".harness/runs.sqlite3")
        if db.exists():
            archived = clean_path(backup, "database-before-rollback.sqlite3")
            if archived.exists():
                raise ValueError("The current database has already been archived in this backup")
            backup_db(db, archived)
        backup_db(snapshot, db)
    for dest, original in restore:
        replace_file(dest, original)
    return {"restored": len(restore)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build", help="Create numbered parts from two Git commits on the maintainer machine")
    for name in ("repo", "base", "revision", "out"):
        create.add_argument(name)
    expand = commands.add_parser("unpack", help="Validate and expand one pasted update text into a new folder")
    expand.add_argument("source", type=Path)
    expand.add_argument("out", type=Path)
    for command in ("preview", "stage", "apply", "rollback"):
        cmd = commands.add_parser(command)
        cmd.add_argument("bundle" if command != "rollback" else "backup", type=Path)
        cmd.add_argument("target", type=Path)
        if command != "rollback":
            cmd.add_argument("--merge-dir", type=Path, required=command == "stage",
                             help="Private folder holding the conflict copies and their reviewed resolutions")
        if command == "apply":
            cmd.add_argument("--backup", type=Path, required=True)
            cmd.add_argument("--merged", default=[], action="append", metavar="PATH",
                             help="Confirm a resolution in the staging folder (repeat per conflict)")
        if command in ("apply", "rollback"):
            cmd.add_argument("--database", action="store_true", help="Snapshot or restore a stopped Agentlab SQLite store")
    args = cli.parse_args()
    try:
        if args.command == "build":
            build(args.repo, args.base, args.revision, args.out)
            return
        if args.command == "unpack":
            result = unpack(args.source, args.out)
        elif args.command == "preview":
            result = preview(args.bundle, args.target, args.merge_dir)
        elif args.command == "stage":
            result = stage(args.bundle, args.target, args.merge_dir)
        elif args.command == "apply":
            result = apply(args.bundle, args.target, args.backup, args.merged, args.database, args.merge_dir)
        else:
            result = rollback(args.backup, args.target, args.database)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, KeyError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        cli.exit(1, f"Transfer failed: {exc}\n")


if __name__ == "__main__":
    main()
