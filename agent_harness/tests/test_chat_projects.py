import sqlite3

from agent_harness.tests.test_workbench import client_for


def test_projects_collect_old_and_new_chats_and_keep_separate_history(settings):
    settings.state_dir.mkdir()
    with sqlite3.connect(settings.state_dir / "runs.sqlite3") as db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, created REAL, messages TEXT)")
        db.execute("""INSERT INTO sessions VALUES ('old', 'Older chat', 1, '[{"role":"user","content":"Old notes"}]')""")
    with client_for(settings.root) as client:
        assert client.get("/api/projects").json() == []
        stale = client.post("/api/sessions", json={"role_id": "request-writer", "workspace": "previous folder"})
        assert stale.status_code == 409
        legacy = client.get("/api/sessions", params={"project_id": ""}).json()
        assert [(s["id"], s["project_id"]) for s in legacy] == [("old", None)]
        project = client.post("/api/projects", json={"name": "  First project  "}).json()
        assert project["name"] == "First project"
        other = client.post("/api/projects", json={"name": "Second project"}).json()["id"]
        project_id = project["id"]
        move = "/api/sessions/old/project"
        assert client.post(move, json={"project_id": project_id}).status_code == 200
        new = client.post("/api/sessions", json={"title": "New chat", "project_id": project_id}).json()["id"]
        store = client.app.state.store
        run = store.begin_run(new, "demo", [{"role": "user", "content": "Separate notes"}])
        store.event(run, "assistant", {"content": "Separate reply"})
        assert {s["id"] for s in client.get("/api/sessions", params={"project_id": project_id}).json()} == {"old", new}
        assert client.get("/api/sessions", params={"project_id": other}).json() == []
        assert client.get("/api/sessions", params={"project_id": ""}).json() == []
        assert client.get("/api/sessions/old").json()["messages"] == [{"role": "user", "content": "Old notes"}]
        assert client.get("/api/sessions/old").json()["runs"] == []
        assert client.post(f"/api/sessions/{new}/project", json={"project_id": other}).status_code == 200
        assert client.get("/api/runs/" + run).json()["status"] == "running"
        assert client.delete(f"/api/sessions/{new}").status_code == 409
        store.status(run, "completed")

    with client_for(settings.root) as client:
        assert {p["id"] for p in client.get("/api/projects").json()} == {project_id, other}
        assert [s["id"] for s in client.get("/api/sessions", params={"project_id": project_id}).json()] == ["old"]
        new_chat = client.get("/api/sessions/" + new).json()
        assert new_chat["project_id"] == other
        assert new_chat["messages"] == [{"role": "user", "content": "Separate notes"}]
        assert [r["id"] for r in new_chat["runs"]] == [run]
        assert client.post(move, json={"project_id": None}).status_code == 200
        assert [s["id"] for s in client.get("/api/sessions", params={"project_id": ""}).json()] == ["old"]
        assert client.delete("/api/sessions/" + new).status_code == 200
        assert client.get("/api/sessions", params={"project_id": other}).json() == []
        assert client.get("/api/sessions/old").json()["messages"][0]["content"] == "Old notes"


def test_project_membership_and_direct_access_respect_the_workspace(settings):
    second = settings.root / "other-workspace"
    second.mkdir()
    with client_for(settings.root) as client:
        for name in ("", "  ", "a" * 101):
            assert client.post("/api/projects", json={"name": name}).status_code >= 400
        project = client.post("/api/projects", json={"name": "Example"}).json()["id"]
        assert client.post("/api/projects", json={"name": " example "}).status_code >= 400
        assert len(client.get("/api/projects").json()) == 1
        first_chat = client.post("/api/sessions", json={"project_id": project}).json()["id"]
        standalone = client.post("/api/sessions", json={}).json()["id"]
        team = client.post("/api/teams", json={"name": "Review", "role_ids": ["coding"]}).json()
        member = team["members"][0]["id"]
        store = client.app.state.store
        run = store.create_run(first_chat, "demo")
        store.status(run, "completed")
        assert client.post("/api/workspace/open", json={"path": str(second)}).status_code == 200
        assert client.get("/api/projects").json() == []
        assert client.get("/api/sessions").json() == []
        assert client.get(f"/api/sessions/{standalone}").status_code == 409
        second_project = client.post("/api/projects", json={"name": "Example"}).json()["id"]
        assert second_project != project
        assert client.get("/api/sessions", params={"project_id": project}).status_code >= 400
        assert client.post("/api/sessions", json={"project_id": project}).status_code >= 400
        assert client.post(f"/api/sessions/{standalone}/project", json={"project_id": project}).status_code >= 400
        assert client.post(f"/api/sessions/{first_chat}/project", json={"project_id": None}).status_code >= 400
        assert client.post(f"/api/sessions/{member}/project", json={"project_id": second_project}).status_code >= 400
        assert client.get(f"/api/sessions/{first_chat}").status_code >= 400
        assert client.get(f"/api/runs/{run}").status_code >= 400
        assert client.delete(f"/api/sessions/{first_chat}").status_code >= 400
        assert client.get("/api/sessions").json() == []
        assert client.post("/api/workspace/open", json={"path": str(settings.workspace)}).status_code == 200
        assert client.get(f"/api/sessions/{standalone}").is_success
        assert client.get(f"/api/sessions/{first_chat}").json()["project_id"] == project
        assert client.post(f"/api/sessions/{member}/project", json={"project_id": project}).status_code == 200
        assert client.delete(f"/api/sessions/{member}").status_code == 200
        assert [s["id"] for s in client.get("/api/sessions", params={"project_id": project}).json()] == [first_chat]
        assert any(m["id"] == member for m in client.get(f"/api/teams/{team['id']}").json()["members"])


def test_project_filter_finds_members_older_than_the_recent_history_limit(settings):
    with client_for(settings.root) as client:
        project = client.post("/api/projects", json={"name": "Archive"}).json()["id"]
        archived = client.post("/api/sessions", json={"title": "Retained", "project_id": project}).json()["id"]
        legacy = client.post("/api/sessions", json={"title": "Résumé notes"}).json()["id"]
        with client.app.state.store.connect() as db:
            db.executemany("INSERT INTO sessions (id,title,created,messages,workspace) VALUES (?, 'Recent', 9000000000, '[]', ?)",
                           [(str(i), str(settings.workspace)) for i in range(200)])
        assert archived not in {s["id"] for s in client.get("/api/sessions").json()}
        assert [s["id"] for s in client.get("/api/sessions", params={"project_id": project}).json()] == [archived]
        found = client.get("/api/sessions", params={"project_id": "", "q": "RÉSUMÉ"}).json()
        assert [s["id"] for s in found] == [legacy]
