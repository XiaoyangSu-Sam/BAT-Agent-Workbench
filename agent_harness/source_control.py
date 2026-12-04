import asyncio
import json
import re
import shutil
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from .errors import HarnessError
from .runtime.processes import ProcessTools


_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*", re.I)
_REPO = re.compile(r"[a-z0-9_-]+/(?!\.{1,2}$)[a-z0-9_.-]+", re.I)
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")
_ISSUE_FIELDS = "title,body,state,updatedAt,comments"
_CLI_TIMEOUT = 15
_COMMENT_LIMIT = 10
_LOCAL_GIT_ENV = {"GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
                  "GIT_DIR": None, "GIT_WORK_TREE": None, "GIT_COMMON_DIR": None,
                  "GIT_INDEX_FILE": None, "GIT_CONFIG": None}


class IssueInput(BaseModel):
    reference: str = Field(min_length=1, max_length=2048)


def _issue_target(reference):
    url = urlsplit(reference)
    target = re.fullmatch(r"/([^/]+/[^/]+)/issues/([1-9][0-9]{0,9})/?", url.path)
    if url.scheme == "https" and _HOST.fullmatch(url.netloc) and target:
        repository, number = target.groups()
        if _REPO.fullmatch(repository):
            return url.netloc.lower(), repository, int(number)
    raise HarnessError("issue_reference", "Enter a GitHub issue URL or an issue number for this repository.", "source_control")


def _origin_repository(remote):
    ssh = re.fullmatch(r"[^@/\s]+@([^:/\s]+):(.+)", remote)
    if ssh:
        host, repository = ssh.groups()
    else:
        url = urlsplit(remote)
        host, repository = url.hostname or "", url.path.strip("/")
    repository = repository.removesuffix(".git")
    if _HOST.fullmatch(host) and _REPO.fullmatch(repository):
        return host.lower(), repository
    raise HarnessError("issue_origin", "The workspace origin does not identify a GitHub repository. Enter the issue URL.", "source_control")


def _git_status(raw):
    changes = []
    headers = {}
    records = iter(raw.split("\0")[:-1])
    for record in records:
        kind = record[:1]
        if kind == "#":
            key, _, value = record[2:].partition(" ")
            headers[key] = value
        elif kind == "?":
            changes.append({"path": record[2:], "index": "?", "working": "?"})
        elif kind in {"1", "2", "u"}:
            fields = record.split(" ", {"1": 8, "2": 9, "u": 10}[kind])
            index, working = fields[1]
            change = {"path": fields[-1], "index": index, "working": working}
            if kind == "2":
                change["original_path"] = next(records, None)
            changes.append(change)
    ahead, behind = map(int, headers.get("branch.ab", "+0 -0").split())
    return {"branch": headers.get("branch.head"), "head": headers.get("branch.oid"),
            "upstream": headers.get("branch.upstream"), "ahead": ahead, "behind": -behind, "changes": changes}


def _display_remotes(raw):
    rows = []
    for line in raw.splitlines():
        match = re.fullmatch(r"(\S+)\t(.+) \((fetch|push)\)", line)
        if match:
            name, url, mode = match.groups()
            # Some HTTP remotes embed authentication in the URL.
            url = re.sub(r"^([a-z][a-z0-9+.-]*://)[^/]+@", r"\1", url, flags=re.I)
            rows.append({"name": name, "url": re.split(r"[?#]", url, maxsplit=1)[0], "mode": mode})
    return rows


class SourceControl:
    def __init__(self, settings):
        execution = settings.execution.model_copy(
            update={"timeout": min(settings.execution.timeout, _CLI_TIMEOUT), "max_output_chars": 100_000}
        )
        self.process = ProcessTools(settings.workspace, execution, None)

    async def git(self, *args, failure="Git could not read the selected working tree.", overrides=()):
        executable = shutil.which("git")
        if not executable:
            raise HarnessError("git_unavailable", "Install Git and make it available on the server's PATH.", "source_control")
        argv = [executable, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
                "-c", "submodule.recurse=false", *overrides, *args]
        result = await self.process.execute(argv, env_overrides=_LOCAL_GIT_ENV)
        if not result["ok"]:
            raise HarnessError("git_read_failed", failure, "source_control")
        return result

    async def worktree_overrides(self):
        config = await self.git("config", "--null", "--name-only", "--list")
        filters = sorted({key.rpartition(".")[0] for key in config["stdout"].split("\0") if key.startswith("filter.")})
        if config["output_truncated"] or any("=" in name or "\ufffd" in name for name in filters):
            raise HarnessError("git_filter_config", "Git's content filters could not be disabled for this inspection.",
                               "source_control")
        # Working tree reads can run clean filters declared in Git configuration.
        overrides = []
        for name in filters:
            overrides.extend(["-c", f"{name}.clean=", "-c", f"{name}.smudge=",
                              "-c", f"{name}.process=", "-c", f"{name}.required=false"])
        return overrides

    async def status(self):
        root = await self.git("rev-parse", "--show-toplevel", failure="Open a folder inside a Git working tree.")
        overrides = await self.worktree_overrides()
        state = await self.git("status", "--porcelain=v2", "-z", "--branch", "--ahead-behind", "--untracked-files=all",
                               "--ignore-submodules=dirty", "--", ".", overrides=overrides)
        status = _git_status(state["stdout"])
        branches, remotes = await asyncio.gather(
            self.git("for-each-ref", "--format=%(refname:short)", "refs/heads"),
            self.git("remote", "-v"),
        )
        history = []
        if status["head"] not in (None, "(initial)"):
            log = await self.git("log", "--no-show-signature", "-n", "12", "--format=%h%x09%s")
            history = [{"id": commit, "subject": title}
                       for commit, _, title in (line.partition("\t") for line in log["stdout"].splitlines())]
        return {**status, "root": root["stdout"].rstrip("\r\n"), "history": history,
                "branches": branches["stdout"].splitlines(), "remotes": _display_remotes(remotes["stdout"]),
                "truncated": state["output_truncated"]}

    async def diff(self, staged):
        flags = ["--cached"] if staged else []
        overrides = await self.worktree_overrides()
        result = await self.git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short",
                                "--ignore-submodules=dirty", *flags, "--", ".", overrides=overrides)
        return {"diff": result["stdout"], "truncated": result["output_truncated"]}

    async def issue(self, reference):
        reference = reference.strip()
        try:
            if _NUMBER.fullmatch(reference):
                remote = await self.git("config", "--get", "remote.origin.url",
                                        failure="No origin is configured. Enter the full GitHub issue URL.")
                host, repository = _origin_repository(remote["stdout"].rstrip("\r\n"))
                number = int(reference)
            else:
                host, repository, number = _issue_target(reference)
        except ValueError as exc:
            raise HarnessError("issue_reference", "Enter a valid GitHub issue URL.", "source_control") from exc

        try:
            payload = await self.read_issue(host, repository, number)
        except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise HarnessError("issue_read_failed", "Could not read the issue. Check its URL, access and connection.",
                               "source_control") from exc
        source = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {**payload, "url": f"https://{host}/{repository}/issues/{number}",
                "repository": f"{host}/{repository}", "number": number, "source_revision": sha256(source).hexdigest()}

    async def read_issue(self, host, repository, number):
        executable = shutil.which("gh")
        if executable:
            try:
                return await self.cli_issue(executable, host, repository, number)
            except HarnessError as error:
                if host != "github.com" or error.code not in {"issue_read_failed", "process_start_failed"}:
                    raise
        if host == "github.com":
            return await _public_issue(repository, number)
        raise HarnessError("issue_auth", "Install GitHub CLI and sign in to the issue's server to read this issue.",
                           "source_control")

    async def cli_issue(self, executable, host, repository, number):
        result = await self.process.execute([
            executable, "issue", "view", str(number), "--repo", f"{host}/{repository}", "--json", _ISSUE_FIELDS,
        ], env_overrides={"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"})
        if not result["ok"]:
            raise HarnessError("issue_read_failed", "Could not read the issue. Check its number and sign in with GitHub CLI.",
                               "source_control")
        if result["output_truncated"]:
            raise HarnessError("issue_too_large", "The issue exceeds the preview limit. Open the source issue to read it.",
                               "source_control")
        data = json.loads(result["stdout"])
        comments = data["comments"]
        return _issue_preview(data, data["updatedAt"], comments, "author", len(comments))


def _issue_preview(data, updated, comments, author_key, total):
    return {"title": data["title"], "body": data.get("body") or "", "state": data["state"], "updated_at": updated,
            "comments": [{"author": (comment.get(author_key) or {}).get("login", ""), "body": comment.get("body") or ""}
                         for comment in comments[:_COMMENT_LIMIT]],
            "comment_count": total}


async def _public_issue(repository, number):
    path = f"https://api.github.com/repos/{repository}/issues/{number}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Agent-Lab"}
    async with asyncio.timeout(_CLI_TIMEOUT), httpx.AsyncClient(timeout=_CLI_TIMEOUT, headers=headers) as client:
        response = await client.get(path)
        if response.status_code == 404:
            raise HarnessError("issue_not_found", "GitHub could not find a public issue at this address. Sign in with GitHub CLI for private issues.",
                               "source_control")
        response.raise_for_status()
        data = response.json()
        if "pull_request" in data:
            raise HarnessError("issue_reference", "Enter the URL of a GitHub issue.", "source_control")
        comments = []
        if data["comments"]:
            response = await client.get(path + "/comments", params={"per_page": _COMMENT_LIMIT})
            response.raise_for_status()
            comments = response.json()
        return _issue_preview(data, data["updated_at"], comments, "user", data["comments"])


def register_source_control_routes(app, settings):
    @app.get("/api/source-control/status")
    async def git_status():
        return await SourceControl(settings).status()

    @app.get("/api/source-control/diff")
    async def git_diff(staged: bool = False):
        return await SourceControl(settings).diff(staged)

    @app.post("/api/source-control/issue")
    async def github_issue(value: IssueInput):
        return await SourceControl(settings).issue(value.reference)
