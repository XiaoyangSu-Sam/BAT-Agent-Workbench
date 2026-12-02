"""Evidence for the project files a team can inspect through Agentlab."""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .errors import HarnessError
from .runtime.paths import sensitive


def snapshot(root):
    files = {}

    def unavailable(exc):
        raise exc

    try:
        for folder, dirs, names in os.walk(root, onerror=unavailable, followlinks=False):
            base = Path(folder)
            dirs[:] = [name for name in dirs if not sensitive(name) and not _link(base / name)]
            for name in names:
                path = base / name
                if sensitive(name) or _link(path) or not stat.S_ISREG(path.stat().st_mode):
                    continue
                with path.open("rb") as stream:
                    files[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise HarnessError("revision_unavailable", "Could not read a stable project snapshot. Check the workspace and retry.", "team") from exc
    manifest = json.dumps(files, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(manifest.encode()).hexdigest(), files


def _link(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def changed_files(before, after):
    return {name: {"before": before.get(name), "after": after.get(name)}
            for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)}


def test_runner(name, args):
    if name != "run_command" or not args.get("argv"):
        return None
    argv = args["argv"]
    executable = Path(argv[0].replace("\\", "/")).name.lower().removesuffix(".exe")
    if executable in ("pytest", "py.test"):
        return "pytest"
    if re.fullmatch(r"py|pythonw?(?:\d+(?:\.\d+)*)?|pypy\d*", executable):
        options = iter(argv[1:])
        for option in options:
            if not option.startswith("-") or option in ("-", "--"):
                break
            if option == "--check-hash-based-pycs":
                next(options, None)
                continue
            # Python permits combined switches and inline values, such as -Imunittest or -Wignore.
            argument = re.fullmatch(r"-[bBdEhiIOPqRsStuUvVx]*([cmWX])(.*)", option)
            if argument:
                flag, inline = argument.groups()
                if flag == "c":
                    break
                value = inline or next(options, None)
                if flag == "m":
                    return value if value in ("unittest", "pytest") else None
    return None


def passed_tests(runner, result):
    if not result.get("ok") or result.get("exit_code") != 0 or result.get("timed_out"):
        return 0
    output = result.get("stdout", "") + "\n" + result.get("stderr", "")
    if runner == "pytest":
        for line in reversed(output.splitlines()):
            summary = line.strip("= ")
            if re.search(r"\bin \d+(?:\.\d+)?s(?:\s+\([^)]*\))?$", summary):
                if re.search(r"(?:^|, )[1-9]\d* (?:failed|errors?)\b", summary):
                    return 0
                passed = re.search(r"(?:^|, )(\d+) passed\b", summary)
                return int(passed[1]) if passed else 0
        return 0
    summaries = re.findall(r"(?m)^Ran (\d+) tests? in [^\r\n]+\r?\n\s*OK(?: \(([^)\r\n]*)\))?\s*$", output)
    if not summaries:
        return 0
    count, outcomes = summaries[-1]
    excluded = sum(int(n) for n in re.findall(r"(?:skipped|expected failures)=(\d+)", outcomes))
    return max(0, int(count) - excluded)
