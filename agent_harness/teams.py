"""Local, project-bound teams. Every delegation runs in the recipient's own chat."""
import json
import time
import uuid
from pathlib import Path

from .agent_profiles import BOARD, BROWSER_TEAM_TOOLS, LEAD
from .browser_testing import BrowserJob
from .errors import HarnessError
from .issue_handoff import issue_plan_binding, issue_task_records
from .skill_import_routes import run_worker
from .store import ACTIVE
from .team_revision import changed_files, snapshot


TASKS = """SELECT t.id,t.team_id,t.from_session,t.to_session,t.run_id,t.parent_run_id,t.follow_up_of,
    t.prompt,t.plan_id,t.revision,t.result,s.role_id,s.profile_id,r.status,r.created
    FROM team_tasks t JOIN sessions s ON s.id=t.to_session JOIN runs r ON r.id=t.run_id"""
PLAN = """SELECT id,team_id,content,scope,acceptance,author,status,created,approved_by FROM team_plans"""
REVIEWS = """SELECT v.*,r.status AS run_status FROM team_reviews v JOIN runs r ON r.id=v.run_id"""
CONFIGURABLE_ROLES = {"product-manager", "planner", "coding", "reviewer", "challenger"}
TEAM_TOOLS = BOARD | LEAD | BROWSER_TEAM_TOOLS | {"submit_review", "approve_plan"}


def fail(code, message):
    raise HarnessError(code, message, "team")


class Teams:
    def __init__(self, manager):
        self.manager = manager
        self.store = manager.store

    @property
    def workspace(self):
        return self.manager.settings.workspace

    def _roster(self, name, role_ids, role_profiles):
        name = name.strip()
        if not name or len(name) > 100:
            fail("invalid_team", "Give the team a name of up to 100 characters.")
        roles = [self.manager.profiles.get(role_id) for role_id in dict.fromkeys(["general", *role_ids])]
        for role_id, profile_id in role_profiles.items():
            if role_id not in CONFIGURABLE_ROLES or role_id not in role_ids:
                fail("invalid_team_profile", "Choose an included Product Manager, Planner, Coding, Reviewer or Challenger slot.")
            if self.manager.profiles.get(profile_id)["builtin"]:
                fail("invalid_team_profile", "Choose a registered custom profile for the team slot.")
        return name, roles

    def create(self, name, role_ids, role_profiles=None):
        role_profiles = role_profiles or {}
        name, roles = self._roster(name, role_ids, role_profiles)
        now, team_id = time.time(), uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("INSERT INTO teams VALUES (?,?,?,?)", (team_id, name, str(self.workspace), now))
            for role in roles:
                self._insert_member(db, team_id, name, role, role_profiles.get(role["id"]))
        return self.board(team_id)

    def _insert_member(self, db, team_id, name, role, profile_id=None):
        key = uuid.uuid4().hex
        db.execute("""INSERT INTO sessions (id,title,created,messages,role_id,team_id,profile_id,workspace)
            VALUES (?,?,?,'[]',?,?,?,?)""", (key, f"{name} / {role['name']}"[:100], time.time(), role["id"],
                                           team_id, profile_id, str(self.workspace)))
        return key

    def run_profile(self, session):
        slot = self.manager.profiles.get(session["role_id"])
        if not session["team_id"] or not session["profile_id"]:
            return slot
        specialist = self.manager.profiles.get(session["profile_id"])
        if slot["id"] not in CONFIGURABLE_ROLES or specialist["builtin"]:
            fail("invalid_team_profile", "This team member requires a compatible workspace profile.")
        allowed = set(slot["tools"]) & (set(specialist["tools"]) | TEAM_TOOLS)
        return {**specialist, "id": slot["id"], "name": slot["name"], "display_name": specialist["name"], "tools": sorted(allowed),
                "instructions": slot["instructions"] + "\n\nWorkspace profile " + specialist["id"] + "\n" + specialist["instructions"]}

    def add_member(self, team_id, role_id):
        team, role = self.access(team_id), self.manager.profiles.get(role_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM sessions WHERE team_id=? AND role_id=?", (team_id, role_id)).fetchone()
            key = row["id"] if row else self._insert_member(db, team_id, team["name"], role)
        return self.member(team_id, key)

    def private_team(self, origin_session, create=False, *, name=None, role_ids=(), role_profiles=None):
        workspace = str(self.workspace)
        role_profiles = role_profiles or {}
        if name is not None:
            name, roles = self._roster(name, role_ids, role_profiles)
        else:
            roles = []
        with self.store.connect() as db:
            if create:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT team_id FROM delegation_teams WHERE origin_session=? AND workspace=?",
                             (origin_session, workspace)).fetchone()
            if not create or (row and not roles):
                return row["team_id"] if row else None
            owner = db.execute("SELECT role_id FROM sessions WHERE id=? AND team_id IS NULL", (origin_session,)).fetchone()
            if not owner or owner["role_id"] not in ("general", "product-manager"):
                fail("delegation_denied", "Open a General or Product Manager conversation to start a delegation team.")
            if row:
                team_id = row["team_id"]
                name = db.execute("SELECT name FROM teams WHERE id=?", (team_id,)).fetchone()["name"]
            else:
                team_id = uuid.uuid4().hex
                name = name or f"Delegated work {team_id[:6]}"
                db.execute("INSERT INTO teams VALUES (?,?,?,?)", (team_id, name, workspace, time.time()))
                db.execute("INSERT INTO delegation_teams VALUES (?,?,?)", (origin_session, workspace, team_id))
                if not roles:
                    roles = [self.manager.profiles.get(role) for role in dict.fromkeys(("general", owner["role_id"]))]
            existing = {r["role_id"]: r["profile_id"] for r in db.execute(
                "SELECT role_id,profile_id FROM sessions WHERE team_id=?", (team_id,))}
            for role in roles:
                role_id = role["id"]
                if role_id not in existing:
                    self._insert_member(db, team_id, name, role, role_profiles.get(role_id))
                elif role_id in role_profiles and role_profiles[role_id] != existing[role_id]:
                    fail("team_slot_in_use", "This team slot already has a different member. Keep its existing assignment.")
        return team_id

    def origin_team(self, session_id):
        with self.store.connect() as db:
            row = db.execute("""SELECT t.id,t.name FROM teams t JOIN delegation_teams d ON d.team_id=t.id
                WHERE d.origin_session=? AND d.workspace=? AND t.workspace=d.workspace""",
                             (session_id, str(self.workspace))).fetchone()
        return dict(row) if row else None

    def ready_member_answers(self, run_id=None):
        query = """SELECT t.id AS task_id,t.team_id,t.run_id,t.parent_run_id,p.session_id,m.content,e.data
            FROM team_tasks t JOIN teams team ON team.id=t.team_id JOIN runs c ON c.id=t.run_id
            JOIN runs p ON p.id=t.parent_run_id JOIN sessions s ON s.id=p.session_id
            JOIN team_messages m ON m.run_id=c.id AND m.task_id=t.id AND m.kind='operator_answer'
            JOIN events e ON e.run_id=c.id AND e.type='team_answer_ready'
            WHERE team.workspace=? AND p.status='needs_input' AND p.chat_cleared=0 AND s.history_hidden=0
              AND c.status IN ('completed','needs_input') AND c.chat_cleared=0
              AND json_extract(s.messages,'$[#-1]._pending_input.team_question.task_id')=t.id
              AND json_extract(s.messages,'$[#-1]._pending_input.team_question.run_id')=json_extract(e.data,'$.question_run')"""
        params = [str(self.workspace)]
        if run_id:
            query += " AND (c.id=? OR p.id=?)"
            params.extend((run_id, run_id))
        with self.store.connect() as db:
            return [dict(row) for row in db.execute(query, params)]

    def is_private_team(self, team_id):
        with self.store.connect() as db:
            return db.execute("SELECT 1 FROM delegation_teams WHERE team_id=?", (team_id,)).fetchone() is not None

    def list(self, roster=False):
        with self.store.connect() as db:
            teams = {row["id"]: dict(row) for row in db.execute("SELECT * FROM teams ORDER BY created DESC")
                     if Path(row["workspace"]) == self.workspace}
            if roster:
                for team in teams.values():
                    team["members"] = []
                members = db.execute("""SELECT s.id,s.team_id,s.role_id,s.profile_id,s.title,s.project_id,
                    s.created,s.approval_mode,s.allow_all_execution,(SELECT COALESCE(json_extract(i.source,'$.title'),a.prompt)
                        FROM team_tasks a JOIN runs r ON r.id=a.run_id LEFT JOIN team_issue_tasks i ON i.id=a.id
                        WHERE a.team_id=s.team_id AND a.to_session=s.id
                        ORDER BY (r.status IN (?,?,?)) DESC,r.created DESC,a.rowid DESC LIMIT 1) AS assignment
                    FROM sessions s JOIN teams t ON t.id=s.team_id
                    WHERE t.workspace=? AND s.history_hidden=0 ORDER BY s.rowid""",
                    (*ACTIVE, str(self.workspace)))
                for member in members:
                    teams[member["team_id"]]["members"].append(dict(member))
        return list(teams.values())

    def _pending_questions(self, db, workspace, team_id=None):
        query = """SELECT s.id AS session_id,s.team_id,s.role_id,s.profile_id,r.id AS run_id,
                r.status,a.id AS task_id,json_extract(s.messages,'$[#-1]') AS last_message,
                COALESCE((SELECT time FROM events WHERE run_id=r.id AND type='input_requested'
                    ORDER BY seq DESC LIMIT 1),r.created) AS created
            FROM teams t JOIN sessions s ON s.team_id=t.id
            JOIN runs r ON r.id=(SELECT id FROM runs WHERE session_id=s.id AND chat_cleared=0
                ORDER BY created DESC,rowid DESC LIMIT 1)
            LEFT JOIN team_tasks a ON a.run_id=r.id
            WHERE t.workspace=? AND s.history_hidden=0 AND r.status='needs_input'"""
        params = [workspace]
        if team_id is not None:
            query += " AND t.id=?"
            params.append(team_id)
        for row in db.execute(query + " ORDER BY created DESC,s.id", params):
            record = dict(row)
            last = json.loads(record.pop("last_message") or "null")
            if not last:
                continue
            latest = {"id": record["run_id"], "status": record.pop("status")}
            request = self.manager.pending_input({**record, "messages": [last]}, latest_run=latest)
            if request:
                yield {**record, "question": request["question"]}

    def activity(self, expected_workspace=None):
        workspace = str(self.workspace)
        if expected_workspace and expected_workspace != workspace:
            fail("team_workspace", "The selected workspace changed. Reopen its team board.")
        with self.store.connect() as db:
            db.execute("BEGIN")
            teams = {row["id"]: {**dict(row), "counts": {}, "active": [], "question_count": 0} for row in db.execute("""
                SELECT t.id,t.name,(SELECT status FROM team_plans WHERE team_id=t.id
                    ORDER BY rowid DESC LIMIT 1) AS plan_status
                FROM teams t WHERE t.workspace=? ORDER BY t.created DESC""", (workspace,))}
            for row in db.execute("""SELECT a.team_id,r.status,COUNT(*) AS n FROM teams t
                    JOIN team_tasks a ON a.team_id=t.id JOIN runs r ON r.id=a.run_id
                    WHERE t.workspace=? GROUP BY a.team_id,r.status""", (workspace,)):
                teams[row["team_id"]]["counts"][row["status"]] = row["n"]
            for row in db.execute("""SELECT i.team_id,COUNT(*) AS n FROM team_issue_tasks i
                    JOIN teams t ON t.id=i.team_id LEFT JOIN team_tasks a ON a.id=i.id
                    WHERE t.workspace=? AND a.id IS NULL GROUP BY i.team_id""", (workspace,)):
                teams[row["team_id"]]["counts"]["queued"] = row["n"]
            # A standalone coordinator belongs to a board only for the run that actually delegated.
            actors = db.execute("""SELECT t.id AS team_id,r.id AS run_id,s.id AS session_id,s.role_id,s.profile_id,
                        r.status,a.parent_run_id
                    FROM teams t JOIN sessions s ON s.team_id=t.id JOIN runs r ON r.session_id=s.id
                    LEFT JOIN team_tasks a ON a.run_id=r.id
                    WHERE t.workspace=? AND r.status IN (?,?,?)
                UNION ALL SELECT d.team_id,r.id,s.id,s.role_id,s.profile_id,r.status,NULL
                    FROM delegation_teams d JOIN sessions s ON s.id=d.origin_session JOIN runs r ON r.session_id=s.id
                    WHERE d.workspace=? AND r.status IN (?,?,?) AND EXISTS (
                        SELECT 1 FROM team_tasks a WHERE a.team_id=d.team_id AND a.parent_run_id=r.id)
                ORDER BY team_id,role_id,run_id""", (workspace, *ACTIVE, workspace, *ACTIVE))
            for actor in actors:
                teams[actor["team_id"]]["active"].append(dict(actor))
            for question in self._pending_questions(db, workspace):
                teams[question["team_id"]]["question_count"] += 1
        return {"workspace": workspace, "teams": list(teams.values())}

    def access(self, team_id):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone()
        if row is None:
            raise KeyError(team_id)
        if Path(row["workspace"]) != self.workspace:
            fail("team_workspace", "Open this team's project folder before using its chats or board.")
        return dict(row)

    def member(self, team_id, session_id):
        self.access(team_id)
        with self.store.connect() as db:
            row = db.execute("SELECT id,role_id,profile_id,title FROM sessions WHERE id=? AND team_id=?",
                             (session_id, team_id)).fetchone()
        if row is None:
            fail("team_membership", "Choose a member of this project team.")
        return dict(row)

    def role_session(self, team_id, role_id):
        with self.store.connect() as db:
            row = db.execute("SELECT id FROM sessions WHERE team_id=? AND role_id=?", (team_id, role_id)).fetchone()
        if row is None:
            fail("team_membership", "The requested role has no chat on this team.")
        return row["id"]

    def dispatch_slot(self, team_id, requested, sender):
        with self.store.connect() as db:
            direct = db.execute("SELECT 1 FROM sessions WHERE team_id=? AND role_id=?", (team_id, requested)).fetchone()
            if direct:
                return requested
            rows = db.execute("SELECT role_id FROM sessions WHERE team_id=? AND profile_id=?",
                              (team_id, requested)).fetchall()
        slots = [row["role_id"] for row in rows]
        if sender == "product-manager" and "coding" in slots:
            return "coding"
        if len(slots) > 1:
            fail("ambiguous_team_slot", "This profile fills several team slots. Use the recipient's slot role ID.")
        return slots[0] if slots else requested

    def plan(self, team_id):
        with self.store.connect() as db:
            row = db.execute(PLAN + " WHERE team_id=? ORDER BY rowid DESC LIMIT 1", (team_id,)).fetchone()
            if row is None:
                return None
            binding = db.execute("SELECT issue_task_id,issue_source_revision FROM team_issue_plans WHERE plan_id=?",
                                 (row["id"],)).fetchone()
        return {**dict(row), **(dict(binding) if binding else {})}

    def check_implementation(self, team_id):
        if team_id:
            plan = self.plan(team_id)
            if plan and plan["status"] == "awaiting_user":
                fail("user_decision_required", "The team is waiting for the user to approve its scope or acceptance conditions.")

    def check_session_operation(self, session):
        team_id = session["team_id"]
        if not team_id and session["role_id"] in ("general", "product-manager"):
            team_id = self.private_team(session["id"])
        self.check_implementation(team_id)

    def task(self, team_id, task_id):
        with self.store.connect() as db:
            issues = issue_task_records(db, " WHERE i.team_id=? AND i.id=?", (team_id, task_id))
            if issues:
                return issues[0]
            row = db.execute(TASKS + " WHERE t.team_id=? AND t.id=?", (team_id, task_id)).fetchone()
        if row is None:
            fail("team_task", "Choose a task on this team.")
        return dict(row)

    def board(self, team_id, selected_task=None):
        team = self.access(team_id)
        with self.store.connect() as db:
            questions = list(self._pending_questions(db, team["workspace"], team_id))
            members = db.execute("""SELECT s.id,s.role_id,s.profile_id,s.title,
                (SELECT id FROM runs r WHERE r.session_id=s.id AND r.chat_cleared=0 ORDER BY r.created DESC LIMIT 1) AS latest_run_id
                FROM sessions s WHERE s.team_id=? ORDER BY s.rowid""", (team_id,)).fetchall()
            tasks = {row["id"]: dict(row) for row in db.execute(
                TASKS + " WHERE t.team_id=? ORDER BY r.created DESC LIMIT 100", (team_id,))}
            issues = issue_task_records(db, " WHERE i.team_id=? ORDER BY COALESCE(r.created,i.created) DESC LIMIT 100",
                                       (team_id,))
            tasks.update((task["id"], task) for task in issues)
            tasks = sorted(tasks.values(), key=lambda task: task["created"], reverse=True)[:100]
            messages = db.execute("SELECT * FROM team_messages WHERE team_id=? ORDER BY id DESC LIMIT 100",
                                  (team_id,)).fetchall()
            reviews = db.execute(REVIEWS + " WHERE v.team_id=? ORDER BY v.rowid DESC LIMIT 100", (team_id,)).fetchall()
            candidate = db.execute("SELECT * FROM team_candidates WHERE team_id=? ORDER BY rowid DESC LIMIT 1",
                                   (team_id,)).fetchone()
        if selected_task and all(task["id"] != selected_task for task in tasks):
            tasks.append(self.task(team_id, selected_task))
        participant_ids = {record["from_session"] for record in [*tasks, *messages] if record["from_session"]}
        participant_ids.difference_update(member["id"] for member in members)
        parent_runs = {task["parent_run_id"] for task in tasks if task["parent_run_id"]}
        task_runs = {task["run_id"] for task in tasks if task["run_id"]}
        participants, parents, latest = [], {}, {}
        with self.store.connect() as db:
            if participant_ids:
                slots = ",".join("?" for _ in participant_ids)
                participants = [dict(row) for row in db.execute(
                    f"SELECT id,title,role_id,profile_id FROM sessions WHERE id IN ({slots})",
                    tuple(participant_ids))]
            if parent_runs:
                slots = ",".join("?" for _ in parent_runs)
                parents = {row["run_id"]: row["id"] for row in db.execute(
                    f"SELECT id,run_id FROM team_tasks WHERE team_id=? AND run_id IN ({slots})",
                    (team_id, *parent_runs))}
                # An assignment can now be on a later run than the one that delegated its child.
                missing = parent_runs - parents.keys()
                if missing:
                    placeholders = ",".join("?" for _ in missing)
                    parents.update((row["run_id"], row["task_id"]) for row in db.execute(
                        f"""SELECT DISTINCT m.run_id,m.task_id FROM team_messages m
                            JOIN team_tasks t ON t.id=m.task_id JOIN runs r ON r.id=m.run_id AND r.session_id=t.to_session
                            WHERE m.team_id=? AND m.run_id IN ({placeholders})""", (team_id, *missing)))
            if task_runs:
                slots = ",".join("?" for _ in task_runs)
                for event in db.execute(f"""SELECT r.id,e.type,e.data FROM runs r JOIN events e ON e.seq=(
                    SELECT seq FROM events WHERE run_id=r.id AND type IN (
                        'run_started','tool_started','tool_result','approval_required','approval_resolved','team_delegated')
                    ORDER BY seq DESC LIMIT 1) WHERE r.id IN ({slots})""", tuple(task_runs)):
                    data = json.loads(event["data"])
                    latest[event["id"]] = {"type": event["type"], "name": data.get("name"),
                                           "role_id": data.get("role_id")}
        for task in tasks:
            task["parent_task_id"] = parents.get(task["parent_run_id"])
            task["latest_step"] = latest.get(task["run_id"])
        plan = self.plan(team_id)
        receipt = None
        if candidate:
            newer_revision = any(row["role_id"] == "coding" and row["created"] > candidate["created"] and row["revision"]
                                 and row["revision"] != candidate["revision"] for row in tasks)
            rejected = any(row["revision"] == candidate["revision"] and row["plan_id"] == candidate["plan_id"]
                           and row["verdict"] == "changes_requested" and row["run_status"] == "completed" for row in reviews)
            superseded = plan["id"] != candidate["plan_id"] or newer_revision or rejected
            receipt = {**dict(candidate), "status": "superseded" if superseded else "local_draft"}
        return {**team, "members": [dict(row) for row in members],
                "participants": participants, "pending_questions": questions,
                "role_profiles": {row["role_id"]: row["profile_id"] for row in members if row["profile_id"]},
                "tasks": tasks,
                "messages": [dict(row) for row in reversed(messages)], "reviews": [dict(row) for row in reviews],
                "plan": plan, "release_candidate": receipt}

    def read_chat(self, team_id, session_id):
        member = self.member(team_id, session_id)
        items, chars = [], 0
        for item in reversed(self.store.session(session_id)["messages"]):
            if item["role"] not in ("user", "assistant") or not isinstance(item.get("content"), str):
                continue
            content = item["content"][:4000]
            items.append({"role": item["role"], "content": content})
            chars += len(content)
            if chars >= 12000 or len(items) >= 24:
                break
        return {**member, "messages": list(reversed(items)), "runs": self.store.runs(session_id)[:10]}

    def message(self, team_id, from_session, to_session, content):
        self.member(team_id, from_session)
        if to_session:
            self.member(team_id, to_session)
        with self.store.connect() as db:
            cursor = db.execute("""INSERT INTO team_messages(team_id,from_session,to_session,content,created)
                VALUES (?,?,?,?,?)""", (team_id, from_session, to_session, content, time.time()))
        return {"id": cursor.lastrowid, "to_session": to_session}

    def assignment(self, team_id, from_session, prompt, parent_run_id=None, follow_up_of=None):
        plan = self.plan(team_id)
        if follow_up_of:
            self.task(team_id, follow_up_of)
        return {"id": uuid.uuid4().hex, "team_id": team_id, "from_session": from_session,
                "prompt": prompt, "parent_run_id": parent_run_id, "follow_up_of": follow_up_of,
                "plan_id": plan["id"] if plan and plan["status"] == "approved" else None}

    def save_browser_scenario(self, team_id, job):
        self.access(team_id)
        if not job.checks:
            fail("browser_checks_required", "Add at least one fixed check before sharing a reusable browser scenario.")
        key = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("INSERT INTO team_browser_scenarios(id,team_id,job) VALUES (?,?,?)",
                       (key, team_id, job.model_dump_json()))
        return key

    def browser_scenarios(self, team_id):
        self.access(team_id)
        with self.store.connect() as db:
            rows = db.execute("SELECT id,job FROM team_browser_scenarios WHERE team_id=? ORDER BY rowid DESC LIMIT 25", (team_id,))
            return [{"id": row["id"], "task": json.loads(row["job"])["task"][:500]} for row in rows]

    def browser_scenario(self, team_id, scenario_id):
        self.access(team_id)
        with self.store.connect() as db:
            row = db.execute("SELECT job FROM team_browser_scenarios WHERE id=? AND team_id=?",
                             (scenario_id, team_id)).fetchone()
        if row is None:
            fail("browser_scenario_unavailable", "Choose a browser scenario explicitly shared with this team.")
        return BrowserJob.model_validate_json(row["job"])

    def dispatch(self, team_id, from_session, to_session, prompt, *, parent_run_id=None, follow_up_of=None,
                 browser_job=None, browser_binding=None, issue_task=None):
        sender = self.member(team_id, from_session)
        recipient = self.member(team_id, to_session)
        browser_handoff = (sender["role_id"] == "coding" and recipient["role_id"] == "testing"
                           and browser_job is not None and parent_run_id is not None)
        if from_session == to_session or not (sender["role_id"] == "general" or
                (sender["role_id"] == "product-manager" and recipient["role_id"] == "coding") or browser_handoff):
            fail("delegation_denied", "General can delegate to team members. The Product Manager can delegate to Coding.")
        if recipient["role_id"] == "coding" or browser_handoff:
            self.check_implementation(team_id)
        handoff = self.assignment(team_id, from_session, prompt, parent_run_id, follow_up_of)
        if issue_task:
            handoff.update(id=issue_task["id"], issue_revision=issue_task["revision"], plan_id=issue_task["plan_id"])
        instruction = f"Team handoff from {sender['role_id']} (task {handoff['id']}).\n\n" + prompt
        self.manager.start(to_session, instruction, handoff=handoff, browser_job=browser_job, browser_binding=browser_binding)
        return self.task(team_id, handoff["id"])

    async def finish(self, run_id, status, result, error=None):
        with self.store.connect() as db:
            row = db.execute(TASKS + " WHERE t.run_id=?", (run_id,)).fetchone()
        if row is None:
            return
        task = dict(row)
        revision, changes = None, None
        if status == "completed" and task["role_id"] == "coding" and task["plan_id"]:
            with self.store.connect() as db:
                plan = db.execute("SELECT baseline FROM team_plans WHERE id=?", (task["plan_id"],)).fetchone()
            if plan and plan["baseline"]:
                try:
                    async with self.manager.workspace_lock:
                        revision, files = await run_worker(snapshot, self.workspace)
                    changes = json.dumps(changed_files(json.loads(plan["baseline"]), files))
                except HarnessError as exc:
                    self.store.event(run_id, "team_evidence_unavailable", exc.as_dict())
        content = (result or (error or {}).get("message") or status)[:12000]
        with self.store.connect() as db:
            db.execute("UPDATE team_tasks SET result=?,revision=?,changes=? WHERE run_id=?",
                       (content, revision, changes, run_id))
            db.execute("""INSERT INTO team_messages(team_id,from_session,to_session,content,created,task_id,run_id)
                VALUES (?,?,?,?,?,?,?)""", (task["team_id"], task["to_session"], task["from_session"], content,
                                            time.time(), task["id"], run_id))

    def submit_plan(self, team_id, session_id, content, scope, acceptance, needs_user=False, *, run_id=None):
        role = self.member(team_id, session_id)["role_id"]
        if role not in ("general", "product-manager", "planner"):
            fail("plan_author", "General, the Product Manager or the Planner can propose the team's plan.")
        plan_id = uuid.uuid4().hex
        content, scope, acceptance = content.strip(), scope.strip(), acceptance.strip()
        if not all((content, scope, acceptance)):
            fail("invalid_plan", "Provide a plan, scope and acceptance conditions.")
        with self.store.connect() as db:
            binding = issue_plan_binding(db, team_id, run_id) if run_id and role == "planner" else None
            previous = db.execute(PLAN + " WHERE team_id=? AND approved_by IS NOT NULL ORDER BY rowid DESC LIMIT 1",
                                  (team_id,)).fetchone()
            current = db.execute("SELECT status FROM team_plans WHERE team_id=? ORDER BY rowid DESC LIMIT 1",
                                 (team_id,)).fetchone()
            if current and current["status"] == "awaiting_user":
                needs_user = True
            if previous and (previous["scope"] != scope or previous["acceptance"] != acceptance):
                needs_user = True
            db.execute("""INSERT INTO team_plans(id,team_id,content,scope,acceptance,author,status,created)
                VALUES (?,?,?,?,?,?,?,?)""", (plan_id, team_id, content, scope, acceptance, session_id,
                                             "awaiting_user" if needs_user or binding else "proposed", time.time()))
            if binding:
                db.execute("INSERT INTO team_issue_plans(plan_id,issue_task_id,issue_source_revision) VALUES (?,?,?)",
                           (plan_id, *binding))
        return self.plan(team_id)

    async def approve_plan(self, team_id, plan_id, session_id=None):
        if session_id and self.member(team_id, session_id)["role_id"] != "general":
            fail("plan_approval", "Only General or the user can confirm the team plan.")
        async with self.manager.workspace_lock:
            self.access(team_id)
            if self.manager.hubs.changing or self.manager.imports.ui_busy:
                fail("workspace_busy", "Wait for the active workspace operation before approving a plan.")
            plan = self.plan(team_id)
            if not plan or plan["id"] != plan_id or plan["status"] not in ("proposed", "awaiting_user"):
                fail("plan_approval", "Choose the current unapproved plan.")
            if session_id and plan["status"] == "awaiting_user":
                fail("user_decision_required", "The scope or acceptance conditions changed. Ask the user to confirm this plan.")
            with self.store.connect() as db:
                previous = db.execute("""SELECT id,baseline FROM team_plans WHERE team_id=? AND approved_by IS NOT NULL
                    ORDER BY rowid DESC LIMIT 1""", (team_id,)).fetchone()
                delivered = previous and db.execute("SELECT 1 FROM team_candidates WHERE team_id=? AND plan_id=?",
                                                    (team_id, previous["id"])).fetchone()
            if previous and not delivered and not plan.get("issue_task_id"):
                baseline = previous["baseline"]
            else:
                self.workspace.mkdir(parents=True, exist_ok=True)
                _, files = await run_worker(snapshot, self.workspace)
                baseline = json.dumps(files)
            # A newer proposal may arrive while the snapshot worker is hashing files.
            current = self.plan(team_id)
            if current["id"] != plan_id:
                fail("plan_approval", "A newer plan is available. Inspect it before approval.")
            with self.store.connect() as db:
                db.execute("UPDATE team_plans SET status='approved',approved_by=?,baseline=? WHERE id=?",
                           (session_id or "user", baseline, plan_id))
        return self.plan(team_id)

    async def inspect(self, team_id, task_id):
        self.access(team_id)
        task = self.task(team_id, task_id)
        plan = self.plan(team_id)
        if not plan or plan["status"] != "approved" or plan["id"] != task["plan_id"]:
            fail("plan_required", "The Coding handoff must belong to the current approved plan.")
        if task["role_id"] != "coding" or task["status"] != "completed" or not task["revision"]:
            fail("coding_required", "Choose a completed Coding task with a recorded workspace revision.")
        with self.store.connect() as db:
            stored = db.execute("SELECT changes FROM team_tasks WHERE id=?", (task_id,)).fetchone()
        changes = json.loads(stored["changes"] or "{}")
        if not changes:
            fail("no_changes", "This Coding task recorded no changes from the approved plan baseline.")
        revision, _ = await run_worker(snapshot, self.workspace)
        latest = self.plan(team_id)
        if latest["id"] != plan["id"] or latest["status"] != "approved":
            fail("plan_required", "The team plan changed during inspection. Inspect the current approved plan.")
        if revision != task["revision"]:
            fail("stale_revision", "The project changed after this Coding task. Recheck the changes in a new Coding handoff.")
        # Include only bounded evidence from successful tool results in this Coding run.
        diffs, verification = [], []
        for event in self.store.tool_results(task["run_id"]):
            result = event.get("result")
            if not event.get("ok") or not isinstance(result, dict):
                continue
            if event["name"] in ("write_file", "edit_file") and result.get("path") in changes:
                diffs.append({"path": result["path"], "change_id": result.get("change_id"),
                              "sha256": result.get("sha256"), "diff": result.get("diff", "")[:1600]})
            if event["name"] == "run_command" and result.get("team_verification"):
                verification.append({**result["team_verification"], "event_seq": event["seq"]})
        return {"task_id": task_id, "run_id": task["run_id"], "plan": plan, "revision": revision,
                "changes": changes, "diffs": diffs[-12:], "verification": verification}

    async def review(self, team_id, session_id, run_id, task_id, revision, verdict, evidence):
        role = self.member(team_id, session_id)["role_id"]
        if role not in ("reviewer", "challenger") or verdict not in ("pass", "changes_requested"):
            fail("review_role", "A Reviewer or Challenger must submit a pass or changes_requested verdict.")
        with self.store.connect() as db:
            active = db.execute("SELECT 1 FROM runs WHERE id=? AND session_id=? AND status='running'",
                                (run_id, session_id)).fetchone()
        inspected = any(event["name"] == "inspect_changes" and event.get("ok")
                        and event["result"].get("task_id") == task_id and event["result"].get("revision") == revision
                        for event in self.store.tool_results(run_id))
        if not active or not inspected:
            fail("inspection_required", "Inspect this Coding task and revision in the current review run before giving a verdict.")
        async with self.manager.workspace_lock:
            report = await self.inspect(team_id, task_id)
            if revision != report["revision"]:
                fail("stale_revision", "Use the revision returned by inspect_changes for this assignment.")
            with self.store.connect() as db:
                existing = db.execute("SELECT id FROM team_reviews WHERE run_id=?", (run_id,)).fetchone()
                if existing:
                    fail("review_recorded", "This run has already submitted its review.")
                rejected = db.execute(REVIEWS + """ WHERE v.team_id=? AND v.plan_id=? AND v.revision=?
                    AND v.verdict='changes_requested' AND r.status='completed'""",
                                      (team_id, report["plan"]["id"], revision)).fetchone()
                if rejected and verdict == "pass":
                    fail("rework_required", "Coding must address the feedback and provide a changed revision.")
                key = uuid.uuid4().hex
                db.execute("INSERT INTO team_reviews VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (key, team_id, task_id, report["plan"]["id"], run_id, role, revision, verdict, evidence, time.time()))
                if verdict == "changes_requested":
                    db.execute("""INSERT INTO team_messages(team_id,from_session,to_session,content,created,task_id,run_id)
                        VALUES (?,?,?,?,?,?,?)""", (team_id, session_id, self.role_session(team_id, "coding"),
                                                   evidence, time.time(), task_id, run_id))
        return {"id": key, "role_id": role, "revision": revision, "verdict": verdict, "evidence": evidence}

    async def release(self, team_id, task_id):
        async with self.manager.workspace_lock:
            if self.manager.hubs.changing or self.manager.imports.ui_busy:
                fail("workspace_busy", "Wait for the active workspace operation before preparing a candidate.")
            report = await self.inspect(team_id, task_id)
            revision = report["revision"]
            checks = {json.dumps([item["argv"], item["cwd"]]): item for item in report["verification"]
                      if item.get("revision") == revision}
            tests = list(checks.values())
            if not tests or any(item["passed_tests"] <= 0 for item in tests):
                fail("verification_required", "Run a passing unittest or pytest command on this revision in the Coding chat.")
            with self.store.connect() as db:
                reviews = db.execute(REVIEWS + """ WHERE v.team_id=? AND v.task_id=? AND v.revision=?
                    AND v.plan_id=? AND r.status='completed' ORDER BY v.rowid""",
                                     (team_id, task_id, revision, report["plan"]["id"])).fetchall()
                if {r["role_id"] for r in reviews if r["verdict"] == "pass"} != {"reviewer", "challenger"} or any(
                        r["verdict"] == "changes_requested" for r in reviews):
                    fail("reviews_required", "Obtain passing Reviewer and Challenger receipts for this Coding task and revision.")
                existing = db.execute("""SELECT * FROM team_candidates WHERE team_id=? AND task_id=? AND revision=?""",
                                      (team_id, task_id, revision)).fetchone()
                if existing:
                    return {**dict(existing), "status": "local_draft"}
                body = "\n".join([
                    "## Proposed change", report["plan"]["content"], "", "## Acceptance conditions",
                    report["plan"]["acceptance"], "", f"Workspace revision: {revision}",
                    f"Coding run: {report['run_id']}", "", "## Changed files",
                    *["- " + name for name in report["changes"]], "", "## Verification",
                    *[f"- {item['runner']}: {item['passed_tests']} passed (run event {item['event_seq']})" for item in tests],
                    "", "## Independent review", *[f"- {r['role_id']} ({r['run_id']}): {r['evidence']}" for r in reviews],
                ])
                key = uuid.uuid4().hex
                db.execute("INSERT INTO team_candidates VALUES (?,?,?,?,?,?,?)",
                           (key, team_id, report["plan"]["id"], task_id, revision, body, time.time()))
                saved = db.execute("SELECT * FROM team_candidates WHERE id=?", (key,)).fetchone()
        return {**dict(saved), "status": "local_draft"}
