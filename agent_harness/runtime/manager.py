import asyncio
import uuid
from .context import repair_incomplete
from .model import ModelClient
from .turn import run_turn
from .tools import ToolRegistry
from ..agent_profiles import AgentProfiles
from ..errors import HarnessError, clean
from ..hub_routes import HubSessions
from ..skill_import_routes import SkillImports

class RunManager:
    def __init__(self, settings, store, skills, model_factory=ModelClient):
        self.settings, self.store, self.skills = settings, store, skills
        self.model_factory = model_factory
        self.hubs = HubSessions(settings, store)
        self.imports = SkillImports(settings, skills)
        self.profiles = AgentProfiles(settings, skills)
        self.tasks, self.approvals = {}, {}

    def busy(self):
        return self.hubs.changing or self.imports.ui_busy or any(not t.done() for t in self.tasks.values())

    def create_session(self, title="New task", approval_mode=None, role_id="general"):
        profile = self.profiles.get(role_id)
        workspace = None if profile["builtin"] else str(self.settings.workspace)
        return self.store.create_session(title, approval_mode, role_id, workspace)

    def sessions(self):
        return self.store.sessions(str(self.settings.workspace))

    def session(self, session_id):
        session = self.store.session(session_id)
        if session["role_workspace"] and session["role_workspace"] != str(self.settings.workspace):
            raise HarnessError("role_workspace", "Open the workspace that owns this role conversation.", "agents")
        return session

    def run(self, run_id, after=0):
        run = self.store.run(run_id, after)
        self.session(run["session_id"])
        return run

    def start(self, session_id, prompt, model_id=None):
        if self.busy():
            raise HarnessError("workspace_busy", "One run is already using this workspace. Stop it or wait.", "runtime")
        session = self.session(session_id)
        profile = self.profiles.get(session["role_id"])
        model_id = model_id or profile.get("model_id") or self.settings.default_model
        config = self.settings.model(model_id)
        secrets = []
        if config.provider != "fake":
            config.url()
            secret = config.secret()
            # Snapshot credential and configuration for the whole run.
            config.api_key = secret
            secrets = [secret]
        messages = repair_incomplete(session["messages"])
        messages.append({"role":"user","content":prompt})
        self.store.save_messages(session_id, messages)
        key = self.store.create_run(session_id, model_id)
        execution = self.settings.execution.model_copy()
        if session["approval_mode"] is not None:
            execution.approval_mode = session["approval_mode"]
        self.tasks[key] = asyncio.create_task(
            self._run(key, session_id, messages, config, secrets, execution, session["approval_mode"] == "all", profile))
        return key

    async def _run(self, key, session_id, messages, config, secrets, execution, always_ask, profile):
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
                       "tool_mode":config.tool_mode,"workspace":str(self.settings.workspace)})
            tools = ToolRegistry(self.settings, self.skills, hubs=self.hubs, session_id=session_id, imports=self.imports,
                                 profiles=self.profiles, profile=profile)
            await run_turn(key, session_id, messages, config, tools, self.skills,
                           execution, self.store, emit, approve, self.model_factory,
                           execution_allowed=lambda: not always_ask and self.store.execution_allowed(session_id))
            self.store.status(key, "completed")
            await emit("completed", {})
        except asyncio.CancelledError:
            self.store.status(key, "cancelled")
            await emit("cancelled", {"message":"Stopped. Existing file changes are retained."})
        except HarnessError as exc:
            error = clean(exc.as_dict(), secrets)
            self.store.status(key, "failed", error)
            await emit("error", error)
        except Exception:
            error = {"code":"internal_error","stage":"runtime","message":"Unexpected runtime error.","retryable":False}
            self.store.status(key, "failed", error)
            await emit("error", error)
        finally:
            self.approvals.pop(key, None)

    def decide(self, key, approval_id, accepted, allow_all_execution=False):
        item = self.approvals.get(key)
        if not item or item[0] != approval_id or item[1].done():
            raise HarnessError("approval_expired", "This approval is no longer pending.", "approval")
        if allow_all_execution:
            if not accepted or item[2] != "execute" or self.store.session(item[3])["approval_mode"] == "all":
                raise HarnessError("invalid_approval_scope", "Allow all applies only to an approved execution request.", "approval")
            self.store.set_execution_approval(item[3], True)
            self.store.event(key, "approval_policy_changed", {"session_id":item[3], "allow_all_execution":True})
        item[1].set_result(accepted)

    async def cancel(self, key):
        task = self.tasks.get(key)
        if task and not task.done():
            self.store.status(key, "cancelling")
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                self.store.status(key, "cancelled")
                self.store.event(key, "cancelled", {"message":"Stopped before execution started."})

    async def close(self):
        for key in list(self.tasks):
            await self.cancel(key)
        try:
            await self.hubs.close_all()
        finally:
            self.imports.close()
