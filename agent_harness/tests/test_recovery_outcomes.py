"""Unfinished turns leave their message visible without dispatching after-success work."""
import asyncio
import threading
import time

import pytest

from agent_harness.errors import HarnessError
from agent_harness.runtime.manager import RunManager
from agent_harness.store import Store
from .test_workbench import client_for


@pytest.mark.parametrize(("prompt", "browser_available"), [
    ("/skill local-coding check the application", True),
    ("/plan check the application", False),
])
def test_skill_can_use_the_roles_browser_while_planning_stays_scoped(settings, skills, prompt, browser_available):
    advertised = set()

    class Model:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            advertised.update(schema["function"]["name"] for schema in schemas)
            return {"role": "assistant", "content": "Ready."}

    async def scenario():
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, Model)
        session = manager.create_session()["id"]
        run = manager.start(session, prompt)
        await manager.tasks[run]
        assert store.run(run)["status"] == "completed"
        assert ("browser_use_open" in advertised) is browser_available
        assert "computer_open" not in advertised

    asyncio.run(scenario())


@pytest.mark.parametrize(("code", "status", "message"), [
    ("task_input_required", "needs_input", "Which approved interpreter should I use?"),
    ("task_blocked", "blocked", "The requested page could not be reached from the available environment."),
])
def test_unfinished_task_holds_followups_and_accepts_a_reply(settings, monkeypatch, code, status, message):
    started, proceed = threading.Event(), threading.Event()

    async def controlled_turn(run_id, session_id, messages, config, tools, skills, execution, store, emit, *args, **kwargs):
        if started.is_set():
            assert any(item.get("content") == message for item in messages)
            return
        started.set()
        assert await asyncio.to_thread(proceed.wait, 10)
        messages.append({"role": "assistant", "content": message})
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": message})
        raise HarnessError(code, message, "task")

    monkeypatch.setattr("agent_harness.runtime.manager.run_turn", controlled_turn)
    config = settings.root / "config"
    config.mkdir()
    (config / "model.yaml").write_text("provider: fake\nmodel: fixture\n", encoding="utf-8")
    with client_for(settings.root) as client:
        session = client.post("/api/sessions", json={"title": "Recovery"}).json()["id"]
        start_path = f"/api/sessions/{session}/runs"
        run_id = client.post(start_path, json={"prompt": "Read the requested page."}).json()["run_id"]
        path = "/api/runs/" + run_id
        try:
            assert started.wait(5)
            queued = client.post(path + "/messages", json={
                "message_id": "after-page-read", "delivery": "after_success", "content": "Summarize next.",
            })
            assert queued.is_success, queued.text
        finally:
            proceed.set()
        for _ in range(120):
            run = client.get(path).json()
            if run["status"] != "running":
                break
            time.sleep(.025)
        assert run["status"] == status
        assert [e["data"]["content"] for e in run["events"] if e["type"] == "assistant"] == [message]
        assert not run["followup_run_id"]
        assert [m["content"] for m in run["queued_messages"]] == ["Summarize next."]
        assert client.post(start_path, json={"prompt": "I have corrected the setting. Continue."}).is_success
