import asyncio
import json
import sqlite3
import uuid

import pytest

from agent_harness.errors import HarnessError
from agent_harness.runtime.manager import RunManager
from agent_harness.store import Store
from agent_harness.tests.test_runtime import wait_approval
from agent_harness.tests.test_workbench import client_for


def manager_for(settings, skills, factory=None):
    store = Store(settings.state_dir / "runs.sqlite3")
    return RunManager(settings, store, skills, **({"model_factory": factory} if factory else {}))


def members(team):
    return {member["role_id"]: member["id"] for member in team["members"]}


def tool(name, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": uuid.uuid4().hex, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def test_existing_chat_is_standalone_general(settings, skills):
    path = settings.state_dir / "runs.sqlite3"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY,title TEXT,created REAL,messages TEXT)")
        db.execute("INSERT INTO sessions VALUES ('old','Old chat',1,'[]')")
    manager = manager_for(settings, skills)
    assert manager.store.session("old")["role_id"] == "general"
    assert manager.store.session("old")["team_id"] is None
    assert manager.store.sessions()[0]["role_id"] == "general"


def test_explicit_project_membership_and_direct_pm_to_coding(settings, skills):
    class Answer:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            return {"role": "assistant", "content": "Child answered in its own chat."}

    manager = manager_for(settings, skills, Answer)
    team = manager.teams.create("Counter", ["general", "product-manager", "coding"])
    other = manager.teams.create("Second team", ["coding"])
    group = members(team)
    pm, coder = group["product-manager"], group["coding"]
    with pytest.raises(HarnessError):
        manager.teams.read_chat(team["id"], members(other)["coding"])
    with pytest.raises(HarnessError):
        manager.teams.dispatch(team["id"], pm, members(other)["coding"], "Outside team")
    with pytest.raises(HarnessError):
        manager.teams.dispatch(team["id"], coder, pm, "Reverse delegation")

    async def scenario():
        task = manager.teams.dispatch(team["id"], pm, coder, "Discuss implementation")
        await manager.tasks[task["run_id"]]
        board = manager.teams.board(team["id"])
        assert board["tasks"][0]["status"] == "completed"
        assert board["tasks"][0]["result"] == "Child answered in its own chat."
        assert any(row["to_session"] == pm for row in board["messages"])
        assert manager.store.session(coder)["messages"][-1]["content"] == board["tasks"][0]["result"]
        assert manager.store.session(pm)["messages"] == []

    asyncio.run(scenario())
    settings.execution.workspace_root = "another-workspace"
    assert manager.teams.list() == []
    with pytest.raises(HarnessError):
        manager.teams.board(team["id"])
    with pytest.raises(HarnessError):
        manager.start(coder, "Run in the wrong project")


def test_parallel_chats_have_separate_approvals_cancellation_and_grants(settings, skills):
    class Execute:
        def __init__(self, config):
            self.called = False

        async def complete(self, messages, schemas, emit, tools=True):
            if self.called:
                return {"role": "assistant", "content": "Finished."}
            self.called = True
            return tool("run_python_script", path="ok.py")

    (settings.workspace / "ok.py").write_text("print('ok')", encoding="utf-8")
    manager = manager_for(settings, skills, Execute)
    first, second = (manager.create_session(name, role_id="coding")["id"] for name in ("One", "Two"))

    async def scenario():
        a, b = manager.start(first, "Check it"), manager.start(second, "Check it too")
        assert manager.busy()
        with pytest.raises(HarnessError, match="already"):
            manager.start(first, "Overlap")
        aa, bb = await asyncio.gather(wait_approval(manager, a), wait_approval(manager, b))
        with pytest.raises(HarnessError):
            manager.decide(a, bb, True, True)
        await manager.cancel(a)
        assert manager.store.run(a)["status"] == "cancelled"
        assert manager.store.run(b)["status"] == "awaiting_approval"
        manager.decide(b, bb, True, True)
        await manager.tasks[b]
        assert manager.store.run(b)["status"] == "completed"
        assert not manager.store.execution_allowed(first)
        assert manager.store.execution_allowed(second)

    asyncio.run(scenario())


def test_team_api_keeps_member_history_and_controls_in_the_selected_project(settings):
    second = settings.root / "another-project"
    second.mkdir()
    with client_for(settings.root) as client:
        team = client.post("/api/teams", json={"name": "Delivery", "role_ids": ["coding"]}).json()
        separate = client.post("/api/teams", json={"name": "Separate", "role_ids": ["coding"]}).json()
        pm = client.post(f"/api/teams/{team['id']}/members", json={"role_id": "product-manager"}).json()
        assert pm["role_id"] == "product-manager"
        store = client.app.state.manager.store
        workspace = str(settings.workspace)
        older_member = members(team)["coding"]
        project = store.create_project(workspace, "Planning")
        store.move_session(older_member, workspace, project["id"])
        with store.connect() as db:
            db.executemany("INSERT INTO sessions(id,title,created,messages,workspace,role_id) VALUES (?,?,?, '[]', ?, 'general')",
                           ((f"recent-{n}", "Conversation", 9000000000 + n, workspace) for n in range(201)))
        assert older_member not in {item["id"] for item in client.get("/api/sessions").json()}
        roster = next(item for item in client.get("/api/teams?roster=true").json() if item["id"] == team["id"])
        assert next(item for item in roster["members"] if item["id"] == older_member)["project_id"] == project["id"]
        assert client.delete(f"/api/sessions/{older_member}").status_code == 200
        roster = next(item for item in client.get("/api/teams?roster=true").json() if item["id"] == team["id"])
        assert older_member not in {item["id"] for item in roster["members"]}
        assert older_member in {item["id"] for item in client.get(f"/api/teams/{team['id']}").json()["members"]}
        outsider = members(separate)["coding"]
        url = f"/api/teams/{team['id']}"
        assert client.get(f"{url}/members/{outsider}/chat").json()["error"]["code"] == "team_membership"
        assert client.post(f"{url}/messages", json={"from_session": pm["id"], "to_session": outsider,
                                                   "content": "Wrong recipient"}).json()["error"]["code"] == "team_membership"
        assert client.post("/api/workspace/open", json={"path": str(second)}).status_code == 200
        assert client.get("/api/teams").json() == []
        assert client.get("/api/teams?roster=true").json() == []
        assert pm["id"] not in [s["id"] for s in client.get("/api/sessions").json()]
        assert client.get(f"/api/sessions/{pm['id']}").json()["error"]["code"] == "team_workspace"
        assert client.get(f"/api/sessions/{pm['id']}/hub").json()["error"]["code"] == "team_workspace"
        assert client.delete(f"/api/sessions/{pm['id']}").json()["error"]["code"] == "team_workspace"
        assert client.get(url).json()["error"]["code"] == "team_workspace"
        assert client.post("/api/workspace/open", json={"path": str(settings.workspace)}).status_code == 200
        assert {g["id"] for g in client.get("/api/teams").json()} == {team["id"], separate["id"]}


def test_workspace_activity_counts_all_tasks_and_only_linked_coordinators(settings):
    with client_for(settings.root) as client:
        manager = client.app.state.manager
        teams, store = manager.teams, manager.store
        project = str(manager.settings.workspace)
        manager.profiles.save("---\nname: feature-engineer\ndescription: Check features\ntools: [Read]\n---\nRead the feature.")
        board = teams.create("Feature team", ["coding"], {"coding": "feature-engineer"})
        team_id, group = board["id"], members(board)
        other = teams.create("Idle team", [])
        # More records than a board page. A failed task must never count as completed.
        with store.connect() as db:
            for index in range(101):
                key = f"archive-{index}"
                db.execute("INSERT INTO runs(id,session_id,model_id,status,created) VALUES (?,?,?,?,?)",
                           (key, group["coding"], "demo", "failed" if index == 0 else "completed", index))
                db.execute("INSERT INTO team_tasks(id,team_id,from_session,to_session,run_id,prompt) VALUES (?,?,?,?,?,?)",
                           (key, team_id, group["general"], group["coding"], key, "Private assignment"))
        lead = store.begin_run(group["general"], "demo", [], teams.assignment(team_id, group["general"], "Direct task"))
        worker = store.begin_run(group["coding"], "demo", [], teams.assignment(team_id, group["general"], "Child", lead))
        store.status(worker, "awaiting_approval")
        teams.submit_plan(team_id, group["general"], "Plan", "Scope", "Acceptance", needs_user=True)

        origin = manager.create_session("Standalone coordinator")["id"]
        private = teams.private_team(origin, create=True)
        parent = store.begin_run(origin, "demo", [{"role": "user", "content": "Private transcript"}])
        child = teams.add_member(private, "coding")["id"]
        private_lead = teams.role_session(private, "general")
        private_child = store.begin_run(child, "demo", [], teams.assignment(private, private_lead, "Private assignment", parent))
        unrelated = store.begin_run(manager.create_session()["id"], "demo", [])

        def snapshot():
            response = client.get("/api/teams/activity", params={"workspace": project})
            assert response.status_code == 200, response.text
            assert "Private assignment" not in response.text and "Private transcript" not in response.text
            assert unrelated not in response.text
            return {team["id"]: team for team in response.json()["teams"]}

        activity = snapshot()
        assert activity[other["id"]]["counts"] == {} and activity[other["id"]]["active"] == []
        assert activity[team_id]["counts"] == {"completed": 100, "failed": 1, "running": 1, "awaiting_approval": 1}
        assert activity[team_id]["plan_status"] == "awaiting_user"
        actors = {r["run_id"]: r for r in activity[team_id]["active"]}
        assert set(actors) == {lead, worker}
        assert actors[lead]["session_id"] == group["general"] and actors[worker]["parent_run_id"] == lead
        assert actors[worker]["profile_id"] == "feature-engineer" and actors[worker]["status"] == "awaiting_approval"
        assert {r["run_id"] for r in activity[private]["active"]} == {parent, private_child}
        assert activity[private]["counts"] == {"running": 1}
        store.status(private_child, "completed")
        assert [r["run_id"] for r in snapshot()[private]["active"]] == [parent]
        store.status(parent, "completed")
        store.begin_run(origin, "demo", [])
        assert snapshot()[private]["active"] == []  # An unrelated later turn in the same chat.
        manager.settings.execution.workspace_root = str(settings.root / "other-project")
        assert client.get("/api/teams/activity").json()["teams"] == []
        assert client.get("/api/teams/activity", params={"workspace": project}).status_code >= 400


def test_same_named_custom_agent_in_another_project_cannot_open_or_resume_standalone_chat(settings, skills):
    manager = manager_for(settings, skills)
    first, second = settings.workspace, settings.root / "second"
    for folder in (first, second):
        profiles = folder / ".claude" / "agents"
        profiles.mkdir(parents=True)
        (profiles / "specialist.md").write_text(
            f"---\nname: specialist\ndescription: Inspect this project\ntools: Read\n---\nOwner {folder.name}.",
            encoding="utf-8")
    custom = manager.create_session("Private review", role_id="specialist")
    builtin = manager.create_session(role_id="coding")
    assert custom["role_workspace"] == str(first) and builtin["role_workspace"] is None
    settings.execution.workspace_root = str(second)
    assert manager.profiles.get("specialist")["id"] == "specialist"
    assert manager.sessions() == []
    with pytest.raises(HarnessError, match="original workspace"):
        manager.session(builtin["id"])
    with pytest.raises(HarnessError, match="project that owns"):
        manager.session(custom["id"])
    with pytest.raises(HarnessError, match="project that owns"):
        manager.start(custom["id"], "Use another project's profile")
    settings.execution.workspace_root = str(first)
    assert manager.session(custom["id"])["id"] == custom["id"]


def test_team_creation_api_binds_an_included_slot_and_keeps_protected_roles(settings):
    with client_for(settings.root) as client:
        manager = client.app.state.manager
        manager.profiles.save("---\nname: project-specialist\ndescription: Follow project conventions\ntools: [Read]\n---\nInspect the code.")
        bindings = {"coding": "project-specialist"}
        payload = {"name": "Assigned roles", "role_ids": ["coding"], "role_profiles": bindings}
        team = client.post("/api/teams", json=payload).json()
        assert team["role_profiles"] == bindings
        coder = next(member for member in team["members"] if member["role_id"] == "coding")
        assert coder["profile_id"] == "project-specialist"
        assert client.get(f"/api/sessions/{coder['id']}").json()["profile_id"] == "project-specialist"
        assert next(s for s in client.get("/api/sessions").json() if s["id"] == coder["id"])["profile_id"] == "project-specialist"
        assert client.get(f"/api/teams/{team['id']}").json()["role_profiles"] == bindings
        for invalid in ({"general": "project-specialist"}, {"agent-builder": "project-specialist"},
                        {"planner": "project-specialist"}, {"coding": "general"}, {"coding": "missing"}):
            assert client.post("/api/teams", json={**payload, "role_profiles": invalid}).status_code >= 400
        assert len(client.get("/api/teams").json()) == 1
        (settings.workspace / ".claude" / "agents" / "project-specialist.md").unlink()
        missing = client.post(f"/api/sessions/{coder['id']}/runs", json={"prompt": "Check the code"})
        assert missing.json()["error"]["code"] == "unknown_agent"
        assert manager.store.runs(coder["id"]) == []
