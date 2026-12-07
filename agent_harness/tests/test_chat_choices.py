import asyncio
import json

import pytest

from agent_harness.runtime.model import validate_reply
from agent_harness.runtime.task_recovery import direct_question
from agent_harness.tests.test_goals import make_manager, tool


@pytest.mark.parametrize("presentation", ["explanation", "question_first", "question_last"])
def test_question_preserves_the_public_explanation_once(settings, skills, presentation):
    question = "Which region should I use?"
    explanation = "The column order is confirmed."

    async def respond(messages, names, config):
        result = tool("ask_user", question=question, options=["North", "South"])
        result["content"] = {
            "explanation": explanation,
            "question_first": question + "\n\n" + explanation,
            "question_last": explanation + "\n\n" + question,
        }[presentation]
        result["_reasoning"] = "Private scratch work."
        return result

    async def scenario():
        manager = make_manager(settings, skills, respond)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Prepare the regional report.")
        await manager.tasks[rid]
        transcript = manager.store.session(sid)["messages"][-1]
        event, = [e["data"] for e in manager.run(rid)["events"] if e["type"] == "assistant"]
        assert event["content"] == transcript["content"] == explanation + "\n\n" + question
        assert event["pending_input"]["question"] == question

    asyncio.run(scenario())


def test_plain_choice_list_needs_input_when_the_user_reply_is_a_prerequisite():
    options = "Would you like to select:\n- April\n- May"
    required = options + "\n\nPlease reply with your choice so I can calculate the total for that month."
    assert direct_question("The reporting month determines the total.\n\n" + required) == required
    assert direct_question("The total is 417.\n\n" + options + "\n\nAnother view is optional.") == ""


@pytest.mark.parametrize("mode", ["native", "json"])
def test_question_choices_survive_reload_and_allow_an_unlisted_answer(settings, skills, mode):
    settings.models["demo"].tool_mode = mode
    question = "Which format should I use?"
    options = ["Monthly", "Weekly"]
    followups = ["Show the reporting dates."]

    async def respond(messages, names, config):
        if "Daily instead." in messages[-1]["content"]:
            content = "The report will use daily intervals."
            return {"role": "assistant", "content": json.dumps({"action": "final", "content": content})
                    if mode == "json" else content}
        args = {"question": question, "options": options, "follow_up_suggestions": followups}
        if mode == "json":
            return {"role": "assistant", "content": json.dumps({"action": "tool", "name": "ask_user", "arguments": args})}
        return tool("ask_user", **args)

    async def scenario():
        manager = make_manager(settings, skills, respond)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Prepare the interval report.")
        await manager.tasks[rid]
        run = manager.run(rid)
        assert run["status"] == "needs_input", run["error"]
        pending = manager.pending_input(manager.store.session(sid))
        assert pending["options"] == options
        assert pending["follow_up_suggestions"] == followups
        assistant, = [event["data"] for event in run["events"] if event["type"] == "assistant"]
        assert assistant["pending_input"] == pending
        requested, = [event["data"] for event in run["events"] if event["type"] == "input_requested"]
        assert requested["options"] == options
        assert requested["follow_up_suggestions"] == followups
        resumed = manager.start(sid, "Daily instead.", answer_to=rid)
        await manager.tasks[resumed]
        assert manager.run(resumed)["status"] == "completed"
        reopened = manager.store.session(sid)
        assert manager.pending_input(reopened) is None
        assert reopened["messages"][-2]["_input_answer"]["follow_up_suggestions"] == followups

    asyncio.run(scenario())


def test_parallel_questions_do_not_mix_response_choices(settings, skills):
    async def respond(messages, names, config):
        first = tool("ask_user", question="Which month should I use?", options=["April", "May"],
                     follow_up_suggestions=["Review that month."])
        first["tool_calls"] += tool("ask_user", question="Which unit should I use?", options=["Units", "Cases"])["tool_calls"]
        return first

    async def scenario():
        manager = make_manager(settings, skills, respond)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Prepare the sales report.")
        await manager.tasks[rid]
        assert manager.run(rid)["status"] == "needs_input"
        pending = manager.pending_input(manager.store.session(sid))
        assert pending["question"] == "Which month should I use?\nWhich unit should I use?"
        assert "options" not in pending
        assert "follow_up_suggestions" not in pending

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["native", "json"])
def test_completed_answer_carries_explicit_followups_only(settings, skills, mode):
    settings.models["demo"].tool_mode = mode
    content = "Revenue rose 10%."
    suggestions = ["Break this down by month.", "Compare the two regions."]

    async def respond(messages, names, config):
        continued = messages[-1]["content"] == suggestions[0]
        answer = {"content": "April led the increase." if continued else content}
        if not continued:
            answer["suggestions"] = [" Break this down by month. ", "", suggestions[0], None, suggestions[1]]
        if mode == "json":
            answer = {"content": json.dumps({"action": "final", **answer})}
        return validate_reply({"choices": [{"finish_reason": "stop", "message": {"role": "assistant", **answer}}]})

    async def scenario():
        manager = make_manager(settings, skills, respond)
        sid = manager.create_session()["id"]
        rid = manager.start(sid, "Summarize revenue.")
        await manager.tasks[rid]
        run = manager.run(rid)
        assert run["status"] == "completed", run["error"]
        session = manager.store.session(sid)
        last = session["messages"][-1]
        assert last["content"] == content and last.get("_suggestions") == suggestions
        event, = [e["data"] for e in run["events"] if e["type"] == "assistant"]
        assert event["suggestions"] == suggestions
        assert manager.pending_input(session) is None
        rid = manager.start(sid, suggestions[0])
        await manager.tasks[rid]
        session = manager.store.session(sid)
        assert "_input_answer" not in session["messages"][-2]
        assert "_suggestions" not in session["messages"][-1]

    asyncio.run(scenario())
