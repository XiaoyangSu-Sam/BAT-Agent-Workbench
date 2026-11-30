import asyncio
import uuid
from pathlib import Path
from .context import repair_incomplete
from .model import ModelClient
from .turn import run_turn
from .tools import ToolRegistry
from .. import chat_commands
from ..agent_profiles import AgentProfiles
from ..errors import HarnessError, clean
from ..hub_routes import HubSessions
from ..skill_import_routes import SkillImports
from ..teams import Teams
from ..team_tools import TeamTools
from ..store import ACTIVE


class StepBudget:
    def __init__(self, limit):
        self.limit, self.used = limit, 0

    def claim(self):
        if self.used >= self.limit:
            raise HarnessError("step_limit", "The initiating run and its delegated runs reached their shared model-step limit.", "runtime")
        self.used += 1

class RunManager:
    def __init__(self, settings, store, skills, model_factory=ModelClient):
        self.settings, self.store, self.skills = settings, store, skills
        self.model_factory = model_factory
        self.hubs = HubSessions(settings, store)
        self.imports = SkillImports(settings, skills)
        self.profiles = AgentProfiles(settings, skills)
        self.teams = Teams(self)
        # Workspace changes require global idle, so one lock covers the selected local folder and its attached kernels.
        self.workspace_lock = asyncio.Lock()
        self.tasks, self.approvals = {}, {}
        self.budgets = {}

    def busy(self):
        return (self.hubs.changing or self.imports.ui_busy or self.workspace_lock.locked()
                or any(not t.done() for t in self.tasks.values()))

    def create_session(self, title="New task", approval_mode=None, role_id="general"):
        profile = self.profiles.get(role_id)
        workspace = None if profile["builtin"] else str(self.settings.workspace)
        return self.store.create_session(title, approval_mode, profile["id"], workspace)

    def sessions(self):
        return self.store.sessions(str(self.settings.workspace))

    def chat_profile(self, session_id=None, role_id="general"):
        if session_id:
            return self.teams.run_profile(self._check_session(self.store.session_scope(session_id)))
        return self.profiles.get(role_id)

    def _check_session(self, session):
        if session["role_workspace"] and Path(session["role_workspace"]) != self.settings.workspace:
            raise HarnessError("role_workspace", "Open the project that owns this agent and conversation.", "agents")
        if session["team_id"]:
            self.teams.access(session["team_id"])
        return session

    def session(self, session_id):
        return self._check_session(self.store.session(session_id))

    def run(self, run_id, after=0):
        run = self.store.run(run_id, after)
        self._check_session(self.store.session_scope(run["session_id"]))
        return run

    def session_busy(self, session_id):
        self._check_session(self.store.session_scope(session_id))
        with self.store.connect() as db:
            row = db.execute("SELECT 1 FROM runs WHERE session_id=? AND status IN (?,?,?)",
                             (session_id, *ACTIVE)).fetchone()
        return row is not None

    def start(self, session_id, prompt, model_id=None, *, handoff=None):
        if self.hubs.changing or self.imports.ui_busy:
            raise HarnessError("workspace_busy", "Wait for the active workspace operation to finish.", "runtime")
        session = self.session(session_id)
        direct = handoff is None
        if session["team_id"] and direct:
            handoff = self.teams.assignment(session["team_id"], session_id, prompt)
        profile = self.teams.run_profile(session)
        command, requested_skill = None, None
        if direct and prompt.lstrip().startswith("/"):
            command, requested_skill = chat_commands.select(prompt, self.profiles.scoped_skills(profile), profile)
            if command and command["kind"] == "mode":
                profile = chat_commands.mode_profile(profile, command, self.settings.root)
        parent = handoff and handoff["parent_run_id"]
        if not model_id and not profile.get("model_id") and parent:
            with self.store.connect() as db:
                model_id = db.execute("SELECT model_id FROM runs WHERE id=?", (parent,)).fetchone()["model_id"]
        model_id = profile.get("model_id") or model_id or self.settings.default_model
        config = self.settings.model(model_id)
        if command and command["kind"] == "create" and config.tool_mode == "disabled":
            raise HarnessError("command_tools_disabled", "Select a tool-enabled connection to create an agent or Skill in this chat.", "command")
        secrets = []
        if config.provider != "fake":
            config.url()
            secret = config.secret()
            # Snapshot credential and configuration for the whole run.
            config.api_key = secret
            secrets = [secret]
        messages = repair_incomplete(session["messages"])
        messages.append({"role":"user","content":prompt})
        execution = self.settings.execution.model_copy()
        if session["approval_mode"] is not None:
            execution.approval_mode = session["approval_mode"]
        budget = self.budgets[parent] if parent else StepBudget(execution.max_steps)
        key = self.store.begin_run(session_id, model_id, messages, handoff)
        self.budgets[key] = budget
        self.tasks[key] = asyncio.create_task(self._run(
            key, session, messages, config, secrets, execution, session["approval_mode"] == "all", profile, budget,
            command, requested_skill))
        return key

    async def _run(self, key, session, messages, config, secrets, execution, always_ask, profile, budget,
                   command, requested_skill):
        session_id = session["id"]
        async def emit(kind, data):
            self.store.event(key, kind, clean(data, secrets))
        async def approve(call_id, name, args):
            future = asyncio.get_running_loop().create_future()
            approval_id = uuid.uuid4().hex
            kind = tools.entries[name]["kind"]
            self.approvals[key] = (approval_id, future, kind, session_id)
            self.store.status(key, "awaiting_approval")
            target = {}
            if name.startswith("run_jupyter_"):
                target = {"execution_target": "JupyterHub", "kernel": tools.hub_status["kernel"],
                          "folder": tools.hub_status["folder"]}
            await emit("approval_required", {"approval_id": approval_id, "call_id": call_id,
                                             "name": name, "arguments": args, "kind": kind,
                                             "can_allow_all": kind == "execute" and not always_ask, **target})
            if session["team_id"]:
                self.store.notify_ancestors(key, "team_approval_required", {
                    "team_id": session["team_id"], "session_id": session_id, "run_id": key,
                    "role_id": profile["id"], "name": name})
            try:
                accepted = await asyncio.wait_for(future, 600)
                self.store.status(key, "running")
                await emit("approval_resolved", {"approved":accepted})
                return accepted
            except asyncio.TimeoutError as exc:
                raise HarnessError("approval_timeout", "Approval expired after 10 minutes.", "approval") from exc
            finally:
                self.approvals.pop(key, None)
        try:
            self.settings.workspace.mkdir(parents=True, exist_ok=True)
            await emit("run_started", {"provider":config.provider,"model":config.model,"role_id":profile["id"],
                       "profile_id": session["profile_id"], "profile_sha256": profile.get("sha256") or None,
                       "team_id":session["team_id"],"shared_step_limit":budget.limit,
                       "tool_mode":config.tool_mode,"workspace":str(self.settings.workspace)})
            if command:
                await emit("command_selected", {"command": command["command"], "kind": command["kind"],
                           "skill_id": command.get("skill_id"), "skill_sha256": (requested_skill or {}).get("sha256")})
            coordinates = profile["id"] in ("general", "product-manager")
            team_tools = TeamTools(self, session, key) if session["team_id"] or coordinates else None
            tools = ToolRegistry(self.settings, self.skills, hubs=self.hubs, session_id=session_id, imports=self.imports,
                                 profiles=self.profiles, profile=profile, team_tools=team_tools, operation_lock=self.workspace_lock)
            await run_turn(key, session_id, messages, config, tools, self.skills,
                           execution, self.store, emit, approve, self.model_factory,
                           execution_allowed=lambda: not always_ask and self.store.execution_allowed(session_id),
                           profile=profile, claim_step=budget.claim, requested_skill=requested_skill,
                           prompt_root=self.settings.root)
            result = messages[-1].get("content") if messages[-1]["role"] == "assistant" else None
            await self.teams.finish(key, "completed", clean(result, secrets))
            self.store.status(key, "completed")
            await emit("completed", {})
        except asyncio.CancelledError:
            await self.teams.finish(key, "cancelled", None)
            self.store.status(key, "cancelled")
            await emit("cancelled", {"message":"Stopped. Existing file changes are retained."})
        except HarnessError as exc:
            error = clean(exc.as_dict(), secrets)
            await self.teams.finish(key, "failed", None, error)
            self.store.status(key, "failed", error)
            await emit("error", error)
        except Exception:
            error = {"code":"internal_error","stage":"runtime","message":"Unexpected runtime error.","retryable":False}
            await self.teams.finish(key, "failed", None, error)
            self.store.status(key, "failed", error)
            await emit("error", error)
        finally:
            self.approvals.pop(key, None)
            self.budgets.pop(key, None)

    def decide(self, key, approval_id, accepted, allow_all_execution=False):
        item = self.approvals.get(key)
        if not item or item[0] != approval_id or item[1].done():
            raise HarnessError("approval_expired", "This approval is no longer pending.", "approval")
        if accepted and item[2] in {"write", "execute"}:
            self.teams.check_session_operation(self.store.session_scope(item[3]))
        if allow_all_execution:
            if not accepted or item[2] != "execute" or self.store.session(item[3])["approval_mode"] == "all":
                raise HarnessError("invalid_approval_scope", "Allow all applies only to an approved execution request.", "approval")
            self.store.set_execution_approval(item[3], True)
            self.store.event(key, "approval_policy_changed", {"session_id":item[3], "allow_all_execution":True})
        item[1].set_result(accepted)

    async def cancel(self, key):
        task = self.tasks.get(key)
        if task is None:
            return
        if not task.done():
            if not task.cancelling():
                self.store.status(key, "cancelling")
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if task.cancelled() and self.store.run(key)["status"] != "cancelled":
            self.budgets.pop(key, None)
            await self.teams.finish(key, "cancelled", None)
            self.store.status(key, "cancelled")
            self.store.event(key, "cancelled", {"message":"Stopped before execution started."})

    async def close(self):
        for key in list(self.tasks):
            await self.cancel(key)
        try:
            await self.hubs.close_all()
        finally:
            self.imports.close()
