"""Durable, workspace-bound software delivery goals. One run can own many bounded model turns."""
import asyncio
import hashlib
import json
import uuid
from pathlib import Path

from .errors import HarnessError, clean
from .prompts import prompt_text
from .skill_import_routes import run_worker
from .team_revision import snapshot


PUBLIC = "id,session_id,objective,status,phase,next_step,rounds,run_id,scope,reason,workspace,model_id"
STAGES = {"verify_goal_project", "deploy_goal_project", "retry_goal_deployment", "check_goal_health"}
WORKSPACE_PROCESSES = {"run_command", "run_python_script", "run_notebook", "delegate_task"}
STOP_ERRORS = {"approval_denied", "approval_timeout", "hub_execution_unknown", "hub_output_not_saved",
               "duplicate_tool_call", "goal_workspace"}


def fail(code, message):
    raise HarnessError(code, message, "goal")


class Goals:
    def __init__(self, manager):
        self.manager, self.store = manager, manager.store
        with self.store.connect() as db:
            interrupted = db.execute("""SELECT g.run_id FROM goals g JOIN runs r ON r.id=g.run_id
                WHERE g.status='active' AND r.status='interrupted'""").fetchall()
        for row in interrupted:
            self.interrupted(row["run_id"])

    def get(self, session_id):
        self.manager._check_session(self.store.session_scope(session_id))
        with self.store.connect() as db:
            row = db.execute(f"SELECT {PUBLIC} FROM goals WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def stop(self, run_id, reason, status="paused"):
        with self.store.connect() as db:
            changed = db.execute("""UPDATE goals SET status=?,reason=? WHERE run_id=? AND status='active'""",
                                 (status, reason, run_id))
            if not changed.rowcount:
                return
            goal = dict(db.execute(f"SELECT {PUBLIC} FROM goals WHERE run_id=?", (run_id,)).fetchone())
        self.store.event(run_id, "goal_updated", goal)

    def interrupted(self, run_id):
        # Include delegates. A model request alone has no workspace effects. An outstanding tool
        # or permission decision needs reconciliation before another execution can begin.
        with self.store.connect() as db:
            events = db.execute("""WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT t.run_id FROM team_tasks t JOIN family f ON t.parent_run_id=f.id)
                SELECT run_id,type,data FROM events WHERE run_id IN (SELECT id FROM family)
                AND type IN ('tool_started','tool_result','approval_required','approval_resolved') ORDER BY seq""",
                                (run_id,)).fetchall()
        pending, approvals = set(), set()
        denied = False
        for row in events:
            data, rid, kind = json.loads(row["data"]), row["run_id"], row["type"]
            call = (rid, data.get("call_id"))
            if kind == "tool_started":
                pending.add(call)
            elif kind == "tool_result":
                pending.discard(call)
                denied |= (data.get("error") or {}).get("code") in STOP_ERRORS
            elif kind == "approval_required":
                approvals.add(rid)
            elif kind == "approval_resolved":
                approvals.discard(rid)
                denied |= not data.get("approved")
        if pending or approvals or denied:
            self.stop(run_id, "Execution or approval was interrupted. Inspect recorded results and any external "
                      "effects before using /goal resume.")
        else:
            with self.store.connect() as db:
                db.execute("UPDATE goals SET checkpoint='ready' WHERE run_id=? AND status='active'", (run_id,))

    async def recover(self):
        with self.store.connect() as db:
            sessions = db.execute("""SELECT g.session_id FROM goals g JOIN runs r ON r.id=g.run_id WHERE
                g.status='active' AND g.checkpoint='ready' AND r.status='interrupted'""").fetchall()
        for row in sessions:
            sid = row["session_id"]
            with self.store.connect() as db:
                goal = dict(db.execute(f"SELECT {PUBLIC} FROM goals WHERE session_id=?", (sid,)).fetchone())
            try:
                self._start(goal, "recover", None)
            except (HarnessError, KeyError) as exc:
                self.stop(goal["run_id"], str(exc), "blocked")

    async def handle(self, session_id, command_text, model_id=None):
        # Older composers appended attached files even to control-only slash commands.
        control, separator, _ = command_text.replace("\r\n", "\n").partition("\n\n[Workspace context]\n")
        if separator and " ".join(control.casefold().split()) in {
                "/goal", "/goal status", "/goal pause", "/goal resume", "/goal clear"}:
            command_text = control
        parts = command_text.strip().split(None, 1)
        if not parts or parts[0].casefold() != "/goal":
            fail("invalid_goal_command", "Use /goal followed by an objective or a goal control.")
        text = parts[1].strip() if len(parts) > 1 else ""
        action = text.casefold()
        goal = self.get(session_id)
        if action in ("", "status"):
            return {"goal": goal, "run_id": None}
        if goal and Path(goal["workspace"]) != self.manager.settings.workspace:
            fail("goal_workspace", "Open the workspace that owns this goal to change or resume it.")
        if action in ("pause", "clear"):
            if goal:
                if goal["status"] == "active":
                    self.stop(goal["run_id"], "Paused by the user.")
                    await self.manager.cancel(goal["run_id"])
                if action == "clear":
                    with self.store.connect() as db:
                        db.execute("DELETE FROM goals WHERE id=?", (goal["id"],))
                        db.execute("DELETE FROM goal_observations WHERE goal_id=?", (goal["id"],))
            return {"goal": self.get(session_id), "run_id": None}
        if action == "resume":
            if not goal:
                fail("no_goal", "Start a goal with /goal followed by its objective.")
            if goal["status"] in ("paused", "blocked"):
                key = self._start(goal, "resume", command_text)
            else:
                key = goal["run_id"] if goal["status"] == "active" else None
            return {"goal": self.get(session_id), "run_id": key}
        prefix = text.split(None, 1)
        scope = "delivery"
        if prefix[0].startswith("--"):
            if prefix[0].casefold() not in ("--local", "--deploy") or len(prefix) < 2:
                fail("invalid_goal_command", "Use /goal [--local|--deploy] followed by the objective.")
            scope = "local" if prefix[0].casefold() == "--local" else "delivery"
            text = prefix[1].strip()
        if len(text) > 50000:
            fail("invalid_goal_command", "Use an objective of up to 50,000 characters.")
        if goal and goal["objective"] == text and goal["scope"] == scope:
            return {"goal": goal, "run_id": goal["run_id"] if goal["status"] == "active" else None}
        if goal and goal["status"] != "complete":
            fail("goal_exists", "This conversation already has a goal. Use /goal clear to replace it.")
        request = {"id": uuid.uuid4().hex, "session_id": session_id, "objective": text, "scope": scope,
                   "workspace": str(self.manager.settings.workspace), "model_id": model_id}
        key = self._start(request, "start", command_text)
        return {"goal": self.get(session_id), "run_id": key}

    def _start(self, goal, action, prompt):
        if Path(goal["workspace"]) != self.manager.settings.workspace:
            fail("goal_workspace", "Open the goal's original workspace before resuming it.")
        return self.manager.start(goal["session_id"], prompt, goal["model_id"], goal={**goal, "action": action})

    @staticmethod
    def bind(db, goal, run_id, model_id):
        sid, action = goal["session_id"], goal["action"]
        other = db.execute("""SELECT 1 FROM goals WHERE workspace=? AND session_id!=? AND status='active'""",
                           (goal["workspace"], sid)).fetchone()
        if other:
            fail("goal_busy", "Another goal is active in this workspace. Pause it before starting another goal.")
        if action == "start":
            old = db.execute("SELECT id,status FROM goals WHERE session_id=?", (sid,)).fetchone()
            if old:
                if old["status"] != "complete":
                    fail("goal_exists", "This conversation already has an unfinished goal.")
                db.execute("DELETE FROM goal_observations WHERE goal_id=?", (old["id"],))
                db.execute("DELETE FROM goals WHERE id=?", (old["id"],))
            db.execute("""INSERT INTO goals(id,session_id,workspace,model_id,objective,scope,status,phase,
                next_step,reason,checkpoint,run_id) VALUES (?,?,?,?,?,?,'active','planning',?,'','ready',?)""",
                       (goal["id"], sid, goal["workspace"], model_id, goal["objective"], goal["scope"],
                        "Inspect the project and establish acceptance checks for the objective.", run_id))
        elif action == "resume":
            changed = db.execute("""UPDATE goals SET run_id=?,status='active',idle_rounds=0,blocker_rounds=0,
                checkpoint='ready' WHERE id=? AND session_id=? AND model_id=? AND status IN ('blocked','paused')""",
                                 (run_id, goal["id"], sid, model_id))
            if changed.rowcount != 1:
                fail("goal_busy", "This goal has already changed. Refresh its status.")
        elif not db.execute("""SELECT 1 FROM goals WHERE id=? AND session_id=? AND run_id=? AND model_id=?
                AND status='active' AND checkpoint='ready'""", (goal["id"], sid, run_id, model_id)).fetchone():
            fail("goal_busy", "This goal has no recoverable checkpoint.")
        db.execute("INSERT OR IGNORE INTO goal_runs(goal_id,run_id) VALUES (?,?)", (goal["id"], run_id))


class GoalRun:
    def __init__(self, goals, goal, run_id, tools, secrets):
        from .delivery import Delivery
        self.goals, self.manager, self.store = goals, goals.manager, goals.store
        self.sid, self.id, self.run_id = goal["session_id"], goal["id"], run_id
        self.workspace = Path(goal["workspace"])
        self.tools, self.secrets = tools, secrets
        self.delivery = Delivery(self.manager.settings, self.store, self.id, self.workspace, goal["scope"])
        self.delivery.register(tools)
        tools.add_runtime_tool("update_goal", "Record current engineering progress, a specific blocker, or an "
                               "acceptance audit evaluating the original objective and observed results. Completion "
                               "requires a reason and current server-verified delivery receipts.",
                               {"status": {"type": "string", "enum": ["active", "blocked", "complete"]},
                                "phase": {"type": "string", "minLength": 1, "maxLength": 120},
                                "next_step": {"type": "string", "minLength": 1, "maxLength": 2000},
                                "reason": {"type": "string", "minLength": 1, "maxLength": 2000}},
                               ["status"], self.update)
        self.instructions = prompt_text("goal", self.manager.settings.root)
        self.seen = set()
        with self.store.connect() as db:
            for row in db.execute("""SELECT e.data FROM goal_runs g JOIN events e ON e.run_id=g.run_id
                WHERE g.goal_id=? AND e.type='tool_requested'""", (self.id,)):
                self.seen.add(json.loads(row["data"])["call_id"])

    def current(self):
        goal = self.goals.get(self.sid)
        if not goal or goal["id"] != self.id or goal["run_id"] != self.run_id or goal["status"] != "active":
            raise asyncio.CancelledError()
        if self.manager.settings.workspace != self.workspace:
            fail("goal_workspace", "The active workspace changed. Reopen the original project before continuing.")
        return goal

    def context(self):
        goal = self.current()
        state = {k: goal[k] for k in ("objective", "scope", "phase", "next_step", "reason", "rounds")}
        state["delivery"] = self.delivery_state
        return self.instructions + "\n\nCurrent goal data (JSON)\n" + json.dumps(state, ensure_ascii=False)

    async def update(self, status, phase=None, next_step=None, reason=None):
        self.current()
        phase, next_step, reason = clean([phase, next_step, reason], self.secrets)
        self.audit, self.blocker = None, None
        evidence = None
        if status in {"blocked", "complete"} and not (reason or "").strip():
            fail("goal_reason_required", "Supply the observed blocker or a concrete assessment of the original objective.")
        if status == "blocked":
            self.blocker = reason.strip()
        if status == "complete":
            async with self.manager.workspace_lock:
                ready, evidence = await run_worker(self.delivery.completion)
            if ready:
                self.audit = reason.strip()
            else:
                phase, next_step = None, evidence
        with self.store.connect() as db:
            db.execute("""UPDATE goals SET phase=COALESCE(?,phase),next_step=COALESCE(?,next_step)
                WHERE id=? AND run_id=? AND status='active'""", (phase, next_step, self.id, self.run_id))
        state = self.current()
        self.store.event(self.run_id, "goal_updated", state)
        return {"recorded": status != "complete" or bool(self.audit), "phase": state["phase"],
                "next_step": state["next_step"], "receipt_check": evidence}

    def remember(self, signal):
        digest = hashlib.sha256(json.dumps(signal, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.store.connect() as db:
            inserted = db.execute("INSERT OR IGNORE INTO goal_observations(goal_id,digest) VALUES (?,?)",
                                  (self.id, digest))
        self.progress |= bool(inserted.rowcount)

    async def observe(self, kind, data):
        if kind not in ("tool_started", "tool_result"):
            return
        name = data["name"]
        if kind == "tool_started":
            if name != "update_goal" and self.tools.entries[name]["kind"] != "read":
                self.audit = None
            if name in WORKSPACE_PROCESSES and self.before is None:
                self.before = await self.revision()
            return
        result = data.get("result")
        if not data.get("ok"):
            self.last_error = (data.get("error") or {}).get("message") or self.last_error
        if not isinstance(result, dict):
            return
        if name in {"read_file", "edit_file", "write_file", "read_diff"} and result.get("sha256"):
            self.remember(("file", result["path"], result["sha256"]))
        elif name == "list_files" and result.get("files"):
            self.remember(("listing", sorted(result["files"])))
        elif name == "search_files" and result.get("matches"):
            self.remember(("matches", [(m["path"], m["line"]) for m in result["matches"]]))
        elif name in STAGES and isinstance(result.get("receipt"), dict):
            receipt = result["receipt"]
            self.remember(tuple(receipt.get(k) for k in ("stage", "status", "revision", "target")))
            if not result.get("ok"):
                self.last_error = receipt.get("detail") or f"{name} returned a {receipt.get('status')} receipt."

    async def revision(self):
        try:
            revision, _ = await run_worker(snapshot, self.workspace)
            return revision
        except HarnessError:
            return None

    async def run(self, messages, run_round, budget):
        while True:
            goal = self.current()
            summary = await run_worker(self.delivery.summary)
            self.delivery_state = {k: summary.get(k) for k in ("ready", "next_step", "reason", "target", "revision")}
            self.delivery_state["receipts"] = [
                {k: receipt.get(k) for k in ("stage", "status", "revision", "target")}
                for receipt in summary.get("receipts", [])[-6:]]
            self.progress, self.before, self.audit, self.blocker, self.last_error = False, None, None, None, None
            if goal["rounds"]:
                brief = {"phase": goal["phase"], "next_step": goal["next_step"],
                         "reason": goal["reason"], "round": goal["rounds"] + 1}
                messages.append({"role": "user", "_goal_continuation": True,
                                 "content": "Continue the authorized goal from its checkpoint.\n" +
                                            json.dumps(brief, ensure_ascii=False)})
            with self.store.connect() as db:
                db.execute("""UPDATE goals SET rounds=rounds+1,checkpoint='in_flight'
                    WHERE id=? AND run_id=? AND status='active'""", (self.id, self.run_id))
            self.store.save_messages(self.sid, messages)
            self.store.event(self.run_id, "goal_round", self.current())
            budget.used = 0

            def claim():
                self.current()
                if self.audit:
                    fail("goal_audit_ready", "Evaluate the recorded acceptance audit.")
                budget.claim()

            try:
                await run_round(goal_context=self.context, seen_calls=self.seen, claim_step=claim)
            except HarnessError as exc:
                if exc.code not in {"step_limit", "goal_audit_ready"}:
                    if not exc.retryable:
                        raise
                    self.last_error = clean(exc.message, self.secrets)
            if self.before:
                after = await self.revision()
                if after and after != self.before:
                    self.remember(("workspace", after))
            self.current()
            if self.audit:
                async with self.manager.workspace_lock:
                    ready, reason = await run_worker(self.delivery.completion)
                    self.current()
                    if ready:
                        with self.store.connect() as db:
                            db.execute("""UPDATE goals SET phase='complete',next_step='',reason=?,status='complete',
                                checkpoint='ready' WHERE id=? AND run_id=? AND status='active'""",
                                       (self.audit, self.id, self.run_id))
                        self.store.event(self.run_id, "goal_updated", self.goals.get(self.sid))
                        return
                    self.last_error = reason
            self.checkpoint()
            await asyncio.sleep(self.manager.settings.execution.goal_retry_delay)

    def checkpoint(self):
        with self.store.connect() as db:
            state = db.execute("SELECT idle_rounds,blocker_rounds,reason FROM goals WHERE id=?", (self.id,)).fetchone()
            idle = 0 if self.progress else state["idle_rounds"] + 1
            repeats = (state["blocker_rounds"] + 1 if self.blocker == state["reason"] else 1) if self.blocker else 0
            reason = self.blocker or self.last_error or ""
            db.execute("""UPDATE goals SET idle_rounds=?,blocker_rounds=?,reason=?,checkpoint='ready'
                WHERE id=? AND run_id=? AND status='active'""", (idle, repeats, reason, self.id, self.run_id))
        if max(idle, repeats) >= 3:
            fail("goal_blocked", reason or "Three consecutive rounds produced no new project evidence. "
                 "Review the activity and resolve the blocker before using /goal resume.")
        self.store.event(self.run_id, "goal_updated", self.current())
