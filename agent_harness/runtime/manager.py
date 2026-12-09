import asyncio
import json
import uuid
from pathlib import Path
from typing import NamedTuple
from .context import repair_incomplete
from .model import ModelClient
from .read_recovery import browser_read_reply
from .task_recovery import TaskRecovery, replaces_task, task_context
from .turn import RunSteered, deliver_writer_outcome, run_turn
from .change_receipts import TurnChanges
from .tools import MUTATIONS, ToolRegistry
from .. import chat_commands, product_feedback
from ..agent_formats import REQUEST_GRANTS
from ..agent_profiles import AgentProfiles, source_conflict
from ..browser_apps import LocalBrowserApps
from ..browser_testing import BrowserTest, EdgeTestPage
from ..errors import HarnessError, clean
from ..goals import GoalRun, Goals, STOP_ERRORS
from ..git_workflow import GitWorkflow
from ..request_knowledge import RequestKnowledge
from ..hub_routes import HubSessions
from ..mcp_connections import McpConnections
from ..model_settings import remember_enforced_output
from ..operational_browser import OperationalBrowsers
from ..skill_import_routes import SkillImports, run_worker
from ..teams import Teams
from ..team_tools import TeamTools
from ..store import ACTIVE


class PendingApproval(NamedTuple):
    id: str
    future: asyncio.Future
    kind: str
    session_id: str
    can_allow_all: bool
    delivery_preview: dict | None


class StepBudget:
    def __init__(self, limit):
        self.limit, self.used = limit, 0
        self.goal_run, self.goal_policies = None, {}
        self.historical_goal = None
        self.resumed_delegates = set()

    def claim(self):
        if self.used >= self.limit:
            raise HarnessError("step_limit", "The initiating run and its delegated runs reached their shared model-step limit.", "runtime")
        self.used += 1

class RunManager:
    def __init__(self, settings, store, skills, model_factory=ModelClient):
        self.settings, self.store, self.skills = settings, store, skills
        self.store.bind_legacy_workspaces(settings.workspace)
        self.model_factory = model_factory
        self.browser_page_factory = EdgeTestPage
        self.operational_browsers = OperationalBrowsers(settings.execution.python_executable,
                                                       settings.execution.work_edge_profile)
        self.local_browser_apps = LocalBrowserApps(settings)
        self.git_workflow = GitWorkflow(settings, store)
        self.hubs = HubSessions(settings, store)
        self.mcp = McpConnections(settings.state_dir)
        self.imports = SkillImports(settings, skills)
        self.profiles = AgentProfiles(settings, skills)
        self.request_knowledge = RequestKnowledge(settings, store)
        self.teams = Teams(self)
        # Workspace changes require global idle, so one lock covers the selected local folder and its attached kernels.
        self.workspace_lock = asyncio.Lock()
        self.tasks, self.approvals = {}, {}
        self.budgets = {}
        self.goals = Goals(self)
        self.closing = False

    def busy(self):
        return (self.hubs.changing or self.imports.ui_busy or self.workspace_lock.locked()
                or any(not t.done() for t in self.tasks.values()))

    def role_workspace(self, profile):
        scoped = not profile["builtin"] or profile["id"] in {"request-writer", "request-auditor"}
        return str(self.settings.workspace) if scoped else None

    def create_session(self, title="New task", approval_mode=None, role_id="general", project_id=None, *,
                       request_trial=None, agent_teaching=None):
        profile = self.profiles.get(role_id)
        return self.store.create_session(title, approval_mode, profile["id"], self.role_workspace(profile),
                                         project_id=project_id, workspace=str(self.settings.workspace),
                                         request_trial=request_trial, agent_teaching=agent_teaching)

    def sessions(self, project_id=None, query=""):
        return self.store.sessions(str(self.settings.workspace), project_id, query)

    def chat_profile(self, session_id=None, role_id="general"):
        if session_id:
            return self.session_profile(self._check_session(self.store.session_scope(session_id)))
        return self.profiles.get(role_id)

    def session_profile(self, session):
        profile = self.teams.run_profile(session)
        if session.get("agent_teaching"):
            allowed = {"read_file", "preview_agent", "save_agent"}.intersection(profile["tools"])
            return {**profile, "tools": sorted(allowed)}
        trial = session.get("request_trial")
        if not trial:
            return profile
        if profile["id"] != trial["role_id"] or profile["sha256"] != trial["profile_sha256"]:
            raise HarnessError("file_conflict", "The trial is tied to the previous definition. Open a new trial for the current agent.", "agents")
        allowed = REQUEST_GRANTS["checklist-draft"].intersection(profile["tools"])
        instructions = (profile["instructions"] + "\n\nThis is an isolated trial. Use the selected learned "
                        "policy and the fictional request. Saved checklists are trial artifacts.")
        return {**profile, "tools": sorted(allowed), "instructions": instructions}

    def _check_session(self, session):
        if session["project_id"] and session["project_workspace"] != str(self.settings.workspace):
            raise HarnessError("project_workspace", "Open the workspace that owns this chat project.")
        if session["role_workspace"] and Path(session["role_workspace"]) != self.settings.workspace:
            raise HarnessError("role_workspace", "Open the project that owns this agent and conversation.", "agents")
        if session["team_id"]:
            self.teams.access(session["team_id"])
        if not session["workspace"] or Path(session["workspace"]) != self.settings.workspace:
            raise HarnessError("session_workspace", "Open this conversation's original workspace to continue.", "workspace")
        return session

    def session(self, session_id):
        return self._check_session(self.store.session(session_id))

    def pending_input(self, session, *, latest_run=None):
        messages = session["messages"]
        if not messages or messages[-1]["role"] != "assistant":
            return None
        last = messages[-1]
        pending = last.get("_pending_input")
        if not pending and not last.get("_pending_read"):
            return None
        latest = latest_run or self.store.latest_run(session["id"])
        if not latest or latest["status"] != "needs_input":
            return None
        if pending:
            # Bound team agents run under their workflow slot with a separate profile ID.
            roles = (session["role_id"], session["profile_id"] or session["role_id"])
            if pending["run_id"] != latest["id"] or pending.get("role_id", roles[0]) not in roles:
                return None
            return pending
        # Earlier chats can already have a saved browser or Issue question.
        objective = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        return {"run_id": latest["id"], "objective": objective, "question": last["content"]}

    def supplement(self, session_id, run_id, message_id, content):
        session = self.session(session_id)
        content = content.strip()
        if not content:
            raise HarnessError("invalid_run_message", "Enter the information to add to this chat.", "runtime")
        if run_id is None:
            self.store.add_session_note(session_id, message_id, content)
            return {"message_id": message_id, "delivery": "note", "state": "saved"}
        run = self.store.run(run_id, 2**63 - 1)
        if run["session_id"] != session_id or run["chat_cleared"]:
            raise KeyError(run_id)
        prior = self.store.delivered_input(run_id, message_id)
        if prior:
            if prior["content"] != content or prior["delivery"] not in {"answer", "supplement"}:
                raise HarnessError("invalid_run_message", "This message ID already has different input.", "runtime")
            return {"message_id": message_id, "delivery": prior["delivery"], "state": prior["state"],
                    "run_id": prior["next_run_id"] or run_id}
        if browser_read_reply(content):
            continued = self.store.delivered_input(run_id, "browser-return")
            if continued:
                return {"message_id": message_id, "delivery": "answer", "state": "applied",
                        "run_id": continued["next_run_id"]}
        if run["status"] in {"running", "awaiting_approval"}:
            return {**self.queue_run_message(run_id, message_id, content, "supplement"), "run_id": run_id}
        if run["status"] != "needs_input":
            raise HarnessError("run_input_closed", "This run is no longer waiting for this input.", "runtime")
        resumed = self.start(session_id, content, run["model_id"], answer_to=run_id, input_id=message_id)
        return {"message_id": message_id, "delivery": "answer", "state": "applied", "run_id": resumed}

    def return_to_browser_read(self, session_id, run_id):
        session = self.session(session_id)
        previous = self.store.run(run_id, 2**63 - 1)
        if previous["session_id"] != session_id or previous["chat_cleared"]:
            raise KeyError(run_id)
        if continuation := self.store.followup_run(run_id):
            return continuation
        pending = self.pending_input(session)
        if not pending or pending["run_id"] != run_id or (pending.get("browser_read") or {}).get("action") != "sign_in":
            raise HarnessError("run_input_closed", "This browser question is no longer open.", "browser")
        return self.supplement(session_id, run_id, "browser-return", "proceed")["run_id"]

    def run(self, run_id, after=0):
        run = self.store.run(run_id, after)
        self._check_session(self.store.session_scope(run["session_id"]))
        pending = self.approvals.get(run_id)
        if pending and not pending.future.done() and pending.delivery_preview:
            run["pending_delivery_approval"] = pending.delivery_preview
        budget = self.budgets.get(run_id)
        run["accepts_steering"] = (run["status"] in {"running", "awaiting_approval"} and bool(run["steering_open"])
                                   and not (budget and budget.goal_run == run_id))
        run["queued_messages"] = self.store.queued_run_messages(run_id, "steer") + self.store.queued_run_messages(run_id, "after_success")
        run["followup_run_id"] = self.store.followup_run(run_id)
        if run["status"] == "needs_input" and not run["followup_run_id"]:
            pending_read = self.pending_input(self.session(run["session_id"]))
            if pending_read and pending_read["run_id"] == run_id and pending_read.get("browser_read"):
                browser = self.operational_browsers.current(run["session_id"], self.settings.workspace)
                run["browser_state"] = browser.status() if browser else {"state": "closed"}
        return run

    def queue_run_message(self, key, message_id, content, delivery):
        self.run(key, 2**63 - 1)
        if delivery not in {"steer", "supplement", "after_success"} or not content.strip():
            raise HarnessError("invalid_run_message", "Enter a message and choose when to apply it.", "runtime")
        budget = self.budgets.get(key)
        immediate = delivery in {"steer", "supplement"}
        if immediate and budget and budget.goal_run == key:
            raise HarnessError("run_input_closed", "Use Stop or queue a message for after this goal finishes.", "runtime")
        message, added = self.store.queue_run_message(key, message_id, content.strip(), delivery)
        if added:
            self.store.event(key, "run_message_queued", {"message_id": message_id, "delivery": delivery})
        pending = self.approvals.get(key)
        if added and immediate and pending and not pending.future.done():
            pending.future.set_result(None)
        return message

    def browser_report(self, run_id):
        self.run(run_id, 2**63 - 1)
        with self.store.connect() as db:
            row = db.execute("SELECT data FROM events WHERE run_id=? AND type='browser_report' ORDER BY seq DESC LIMIT 1",
                             (run_id,)).fetchone()
        if row is None:
            raise HarnessError("browser_report_unavailable", "Wait for the test to finish before opening its report.", "browser")
        return json.loads(row["data"])

    def session_busy(self, session_id):
        self._check_session(self.store.session_scope(session_id))
        with self.store.connect() as db:
            row = db.execute("SELECT 1 FROM runs WHERE session_id=? AND status IN (?,?,?)",
                             (session_id, *ACTIVE)).fetchone()
        return row is not None

    def start(self, session_id, prompt, model_id=None, *, handoff=None, goal=None, selected_skill_ids=(), followup_parent=None,
              browser_job=None, browser_binding=None, audit_handoff=None, issue_reference=None, answer_to=None, input_id=None,
              answer_parent_run=None, member_budget=None):
        if self.hubs.changing or self.imports.ui_busy:
            raise HarnessError("workspace_busy", "Wait for the active workspace operation to finish.", "runtime")
        session = self.session(session_id)
        direct = handoff is None
        pending = None
        if direct and not (goal or browser_job or audit_handoff or followup_parent) and (answer_to or not prompt.lstrip().startswith("/")):
            pending = self.pending_input(session)
        if answer_to and (not pending or pending["run_id"] != answer_to):
            raise HarnessError("run_input_closed", "This question has already been answered or superseded.", "runtime")
        input_parent = pending["run_id"] if pending else None
        if pending and pending.get("browser_read") and input_id is None:
            input_id = uuid.uuid4().hex
        if pending and replaces_task(prompt):
            # Keep the delivery ID for retries. The new task has no answer to relay to the previous worker.
            pending = None
        if pending:
            if not model_id:
                model_id = self.store.latest_run(session_id)["model_id"]
            if not selected_skill_ids:
                selected_skill_ids = pending.get("skill_ids", ())
        recovery = goal and goal["action"] == "recover"
        if session["team_id"] and direct and not recovery:
            handoff = self.teams.assignment(session["team_id"], session_id, prompt)
            if answer_parent_run:
                handoff["answer_parent_run"] = answer_parent_run
        profile = self.session_profile(session)
        if (profile["id"] == "testing") != (browser_job is not None):
            raise HarnessError("browser_job_required", "Start a browser test with its local target and expectations.", "browser")
        if browser_job is not None:
            fixed = browser_job.model_dump(exclude={"url", "task"})
            profile = {**profile, "instructions": profile["instructions"] + "\n\nOperator-supplied test data\n" + json.dumps(fixed)}
        command, requested_skill = None, None
        pin = session.get("agent_teaching")
        teaching = None
        if audit_handoff:
            if profile["id"] != "request-auditor":
                raise HarnessError("independent_audit_required", "Open the audit with Request Auditor.", "requests")
            allowed = {"get_request_checklist", "search_knowledge", "list_knowledge", "audit_request_checklist"}
            instructions = (profile["instructions"] + f"\n\nReview checklist {audit_handoff['checklist_id']} at draft revision "
                            f"{audit_handoff['revision']}. The runtime checks the supplied revision and source versions. "
                            "Stop and report if the selected revision or its sources changed.")
            profile = {**profile, "tools": sorted(allowed.intersection(profile["tools"])), "instructions": instructions}
        elif direct and not goal and browser_job is None and not answer_to and chat_commands.begins(prompt.lstrip().casefold(), product_feedback.COMMAND):
            product_feedback.original_wording(prompt, session["messages"])
            command = {"command": product_feedback.COMMAND, "kind": "feedback"}
            profile = {**profile, "tools": [], "skills": [], "skill_names": [], "instructions": product_feedback.INSTRUCTIONS}
            selected_skill_ids = ()
        elif pin:
            teaching = self.profiles.get(pin["role_id"])
            if teaching["sha256"] != pin["sha256"]:
                raise source_conflict()
            command = {"command": "teach agent", "kind": "teaching", "preview_only": chat_commands.agent_preview_only(prompt)}
            instruction = (f"Teach only workspace agent {teaching['id']} using its source at {teaching['source_path']}. "
                           "Read the current source. Use preview_agent with the full revised definition, preserving "
                           "unrelated instructions, settings and comments. Apply only a reusable correction. "
                           "Keep facts and changes about a single request in its original chat. If the correction "
                           "could apply to either, ask which the user means. Summarize the rule in everyday language. "
                           "Use save_agent only when a reusable update is authorized and the tool is available.")
            profile = {**profile, "instructions": profile["instructions"] + "\n\n" + instruction}
        elif direct and not goal and browser_job is None and not answer_to:
            if prompt.lstrip().startswith("/"):
                command, requested_skill = chat_commands.select(prompt, self.profiles.scoped_skills(profile), profile)
            elif ("create_agent" in profile["tools"] and chat_commands.NATURAL_AGENT_CREATION.match(prompt.lstrip())):
                command = {"command": "create agent", "kind": "authoring",
                           "preview_only": chat_commands.agent_preview_only(prompt)}
            if command and command["kind"] == "mode":
                profile = chat_commands.mode_profile(profile, command, self.settings.root)
            elif (command and command["kind"] == "authoring") or (requested_skill and requested_skill["id"] == "create-agent"):
                allowed = chat_commands.AGENT_CREATION_TOOLS.intersection(profile["tools"])
                profile = {**profile, "tools": sorted(allowed)}
        selected_skills = {}
        if requested_skill:
            selected_skills[requested_skill["id"]] = requested_skill
        if selected_skill_ids or selected_skills:
            scope = self.profiles.scoped_skills(profile)
            for skill_id in dict.fromkeys(selected_skill_ids):
                if skill_id not in selected_skills:
                    selected_skills[skill_id] = chat_commands.load_selected_skill(scope, skill_id, profile)
            bodies = list(selected_skills.values()) + [entry for entry in getattr(scope, "preloaded", ())
                                                       if entry["id"] not in selected_skills]
            if sum(len(entry["instructions"]) for entry in bodies) > 30000:
                raise HarnessError("skill_too_large", "Combined Skill instructions exceed 30,000 characters for the turn.", "command")
        parent = answer_parent_run or (handoff and handoff["parent_run_id"])
        if not model_id and not profile.get("model_id") and parent:
            with self.store.connect() as db:
                model_id = db.execute("SELECT model_id FROM runs WHERE id=?", (parent,)).fetchone()["model_id"]
        if goal and goal["action"] != "start" and profile.get("model_id") not in (None, goal["model_id"]):
            raise HarnessError("goal_model", "Restore the agent's original model connection before resuming.", "goal")
        model_id = profile.get("model_id") or model_id or self.settings.default_model
        config = self.settings.model(model_id)
        if pending and pending.get("team_question") and (config.tool_mode == "disabled" or
                (config.tool_mode == "native" and not config.supports_native_tools())):
            raise HarnessError("tools_disabled", "Choose a tool-enabled connection to resume the member's assignment.", "team")
        if browser_job is not None and (config.tool_mode == "disabled" or
                                        (config.tool_mode == "native" and not config.supports_native_tools())):
            raise HarnessError("tools_disabled", "Choose a tool-enabled connection to run a browser test.", "browser")
        if audit_handoff and (config.tool_mode == "disabled" or (config.tool_mode == "native" and not config.supports_native_tools())):
            raise HarnessError("tools_disabled", "Choose a tool-enabled connection to run an independent audit.", "requests")
        if goal and (config.tool_mode == "disabled" or "run_command" not in profile["tools"]
                     or session["execution_target"] != "local"):
            raise HarnessError("goal_unavailable", "Use a tool-enabled model, a local execution target, and an "
                               "agent with local command access to pursue a delivery goal.", "goal")
        if command and command["kind"] == "create" and config.tool_mode == "disabled":
            raise HarnessError("command_tools_disabled", "Select a tool-enabled connection to create an agent or Skill in this chat.", "command")
        if command and command["kind"] == "feedback" and (config.tool_mode == "disabled" or
                                                         (config.tool_mode == "native" and not config.supports_native_tools())):
            raise HarnessError("command_tools_disabled", "Select a tool-enabled connection to draft product feedback.", "command")
        secrets = []
        if config.provider != "fake":
            config.url()
            secret = config.secret()
            # Snapshot credential and configuration for the whole run.
            config.api_key = secret
            secrets = [secret]
        messages = repair_incomplete(session["messages"])
        if not recovery:
            message = {"role": "user", "content": prompt}
            if pending:
                message["_input_answer"] = pending
                if member_budget is not None:
                    message["_collected_member_result"] = True
                if session["team_id"] and not answer_parent_run:
                    message["_direct_member_answer"] = True
                if answer_to:
                    message["_explicit_answer"] = True
            if goal and goal["action"] == "resume":
                message["_goal_control"] = "resume"
            messages.append(message)
        execution = self.settings.execution.model_copy()
        if session["approval_mode"] is not None:
            execution.approval_mode = session["approval_mode"]
        budget = self.budgets[parent] if parent else member_budget or StepBudget(execution.max_steps)
        previous_goal = self.store.delegated_goal_for_answer(pending["run_id"]) if pending and session["team_id"] else None
        inherited_mode = budget.goal_policies.get(parent)
        if previous_goal:
            root, inherited_mode, active = previous_goal
            if active and root in self.budgets:
                budget = self.budgets[root]
            else:
                # A historical goal no longer owns execution or cancellation, but its delegated authority still applies.
                budget.historical_goal = root
        if inherited_mode:
            modes = ("trusted", "execution", "all")
            execution.approval_mode = max(execution.approval_mode, inherited_mode, key=modes.index)
        key = self.store.begin_run(session_id, model_id, messages, handoff,
                                   bind_goal=(lambda db, rid, model: self.goals.bind(db, goal, rid, model)) if goal else None,
                                   recover_run=goal["run_id"] if recovery else None, followup_parent=followup_parent,
                                   input_parent=input_parent, input_id=input_id, member_result=member_budget is not None)
        if goal:
            budget.goal_run = key
        if budget.goal_run or budget.historical_goal:
            budget.goal_policies[key] = execution.approval_mode
        self.budgets[key] = budget
        if audit_handoff:
            self.store.event(key, "request_audit_handoff", clean(audit_handoff, secrets))
        self.tasks[key] = asyncio.create_task(self._run(
            key, session, messages, config, secrets, execution, execution.approval_mode == "all", profile, budget,
            command, requested_skill, goal, model_id, teaching, tuple(selected_skills.values()), browser_job, browser_binding,
            audit_handoff, issue_reference))
        if previous_goal and budget.goal_run:
            # The initiating delegate already returned its question. The root no longer awaits this new task.
            budget.resumed_delegates.add(key)
        return key

    def resume_member_answers(self, run_id=None):
        if self.closing:
            return
        for row in self.teams.ready_member_answers(run_id):
            receipt = json.loads(row["data"])
            budget = self.budgets.get(row["run_id"])
            if budget is None:
                budget = StepBudget(min(receipt["limit"], self.settings.execution.max_steps))
                budget.used = receipt["used"]
            try:
                self.start(row["session_id"], row["content"], answer_to=row["parent_run_id"],
                           input_id="member-result-" + row["run_id"], member_budget=budget)
            except HarnessError as exc:
                if exc.code != "run_input_closed":
                    self.store.event(row["parent_run_id"], "team_return_waiting", {"message": exc.message})

    async def _run(self, key, session, messages, config, secrets, execution, always_ask, profile, budget,
                   command, requested_skill, goal, model_id, teaching, selected_skills, browser_job, browser_binding,
                   audit_handoff, issue_reference=None):
        session_id = session["id"]
        pursuit = None
        tools = None
        browser_test = BrowserTest(browser_job, self.browser_page_factory) if browser_job else None
        history_start = len(messages) - 1 if browser_test else 0
        def check_current(*, final=False):
            if final and goal is None:
                if not self.store.seal_steering(key):
                    raise RunSteered()
            elif self.store.steer_pending(key):
                raise RunSteered()

        def record_member_answer():
            user, _ = task_context(messages)
            if not user.get("_direct_member_answer") or budget.goal_run or budget.historical_goal:
                return False
            self.store.event(key, "team_answer_ready", {"question_run": user["_input_answer"]["run_id"],
                                                      "limit": budget.limit, "used": budget.used})
            return True

        async def emit(kind, data):
            safe = clean(data, secrets)
            self.store.event(key, kind, safe)
            if teaching and kind == "tool_result" and data["name"] == "save_agent" and data["ok"]:
                saved = data["result"]["agent"]
                self.store.teaching_saved(session_id, saved["id"], saved["sha256"])
            if kind == "output_budget_adjusted" and data["scope"] == "turn" and data["reason"] == "output_limit_rejected":
                try:
                    remember_enforced_output(self.settings, model_id, config, data["output_tokens"])
                except (OSError, ValueError, HarnessError):
                    self.store.event(key, "capability_save_failed", {"message": "Could not save the observed output limit."})
            if pursuit is not None:
                await pursuit.observe(kind, safe)
        async def approve(call_id, name, args):
            future = asyncio.get_running_loop().create_future()
            approval_id = uuid.uuid4().hex
            entry = tools.entries[name]
            kind = entry["kind"]
            target = {}
            preview = None
            if entry.get("approval_context"):
                details = await run_worker(entry["approval_context"], args)
                target = {"execution_target": details.get("execution_target"), "delivery_target": details.get("execution_target"),
                          "delivery_revision": details.get("revision"),
                          "delivery_stage": details.get("approval_operation") or name}
                preview = clean({"approval_id": approval_id, "cwd": details["cwd"], "argv": details["argv"]}, secrets)
            if entry.get("approval_preview"):
                target["operation_preview"] = entry["approval_preview"](args)
            check_current()
            can_allow_all = kind == "execute" and not always_ask
            if kind == "mcp_write":
                target["execution_target"] = self.mcp.approval_target(args["server"])
            self.approvals[key] = PendingApproval(approval_id, future, kind, session_id, can_allow_all, preview)
            self.store.status(key, "awaiting_approval")
            if name.startswith("run_jupyter_"):
                target = {"execution_target": "JupyterHub", "kernel": tools.hub_status["kernel"],
                          "folder": tools.hub_status["folder"]}
            await emit("approval_required", {"approval_id": approval_id, "call_id": call_id,
                                             "name": name, "arguments": args, "kind": kind,
                                             "can_allow_all": can_allow_all, **target})
            if session["team_id"]:
                self.store.notify_ancestors(key, "team_approval_required", {
                    "team_id": session["team_id"], "session_id": session_id, "run_id": key,
                    "role_id": profile["id"], "name": name})
            try:
                accepted = await asyncio.wait_for(future, 600)
                self.store.status(key, "running")
                if accepted is None:
                    await emit("approval_resolved", {"approved": False, "superseded": True,
                                                     "approval_id": approval_id, "call_id": call_id})
                    raise RunSteered()
                check_current()
                await emit("approval_resolved", {"approved":accepted, "approval_id":approval_id, "call_id":call_id})
                if accepted and entry.get("approve_once"):
                    entry["approve_once"](args, approval_id, key, call_id)
                return accepted
            except asyncio.TimeoutError as exc:
                raise HarnessError("approval_timeout", "Approval expired after 10 minutes.", "approval") from exc
            finally:
                self.approvals.pop(key, None)
        try:
            self.settings.workspace.mkdir(parents=True, exist_ok=True)
            origin = budget.goal_run or budget.historical_goal
            delegation = {}
            if origin and key != origin:
                delegation["delegated_goal"] = {"run_id": origin, "approval_mode": execution.approval_mode}
            await emit("run_started", {"provider":config.provider,"model":config.model,"role_id":profile["id"],
                       "role_name": profile.get("display_name") or profile["name"],
                       "profile_id": session["profile_id"], "profile_sha256": profile.get("sha256") or None,
                       "team_id":session["team_id"],"shared_step_limit":budget.limit,
                       "tool_mode":config.tool_mode,"workspace":str(self.settings.workspace), **delegation})
            library = self.request_knowledge
            if session.get("request_trial"):
                library = library.for_trial(session_id)
                await emit("request_trial_started", session["request_trial"])
            if command:
                await emit("command_selected", {"command": command["command"], "kind": command["kind"],
                           "skill_id": command.get("skill_id"), "skill_sha256": (requested_skill or {}).get("sha256")})
            coordinates = profile["id"] in ("general", "product-manager")
            collecting_result = bool(messages[-1].get("_collected_member_result"))
            team_tools = TeamTools(self, session, key, collecting_result=collecting_result) if session["team_id"] or coordinates else None
            feedback = command and command["kind"] == "feedback"
            authoring = bool(teaching or (command and command["kind"] == "authoring")
                             or (requested_skill and requested_skill["id"] == "create-agent"))
            preview_only = bool(command and command.get("preview_only"))
            async def registry():
                wording = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
                active = profile
                if authoring and preview_only:
                    active = {**profile, "tools": [name for name in profile["tools"] if name not in {"create_agent", "save_agent"}]}
                special_command = command and command["kind"] != "skill"
                ordinary = not (special_command or goal or browser_test or audit_handoff or authoring or session.get("request_trial"))
                result = ToolRegistry(self.settings, self.skills, hubs=self.hubs, session_id=session_id, imports=self.imports,
                                      profiles=self.profiles, profile=active, team_tools=team_tools,
                                      operation_lock=self.workspace_lock, request_knowledge=library, mcp=self.mcp,
                                      user_wording=wording, teaching=teaching, browser_test=browser_test, audit_handoff=audit_handoff,
                                      git_workflow=self.git_workflow,
                                      operational_browsers=self.operational_browsers if ordinary else None,
                                      local_browser_apps=self.local_browser_apps if ordinary else None)
                if feedback and chat_commands.begins(wording.lstrip().casefold(), product_feedback.COMMAND):
                    original = product_feedback.original_wording(wording, messages[:-1])
                    product_feedback.register_feedback_tool(result, self.store, key, profile["id"], original, secrets)
                if result.writer and config.tool_mode != "disabled":
                    await run_worker(result.writer.prepare, library, result.files, result.entries, messages)
                return result

            tools = await registry()
            def save_receipt(report):
                self.store.save_receipt(key, clean(report, secrets))
            tools.changes = TurnChanges(tools.files, save_receipt, self.store.receipt(key))
            save_receipt(tools.changes.report())
            async def run_round(*, claim_step=budget.claim, **options):
                nonlocal tools, preview_only, teaching, issue_reference
                options.setdefault("seen_calls", set())
                options["task_failures"] = TaskRecovery()
                while True:
                    try:
                        await run_turn(key, session_id, messages, config, tools, self.skills,
                                       execution, self.store, emit, approve, self.model_factory,
                                       execution_allowed=lambda: not always_ask and self.store.execution_allowed(session_id),
                                       profile=tools.profile, claim_step=claim_step, requested_skill=requested_skill,
                                       selected_skills=selected_skills, authoring_request=command and command["kind"],
                                       prompt_root=self.settings.root, check_current=check_current, history_start=history_start,
                                       issue_reference=issue_reference, **options)
                        return
                    except RunSteered:
                        if tools.writer and (tools.writer.saved or tools.writer.failed):
                            await deliver_writer_outcome(tools.writer, messages, self.store, key, session_id, emit)
                        messages[:] = repair_incomplete(messages)
                        corrections = self.store.apply_steering(key, session_id, messages)
                        if any(replaces_task(item["content"]) for item in corrections):
                            options["task_failures"] = TaskRecovery()
                            issue_reference = None
                        else:
                            options["task_failures"].failure_step = None
                        if authoring:
                            for correction in corrections:
                                preview_only = chat_commands.agent_preview_only(correction["content"], preview_only)
                            if teaching:
                                saved = self.store.session(session_id)["agent_teaching"]
                                teaching = self.profiles.get(saved["role_id"])
                                if teaching["sha256"] != saved["sha256"]:
                                    raise source_conflict()
                        if tools.writer or feedback or authoring:
                            changes = tools.changes
                            tools = await registry()
                            tools.changes = changes
            if goal:
                pursuit = GoalRun(self.goals, goal, key, tools, secrets)
                await pursuit.run(messages, run_round, budget)
            else:
                await run_round()
            result = messages[-1].get("content") if messages[-1]["role"] == "assistant" else None
            await self.teams.finish(key, "completed", clean(result, secrets))
            direct_answer = record_member_answer()
            self.store.status(key, "completed")
            await emit("completed", {})
            if direct_answer:
                self.resume_member_answers(key)
            followups = self.store.queued_run_messages(key, "after_success")
            if followups and not self.closing:
                prompt = "\n\n".join(item["content"] for item in followups)
                try:
                    followup_id = self.start(session_id, prompt, model_id, followup_parent=key)
                except HarnessError as exc:
                    await emit("run_followup_waiting", {"message": exc.message})
                except Exception:
                    await emit("run_followup_waiting", {"message": "Could not start the queued message. Open it as a draft."})
                else:
                    await emit("run_followup_started", {"run_id": followup_id, "count": len(followups)})
        except asyncio.CancelledError:
            if tools and tools.writer and (tools.writer.saved or tools.writer.failed):
                await deliver_writer_outcome(tools.writer, messages, self.store, key, session_id, emit)
            if goal and self.closing:
                self.goals.interrupted(key)
                self.store.status(key, "interrupted")
                await emit("interrupted", {"message": "Service stopped. The goal checkpoint was retained."})
                return
            if goal:
                self.goals.stop(key, "Stopped by the user.")
            await self.teams.finish(key, "cancelled", None)
            self.store.status(key, "cancelled")
            await emit("cancelled", {"message":"Stopped. Existing file changes are retained."})
        except HarnessError as exc:
            error = clean(exc.as_dict(), secrets)
            task_status = {"task_input_required": "needs_input", "task_blocked": "blocked"}.get(exc.code)
            if goal:
                paused = exc.code in STOP_ERRORS or task_status == "needs_input"
                self.goals.stop(key, error["message"], "paused" if paused else "blocked")
            await self.teams.finish(key, task_status or "failed", None, error)
            direct_answer = task_status == "needs_input" and record_member_answer()
            self.store.status(key, task_status or "failed", error)
            await emit(task_status or "error", error)
            if direct_answer or (task_status == "needs_input" and messages[-1].get("_pending_input", {}).get("team_question")):
                self.resume_member_answers(key)
        except Exception:
            error = {"code":"internal_error","stage":"runtime","message":"Unexpected runtime error.","retryable":False}
            if goal:
                self.goals.stop(key, error["message"], "blocked")
            await self.teams.finish(key, "failed", None, error)
            self.store.status(key, "failed", error)
            await emit("error", error)
        finally:
            if budget.goal_run == key and budget.resumed_delegates:
                # The root has terminated. Stop detached answer runs locally, including any not yet started.
                budget.goal_run = None
                await asyncio.gather(*(self.cancel(delegate) for delegate in tuple(budget.resumed_delegates)))
            budget.resumed_delegates.discard(key)
            if browser_test is not None:
                state = self.store.run(key, 2**63 - 1)
                error = (state["error"] or {}).get("message")
                report = browser_test.report(error or ("Test interrupted." if state["status"] != "completed" else None))
                await emit("browser_report", {**report, **(browser_binding or {}), "run_id": key,
                                               "download_url": f"/api/runs/{key}/browser-report"})
                try:
                    await browser_test.close()
                except Exception:
                    await emit("browser_cleanup_failed", {"message": "Edge did not confirm that the isolated test window closed."})
            self.approvals.pop(key, None)
            budget.goal_policies.pop(key, None)
            self.budgets.pop(key, None)

    def decide(self, key, approval_id, accepted, allow_all_execution=False):
        item = self.approvals.get(key)
        if not item or item.id != approval_id or item.future.done():
            raise HarnessError("approval_expired", "This approval is no longer pending.", "approval")
        if accepted and item.kind in MUTATIONS:
            self.teams.check_session_operation(self.store.session_scope(item.session_id))
        if allow_all_execution:
            if not accepted or not item.can_allow_all or self.store.session(item.session_id)["approval_mode"] == "all":
                raise HarnessError("invalid_approval_scope", "Allow all applies only to an approved execution request.", "approval")
            self.store.set_execution_approval(item.session_id, True)
            self.store.event(key, "approval_policy_changed", {"session_id":item.session_id, "allow_all_execution":True})
        item.future.set_result(accepted)

    async def cancel(self, key):
        task = self.tasks.get(key)
        if not self.closing and (task is None or task.done()):
            try:
                run = self.store.run(key, 2**63 - 1)
            except KeyError:
                return
            if run["status"] == "needs_input":
                session = self.session(run["session_id"])
                pending = self.pending_input(session)
                if pending and pending["run_id"] == key and (pending.get("team_question") or pending.get("browser_read")):
                    self.store.status(key, "cancelled")
                    message = "Stopped while waiting for Edge." if pending.get("browser_read") else "Stopped while waiting for a team answer."
                    self.store.event(key, "cancelled", {"message": message})
                    if pending.get("browser_read"):
                        await self.operational_browsers.stop(run["session_id"])
        if task is None:
            return
        budget = self.budgets.get(key)
        root = budget.goal_run if budget else None
        if root and not self.closing:
            self.goals.stop(root, "Stopped by the user.")
            if root != key and not self.tasks[root].cancelling() and not self.tasks[root].done():
                if self.tasks[root] is asyncio.current_task():
                    raise asyncio.CancelledError()
                await self.cancel(root)
                return
        if not task.done():
            if not task.cancelling():
                self.store.status(key, "cancelling")
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if not self.closing:
            session_id = self.store.run(key, 2**63 - 1)["session_id"]
            await self.operational_browsers.close(session_id)
        if task.cancelled() and self.store.run(key)["status"] != "cancelled":
            self.budgets.pop(key, None)
            if budget:
                budget.goal_policies.pop(key, None)
                budget.resumed_delegates.discard(key)
            if root == key and self.closing:
                self.goals.interrupted(key)
                self.store.status(key, "interrupted")
                return
            await self.teams.finish(key, "cancelled", None)
            self.store.status(key, "cancelled")
            self.store.event(key, "cancelled", {"message":"Stopped before execution started."})

    async def close(self):
        self.closing = True
        for key in list(self.tasks):
            await self.cancel(key)
        try:
            await self.operational_browsers.close()
        finally:
            try:
                await self.local_browser_apps.close()
            finally:
                try:
                    await self.hubs.close_all()
                finally:
                    self.imports.close()
