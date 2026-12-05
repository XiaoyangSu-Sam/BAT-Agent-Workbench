import asyncio
import json
import os
import re
import shutil
import ssl
import subprocess
from contextlib import asynccontextmanager
from hashlib import sha256
from urllib.parse import urlencode, urlsplit

import httpx
from pydantic import BaseModel, Field

from .errors import HarnessError
from .runtime.processes import ProcessTools, child_environment


_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*", re.I)
_REPO = re.compile(r"[a-z0-9_-]+/(?!\.{1,2}$)[a-z0-9_.-]+", re.I)
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")
_ISSUE_FIELDS = "title,body,state,updatedAt,comments"
_CLI_TIMEOUT = 15
_COMMENT_LIMIT = 10
_PAGE_SIZE = 50
_GITHUB_API = "https://api.github.com"
_GH_ENV = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"}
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
        try:
            url = urlsplit(remote)
            host, repository = url.hostname or "", url.path.strip("/")
        except ValueError:
            host, repository = "", ""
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
        self.state_dir = settings.state_dir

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

    async def origin(self):
        result = await self.git("config", "--get", "remote.origin.url",
                                failure="No origin is configured. Enter the full GitHub issue URL.")
        return result["stdout"].rstrip("\r\n")

    async def issues(self, page):
        remote = await self.origin()
        host, repository = _origin_repository(remote)
        path = f"/repos/{repository}/issues"
        params = {"state": "all", "per_page": _PAGE_SIZE, "sort": "created", "direction": "desc", "page": page}
        if host == "github.com":
            async with self.github_request(repository, path, params, remote=remote) as (_, response):
                issues = _issue_rows(response.json())
                more = "next" in response.links
        else:
            executable = _github_cli()
            result = await self.process.execute([
                executable, "api", "--hostname", host, "--method", "GET", path + "?" + urlencode(params),
                "--jq", 'map({number, title, state, updated_at, pull_request: has("pull_request")})',
            ], env_overrides=_GH_ENV)
            data = _cli_result(result, host)
            issues = _issue_rows(data)
            more = len(data) == _PAGE_SIZE
        return {"repository": f"{host}/{repository}", "issues": issues, "next_page": page + 1 if more else None}

    async def issue(self, reference):
        reference = reference.strip()
        issue_number = reference.removeprefix("#")
        try:
            if _NUMBER.fullmatch(issue_number):
                host, repository = _origin_repository(await self.origin())
                number = int(issue_number)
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
        if host != "github.com":
            return await self.cli_issue(_github_cli(), host, repository, number)
        path = f"/repos/{repository}/issues/{number}"
        async with self.github_request(repository, path) as (client, response):
            data = response.json()
            if "pull_request" in data:
                raise HarnessError("issue_reference", "Enter the URL of a GitHub issue.", "source_control")
            comments = []
            if data["comments"]:
                response = await client.get(path + "/comments", params={"per_page": _COMMENT_LIMIT})
                _check_github_status(response, "authorization" in client.headers)
                comments = response.json()
            return _issue_preview(data, data["updated_at"], comments, "user", data["comments"])

    async def cli_issue(self, executable, host, repository, number):
        result = await self.process.execute([
            executable, "issue", "view", str(number), "--repo", f"{host}/{repository}", "--json", _ISSUE_FIELDS,
        ], env_overrides=_GH_ENV)
        data = _cli_result(result, host)
        comments = data["comments"]
        return _issue_preview(data, data["updatedAt"], comments, "author", len(comments))

    async def credential_output(self, argv, request=None):
        # Resolve helper configuration outside the selected repository and keep its output private.
        env = child_environment()
        for name in {*_LOCAL_GIT_ENV, "GIT_ASKPASS", "SSH_ASKPASS"}:
            env.pop(name, None)
        env.update(_GH_ENV, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                   GIT_CEILING_DIRECTORIES=str(self.state_dir.parent))
        input_options = {"stdin": subprocess.DEVNULL} if request is None else {"input": request}
        try:
            result = await asyncio.to_thread(
                subprocess.run, argv, capture_output=True, text=True, encoding="utf-8", cwd=self.state_dir, env=env,
                timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **input_options,
            )
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            return ""
        return result.stdout if result.returncode == 0 else ""

    async def github_credentials(self, repository, remote):
        token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
        if token:
            yield token
            return
        gh, git = shutil.which("gh"), shutil.which("git")
        if gh:
            token = (await self.credential_output([gh, "auth", "token", "--hostname", "github.com"])).strip()
            if token:
                yield token
        if git:
            try:
                url = urlsplit(remote if remote is not None else await self.origin())
                path = url.path.strip("/")
                matches = (url.scheme == "https" and url.hostname == "github.com" and url.port in (None, 443)
                           and path.removesuffix(".git").casefold() == repository.casefold())
            except (HarnessError, ValueError):
                matches = False
            if matches:
                request = f"protocol=https\nhost=github.com\npath={path}\n\n"
                output = await self.credential_output([git, "-c", "credential.interactive=never", "credential", "fill"], request)
                password = next((line[9:] for line in output.splitlines() if line.startswith("password=")), "")
                if password and password != token:
                    yield password
                    return
        if not token:
            yield None

    @asynccontextmanager
    async def github_request(self, repository, path, params=None, *, remote=None):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "Agent-Lab"}
        try:
            async with asyncio.timeout(_CLI_TIMEOUT), httpx.AsyncClient(
                base_url=_GITHUB_API, verify=ssl.create_default_context(), headers=headers, follow_redirects=False,
                timeout=_CLI_TIMEOUT,
            ) as client:
                async for token in self.github_credentials(repository, remote):
                    if token:
                        client.headers["Authorization"] = f"Bearer {token}"
                    response = await client.get(path, params=params)
                    if response.status_code not in (401, 403, 404):
                        break
                _check_github_status(response, "authorization" in client.headers)
                yield client, response
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise HarnessError("issue_timeout", "GitHub did not respond in time. Check your connection and retry.",
                               "source_control") from exc
        except httpx.ProxyError as exc:
            raise HarnessError("issue_proxy", "The configured proxy could not connect to the GitHub API.", "source_control") from exc
        except httpx.TransportError as exc:
            message = ("Python could not verify the GitHub API certificate. Check the approved certificate trust settings."
                       if "CERTIFICATE_VERIFY_FAILED" in str(exc)
                       else "Agent Lab could not connect to the GitHub API. Check your network or proxy.")
            raise HarnessError("issue_connection", message, "source_control") from exc
        except (httpx.HTTPStatusError, ValueError, KeyError, TypeError) as exc:
            raise HarnessError("issue_read_failed", "GitHub could not return the requested issues. Retry or open them on GitHub.",
                               "source_control") from exc


def _github_cli():
    executable = shutil.which("gh")
    if not executable:
        raise HarnessError("issue_auth", "Install GitHub CLI and sign in to this GitHub server.", "source_control")
    return executable


def _cli_result(result, host):
    if not result["ok"]:
        raise HarnessError("issue_read_failed", f"GitHub CLI could not read issues on {host}. Check its sign-in and Issues access.",
                           "source_control")
    if result["output_truncated"]:
        raise HarnessError("issue_too_large", "The GitHub result exceeds the preview limit. Open it on GitHub.", "source_control")
    return json.loads(result["stdout"])


def _check_github_status(response, signed_in):
    status = response.status_code
    if status in (403, 429) and (response.headers.get("x-ratelimit-remaining") == "0" or status == 429
                                 or "retry-after" in response.headers):
        raise HarnessError("issue_rate_limit", "GitHub is limiting issue requests. Wait before refreshing the issue list.",
                           "source_control")
    if status == 403 and "x-github-sso" in response.headers:
        raise HarnessError("issue_sso", "Authorize the GitHub sign-in for your organization's SSO, then retry.", "source_control")
    if status == 401 or (status in (403, 404) and not signed_in):
        raise HarnessError("issue_auth", "Sign in with GitHub CLI or through Git over HTTPS using an account with Issues access.",
                           "source_control")
    if status == 403:
        raise HarnessError("issue_forbidden", "GitHub denied access. Check the account's repository access and Issues read permission.",
                           "source_control")
    if status == 404:
        raise HarnessError("issue_not_found", "GitHub could not find this repository or issue for this sign-in. Check the path and Issues access.",
                           "source_control")
    response.raise_for_status()


def _issue_rows(data):
    return [{"number": row["number"], "title": row["title"], "state": row["state"], "updated_at": row["updated_at"]}
            for row in data if "pull_request" not in row or row["pull_request"] is False]


def _issue_preview(data, updated, comments, author_key, total):
    return {"title": data["title"], "body": data.get("body") or "", "state": data["state"], "updated_at": updated,
            "comments": [{"author": (comment.get(author_key) or {}).get("login", ""), "body": comment.get("body") or ""}
                         for comment in comments[:_COMMENT_LIMIT]],
            "comment_count": total}


def register_source_control_routes(app, settings):
    @app.get("/api/source-control/status")
    async def git_status():
        return await SourceControl(settings).status()

    @app.get("/api/source-control/diff")
    async def git_diff(staged: bool = False):
        return await SourceControl(settings).diff(staged)

    @app.get("/api/source-control/issues")
    async def github_issues(page: int = 1):
        if page < 1:
            raise HarnessError("issue_page", "Choose an issue page starting at 1.", "source_control")
        return await SourceControl(settings).issues(page)

    @app.post("/api/source-control/issue")
    async def github_issue(value: IssueInput):
        return await SourceControl(settings).issue(value.reference)
