"""Record the net workspace edits observed while a BAT tool owns the mutation lock."""
import difflib
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from ..errors import HarnessError
from ..skill_import_routes import run_worker
from .paths import linked, sensitive


DIRECT = {"write_file", "edit_file", "run_jupyter_notebook_cell", "computer_download"}
LOCAL_COMMANDS = {"run_command", "run_python_script", "run_notebook", "verify_goal_project",
                  "deploy_goal_project", "retry_goal_deployment", "check_goal_health"}
SCAN = LOCAL_COMMANDS | {"create_agent", "save_agent", "write_skill_file", "install_skills"}
MAX_ENTRIES = 6000
MAX_FILES = 100
FILE_BYTES = 96_000
SNAPSHOT_BYTES = 6_000_000
PATCH_CHARS = 96_000


_SAVE_REQUEST = re.compile(r"^(?:(?:please|can you|could you|would you)\s+)*(?:create|save|write|edit|update|export)\b", re.I)
_SAVE_CLAIM = re.compile(r"^(?:[-*]\s+)?(?:I(?:'ve| have)?\s+|I've now\s+)?(?:successfully\s+)?(?:saved|created|wrote|written|updated|edited|exported)\b", re.I)
_FILE_NAME = re.compile(r"""`([^`\n]+?\.\w{1,12})`|"([^"\n]+?\.\w{1,12})"|(?<![\w/])([\w./\\-]+\.\w{1,12})(?![\w/])""")
_EXPORT_TARGET = re.compile(r"\b(?:as|into|(?<!according )to)\s+(?:(?:a|the)\s+(?:workspace\s+)?"
                            r"file(?:\s+named)?\s+)?$", re.I)


def _file_paths(matches):
    return {os.path.normcase(os.path.normpath(next(value for value in match.groups() if value)))
            for match in matches}


def observed_file_writes(store, run_id, previous_runs=()):
    confirmed = set()
    for step_run in (*previous_runs, run_id):
        receipt = store.receipt(step_run) or {}
        changed = {os.path.normcase(os.path.normpath(row["path"])): row["status"] for row in receipt.get("files", [])}
        confirmed.difference_update(changed)
        confirmed.update(path for path, status in changed.items() if status in {"added", "modified"})
        for event in store.tool_results(step_run):
            if event["ok"] and event["name"] in {"write_file", "edit_file", "computer_download"} and event["result"].get("path"):
                path = os.path.normcase(os.path.normpath(event["result"]["path"]))
                if changed.get(path) not in {"deleted", "changed"}:
                    confirmed.add(path)
    return confirmed


def workspace_export_targets(prompt):
    if not _SAVE_REQUEST.match(prompt.lstrip()):
        return set()
    return _file_paths(match for match in _FILE_NAME.finditer(prompt) if _EXPORT_TARGET.search(prompt[:match.start()]))


def unconfirmed_file_claim(prompt, reply, store, run_id, *, updates=(), previous_runs=()):
    """Check a save claim against the operator's task and its connected runs."""
    if not isinstance(prompt, str) or not isinstance(reply, str):
        return []
    requests = [text.partition("\n\n[Workspace context]\n")[0] for text in (prompt, *updates)]
    if not any(_SAVE_REQUEST.match(text.lstrip()) for text in requests):
        return []

    # Only evaluate assertions in the reply's prose, outside quoted examples and code.
    claimed = set()
    for prose in reply.split("```")[::2]:
        for line in prose.splitlines():
            if _SAVE_CLAIM.match(line.lstrip()):
                claimed.update(_file_paths(_FILE_NAME.finditer(line)))
    targets = _file_paths(_FILE_NAME.finditer("\n".join(requests))) & claimed
    return sorted(targets - observed_file_writes(store, run_id, previous_runs)) if targets else []


@dataclass(frozen=True)
class Version:
    identity: tuple
    text: str | None


def same(a, b):
    return a is b or (a is not None and b is not None and a.identity == b.identity)


def version(path, budget):
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or linked(path):
        return None
    if info.st_size <= min(FILE_BYTES, budget[0]):
        with path.open("rb") as stream:
            data = stream.read(FILE_BYTES + 1)
        budget[0] -= len(data)
        if len(data) <= FILE_BYTES:
            try:
                text = data.decode("utf-8-sig") if b"\0" not in data else None
            except UnicodeDecodeError:
                text = None
            return Version(("sha256", hashlib.sha256(data).digest()), text)
    return Version(("stat", info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino), None)


def snapshot(files, single=None):
    root = Path(files.root)
    result, budget = {}, [SNAPSHOT_BYTES]
    complete = True

    def read(path):
        if files.access is None or files.access(path, False):
            item = version(path, budget)
            if item is not None:
                result[path.relative_to(root).as_posix()] = item

    def unavailable(_):
        nonlocal complete
        complete = False

    if single is not None:
        try:
            read(files.target(single))
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError, HarnessError):
            complete = False
        return result, complete
    count = 0
    for base, dirs, names in os.walk(root, onerror=unavailable, followlinks=False):
        try:
            dirs[:] = sorted(d for d in dirs if not sensitive(d) and not linked(Path(base, d)))
            count += 1
            for name in sorted(names):
                if sensitive(name):
                    continue
                count += 1
                if count > MAX_ENTRIES:
                    return result, False
                try:
                    read(Path(base, name))
                except OSError:
                    complete = False
            if count > MAX_ENTRIES:
                return result, False
        except OSError:
            dirs.clear()
            complete = False
    return result, complete


def describe(path, old, new, allowance):
    kind = "added" if old is None else "deleted" if new is None else "modified"
    row = {"path": path, "status": kind, "added": None, "removed": None}
    a, b = (old.text if old else ""), (new.text if new else "")
    if a is None or b is None:
        row["detail"] = "Line counts are unavailable for a binary, large or unsampled file."
        return row
    a, b = a.splitlines(keepends=True), b.splitlines(keepends=True)
    ops = difflib.SequenceMatcher(None, a, b).get_opcodes()
    row["added"] = sum(j2 - j1 for tag, _, _, j1, j2 in ops if tag != "equal")
    row["removed"] = sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag != "equal")
    if not row["added"] and not row["removed"]:
        row["detail"] = "The file or its encoding changed without a text-line change."
        return row
    # Normalize separators only for display. Counts above retain final-newline and EOL changes.
    patch = difflib.unified_diff(a, b, fromfile="a/" + path if old else "/dev/null",
                                 tofile="b/" + path if new else "/dev/null", lineterm="")
    parts, used = [], 0
    for line in patch:
        line = line.rstrip("\r\n") + "\n"
        room = allowance - used
        if len(line) > room:
            parts.append(line[:room])
            row["detail"] = "Diff preview is truncated. Counts cover the full text."
            break
        parts.append(line)
        used += len(line)
    row["diff"] = "".join(parts)
    return row


class TurnChanges:
    def __init__(self, files, save, previous=None):
        self.files, self.save = files, save
        self.edits = {}
        self.mixed = set()
        self.previous = {row["path"]: row for row in (previous or {}).get("files", [])}
        self.partial = bool((previous or {}).get("partial"))
        self.commands = bool((previous or {}).get("commands"))
        self.retained = 0

    async def observe(self, name, args, invoke):
        if name not in DIRECT | SCAN:
            return await invoke()
        single = args.get("path") if name in DIRECT else None
        before, before_ok = await run_worker(snapshot, self.files, single)
        self.commands |= name in LOCAL_COMMANDS
        # A hard shutdown can prevent the final comparison. Keep the last known results with that fact.
        self.save({**(await run_worker(self.report)), "partial": True})
        try:
            return await invoke()
        finally:
            after, after_ok = await run_worker(snapshot, self.files, single)
            self.partial |= not (before_ok and after_ok)
            for path in sorted(before.keys() | after.keys()):
                old, new = before.get(path), after.get(path)
                if same(old, new) or (old is None and not before_ok) or (new is None and not after_ok):
                    continue
                if old and new and old.identity[0] != new.identity[0]:
                    # Scan budget may have switched this file between hash and metadata sampling.
                    self.partial = True
                    continue
                if path in self.previous:
                    self.previous.pop(path)
                    self.mixed.add(path)
                    self.partial = True
                if path in self.edits:
                    start, last = self.edits[path]
                    if not same(last, old):
                        self.mixed.add(path)
                        self.partial = True
                    old = start
                    self.retained -= sum(len(v.text or "") for v in (start, last) if v)
                elif len(self.edits) + len(self.previous) >= MAX_FILES:
                    self.partial = True
                    continue
                if same(old, new) and path not in self.mixed:
                    self.edits.pop(path, None)
                    continue
                pair = []
                for item in (old, new):
                    if item and item.text is not None:
                        if self.retained + len(item.text) > SNAPSHOT_BYTES:
                            item = Version(item.identity, None)
                        else:
                            self.retained += len(item.text)
                    pair.append(item)
                self.edits[path] = tuple(pair)
            self.save(await run_worker(self.report))

    def report(self):
        rows = list(self.previous.values())
        room = max(0, PATCH_CHARS - sum(len(row.get("diff", "")) for row in rows))
        for path, (old, new) in sorted(self.edits.items()):
            if path in self.mixed:
                row = {"path": path, "status": "changed", "added": None, "removed": None,
                       "detail": "The file changed between observed operations. A combined diff cannot be attributed to this turn."}
            else:
                row = describe(path, old, new, min(room, 16000))
            room -= len(row.get("diff", ""))
            rows.append(row)
        return {"workspace": str(self.files.root), "files": rows, "partial": self.partial, "commands": self.commands}
