import json
import sqlite3
from contextlib import closing, contextmanager
import time
import uuid
from .errors import HarnessError

ACTIVE = ("running", "awaiting_approval", "cancelling")


@contextmanager
def service_lock(state_dir):
    """Own startup and recovery per installation. The OS releases this lock on process exit."""
    state_dir.mkdir(parents=True, exist_ok=True)
    # A separate SQLite file keeps the run database available to normal requests.
    with closing(sqlite3.connect(state_dir / "service-lock.sqlite3", timeout=0)) as lease:
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise RuntimeError("Agent Lab is already running for this installation. Open the existing workbench.") from None
            raise
        yield

VISIBLE_SESSIONS = """FROM sessions s
    LEFT JOIN teams t ON t.id=s.team_id LEFT JOIN chat_projects p ON p.id=s.project_id
    WHERE s.history_hidden=0 AND (:workspace IS NULL OR (
        s.workspace=:workspace AND (s.team_id IS NULL OR t.workspace=:workspace)
        AND (s.role_workspace IS NULL OR s.role_workspace=:workspace)
        AND (s.project_id IS NULL OR p.workspace=:workspace)))"""

class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.default_workspace = None
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, created REAL NOT NULL, messages TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chat_projects (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
                    UNIQUE (workspace,name));
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, model_id TEXT,
                    status TEXT NOT NULL, created REAL NOT NULL, error TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    time REAL NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_by_run ON events(run_id,seq);
                CREATE INDEX IF NOT EXISTS runs_by_session ON runs(session_id,created);
                CREATE TABLE IF NOT EXISTS run_messages (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, message_id TEXT NOT NULL,
                    content TEXT NOT NULL, delivery TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued', next_run_id TEXT,
                    UNIQUE(run_id,message_id));
                CREATE TABLE IF NOT EXISTS context_checkpoints (
                    session_id TEXT PRIMARY KEY, covered INTEGER NOT NULL, fingerprint TEXT NOT NULL,
                    summary TEXT NOT NULL, method TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS goals (
                    id TEXT PRIMARY KEY, session_id TEXT UNIQUE NOT NULL, workspace TEXT NOT NULL,
                    model_id TEXT NOT NULL, objective TEXT NOT NULL, scope TEXT NOT NULL,
                    status TEXT NOT NULL, phase TEXT NOT NULL, next_step TEXT NOT NULL, reason TEXT NOT NULL,
                    rounds INTEGER NOT NULL DEFAULT 0, idle_rounds INTEGER NOT NULL DEFAULT 0,
                    blocker_rounds INTEGER NOT NULL DEFAULT 0, checkpoint TEXT NOT NULL, run_id TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS active_workspace_goal ON goals(workspace) WHERE status='active';
                CREATE TABLE IF NOT EXISTS goal_runs (
                    goal_id TEXT NOT NULL, run_id TEXT NOT NULL, PRIMARY KEY(goal_id,run_id));
                CREATE TABLE IF NOT EXISTS goal_observations (
                    goal_id TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(goal_id,digest));
                CREATE TABLE IF NOT EXISTS teams (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, workspace TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS delegation_teams (
                    origin_session TEXT NOT NULL, workspace TEXT NOT NULL, team_id TEXT UNIQUE NOT NULL,
                    PRIMARY KEY(origin_session,workspace));
                CREATE TABLE IF NOT EXISTS team_tasks (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, from_session TEXT NOT NULL, to_session TEXT NOT NULL,
                    run_id TEXT UNIQUE NOT NULL, parent_run_id TEXT, follow_up_of TEXT, prompt TEXT NOT NULL,
                    plan_id TEXT, revision TEXT, changes TEXT, result TEXT);
                CREATE INDEX IF NOT EXISTS tasks_by_team ON team_tasks(team_id);
                CREATE TABLE IF NOT EXISTS team_messages (
                    id INTEGER PRIMARY KEY, team_id TEXT NOT NULL, from_session TEXT NOT NULL,
                    to_session TEXT, content TEXT NOT NULL, created REAL NOT NULL, task_id TEXT, run_id TEXT, kind TEXT);
                CREATE TABLE IF NOT EXISTS team_plans (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, content TEXT NOT NULL, scope TEXT NOT NULL,
                    acceptance TEXT NOT NULL, author TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
                    approved_by TEXT, baseline TEXT);
                CREATE INDEX IF NOT EXISTS plans_by_team ON team_plans(team_id);
                CREATE TABLE IF NOT EXISTS team_issue_plans (
                    plan_id TEXT PRIMARY KEY, issue_task_id TEXT NOT NULL, issue_source_revision TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS team_reviews (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, task_id TEXT NOT NULL, plan_id TEXT NOT NULL,
                    run_id TEXT UNIQUE NOT NULL, role_id TEXT NOT NULL, revision TEXT NOT NULL, verdict TEXT NOT NULL,
                    evidence TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS team_browser_scenarios (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, job TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS team_candidates (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, plan_id TEXT NOT NULL, task_id TEXT NOT NULL,
                    revision TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
            """)
            if "kind" not in {row[1] for row in db.execute("PRAGMA table_info(team_messages)")}:
                db.execute("ALTER TABLE team_messages ADD COLUMN kind TEXT")
            columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
            if "allow_all_execution" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN allow_all_execution INTEGER NOT NULL DEFAULT 0")
            if "approval_mode" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN approval_mode TEXT")
            if "execution_target" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN execution_target TEXT NOT NULL DEFAULT 'local'")
            if "role_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN role_id TEXT NOT NULL DEFAULT 'general'")
            if "team_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN team_id TEXT")
            if "role_workspace" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN role_workspace TEXT")
            if "profile_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN profile_id TEXT")
            if "history_hidden" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN history_hidden INTEGER NOT NULL DEFAULT 0")
            if "project_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN project_id TEXT REFERENCES chat_projects(id)")
            if "workspace" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN workspace TEXT")
            if "request_trial" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN request_trial TEXT")
            if "agent_teaching" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN agent_teaching TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS sessions_by_workspace ON sessions(workspace)")
            if "chat_cleared" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN chat_cleared INTEGER NOT NULL DEFAULT 0")
            if "change_receipt" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN change_receipt TEXT")
            if "user_turn" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN user_turn INTEGER")
            if "steering_open" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN steering_open INTEGER NOT NULL DEFAULT 1")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_member_role ON sessions(team_id,role_id)")

        with closing(self.connect()) as db, db:
            # Preserve Issue tasks and their cross-table links while allowing handoff without a chat.
            db.execute("BEGIN IMMEDIATE")
            origin_required = any(row["name"] == "origin_session" and row["notnull"]
                                  for row in db.execute("PRAGMA table_info(team_issue_tasks)"))
            if origin_required:
                db.execute("ALTER TABLE team_issue_tasks RENAME TO legacy_issue_tasks")
            db.execute("""CREATE TABLE IF NOT EXISTS team_issue_tasks (
                id TEXT PRIMARY KEY, source_key TEXT UNIQUE NOT NULL, team_id TEXT NOT NULL,
                origin_session TEXT, source TEXT NOT NULL, source_revision TEXT NOT NULL,
                created REAL NOT NULL, run_source_revision TEXT)""")
            if origin_required:
                db.execute("""INSERT INTO team_issue_tasks
                    (id,source_key,team_id,origin_session,source,source_revision,created,run_source_revision)
                    SELECT id,source_key,team_id,origin_session,source,source_revision,created,run_source_revision
                    FROM legacy_issue_tasks""")
                db.execute("DROP TABLE legacy_issue_tasks")
            db.execute("CREATE INDEX IF NOT EXISTS issue_tasks_by_team ON team_issue_tasks(team_id)")
            db.execute("CREATE INDEX IF NOT EXISTS issue_tasks_by_origin ON team_issue_tasks(origin_session)")

    def recover_interrupted(self):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE sessions SET allow_all_execution=0 WHERE execution_target='jupyterhub'")
            # A crash can occur after saving the question but before the manager records its terminal status.
            db.execute("""UPDATE runs AS r SET status='needs_input',
                          error=json_object('code','task_input_required','stage','task_recovery','retryable',json('false'),
                                'message',(SELECT json_extract(messages,'$[#-1].content') FROM sessions WHERE id=r.session_id))
                          WHERE r.status='running' AND r.steering_open=0 AND r.id=(
                                SELECT json_extract(messages,'$[#-1]._pending_input.run_id')
                                FROM sessions WHERE id=r.session_id)""")
            db.execute("UPDATE runs SET status='interrupted' WHERE status IN ('running','awaiting_approval','cancelling')")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def bind_legacy_workspaces(self, default):
        self.default_workspace = str(default)
        with self.connect() as db:
            db.execute("""UPDATE sessions AS s SET workspace=COALESCE(
                (SELECT workspace FROM teams WHERE id=s.team_id),
                (SELECT workspace FROM chat_projects WHERE id=s.project_id), s.role_workspace,
                (SELECT workspace FROM goals WHERE session_id=s.id),
                (SELECT json_extract(e.data,'$.workspace') FROM runs r JOIN events e ON e.run_id=r.id
                    WHERE r.session_id=s.id AND e.type='run_started' AND json_valid(e.data)
                    AND json_type(e.data,'$.workspace')='text' AND json_extract(e.data,'$.workspace')!=''
                    ORDER BY e.seq DESC LIMIT 1), ?)
                WHERE s.workspace IS NULL""", (self.default_workspace,))

    def projects(self, workspace):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT id,name FROM chat_projects WHERE workspace=? ORDER BY name", (workspace,))]

    def create_project(self, workspace, name):
        name = name.strip()
        if not name or len(name) > 100:
            raise HarnessError("invalid_project", "Give the project a name of 1–100 characters.")
        key = uuid.uuid4().hex
        with self.connect() as db:
            if not db.execute("""INSERT INTO chat_projects (id,workspace,name) VALUES (?,?,?)
                    ON CONFLICT (workspace,name) DO NOTHING""", (key, workspace, name)).rowcount:
                raise HarnessError("invalid_project", "A project with this name already exists in this workspace.")
        return {"id": key, "name": name}

    @staticmethod
    def _require_project(db, project_id, workspace):
        if project_id is not None and not db.execute(
                "SELECT 1 FROM chat_projects WHERE id=? AND workspace=?", (project_id, workspace)).fetchone():
            raise HarnessError("unknown_project", "Choose a project in the current workspace.")

    def create_session(self, title="New task", approval_mode=None, role_id="general", role_workspace=None, *,
                       project_id=None, workspace=None, request_trial=None, agent_teaching=None):
        key = uuid.uuid4().hex
        with self.connect() as db:
            self._require_project(db, project_id, workspace)
            db.execute("""INSERT INTO sessions (id,title,created,messages,approval_mode,role_id,role_workspace,
                project_id,workspace,request_trial,agent_teaching) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (key, title[:100], time.time(), "[]", approval_mode, role_id, role_workspace, project_id,
                 workspace or role_workspace or self.default_workspace, json.dumps(request_trial) if request_trial else None,
                 json.dumps(agent_teaching) if agent_teaching else None))
        return self.session(key)

    def teaching_saved(self, session_id, role_id, sha256):
        with self.connect() as db:
            db.execute("UPDATE sessions SET agent_teaching=? WHERE id=? AND agent_teaching IS NOT NULL",
                       (json.dumps({"role_id": role_id, "sha256": sha256}), session_id))

    def sessions(self, workspace=None, project_id=None, query=""):
        with self.connect() as db:
            if project_id:
                self._require_project(db, project_id, workspace)
            db.create_function("lower_title", 1, str.lower, deterministic=True)
            return [dict(r) for r in db.execute(f"""SELECT s.id,s.title,s.created,s.allow_all_execution,s.approval_mode,
                s.role_id,s.team_id,s.role_workspace,s.profile_id,s.project_id,s.workspace,
                COALESCE((SELECT MAX(r.created) FROM runs r WHERE r.session_id=s.id AND r.chat_cleared=0),s.created) AS updated
                {VISIBLE_SESSIONS} AND (:project_id IS NULL OR COALESCE(s.project_id,'')=:project_id)
                AND (:query='' OR instr(lower_title(s.title),:query)>0)
                ORDER BY updated DESC LIMIT 200""", {"workspace": workspace, "project_id": project_id, "query": query.lower()})]

    def move_session(self, key, workspace, project_id):
        with self.connect() as db:
            self._require_project(db, project_id, workspace)
            changed = db.execute(f"""UPDATE sessions SET project_id=:project_id
                WHERE id IN (SELECT s.id {VISIBLE_SESSIONS} AND s.id=:id)""",
                {"id": key, "workspace": workspace, "project_id": project_id})
            if not changed.rowcount:
                raise KeyError(key)
        return {"id": key, "project_id": project_id}

    def delete_session(self, key):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session = db.execute("SELECT team_id FROM sessions WHERE id=?", (key,)).fetchone()
            if session is None:
                raise KeyError(key)
            # A parent can finish before its delegate. Check the whole handoff before removing its history.
            active = db.execute("""WITH RECURSIVE family(id) AS (
                SELECT id FROM runs WHERE session_id=?
                UNION SELECT t.run_id FROM team_tasks t JOIN family f ON t.parent_run_id=f.id
                UNION SELECT t.parent_run_id FROM team_tasks t JOIN family f ON t.run_id=f.id
                    WHERE t.parent_run_id IS NOT NULL)
                SELECT 1 FROM runs JOIN family USING(id) WHERE status IN (?,?,?)
                UNION ALL SELECT 1 FROM goals WHERE status='active'
                    AND (session_id=? OR run_id IN (SELECT id FROM family)) LIMIT 1""", (key, *ACTIVE, key)).fetchone()
            if active:
                raise HarnessError("workspace_busy", "Stop the related task or pause its goal before deleting this chat.")

            runs = "SELECT id FROM runs WHERE session_id=?"
            db.execute(f"DELETE FROM events WHERE run_id IN ({runs})", (key,))
            db.execute(f"DELETE FROM run_messages WHERE run_id IN ({runs})", (key,))
            db.execute("DELETE FROM context_checkpoints WHERE session_id=?", (key,))
            db.execute("DELETE FROM goal_observations WHERE goal_id IN (SELECT id FROM goals WHERE session_id=?)", (key,))
            db.execute(f"DELETE FROM goal_runs WHERE run_id IN ({runs})", (key,))
            db.execute("DELETE FROM goals WHERE session_id=?", (key,))
            if session["team_id"]:
                # Shared board tasks and reviews use these run IDs, statuses and member identities.
                db.execute("UPDATE runs SET chat_cleared=1,error=NULL,change_receipt=NULL WHERE session_id=?", (key,))
                db.execute("""UPDATE sessions SET messages='[]',history_hidden=1,allow_all_execution=0,
                    approval_mode=CASE WHEN approval_mode='trusted' THEN 'execution' ELSE approval_mode END,
                    execution_target='local' WHERE id=?""", (key,))
            else:
                db.execute(f"UPDATE team_tasks SET parent_run_id=NULL WHERE parent_run_id IN ({runs})", (key,))
                db.execute("DELETE FROM runs WHERE session_id=?", (key,))
                db.execute("DELETE FROM sessions WHERE id=?", (key,))

    def set_approval_mode(self, key, mode):
        with self.connect() as db:
            changed = db.execute("UPDATE sessions SET approval_mode=?, allow_all_execution=0 WHERE id=?", (mode, key))
            if changed.rowcount != 1:
                raise KeyError(key)

    def set_session_agent(self, key, role_id, role_workspace):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_agent_edit(db, key)
            db.execute("""UPDATE sessions SET role_id=?,role_workspace=?,allow_all_execution=0 WHERE id=?""",
                       (role_id, role_workspace, key))

    @staticmethod
    def require_agent_edit(db, key):
        session = db.execute("SELECT team_id FROM sessions WHERE id=?", (key,)).fetchone()
        if not session:
            raise KeyError(key)
        if session["team_id"]:
            raise HarnessError("team_role", "This chat holds a team seat. Open a standalone chat to select another agent.", "agents")
        active = db.execute("""WITH RECURSIVE family(id) AS (
                SELECT id FROM runs WHERE session_id=?
                UNION SELECT t.run_id FROM team_tasks t JOIN family f ON t.parent_run_id=f.id)
            SELECT 1 FROM runs JOIN family USING(id) WHERE status IN (?,?,?)
            UNION ALL SELECT 1 FROM goals WHERE session_id=? AND status!='complete' LIMIT 1""",
                            (key, *ACTIVE, key)).fetchone()
        if active:
            raise HarnessError("workspace_busy", "Finish the active work and complete or clear any unfinished goal "
                               "before changing this conversation's agent.", "agents")

    def set_execution_approval(self, key, allow_all):
        with self.connect() as db:
            changed = db.execute("UPDATE sessions SET allow_all_execution=? WHERE id=?", (int(allow_all), key))
            if changed.rowcount != 1:
                raise KeyError(key)

    def set_execution_target(self, key, target, default_mode):
        with self.connect() as db:
            changed = db.execute("""UPDATE sessions SET execution_target=?, allow_all_execution=0,
                approval_mode=CASE WHEN COALESCE(approval_mode, ?)='trusted' THEN 'execution' ELSE approval_mode END
                WHERE id=?""", (target, default_mode, key))
            if changed.rowcount != 1:
                raise KeyError(key)

    def reset_workspace_grants(self, default_mode):
        with self.connect() as db:
            db.execute("""UPDATE sessions SET allow_all_execution=0,
                approval_mode=CASE WHEN COALESCE(approval_mode, ?)='trusted' THEN 'execution' ELSE approval_mode END""",
                       (default_mode,))

    def execution_allowed(self, key):
        with self.connect() as db:
            row = db.execute("SELECT allow_all_execution FROM sessions WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        return bool(row[0])

    def session(self, key):
        with self.connect() as db:
            row = db.execute("""SELECT s.*,p.workspace AS project_workspace FROM sessions s
                LEFT JOIN chat_projects p ON p.id=s.project_id WHERE s.id=?""", (key,)).fetchone()
        if not row:
            raise KeyError(key)
        result = dict(row)
        result["messages"] = json.loads(result["messages"])
        result["request_trial"] = json.loads(result["request_trial"]) if result["request_trial"] else None
        result["agent_teaching"] = json.loads(result["agent_teaching"]) if result["agent_teaching"] else None
        return result

    def session_scope(self, key):
        with self.connect() as db:
            row = db.execute("""SELECT s.id,s.role_id,s.role_workspace,s.team_id,s.profile_id,s.project_id,s.workspace,
                s.request_trial,s.agent_teaching,
                p.workspace AS project_workspace FROM sessions s LEFT JOIN chat_projects p ON p.id=s.project_id
                WHERE s.id=?""", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        result = dict(row)
        result["request_trial"] = json.loads(result["request_trial"]) if result["request_trial"] else None
        result["agent_teaching"] = json.loads(result["agent_teaching"]) if result["agent_teaching"] else None
        return result

    def save_messages(self, key, messages):
        with self.connect() as db:
            db.execute("UPDATE sessions SET messages=? WHERE id=?", (json.dumps(messages), key))

    def latest_run(self, session_id):
        with self.connect() as db:
            row = db.execute("""SELECT id,status,model_id FROM runs WHERE session_id=? AND chat_cleared=0
                                ORDER BY created DESC,rowid DESC LIMIT 1""", (session_id,)).fetchone()
        return dict(row) if row else None

    def delegated_goal_for_answer(self, run_id):
        with self.connect() as db:
            event = db.execute("SELECT data FROM events WHERE run_id=? AND type='run_started' ORDER BY seq LIMIT 1",
                               (run_id,)).fetchone()
            saved = json.loads(event[0]).get("delegated_goal") if event else None
            if saved:
                root = saved["run_id"]
                mode = saved["approval_mode"]
            else:
                # Older delegates have no policy receipt. Their original goal is still in the handoff chain.
                row = db.execute("""WITH RECURSIVE ancestors(id) AS (
                    SELECT ?
                    UNION SELECT t.parent_run_id FROM ancestors a JOIN team_tasks t ON t.run_id=a.id
                        WHERE t.parent_run_id IS NOT NULL
                    UNION SELECT t.parent_run_id FROM ancestors a JOIN team_messages m ON m.run_id=a.id
                        JOIN team_tasks t ON t.id=m.task_id AND t.team_id=m.team_id
                        JOIN runs r ON r.id=a.id AND r.session_id=t.to_session WHERE t.parent_run_id IS NOT NULL)
                    SELECT g.run_id FROM ancestors a JOIN goal_runs g ON g.run_id=a.id WHERE a.id!=? LIMIT 1""",
                                 (run_id, run_id)).fetchone()
                if not row:
                    return None
                root, mode = row[0], "all"
            active = db.execute("SELECT 1 FROM goals WHERE run_id=? AND status='active'", (root,)).fetchone()
        return root, mode, bool(active)

    def add_session_note(self, session_id, message_id, content):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            messages = json.loads(db.execute("SELECT messages FROM sessions WHERE id=?", (session_id,)).fetchone()[0])
            for message in messages:
                if message.get("_session_note") == message_id:
                    if message["content"] != content:
                        raise HarnessError("invalid_run_message", "This note ID already has different content.", "runtime")
                    return
            latest = db.execute("""SELECT status FROM runs WHERE session_id=? AND chat_cleared=0
                                   ORDER BY created DESC,rowid DESC LIMIT 1""", (session_id,)).fetchone()
            if latest and latest[0] in (*ACTIVE, "needs_input"):
                raise HarnessError("run_input_closed", "Include the current run ID to supplement or answer the task.", "runtime")
            messages.append({"role": "user", "content": content, "_session_note": message_id})
            db.execute("UPDATE sessions SET messages=?,history_hidden=0 WHERE id=?", (json.dumps(messages), session_id))

    def delivered_input(self, run_id, message_id):
        with self.connect() as db:
            row = db.execute("""SELECT delivery,content,state,next_run_id FROM run_messages
                                WHERE run_id=? AND message_id=?""", (run_id, message_id)).fetchone()
        return dict(row) if row else None

    def create_run(self, session_id, model_id):
        key = uuid.uuid4().hex
        with self.connect() as db:
            if not db.execute("UPDATE sessions SET history_hidden=0 WHERE id=?", (session_id,)).rowcount:
                raise KeyError(session_id)
            db.execute("INSERT INTO runs(id,session_id,model_id,status,created) VALUES (?,?,?,?,?)",
                       (key, session_id, model_id, "running", time.time()))
        return key

    def begin_run(self, session_id, model_id, messages, handoff=None, *, bind_goal=None, recover_run=None,
                  followup_parent=None, input_parent=None, input_id=None, member_result=False):
        key = recover_run or uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if input_parent:
                latest = db.execute("""SELECT id,status FROM runs WHERE session_id=? AND chat_cleared=0
                                       ORDER BY created DESC,rowid DESC LIMIT 1""", (session_id,)).fetchone()
                if not latest or latest["id"] != input_parent or latest["status"] != "needs_input":
                    raise HarnessError("run_input_closed", "This question has already been answered or superseded.", "runtime")
                if input_id is not None:
                    db.execute("""INSERT INTO run_messages(run_id,message_id,content,delivery,state,next_run_id)
                                  VALUES(?,?,?,?,'applied',?)""",
                               (input_parent, input_id, messages[-1]["content"],
                                "team_answer" if member_result else "answer", key))
            active = db.execute("SELECT 1 FROM runs WHERE session_id=? AND status IN (?,?,?)",
                                (session_id, *ACTIVE)).fetchone()
            if active or (not bind_goal and db.execute(
                    "SELECT 1 FROM goals WHERE session_id=? AND status='active'", (session_id,)).fetchone()):
                raise HarnessError("workspace_busy", "This conversation already has an active run.", "runtime")
            if bind_goal:
                bind_goal(db, key, model_id)
            if not db.execute("UPDATE sessions SET messages=?,history_hidden=0 WHERE id=?",
                              (json.dumps(messages), session_id)).rowcount:
                raise KeyError(session_id)
            if recover_run:
                changed = db.execute("""UPDATE runs SET status='running',error=NULL,steering_open=1
                    WHERE id=? AND session_id=? AND model_id=? AND status='interrupted'""", (key, session_id, model_id))
                if changed.rowcount != 1:
                    raise HarnessError("goal_busy", "This checkpoint has already been recovered.", "goal")
            else:
                user_turn = sum(m.get("role") == "user" and not m.get("_goal_continuation") for m in messages)
                db.execute("INSERT INTO runs(id,session_id,model_id,status,created,user_turn) VALUES (?,?,?,?,?,?)",
                           (key, session_id, model_id, "running", time.time(), user_turn or None))
            if followup_parent is not None:
                changed = db.execute("""UPDATE run_messages SET state='started',next_run_id=?
                    WHERE run_id=(SELECT id FROM runs WHERE id=? AND session_id=? AND status='completed')
                    AND delivery='after_success' AND state='queued'""", (key, followup_parent, session_id))
                if not changed.rowcount:
                    raise HarnessError("run_input_closed", "There is no waiting follow-up for this task.", "runtime")
            if handoff and not recover_run:
                if input_parent and messages[-1].get("_input_answer"):
                    # A reply continues the same assignment, including its sender, issue and plan.
                    # Previous runs, events and board messages keep their original IDs.
                    resumed = db.execute("""SELECT id FROM team_tasks
                        WHERE team_id=? AND to_session=? AND run_id=?""",
                                         (handoff["team_id"], session_id, input_parent)).fetchone()
                    if resumed:
                        db.execute("""UPDATE team_tasks SET run_id=?,parent_run_id=COALESCE(?,parent_run_id),
                                   result=NULL,revision=NULL,changes=NULL WHERE id=?""",
                                   (key, handoff.get("answer_parent_run"), resumed["id"]))
                        db.execute("""INSERT INTO team_messages(team_id,from_session,to_session,content,created,task_id,run_id,kind)
                            VALUES (?,?,?,?,?,?,?,'operator_answer')""",
                                   (handoff["team_id"], session_id, None, messages[-1]["content"],
                                    time.time(), resumed["id"], key))
                        return key
                if issue_revision := handoff.get("issue_revision"):
                    claimed = db.execute("""UPDATE team_issue_tasks SET run_source_revision=?
                        WHERE id=? AND team_id=? AND source_revision=? AND run_source_revision IS NULL
                        AND ?=(SELECT CASE WHEN p.status='approved' AND p.approved_by='user'
                            AND b.issue_task_id=team_issue_tasks.id AND b.issue_source_revision=team_issue_tasks.source_revision
                            THEN p.id END FROM team_plans p LEFT JOIN team_issue_plans b ON b.plan_id=p.id
                            WHERE p.team_id=? ORDER BY p.rowid DESC LIMIT 1)""",
                                         (issue_revision, handoff["id"], handoff["team_id"], issue_revision,
                                          handoff["plan_id"], handoff["team_id"]))
                    if not claimed.rowcount:
                        raise HarnessError("issue_task_changed", "Refresh the team board and review the current issue and plan.", "team")
                db.execute("""INSERT INTO team_tasks
                    (id,team_id,from_session,to_session,run_id,parent_run_id,follow_up_of,prompt,plan_id)
                    VALUES (:id,:team_id,:from_session,:to_session,:run_id,:parent_run_id,:follow_up_of,:prompt,:plan_id)""",
                           {**handoff, "to_session": session_id, "run_id": key})
                db.execute("""INSERT INTO team_messages(team_id,from_session,to_session,content,created,task_id,run_id)
                    VALUES (?,?,?,?,?,?,?)""", (handoff["team_id"], handoff["from_session"], session_id,
                                                handoff["prompt"], time.time(), handoff["id"], key))
        return key

    def tool_results(self, key):
        with self.connect() as db:
            rows = db.execute("SELECT seq,data FROM events WHERE run_id=? AND type='tool_result' ORDER BY seq", (key,))
            return [{"seq": row["seq"], **json.loads(row["data"])} for row in rows]

    def queue_run_message(self, key, message_id, content, delivery):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT message_id,content,delivery,state FROM run_messages WHERE run_id=? AND message_id=?",
                               (key, message_id)).fetchone()
            if prior:
                if (prior["content"], prior["delivery"]) != (content, delivery):
                    raise HarnessError("invalid_run_message", "This message ID was already used for different input.", "runtime")
                return dict(prior), False
            active = db.execute("SELECT status,steering_open FROM runs WHERE id=? AND chat_cleared=0", (key,)).fetchone()
            if (not active or active["status"] not in {"running", "awaiting_approval"}
                    or (delivery in {"steer", "supplement"} and not active["steering_open"])):
                raise HarnessError("run_input_closed", "The task has finished accepting this input. Send it as a new message.", "runtime")
            db.execute("INSERT INTO run_messages(run_id,message_id,content,delivery) VALUES(?,?,?,?)",
                       (key, message_id, content, delivery))
        return {"message_id": message_id, "content": content, "delivery": delivery, "state": "queued"}, True

    def queued_run_messages(self, key, delivery):
        # The running-task queue includes both corrections and supplemental facts, in arrival order.
        alternate = "supplement" if delivery == "steer" else delivery
        with self.connect() as db:
            return [dict(row) for row in db.execute("""SELECT message_id,content,delivery,state FROM run_messages
                WHERE run_id=? AND delivery IN (?,?) AND state IN ('queued','ready') ORDER BY seq""", (key, delivery, alternate))]

    def steer_pending(self, key):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM run_messages WHERE run_id=? AND delivery IN ('steer','supplement') AND state='queued' LIMIT 1",
                              (key,)).fetchone() is not None

    def seal_steering(self, key):
        with self.connect() as db:
            result = db.execute("""UPDATE runs SET steering_open=0 WHERE id=? AND NOT EXISTS (
                SELECT 1 FROM run_messages WHERE run_id=? AND delivery IN ('steer','supplement') AND state='queued')""", (key, key))
            return bool(result.rowcount)

    def apply_steering(self, key, session_id, messages):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute("""SELECT message_id,content,delivery FROM run_messages
                WHERE run_id=? AND delivery IN ('steer','supplement') AND state='queued' ORDER BY seq""", (key,)).fetchall()
            previous = next((m for m in reversed(messages) if m["role"] == "user"), {})
            additions = []
            for row in pending:
                message = {"role": "user", "content": row["content"], "_steering_id": row["message_id"]}
                if row["delivery"] == "supplement":
                    message["_supplement_to"] = (previous.get("_supplement_to") or
                                                 previous.get("_input_answer", {}).get("objective") or previous.get("content", ""))
                additions.append(message)
                previous = message
            db.execute("UPDATE sessions SET messages=? WHERE id=?", (json.dumps(messages + additions), session_id))
            db.execute("UPDATE run_messages SET state='ready' WHERE run_id=? AND delivery IN ('steer','supplement') AND state='queued'", (key,))
        messages.extend(additions)
        return additions

    def apply_run_message(self, key, message_id):
        with self.connect() as db:
            result = db.execute("UPDATE run_messages SET state='applied' WHERE run_id=? AND message_id=? AND state='ready'",
                                (key, message_id))
            return bool(result.rowcount)

    def followup_run(self, key):
        with self.connect() as db:
            row = db.execute("SELECT next_run_id FROM run_messages WHERE run_id=? AND delivery IN ('after_success','team_answer','answer') AND next_run_id IS NOT NULL LIMIT 1",
                             (key,)).fetchone()
        return row[0] if row else None

    def status(self, key, status, error=None):
        with self.connect() as db:
            db.execute("UPDATE runs SET status=?,error=? WHERE id=?", (status, json.dumps(error) if error else None, key))

    def save_receipt(self, key, receipt):
        with self.connect() as db:
            db.execute("UPDATE runs SET change_receipt=? WHERE id=? AND chat_cleared=0",
                       (json.dumps(receipt, ensure_ascii=False), key))

    def receipt(self, key):
        with self.connect() as db:
            row = db.execute("SELECT change_receipt FROM runs WHERE id=? AND chat_cleared=0", (key,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def event(self, key, kind, data):
        with self.connect() as db:
            db.execute("INSERT INTO events(run_id,time,type,data) VALUES(?,?,?,?)",
                       (key, time.time(), kind, json.dumps(data, ensure_ascii=False)))

    def notify_ancestors(self, key, kind, data):
        with self.connect() as db:
            db.execute("""WITH RECURSIVE ancestors(id) AS (
                SELECT parent_run_id FROM team_tasks WHERE run_id=? AND parent_run_id IS NOT NULL
                UNION SELECT t.parent_run_id FROM team_tasks t JOIN ancestors a ON a.id=t.run_id
                WHERE t.parent_run_id IS NOT NULL)
                INSERT INTO events(run_id,time,type,data) SELECT id,?,?,? FROM ancestors""",
                       (key, time.time(), kind, json.dumps(data, ensure_ascii=False)))

    def run(self, key, after=0):
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
            events = db.execute("SELECT * FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 200",
                                (key, after)).fetchall()
        if not row:
            raise KeyError(key)
        value = dict(row)
        value["change_receipt"] = json.loads(value["change_receipt"]) if value["change_receipt"] else None
        value["error"] = json.loads(value["error"]) if value["error"] else None
        value["events"] = [{**dict(e), "data":json.loads(e["data"])} for e in events]
        return value

    def runs(self, session_id):
        with self.connect() as db:
            result = []
            for row in db.execute("""SELECT r.id,r.status,r.model_id,r.created,r.user_turn,r.change_receipt,
                    (SELECT data FROM events WHERE run_id=r.id AND type='run_started' ORDER BY seq LIMIT 1) AS started
                    FROM runs r WHERE r.session_id=? AND r.chat_cleared=0 ORDER BY r.created DESC""", (session_id,)):
                item = dict(row)
                started = json.loads(item.pop("started") or "{}")
                item["agent_id"] = started.get("profile_id") or started.get("role_id")
                item["agent_name"] = started.get("role_name")
                value = json.loads(item.pop("change_receipt") or "null")
                if value is not None:
                    for file in value["files"]:
                        file.pop("diff", None)
                    item["change_receipt"] = value
                result.append(item)
            return result
