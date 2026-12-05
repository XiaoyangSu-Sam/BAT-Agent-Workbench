import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from agent_harness.errors import HarnessError
from agent_harness.store import Store
from agent_harness.runtime.processes import ProcessTools
from agent_harness.team_revision import passed_tests
from agent_harness.tests.test_agent_teams import manager_for, members, tool
from agent_harness.tests.test_runtime import wait_approval

RUN_TIMEOUT = 60


def answer(text):
    return {"role": "assistant", "content": text}


def scripted(scripts, calls, observe=None):
    class Model:
        def __init__(self, config):
            self.index = 0
            self.config = config

        async def complete(self, messages, schemas, emit, tools=True):
            prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user").splitlines()[-1]
            calls.append(prompt)
            if observe:
                observe(prompt, self.config.model, messages[0]["content"], {s["function"]["name"] for s in schemas})
            script = scripts[prompt]
            reply = script[self.index]
            self.index += 1
            previous = json.loads(messages[-1]["content"]) if messages[-1]["role"] == "tool" else {}
            return reply(previous) if callable(reply) else reply

    return Model


def test_nested_handoff_and_aggregate_step_limit(settings, skills):
    calls = []
    scripts = {"Coordinate": [tool("delegate_task", role_id="product-manager", prompt="Plan it"), answer("Collected")],
               "Plan it": [tool("delegate_task", role_id="coding", prompt="Code it"), answer("Coding delivered")],
               "Code it": [tool("write_file", path="nested.txt", content="delivered"), answer("Wrote nested.txt")]}
    manager = manager_for(settings, skills, scripted(scripts, calls))
    settings.models["selected"] = settings.models["demo"].model_copy(update={"model": "selected-connection"})
    team = manager.teams.create("Nested", ["coding", "product-manager"])
    group = members(team)

    async def scenario():
        root = manager.start(group["general"], "Coordinate", "selected")
        await asyncio.wait_for(manager.tasks[root], RUN_TIMEOUT)
        assert manager.store.run(root)["status"] == "completed"
        rows = {entry["role_id"]: entry for entry in manager.teams.board(team["id"])["tasks"]}
        assert rows["coding"]["parent_run_id"] == rows["product-manager"]["run_id"]
        assert rows["coding"]["parent_task_id"] == rows["product-manager"]["id"]
        assert rows["product-manager"]["parent_run_id"] == root
        assert {manager.store.run(row["run_id"])["model_id"] for row in rows.values()} == {"selected"}
        assert manager.store.session(group["coding"])["messages"][-1]["content"] == "Wrote nested.txt"
        assert (settings.workspace / "nested.txt").read_text() == "delivered"

        calls.clear()
        settings.execution.max_steps = 3
        root = manager.start(group["general"], "Coordinate")
        await asyncio.wait_for(manager.tasks[root], RUN_TIMEOUT)
        assert manager.store.run(root)["error"]["code"] == "step_limit"
        assert calls == ["Coordinate", "Plan it", "Code it"]

    asyncio.run(scenario())


def test_standalone_general_delegates_to_new_specialist_without_sharing_private_history(settings, skills):
    source = "---\nname: copy-editor\ndescription: Edit labels\ntools: Read\n---\nRead labels."

    def delegate_from_catalog(prior):
        assert "copy-editor" in {role["id"] for role in prior["result"]["agents"]}
        return tool("delegate_task", role_id="copy-editor", prompt="Review this label")

    scripts = {"Delegate": [tool("preview_agent", content=source, format="claude", filename="copy-editor.md"),
                            lambda prior: tool("save_agent", ticket=prior["result"]["ticket"]),
                            tool("list_agents"), delegate_from_catalog, answer("Received")],
               "Review this label": [answer("Label reviewed.")]}
    manager = manager_for(settings, skills, scripted(scripts, []))
    private = manager.create_session()["id"]
    manager.store.save_messages(private, [{"role": "user", "content": "Previous private material."}])

    async def scenario():
        run = manager.start(private, "Delegate")
        await asyncio.wait_for(manager.tasks[run], RUN_TIMEOUT)
        assert manager.store.run(run)["status"] == "completed"
        team = manager.teams.board(manager.teams.private_team(private))
        assert set(members(team)) == {"general", "copy-editor"}
        assert private not in members(team).values()
        child = next(item for item in team["tasks"] if item["role_id"] == "copy-editor")
        assert child["parent_run_id"] == run and child["result"] == "Label reviewed."
        assert "Previous private material" not in json.dumps(manager.teams.read_chat(team["id"], child["to_session"]))
        with pytest.raises(HarnessError, match="member"):
            manager.teams.read_chat(team["id"], private)
        assert manager.store.session(private)["team_id"] is None
        different = manager.create_session()["id"]
        assert manager.teams.private_team(different) is None
        settings.execution.workspace_root = "other-project"
        assert manager.teams.private_team(private) is None

    asyncio.run(scenario())


def test_cancel_parent_only_stops_its_delegated_subtree_and_restart_does_not_replay(settings, skills):
    scripts = {"Delegate": [tool("delegate_task", role_id="product-manager", prompt="Assign to Coding")],
               "Assign to Coding": [tool("delegate_task", role_id="coding", prompt="Await approval")],
               "Await approval": [tool("run_python_script", path="unrun.py")],
               "Separate": [tool("run_python_script", path="unrun.py")]}
    manager = manager_for(settings, skills, scripted(scripts, []))
    group = manager.teams.create("Cancel", ["product-manager", "coding"])
    ids = members(group)
    separate = manager.create_session()["id"]

    async def scenario():
        root = manager.start(ids["general"], "Delegate")
        sibling = manager.start(separate, "Separate")
        await wait_approval(manager, sibling)
        for _ in range(100):
            tasks = manager.teams.board(group["id"])["tasks"]
            if any(row["role_id"] == "coding" for row in tasks):
                break
            await asyncio.sleep(.01)
        record = next(row for row in tasks if row["role_id"] == "coding")
        planner = next(row for row in tasks if row["role_id"] == "product-manager")
        await wait_approval(manager, record["run_id"])
        waiting = manager.teams.board(group["id"], record["id"])
        task = next(row for row in waiting["tasks"] if row["id"] == record["id"])
        assert task["latest_step"]["type"] == "approval_required"
        assert task["latest_step"]["name"] == "run_python_script"
        for parent in (root, planner["run_id"]):
            notice = next(event["data"] for event in manager.store.run(parent)["events"]
                          if event["type"] == "team_approval_required")
            assert notice == {"team_id": group["id"], "session_id": ids["coding"], "run_id": record["run_id"],
                              "role_id": "coding", "name": "run_python_script"}
        await manager.cancel(root)
        assert manager.store.run(root)["status"] == "cancelled"
        assert manager.store.run(planner["run_id"])["status"] == "cancelled"
        assert manager.store.run(record["run_id"])["status"] == "cancelled"
        assert manager.store.run(sibling)["status"] == "awaiting_approval"
        await manager.cancel(sibling)
        # Simulate a lost process after it records the handoff and before a tool returns.
        handoff = manager.teams.assignment(group["id"], ids["general"], "Interrupted")
        lost = manager.store.begin_run(ids["coding"], "demo", [], handoff)
        manager.store.status(lost, "awaiting_approval")
        resumed = Store(manager.store.path)
        resumed.recover_interrupted()
        assert resumed.run(lost)["status"] == "interrupted"
        assert len(resumed.runs(ids["coding"])) == 2
        assert not (settings.workspace / "unrun.py").exists()

    asyncio.run(scenario())


def test_standalone_product_manager_sends_direct_coding_handoff(settings, skills):
    scripts = {"Send work": [tool("delegate_task", role_id="coding", prompt="Estimate this change"), answer("Received")],
               "Estimate this change": [answer("Two functions need updates.")]}
    manager = manager_for(settings, skills, scripted(scripts, []))
    pm = manager.create_session(role_id="product-manager")["id"]

    async def scenario():
        root = manager.start(pm, "Send work")
        await asyncio.wait_for(manager.tasks[root], RUN_TIMEOUT)
        board = manager.teams.board(manager.teams.private_team(pm))
        ids = members(board)
        assert set(ids) == {"general", "product-manager", "coding"}
        task = board["tasks"][0]
        assert task["from_session"] == ids["product-manager"] and task["to_session"] == ids["coding"]
        assert task["parent_run_id"] == root and task["result"] == "Two functions need updates."
        assert pm not in ids.values()

    asyncio.run(scenario())


def test_slow_local_execution_serializes_files_and_attached_kernel_while_reads_proceed(settings, skills, monkeypatch):
    entered, release, remote_started = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def command(self, argv, cwd="."):
        entered.set()
        await release.wait()
        return {"ok": True, "exit_code": 0}

    async def remote(code, timeout, limit):
        remote_started.set()
        return {"ok": True, "stdout": "done"}

    monkeypatch.setattr(ProcessTools, "run_command", command)
    scripts = {"Hold": [tool("run_command", argv=["fixture-command"]), answer("Released")],
               "Write": [tool("write_file", path="created.txt", content="created"), answer("Wrote")],
               "Read": [tool("list_files"), answer("Read")],
               "Kernel": [tool("run_jupyter_cell", code="print(1)"), answer("Ran kernel")]}
    manager = manager_for(settings, skills, scripted(scripts, []))
    settings.execution.approval_mode = "trusted"
    hold, write, read, hub = [manager.create_session(name)["id"] for name in scripts]
    manager.hubs.mark(hub, "jupyterhub")
    manager.store.set_approval_mode(hub, "trusted")
    manager.hubs.active[hub] = SimpleNamespace(client=SimpleNamespace(execute=remote), kernel="test",
                                               folder="", workspace=settings.workspace, secrets=())

    async def scenario():
        a = manager.start(hold, "Hold")
        await asyncio.wait_for(entered.wait(), RUN_TIMEOUT)
        b, c, d = manager.start(write, "Write"), manager.start(hub, "Kernel"), manager.start(read, "Read")
        try:
            await asyncio.wait_for(manager.tasks[d], RUN_TIMEOUT)
            assert manager.store.run(d)["status"] == "completed"
            assert not remote_started.is_set()
            assert not (settings.workspace / "created.txt").exists()
            assert not manager.tasks[b].done() and not manager.tasks[c].done()
        finally:
            release.set()
        await asyncio.wait_for(asyncio.gather(*(manager.tasks[key] for key in (a, b, c))), RUN_TIMEOUT)
        assert remote_started.is_set()
        assert (settings.workspace / "created.txt").read_text() == "created"

    asyncio.run(scenario())


def test_pending_scope_pauses_new_and_queued_writes_execution_and_delegation(settings, skills):
    scripts = {"Queued write": [tool("write_file", path="queued.txt", content="queued"),
                                lambda prior: answer(prior["error"]["code"])],
               "Direct action": [tool("run_python_script", path="blocked.py"), lambda prior: answer(prior["error"]["code"])],
               "Read during pause": [tool("list_files"), lambda prior: answer("Read" if prior["ok"] else "Failed")]}
    manager = manager_for(settings, skills, scripted(scripts, []))
    team = manager.teams.create("Pending work", ["coding", "product-manager"])
    ids, team_id = members(team), team["id"]
    settings.execution.approval_mode = "trusted"
    (settings.workspace / "blocked.py").write_text(
        "from pathlib import Path\nPath('executed.txt').write_text('ran')", encoding="utf-8")

    async def scenario():
        original = manager.teams.submit_plan(team_id, ids["product-manager"], "Initial plan", "One file", "One check")
        await manager.teams.approve_plan(team_id, original["id"], ids["general"])
        async with manager.workspace_lock:
            queued = manager.start(ids["coding"], "Queued write")
            for _ in range(100):
                if any(e["type"] == "tool_started" for e in manager.store.run(queued)["events"]):
                    break
                await asyncio.sleep(.01)
            else:
                pytest.fail("The write did not reach the workspace queue")
            proposal = manager.teams.submit_plan(team_id, ids["product-manager"], "New plan", "Two files", "Two checks")
            assert proposal["status"] == "awaiting_user"
        await manager.tasks[queued]
        assert manager.store.session(ids["coding"])["messages"][-1]["content"] == "user_decision_required"
        assert not (settings.workspace / "queued.txt").exists()
        with pytest.raises(HarnessError, match="waiting for the user"):
            manager.teams.dispatch(team_id, ids["general"], ids["coding"], "Attempt delegation")
        blocked = manager.start(ids["coding"], "Direct action")
        await manager.tasks[blocked]
        assert manager.store.session(ids["coding"])["messages"][-1]["content"] == "user_decision_required"
        assert not (settings.workspace / "executed.txt").exists()
        assert not any(e["type"] == "approval_required" for e in manager.store.run(blocked)["events"])
        read = manager.start(ids["coding"], "Read during pause")
        await manager.tasks[read]
        assert manager.store.session(ids["coding"])["messages"][-1]["content"] == "Read"
        replacement = manager.teams.submit_plan(team_id, ids["general"], "Reworded", "One file", "One check")
        assert replacement["status"] == "awaiting_user"
        with pytest.raises(HarnessError, match="user"):
            await manager.teams.approve_plan(team_id, replacement["id"], ids["general"])
        await manager.teams.approve_plan(team_id, replacement["id"])
        scripts["Direct action"][-1] = answer("Executed")
        accepted = manager.start(ids["coding"], "Direct action")
        await manager.tasks[accepted]
        assert (settings.workspace / "executed.txt").read_text() == "ran"

        settings.execution.approval_mode = "execution"
        pending = manager.start(ids["coding"], "Direct action")
        approval = await wait_approval(manager, pending)
        manager.teams.submit_plan(team_id, ids["product-manager"], "Changed again", "Three files", "Three checks")
        with pytest.raises(HarnessError, match="waiting for the user"):
            manager.decide(pending, approval, True, allow_all_execution=True)
        assert not manager.store.execution_allowed(ids["coding"])
        manager.decide(pending, approval, False)
        await manager.tasks[pending]
        assert manager.store.run(pending)["error"]["code"] == "approval_denied"

    asyncio.run(scenario())


@pytest.mark.parametrize(("runner", "output", "expected"), [
    ("unittest", "Ran 1 test in 0.1s\n\nOK (expected failures=1)\n", 0),
    ("unittest", "Ran 5 tests in 0.1s\n\nOK (skipped=2, expected failures=1)\n", 2),
    ("pytest", "fictional output: 7 passed\n1 xfailed in 0.04s\n", 0),
    ("pytest", "==== 3 passed, 2 xfailed, 1 skipped in 0.25s ====\n", 3),
])
def test_verification_counts_actual_passes(runner, output, expected):
    assert passed_tests(runner, {"ok": True, "exit_code": 0, "stdout": output}) == expected


def test_fresh_revision_review_feedback_rework_and_local_candidate(settings, skills):
    scripts = {}
    observed = {}
    def observe(prompt, model, instructions, tools):
        observed[prompt] = (model, instructions, tools)

    manager = manager_for(settings, skills, scripted(scripts, [], observe))
    settings.models["engineering"] = settings.models["demo"].model_copy(update={"model": "engineering-model"})
    skill = settings.workspace / ".claude" / "skills" / "engineering-checks"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: engineering-checks\ndescription: Verify changes\n---\nCheck every boundary.", encoding="utf-8")
    specialist = manager.profiles.save("---\nname: python-engineer\ndescription: Inspect Python\n"
        "model: engineering\nskills: [engineering-checks]\ntools: [Read, Write, Bash, Skill]\n---\n"
        "Trace the Python control flow.")["agent"]
    manager.profiles.save("---\nname: delivery-lead\ndescription: Plan delivery\ntools: []\n---\nUse the agreed delivery brief.")
    bindings = {"product-manager": "delivery-lead", "coding": "python-engineer", "reviewer": "python-engineer"}
    group = manager.teams.create("Release", ["product-manager", "coding", "reviewer", "challenger"], bindings)
    team_id, ids = group["id"], members(group)
    settings.execution.approval_mode = "trusted"
    (settings.workspace / "test_project.py").write_text(
        "import unittest\nfrom calc import value\nclass TestValue(unittest.TestCase):\n"
        "    def test_value(self):\n        self.assertEqual(value(), 4)\n", encoding="utf-8")
    spec = {"content": "Implement value() and verify with the existing test.", "scope": "calc.py",
            "acceptance": "value() returns 4; the existing test passes."}
    cmd = tool("run_command", argv=[sys.executable, "-m", "unittest", "-q"])

    async def run(role, prompt, steps, *, follow_up=None):
        scripts[prompt] = steps
        item = manager.teams.dispatch(team_id, ids["general"], ids[role], prompt, follow_up_of=follow_up)
        await asyncio.wait_for(manager.tasks[item["run_id"]], RUN_TIMEOUT)
        task = manager.teams.task(team_id, item["id"])
        assert task["status"] == "completed", manager.store.run(task["run_id"])
        return task

    async def review(role, task, verdict):
        result = await run(role, role + "-" + task["id"], [
            tool("inspect_changes", task_id=task["id"]),
            lambda prior: tool("submit_review", task_id=task["id"], revision=prior["result"]["revision"],
                               verdict=verdict, evidence="Checked the source and the observed unittest result."),
            lambda prior: answer(prior["result"]["verdict"])])
        assert result["result"] == verdict

    async def scenario():
        await run("product-manager", "Plan", [tool("submit_plan", **spec), answer("Reviewed the requirements.")])
        proposal = manager.teams.plan(team_id)
        scripts["Approve"] = [tool("approve_plan", plan_id=proposal["id"]), answer("Approved.")]
        root = manager.start(ids["general"], "Approve")
        await manager.tasks[root]
        assert manager.teams.plan(team_id)["approved_by"] == ids["general"]

        scripts["First implementation"] = [tool("list_skills"),
            tool("write_file", path="calc.py", content="def value(): return 4\n"), cmd, answer("Tests completed.")]
        handoff = await run("product-manager", "Dispatch implementation", [
            tool("delegate_task", role_id="python-engineer", prompt="First implementation"),
            lambda prior: answer(prior["result"]["id"])])
        task = manager.teams.task(team_id, handoff["result"])
        assert task["role_id"] == "coding" and task["profile_id"] == "python-engineer"
        assert task["from_session"] == ids["product-manager"] and task["to_session"] == ids["coding"]
        model, instructions, tools = observed["First implementation"]
        assert model == "engineering-model" and "Trace the Python control flow." in instructions
        assert "Read the approved plan" in instructions and "Check every boundary." in instructions
        assert "write_file" in tools and "delegate_task" not in tools
        assert "Use the agreed delivery brief." in observed["Plan"][1]
        assert "submit_plan" in observed["Plan"][2] and "write_file" not in observed["Plan"][2]
        skill_list = next(e["result"] for e in manager.store.tool_results(task["run_id"]) if e["name"] == "list_skills")
        assert [entry["id"] for entry in skill_list["skills"]] == ["engineering-checks"]
        started = next(e["data"] for e in manager.store.run(task["run_id"])["events"] if e["type"] == "run_started")
        assert started["profile_id"] == specialist["id"] and started["profile_sha256"] == specialist["sha256"]
        assert started["role_name"] == specialist["name"]
        report = await manager.teams.inspect(team_id, task["id"])
        assert set(report["changes"]) == {"calc.py"}
        assert report["verification"][0]["passed_tests"] == 1
        assert report["verification"][0]["revision"] == task["revision"]

        def unauthorized_write(prior):
            assert prior["error"]["code"] == "unknown_tool"
            return tool("submit_review", task_id=task["id"], revision=task["revision"], verdict="pass", evidence="Claim only")

        uninspected = await run("reviewer", "Skip inspection", [
            tool("write_file", path="unauthorized.txt", content="blocked"), unauthorized_write,
            lambda prior: answer(prior["error"]["code"])])
        assert uninspected["result"] == "inspection_required"
        assert not (settings.workspace / "unauthorized.txt").exists()
        model, instructions, tools = observed["Skip inspection"]
        assert model == "engineering-model" and "Trace the Python control flow." in instructions
        assert "Inspect the approved plan" in instructions and {"submit_review", "inspect_changes"} <= tools
        assert {"write_file", "run_command", "run_python_script", "run_notebook", "delegate_task"}.isdisjoint(tools)
        assert manager.teams.board(team_id)["reviews"] == []
        await review("reviewer", task, "changes_requested")
        with pytest.raises(HarnessError, match="Reviewer and Challenger"):
            await manager.teams.release(team_id, task["id"])

        follow = await run("coding", "Apply feedback", [
            tool("read_file", path="calc.py"),
            lambda prior: tool("write_file", path="calc.py", expected_sha256=prior["result"]["sha256"],
                               content="def value():\n    return 4\n"),
            cmd, answer("Revised the implementation and reran the tests.")], follow_up=task["id"])
        assert follow["follow_up_of"] == task["id"] and follow["revision"] != task["revision"]
        with pytest.raises(HarnessError, match="project changed"):
            await manager.teams.release(team_id, task["id"])
        await asyncio.gather(review("reviewer", follow, "pass"), review("challenger", follow, "pass"))
        receipt = await manager.teams.release(team_id, follow["id"])
        assert receipt["status"] == "local_draft" and receipt["revision"] == follow["revision"]
        assert "1 passed" in receipt["body"] and follow["run_id"] in receipt["body"]
        assert (await manager.teams.release(team_id, follow["id"]))["id"] == receipt["id"]
        untested = await run("coding", "Claim a test result", [answer("All tests passed.")])
        with pytest.raises(HarnessError, match="unittest or pytest"):
            await manager.teams.release(team_id, untested["id"])
        (settings.workspace / "calc.py").write_text("def value(): return 0\n", encoding="utf-8")
        with pytest.raises(HarnessError, match="project changed"):
            await manager.teams.release(team_id, follow["id"])

        amended = manager.teams.submit_plan(team_id, ids["product-manager"], **{**spec, "scope": "new scope"})
        assert amended["status"] == "awaiting_user"
        with pytest.raises(HarnessError, match="user"):
            await manager.teams.approve_plan(team_id, amended["id"], ids["general"])
        assert (await manager.teams.approve_plan(team_id, amended["id"]))["approved_by"] == "user"

    asyncio.run(scenario())
