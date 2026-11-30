"""Exercise goal discovery and controls through the public conversation endpoints."""
from agent_harness.tests.test_slash_workflows import demo
from agent_harness.tests.test_workbench import client_for


def test_goal_commands_use_the_session_controller_and_keep_normal_chat_separate(settings):
    calls = []

    class Goals:
        async def handle(self, session_id, text, model_id=None):
            calls.append((session_id, text, model_id))
            return {"goal": None, "run_id": None}

        def get(self, session_id):
            return None

    with client_for(settings.root) as client:
        demo(client)
        session = client.post("/api/sessions", json={}).json()["id"]
        scoped = lambda role: {entry["command"] for entry in client.get("/api/commands", params={"role_id": role}).json()["commands"]}
        assert {"/goal", "/goal --local"} <= scoped("general")
        assert "/goal" not in scoped("reviewer")
        manager = client.app.state.manager
        previous = manager.goals
        manager.goals = Goals()
        try:
            assert client.get(f"/api/sessions/{session}/goal").json() == {"goal": None}
            for command in ("/goal", "  /GOAL pause", "/goal --local Verify the profile"):
                response = client.post(f"/api/sessions/{session}/runs", json={"prompt": command, "model_id": "demo"})
                assert response.json() == {"goal": None, "run_id": None}
            assert [row[1] for row in calls] == ["/goal", "  /GOAL pause", "/goal --local Verify the profile"]
            assert all(row[0] == session and row[2] == "demo" for row in calls)
            assert client.post(f"/api/sessions/{session}/runs", json={"prompt": "/goalkeeper notes"}).json()["run_id"]
            assert len(calls) == 3
        finally:
            manager.goals = previous
