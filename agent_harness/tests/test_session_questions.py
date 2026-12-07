import asyncio
import json

import pytest

from agent_harness.tests.test_goals import make_manager, tool


@pytest.mark.parametrize("mode", ["native", "json"])
def test_agent_can_request_input_before_any_failed_tool(settings, skills, mode):
    settings.models["demo"].tool_mode = mode
    objective = "Create a comparison using my preferred reporting period."
    question = "Which reporting period should I use?"

    async def reply(messages, names, config):
        assert "ask_user" in names
        if mode == "json":
            return {"role": "assistant", "content": json.dumps({
                "action": "tool", "name": "ask_user", "arguments": {"question": question}})}
        return tool("ask_user", question=question)

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, objective)
        await manager.tasks[rid]
        run = manager.run(rid)
        assert run["status"] == "needs_input", run["error"]
        last = manager.store.session(sid)["messages"][-1]
        pending = {"question": question, "objective": objective, "run_id": rid, "role_id": "general"}
        assert last["content"] == question and last["_pending_input"] == pending
        assert [e["data"]["question"] for e in run["events"] if e["type"] == "input_requested"] == [question]
        assert not any(e["type"] == "approval_required" for e in run["events"])

    asyncio.run(scenario())


def test_clarification_defers_sibling_actions(settings, skills):
    async def reply(messages, names, config):
        request = tool("write_file", path="choice.txt", content="unconfirmed")
        request["tool_calls"] += tool("ask_user", question="Which target file should I use?")["tool_calls"]
        return request

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session(approval_mode="trusted")["id"]
        rid = manager.start(sid, "Save the agreed decision.")
        await manager.tasks[rid]
        run = manager.run(rid)
        assert run["status"] == "needs_input", run["error"]
        assert not (settings.workspace / "choice.txt").exists()
        event, = [e for e in run["events"] if e["type"] == "input_requested"]
        assert event["data"]["deferred_tools"] == ["write_file"]

    asyncio.run(scenario())


def test_duplicate_and_distinct_parallel_questions_pause_once(settings, skills):
    months = "Which month should I use?"
    currencies = "Which currency should I use?"

    async def reply(messages, names, config):
        request = tool("ask_user", question=months)
        request["tool_calls"] += tool("ask_user", question=months)["tool_calls"]
        request["tool_calls"] += tool("ask_user", question=currencies)["tool_calls"]
        return request

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Prepare the total using my preferences.")
        await manager.tasks[rid]
        assert manager.run(rid)["status"] == "needs_input"
        asked = manager.store.session(sid)["messages"][-1]["_pending_input"]["question"]
        assert asked == months + "\n" + currencies

    asyncio.run(scenario())


@pytest.mark.parametrize(("content", "status"), [
    ("Which fiscal year should I use?", "needs_input"),
    ("The two totals depend on the reporting month.\n\nI need the selection from your cover sheet.\n\n"
     "Could you please confirm which month (April or May) you selected?", "needs_input"),
    ("I cannot complete this because the reporting period is missing.", "needs_input"),
    ("The example question is 'Which fiscal year should I use?'", "completed"),
    ("It is ready. Would you like a summary?", "completed"),
])
def test_chat_only_natural_clarification(settings, skills, content, status):
    settings.models["demo"].tool_mode = "disabled"

    async def reply(messages, names, config):
        assert "ask_user" not in names
        return {"role": "assistant", "content": content}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Use our preferred period.")
        await manager.tasks[rid]
        assert manager.run(rid)["status"] == status
        assert ("_pending_input" in manager.store.session(sid)["messages"][-1]) == (status == "needs_input")
        if "is missing" in content:
            actual = manager.store.session(sid)["messages"][-1]
            assert actual["_pending_input"]["question"] == "Could you provide the reporting period?"
            assert actual["content"].endswith(actual["_pending_input"]["question"])
        if "cover sheet" in content:
            assert manager.store.session(sid)["messages"][-1]["content"] == content

    asyncio.run(scenario())


def test_empty_workspace_asks_for_source_even_if_model_keeps_giving_up(settings, skills):
    async def reply(messages, names, config):
        if not any(message["role"] == "tool" for message in messages):
            return tool("read_file", path="quarterly-budget.txt")
        return {"role": "assistant", "content": "I cannot locate the file."}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Read the current budget.")
        await manager.tasks[rid]
        run = manager.run(rid)
        assert run["status"] == "needs_input", run["error"]
        question = manager.store.session(sid)["messages"][-1]["_pending_input"]["question"]
        assert "quarterly-budget.txt" in question and "?" in question
        assert [e["data"]["name"] for e in run["events"] if e["type"] == "tool_started"] == ["read_file", "list_files"]

    asyncio.run(scenario())


def test_second_question_retains_original_task_and_previously_supplied_answer(settings, skills):
    objective = "Prepare my selected total."
    questions = ["Which month should I use?", "Which currency should I use?"]
    answers = ["Use May.", "Use CAD."]
    requests = []

    async def reply(messages, names, config):
        requests.append(messages[-1]["content"])
        if len(requests) <= len(questions):
            return tool("ask_user", question=questions[len(requests) - 1])
        return {"role": "assistant", "content": "The May total is CAD 531."}

    async def scenario():
        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, objective)
        await manager.tasks[rid]
        for value in answers:
            assert manager.run(rid)["status"] == "needs_input"
            assert manager.pending_input(manager.store.session(sid))["objective"] == objective
            rid = manager.start(sid, value, answer_to=rid)
            await manager.tasks[rid]
        assert manager.run(rid)["status"] == "completed"
        assert all(fact in requests[-1] for fact in [objective, *questions, *answers])

    asyncio.run(scenario())
