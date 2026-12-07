import asyncio
import json
import threading
import time

from agent_harness.tests.test_workbench import client_for


def wait_status(client, run_id, expected):
    for _ in range(200):
        run = client.get("/api/runs/" + run_id).json()
        if run["status"] not in ("running", "awaiting_approval"):
            assert run["status"] == expected, run.get("error")
            return run
        time.sleep(.02)
    raise AssertionError(f"Run {run_id} did not reach {expected}")


def setup_model(root):
    config = root / "config"
    config.mkdir(exist_ok=True)
    (config / "model.yaml").write_text("provider: fake\nmodel: demo\ntool_mode: native\n", encoding="utf-8")


def test_session_context_question_restart_and_answer(settings):
    setup_model(settings.root)
    objective = "Prepare the variance summary for the reporting period."
    question = "Which reporting month should I use?"
    note = "Use amounts in CAD."
    answer = "Use April, following the revised close calendar."

    class Model:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            assert any(m.get("content") == note for m in messages)
            assert any(m.get("content") == objective for m in messages)
            if any(answer in (m.get("content") or "") for m in messages):
                return {"role": "assistant", "content": "April variance summary in CAD."}
            assert any(s["function"]["name"] == "ask_user" for s in schemas)
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "ask-month", "type": "function", "function": {
                    "name": "ask_user", "arguments": json.dumps({"question": question})}}]}

    with client_for(settings.root, Model) as client:
        sid = client.post("/api/sessions", json={}).json()["id"]
        session = "/api/sessions/" + sid
        note_body = {"message_id": "currency", "content": note}
        for _ in range(2):
            response = client.post(session + "/input", json=note_body)
            assert response.is_success, response.text
        view = client.get(session).json()
        assert view["runs"] == [] and [m["content"] for m in view["messages"]] == [note]
        run = client.post(session + "/runs", json={"prompt": objective}).json()["run_id"]
        wait_status(client, run, "needs_input")
        # Recreate a shutdown between saving the question and the manager setting needs_input.
        client.app.state.store.status(run, "running")

    with client_for(settings.root, Model) as client:
        pending = client.get(session).json()["pending_input"]
        assert client.get("/api/runs/" + run).json()["status"] == "needs_input"
        assert (pending["run_id"], pending["question"], pending["objective"]) == (run, question, objective)
        body = {"run_id": run, "message_id": "calendar", "content": answer}
        other = client.post("/api/sessions", json={}).json()["id"]
        assert not client.post(f"/api/sessions/{other}/input", json=body).is_success
        res = client.post(session + "/input", json=body)
        assert res.is_success, res.text
        resumed = res.json()["run_id"]
        assert resumed != run
        wait_status(client, resumed, "completed")
        assert client.post(session + "/input", json=body).json()["run_id"] == resumed
        assert not client.post(session + "/input", json={**body, "message_id": "late"}).is_success
        assert not client.post(session + "/input", json={**body, "content": "June"}).is_success
        view = client.get(session).json()
        assert view["pending_input"] is None
        assert len(view["runs"]) == 2
        assert view["messages"][-1]["content"] == "April variance summary in CAD."
        assert sum(m.get("content") == answer for m in view["messages"]) == 1


def test_session_input_reaches_running_model_once(settings):
    setup_model(settings.root)
    entered, release = threading.Event(), threading.Event()

    class Model:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            entered.set()
            assert await asyncio.to_thread(release.wait, 5)
            return {"role": "assistant", "content": "Updated draft" if messages[-1]["content"] == "Use totals." else "Obsolete draft"}

    with client_for(settings.root, Model) as client:
        sid = client.post("/api/sessions", json={}).json()["id"]
        session = "/api/sessions/" + sid
        run = client.post(session + "/runs", json={"prompt": "Draft a summary."}).json()["run_id"]
        body = {"run_id": run, "message_id": "totals", "content": "Use totals."}
        try:
            assert entered.wait(5)
            assert not client.post(session + "/input", json={"message_id": "late-note", "content": "Ignore."}).is_success
            assert client.post(session + "/input", json=body).is_success
        finally:
            release.set()
        completed = wait_status(client, run, "completed")
        assert [event["data"]["delivery"] for event in completed["events"]
                if event["type"] in {"run_message_queued", "run_message_applied"}] == ["supplement", "supplement"]
        assert client.post(session + "/input", json=body).is_success
        history = client.get(session).json()["messages"]
        assert sum(m.get("content") == "Use totals." for m in history) == 1
        assert history[-1]["content"] == "Updated draft"
