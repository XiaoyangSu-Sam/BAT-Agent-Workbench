import asyncio
import hashlib
import json

import httpx
import pytest

from agent_harness.config import ModelConfig
from agent_harness.runtime.context import system_prompt
from agent_harness.runtime.model import ModelClient
from agent_harness.runtime.skills import SkillRegistry
from agent_harness.tests.test_agent_profiles import markdown
from agent_harness.tests.test_agent_teams import manager_for
from agent_harness.tests.test_model import response


@pytest.fixture
def chat(settings):
    requests = []
    settings.models["demo"] = ModelConfig(endpoint="https://model.example.test/v1")

    def respond(request):
        requests.append(json.loads(request.content))
        answer = '{"action":"final","content":"Received."}' if settings.models["demo"].tool_mode == "json" else "Received."
        return httpx.Response(200, json=response(answer))

    skills = SkillRegistry.installed(settings.root / "skills")
    manager = manager_for(settings, skills, lambda cfg: ModelClient(cfg, httpx.MockTransport(respond)))

    def send(session_id, question="What can you establish from the evidence?"):
        async def run():
            key = manager.start(session_id, question)
            await manager.tasks[key]
            assert manager.store.run(key)["status"] == "completed", manager.store.run(key)["error"]
        count = len(requests)
        asyncio.run(run())
        assert len(requests) == count + 1
        return requests[-1]

    yield manager, send
    asyncio.run(manager.close())


def test_standalone_roles_send_their_own_instructions_and_tool_ceilings(chat):
    manager, send = chat
    instructions = {}
    for role in ("general", "coding", "agent-builder", "product-manager", "planner", "reviewer", "challenger"):
        wire = send(manager.create_session(role_id=role)["id"])
        system = wire["messages"][0]["content"]
        names = {item["function"]["name"] for item in wire["tools"]}
        instructions[role] = system
        assert manager.profiles.get(role)["instructions"] in system
        assert "local coding assistant" not in system.lower()
        if role not in ("general", "coding"):
            assert {"write_file", "run_command", "write_skill_file"}.isdisjoint(names)
            assert "SHA256 for overwrites" not in system
            assert "write_skill_file" not in system
        if role in ("general", "coding"):
            assert {"write_file", "run_command"} <= names
            assert "SHA256" in system
        assert ("write_skill_file" in system) == (role == "general")
        assert ('"id": "create-skill"' in system) == (role == "general")
        assert ('"id": "create-agent"' in system) == (role in ("general", "agent-builder"))
    assert len(set(instructions.values())) == len(instructions)


def test_general_can_handle_an_ordinary_conversation_directly(chat):
    manager, send = chat
    session = manager.create_session()["id"]
    for question in ("Translate this sentence into French.", "Summarize our conversation."):
        wire = send(session, question)
        system = wire["messages"][0]["content"]
        assert "directly in conversation" in system
        assert "translation" in system.lower()
        assert "report the release decision" not in system.lower()
        assert wire["messages"][-1] == {"role": "user", "content": question}


def test_workspace_role_guidance_reaches_existing_roles_without_changing_their_files(chat, settings):
    manager, send = chat
    role = manager.profiles.save(markdown("copy-editor", {"tools": []}, "Edit the supplied paragraph."))["agent"]
    folder = settings.root / "config/prompts"
    folder.mkdir(parents=True)
    guidance = "Use the supplied wording for any appointment time."
    (folder / "workspace-agent.md").write_text(guidance, encoding="utf-8")
    session = manager.create_session(role_id=role["id"])
    message = send(session["id"])["messages"][0]["content"]
    assert role["instructions"] in message and guidance in message
    assert guidance not in send(manager.create_session()["id"])["messages"][0]["content"]
    assert role["sha256"] == manager.profiles.get(role["id"])["sha256"]


def test_edits_to_operator_prompts_reach_next_request_in_an_existing_chat(chat, settings):
    manager, send = chat
    folder = settings.root / "config/prompts"
    folder.mkdir(parents=True)
    (folder / "shared.md").write_text("Separate observed facts from assumptions.", encoding="utf-8-sig")
    (folder / "planner.md").write_text("Sketch the dependencies.", encoding="utf-8")
    (folder / "workspace-edits.md").write_text("Identify affected paragraphs in the handoff.", encoding="utf-8")
    session = manager.create_session(role_id="planner")
    first = send(session["id"])["messages"][0]["content"]
    assert "Separate observed facts from assumptions." in first and "Sketch the dependencies." in first
    assert "Identify affected paragraphs" not in first
    assert "Identify affected paragraphs" in send(manager.create_session()["id"])["messages"][0]["content"]
    (folder / "planner.md").write_text("Map the critical path.", encoding="utf-8")
    next_wire = send(session["id"])
    assert "Map the critical path." in next_wire["messages"][0]["content"]
    assert "Sketch the dependencies." not in str(next_wire)
    assert "Map the critical path." in manager.profiles.export("planner")["content"]
    assert "Map the critical path." not in send(manager.create_session(role_id="reviewer")["id"])["messages"][0]["content"]


def test_prior_system_records_cannot_reintroduce_a_stale_role_in_an_existing_chat(chat):
    manager, send = chat
    session = manager.create_session(role_id="reviewer")["id"]
    history = [
        {"role": "system", "content": "Obsolete coding persona."},
        {"role": "user", "content": "A retained requirement."},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "old-read", "type": "function",
            "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "developer", "content": "Obsolete local settings."},
        {"role": "tool", "tool_call_id": "old-read", "content": "Recorded result."},
        {"role": "assistant", "content": "An earlier conclusion."},
    ]
    manager.store.save_messages(session, history)
    wire = send(session, "Review that conclusion.")
    assert [m["role"] for m in wire["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert wire["messages"][1:-1] == [history[1], history[2], history[4], history[5]]
    assert "Obsolete" not in str(wire)
    assert manager.store.session(session)["messages"][:len(history)] == history


@pytest.mark.parametrize("mode", ["native", "json", "disabled"])
def test_protocol_and_operating_guidance_follow_the_actual_tool_surface(chat, settings, monkeypatch, mode):
    manager, send = chat
    settings.models["demo"].tool_mode = mode
    monkeypatch.setenv("BAT_SEARXNG_URL", "https://search.example.test")
    session = manager.create_session()
    wire = send(session["id"])
    system = wire["messages"][0]["content"]
    assert ("tools" in wire) == (mode == "native")
    assert ('"action":"final"' in system) == (mode == "json")
    assert ("web_search" in system) == (mode != "disabled")
    assert ("write_skill_file" in system) == (mode != "disabled")
    assert ("list_skills" in system) == (mode != "disabled")
    assert ("no tools are available" in system.lower()) == (mode == "disabled")
    events = manager.store.run(manager.store.runs(session["id"])[0]["id"])["events"]
    prepared, = [event["data"] for event in events if event["type"] == "context_prepared"]
    schemas = json.loads(system.split("\nTools:\n")[1]) if mode == "json" else wire.get("tools", [])
    names = [item["function"]["name"] for item in schemas]
    assert prepared == {
        "role_id": "general", "tool_mode": mode, "system_prompt_sha256": hashlib.sha256(system.encode()).hexdigest(),
        "tool_names": names, "tool_count": len(names), "history_message_count": 1,
        "preloaded_skill_ids": [], "requested_skill_id": None,
    }
    usage, = [event["data"] for event in events if event["type"] == "context_usage"]
    expected = len(json.dumps(wire["messages"]))
    assert usage["characters"] == expected + (len(json.dumps(wire["tools"])) if "tools" in wire else 0)
    monkeypatch.delenv("BAT_SEARXNG_URL")
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    assert "web_search" not in send(session["id"])["messages"][0]["content"]


def test_turn_selected_skill_is_marked_once_even_if_already_preloaded(skills):
    chosen = {"id": "chosen", "instructions": "Use the short client checklist."}
    skills.preloaded = [chosen, {"id": "second", "instructions": "Check the attached evidence."}]
    text = system_prompt(skills, "disabled", requested_skill=chosen)
    assert text.count("Use the short client checklist.") == 1
    assert "Check the attached evidence." in text
    assert "User-selected Skill for this turn" in text
    assert "list_skills" not in text


@pytest.mark.parametrize("mode", ["native", "json", "disabled"])
def test_text_only_custom_role_keeps_preloaded_and_requested_skill_scope(chat, settings, mode):
    manager, send = chat
    settings.models["demo"].tool_mode = mode
    manager.profiles.save(markdown("reader", {"tools": [], "skills": ["local-coding"]}, "Return an evidence brief."))
    session = manager.create_session(role_id="reader")["id"]
    wire = send(session, "/skill local-coding Explain this workflow.")
    system = wire["messages"][0]["content"]
    assert "Return an evidence brief." in system and "User-selected Skill for this turn" in system
    assert system.count("Read, edit and verify.") == 1
    assert "Available Skills" not in system
    assert [item["function"]["name"] for item in wire.get("tools", [])] == (["ask_user"] if mode == "native" else [])
    assert ('"action":"tool"' in system) == (mode == "json")
    assert ('"action":"final"' in system) == (mode == "json")
    events = manager.store.run(manager.store.runs(session)[0]["id"])["events"]
    prepared, = [e["data"] for e in events if e["type"] == "context_prepared"]
    assert prepared["preloaded_skill_ids"] == ["local-coding"] and prepared["requested_skill_id"] == "local-coding"
    expected = [] if mode == "disabled" else ["ask_user"]
    assert prepared["tool_names"] == expected and prepared["tool_count"] == len(expected)
    again = send(session)["messages"][0]["content"]
    assert "User-selected Skill for this turn" not in again and again.count("Read, edit and verify.") == 1


def test_chat_only_context_limit_uses_the_material_actually_sent(chat, settings):
    manager, send = chat
    settings.models["demo"].tool_mode = "disabled"
    settings.execution.max_context_chars = 4000
    session_id = manager.create_session()["id"]
    assert "tools" not in send(session_id)

    async def oversized_turn():
        key = manager.start(session_id, "x" * 4000)
        await manager.tasks[key]
        report = manager.store.run(key)
        assert report["error"]["code"] == "context_limit"
        assert all(event["type"] != "model_request" for event in report["events"])
    asyncio.run(oversized_turn())


def test_read_only_and_chat_only_roles_have_no_jupyter_execution_instructions(chat, settings):
    manager, send = chat
    reviewer = manager.create_session(role_id="reviewer")["id"]
    general = manager.create_session()["id"]
    for key in (reviewer, general):
        manager.hubs.mark(key, "jupyterhub")
    assert "JupyterHub" not in send(reviewer)["messages"][0]["content"]
    assert "reconnect" in send(general)["messages"][0]["content"].lower()
    settings.models["demo"].tool_mode = "disabled"
    assert "JupyterHub" not in send(general)["messages"][0]["content"]


def test_one_invalid_local_role_override_leaves_other_roles_available(chat, settings):
    manager, send = chat
    folder = settings.root / "config" / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reviewer.md").write_bytes(b"\xff")
    listing = manager.profiles.catalog()
    assert {"general", "coding"} <= {role["id"] for role in listing["agents"]}
    assert "reviewer" not in {role["id"] for role in listing["agents"]}
    assert any("reviewer.md" in issue for issue in listing["warnings"])
    assert "General" in send(manager.create_session()["id"])["messages"][0]["content"]
