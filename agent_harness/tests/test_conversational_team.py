import asyncio
import json
import uuid

import pytest

from agent_harness.errors import HarnessError
from agent_harness.tests.test_goals import make_manager
from agent_harness.tests.test_runtime import wait_approval


def tool(operation, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": uuid.uuid4().hex, "type": "function",
            "function": {"name": operation, "arguments": json.dumps(arguments)}}]}


def final(text):
    return {"role": "assistant", "content": text}


@pytest.mark.parametrize("answer_in_member_chat", [False, True])
def test_create_question_review_correct_and_reopen(settings, skills, answer_in_member_chat):
    request = "Create an agent team to write a maintenance notice. Create a notice writer and a style Skill."
    question = "Which service is affected?"
    revised = "Search will be unavailable on Friday."
    receipts = {}

    def review(result):
        receipts["draft"] = result["id"]
        assert result["result"] == "Search service update."
        return tool("delegate_task", role_id="reviewer", follow_up_of=result["id"],
                    prompt="Review the notice against the requested day.")

    def request_correction(result):
        assert "Friday is missing" in result["result"]
        receipts["review"] = result["id"]
        return tool("delegate_task", role_id="planner", follow_up_of=receipts["draft"],
                    prompt="Add Friday as requested by the reviewer.")

    def recheck(result):
        receipts["correction"] = result["id"]
        return tool("delegate_task", role_id="reviewer", follow_up_of=result["id"], prompt="Recheck the corrected notice.")

    def conclude(result):
        assert result["result"] == "Pass. The notice names Search and Friday."
        receipts["recheck"] = result["id"]
        return final(revised + " Reviewed against the service and day requirements.")

    responses = iter([
        tool("ask_user", question="Which day must the notice include?"),
        tool("list_agents"), tool("list_skills"),
        tool("write_skill_file", skill_id="notice-style", path="SKILL.md",
             content="---\nname: notice-style\ndescription: Write maintenance notices.\n---\nInclude service and day."),
        tool("create_agent", name="notice-writer", description="Write maintenance notices.",
             instructions="Use the notice-style Skill to prepare the notice.", skills=["notice-style"],
             input_source="chat_message", tools=["Skill"]),
        tool("assemble_team", name="Notice team", role_ids=["planner", "reviewer"],
             role_profiles={"planner": "notice-writer"}),
        tool("delegate_task", role_id="planner", prompt="Draft a Friday maintenance notice."),
        tool("read_skill", skill_id="notice-style"),
        tool("ask_user", question=question, options=["Search", "Mail"]),
        final("Search service update."),
        review, lambda _: tool("read_team_task", task_id=receipts["draft"]),
        lambda result: final("Changes requested. Friday is missing from " + result["result"]),
        request_correction, final(revised), recheck,
        lambda _: tool("read_team_task", task_id=receipts["correction"]),
        lambda result: final("Pass. The notice names Search and Friday.") if result["result"] == revised else final("Fail"),
        conclude,
    ])

    async def reply(messages, names, config):
        result = {}
        if messages[-1]["role"] == "tool":
            output = json.loads(messages[-1]["content"])
            assert output["ok"], output
            result = output["result"]
        response = next(responses)
        response = response(result) if callable(response) else response
        assert all(call["function"]["name"] in names for call in response.get("tool_calls", []))
        return response

    async def scenario():
        manager = make_manager(settings, skills, reply)
        origin = manager.create_session()["id"]
        async def finish(run_id, status):
            await asyncio.wait_for(manager.tasks[run_id], 60)
            run = manager.run(run_id)
            assert run["status"] == status, run.get("error")

        await finish(manager.start(origin, request), "needs_input")
        assert manager.teams.origin_team(origin) is None
        await finish(manager.start(origin, "Friday."), "needs_input")
        pending = manager.pending_input(manager.session(origin))
        linked = pending["team_question"]
        assert pending["question"] == question and pending["options"] == ["Search", "Mail"]
        team = manager.teams.origin_team(origin)
        assert team == {"id": linked["team_id"], "name": "Notice team"}
        await manager.close()

        manager = make_manager(settings, skills, reply)
        task = manager.teams.task(team["id"], linked["task_id"])
        assert task["id"] == linked["task_id"] and task["profile_id"] == "notice-writer"
        if answer_in_member_chat:
            await finish(manager.start(task["to_session"], "Search.", answer_to=linked["run_id"]), "completed")
            origin_run = manager.run(pending["run_id"])["followup_run_id"]
            assert origin_run is not None
        else:
            origin_run = manager.supplement(origin, pending["run_id"], "reply-1", "Search.")["run_id"]
        await finish(origin_run, "completed")
        assert manager.session(origin)["messages"][-1]["content"].startswith(revised)
        assert manager.teams.origin_team(manager.create_session()["id"]) is None
        await manager.close()

        reopened = make_manager(settings, skills, reply)
        assert reopened.teams.origin_team(origin) == team
        board = reopened.teams.board(team["id"])
        assert len(board["tasks"]) == 4 and not board["pending_questions"]
        tasks = {task["id"]: task for task in board["tasks"]}
        assert receipts["draft"] == linked["task_id"]
        assert tasks[receipts["review"]]["follow_up_of"] == tasks[receipts["correction"]]["follow_up_of"] == receipts["draft"]
        assert tasks[receipts["recheck"]]["follow_up_of"] == receipts["correction"]
        assert tasks[receipts["review"]]["to_session"] != tasks[receipts["draft"]]["to_session"]
        answers = [msg for msg in board["messages"] if msg["kind"] == "operator_answer"]
        assert len(answers) == 1 and answers[0]["content"] == "Search."
        assert reopened.store.run(linked["run_id"])["status"] == "needs_input"
        assert all(task["status"] == "completed" for task in tasks.values())
        assert next(responses, None) is None

    asyncio.run(scenario())


def test_explicit_new_task_does_not_relay_to_waiting_member(settings, skills):
    replacement = "New task: explain the meaning of a maintenance window."

    async def reply(messages, names, config):
        if messages[-1].get("content") == replacement:
            return final("A scheduled period for maintenance.")
        if "Search." in messages[-1].get("content", ""):
            return final("The notice applies to Search.")
        return (tool("delegate_task", role_id="planner", prompt="Plan the notice.") if "delegate_task" in names
                else tool("ask_user", question="Which service?"))

    async def scenario():
        manager = make_manager(settings, skills, reply)
        origin = manager.create_session()["id"]
        first = manager.start(origin, "Have a planner prepare a notice.")
        await manager.tasks[first]
        question = manager.pending_input(manager.session(origin))["team_question"]
        settings.models["demo"].tool_mode = "disabled"
        receipt = manager.supplement(origin, first, "replace-notice", replacement)
        await manager.tasks[receipt["run_id"]]
        assert manager.run(receipt["run_id"])["status"] == "completed"
        assert manager.supplement(origin, first, "replace-notice", replacement) == receipt
        task = manager.teams.task(question["team_id"], question["task_id"])
        assert task["run_id"] == question["run_id"] and task["status"] == "needs_input"
        assert "_input_answer" not in manager.session(origin)["messages"][-2]
        settings.models["demo"].tool_mode = "native"
        answered = manager.start(task["to_session"], "Search.", answer_to=question["run_id"])
        await manager.tasks[answered]
        assert manager.run(answered)["status"] == "completed"
        assert manager.run(first)["followup_run_id"] is None
        assert manager.store.latest_run(origin)["id"] == receipt["run_id"]

    asyncio.run(scenario())


@pytest.mark.parametrize("stop_origin", [False, True])
def test_recover_only_a_waiting_origin_with_the_remaining_answer_budget(settings, skills, monkeypatch, stop_origin):
    calls = []
    async def reply(messages, names, config):
        calls.append("model")
        if "delegate_task" in names:
            return tool("delegate_task", role_id="planner", prompt="Plan a notice.")
        if "Search." in messages[-1].get("content", ""):
            return final("Search will be unavailable.")
        return tool("ask_user", question="Which service?")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        origin = manager.create_session()["id"]
        first = manager.start(origin, "Have the team plan a notice.")
        await manager.tasks[first]
        binding = manager.pending_input(manager.session(origin))["team_question"]
        worker = manager.teams.task(binding["team_id"], binding["task_id"])["to_session"]
        if stop_origin:
            await manager.cancel(first)
            assert manager.run(first)["status"] == "cancelled"
        # Reopen after the worker completion has been persisted but before parent scheduling.
        monkeypatch.setattr(manager, "resume_member_answers", lambda *_: None)
        settings.execution.max_steps = 1
        manager.store.set_approval_mode(origin, "all")
        child = manager.start(worker, "Search.", answer_to=binding["run_id"])
        await manager.tasks[child]
        assert manager.run(child)["status"] == "completed"
        await manager.close()
        reopened = make_manager(settings, skills, reply)
        reopened.store.recover_interrupted()
        reopened.resume_member_answers()
        reopened.resume_member_answers()
        continued = reopened.run(first)["followup_run_id"]
        if stop_origin:
            assert continued is None
        else:
            assert continued and len(reopened.store.runs(origin)) == 2
            await asyncio.wait_for(reopened.tasks[continued], 12)
            assert reopened.run(continued)["error"]["code"] == "step_limit"
        assert len(calls) == 3
    asyncio.run(scenario())


def test_declined_answer_relay_leaves_worker_question_open(settings, skills):
    settings.models["demo"].tool_mode = "json"

    async def reply(messages, names, config):
        operation = ({"name": "delegate_task", "arguments": {"role_id": "planner", "prompt": "Plan the notice."}}
                     if "delegate_task" in names else {"name": "ask_user", "arguments": {"question": "Which service?"}})
        return final(json.dumps({"action": "tool", **operation}))

    async def scenario():
        manager = make_manager(settings, skills, reply)
        origin = manager.create_session()["id"]
        first = manager.start(origin, "Have a planner prepare the notice.")
        await manager.tasks[first]
        question = manager.pending_input(manager.session(origin))["team_question"]
        settings.models["demo"].tool_mode = "disabled"
        with pytest.raises(HarnessError, match="tool-enabled connection"):
            manager.start(origin, "Search.", answer_to=first)
        settings.models["demo"].tool_mode = "json"
        manager.store.set_approval_mode(origin, "all")
        second = manager.start(origin, "Search.", answer_to=first)
        approval = await wait_approval(manager, second)
        assert any(event["type"] == "approval_required" and event["data"]["name"] == "answer_team_question"
                   for event in manager.run(second)["events"])
        manager.decide(second, approval, False)
        await manager.tasks[second]
        assert manager.run(second)["error"]["code"] == "approval_denied"
        task = manager.teams.task(question["team_id"], question["task_id"])
        assert task["run_id"] == question["run_id"] and task["status"] == "needs_input"

    asyncio.run(scenario())
