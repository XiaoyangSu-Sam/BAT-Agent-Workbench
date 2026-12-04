"""Model tools bound to one member and one run; callers cannot select the sending identity."""
import asyncio
import inspect

from .errors import HarnessError
from .skill_import_routes import run_worker
from .team_revision import passed_tests, snapshot, test_runner


def string(limit):
    return {"type": "string", "minLength": 1, "maxLength": limit}


class TeamTools:
    def __init__(self, manager, session, run_id):
        self.manager, self.teams = manager, manager.teams
        self.team_id, self.session_id, self.role = session["team_id"], session["id"], session["role_id"]
        self.origin = None if self.team_id else self.session_id
        self.run_id = run_id

    def register(self, register):
        def add(name, description, properties, required, fn, kind="read"):
            async def scoped(**args):
                if not self.team_id and self.origin:
                    if name == "delegate_task":
                        if self.role == "product-manager" and args["role_id"] != "coding":
                            raise HarnessError("delegation_denied", "The Product Manager can delegate directly to Coding.", "team")
                        self.manager.profiles.get(args["role_id"])
                    self.team_id = self.teams.private_team(self.origin, create=name in {"delegate_task", "submit_plan"})
                    if not self.team_id:
                        if name == "team_board":
                            return {"members": [], "tasks": [], "messages": [], "plan": None,
                                    "message": "This conversation has no project team yet."}
                        raise HarnessError("team_required", "Delegate a task or propose a team plan first.", "team")
                    self.session_id = self.teams.role_session(self.team_id, self.role)
                result = fn(**args)
                return await result if inspect.isawaitable(result) else result
            register(name, description, properties, required, scoped if self.origin else fn, kind)
        key = string(100)
        add("team_board", "Read the members, plan, recent messages, linked runs and review receipts of this team.",
            {}, [], self.board)
        add("read_team_chat", "Read recent conversation text and run links from an explicitly joined team chat.",
            {"session_id": key}, ["session_id"], lambda session_id: self.teams.read_chat(self.team_id, session_id))
        add("send_team_message", "Post a message to this team or address one of its members by role ID.",
            {"content": string(8000), "to_role": key}, ["content"], self.send, "coordination")
        add("inspect_changes", "Read revision-bound changes and verification evidence for a completed Coding task.",
            {"task_id": key}, ["task_id"], self.inspect)
        if self.role in ("general", "product-manager"):
            add("delegate_task", "Start a real run in a teammate's chat and wait for its linked result. General can "
                "dispatch to other members. The Product Manager can send Coding work directly. Use follow_up_of "
                "to connect rework or rerouting to the original task.",
                {"role_id": key, "prompt": string(16000), "follow_up_of": key},
                ["role_id", "prompt"], self.delegate, "coordination")
            add("prepare_release", "Generate a local PR draft for a tested Coding revision after independent "
                "Reviewer and Challenger passes. Returns a local receipt.", {"task_id": key}, ["task_id"],
                lambda task_id: self.teams.release(self.team_id, task_id), "coordination")
        if self.role == "coding" and self.team_id:
            add("list_browser_scenarios", "List approved browser scenarios shared with the current team.", {}, [],
                lambda: self.teams.browser_scenarios(self.team_id))
            add("test_browser_scenario", "Run the same approved browser scenario in a fresh Testing Agent context. "
                "Use follow_up_of for a retest. Returns a revision and report link.",
                {"scenario_id": key, "follow_up_of": key}, ["scenario_id"], self.test_browser, "coordination")
        if self.role in ("general", "product-manager", "planner"):
            add("submit_plan", "Propose an implementation plan, scope and acceptance conditions. Set needs_user "
                "when a user decision is required. Keep scope and acceptance unchanged for implementation-only updates.",
                {"content": string(12000), "scope": string(4000), "acceptance": string(6000),
                 "needs_user": {"type": "boolean"}}, ["content", "scope", "acceptance"],
                lambda **args: self.teams.submit_plan(self.team_id, self.session_id, run_id=self.run_id, **args), "coordination")
        if self.role == "general":
            add("approve_plan", "Confirm a proposal within the user's agreed scope and acceptance conditions.",
                {"plan_id": key}, ["plan_id"], lambda plan_id: self.teams.approve_plan(
                    self.team_id, plan_id, self.session_id), "coordination")
        if self.role in ("reviewer", "challenger"):
            add("submit_review", "Record an independent outcome after inspecting this exact task and revision. "
                "Identify acceptance checks, concrete evidence and any necessary corrections.",
                {"task_id": key, "revision": string(64), "verdict": {"type": "string", "enum": ["pass", "changes_requested"]},
                 "evidence": string(6000)}, ["task_id", "revision", "verdict", "evidence"],
                lambda **args: self.teams.review(self.team_id, self.session_id, self.run_id, **args), "coordination")

    def board(self):
        board = self.teams.board(self.team_id)
        board.pop("workspace", None)
        board["tasks"] = [{**row, "prompt": row["prompt"][:500], "result": (row["result"] or "")[:500]}
                          for row in board["tasks"][:12]]
        board["messages"] = [{**row, "content": row["content"][:600]} for row in board["messages"][-12:]]
        board["reviews"] = [{**row, "evidence": row["evidence"][:600]} for row in board["reviews"][:8]]
        if board["release_candidate"]:
            board["release_candidate"].pop("body")
        return board

    def send(self, content, to_role=None):
        recipient = self.teams.role_session(self.team_id, to_role) if to_role else None
        return self.teams.message(self.team_id, self.session_id, recipient, content)

    async def inspect(self, task_id):
        async with self.manager.workspace_lock:
            report = await self.teams.inspect(self.team_id, task_id)
        changes = report["changes"]
        report["changed_file_count"] = len(changes)
        report["changes"] = dict(list(changes.items())[:80])
        return report

    def check_operation(self):
        team_id = self.team_id or (self.origin and self.teams.private_team(self.origin))
        self.teams.check_implementation(team_id)

    async def delegate(self, role_id, prompt, follow_up_of=None):
        role_id = self.teams.dispatch_slot(self.team_id, role_id, self.role)
        role = self.manager.profiles.get(role_id)
        private_handoff = (self.role == "general" or self.role == "product-manager" and role_id == "coding") and (
            self.origin or self.teams.is_private_team(self.team_id))
        if private_handoff or (self.role == "general" and not role["builtin"]):
            recipient = self.teams.add_member(self.team_id, role_id)["id"]
        else:
            recipient = self.teams.role_session(self.team_id, role_id)
        task = self.teams.dispatch(self.team_id, self.session_id, recipient, prompt, parent_run_id=self.run_id,
                                   follow_up_of=follow_up_of)
        return await self.wait_for_delegation(task, role_id)

    async def test_browser(self, scenario_id, follow_up_of=None):
        job = self.teams.browser_scenario(self.team_id, scenario_id)
        if follow_up_of:
            previous = self.teams.task(self.team_id, follow_up_of)
            report = self.manager.browser_report(previous["run_id"])
            if report.get("scenario_id") != scenario_id:
                raise HarnessError("browser_scenario_changed", "Retest the same scenario used by the previous report.", "team")
        async with self.manager.workspace_lock:
            revision, _ = await run_worker(snapshot, self.teams.workspace)
            recipient = self.teams.add_member(self.team_id, "testing")["id"]
            task = self.teams.dispatch(self.team_id, self.session_id, recipient, job.task, parent_run_id=self.run_id,
                                       follow_up_of=follow_up_of, browser_job=job,
                                       browser_binding={"scenario_id": scenario_id, "revision": revision})
        completed = await self.wait_for_delegation(task, "testing")
        report = self.manager.browser_report(completed["run_id"])
        async with self.manager.workspace_lock:
            final_revision, _ = await run_worker(snapshot, self.teams.workspace)
        result = {"task_id": completed["id"], "run_id": completed["run_id"], "scenario_id": scenario_id,
                  "verdict": report["verdict"] if final_revision == revision else "blocked",
                  "revision": revision, "download_url": report["download_url"]}
        if final_revision != revision:
            result["message"] = "The workspace changed during this test. Retest the intended revision."
        self.manager.store.event(self.run_id, "browser_report_returned", result)
        return result

    async def wait_for_delegation(self, task, role_id):
        child = task["run_id"]
        self.manager.store.event(self.run_id, "team_delegated", {"team_id": self.team_id, "task_id": task["id"],
                                                              "run_id": child, "session_id": task["to_session"], "role_id": role_id})
        try:
            await asyncio.shield(self.manager.tasks[child])
        except asyncio.CancelledError:
            await self.manager.cancel(child)
            if asyncio.current_task().cancelling():
                raise
        task = self.teams.task(self.team_id, task["id"])
        self.manager.store.event(self.run_id, "team_result", {"task_id": task["id"], "run_id": child, "status": task["status"]})
        error = self.manager.store.run(child)["error"]
        if error and error["code"] in {"approval_denied", "approval_timeout", "hub_execution_unknown", "hub_output_not_saved"}:
            raise HarnessError(error["code"], error["message"], error["stage"])
        return task

    def verifies(self, name, args):
        return self.role == "coding" and test_runner(name, args) is not None

    async def verify(self, name, args, invoke):
        # Called under the same mutation lock that protects the actual test process.
        runner = test_runner(name, args)
        try:
            before, _ = await run_worker(snapshot, self.teams.workspace)
        except HarnessError:
            before = None
        result = await invoke()
        count = passed_tests(runner, result)
        receipt = {"runner": runner, "argv": args["argv"], "cwd": args.get("cwd", "."),
                   "exit_code": result.get("exit_code"), "passed_tests": count, "revision": None}
        if before:
            try:
                after, _ = await run_worker(snapshot, self.teams.workspace)
                if before == after:
                    receipt["revision"] = after
            except HarnessError:
                pass
        result["team_verification"] = receipt
        return result
