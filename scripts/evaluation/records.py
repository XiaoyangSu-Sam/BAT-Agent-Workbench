"""Plain-text attempt records, case integrity and portable workspace snapshots."""
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
from datetime import datetime, timezone
import uuid


PACK = Path(__file__).resolve().parent
FORMAT = "bat-offline-coding-v1"
AIDER_REVISION = "7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f"
SOURCES = ("bat-general", "bat-coding", "bat-team", "copilot-ide")
GROUPS = ("aider-polyglot-python", "multifile-regressions")
PROMPT = (
    "Read TASK.md and inspect the starter files in this workspace. Complete the task in "
    "the working files using Python 3.11 and its standard library. You may write and run "
    "your own checks. Use only this workspace and the supplied task description. "
    "Finish by briefly summarizing the changes and the checks you ran."
)
METADATA_FILES = {"ATTEMPT.json", "TASK.md"}
IGNORED_DIRS = {".git", ".vscode", ".idea", ".pytest_cache", ".ruff_cache", "__pycache__"}
MAX_FILES = 128
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 4 * MAX_FILE_BYTES
MAX_RECORD_BYTES = 8 * MAX_TOTAL_BYTES


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=True, allow_nan=False,
                             separators=(",", ":")).encode("ascii"))


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def safe_path(path):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        check(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
              "Links and reparse points are not supported.")
    return path


def disjoint(left, right):
    check(not (left.is_relative_to(right) or right.is_relative_to(left)),
          "Use separate directories for the pack, workspace, attempt and reports.")


def portable_name(name):
    check(isinstance(name, str) and 0 < len(name) <= 220, "Invalid relative file name.")
    parts = name.split("/")
    for part in parts:
        check(part not in {"", ".", ".."} and len(part) <= 120
              and not re.search(r'[<>:"\\|?*\x00-\x1f]', part)
              and not part.endswith((" ", ".")) and not PureWindowsPath(part).is_reserved(),
              "Invalid relative file name.")
    return name


def checked_bytes(path, limit):
    path = safe_path(path)
    info = path.stat()
    check(stat.S_ISREG(info.st_mode) and info.st_size <= limit, "Invalid or oversized file.")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    check(len(data) <= limit, "File exceeded its transfer limit.")
    return data


def read_json(path, limit=MAX_RECORD_BYTES):
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs), "Duplicate keys in JSON record.")
        return result
    return json.loads(checked_bytes(path, limit).decode("utf-8"), object_pairs_hook=unique)


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def save_sealed(folder, filename, data):
    # Atomic publication also prevents a second start or capture from replacing the first.
    target = folder / filename
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp) / "record"
        write_json(staged, {"data": data, "sha256": fingerprint(data)})
        lock = folder / (filename + ".lock")
        lock.mkdir()
        try:
            check(not target.exists(), filename + " already exists.")
            os.replace(staged, target)
        finally:
            lock.rmdir()


def load_sealed(path):
    record = read_json(path)
    check(isinstance(record, dict) and isinstance(record.get("data"), dict)
          and record.get("sha256") == fingerprint(record["data"]), "Record fails its SHA256 check.")
    return record["data"]


def catalog():
    return read_json(PACK / "catalog.json")


def load_case(slug):
    item = catalog().get(slug)
    check(item is not None, "Unknown case.")
    check(item["group"] in GROUPS and type(item["tests"]) is int and item["tests"] > 0,
          "Invalid case catalog or empty verifier.")
    base = PACK / "cases" / item["group"] / portable_name(slug)
    blobs = {}
    for name, expected in item["files"].items():
        data = checked_bytes(base / portable_name(name), MAX_FILE_BYTES).replace(b"\r\n", b"\n")
        check(digest(data) == expected, "Pinned case file fails its SHA256 check: " + name)
        blobs[name] = data
    starter = {name.removeprefix("starter/"): data.decode("utf-8") for name, data in blobs.items()
               if name.startswith("starter/")}
    check(starter and "instructions.md" in blobs and "checks.py" in blobs, "Incomplete pinned case.")
    return item, blobs["instructions.md"], starter, blobs["checks.py"]


def load_plan(attempt):
    plan = load_sealed(safe_path(attempt) / "plan.json")
    check(plan["format"] == FORMAT and plan["source"] in SOURCES
          and isinstance(plan["id"], str) and re.fullmatch(r"[a-f0-9]{32}", plan["id"])
          and type(plan["trial"]) is int and plan["trial"] >= 1, "Invalid attempt identity.")
    item, instructions, starter, verifier = load_case(plan["case"])
    check(plan["case_sha256"] == fingerprint(item) and plan["group"] == item["group"]
          and plan["prompt_sha256"] == digest(PROMPT.encode()), "Case or prompt changed since preparation.")
    check(checked_bytes(Path(attempt) / "prompt.txt", MAX_FILE_BYTES).replace(b"\r\n", b"\n") == (PROMPT + "\n").encode(),
          "The common prompt file was changed or transferred incorrectly.")
    return plan, instructions, starter, verifier


def marker(plan):
    return {"format": FORMAT, "attempt_id": plan["id"], "plan_sha256": fingerprint(plan)}


def prepare(args):
    workspace, attempt = safe_path(args.workspace), safe_path(args.attempt)
    disjoint(workspace, attempt)
    for path in (workspace, attempt):
        disjoint(path, PACK)
        check(not path.exists(), "Workspace and attempt paths must both be new.")
    if (PACK.parent.parent / "agent_harness").is_dir():
        disjoint(workspace, PACK.parent.parent)
    item, instructions, starter, _ = load_case(args.case)
    plan = {"format": FORMAT, "id": uuid.uuid4().hex, "source": args.source, "case": args.case,
            "group": item["group"], "trial": args.trial, "case_sha256": fingerprint(item),
            "prompt_sha256": digest(PROMPT.encode()), "prepared_utc": utc_now(),
            "budget_seconds": args.budget_seconds, "token_budget": args.token_budget,
            "user_prompt_budget": 1}
    workspace.parent.mkdir(parents=True, exist_ok=True)
    attempt.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=workspace.parent) as wtmp, tempfile.TemporaryDirectory(
        dir=attempt.parent
    ) as atmp:
        candidate, control = Path(wtmp) / "candidate", Path(atmp) / "control"
        candidate.mkdir()
        control.mkdir()
        for name, content in starter.items():
            write_text(candidate / name, content)
        (candidate / "TASK.md").write_bytes(instructions)
        write_json(candidate / "ATTEMPT.json", marker(plan))
        write_text(control / "prompt.txt", PROMPT + "\n")
        save_sealed(control, "plan.json", plan)
        control.rename(attempt)
        try:
            candidate.rename(workspace)
        except OSError:
            attempt.rename(control)
            raise
    print(f"Candidate workspace: {workspace}\nOperator record: {attempt}\nPrompt: {attempt / 'prompt.txt'}")


def start(attempt):
    attempt = safe_path(attempt)
    plan, *_ = load_plan(attempt)
    save_sealed(attempt, "start.json", {**marker(plan), "started_utc": utc_now()})
    print("Timer started. Send the contents of prompt.txt now.")


def validate_files(files):
    check(isinstance(files, dict) and len(files) <= MAX_FILES, "Invalid file inventory.")
    names, directories = set(), {}
    total = 0
    for name, content in files.items():
        original = portable_name(name).split("/")
        parts = [part.casefold() for part in original]
        joined = "/".join(parts)
        check(parts[0] not in {s.casefold() for s in METADATA_FILES}
              and not any(p.startswith(".") or p in IGNORED_DIRS for p in parts),
              "Submission contains reserved metadata, a cache or a hidden path.")
        check(joined not in names and joined not in directories, "Colliding file or directory names.")
        for i in range(1, len(parts)):
            parent = "/".join(parts[:i])
            check(parent not in names, "Path collides with a file.")
            spelling = "/".join(original[:i])
            check(directories.setdefault(parent, spelling) == spelling, "Directory names differ only in case.")
        names.add(joined)
        check(isinstance(content, str) and "\x00" not in content, "Only UTF-8 text files are accepted.")
        length = len(content.encode("utf-8"))
        check(length <= MAX_FILE_BYTES, "Submission file is too large.")
        total += length
    check(total <= MAX_TOTAL_BYTES, "Submission exceeds the total size limit.")


def snapshot(workspace):
    files = {}
    def walk(current):
        for path in sorted(current.iterdir()):
            safe_path(path)
            if path.is_dir():
                if path.name.casefold() not in IGNORED_DIRS:
                    walk(path)
            elif current != workspace or path.name not in METADATA_FILES:
                check(len(files) < MAX_FILES, "Too many submission files.")
                check(path.stat().st_nlink <= 1, "Hard-linked submission files are not supported.")
                name = path.relative_to(workspace).as_posix()
                files[portable_name(name)] = checked_bytes(path, MAX_FILE_BYTES).decode("utf-8")
    walk(workspace)
    validate_files(files)
    return files


def changed_files(starter, files):
    return {"created": sorted(files.keys() - starter.keys()),
            "deleted": sorted(starter.keys() - files.keys()),
            "modified": sorted(name for name in starter.keys() & files.keys() if starter[name] != files[name])}


def positive(value):
    value = int(value)
    check(value > 0, "Expected a positive integer.")
    return value


def nonnegative(value):
    value = int(value)
    check(value >= 0, "Expected a nonnegative integer.")
    return value


def seconds(value):
    value = float(value)
    check(math.isfinite(value) and value >= 0, "Expected a finite nonnegative number.")
    return value


def capture(args):
    attempt, workspace = safe_path(args.attempt), safe_path(args.workspace)
    disjoint(workspace, attempt)
    plan, instructions, _, _ = load_plan(attempt)
    expected = marker(plan)
    timing = load_sealed(attempt / "start.json")
    check(all(timing.get(k) == v for k, v in expected.items()), "Timer belongs to another attempt.")
    check(read_json(workspace / "ATTEMPT.json", 1024) == expected, "Workspace belongs to another attempt.")
    check(checked_bytes(workspace / "TASK.md", MAX_FILE_BYTES).replace(b"\r\n", b"\n") == instructions,
          "Task instructions were changed or transferred incorrectly.")
    finished = utc_now()
    elapsed = (datetime.fromisoformat(finished) - datetime.fromisoformat(timing["started_utc"])).total_seconds()
    check(args.elapsed_seconds is not None or elapsed >= 0, "Clock moved backwards. Supply measured elapsed seconds.")
    usage = {"input_tokens": args.input_tokens, "output_tokens": args.output_tokens,
             "total_tokens": args.total_tokens, "tool_calls": args.tool_calls, "delegated_runs": args.delegated_runs}
    if args.input_tokens is not None and args.output_tokens is not None:
        total = args.input_tokens + args.output_tokens
        check(args.total_tokens is None or args.total_tokens == total, "Inconsistent token totals.")
        usage["total_tokens"] = total
    for label in (args.model, args.provider_error, args.run_ref, args.client_version):
        check(label is None or 0 < len(label) <= 240 and all(c.isprintable() for c in label),
              "Metadata must be a short, single-line label.")
    record = {**expected, "start_sha256": fingerprint(timing), "captured_utc": finished,
              "elapsed_seconds": elapsed if args.elapsed_seconds is None else args.elapsed_seconds,
              "elapsed_source": "wall_clock" if args.elapsed_seconds is None else "operator",
              "model": args.model, "client_version": args.client_version, "usage": usage,
              "usage_source": "operator_reported" if any(v is not None for v in usage.values()) else None,
              "run_ref": args.run_ref,
              "provider_error": args.provider_error, "stop_reason": args.stop_reason,
              "files": snapshot(workspace)}
    save_sealed(attempt, "submission.json", record)
    print(f"Frozen {len(record['files'])} files. Submission SHA256 {fingerprint(record)}")
