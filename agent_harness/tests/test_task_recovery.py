import asyncio
import json
import sys

import pytest

from agent_harness.browser_controls import BROWSER_TOOL_NAMES
from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowsers
from agent_harness.runtime.manager import RunManager
from agent_harness.runtime.task_recovery import TaskRecovery
from agent_harness.store import Store
from agent_harness.tests.test_goals import make_manager, tool


def run_chat(settings, skills, prompt, steps, *, mode="native", approve=lambda args: True):
    calls = []

    class Model:
        def __init__(self, config):
            assert config.tool_mode == mode

        async def complete(self, messages, schemas, emit, tools=True):
            step = len(calls)
            calls.append(messages[0]["content"])
            action = steps[min(step, len(steps) - 1)]
            if callable(action):
                action = action(messages)
            if isinstance(action, str):
                value = action if mode == "native" else json.dumps({"action": "final", "content": action})
                return {"role": "assistant", "content": value}
            name, args = action
            name = BROWSER_TOOL_NAMES.get(name, name)
            assert any(tool["function"]["name"] == name for tool in schemas)
            if mode == "json":
                return {"role": "assistant", "content": json.dumps({"action": "tool", "name": name, "arguments": args})}
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call-{step}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            ]}

    async def scenario():
        settings.models["demo"].tool_mode = mode
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, Model)
        session = store.create_session(approval_mode="trusted")["id"]
        run = manager.start(session, prompt)
        task = manager.tasks[run]
        while not task.done():
            pending = manager.approvals.get(run)
            if pending and not pending.future.done():
                request = next(e["data"] for e in reversed(store.run(run)["events"])
                               if e["type"] == "approval_required" and e["data"]["approval_id"] == pending.id)
                manager.decide(run, pending.id, approve(request["arguments"]))
            await asyncio.wait({task}, timeout=0.01)
        await task
        return store.run(run), store.session(session)["messages"][-1]["content"]

    run, reply = asyncio.run(asyncio.wait_for(scenario(), 45))
    return run, reply, calls


@pytest.mark.parametrize("mode", ["native", "json"])
def test_ordinary_failed_tool_reconsiders_then_finishes_original_task(settings, skills, mode):
    (settings.workspace / "active.txt").write_text("Budget 41", encoding="utf-8")
    prompt = "Find the active budget in the workspace."
    if mode == "json":
        prompt = "/skill local-coding " + prompt
    run, reply, calls = run_chat(settings, skills, prompt, [
        ("read_file", {"path": "old.txt"}),
        "I cannot find the active budget.",
        ("list_files", {}),
        ("read_file", {"path": "active.txt"}),
        "The active budget is 41.",
    ], mode=mode)
    assert run["status"] == "completed", run["error"]
    assert reply == "The active budget is 41."
    attempts = [e["data"] for e in run["events"] if e["type"] == "task_recovery"]
    assert [e["tool"] for e in attempts] == ["list_files", "read_file"]
    started = [e["data"]["call_id"] for e in run["events"] if e["type"] == "tool_started"]
    assert [e["call_id"] for e in attempts] == started[1:]
    assert "diagnos" in calls[2].lower()


def test_failed_browser_preserves_the_concrete_question(settings, skills, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise HarnessError("computer_use_blocked", "The browser driver requires an approved package.", "browser")

    monkeypatch.setattr(OperationalBrowsers, "open", unavailable)
    question = "Which approved Python environment should I use for this page?\n- Select the existing environment.\n- Provide its path."
    run, reply, _ = run_chat(settings, skills, "Open http://localhost:8721/ and read the title.", [
        ("computer_open", {"url": "http://localhost:8721/"}), question,
    ])
    assert question in reply
    assert run["error"]["code"] == "task_input_required"
    assert run["status"] == "needs_input"
    assert any(e["type"] == "read_evidence" and not e["data"]["confirmed"] for e in run["events"])


def test_identical_failed_attempt_is_not_dispatched_again(settings, skills):
    action = ("read_file", {"path": "missing-budget.txt"})
    run, reply, _ = run_chat(settings, skills, "Get the budget from the supplied file.", [
        action, action, "There are no other authorized sources.",
    ])
    assert run["error"]["code"] == "task_input_required"
    assert run["status"] == "needs_input"
    started = [e["data"]["name"] for e in run["events"] if e["type"] == "tool_started"]
    assert started.count("read_file") == 1 and started.count("list_files") <= 1


def test_nonzero_process_result_can_recover(settings, skills):
    command = ("run_command", {"argv": [sys.executable, "-c", "raise SystemExit(3)"]})
    (settings.workspace / "result.txt").write_text("July", encoding="utf-8")
    run, reply, calls = run_chat(settings, skills, "Find the current approval month in this workspace.", [
        command, "That command failed.", ("read_file", {"path": "result.txt"}), "July",
    ])
    assert run["status"] == "completed"
    assert reply == "July"
    assert "previous reply left" not in calls[1]
    assert "previous reply left the tool failure unresolved" in calls[2]


@pytest.mark.parametrize("premature", ["I cannot find the budget.", "Can you tell me where the file is?"])
def test_host_runs_available_file_diagnostic_after_premature_final(settings, skills, premature):
    (settings.workspace / "current-budget.txt").write_text("54", encoding="utf-8")
    def after_diagnostic(messages):
        latest_result = json.loads(messages[-1]["content"])
        if latest_result.get("result", {}).get("files") == ["current-budget.txt"]:
            return ("read_file", {"path": "current-budget.txt"})
        return "No other option."

    run, reply, _ = run_chat(settings, skills, "Read the budget from the current file.", [
        ("read_file", {"path": "old-budget.txt"}), premature, after_diagnostic, "Budget 54.",
    ])
    assert reply == "Budget 54."
    assert [e["data"]["name"] for e in run["events"] if e["type"] == "tool_started"] == [
        "read_file", "list_files", "read_file",
    ]


def test_listing_files_does_not_confirm_a_failed_read(settings, skills):
    (settings.workspace / "active.txt").write_text("Budget 52", encoding="utf-8")
    (settings.workspace / "estimate.txt").write_text("Budget 19", encoding="utf-8")
    run, reply, _ = run_chat(settings, skills, "Read the current budget.", [
        ("read_file", {"path": "missing.txt"}), ("list_files", {}), "I read the budget. It is 17.",
    ])
    assert run["status"] == "needs_input"
    pending, = [e["data"] for e in run["events"] if e["type"] == "input_requested"]
    assert set(pending["options"]) == {"active.txt", "estimate.txt"}
    assert "2 visible files" in reply and reply.endswith(pending["question"])
    assert "17" not in reply
    assert len([e for e in run["events"] if e["type"] == "tool_started"]) == 2


def test_last_step_failure_is_visible_even_if_model_never_changes_its_attempt(settings, skills):
    settings.execution.max_steps = 2
    run, reply, _ = run_chat(settings, skills, "Read the current budget.", [
        ("read_file", {"path": "missing.txt"}),
    ])
    assert run["status"] == "blocked" and "does not exist" in reply
    assert len([e for e in run["events"] if e["type"] == "tool_started"]) == 1


def test_tool_question_survives_a_premature_final(settings, skills, monkeypatch):
    question = "Which approved interpreter should be used?"
    async def unavailable(*args, **kwargs):
        raise HarnessError("computer_use_blocked", "The interpreter is missing. " + question, "browser")
    monkeypatch.setattr(OperationalBrowsers, "open", unavailable)
    run, reply, _ = run_chat(settings, skills, "Open http://localhost:8721/ and read the title.", [
        ("computer_open", {"url": "http://localhost:8721/"}), "Nothing else I can do.",
    ])
    assert run["status"] == "needs_input"
    assert reply.count(question) == 1


@pytest.mark.parametrize("approve_runtime", [True, False])
@pytest.mark.parametrize("mode", ["native", "json"])
def test_missing_browser_import_inspects_launcher_and_requests_exact_runtime(settings, skills, monkeypatch, approve_runtime, mode):
    runtime = settings.workspace / "approved environment" / ("python.exe" if sys.platform == "win32" else "python")
    runtime.parent.mkdir()
    runtime.touch()  # This test mocks browser startup. The real interpreter is exercised in the Edge integration.
    (settings.workspace / "launch.cmd").write_text(f'@"{runtime}" "example.py"\n', encoding="utf-8")
    url = "http://localhost:8224/original"
    attempts = []

    async def unavailable(self, session_id, workspace, target, **kwargs):
        attempts.append((target, kwargs.get("browser_python")))
        if kwargs.get("browser_python"):
            raise HarnessError("computer_use_blocked", "Reached the approved runtime; fixture stops before Edge.", "browser")
        raise HarnessError("computer_use_blocked", "Missing Playwright.", "browser",
                           reason="browser_import_failed", interpreter=sys.executable, module="playwright")

    monkeypatch.setattr(OperationalBrowsers, "open", unavailable)
    run, _, _ = run_chat(settings, skills, f"Read the visible page at {url}.", [
        ("computer_open", {"url": url}), "I can't continue.",
    ], mode=mode, approve=lambda event: approve_runtime or not event.get("browser_python"))
    requested = [e["data"]["arguments"] for e in run["events"] if e["type"] == "approval_required"]
    assert requested == [{"url": url}, {"url": url, "browser_python": str(runtime)}]
    assert attempts == [(url, None)] + ([(url, str(runtime))] if approve_runtime else [])
    assert run["status"] != "completed"


@pytest.mark.parametrize("approve_install", [True, False])
def test_browser_install_is_bound_to_virtualenv_approval_and_original_page(settings, skills, monkeypatch, approve_install):
    from agent_harness.browser_runtime import PLAYWRIGHT
    from agent_harness.runtime.processes import ProcessTools

    url = "http://localhost:8224/original"
    commands, opened = [], []
    monkeypatch.setattr(sys, "base_prefix", sys.prefix + "-base")

    async def execute(self, argv):
        commands.append(argv)
        return {"ok": True}

    async def unavailable(self, session_id, workspace, target, **kwargs):
        opened.append(target)
        if kwargs.get("browser_python"):
            raise HarnessError("computer_use_blocked", "Reached browser launch after installation.", "browser")
        raise HarnessError("computer_use_blocked", "Missing import.", "browser", reason="browser_import_failed",
                           interpreter=sys.executable, module="playwright")

    monkeypatch.setattr(ProcessTools, "execute", execute)
    monkeypatch.setattr(OperationalBrowsers, "open", unavailable)
    request = ("computer_open", {"url": url})
    run, _, _ = run_chat(settings, skills, f"Read the visible page at {url}.", [request, request, "Cannot do it."],
                         approve=lambda args: approve_install or not args.get("install_dependency"))
    decisions = [e["data"]["arguments"] for e in run["events"] if e["type"] == "approval_required"]
    assert decisions == [{"url": url}, {"url": url, "browser_python": sys.executable, "install_dependency": PLAYWRIGHT}]
    assert opened == [url] * (2 if approve_install else 1)
    assert commands == ([[sys.executable, "-I", "-m", "pip", "--disable-pip-version-check", "--no-input",
                          "install", PLAYWRIGHT]] if approve_install else [])


def test_model_cannot_select_an_unoffered_browser_executable(settings, skills):
    url = "http://localhost:8224/original"
    run, _, _ = run_chat(settings, skills, "Check the local runtime.", [
        ("computer_open", {"url": url, "browser_python": "/arbitrary/python", "install_dependency": "playwright>=1.48,<2"}),
        "No action.",
    ])
    errors = [e["data"]["error"]["code"] for e in run["events"] if e["type"] == "tool_result" and not e["data"]["ok"]]
    assert errors == ["browser_runtime_unavailable"]
    assert not any(e["type"] in {"approval_required", "tool_started"} for e in run["events"])


def test_free_diagnostic_preserves_question_when_no_source_was_found(settings, skills):
    question = "Which file should I use?\n- Provide the path.\n- Select the approved source."
    run, reply, _ = run_chat(settings, skills, "Read the budget.", [
        ("read_file", {"path": "old.txt"}), question, "I cannot read the budget.",
    ])
    assert run["status"] == "needs_input" and question in reply
    assert [e["data"]["name"] for e in run["events"] if e["type"] == "tool_started"] == ["read_file", "list_files"]


def test_unrelated_parallel_result_does_not_resolve_a_failed_action():
    recovery = TaskRecovery()
    recovery.record("read_file", {"path": "old.txt"}, "read", {"ok": False, "error": {
        "code": "file_not_found", "message": "Missing source.",
    }}, step=1)
    recovery.record("git_status", {}, "read", {"ok": True, "result": {"branch": "main"}}, step=1)
    assert "Missing source" in recovery.problem
    recovery.record("read_file", {"path": "active.txt"}, "read", {"ok": True, "result": {"content": "40"}}, step=1)
    assert not recovery.problem


def test_unknown_action_requires_readback_and_cannot_replay_with_new_control_ids():
    recovery = TaskRecovery()
    args = {"action": "click", "observation": 1, "element": 2}
    recovery.record("computer_act", args, "browser_action", {"ok": False, "error": {
        "code": "computer_outcome_unknown", "message": "Read the page before submitting again.",
    }})
    probe = recovery.take_diagnostic({"computer_observe": {"kind": "read"}})
    assert probe == ("computer_observe", {})
    recovery.check_retry("computer_observe", {}, "read")
    recovery.record("computer_observe", {}, "read", {"ok": True, "result": {"text": "Please wait"}})
    assert recovery.problem
    with pytest.raises(HarnessError, match="uncertain"):
        recovery.check_retry("computer_act", {**args, "observation": 3}, "browser_action")


def test_goal_pauses_on_concrete_question_after_a_failed_tool(settings, skills):
    question = "Which controlled document should I use to verify the budget?"
    async def reply(messages, names, config):
        if not any(message["role"] == "tool" for message in messages):
            return tool("read_file", path="absent.txt")
        return {"role": "assistant", "content": question}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        run = (await manager.goals.handle(sid, "/goal --local Verify the current budget"))["run_id"]
        await asyncio.wait_for(manager.tasks[run], 45)
        assert manager.run(run)["status"] == "needs_input"
        assert manager.goals.get(sid)["status"] == "paused"
        assert question in manager.store.session(sid)["messages"][-1]["content"]

    asyncio.run(scenario())
