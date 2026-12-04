"""Native Git reads, explicit transport, and local credential inspection."""
import hashlib
import os
import re
import shutil
import stat
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .errors import HarnessError, redact
from .source_control import SourceControl, _LOCAL_GIT_ENV, _git_status


OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
MAX_COMMITS = 100
MAX_BLOBS = 400
GIT_ENV = {**_LOCAL_GIT_ENV, "GIT_NAMESPACE": None, "GIT_OBJECT_DIRECTORY": None,
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": None, "GIT_CONFIG_PARAMETERS": None,
           "GIT_CONFIG_COUNT": None, "GIT_GRAFT_FILE": os.devnull}
DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--submodule=short")
CREDENTIALS = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("provider token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
                                  r"sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{15,}|"
                                  r"AIza[0-9A-Za-z_-]{35}|glpat-[0-9A-Za-z_-]{15,})\b")),
    ("cloud access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("credential in URL", re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@")),
    ("bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("literal credential", re.compile(
        r"(?im)\b(?:[a-z0-9]+[_-])*?(?:api[_-]?key|(?:access[_-]?|auth[_-]?|client[_-]?)token|"
        r"client[_-]?secret|aws[_-]?secret[_-]?access[_-]?key|password|passwd|secret)[\"']?\s*[:=]\s*"
        r"[\"']?(?!(?:example|sample|fixture|dummy|replace|changeme|placeholder|your|test|fake|redacted)\b)"
        r"[A-Za-z0-9][A-Za-z0-9_~!@#$%^&*+./=-]{7,}(?=[\"'\s,;}\]]|$)")),
)


def git_error(code, message, **details):
    return HarnessError(code, message, "source_control", **details)


def display(text):
    for _, pattern in CREDENTIALS:
        text = pattern.sub("[REDACTED]", text)
    return redact(text)


def check_text(text, path, *, sha=None):
    # UTF-16 text often reaches the subprocess collector with alternating NUL bytes.
    text = text.replace("\0", "")
    for label, pattern in CREDENTIALS:
        if match := pattern.search(text):
            finding = {"path": display(path), "line": text.count("\n", 0, match.start()) + 1, "type": label}
            if sha:
                finding["sha"] = sha
            raise git_error("git_credential_detected", "A possible credential blocked this Git operation.", finding=finding)


def destination(value, workspace):
    """Resolve local paths and accept only standard Git transports without embedded secrets."""
    try:
        if any(ord(char) < 32 or ord(char) == 127 for char in value) or value.startswith("-"):
            raise ValueError
        if "://" in value:
            url = urlsplit(value)
            if (url.scheme not in {"https", "http", "ssh", "git", "file"}
                    or (url.scheme != "file" and not url.hostname) or url.password is not None
                    or (url.username and url.scheme != "ssh") or url.query or url.fragment
                    or any(pattern.search(value) for _, pattern in CREDENTIALS)):
                raise ValueError
            return value
        if Path(value).is_absolute():
            return Path(value).resolve().as_posix()
        if re.fullmatch(r"(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9_.-]+:[^:\s][^\r\n]*", value) and ":" in value:
            check_text(value, "Git destination")
            return value
        if ":" not in value and value:
            return (workspace / value).resolve().as_posix()
    except (OSError, ValueError):
        pass
    raise git_error("git_destination", "Use a Git HTTPS, SSH or local repository address with Git's configured authentication.")


def selected_paths(paths):
    if not paths or len(set(paths)) != len(paths) or sum(len(path) for path in paths) > 12000:
        raise git_error("git_paths", "Choose a supported set of distinct changed paths.")
    for path in paths:
        if (PurePosixPath(path).is_absolute() or set(path.split("/")) & {"", ".", ".."}
                or "\0" in path or "\ufffd" in path or (os.name == "nt" and any(c in path for c in "\\:"))):
            raise git_error("git_paths", "Choose repository-relative paths from Git status.")
    return paths


def worktree_snapshot(root, paths):
    values = []
    for name in paths:
        path = root / name
        if not path.parent.resolve().is_relative_to(root):
            raise git_error("git_paths", "Choose a file whose parent is in the working tree.")
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            values.append((name, None))
            continue
        if stat.S_ISLNK(metadata.st_mode):
            values.append((name, metadata.st_mode, os.readlink(path)))
        elif stat.S_ISREG(metadata.st_mode):
            with path.open("rb") as content:
                values.append((name, metadata.st_mode, hashlib.file_digest(content, "sha256").hexdigest()))
        else:
            raise git_error("git_paths", "A selected path has a directory or special file in its place. Review that change in Git first.")
    return values


class GitRepository(SourceControl):
    def __init__(self, settings, workspace):
        super().__init__(settings)
        self.workspace = workspace
        self.process.workspace = workspace
        self.process.config.max_output_chars = 1_000_000

    async def command(self, *args, overrides=(), network=False, index=None):
        executable = shutil.which("git")
        if not executable:
            raise git_error("git_unavailable", "Install Git and make it available on the server's PATH.")
        env = {**GIT_ENV, "GIT_INDEX_FILE": str(index) if index else None}
        if network:
            env["GIT_ALLOW_PROTOCOL"] = "file:https:ssh:http:git"
        argv = [executable, "--no-pager", "--no-optional-locks", "--no-replace-objects", "--literal-pathspecs",
                "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false", *overrides, *args]
        return await self.process.execute(argv, env_overrides=env)

    async def git(self, *args, failure="Git could not read the working tree.", **options):
        result = await self.command(*args, **options)
        if not result["ok"]:
            raise git_error("git_read_failed", failure)
        return result

    async def read(self, *args, **options):
        result = await self.git(*args, **options)
        if result["output_truncated"]:
            raise git_error("git_evidence_limit", "Git evidence exceeded the review limit. Review a smaller change.")
        return result["stdout"]

    async def root(self):
        root = await self.git("rev-parse", "--show-toplevel", failure="Open a Git working tree or clone a repository.")
        return Path(root["stdout"].rstrip("\r\n")).resolve()

    async def state(self):
        raw = await self.read("status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all",
                              "--ignore-submodules=dirty", overrides=await self.worktree_overrides())
        return _git_status(raw), raw

    async def git_path(self, name):
        return Path((await self.read("rev-parse", "--path-format=absolute", "--git-path", name)).rstrip("\r\n"))

    async def index_entries(self, paths):
        raw = await self.read("ls-files", "--stage", "-z", "--", *paths)
        entries = {}
        for line in raw.split("\0")[:-1]:
            info, path = line.split("\t", 1)
            if path not in paths:
                continue
            mode, sha, stage = info.split(" ")
            if stage != "0" or not OID.fullmatch(sha):
                raise git_error("git_unmerged", "Resolve the selected Git conflicts before continuing.")
            entries[path] = (mode, sha)
        return entries

    async def remote(self, name, *, push=False):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,119}", name):
            raise git_error("git_remote", "Choose a configured remote.")
        flags = ("--push",) if push else ()
        raw = await self.read("remote", "get-url", "--all", *flags, "--", name,
                              failure="Choose a configured and accessible Git remote.")
        urls = raw.splitlines()
        if len(urls) != 1:
            raise git_error("git_remote", "Choose a remote with one configured address for this operation.")
        return await self.transport(urls[0])

    async def transport(self, value):
        url = destination(value, self.workspace)
        # A named remote's URL is already expanded. Verify that passing it as an
        # explicit transport cannot apply a second rewrite or add a destination.
        actual = (await self.read("ls-remote", "--get-url", "--", url)).rstrip("\r\n")
        rewrites = await self.command("config", "--null", "--get-regexp", r"^url\..*\.pushinsteadof$")
        prefixes = [entry.partition("\n")[2] for entry in rewrites["stdout"].split("\0") if entry]
        if actual != url or rewrites["output_truncated"] or any(url.startswith(prefix) for prefix in prefixes):
            raise git_error("git_destination", "Git rewrites this address again. Use the final configured repository address.")
        return url

    async def advertised(self, url, ref=None):
        args = (ref,) if ref else ()
        raw = await self.read("ls-remote", "--symref", "--", url, *args, network=True,
                              failure="Git could not read the remote refs. Check Git authentication and connectivity.")
        refs, default = {}, None
        for line in raw.splitlines():
            value, tab, name = line.partition("\t")
            if not tab or (not OID.fullmatch(value) and not value.startswith("ref: ")):
                raise git_error("git_evidence_limit", "Git returned unreadable remote ref evidence.")
            if name == "HEAD" and value.startswith("ref: "):
                default = value.removeprefix("ref: ")
            elif OID.fullmatch(value) and name.startswith("refs/") and (not ref or name == ref):
                refs[name] = value
        return refs, default

    async def ancestor(self, old, new):
        result = await self.command("merge-base", "--is-ancestor", old, new)
        return result["ok"]

    async def scan_blobs(self, entries, *, sha=None, seen=None):
        if seen is None:
            seen = set()
        for path, (mode, oid) in entries.items():
            check_text(path, "Git path", sha=sha)
            filename = PurePosixPath(path).name.lower()
            if (filename in {".env", "credentials.json", "id_rsa", "id_ed25519", ".netrc"}
                    or filename.endswith((".pfx", ".p12", ".key"))):
                raise git_error("git_credential_detected", "A potential credential file blocked this Git operation.",
                                finding={"path": display(path), "type": "credential file", "sha": sha})
            if mode == "160000" or oid in seen:
                continue
            if len(seen) >= MAX_BLOBS:
                raise git_error("git_evidence_limit", "This push exceeds the local credential scan limit. Review a smaller change.")
            data = await self.read("cat-file", "blob", oid, failure="Git could not inspect an outgoing file completely.")
            check_text(data, path, sha=sha)
            seen.add(oid)

    async def outgoing(self, local, refs):
        # A server can advertise a ref outside the checkout's fetch refspec.
        # Subtract only tips this checkout can establish as commits.
        tips = sorted({oid for ref, oid in refs.items() if ref + "^{}" not in refs})
        known = set()
        for start in range(0, len(tips), 400):
            found = await self.read("rev-list", "--no-walk=unsorted", "--ignore-missing", *tips[start:start + 400])
            known.update(found.splitlines())
            if len(known) > 450 or any(not OID.fullmatch(oid) for oid in known):
                raise git_error("git_evidence_limit", "The known remote tips exceed the current Git review limit.")
        raw = await self.read("rev-list", f"--max-count={MAX_COMMITS + 1}", local, "--not", *sorted(known),
                              failure="Git could not inspect the required outgoing commit history.")
        commits = raw.splitlines()
        if len(commits) > MAX_COMMITS or any(not OID.fullmatch(sha) for sha in commits):
            raise git_error("git_evidence_limit", "This push exceeds the outgoing commit review limit.")
        seen, reviewed = set(), []
        for sha in commits:
            data = await self.read("cat-file", "commit", sha)
            check_text(data, "Commit metadata", sha=sha)
            diff = await self.read("diff-tree", "-r", "-m", "--root", "--no-commit-id", "--raw", "-z",
                                   "--no-abbrev", "--no-renames", sha)
            objects = iter(diff.split("\0")[:-1])
            entries = {}
            for record in objects:
                path = next(objects, None)
                fields = record.split()
                if path is None or len(fields) != 5 or not OID.fullmatch(fields[3]):
                    raise git_error("git_evidence_limit", "Git returned unreadable outgoing file evidence.")
                if fields[1] != "000000":
                    entries[path] = (fields[1], fields[3])
                else:
                    check_text(path, "Git path", sha=sha)
            await self.scan_blobs(entries, sha=sha, seen=seen)
            body = data.partition("\n\n")[2].splitlines()
            reviewed.append({"sha": sha, "subject": display(body[0]) if body else ""})
        return reviewed
