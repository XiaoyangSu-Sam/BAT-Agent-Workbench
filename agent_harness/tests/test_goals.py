import asyncio
import json
import uuid

import pytest

from agent_harness.config import ModelConfig
from agent_harness.errors import HarnessError
from agent_harness.runtime.manager import RunManager
from agent_harness.store import Store
from agent_harness.tests.test_goal_delivery import configure, release
from agent_harness.tests.test_runtime import wait_approval


def tool(name, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": uuid.uuid4().hex, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def model(reply):
    class Scripted:
        def __init__(self, config):
            self.config = config

        async def complete(self, messages, schemas, emit, tools=True):
            return await reply(messages, {s["function"]["name"] for s in schemas}, self.config)
    return Scripted


def make_manager(settings, skills, reply):
    settings.execution.goal_retry_delay = 0.01
    store = Store(settings.state_dir / "goals.sqlite3")
    return RunManager(settings, store, skills, model(reply))


def test_bounded_rounds_keep_one_run_and_continue_while_files_change(settings, skills):
    settings.execution.max_steps = 1

    async def scenario():
        reached = asyncio.Event()
        folders = []

        async def reply(messages, names, config):
            folders.append(messages[-1]["role"])
            assert "update_goal" in names and "verify_goal_project" in names
            assert "Implement seven files" in messages[0]["content"]
            number = len(folders)
            if number == 8:
                reached.set()
                await asyncio.Event().wait()
            return tool("write_file", path=f"part{number}.txt", content=str(number))

        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        start = await manager.goals.handle(sid, "/goal --local Implement seven files")
        rid = start["run_id"]
        again = await manager.goals.handle(sid, "/goal --local Implement seven files")
        assert again["run_id"] == rid
        assert (await manager.goals.handle(sid, "/goal"))["goal"]["status"] == "active"
        with pytest.raises(HarnessError):
            manager.start(sid, "a conflicting chat turn")
        with pytest.raises(HarnessError):
            await manager.goals.handle(sid, "/goal A different task")
        await asyncio.wait_for(reached.wait(), 45)
        assert len(list(settings.workspace.glob("part*.txt"))) == 7
        assert len(manager.store.runs(sid)) == 1
        goal = manager.goals.get(sid)
        assert (goal["scope"], goal["model_id"], goal["rounds"]) == ("local", "demo", 8)
        transcript = manager.store.session(sid)["messages"]
        assert transcript[0]["content"] == "/goal --local Implement seven files"
        assert len([m for m in transcript if m.get("_goal_continuation")]) == 7
        await manager.cancel(rid)
        assert manager.goals.get(sid)["status"] == "paused"
        assert manager.store.run(rid)["status"] == "cancelled"

    asyncio.run(scenario())


@pytest.mark.parametrize("claim", ["text", "tool", "same_file"])
def test_changed_claims_and_repeated_inspection_cannot_keep_an_unfinished_goal_alive(settings, skills, claim):
    settings.execution.max_steps = 1
    (settings.workspace / "existing.txt").write_text("fixed before the goal")
    calls = []

    async def reply(messages, names, config):
        calls.append(1)
        if claim == "tool":
            return tool("update_goal", status="complete", phase="shipped",
                        reason=f"The feature was delivered and tested {len(calls)}")
        if claim == "same_file":
            return tool("read_file", path="existing.txt")
        return {"role": "assistant", "content": f"All checks and release succeeded ({len(calls)})"}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        run = (await manager.goals.handle(sid, "/goal Deliver a working feature"))["run_id"]
        await asyncio.wait_for(manager.tasks[run], 35)
        goal = manager.goals.get(sid)
        assert goal["scope"] == "delivery"
        assert goal["status"] == "blocked" and goal["reason"]
        assert goal["rounds"] == (4 if claim == "same_file" else 3)
        assert manager.run(run)["status"] == "failed"

    asyncio.run(scenario())


def test_pause_pending_execution_then_resume_preserves_objective_and_binding(settings, skills):
    settings.execution.max_steps = 1
    settings.models["other"] = ModelConfig(provider="fake", model="different")
    (settings.workspace / "count.py").write_text("from pathlib import Path\nPath('ran.txt').write_text('yes')")

    async def reply(messages, names, config):
        return tool("run_python_script", path="count.py")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        start = await manager.goals.handle(sid, "/goal --deploy Make the change")
        rid = start["run_id"]
        pending = await wait_approval(manager, rid)
        paused = await manager.goals.handle(sid, "/goal pause")
        assert paused["goal"]["status"] == "paused" and paused["run_id"] is None
        with pytest.raises(HarnessError):
            manager.decide(rid, pending, True)
        assert not (settings.workspace / "ran.txt").exists()
        settings.execution.workspace_root = "other-folder"
        with pytest.raises(HarnessError, match="workspace|project"):
            await manager.goals.handle(sid, "/goal resume")
        settings.execution.workspace_root = "workspace"
        resumed = await manager.goals.handle(sid, "/goal resume", model_id="other")
        assert resumed["goal"]["id"] == start["goal"]["id"]
        assert resumed["goal"]["model_id"] == "demo"
        assert resumed["run_id"] != rid
        pending = await wait_approval(manager, resumed["run_id"])
        manager.decide(resumed["run_id"], pending, False)
        await manager.tasks[resumed["run_id"]]
        assert manager.goals.get(sid)["status"] == "paused"
        assert manager.run(resumed["run_id"])["error"]["code"] == "approval_denied"
        assert not (settings.workspace / "ran.txt").exists()
        cleared = await manager.goals.handle(sid, "/goal clear")
        assert cleared == {"goal": None, "run_id": None}
        assert manager.goals.get(sid) is None

    asyncio.run(scenario())


def test_goal_tools_are_scoped_and_unsupported_starts_leave_the_session_intact(settings, skills):
    seen = []

    async def reply(messages, names, config):
        seen.append(names)
        return {"role": "assistant", "content": "Hello"}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        disabled = manager.create_session(role_id="reviewer")["id"]
        with pytest.raises(HarnessError):
            await manager.goals.handle(disabled, "/goal --local review it")
        settings.models["chat"] = ModelConfig(provider="fake", tool_mode="disabled")
        with pytest.raises(HarnessError):
            await manager.goals.handle(sid, "/goal --local work", model_id="chat")
        assert manager.goals.get(sid) is None and manager.store.runs(sid) == []
        run = manager.start(sid, "Hello")
        await manager.tasks[run]
        assert "update_goal" not in seen[0] and "verify_goal_project" not in seen[0]
        assert [m["role"] for m in manager.store.session(sid)["messages"]] == ["user", "assistant"]

    asyncio.run(scenario())


def test_pipeline_receipt_needs_an_explicit_objective_acceptance_audit(settings, skills):
    settings.execution.max_steps = 1
    settings.execution.approval_mode = "trusted"
    (settings.workspace / "regression_test.py").write_text(
        "import unittest\nclass Behavior(unittest.TestCase):\n"
        "    def test_requested_result(self):\n        self.assertEqual(40 + 2, 42)\n")
    (settings.root / "config").mkdir()
    (settings.root / "config/delivery.yaml").write_text(
        "projects:\n  workspace:\n    verify: ['{python}', '-m', 'unittest', 'regression_test']\n")
    actions = [
        tool("verify_goal_project"),
        {"role": "assistant", "content": "The generic pipeline passed."},
        tool("update_goal", status="complete", reason="The requested result is 42 and the regression test passed."),
    ]

    async def reply(messages, names, config):
        return actions.pop(0)

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = (await manager.goals.handle(sid, "/goal --local Check the requested result is 42"))["run_id"]
        await asyncio.wait_for(manager.tasks[rid], 20)
        state = manager.goals.get(sid)
        assert (state["status"], state["rounds"]) == ("complete", 3), manager.store.run(rid)
        assert "42" in state["reason"]
        assert manager.store.run(rid)["status"] == "completed"

    asyncio.run(scenario())


def test_controls_with_legacy_workspace_appendix_and_global_goal_exclusion(settings, skills):
    async def reply(messages, names, config):
        await asyncio.Event().wait()

    async def scenario():
        manager = make_manager(settings, skills, reply)
        first, second = [manager.create_session()["id"] for _ in range(2)]
        rid = (await manager.goals.handle(first, "/goal Deliver the feature"))["run_id"]
        with pytest.raises(HarnessError):
            await manager.goals.handle(second, "/goal Deliver another feature")
        got = await manager.goals.handle(first, "/goal pause\n\n[Workspace context]\nexample.py")
        assert got["goal"]["status"] == "paused"
        assert manager.store.run(rid)["status"] == "cancelled"
        assert not manager.goals.get(second)
        new = await manager.goals.handle(second, "/goal --local Use the [Workspace context] heading in help")
        assert "[Workspace context]" in new["goal"]["objective"]
        await manager.cancel(new["run_id"])

    asyncio.run(scenario())


def test_restart_resumes_a_safe_checkpoint_with_same_run_id_without_repeating_an_edit(settings, skills):
    settings.execution.max_steps = 1

    async def scenario():
        waiting = asyncio.Event()

        async def first_reply(messages, names, config):
            if (settings.workspace / "done.txt").exists():
                waiting.set()
                await asyncio.Event().wait()
            return tool("write_file", path="done.txt", content="saved")

        manager = make_manager(settings, skills, first_reply)
        sid = manager.create_session()["id"]
        rid = (await manager.goals.handle(sid, "/goal --local Continue safely"))["run_id"]
        await asyncio.wait_for(waiting.wait(), 15)
        await manager.close()
        assert manager.store.run(rid)["status"] == "interrupted"

        async def resumed_reply(messages, names, config):
            return {"role": "assistant", "content": "No additional changes."}

        reopened = make_manager(settings, skills, resumed_reply)
        await reopened.goals.recover()
        await reopened.goals.recover()
        await asyncio.wait_for(reopened.tasks[rid], 15)
        assert reopened.goals.get(sid)["status"] == "blocked"
        assert [r["id"] for r in reopened.store.runs(sid)] == [rid]
        writes = [r for r in reopened.store.tool_results(rid) if r["name"] == "write_file"]
        assert len(writes) == 1

    asyncio.run(scenario())


def test_restart_pauses_unknown_real_process_effect_and_never_replays_it(settings, skills):
    settings.execution.approval_mode = "trusted"
    script = ("from pathlib import Path\nimport time\np = Path('submissions')\n"
              "with p.open('a') as stream: stream.write('submitted\\n')\ntime.sleep(60)\n")
    (settings.workspace / "submit.py").write_text(script)

    async def reply(messages, names, config):
        return tool("run_python_script", path="submit.py")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = (await manager.goals.handle(sid, "/goal Complete the run"))["run_id"]
        record = settings.workspace / "submissions"
        for _ in range(500):
            if record.exists():
                break
            await asyncio.sleep(.02)
        assert record.exists(), manager.run(rid)
        await manager.close()
        reopened = make_manager(settings, skills, reply)
        await reopened.goals.recover()
        assert reopened.tasks == {}
        assert reopened.goals.get(sid)["status"] == "paused"
        assert record.read_text().splitlines() == ["submitted"]

    asyncio.run(scenario())


def test_stopping_a_delegated_goal_approval_disarms_the_entire_goal(settings, skills):
    settings.execution.approval_mode = "trusted"
    calls = []

    async def reply(messages, names, config):
        if "delegate_task" in names:
            calls.append("parent")
            return tool("delegate_task", role_id="coding", prompt="Write child.txt")
        return tool("write_file", path="child.txt", content="child change")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session(approval_mode="all")["id"]
        rid = (await manager.goals.handle(sid, "/goal Implement the feature"))["run_id"]
        decision = await wait_approval(manager, rid)
        manager.decide(rid, decision, True)
        for _ in range(500):
            others = [k for k in manager.approvals if k != rid]
            if others:
                break
            await asyncio.sleep(.01)
        assert others, manager.run(rid)
        await manager.cancel(others[0])
        assert manager.goals.get(sid)["status"] == "paused"
        assert manager.run(rid)["status"] == "cancelled"
        assert not (settings.workspace / "child.txt").exists()
        assert calls == ["parent"]

    asyncio.run(scenario())


@pytest.mark.parametrize("session_policy", ["all", None])
def test_strict_goal_requires_each_fixed_stage_even_with_a_preauthorized_target_and_old_grant(
        settings, skills, release, session_policy):
    configure(settings, release, unattended=True)
    settings.execution.max_steps = 1
    settings.execution.approval_mode = "all"
    stages = ["verify_goal_project", "deploy_goal_project", "check_goal_health"]
    actions = [*[tool(stage) for stage in stages], tool("update_goal", status="complete",
               reason="The fixture feature passed its check and the target served the verified revision.")]

    async def reply(messages, names, config):
        return actions.pop(0)

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session(approval_mode=session_policy)["id"]
        manager.store.set_execution_approval(sid, True)
        rid = (await manager.goals.handle(sid, "/goal Release the fixture feature"))["run_id"]
        for stage in stages:
            approval_id = await wait_approval(manager, rid)
            event = next(e["data"] for e in reversed(manager.run(rid)["events"]) if e["type"] == "approval_required")
            assert event["name"] == stage and event["delivery_target"] == "Example staging"
            assert len(event["delivery_revision"]) == 64 and event["delivery_stage"]
            assert "argv" not in event and not event["can_allow_all"]
            if stage == "deploy_goal_project":
                assert not (release[1] / "live").exists()
            with pytest.raises(HarnessError) as err:
                manager.decide(rid, approval_id, True, True)
            assert err.value.code == "invalid_approval_scope"
            manager.decide(rid, approval_id, True)
            while manager.approvals.get(rid, (None,))[0] == approval_id:
                await asyncio.sleep(.005)
        await asyncio.wait_for(manager.tasks[rid], 20)
        assert manager.goals.get(sid)["status"] == "complete", manager.run(rid)
        assert len((release[1] / "submissions").read_text().splitlines()) == 1

    asyncio.run(scenario())


def test_reused_provider_call_id_cannot_repeat_a_process_after_round_rollover(settings, skills):
    settings.execution.max_steps = 1
    settings.execution.approval_mode = "trusted"
    (settings.workspace / "append.py").write_text("with open('effects', 'a') as output: output.write('x')")

    async def reply(messages, names, config):
        result = tool("run_python_script", path="append.py")
        result["tool_calls"][0]["id"] = "same-provider-call"
        return result

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = (await manager.goals.handle(sid, "/goal --local Perform the operation once"))["run_id"]
        await asyncio.wait_for(manager.tasks[rid], 15)
        assert (settings.workspace / "effects").read_text() == "x"
        assert manager.run(rid)["error"]["code"] == "duplicate_tool_call"
        assert manager.goals.get(sid)["status"] == "paused"
        restarted = make_manager(settings, skills, reply)
        resumed = (await restarted.goals.handle(sid, "/goal resume"))["run_id"]
        await asyncio.wait_for(restarted.tasks[resumed], 15)
        assert restarted.run(resumed)["error"]["code"] == "duplicate_tool_call"
        assert (settings.workspace / "effects").read_text() == "x"

    asyncio.run(scenario())


def test_delivery_command_preview_is_redacted_scoped_and_ephemeral(settings, skills, release):
    key = "example-private-fixture-value"
    driver, target = release
    configure(settings, release, verify=["{python}", "-I", str(driver), "verify", str(target), key])
    settings.models["demo"] = ModelConfig(endpoint="http://127.0.0.1/v1", api_key=key)

    async def reply(messages, names, config):
        return tool("verify_goal_project")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = (await manager.goals.handle(sid, "/goal --local Verify the project"))["run_id"]
        pending_id = await wait_approval(manager, rid)
        preview = manager.run(rid)["pending_delivery_approval"]
        assert preview["approval_id"] == pending_id and preview["cwd"] == str(settings.workspace)
        assert preview["argv"][-1] == "[REDACTED]" and str(driver) in preview["argv"]
        persisted = json.dumps(manager.store.run(rid))
        assert driver.name not in persisted and key not in persisted
        manager.decide(rid, pending_id, False)
        assert "pending_delivery_approval" not in manager.run(rid)
        await manager.tasks[rid]
        assert "pending_delivery_approval" not in manager.run(rid)

    asyncio.run(scenario())
