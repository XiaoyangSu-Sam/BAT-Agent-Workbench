import hashlib
import json
import shutil
import subprocess
import tomllib
import zipfile

import pytest

from agent_harness import __version__
from scripts import package_migration as migration
from scripts import package_release as release


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    for name, contents in {
        "pyproject.toml": '[project]\nversion = "1.0"\n',
        "agent_harness/__main__.py": "",
        "scripts/check_environment.py": "",
        "AGENTS.md": "Public guide",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents.encode())
    manifest = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in root.rglob("*") if path.is_file()}
    (root / release.MANIFEST).write_text(json.dumps(manifest))
    return root


def test_package_verifies_reviewed_files_and_ignores_local_additions(source):
    (source / "docs").mkdir()
    (source / "docs/draft.md").write_text("Private draft")
    (source / "AGENTS.md").write_text("Local instructions")
    with pytest.raises(ValueError, match="integrity"):
        release.package(source)
    (source / "AGENTS.md").write_bytes(b"Public guide")
    with zipfile.ZipFile(release.package(source)) as archive:
        assert "BAT-Agent/docs/draft.md" not in archive.namelist()
        assert archive.read("BAT-Agent/AGENTS.md") == b"Public guide"


@pytest.mark.skipif(not shutil.which("git"), reason="Maintainer workflow requires Git")
def test_refresh_uses_staged_bytes_and_only_named_additions(source):
    def git(*args):
        subprocess.run(["git", "-C", str(source), *args], check=True, capture_output=True)

    git("init")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Seed")
    (source / "docs").mkdir()
    (source / "docs/guide.md").write_bytes(b"Reviewed guide")
    (source / "docs/draft.md").write_bytes(b"Unlisted draft")
    (source / "config").mkdir()
    (source / "config/model.yaml").write_bytes(b"local")
    git("add", ".")
    (source / "docs/guide.md").write_bytes(b"Working draft")
    before = (source / release.MANIFEST).read_bytes()
    with pytest.raises(ValueError, match="Invalid release"):
        release.refresh_manifest(source, ["config/model.yaml"])
    assert (source / release.MANIFEST).read_bytes() == before
    manifest = release.refresh_manifest(source, ["docs/guide.md"])
    assert manifest["docs/guide.md"] == hashlib.sha256(b"Reviewed guide").hexdigest()
    assert "docs/draft.md" not in manifest
    assert "config/model.yaml" not in manifest
    with pytest.raises(ValueError, match="integrity"):
        release.package(source)


def test_migration_stages_include_the_public_v0111_baseline():
    stages = {name: (start, end) for name, start, end in migration.BASES}
    assert stages["M7"] == ("v0.10.1", "v0.11.0")
    assert stages["M8"] == ("v0.11.0", "v0.11.1")
    assert stages["M9"] == ("v0.11.1", "v0.11.2")
    assert stages["M10"] == ("v0.11.2", "v0.11.3")
    assert stages["M11"] == ("v0.11.3", migration.V0114_COMMIT)
    assert stages["M12"] == (migration.V0114_COMMIT, "v0.12.0")
    assert stages["M13"] == ("v0.12.0", "v0.13.0")
    assert stages["M14"] == ("v0.13.0", "v0.13.1")
    assert stages["M15"] == ("v0.13.1", "v0.13.2")
    assert stages["M16"] == ("v0.13.2", "v0.13.3")
    assert stages["M17"] == ("v0.13.3", "v0.13.4")
    assert stages["M18"] == ("v0.13.4", None)
    for previous, following in zip(migration.BASES, migration.BASES[1:]):
        assert previous[2] == following[1]
    assert migration.BASES[-1][2] is None


def test_release_metadata_points_to_the_same_local_package():
    root = release.ROOT
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    locked = next(package for package in lock["package"] if package["name"] == project["name"])
    assert project["version"] == locked["version"] == __version__ == migration.VERSION
    guide = root / "docs" / "updates" / f"v{migration.VERSION}.md"
    web = json.loads((root / "web" / "package.json").read_text(encoding="utf-8"))
    web_lock = json.loads((root / "web" / "package-lock.json").read_text(encoding="utf-8"))
    assert web["version"] == web_lock["version"] == web_lock["packages"][""]["version"] == migration.VERSION
    prompt = (guide.parent / "local-copilot.txt").read_text(encoding="utf-8").strip()
    assert migration.ARCHIVE_NAME in guide.read_text(encoding="utf-8")
    assert migration.ARCHIVE_NAME in prompt
    assert prompt in (root / "COPILOT_SETUP.md").read_text(encoding="utf-8")
