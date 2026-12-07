"""Find browser runtime evidence without running a workspace launcher."""
import asyncio
import json
import os
import re
import sys
from itertools import islice
from pathlib import Path

from .errors import HarnessError
from .runtime.paths import inside, text_file, walk


PLAYWRIGHT = "playwright>=1.48,<2"
LAUNCHERS = {".cmd", ".bat", ".ps1", ".sh"}
PYTHON_COMMAND = re.compile(
    r"""^[ \t]*@?(?:call[ \t]+|&[ \t]*)?(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s"'&|;]+))[ \t]+""", re.I | re.M)
UV_RUN = re.compile(r"^[ \t]*(?:@|&[ \t]+)?uv(?:\.exe)?[ \t]+run\b([^\r\n]*)", re.I | re.M)
UV_PROJECT = re.compile(r"""(?:^|\s)--project(?:=|\s+)(?:"([^"]+)"|'([^']+)'|(\S+))""")


def launcher_candidates(path, root):
    if path.stat().st_size > 64_000:
        return
    _, body = text_file(inside(root, path, True))
    for match in PYTHON_COMMAND.finditer(body):
        command = next(value for value in match.groups() if value is not None)
        if command.lower().startswith("%~dp0"):
            command = str(path.parent / command[5:].lstrip("/\\"))
        executable = Path(command)
        if executable.name.lower() not in {"python", "python3", "python.exe"}:
            continue
        if not executable.is_absolute() and executable.parent == Path("."):
            continue  # Bare python depends on the caller's environment.
        if executable.is_absolute():
            yield executable
        elif ".venv" in executable.parts:
            yield path.parent / executable
    for match in UV_RUN.finditer(body):
        project = UV_PROJECT.search(match.group(1))
        folder = path.parent
        if project:
            folder /= next(value for value in project.groups() if value is not None)
        yield folder / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def discover_browser_runtimes(files, skill_roots, app):
    found = {}
    inspected = []

    def offer(executable, source):
        path = Path(os.path.abspath(executable))
        if not str(path).startswith(("\\\\", "//")) and path.is_file():
            found.setdefault(path, source)

    if app:
        offer(*app)
    sources = [(files.root, files.visible(files.root))]
    sources.extend((root, walk(root)) for root in skill_roots if not root.is_relative_to(files.root))
    paths = ((root, path) for root, entries in sources for path in entries)
    for root, path in islice(paths, 2500):
        if path.suffix.lower() not in LAUNCHERS and path.name != "SKILL.md":
            continue
        try:
            inspected.append(str(path.relative_to(root)))
            for executable in islice(launcher_candidates(path, root), 8):
                offer(executable, str(path))
        except (OSError, ValueError, HarnessError):
            pass
        if len(inspected) >= 40 or len(found) >= 4:
            break
    return found, inspected


class BrowserRuntimeRecovery:
    """Per-turn offers bound to the original open request and its approval card."""

    def __init__(self, files, skill_roots, processes):
        self.files, self.skill_roots, self.processes = files, skill_roots, processes
        self.pending = None
        self.sources = {}
        self.inspected = []
        self.tried = set()
        self.target = None
        self.url = None
        self.install_attempted = False

    def validate(self, args):
        if ("browser_python" in args or "install_dependency" in args) and args != self.pending:
            raise HarnessError("browser_runtime_unavailable", "Use the runtime offered for this failed page request.", "browser")

    def next_attempt(self, calls):
        if not self.pending or not calls:
            return self.pending
        if len(calls) == 1 and calls[0]["function"]["name"] in {"browser_use_open", "computer_open"}:
            try:
                requested = json.loads(calls[0]["function"]["arguments"])
            except (TypeError, ValueError):
                return None
            if requested == self.target or requested == {"url": self.url}:
                return self.pending
        return None

    async def failed(self, error, target, url, app, args):
        if self.url != url:
            self.sources, self.inspected = await asyncio.to_thread(discover_browser_runtimes, self.files, self.skill_roots, app)
            self.tried.clear()
            self.target = target
            self.url = url
        self.pending = None
        actual = Path(error.details.get("interpreter") or sys.executable)
        self.tried.update((actual, Path(sys.executable)))
        if args.get("browser_python"):
            self.tried.add(Path(args["browser_python"]))
        for python, source in self.sources.items():
            if python in self.tried:
                continue
            self.pending = {"url": url, "browser_python": str(python)}
            reason = f"Found a Python launch command in {source}. Approve testing {python} and opening the original page?"
            break
        else:
            # Install only into the service's virtual environment, using its existing pip configuration.
            if sys.prefix != sys.base_prefix and not self.install_attempted:
                self.pending = {"url": url, "browser_python": sys.executable, "install_dependency": PLAYWRIGHT}
                reason = f"Approve installing {PLAYWRIGHT} in {sys.executable} and retrying the original page?"
            else:
                reason = "Which approved browser Python should be set in config/execution.yaml before retrying this page?"
        problem = (f"Could not import Playwright in {actual}." if error.details.get("reason") == "browser_import_failed"
                   else f"The browser worker could not start in {actual}.")
        return HarnessError(error.code, f"{problem} {reason}", error.stage,
                            **error.details, inspected_launchers=self.inspected, offered_browser_retry=self.pending)

    async def install(self, python):
        self.install_attempted = True
        result = await self.processes.execute([python, "-I", "-m", "pip", "--disable-pip-version-check",
                                               "--no-input", "install", PLAYWRIGHT])
        if not result["ok"]:
            detail = result.get("stderr", "").lower()
            if result["timed_out"]:
                reason = "pip timed out. Check the installation before another attempt."
            elif "no module named pip" in detail:
                reason = "That interpreter has no pip module."
            elif "no matching distribution" in detail:
                reason = "pip could not find a compatible distribution in its configured sources."
            else:
                reason = f"pip exited with code {result['exit_code']}."
            raise HarnessError("browser_dependency_failed",
                               f"Playwright installation did not finish successfully in {python}. {reason} "
                               "Can you confirm that pip and the approved package source are available in that environment?",
                               "browser", exit_code=result["exit_code"], timed_out=result["timed_out"])
