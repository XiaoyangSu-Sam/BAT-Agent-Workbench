import asyncio
import json
import time
import pytest
from agent_harness.capabilities import EndpointCapabilities
from agent_harness.store import Store
from agent_harness.runtime.manager import RunManager
from agent_harness.runtime.context import repair_incomplete
from agent_harness.config import ModelConfig
from agent_harness.errors import HarnessError

async def wait_approval(manager, run_id):
    for _ in range(500):
        if run_id in manager.approvals:
            return manager.approvals[run_id][0]
        if manager.tasks[run_id].done():
            raise AssertionError(manager.store.run(run_id))
        await asyncio.sleep(.01)
    raise AssertionError("No approval appeared")

def test_real_demo_and_second_turn(settings, skills):
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills)
    session=store.create_session()
    async def scenario():
        for _ in range(2):
            key=manager.start(session["id"],"demo")
            approval=await wait_approval(manager,key)
            assert not settings.workspace.joinpath("demo_result.json").exists() or _==1
            manager.decide(key,approval,True)
            await asyncio.wait_for(manager.tasks[key],10)
            assert store.run(key)["status"]=="completed",store.run(key)
            assert json.loads(settings.workspace.joinpath("demo_result.json").read_text())["sum"]==15
    asyncio.run(scenario())
    events=store.run(key if False else store.runs(session["id"])[0]["id"])["events"]
    assert any(e["type"]=="tool_result" and e["data"]["name"]=="run_python_script" for e in events)

def test_denial_stops_without_process(settings, skills):
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills)
    async def scenario():
        key=manager.start(store.create_session()["id"],"demo")
        approval=await wait_approval(manager,key)
        manager.decide(key,approval,False)
        await manager.tasks[key]
        assert store.run(key)["status"]=="failed"
        assert store.run(key)["error"]["code"]=="approval_denied"
        assert not settings.workspace.joinpath("demo_result.json").exists()
    asyncio.run(scenario())


def test_steering_expires_approval_and_skips_the_rest_of_a_write_batch(settings, skills):
    class CodingModel:
        def __init__(self, _):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            user = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            if "Only check A" in user:
                completed = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
                assert sum(result["ok"] for result in completed) == 1
                return {"role": "assistant", "content": "A was preserved."}
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": name, "type": "function", "function": {"name": "write_file",
                 "arguments": json.dumps({"path": name + ".txt", "content": name})}}
                for name in ("A", "B", "C") ]}

    async def scenario():
        settings.execution.approval_mode = "all"
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, CodingModel)
        session = manager.create_session(role_id="coding")["id"]
        run_id = manager.start(session, "Write A, B and C.")
        first = await wait_approval(manager, run_id)
        manager.decide(run_id, first, True)
        for _ in range(500):
            pending = manager.approvals.get(run_id)
            if pending is not None and pending.id != first:
                break
            await asyncio.sleep(.01)
        else:
            pytest.fail("The second write did not reach approval.")
        queued = manager.queue_run_message(run_id, "correction-1", "Only check A. Leave B and C alone.", "steer")
        assert queued == manager.queue_run_message(run_id, "correction-1", "Only check A. Leave B and C alone.", "steer")
        with pytest.raises(HarnessError, match="no longer pending"):
            manager.decide(run_id, pending.id, True)
        await asyncio.wait_for(manager.tasks[run_id], 10)
        run = store.run(run_id)
        assert run["status"] == "completed", run["error"]
        assert (settings.workspace / "A.txt").read_text() == "A"
        assert not any((settings.workspace / (name + ".txt")).exists() for name in ("B", "C"))
        assert [(item["call_id"], item["error"]["code"]) for item in store.tool_results(run_id) if not item["ok"]] == [
            ("B", "run_steered"), ("C", "run_steered")]
        assert sum(event["type"] == "run_message_applied" for event in run["events"]) == 1

    asyncio.run(scenario())


def test_steering_to_preview_withdraws_agent_save_tools(settings, skills):
    class Builder:
        def __init__(self, _):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            if messages[-1]["role"] == "tool" and messages[-1]["tool_call_id"] == "retry-create":
                return {"role": "assistant", "content": "Preview available."}
            user = next(msg["content"] for msg in reversed(messages) if msg["role"] == "user")
            names = {entry["function"]["name"] for entry in schemas}
            retry = user.startswith("Preview only")
            assert ("create_agent" in names) is not retry
            assert ("save_agent" in names) is not retry
            assert "preview_agent" in names
            args = {"name": "handover-helper", "description": "Summarize a handover.", "instructions": "Keep the owner."}
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "retry-create" if retry else "create", "type": "function",
                 "function": {"name": "create_agent", "arguments": json.dumps(args)}}]}

    async def scenario():
        settings.execution.approval_mode = "all"
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, Builder)
        session = manager.create_session(role_id="agent-builder")["id"]
        key = manager.start(session, "Create an agent to summarize a handover.")
        await wait_approval(manager, key)
        manager.queue_run_message(key, "preview-correction", "Preview only. Leave the workspace agent unsaved.", "steer")
        await asyncio.wait_for(manager.tasks[key], 10)
        run = store.run(key)
        assert run["status"] == "completed", run["error"]
        assert not (settings.workspace / ".claude/agents/handover-helper.md").exists()
        assert [(entry["call_id"], entry["error"]["code"]) for entry in store.tool_results(key)] == [
            ("create", "run_steered"), ("retry-create", "unknown_tool")]

    asyncio.run(scenario())


def test_local_model_rejection_does_not_report_a_skill_was_dispatched(settings, skills):
    async def scenario():
        model = ModelConfig(endpoint="http://127.0.0.1:9876/v1", model="fixture")
        settings.bind_capabilities(model, EndpointCapabilities(endpoint=model.url(), model=model.model,
                                                               supported_parameters=["temperature"]))
        settings.models = {"fixture": model}
        settings.default_model = "fixture"
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills)
        session = manager.create_session()["id"]
        key = manager.start(session, "Summarize a note.", selected_skill_ids=["local-coding"])
        await asyncio.wait_for(manager.tasks[key], 10)
        run = store.run(key)
        assert run["error"]["code"] == "unsupported_output_parameter"
        assert not any(event["type"] in {"model_request", "skill_model_input"} for event in run["events"])

    asyncio.run(scenario())


def test_steering_rechecks_a_waiting_write_and_runs_a_queued_followup_after_success(settings, skills):
    class QueuedModel:
        def __init__(self, _):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            user = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            if user != "Write B.txt.":
                return {"role": "assistant", "content": "Acknowledged: " + user}
            return {"role": "assistant", "content": None, "tool_calls": [{"id": "write-B", "type": "function",
                    "function": {"name": "write_file", "arguments": '{"path":"B.txt","content":"B"}'}}]}

    async def scenario():
        settings.execution.approval_mode = "trusted"
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, QueuedModel)
        session = manager.create_session(role_id="coding")["id"]
        async with manager.workspace_lock:
            run_id = manager.start(session, "Write B.txt.")
            for _ in range(500):
                if any(event["type"] == "tool_started" for event in store.run(run_id)["events"]):
                    break
                await asyncio.sleep(.01)
            else:
                pytest.fail("The write did not reach the workspace queue.")
            manager.queue_run_message(run_id, "steer", "Leave B alone.", "steer")
            manager.queue_run_message(run_id, "followup", "Now summarize the check.", "after_success")
        await asyncio.wait_for(manager.tasks[run_id], 10)
        assert store.run(run_id)["status"] == "completed"
        followup = store.followup_run(run_id)
        assert followup and followup != run_id
        await asyncio.wait_for(manager.tasks[followup], 10)
        assert store.run(followup)["status"] == "completed"
        assert not (settings.workspace / "B.txt").exists()
        assert [message["content"] for message in store.session(session)["messages"] if message["role"] == "user"] == [
            "Write B.txt.", "Leave B alone.", "Now summarize the check."]

    asyncio.run(scenario())


def test_claimed_file_save_without_a_receipt_is_not_delivered_as_completed(settings, skills):
    class TextOnlyProvider:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            return {"role": "assistant", "content": "I saved meeting-notes.txt in your workspace."}

    async def scenario():
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, TextOnlyProvider)
        session = store.create_session()
        run = manager.start(session["id"], "Create and save meeting-notes.txt with the single line Budget review.")
        await manager.tasks[run]
        result = store.run(run)
        assert result["status"] == "failed"
        assert result["error"]["code"] == "file_save_unconfirmed"
        assert not (settings.workspace / "meeting-notes.txt").exists()
        assert not any("I saved" in (m.get("content") or "") for m in store.session(session["id"])["messages"])

    asyncio.run(scenario())

def test_cancel_approval_and_repair(settings, skills):
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills)
    session=store.create_session()
    async def scenario():
        key=manager.start(session["id"],"demo")
        await wait_approval(manager,key)
        await manager.cancel(key)
        assert store.run(key)["status"]=="cancelled"
        fixed=repair_incomplete(store.session(session["id"])["messages"])
        assert "execution_unknown" in fixed[-1]["content"]
        assert not settings.workspace.joinpath("demo_result.json").exists()
    asyncio.run(scenario())

def test_immediate_cancel(settings, skills):
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills)
    async def scenario():
        key=manager.start(store.create_session()["id"],"demo")
        await manager.cancel(key)
        assert store.run(key)["status"]=="cancelled"
    asyncio.run(scenario())

def test_step_limit(settings, skills):
    settings.execution.max_steps=1
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills)
    async def scenario():
        key=manager.start(store.create_session()["id"],"demo")
        await manager.tasks[key]
        assert store.run(key)["error"]["code"]=="step_limit"
    asyncio.run(scenario())

def test_restart_marks_interrupted(settings):
    path=settings.state_dir/"runs.sqlite3"
    store=Store(path);session=store.create_session();key=store.create_run(session["id"],"model")
    store.status(key,"awaiting_approval")
    reopened=Store(path)
    assert reopened.run(key)["status"]=="awaiting_approval"
    reopened.recover_interrupted()
    assert reopened.run(key)["status"]=="interrupted"

def test_explicit_json_tool_protocol(settings, skills):
    class JsonModel:
        def __init__(self,config):
            self.n=0
        async def complete(self,messages,schemas,emit,tools=True):
            self.n+=1
            if self.n==1:
                content=json.dumps({"action":"tool","name":"write_file",
                                    "arguments":{"path":"json-mode.txt","content":"actual output"}})
            else:
                assert messages[-1]["role"]=="user" and messages[-1]["content"].startswith("TOOL_RESULT")
                content=json.dumps({"action":"final","content":"File created."})
            return {"role":"assistant","content":content}
    settings.models={"json":ModelConfig(endpoint="http://mock/v1",tool_mode="json")}
    settings.default_model="json"
    store=Store(settings.state_dir/"runs.sqlite3")
    manager=RunManager(settings,store,skills,JsonModel)
    async def scenario():
        key=manager.start(store.create_session()["id"],"write a file")
        await manager.tasks[key]
        assert store.run(key)["status"]=="completed",store.run(key)
        assert settings.workspace.joinpath("json-mode.txt").read_text()=="actual output"
    asyncio.run(scenario())
