"""Revision-bound verification and delivery for a single persistent goal."""
import ast
import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import yaml

from .config import read_yaml
from .errors import HarnessError
from .runtime.processes import child_environment
from .skill_import_routes import run_worker
from .team_revision import passed_tests, snapshot, test_runner


def configuration(message):
    return HarnessError("delivery_configuration", message, "delivery")


def order(message):
    return HarnessError("delivery_order", message, "delivery")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def script_invocation(argv):
    executable = Path(argv[0].replace("\\", "/")).name.casefold().removesuffix(".exe")
    if executable == "cmd" or executable.endswith((".cmd", ".bat")):
        return False
    args = argv[1:]
    if executable in ("sh", "bash", "zsh", "ksh", "dash", "fish"):
        if args[:1] == ["--"]:
            args = args[1:]
        return bool(args and args[0] and not args[0].startswith("-"))
    if executable in ("pwsh", "powershell"):
        while args and args[0].casefold() in ("-noprofile", "-nologo", "-noninteractive"):
            args = args[1:]
        return len(args) >= 2 and args[0].casefold() == "-file" and args[1].lower().endswith(".ps1")
    return True


def project_config(settings, workspace):
    try:
        projects = read_yaml(settings.root / "config/delivery.yaml").get("projects", {})
        if not isinstance(projects, dict):
            raise ValueError
        matches = [value for path, value in projects.items()
                   if isinstance(path, str) and (settings.root / path).resolve() == workspace]
        if not matches:
            return {}
        if len(matches) != 1 or not isinstance(matches[0], dict):
            raise ValueError
        config = matches[0]
        if set(config) - {"verify", "target", "deploy", "health", "approval", "driver_sha256"}:
            raise ValueError
        if config.get("approval", "confirm") not in ("confirm", "preauthorized"):
            raise ValueError
        target = config.get("target", "")
        if not isinstance(target, str) or len(target) > 160 or (target and not target.isprintable()):
            raise ValueError
        for stage in ("verify", "deploy", "health"):
            if stage not in config:
                continue
            argv = config[stage]
            if (not isinstance(argv, list) or not 1 <= len(argv) <= 100
                    or not all(isinstance(s, str) and "\x00" not in s and len(s) <= 10000 for s in argv)
                    or not argv[0].strip()):
                raise ValueError
            if not script_invocation(argv):
                raise ValueError
        if "driver_sha256" in config and not re.fullmatch("[a-fA-F0-9]{64}", str(config["driver_sha256"])):
            raise ValueError
        return config
    except (ValueError, TypeError, OSError, RuntimeError, yaml.YAMLError) as exc:
        raise configuration("Fix the selected project's target and argv entries in Agentlab's config/delivery.yaml.") from exc


def offline_head(marker):
    """Identify loose/packed refs, linked worktrees or reftable generations on hosts without Git."""
    gitdir = marker
    if marker.is_file():
        pointer = marker.read_text(encoding="utf-8").strip()
        if not pointer.startswith("gitdir: "):
            raise ValueError
        gitdir = (marker.parent / pointer[8:]).resolve()
    common = gitdir
    if (gitdir / "commondir").is_file():
        common = (gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()).resolve()
    head = (gitdir / "HEAD").read_text(encoding="utf-8").strip()
    if re.fullmatch("[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", head):
        return head.lower()
    ref = head.removeprefix("ref: ")
    if not ref.startswith("refs/") or "\\" in ref or ".." in ref or ":" in ref or not ref.isprintable():
        raise ValueError
    if (common / ref).is_file():
        return (common / ref).read_text(encoding="utf-8").strip()
    packed = common / "packed-refs"
    if packed.is_file():
        with packed.open(encoding="utf-8") as stream:
            for line in stream:
                value, _, name = line.strip().partition(" ")
                if name == ref:
                    return value
    tables = common / "reftable" / "tables.list"
    return digest([head, tables.read_text(encoding="utf-8") if tables.is_file() else "unborn"])


def checkout_head(workspace):
    marker = next((folder / ".git" for folder in (workspace, *workspace.parents) if (folder / ".git").exists()), None)
    if marker is None:
        return ""
    executable = shutil.which("git")
    try:
        if not executable or Path(executable).resolve().is_relative_to(workspace):
            return offline_head(marker)
        env = child_environment()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            env.pop(key, None)
        result = subprocess.run([executable, "-C", str(workspace), "rev-parse", "--verify", "-q", "HEAD"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            return offline_head(marker)
        return result.stdout.decode("ascii").strip()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        # An exported worktree can retain a .git pointer to a machine that is unavailable here.
        return "git-metadata-unavailable"


def unittest_module(path):
    try:
        nodes = ast.parse(path.read_bytes()).body
    except (OSError, SyntaxError, ValueError):
        return False
    if any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test") for node in nodes):
        return False
    return any(isinstance(node, ast.ClassDef) and any(
        getattr(base, "id", getattr(base, "attr", "")) in ("TestCase", "IsolatedAsyncioTestCase")
        for base in node.bases) for node in nodes)


def detect_verification(workspace, files):
    tests = [Path(name) for name in files if Path(name).match("test_*.py") or Path(name).match("*_test.py")
             or Path(name).name in ("test.py", "tests.py")]
    if not tests:
        return []
    # Standard-library projects can verify without installing pytest in the selected interpreter.
    folders = {path.parent for path in tests}
    if (len(folders) == 1 and all(path.name.startswith("test") for path in tests)
            and not any(Path(name).name in ("pytest.ini", ".pytest.ini", "conftest.py") for name in files)
            and all(unittest_module(workspace / path) for path in tests)):
        return ["{python}", "-m", "unittest", "discover", "-s", str(tests[0].parent), "-q"]
    return ["{python}", "-m", "pytest", "--verbosity=-1", "--color=no"]


def check_driver(config, python, workspace):
    if config.get("approval") != "preauthorized":
        return
    deploy, health = config["deploy"], config["health"]
    if (len(deploy) < 3 or deploy[:2] != ["{python}", "-I"] or health[:3] != deploy[:3]
            or not Path(deploy[2]).is_absolute()):
        raise configuration("Unattended deploy and health must use the same fixed external Python driver with -I.")
    driver = Path(deploy[2]).resolve()
    interpreter = Path(python)
    if (not interpreter.is_absolute() or interpreter.resolve().is_relative_to(workspace)
            or driver.suffix.lower() != ".py" or driver.is_relative_to(workspace)):
        raise configuration("The approved interpreter and unattended release driver must be outside the editable project.")
    try:
        with driver.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise configuration("The external unattended release driver is unavailable.") from exc
    if actual != str(config.get("driver_sha256", "")).lower():
        raise configuration("The unattended release driver does not match the operator's configured SHA256.")


@dataclass
class Project:
    revision: str
    policy: str
    config: dict
    python: str

    @property
    def target(self):
        return self.config.get("target", "").strip()

    def argv(self, stage, revision):
        argv = [revision if arg == "{revision}" else arg for arg in self.config.get(stage, [])]
        if argv and argv[0] == "{python}":
            argv[0] = self.python
        return argv


class Delivery:
    def __init__(self, settings, store, goal_id, workspace, scope):
        self.settings, self.store, self.goal_id = settings, store, goal_id
        self.workspace, self.scope = Path(workspace).resolve(), scope
        self.previews, self.grants = {}, {}
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS goal_delivery_receipts (
                    id INTEGER PRIMARY KEY, goal_id TEXT NOT NULL, workspace TEXT NOT NULL, target TEXT NOT NULL,
                    policy TEXT NOT NULL, revision TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL,
                    created REAL NOT NULL, deployment_id INTEGER, exit_code INTEGER, passed_tests INTEGER,
                    authorization TEXT, approval_id TEXT, run_id TEXT, call_id TEXT, detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS delivery_named_target ON goal_delivery_receipts(target,stage,id);
                CREATE INDEX IF NOT EXISTS delivery_goal ON goal_delivery_receipts(goal_id,workspace,id);
            """)

    def project(self):
        if self.settings.workspace != self.workspace or not self.workspace.is_dir():
            raise configuration("Open the workspace that owns this goal to verify its source and receipts.")
        config = dict(project_config(self.settings, self.workspace))
        head = checkout_head(self.workspace)
        tree, files = snapshot(self.workspace)
        python = self.settings.execution.python()
        policy = digest([config, python])
        if not config.get("verify"):
            config["verify"] = detect_verification(self.workspace, files)
        return Project(digest([head, tree]), policy, config, python)

    def target_ready(self, project):
        if self.scope != "delivery":
            raise order("This goal requires local verification only.")
        if not project.target or not project.config.get("deploy") or not project.config.get("health"):
            raise configuration("Configure this workspace's target, deploy and health commands in Agentlab's config/delivery.yaml.")
        check_driver(project.config, project.python, self.workspace)

    def evidence(self, db, project):
        verify = db.execute("""SELECT * FROM goal_delivery_receipts WHERE goal_id=? AND workspace=?
            AND policy=? AND revision=? AND stage='verify' ORDER BY id DESC LIMIT 1""",
            (self.goal_id, str(self.workspace), project.policy, project.revision)).fetchone()
        # Targets are installation-wide. A release from any checkout can replace the live version.
        latest = db.execute("""SELECT * FROM goal_delivery_receipts WHERE target=? AND stage='deploy'
            AND status!='not_started' ORDER BY id DESC LIMIT 1""", (project.target,)).fetchone()
        health = None
        if latest:
            health = db.execute("""SELECT * FROM goal_delivery_receipts WHERE stage='health' AND deployment_id=?
                ORDER BY id DESC LIMIT 1""", (latest["id"],)).fetchone()
        current = latest and (Path(latest["workspace"]), latest["goal_id"], latest["policy"], latest["revision"]) == (
            self.workspace, self.goal_id, project.policy, project.revision)
        pending = latest and latest["status"] in ("dispatching", "uncertain")
        return verify, latest, health, bool(current), bool(pending)

    def check_reconciliation_owner(self, project, deployment):
        if Path(deployment["workspace"]) != self.workspace or deployment["policy"] != project.policy:
            raise HarnessError("deployment_reconciliation_required", "This named target has an uncertain release. "
                "Reconcile it in the original workspace with its original delivery configuration.", "delivery")

    def plan(self, db, project, action):
        """Choose the exact command and its predecessor again inside the dispatch transaction."""
        parent = None
        revision = project.revision
        if action == "verify":
            if not project.config["verify"]:
                raise configuration("No existing Python tests were found. Configure a verification command in Agentlab's config/delivery.yaml.")
        else:
            self.target_ready(project)
            verify, latest, health, current, pending = self.evidence(db, project)
            if pending:
                self.check_reconciliation_owner(project, latest)
            if action == "health":
                if pending:
                    revision = latest["revision"]
                elif not current or latest["status"] != "passed":
                    raise order("Deploy the verified current revision before checking its live health.")
                parent = latest["id"]
            elif pending and action != "retry":
                raise HarnessError("deployment_reconciliation_required",
                    "A deployment may already have reached this target. Run check_goal_health before another submission.", "delivery")
            elif not verify or verify["status"] != "passed":
                raise order("Run verify_goal_project successfully on the current project revision before deployment.")
            elif action == "retry":
                if not pending or not health or health["status"] != "failed":
                    raise order("Retry requires an uncertain submission, a failed live health check and a new operator decision.")
                parent = latest["id"]
            elif current and latest["status"] == "passed":
                return None, latest
        stage = "deploy" if action == "retry" else action
        argv = project.argv(stage, revision)
        return (stage, revision, project.revision, project.policy, parent, tuple(argv)), None

    def proposed(self, action, project):
        with self.store.connect() as db:
            intent, reused = self.plan(db, project, action)
        if reused:
            raise order("This revision already has a successful deployment receipt. Use check_goal_health.")
        return intent

    def approval_context(self, action, args):
        self.grants.pop(action, None)
        self.previews.pop(action, None)
        project = self.project()
        intent = self.proposed(action, project)
        self.previews[action] = intent
        return {"execution_target": project.target or "Local workspace", "revision": intent[1],
                "approval_operation": "Retry uncertain deployment" if action == "retry" else action.title(),
                "argv": list(intent[-1]), "cwd": str(self.workspace)}

    def approve_once(self, action, args, approval_id, run_id, call_id):
        intent = self.previews.pop(action, None)
        if not intent or not approval_id:
            raise HarnessError("deployment_approval_required", "Approve the exact displayed target and revision.", "delivery")
        self.grants[action] = (intent, ("operator", approval_id, run_id, call_id))

    def authorize_preconfigured(self, args, run_id, call_id):
        self.grants.pop("deploy", None)
        project = self.project()
        if project.config.get("approval") != "preauthorized":
            raise HarnessError("deployment_approval_required", "This target requires an explicit deployment approval.", "delivery")
        self.grants["deploy"] = (self.proposed("deploy", project), ("preauthorized", None, run_id, call_id))

    def register(self, tools):
        if "run_command" not in tools.entries or tools.hub_status["target"] != "local":
            return
        run_command = tools.entries["run_command"]["fn"]
        try:
            unattended = project_config(self.settings, self.workspace).get("approval") == "preauthorized"
        except HarnessError:
            unattended = False
        def add(name, action, description, kind):
            tools.add_runtime_tool(name, description, {}, [], partial(self.execute, run_command, action), kind)
            entry = tools.entries[name]
            entry["approval_context"] = partial(self.approval_context, action)
            entry["approve_once"] = partial(self.approve_once, action)
            if kind == "preauthorized_deployment":
                entry["authorize_preconfigured"] = self.authorize_preconfigured

        add("verify_goal_project", "verify", "Run the project's configured verification or existing Python tests "
            "and record the actual result for this exact revision.", "execute")
        if self.scope == "delivery":
            add("deploy_goal_project", "deploy", "Submit the verified revision once to the operator's fixed target.",
                "preauthorized_deployment" if unattended else "deployment")
            add("check_goal_health", "health", "Check the deployed target and observe its active revision. "
                "Use this to reconcile an interrupted or uncertain submission.", "execute")
            add("retry_goal_deployment", "retry", "Request a fresh operator decision to resend an uncertain "
                "deployment after a failed health reconciliation.", "deployment")

    def start(self, project, action, grant):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            intent, reused = self.plan(db, project, action)
            if reused:
                return None, None, self.receipt(reused)
            authorization = (None,) * 4
            if grant is not None:
                if grant[0] != intent:
                    raise HarnessError("delivery_revision_changed", "Project, target or approval details changed. Review the current revision.", "delivery")
                authorization = grant[1]
                if authorization[0] == "preauthorized":
                    session = db.execute("""SELECT s.approval_mode,s.allow_all_execution FROM runs r
                        JOIN sessions s ON s.id=r.session_id WHERE r.id=? AND r.status='running'
                        AND s.execution_target='local'""", (authorization[2],)).fetchone()
                    mode = (session["approval_mode"] or self.settings.execution.approval_mode) if session else None
                    if not (mode == "trusted" or mode == "execution" and session["allow_all_execution"]):
                        raise HarnessError("deployment_approval_required", "The chat no longer authorizes unattended deployment.", "delivery")
            elif action in ("deploy", "retry"):
                raise HarnessError("deployment_approval_required", "An exact deployment authorization is required before dispatch.", "delivery")
            stage, revision, _, policy, parent, _ = intent
            # Commit the attempt before a process could submit anything, including across a server crash.
            key = db.execute("""INSERT INTO goal_delivery_receipts
                (goal_id,workspace,target,policy,revision,stage,status,created,deployment_id,authorization,approval_id,run_id,call_id,detail)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'')""", (self.goal_id, str(self.workspace), project.target, policy, revision,
                stage, "dispatching" if stage == "deploy" else "running", time.time(), parent, *authorization)).lastrowid
            if action == "retry":
                db.execute("UPDATE goal_delivery_receipts SET status='superseded' WHERE id=?", (parent,))
        return key, intent, None

    @staticmethod
    def receipt(row):
        return {key: row[key] for key in ("id", "stage", "status", "target", "revision", "policy", "created", "exit_code",
                 "passed_tests", "authorization", "approval_id", "run_id", "call_id", "deployment_id", "detail")}

    def finish(self, key, status, detail, *, exit_code=None, count=None):
        with self.store.connect() as db:
            db.execute("UPDATE goal_delivery_receipts SET status=?, detail=?, exit_code=?, passed_tests=? WHERE id=?",
                       (status, detail, exit_code, count, key))
            row = db.execute("SELECT * FROM goal_delivery_receipts WHERE id=?", (key,)).fetchone()
            if row["stage"] == "health" and status == "passed":
                db.execute("""UPDATE goal_delivery_receipts SET status='passed', detail='Reconciled by live health and deployed revision.'
                    WHERE id=? AND status IN ('dispatching','uncertain')""", (row["deployment_id"],))
            elif status == "not_started" and row["deployment_id"]:
                db.execute("UPDATE goal_delivery_receipts SET status='uncertain' WHERE id=? AND status='superseded'",
                           (row["deployment_id"],))
        return self.receipt(row)

    async def execute(self, run_command, action):
        grant = self.grants.pop(action, None)
        project = await run_worker(self.project)
        key, intent, reused = self.start(project, action, grant)
        if reused:
            return {"ok": True, "reused": True, "receipt": reused}
        stage, revision, _, _, _, argv = intent
        try:
            result = await run_command(argv=list(argv), cwd=".")
            after = await run_worker(self.project)
            stable = (project.policy, project.revision) == (after.policy, after.revision)
        except BaseException as exc:
            # A process that could have submitted remotely is never implicitly retryable.
            status = "failed"
            if stage == "deploy":
                not_started = isinstance(exc, HarnessError) and exc.code in ("invalid_command", "invalid_cwd", "process_start_failed")
                status = "not_started" if not_started else "uncertain"
            self.finish(key, status, "Operation interrupted or unavailable. Inspect the run and reconcile any deployment.")
            raise
        success = result.get("ok") is True and result.get("exit_code") == 0 and not result.get("timed_out") and stable
        detail = "Command succeeded." if success else "Inspect the command output and repair the failed check."
        if not stable:
            detail = "Project source or delivery settings changed while this command was running."
        runner = test_runner("run_command", {"argv": list(argv)}) if stage == "verify" else None
        count = passed_tests(runner, result) if runner else None
        if runner and not count:
            success, detail = False, "The test runner did not report any passing tests."
        if stage == "health":
            observed = [line for line in result.get("stdout", "").splitlines() if line.startswith("BAT_DEPLOYED_REVISION=")]
            if result.get("output_truncated") or observed != ["BAT_DEPLOYED_REVISION=" + revision]:
                success, detail = False, "The live health check did not report the expected deployed revision."
        if not success and stage == "deploy":
            detail += " The target may have accepted the release. Run check_goal_health before resending."
        status = "passed" if success else "uncertain" if stage == "deploy" else "failed"
        receipt = self.finish(key, status, detail, exit_code=result.get("exit_code"), count=count)
        return {**result, "ok": success, "receipt": receipt}

    def summary(self):
        with self.store.connect() as db:
            receipts = [self.receipt(row) for row in db.execute("""SELECT * FROM goal_delivery_receipts WHERE
                goal_id=? AND workspace=? ORDER BY id DESC LIMIT 25""", (self.goal_id, str(self.workspace)))]
        receipts.reverse()
        result = {"ready": False, "target": "", "revision": "", "receipts": receipts, "next_step": "configure_delivery"}
        try:
            project = self.project()
            result.update(target=project.target, revision=project.revision)
            with self.store.connect() as db:
                verify, deploy, health, current, pending = self.evidence(db, project)
            if self.scope == "delivery" and pending:
                self.target_ready(project)
                self.check_reconciliation_owner(project, deploy)
                if health and health["status"] == "failed":
                    if not verify or verify["status"] != "passed":
                        result.update(next_step="verify_goal_project", reason="Verify the current revision before requesting a controlled retry.")
                    else:
                        result.update(next_step="check_goal_health", reason="Inspect the failed live check. Reconcile health again or request retry_goal_deployment with explicit operator approval.")
                else:
                    result.update(next_step="check_goal_health", reason="Reconcile the pending deployment against the target's active revision.")
            elif not verify or verify["status"] != "passed":
                if not project.config["verify"]:
                    raise configuration("Configure a verification command in Agentlab's config/delivery.yaml or provide existing Python tests.")
                result.update(next_step="verify_goal_project", reason="Run the project's real verification on the current revision.")
            elif self.scope == "local":
                result.update(ready=True, next_step="complete", reason="Local verification passed on the current revision.")
            else:
                self.target_ready(project)
                if not current or deploy["status"] != "passed":
                    result.update(next_step="deploy_goal_project", reason="Submit the verified revision to the configured target.")
                elif not health or health["status"] != "passed":
                    result.update(next_step="check_goal_health", reason="Check the configured live target and its deployed revision.")
                else:
                    result.update(ready=True, next_step="complete", reason="Verification, deployment and live revision health checks passed.")
        except HarnessError as exc:
            result["reason"] = exc.message
            if exc.code == "deployment_reconciliation_required":
                result["next_step"] = "reconcile_original_deployment"
        return result

    def completion(self):
        result = self.summary()
        return result["ready"], result["reason"]
