"""Reviewed native Git operations shared by the workbench and chat."""
import asyncio
import json
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import HarnessError
from .git_review import DIFF_FLAGS, OID, GitRepository, check_text, display, git_error, selected_paths, worktree_snapshot
from .runtime.paths import inside


Action = Literal["stage", "unstage", "commit", "switch", "branch", "fetch", "pull", "push", "clone"]
PathInput = Annotated[str, Field(min_length=1, max_length=4096)]
SessionInput = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
REVIEW_SECONDS = 300
PROTECTED_BRANCHES = {"main", "master", "trunk", "develop", "development", "production", "release", "default"}
PATH_ACTIONS = {"stage", "unstage", "commit"}
REMOTE_REVIEW = {"push", "pull"}


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    paths: list[PathInput] = Field(default_factory=list, max_length=100)
    branch: str = Field(default="", max_length=120)
    remote: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=4000)
    url: str = Field(default="", max_length=4096)
    directory: str = Field(default="", max_length=4096)


class PreviewInput(Operation):
    session_id: SessionInput | None = None


class TicketInput(BaseModel):
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$")
    confirmed: Literal[True]
    session_id: SessionInput | None = None


@dataclass
class Plan:
    summary: dict
    evidence: dict


@dataclass
class Review:
    operation: Operation
    plan: Plan
    workspace: Path
    revision: str
    session_id: str | None
    source: str
    expires: float


def changed():
    return git_error("git_review_changed", "Git state or destination changed after review. Review the operation again.")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class GitWorkflow:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.reviews = {}
        self.lock = asyncio.Lock()
        with closing(store.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS git_fetches (
                    root TEXT NOT NULL, remote TEXT NOT NULL, fetched_at TEXT NOT NULL, ref TEXT,
                    PRIMARY KEY(root, remote));
                CREATE TABLE IF NOT EXISTS git_receipts (
                    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS git_receipts_by_session ON git_receipts(session_id, id);
                CREATE TRIGGER IF NOT EXISTS git_receipts_delete_chat AFTER DELETE ON sessions BEGIN
                    DELETE FROM git_receipts WHERE session_id=OLD.id;
                END;
                CREATE TRIGGER IF NOT EXISTS git_receipts_clear_chat AFTER UPDATE OF history_hidden ON sessions
                WHEN NEW.history_hidden=1 BEGIN
                    DELETE FROM git_receipts WHERE session_id=NEW.id;
                END;
            """)

    def receipts(self, session_id):
        with closing(self.store.connect()) as db:
            rows = db.execute("SELECT payload FROM git_receipts WHERE session_id=? ORDER BY id DESC LIMIT 20", (session_id,))
            return [json.loads(row[0]) for row in rows]

    def _receipt(self, review, outcome, message, **result):
        fields = {key: value for key, value in review.plan.summary.items()
                  if key in {"action", "root", "branch", "remote", "destination", "ref", "sha", "paths"}}
        payload = {**fields, **result, "outcome": outcome, "message": message, "time": now()}
        if review.session_id:
            with closing(self.store.connect()) as db, db:
                db.execute("INSERT INTO git_receipts(session_id,payload) SELECT id,? FROM sessions WHERE id=? AND history_hidden=0",
                           (json.dumps(payload, ensure_ascii=False), review.session_id))
                db.execute("""DELETE FROM git_receipts WHERE session_id=? AND id NOT IN (
                    SELECT id FROM git_receipts WHERE session_id=? ORDER BY id DESC LIMIT 20)""",
                           (review.session_id, review.session_id))
        return payload

    def _fetch_receipt(self, root, remote, ref=None):
        fetched = now()
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO git_fetches(root,remote,fetched_at,ref) VALUES (?,?,?,?)",
                       (str(root), remote, fetched, ref))
        return fetched

    async def status(self, diff=None):
        repo = GitRepository(self.settings, self.settings.workspace)
        try:
            state = await repo.status()
        except HarnessError as error:
            if error.code != "git_read_failed":
                raise
            return {"available": False, "workspace": str(repo.workspace), "message": error.message}
        root = Path(state["root"]).resolve()
        with closing(self.store.connect()) as db:
            receipts = db.execute("SELECT remote,fetched_at,ref FROM git_fetches WHERE root=? ORDER BY remote", (str(root),))
            fetches = [dict(row) for row in receipts]
        for key in ("branch", "upstream"):
            if state[key]:
                state[key] = display(state[key])
        state["branches"] = [display(branch) for branch in state["branches"]]
        for key, fields in (("history", ("subject",)), ("remotes", ("name", "url")),
                            ("changes", ("path", "original_path"))):
            for item in state[key]:
                for name in fields:
                    if item.get(name):
                        item[name] = display(item[name])
        result = {**state, "available": True, "workspace": str(repo.workspace), "at_root": root == repo.workspace,
                  "fetches": fetches}
        if diff:
            patch = await repo.diff(diff == "staged")
            result.update(diff=display(patch["diff"]), diff_truncated=patch["truncated"])
        return result

    async def _path_plan(self, repo, op, state, plan):
        paths = selected_paths(op.paths)
        dimension = "working" if op.action == "stage" else "index"
        eligible = {}
        for file in state["changes"]:
            mark = file[dimension]
            if mark not in {".", "U"} and (dimension == "working" or mark != "?"):
                eligible[file["path"]] = file["original_path"] if mark == "R" and "original_path" in file else None
        if not all(path in eligible for path in paths):
            raise git_error("git_paths", "Choose changed paths for this operation in the current Git status.")
        paths = selected_paths(list(dict.fromkeys([*paths, *(eligible[path] for path in paths if eligible[path])])))
        for path in paths:
            check_text(path, "Git path")
        index = await repo.index_entries(paths)
        plan.evidence.update(paths=paths, index=index)
        plan.summary["paths"] = paths
        if op.action in {"unstage", "commit"}:
            changed_paths = await repo.read("diff", "--cached", "--name-only", "--no-renames", "-z", "--", *paths)
            if set(changed_paths.split("\0")[:-1]) != set(paths):
                raise git_error("git_paths", "The selected staged changes overlap other paths. Review them in Git first.")
        if op.action == "stage":
            try:
                plan.evidence["working"] = await asyncio.to_thread(worktree_snapshot, repo.workspace, paths)
            except OSError as error:
                raise git_error("git_paths", "A selected file changed or could not be read. Refresh Git status.") from error
        if op.action == "commit":
            if not op.message.strip() or "\0" in op.message:
                raise git_error("git_message", "Enter a commit message.")
            check_text(op.message, "Commit message")
            await repo.scan_blobs(index)
            patch = await repo.read("diff", "--cached", "--full-index", *DIFF_FLAGS, "--", *paths)
            plan.summary.update(message=op.message, diff=display(patch), credential_scan="clear")
        return plan

    async def _branch_plan(self, repo, op, plan):
        branch = op.branch
        if not branch or branch.startswith("-") or branch in {"HEAD", "@"} or "\0" in branch:
            raise git_error("git_branch", "Enter a valid local branch name.")
        check_text(branch, "Git branch name")
        ref = "refs/heads/" + branch
        await repo.read("check-ref-format", ref, failure="Enter a valid local branch name.")
        target = await repo.command("show-ref", "--verify", "--hash", "--", ref)
        current = target["stdout"].strip() if target["ok"] else None
        if (op.action == "switch") != bool(current):
            message = "The selected local branch does not exist." if op.action == "switch" else "That local branch already exists."
            raise git_error("git_branch", message)
        plan.summary.update(target_branch=branch, target_sha=current or plan.summary["head"])
        plan.evidence["target"] = current
        return plan

    async def _remote_plan(self, repo, op, plan, allow_network):
        branch, head = plan.summary["branch"], plan.summary["head"]
        remote, ref = op.remote, None
        if op.action == "pull":
            upstream = await repo.read("for-each-ref", "--format=%(upstream:remotename)%09%(upstream:remoteref)%09%(upstream)",
                                       f"refs/heads/{branch}")
            remote, _, values = upstream.rstrip("\r\n").partition("\t")
            ref, _, tracking = values.partition("\t")
            if not ref.startswith("refs/heads/") or not tracking.startswith("refs/remotes/"):
                raise git_error("git_upstream", "Set a remote branch as the current branch's upstream before pulling.")
            previous = await repo.command("rev-parse", "--verify", tracking)
            plan.evidence.update(tracking=tracking, tracking_sha=previous["stdout"].strip() if previous["ok"] else None)
        elif op.action == "push":
            ref = f"refs/heads/{branch}"
            if branch.casefold() in PROTECTED_BRANCHES:
                raise git_error("git_protected_branch", "Switch to a feature branch before pushing from Agent Lab.")
        url = await repo.remote(remote, push=op.action == "push")
        plan.summary.update(remote=remote, destination=display(url))
        plan.evidence["url"] = url
        if op.action == "fetch":
            specs = await repo.command("config", "--get-all", f"remote.{remote}.fetch")
            refspecs = specs["stdout"].splitlines() if specs["ok"] else [f"+refs/heads/*:refs/remotes/{remote}/*"]
            if (specs["output_truncated"] or len(refspecs) > 50 or any(
                    not spec.startswith("^refs/") and not spec.partition(":")[2].startswith(f"refs/remotes/{remote}/")
                    for spec in refspecs)):
                raise git_error("git_fetch_refspec", "This remote fetches into a custom ref namespace. Review its fetch in Git first.")
            plan.evidence["refspecs"] = refspecs
            return plan
        plan.summary.update(ref=ref, sha=head)
        if not allow_network:
            plan.summary["remote_check"] = True
            return plan
        refs, default = await repo.advertised(url)
        remote_sha = refs.get(ref)
        plan.evidence.update(refs=refs, default=default)
        plan.summary["remote_sha"] = remote_sha
        if op.action == "pull":
            if not remote_sha:
                raise git_error("git_upstream", "The upstream branch is missing on the remote.")
            plan.summary["sha"] = remote_sha
            return plan
        if default == ref:
            raise git_error("git_protected_branch", "Switch to a feature branch before pushing the remote default branch.")
        if remote_sha and not await repo.ancestor(remote_sha, head):
            raise git_error("git_remote_diverged", "The remote branch is ahead, diverged or missing locally. Fetch and review it before pushing.")
        plan.summary["commits"] = await repo.outgoing(head, refs)
        plan.summary["credential_scan"] = "clear"
        return plan

    async def _plan(self, repo, op, allow_network):
        fields = {"clone": {"url", "directory"}, "stage": {"paths"}, "unstage": {"paths"}, "commit": {"paths", "message"},
                  "switch": {"branch"}, "branch": {"branch"}, "fetch": {"remote"}, "push": {"remote"}, "pull": set()}
        supplied = set(op.model_dump(exclude_defaults=True)) - {"action"}
        if supplied != fields[op.action]:
            raise git_error("git_arguments", "Provide only the inputs required for the selected Git operation.")
        if op.action == "clone":
            target = inside(repo.workspace, op.directory)
            if target.exists() or not target.parent.is_dir() or target == repo.workspace:
                raise git_error("git_clone_folder", "Choose a new folder within the workspace with an existing parent folder.")
            url = await repo.transport(op.url)
            return Plan({"action": op.action, "root": str(repo.workspace), "destination": display(url),
                         "directory": str(target)}, {"url": url, "target": target})
        root = await repo.root()
        if root != repo.workspace:
            raise git_error("git_repository_root", "Open the repository root as the working directory before changing it.", root=str(root))
        state, raw = await repo.state()
        branch, head = state["branch"], state["head"]
        if not branch or not head or (branch == "(detached)" and op.action in {"commit", "pull", "push"}):
            raise git_error("git_branch", "Switch to a named Git branch before using this operation.")
        if head == "(initial)":
            head = None
        if head is None and op.action in {"switch", "branch", "pull", "push"}:
            raise git_error("git_branch", "Make an initial commit before using this Git operation.")
        check_text(branch, "Git branch name")
        if op.action not in {"stage", "unstage", "fetch"}:
            git_dir = Path((await repo.read("rev-parse", "--absolute-git-dir")).rstrip("\r\n"))
            markers = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer")
            if any((git_dir / name).exists() for name in markers):
                raise git_error("git_in_progress", "Complete the existing Git operation before continuing.")
        plan = Plan({"action": op.action, "root": str(root), "branch": branch, "head": head},
                    {"root": root, "branch": branch, "head": head})
        if op.action in PATH_ACTIONS:
            return await self._path_plan(repo, op, state, plan)
        if op.action in {"switch", "branch", "pull"}:
            plan.evidence["status"] = raw
        if op.action in {"switch", "branch"}:
            return await self._branch_plan(repo, op, plan)
        return await self._remote_plan(repo, op, plan, allow_network)

    def _save(self, operation, plan, repo, revision, session_id, source):
        if revision != self.settings.workspace_revision or repo.workspace != self.settings.workspace:
            raise changed()
        moment = time.monotonic()
        self.reviews = {key: item for key, item in self.reviews.items() if item.expires > moment}
        if len(self.reviews) >= 64:
            self.reviews.pop(next(iter(self.reviews)))
        ticket = uuid.uuid4().hex
        self.reviews[ticket] = Review(operation, plan, repo.workspace, revision, session_id, source, moment + REVIEW_SECONDS)
        return {**plan.summary, "ticket": ticket, "expires_in_seconds": REVIEW_SECONDS}

    async def preview(self, operation, session_id=None, source="chat"):
        async with self.lock:
            repo = GitRepository(self.settings, self.settings.workspace)
            revision = self.settings.workspace_revision
            try:
                plan = await self._plan(repo, operation, allow_network=source == "ui")
            except HarnessError as error:
                if session_id and source == "ui":
                    plan = Plan({"action": operation.action, "root": str(repo.workspace)}, {})
                    review = Review(operation, plan, repo.workspace, revision, session_id, source, 0)
                    self._receipt(review, "rejected", error.message)
                raise
            return self._save(operation, plan, repo, revision, session_id, source)

    def _review(self, ticket, session_id, source):
        item = self.reviews.get(ticket)
        if (item is None or item.expires <= time.monotonic() or item.session_id != session_id or item.source != source):
            raise git_error("git_review_expired", "This Git review expired or belongs to another chat. Review the operation again.")
        if item.revision != self.settings.workspace_revision or item.workspace != self.settings.workspace:
            raise changed()
        return item

    def approval(self, ticket, session_id):
        return self._review(ticket, session_id, "chat").plan.summary

    async def cancel(self, ticket, session_id, source="ui"):
        async with self.lock:
            review = self._review(ticket, session_id, source)
            self.reviews.pop(ticket)
            return self._receipt(review, "cancelled", "Cancelled before Git ran the reviewed operation.")

    async def apply(self, ticket, session_id=None, source="chat"):
        async with self.lock:
            review = self._review(ticket, session_id, source)
            self.reviews.pop(ticket)
            repo = GitRepository(self.settings, review.workspace)
            remote_check = review.plan.summary.get("remote_check", False)
            try:
                try:
                    current = await self._plan(repo, review.operation, allow_network=not remote_check)
                except HarnessError as error:
                    if error.code in {"git_credential_detected", "git_evidence_limit"}:
                        raise
                    raise changed() from error
                if current != review.plan or review.revision != self.settings.workspace_revision:
                    raise changed()
                if remote_check:
                    plan = await self._plan(repo, review.operation, allow_network=True)
                    binding = {key: plan.evidence[key] for key in current.evidence}
                    if binding != current.evidence:
                        raise changed()
                    return self._save(review.operation, plan, repo, review.revision, session_id, source)
                return await self._execute(repo, review)
            except HarnessError as error:
                self._receipt(review, "rejected", error.message)
                raise

    async def _commit(self, repo, review):
        plan = review.plan
        head, branch, paths = (plan.evidence[key] for key in ("head", "branch", "paths"))
        with TemporaryDirectory(dir=self.settings.state_dir, prefix="git-commit-") as temp:
            index = Path(temp) / "index"
            read_tree = [head] if head else ["--empty"]
            await repo.read("read-tree", *read_tree, index=index)
            await repo.read("update-index", "--force-remove", "--", *paths, index=index)
            entries = plan.evidence["index"]
            if entries:
                cacheinfo = []
                for path, (mode, oid) in entries.items():
                    cacheinfo.extend(("--cacheinfo", f"{mode},{oid},{path}"))
                await repo.read("update-index", "--add", *cacheinfo, index=index)
            tree = (await repo.read("write-tree", index=index)).strip()
            file = Path(temp) / "message"
            proposed = (review.operation.message.rstrip("\r\n") + "\n").encode("utf-8")
            file.write_bytes(proposed)
            hooks = await repo.git_path("hooks")
            for name, args in (("pre-commit", ()), ("prepare-commit-msg", (str(file), "message")), ("commit-msg", (str(file),))):
                if (hooks / name).is_file():
                    await repo.read("hook", "run", "--ignore-missing", name, "--", *args, index=index,
                                    failure="A configured commit hook rejected the operation.")
            if file.read_bytes() != proposed or (await repo.read("write-tree", index=index)).strip() != tree:
                raise git_error("git_commit_hook_changed", "A commit hook changed the proposed content. Review the change in Git before committing.")
            sign = await repo.command("config", "--type=bool", "--get", "commit.gpgSign")
            if sign["exit_code"] not in {0, 1} or sign["output_truncated"]:
                raise git_error("git_signing", "Git could not read the commit signing configuration.")
            signing = ["-S"] if sign["ok"] and sign["stdout"].strip() == "true" else []
            parents = ["-p", head] if head else []
            sha = (await repo.read("commit-tree", tree, *parents, *signing, "-F", str(file),
                                   failure="Git could not create the reviewed commit. Check author identity, signing and hooks.")).strip()
        if not OID.fullmatch(sha) or await repo.index_entries(paths) != entries:
            raise changed()
        ref = f"refs/heads/{branch}"
        await repo.read("update-ref", "-m", "commit: Agent Lab reviewed paths", ref, sha, head or "0" * len(sha),
                        failure="Git could not update the reviewed branch. Refresh the branch before retrying.")
        actual = (await repo.read("rev-parse", "--verify", ref)).strip()
        if actual != sha:
            return self._receipt(review, "uncertain", "Git could not verify the reviewed commit at the branch tip.", sha=sha, ref=ref)
        if (hooks / "post-commit").is_file():
            await repo.command("hook", "run", "--ignore-missing", "post-commit")
        return self._receipt(review, "applied", "The selected staged contents were committed.", sha=sha, ref=ref)

    async def _push(self, repo, review):
        summary, evidence = review.plan.summary, review.plan.evidence
        ref, sha, expected = summary["ref"], summary["sha"], summary["remote_sha"]
        url = evidence["url"]
        if expected == sha:
            return self._receipt(review, "applied", "The remote ref already contains the reviewed commit.", remote_sha=sha)
        try:
            result = await repo.command("push", "--porcelain", "--no-follow-tags", "--no-recurse-submodules",
                                        f"--force-with-lease={ref}:{expected or ''}", "--", url, f"{sha}:{ref}", network=True)
            return await self._push_readback(repo, review, result)
        except asyncio.CancelledError:
            # The receiver may finish a write after the local process is stopped.
            try:
                await self._push_readback(repo, review, None)
            except asyncio.CancelledError:
                self._receipt(review, "uncertain", "Git stopped before it could verify the remote ref. Check it before retrying.")
            raise

    async def _push_readback(self, repo, review, result):
        summary = review.plan.summary
        ref, sha = summary["ref"], summary["sha"]
        try:
            refs, _ = await repo.advertised(review.plan.evidence["url"], ref)
        except HarnessError:
            return self._receipt(review, "uncertain", "Git could not read back the remote ref. Verify it before retrying.")
        observed = refs.get(ref)
        if observed == sha:
            return self._receipt(review, "applied", "The remote ref contains the reviewed commit.", remote_sha=observed)
        if result is None or result["timed_out"] or result["ok"]:
            return self._receipt(review, "uncertain", "The remote ref did not confirm the push. Review its current state before retrying.",
                                 remote_sha=observed)
        return self._receipt(review, "rejected", "The push was rejected. Git read back the current remote ref.", remote_sha=observed)

    async def _execute(self, repo, review):
        op, plan = review.operation, review.plan
        action, evidence = op.action, plan.evidence
        if action == "commit":
            return await self._commit(repo, review)
        if action == "push":
            return await self._push(repo, review)
        if action == "clone":
            await repo.read("clone", "--no-local", "--no-recurse-submodules", "--", evidence["url"], str(evidence["target"]),
                            network=True, failure="Git could not clone this repository. Check access and the new folder.")
            clone = GitRepository(self.settings, evidence["target"])
            if await clone.root() != evidence["target"]:
                raise git_error("git_clone_result", "Git could not verify the cloned working tree.")
            return self._receipt(review, "applied", "The repository was cloned.", directory=str(evidence["target"]))
        if action in {"stage", "unstage"}:
            paths = evidence["paths"]
            if action == "stage":
                await repo.read("add", "--all", "--", *paths, overrides=("-c", "add.ignoreErrors=false"),
                                failure="Git could not stage the selected paths.")
            elif evidence["head"]:
                await repo.read("restore", "--staged", "--", *paths, failure="Git could not unstage the selected paths.")
            else:
                await repo.read("update-index", "--force-remove", "--", *paths, failure="Git could not unstage the selected paths.")
            indexed = await repo.index_entries(paths)
            return self._receipt(review, "applied", "The selected paths were staged." if action == "stage" else "The selected paths were unstaged.",
                                 index={path: oid for path, (_, oid) in indexed.items()})
        if action in {"switch", "branch"}:
            args = ("--create", op.branch, evidence["head"]) if action == "branch" else ("--no-guess", "--", op.branch)
            await repo.read("switch", *args, failure="Git could not switch branches. Check for changes that would be overwritten.")
            status, _ = await repo.state()
            if status["branch"] != op.branch or status["head"] != plan.summary["target_sha"]:
                return self._receipt(review, "uncertain", "The current branch differs from the reviewed result.")
            return self._receipt(review, "applied", "The selected local branch is checked out.", branch=op.branch, sha=status["head"])
        url, remote = evidence["url"], plan.summary["remote"]
        if action == "fetch":
            await repo.read("fetch", "--no-recurse-submodules", "--", url, *evidence["refspecs"], network=True,
                            failure="Git could not fetch this remote. Check Git authentication and connectivity.")
            return self._receipt(review, "applied", "Git fetched the selected remote.", fetched_at=self._fetch_receipt(repo.workspace, remote))
        ref, sha = plan.summary["ref"], plan.summary["sha"]
        await repo.read("fetch", "--no-tags", "--no-recurse-submodules", "--", url, ref, network=True,
                        failure="Git could not fetch the upstream branch.")
        fetched = (await repo.read("rev-parse", "--verify", "FETCH_HEAD")).strip()
        self._fetch_receipt(repo.workspace, remote, ref)
        status, raw = await repo.state()
        if fetched != sha or status["branch"] != evidence["branch"] or raw != evidence["status"]:
            raise changed()
        if not await repo.ancestor(evidence["head"], sha):
            raise git_error("git_pull_diverged", "The local branch is ahead or diverged. Review the history before pulling.")
        await repo.read("merge", "--ff-only", "--no-edit", sha,
                        failure="Git could not fast-forward. Check for local changes that would be overwritten.")
        tracking = await repo.command("update-ref", evidence["tracking"], sha, evidence["tracking_sha"] or "0" * len(sha))
        status, _ = await repo.state()
        if status["branch"] != evidence["branch"] or status["head"] != sha:
            return self._receipt(review, "uncertain", "Git could not verify the fast-forward at the local branch tip.")
        message = "Git verified the fast-forward to the upstream commit."
        if not tracking["ok"]:
            message += " The local upstream tracking ref changed during the pull."
        return self._receipt(review, "applied", message, sha=sha)


def register_git_routes(app, manager):
    service = manager.git_workflow
    prefix = "/api/source-control/workflow"

    def check_session(session_id):
        if session_id:
            manager._check_session(manager.store.session_scope(session_id))

    @app.get(prefix + "/status")
    async def status():
        return await service.status()

    @app.post(prefix + "/preview")
    async def preview(value: PreviewInput):
        async with manager.workspace_lock:
            check_session(value.session_id)
            operation = Operation(**value.model_dump(exclude={"session_id"}))
            return await service.preview(operation, value.session_id, "ui")

    @app.post(prefix + "/apply")
    async def apply(value: TicketInput):
        async with manager.workspace_lock:
            check_session(value.session_id)
            return await service.apply(value.ticket, value.session_id, "ui")

    @app.post(prefix + "/cancel")
    async def cancel(value: TicketInput):
        check_session(value.session_id)
        return await service.cancel(value.ticket, value.session_id)


def register_git_tools(add, service, session_id):
    approved = set()

    async def preview(**args):
        try:
            operation = Operation(**args)
        except ValidationError as error:
            raise git_error("git_arguments", "Git inputs did not match the selected operation.") from error
        return await service.preview(operation, session_id)

    async def apply(ticket):
        if ticket not in approved:
            raise git_error("git_approval_required", "Approve this reviewed Git operation before it can run.")
        approved.remove(ticket)
        return await service.apply(ticket, session_id)

    add("git_status", "Read the local Git repository status, branches, remotes and history. Optional diff is working or staged.",
        {"diff": {"type": "string", "enum": ["working", "staged"]}}, [], service.status)
    preview_entry = add("git_preview", "Prepare a scoped Git operation. Pass paths for stage, unstage or commit, message for commit, "
                        "branch for switch or branch, remote for fetch or push, and url plus directory for clone. Pull uses the upstream. "
                        "For pull or push, the first ticket checks the named remote with approval and returns a second review ticket.",
                        Operation.model_json_schema()["properties"], ["action"], preview)
    if preview_entry is not None:
        def preview_input(args):
            for field in ("message", "branch", "remote", "url", "directory"):
                if args.get(field):
                    check_text(args[field], "Git " + field)
            for name in args.get("paths", ()):
                check_text(name, "Git path")

        preview_entry["preflight"] = preview_input
    entry = add("git_apply", "Request approval for the exact Git operation returned by git_preview or an approved remote check. "
                "Use its current ticket and read back the outcome. After a rejected or uncertain operation, report the result before proceeding.",
                {"ticket": {"type": "string", "pattern": "^[0-9a-f]{32}$"}}, ["ticket"], apply, "git_write")
    if entry is not None:
        entry["preflight"] = lambda args: service.approval(args["ticket"], session_id)
        entry["approval_preview"] = entry["preflight"]
        entry["approve_once"] = lambda args, *_: approved.add(args["ticket"])
