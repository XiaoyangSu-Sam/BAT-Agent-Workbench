"""Full-document editor operations, sharing the agent's file and conflict rules."""
import os
import tempfile
import uuid
from pathlib import Path
import yaml
from .config import read_yaml
from .errors import HarnessError
from .runtime.files import FileTools
from .runtime.paths import inside, text_file, digest, linked, sensitive


def directory_page(folder, root, offset):
    """List immediate children. The folder picker exposes directory names only."""
    entries = []
    try:
        with os.scandir(folder) as children:
            for child in children:
                path = Path(child.path)
                if sensitive(child.name) or linked(path):
                    continue
                is_dir = child.is_dir(follow_symlinks=False)
                if not is_dir and (root is None or not child.is_file(follow_symlinks=False)):
                    continue
                entries.append({"name": child.name, "kind": "directory" if is_dir else "file",
                                "path": path.relative_to(root).as_posix() if root else str(path)})
    except OSError as exc:
        raise HarnessError("folder_unavailable", "This folder cannot be listed. Check its location and permissions.", "workspace") from exc
    entries.sort(key=lambda entry: (entry["kind"] != "directory", entry["name"].casefold(), entry["name"]))
    end = offset + 200
    return {"entries": entries[offset:end], "next_offset": end if end < len(entries) else None}


def workspace_directory(root, path, offset):
    folder = inside(root, path, True)
    if not folder.is_dir():
        raise HarnessError("not_directory", "Choose a workspace directory.", "workspace")
    relative = folder.relative_to(root)
    return {"path": relative.as_posix(), "parent": relative.parent.as_posix() if folder != root else None,
            **directory_page(folder, root, offset)}


def existing_folder(path):
    target = Path(path).expanduser()
    if not target.is_absolute() or not target.is_dir():
        raise HarnessError("invalid_workspace", "Enter the absolute path of an existing folder.", "configuration")
    return target.resolve()


def workspace_folders(path, offset):
    folder = existing_folder(path)
    drives = []
    if os.name == "nt":
        if hasattr(os, "listdrives"):
            drives = os.listdrives()
        else:  # Python 3.11 on Windows.
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drives = [f"{chr(65 + n)}:\\" for n in range(26) if mask & (1 << n)]
    return {"path": str(folder), "parent": str(folder.parent) if folder != folder.parent else None,
            "drives": drives, **directory_page(folder, None, offset)}


def read_document(settings, path):
    target = inside(settings.workspace, path, True)
    data, content = text_file(target)
    return {"path": target.relative_to(settings.workspace).as_posix(),
            "content": content, "sha256": digest(data), "bytes": len(data),
            "bom": data.startswith(b'\xef\xbb\xbf'),
            "line_ending": "CRLF" if b'\r\n' in data and b'\n' not in data.replace(b'\r\n', b'') else "LF"}


def save_document(settings, path, content, expected_sha256):
    result = FileTools(settings.workspace, settings.state_dir).write_file(path, content, expected_sha256)
    return {**read_document(settings, path), "change_id": result["change_id"]}


def open_workspace(settings, path):
    target = existing_folder(path)
    if target == settings.workspace:
        return settings.public()
    file = settings.root / "config/execution.yaml"
    values = read_yaml(file)
    values["workspace_root"] = str(target)
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent, delete=False) as out:
        yaml.safe_dump(values, out, sort_keys=False)
        temp = out.name
    try:
        os.replace(temp, file)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    settings.execution.workspace_root = str(target)
    settings.workspace_revision = uuid.uuid4().hex
    return settings.public()
