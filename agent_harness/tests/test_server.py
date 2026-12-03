import json
import time
import pytest
from fastapi.testclient import TestClient
from agent_harness.server import create_app


def test_second_server_cannot_interrupt_an_approval_or_open_the_same_installation(settings):
    app = create_app(settings.root)
    with TestClient(app):
        store = app.state.store
        session = store.create_session()
        run_id = store.create_run(session["id"], "demo")
        store.status(run_id, "awaiting_approval")
        with pytest.raises(RuntimeError, match="already running"):
            with TestClient(create_app(settings.root)):
                pass
        assert store.run(run_id)["status"] == "awaiting_approval"
    with TestClient(create_app(settings.root)) as restarted:
        assert restarted.app.state.store.run(run_id)["status"] == "interrupted"

def test_api_and_real_demo(settings, monkeypatch):
    monkeypatch.setenv("AGENT_HARNESS_MODEL_PROVIDER","fake")
    app=create_app(settings.root)
    with TestClient(app,base_url="http://127.0.0.1") as client:
        assert client.get("/api/config").status_code==403
        client.headers["x-harness-token"]=app.state.token
        assert client.get("/health").json()["status"]=="ok"
        html=client.get("/").text
        from agent_harness import __version__
        assert app.title == "Agent Lab"
        assert "<h1>Agent Lab</h1>" in html
        assert __version__ in html and "__VERSION__" not in html and "__HARNESS_TOKEN__" not in html
        assert client.get("/static/app.js").status_code==200
        assert client.get("/api/config").json()["models"][0]["provider"]=="fake"
        s=client.post("/api/sessions",json={"title":"integration"}).json()["id"]
        key=client.post(f"/api/sessions/{s}/runs",json={"prompt":"demo"}).json()["run_id"]
        for _ in range(400):
            data=client.get("/api/runs/"+key).json()
            if data["status"]=="awaiting_approval":
                event=next(e for e in data["events"] if e["type"]=="approval_required")
                assert not settings.workspace.joinpath("demo_result.json").exists()
                payload={"approval_id":event["data"]["approval_id"],"approved":True}
                assert client.post(f"/api/runs/{key}/approval",json=payload).status_code==200
                assert client.post(f"/api/runs/{key}/approval",json=payload).status_code==409
            if data["status"] in ("completed","failed"):
                break
            time.sleep(.025)
        assert data["status"]=="completed",data
        assert json.loads(settings.workspace.joinpath("demo_result.json").read_text())["sum"]==15
        assert client.post("/api/skills/refresh",json={}).status_code==200

def test_api_host_origin_and_secrets(settings):
    app=create_app(settings.root)
    with TestClient(app,base_url="http://127.0.0.1") as client:
        client.headers["x-harness-token"]=app.state.token
        assert client.get("/api/config",headers={"host":"evil.example"}).status_code==403
        assert client.post("/api/sessions",json={},headers={"origin":"https://evil.example"}).status_code==403
        value={"id":"example","endpoint":"https://model.example/v1","model":"nemotron",
               "auth_mode":"session","session_api_key":"TEST_DO_NOT_PERSIST"}
        response=client.post("/api/models",json=value)
        assert response.status_code==200,response.text
        assert "TEST_DO_NOT_PERSIST" not in response.text
        assert "TEST_DO_NOT_PERSIST" not in settings.root.joinpath("config/environment.yaml").read_text()
        assert client.get("/api/sessions/nonexistent").status_code==404


def test_delete_one_chat_removes_its_history_and_keeps_other_work(settings):
    app = create_app(settings.root)
    store = app.state.store
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["x-harness-token"] = app.state.token
        chat = store.create_session("Trial A")["id"]
        other = store.create_session("Trial B")["id"]
        url = f"/api/sessions/{chat}"
        run = store.begin_run(chat, "demo", [{"role": "user", "content": "Old question"}])
        other_run = store.create_run(other, "demo")
        store.event(run, "tool_result", {"content": "Old output"})
        store.event(other_run, "tool_result", {"content": "Keep this output"})
        witness = settings.workspace / "saved-result.txt"
        witness.write_text("Keep this file", encoding="utf-8")
        with store.connect() as db:
            db.execute("INSERT INTO context_checkpoints VALUES (?,1,'digest','Old summary','local')", (chat,))
            goal = {"action": "start", "id": "old-goal", "session_id": chat, "objective": "Old goal",
                    "scope": "local", "workspace": str(settings.workspace)}
            app.state.manager.goals.bind(db, goal, run, "demo")
            db.execute("INSERT INTO goal_observations VALUES ('old-goal','observation')")
        assert client.delete(url).status_code == 409
        store.status(run, "completed")
        assert client.delete(url).status_code == 409
        app.state.manager.goals.stop(run, "Paused")
        assert client.delete(url, headers={"origin": "https://wrong.example"}).status_code == 403
        assert client.delete(url).status_code == 200
        assert client.delete(url).status_code == 404
        assert client.get(url).status_code == 404
        assert client.get(f"/api/runs/{run}").status_code == 404
        assert [s["id"] for s in client.get("/api/sessions").json()] == [other]
        assert client.get(f"/api/runs/{other_run}").json()["events"][0]["data"]["content"] == "Keep this output"
        assert witness.read_text(encoding="utf-8") == "Keep this file"
        with store.connect() as db:
            assert not db.execute("SELECT 1 FROM events WHERE run_id=?", (run,)).fetchone()
            assert not db.execute("SELECT 1 FROM context_checkpoints WHERE session_id=?", (chat,)).fetchone()
            assert not db.execute("SELECT 1 FROM goals WHERE session_id=?", (chat,)).fetchone()
            assert not db.execute("SELECT 1 FROM goal_runs WHERE run_id=?", (run,)).fetchone()
            assert not db.execute("SELECT 1 FROM goal_observations WHERE goal_id='old-goal'").fetchone()


def test_clear_team_chat_preserves_shared_board_and_reopens_with_empty_history(settings):
    app = create_app(settings.root)
    manager, store = app.state.manager, app.state.store
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["x-harness-token"] = app.state.token
        team = manager.teams.create("Example", ["coding"])
        lead, coder = (member["id"] for member in team["members"])
        chat_url = f"/api/sessions/{coder}"
        parent = store.create_run(lead, "demo")
        handoff = manager.teams.assignment(team["id"], lead, "Shared task", parent)
        run = store.begin_run(coder, "demo", [{"role": "assistant", "content": "Private text"}], handoff)
        store.status(run, "completed")
        store.event(run, "assistant", {"content": "Private event"})
        assert client.delete(chat_url).status_code == 409
        store.status(parent, "completed")
        assert client.delete(chat_url).status_code == 200
        assert coder not in {s["id"] for s in client.get("/api/sessions").json()}
        chat = client.get(chat_url).json()
        assert chat["role_id"] == "coding" and chat["messages"] == [] and chat["runs"] == []
        board = manager.teams.board(team["id"])
        assert board["tasks"][0]["prompt"] == "Shared task"
        assert {m["id"] for m in board["members"]} == {lead, coder}
        assert next(m for m in board["members"] if m["id"] == coder)["latest_run_id"] is None
        assert client.get(f"/api/runs/{run}").json()["events"] == []
        fresh = store.begin_run(coder, "demo", [{"role": "user", "content": "New task"}])
        assert [r["id"] for r in client.get(chat_url).json()["runs"]] == [fresh]
        assert coder in {s["id"] for s in client.get("/api/sessions").json()}
