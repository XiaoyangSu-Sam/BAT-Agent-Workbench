"""Build the maintainer's transfer ZIP or verify an extracted copy using local files."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import zipfile


# This accepted intermediate source is available in the release history by commit.
V0114_COMMIT = "0ea392bf04e002f396b1400977d907014ed6b3d8"


BASES = (
    ("v076", "v0.7.5", "v0.7.6"),
    ("v077", "v0.7.6", "v0.7.7"),
    ("M0", "v0.7.7", "7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef"),
    ("M1", "7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef", "ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74"),
    ("M2", "ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74", "v0.8.0"),
    ("M3", "v0.8.0", "v0.8.1"),
    ("M4", "v0.8.1", "v0.9.0"),
    ("M5", "v0.9.0", "2902ba16b0f9aa340d262eb7674e7051354ed258"),
    ("M6", "2902ba16b0f9aa340d262eb7674e7051354ed258", "v0.10.1"),
    ("M7", "v0.10.1", "v0.11.0"),
    ("M8", "v0.11.0", "v0.11.1"),
    ("M9", "v0.11.1", "v0.11.2"),
    ("M10", "v0.11.2", "v0.11.3"),
    ("M11", "v0.11.3", V0114_COMMIT),
    ("M12", V0114_COMMIT, "v0.12.0"),
    ("M13", "v0.12.0", "v0.13.0"),
    ("M14", "v0.13.0", "v0.13.1"),
    ("M15", "v0.13.1", "v0.13.2"),
    ("M16", "v0.13.2", "v0.13.3"),
    ("M17", "v0.13.3", "v0.13.4"),
    ("M18", "v0.13.4", None),
)
VERSION = "0.13.5"
ARCHIVE_NAME = "BAT-Agent-migration-v" + VERSION + ".zip"
INDEX = "LOCAL-PACKAGE.json"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify(folder):
    folder = Path(folder).resolve(strict=True)
    index = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    if index.get("version") != VERSION or not isinstance(index.get("files"), dict):
        raise ValueError("Invalid local package index.")
    expected = index["files"]
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    if actual != set(expected) | {INDEX}:
        raise ValueError("Unexpected or missing package files.")
    for name, wanted in expected.items():
        member = folder / name
        if not member.resolve(strict=True).is_relative_to(folder) or digest(member.read_bytes()) != wanted:
            raise ValueError("Package checksum mismatch: " + name)
    return {"version": VERSION, "revision": index["revision"], "verified_files": len(expected)}


def git_source(repo, ref):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])
    commit = git("rev-parse", "--verify", ref + "^{commit}").decode("ascii").strip()
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit))) as archive:
        manifest = json.loads(archive.read("SOURCE-MANIFEST.json"))
        files = {name: archive.read(name) for name in manifest}
        for name, raw in files.items():
            if digest(raw) != manifest[name]:
                raise ValueError("Committed source manifest mismatch: " + ref + ":" + name)
        files["SOURCE-MANIFEST.json"] = archive.read("SOURCE-MANIFEST.json")
    return commit, files


def build(repo, revision, output):
    if __package__:
        from . import portable_update
    else:
        import portable_update
    output = Path(output).resolve()
    output.mkdir(exist_ok=True, parents=True)
    archive = output / ARCHIVE_NAME
    checksum = output / (ARCHIVE_NAME + ".sha256")
    if archive.exists() or checksum.exists():
        raise ValueError("Choose an output folder without a previous package.")
    commit, final = git_source(repo, revision)
    version_file = final["agent_harness/__init__.py"].decode("utf-8").strip()
    if version_file != '__version__ = "' + VERSION + '"':
        raise ValueError("The specified revision has a different Agent Lab version.")
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        root = Path(scratch) / "package"
        root.mkdir()
        payload = {"START-HERE.md": final[f"docs/updates/v{VERSION}.md"],
                   "COPILOT.txt": final["docs/updates/local-copilot.txt"],
                   "package_tools.py": final["scripts/package_migration.py"],
                   "portable_update.py": final["scripts/portable_update.py"]}
        for name, raw in final.items():
            portable_update.source_path(root, name)
            payload["reference/" + name] = raw
        current_sha, current = git_source(repo, BASES[0][1])
        stages = []
        inventory = ["Agent Lab v" + VERSION + " local update", "A = added, M = modified, D = deleted"]
        for name, base, end in BASES:
            target_sha, target = git_source(repo, end) if end else (commit, final)
            changes = {key: (current.get(key), target.get(key)) for key in current.keys() | target.keys()
                       if current.get(key) != target.get(key)}
            inventory.extend(["", f"{name}  {current_sha} -> {target_sha}"])
            for path in sorted(changes):
                change = "A" if path not in current else "D" if path not in target else "M"
                inventory.append(f"{change}  {path}")
            portable_update.write_bundle(root / "stages" / name, current_sha, target_sha, changes)
            stages.append({"stage": name, "from": base, "base": current_sha, "revision": target_sha,
                           "files": len(changes)})
            current_sha, current = target_sha, target
        payload["CHANGES.txt"] = ("\n".join(inventory) + "\n").encode("utf-8")
        for name, raw in payload.items():
            path = root.joinpath(*PurePosixPath(name).parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        files = {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file()}
        index = {"version": VERSION, "revision": commit, "stages": stages, "files": files}
        (root / INDEX).write_bytes((json.dumps(index, indent=2, sort_keys=True) + "\n").encode())
        verify(root)
        temporary = Path(scratch) / ARCHIVE_NAME
        with zipfile.ZipFile(temporary, "x") as zipped:
            for name in sorted([INDEX, *files]):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                zipped.writestr(info, (root / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(temporary) as zipped:
            if zipped.testzip() is not None or len(zipped.namelist()) != len(files) + 1:
                raise ValueError("Archive verification failed.")
        temporary.rename(archive)
    checksum.write_bytes((digest(archive.read_bytes()) + "  " + archive.name + "\n").encode("ascii"))
    return {"archive": str(archive), "sha256": digest(archive.read_bytes()), "revision": commit, "stages": stages}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    local = commands.add_parser("verify")
    local.add_argument("folder", type=Path)
    maintainer = commands.add_parser("build")
    maintainer.add_argument("repo", type=Path)
    maintainer.add_argument("revision")
    maintainer.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.folder) if args.action == "verify" else build(args.repo, args.revision, args.output)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Package check failed: {exc}\n")


if __name__ == "__main__":
    main()
