import asyncio
import json
import sys

import pytest

from agent_harness.browser_controls import BROWSER_TOOL_NAMES
from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowser, OperationalBrowsers
from agent_harness.runtime.compaction import WorkingContext
from agent_harness.runtime.manager import RunManager
from agent_harness.runtime.task_outcome import TaskOutcome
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
        try:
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
        finally:
            await manager.close()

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
    (settings.workspace / "result.txt").write_text("Approval month: July", encoding="utf-8")
    run, reply, calls = run_chat(settings, skills, "Find the current approval month in this workspace.", [
        command, "That command failed.", ("read_file", {"path": "result.txt"}), "July",
    ])
    assert run["status"] == "completed"
    assert reply == "July"
    assert "previous reply left" not in calls[1]
    assert "previous reply left the tool failure unresolved" in calls[2]


@pytest.mark.parametrize("mode", ["native", "json"])
def test_model_reports_the_goal_and_proves_an_alternate_route(settings, skills, mode):
    objective = "Which pairing code is in the notes for the violet gate?"
    goal = "Return the observed pairing code for the violet gate."
    (settings.workspace / "shift-notes.txt").write_text("Violet gate pairing code: ORBIT-42", encoding="utf-8")

    def complete_after_read(messages):
        receipt = json.loads(messages[-1]["content"].removeprefix("TOOL_RESULT "))["receipt"]
        return "report_task_outcome", {"status": "completed", "evidence": [{
            "criterion": 1, "receipt": receipt, "observation": "The violet gate entry gives ORBIT-42."
        }]}

    run, reply, calls = run_chat(settings, skills, objective, [
        "I can't determine that code.",
        ("report_task_outcome", {"status": "working", "goal": goal,
                                 "criteria": ["Observe the pairing code in the violet gate entry."]}),
        ("run_command", {"argv": [sys.executable, "-c", "raise SystemExit(3)"]}),
        "The command failed. I can't find the pairing code.",
        ("read_file", {"path": "shift-notes.txt"}),
        complete_after_read,
        "The violet gate pairing code is ORBIT-42.",
    ], mode=mode)
    assert run["status"] == "completed", run["error"]
    assert reply == "The violet gate pairing code is ORBIT-42."
    assert objective in calls[1] and goal in calls[4] and "exit code 3" in calls[4]
    summaries = [event["data"] for event in run["events"] if event["type"] == "task_outcome"]
    assert [item["status"] for item in summaries] == ["working", "completed"]


def test_a_failed_operation_or_opened_page_does_not_verify_the_result():
    outcome = TaskOutcome()
    outcome.report("working", goal="Read the displayed readiness", criteria=["Observe the page's readiness state."])
    attempts = [
        outcome.observe("browser_use_open", {}, {"ok": True, "result": {"state": "agent"}}, progress_only=True),
        outcome.observe("browser_use_observe", {}, {"ok": False, "error": {"message": "Page is unavailable."}}),
    ]
    for receipt in attempts:
        with pytest.raises(HarnessError, match="successful results"):
            outcome.report("completed", evidence=[{
                "criterion": 1, "receipt": receipt, "observation": "The dashboard shows Ready."
            }])
    assert not outcome.completed


def test_model_selected_page_resumes_the_original_outcome_after_sign_in(settings, skills, monkeypatch):
    url = "https://workspace.example.invalid/releases/status"
    objective = "Which readiness state is displayed for the release dashboard?"
    goal = "Observe and report the dashboard's readiness state."

    class Browser(OperationalBrowser):
        def status(self):
            return {"state": "closed" if self.closed else "manual" if self.manual else "agent",
                    "url": self.entry_url, "reason": self.manual_reason, "read_only": True}

        async def open(self, *, for_agent=False):
            self.manual_reason = "Sign in in the open Edge tab."

        async def watch_sign_in(self):
            return self.status()

        async def resume(self):
            self.manual, self.manual_reason = False, ""
            return self.status()

        async def observe(self, heading=None, jira_fields=()):
            assert not self.manual
            return {"url": self.entry_url, "title": "Release dashboard", "text": "Readiness: Ready"}

    monkeypatch.setattr(OperationalBrowsers, "make_session", lambda _, *args: Browser(*args))

    async def scenario():
        calls = []

        async def reply(messages, names, config):
            calls.append(messages[0]["content"])
            if len(calls) == 1:
                return tool("report_task_outcome", status="working", goal=goal, criteria=["Read the live readiness state."])
            if len(calls) == 2:
                return tool("ask_user", question="May I open the release dashboard?", browser_url=url)
            if len(calls) == 3:
                return tool("browser_use_observe")
            if len(calls) == 4:
                receipt = json.loads(messages[-1]["content"])["receipt"]
                return tool("report_task_outcome", status="completed", evidence=[
                    {"criterion": 1, "receipt": receipt, "observation": "The dashboard displays Ready."}
                ])
            return {"role": "assistant", "content": "The release dashboard displays Ready."}

        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        try:
            start = manager.start(sid, objective)
            await manager.tasks[start]
            open_question = manager.pending_input(manager.session(sid))
            assert open_question["browser_read"] == {"action": "open", "url": url}
            first = manager.supplement(sid, start, "approve-page", "OK")["run_id"]
            await manager.tasks[first]
            assert manager.run(first)["status"] == "needs_input"
            pending = manager.pending_input(manager.session(sid))
            assert pending["browser_read"] == {"action": "sign_in", "url": url}
            assert pending["objective"] == objective and pending["task_outcome"]["goal"] == goal
            assert len(calls) == 2
            resumed = manager.return_to_browser_read(sid, first)
            await manager.tasks[resumed]
            assert manager.run(resumed)["status"] == "completed"
            assert manager.session(sid)["messages"][-1]["content"] == "The release dashboard displays Ready."
            assert objective in calls[2] and goal in calls[2]
        finally:
            await manager.close()

    asyncio.run(asyncio.wait_for(scenario(), 12))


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
    assert "Missing source" in recovery.problem
    recovery.record("read_file", {"path": "old.txt"}, "read", {"ok": True, "result": {"content": "40"}}, step=2)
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


def test_failed_skill_read_checks_the_catalog_and_reports_actual_results(settings, skills):
    run, reply, _ = run_chat(settings, skills, "Read the instructions for the installed coding Skill.", [
        ("read_skill", {"skill_id": "coding-typo"}), "Done.",
        ("read_skill", {"skill_id": "local-coding"}), "I read the coding instructions.",
    ])
    assert run["status"] == "completed", run["error"]
    dispatched = [e["data"] for e in run["events"] if e["type"] == "tool_started"]
    # The unknown ID is rejected by registry validation before dispatch.
    assert [e["name"] for e in dispatched] == ["list_skills", "read_skill"]
    outcomes = [e["data"] for e in run["events"] if e["type"] == "task_recovery_result"]
    assert [(e["call_id"], e["status"]) for e in outcomes] == list(zip(
        [e["call_id"] for e in dispatched], ["diagnostic", "recovered"]))
    assert "local-coding" in outcomes[0]["message"] and "local-coding" in outcomes[1]["message"]


def test_unrelated_success_in_a_later_step_cannot_complete_the_original_read(settings, skills):
    (settings.workspace / "first.txt").write_text("11", encoding="utf-8")
    (settings.workspace / "second.txt").write_text("22", encoding="utf-8")
    run, reply, _ = run_chat(settings, skills, "Read the current balance.", [
        ("read_file", {"path": "missing.txt"}), ("list_skills", {}), "The balance is 74.",
    ])
    assert run["status"] == "needs_input" and "74" not in reply
    assert any(e["type"] == "task_recovery_blocked" and "missing.txt" in e["data"]["message"] for e in run["events"])


def test_model_cannot_choose_between_ambiguous_sources(settings, skills):
    for name in ["actual.txt", "estimate.txt"]:
        (settings.workspace / name).write_text("75", encoding="utf-8")
    run, reply, _ = run_chat(settings, skills, "Read the current balance.", [
        ("read_file", {"path": "missing.txt"}), ("list_files", {}),
        ("read_file", {"path": "estimate.txt"}), "The balance is 75.",
    ])
    assert run["status"] == "needs_input" and "75" not in reply
    pending, = [e["data"] for e in run["events"] if e["type"] == "input_requested"]
    assert set(pending["options"]) == {"actual.txt", "estimate.txt"}


def test_malformed_followup_arguments_do_not_erase_an_earlier_failure():
    state = TaskRecovery()
    state.record("read_file", {"path": "missing.txt"}, "read", {"ok": False, "error": {
        "code": "file_not_found", "message": "Missing source."}})
    for invalid in (None, {"path": 12}):
        state.record("read_file", invalid, None, {"ok": False, "error": {
            "code": "invalid_tool_arguments", "message": "Invalid path."}})
    assert "Missing source." in state.problem


def test_binary_workspace_file_retries_the_document_reader_on_the_same_file(settings, skills):
    from .test_documents import office_file, workbook_parts

    office_file(settings.workspace / "approval.xlsx", workbook_parts())
    run, _, _ = run_chat(settings, skills, "Read the approval workbook.", [
        ("read_file", {"path": "approval.xlsx"}), "I cannot open the workbook.", "I read the workbook.",
    ])
    assert run["status"] == "completed", run["error"]
    assert [(e["data"]["name"], e["data"]["ok"]) for e in run["events"] if e["type"] == "tool_result"] == [
        ("read_file", False), ("read_document", True)]


def test_reading_unrelated_project_notes_cannot_recover_a_failed_command(settings, skills):
    (settings.workspace / "README.md").write_text("Developer notes", encoding="utf-8")
    command = ("run_command", {"argv": [sys.executable, "-c", "raise SystemExit(3)"]})
    run, reply, _ = run_chat(settings, skills, "Find the current approval month in this workspace.", [
        command, ("read_file", {"path": "README.md"}), "The approval month is July.",
    ])
    assert run["status"] == "blocked" and "exit code 3" in reply


def test_corrected_task_and_selected_source_survive_a_question_and_restart(settings, skills):
    objective = "Read the balance from the current file."
    correction = "Report it in CAD."
    for name, value in [("first.txt", "CAD 11"), ("second.txt", "CAD 22")]:
        (settings.workspace / name).write_text(value, encoding="utf-8")
    requests = []

    async def scenario():
        entered, proceed = asyncio.Event(), asyncio.Event()

        async def reply(messages, names, config):
            if not any(m["role"] == "tool" for m in messages):
                return tool("read_file", path="missing.txt")
            if not entered.is_set():
                entered.set()
                await proceed.wait()
                return {"role": "assistant", "content": "Obsolete"}
            return {"role": "assistant", "content": "Done."}

        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, objective)
        await asyncio.wait_for(entered.wait(), 10)
        manager.queue_run_message(rid, "currency", correction, "steer")
        proceed.set()
        await manager.tasks[rid]
        pending = manager.pending_input(manager.store.session(sid))
        assert pending["objective"] == objective and set(pending["options"]) == {"first.txt", "second.txt"}

        async def resumed_reply(messages, names, config):
            requests.append(messages)
            answer = "CAD 22" if any(m["role"] == "tool" and "CAD 22" in m["content"] for m in messages) else "Invented."
            return {"role": "assistant", "content": answer}

        restarted = make_manager(settings, skills, resumed_reply)
        resumed = restarted.start(sid, "second.txt", answer_to=rid)
        await restarted.tasks[resumed]
        result = restarted.run(resumed)
        assert result["status"] == "completed", result["error"]
        assert [e["data"]["arguments"] for e in result["events"] if e["type"] == "tool_requested"] == [
            {"path": "second.txt"}]
        assert restarted.store.session(sid)["messages"][-1]["content"] == "CAD 22"
        continuation = requests[0][-1]["content"]
        assert all(fact in continuation for fact in [objective, correction, "second.txt"])

    asyncio.run(scenario())


def test_explicit_replacement_can_finish_after_the_previous_task_failed(settings, skills):
    replacement = "New task: explain what a purchase order is."
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        async def model(messages, names, config):
            if messages[-1]["content"] == replacement:
                return {"role": "assistant", "content": "A purchase order records a request to buy goods."}
            if not any(m["role"] == "tool" for m in messages):
                return tool("read_file", path="absent.txt")
            entered.set()
            await release.wait()
            return {"role": "assistant", "content": "Obsolete"}
        manager = make_manager(settings, skills, model)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Read the monthly report.")
        await asyncio.wait_for(entered.wait(), 10)
        manager.queue_run_message(rid, "replacement", replacement, "steer")
        release.set()
        await manager.tasks[rid]
        assert manager.run(rid)["status"] == "completed"
        assert manager.store.session(sid)["messages"][-1]["content"].startswith("A purchase order")
    asyncio.run(scenario())


def test_inflight_source_correction_dispatches_only_the_new_issue(settings, skills, monkeypatch):
    from .test_runtime import wait_approval

    previous = "https://site.example/browse/OPS-17"
    selected = "https://site.example/browse/OPS-18"
    visited = []

    async def observed_denial(self, session_id, workspace, target, **kwargs):
        visited.append(target)
        raise HarnessError("browser_access_denied", "The selected issue requires access.", "browser")
    monkeypatch.setattr(OperationalBrowsers, "open", observed_denial)

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        async def model(messages, names, config):
            entered.set()
            await release.wait()
            return {"role": "assistant", "content": "Done."}
        manager = make_manager(settings, skills, model)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, f"Read the Jira issue at {previous}.")
        await asyncio.wait_for(entered.wait(), 10)
        manager.queue_run_message(rid, "correct-issue", f"Actually, use {selected} instead.", "steer")
        release.set()
        approval = await wait_approval(manager, rid)
        manager.decide(rid, approval, True)
        await manager.tasks[rid]
        assert visited == [selected]
        assert manager.run(rid)["status"] == "blocked"
        await manager.close()
    asyncio.run(scenario())


def test_heading_correction_keeps_the_page_and_rejects_the_old_section():
    from agent_harness.runtime.read_recovery import ReadRecovery

    url = "https://site.example/wiki/spaces/OPS/pages/218/Guide"
    tools = {"computer_open", "computer_observe"}
    original = ReadRecovery.for_request(f'Read the Confluence section "Approval" at {url}.', tools, url)
    corrected = original.corrected_target('Actually, use the heading "Recovery" instead.', tools, url)
    assert corrected.expected_url == url and corrected.heading == "Recovery"
    corrected.record("computer_observe", {"ok": True, "result": {
        "url": url, "section": {"title": "Guide", "heading": "Approval", "passage": "Old section."}}},
        {"heading": "Approval"}, browser_url=url)
    assert not corrected.confirmed


def test_compaction_keeps_the_active_task_and_all_its_steering_messages(settings):
    store = Store(settings.state_dir / "runs.sqlite3")
    sid = store.create_session()["id"]
    task = "Prepare the balance summary."
    currency = "Use CAD amounts."
    month = "Use July only."
    messages = [{"role": "user", "content": task},
                {"role": "assistant", "content": "Some previous observations. " * 800},
                {"role": "user", "_steering_id": "currency", "content": currency},
                {"role": "assistant", "content": "Some more observations. " * 800},
                {"role": "user", "_steering_id": "month", "content": month}]
    settings.execution.max_context_chars = 5000
    context = WorkingContext(store, sid, messages, settings.models["demo"], settings.execution, None, settings.root)
    async def emit(*args):
        pass
    view = asyncio.run(context.prepare(messages, "Answer the request.", [], emit))
    assert view.characters <= 5000
    assert [m["content"] for m in view.wire if m["role"] == "user"][-3:] == [task, currency, month]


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
