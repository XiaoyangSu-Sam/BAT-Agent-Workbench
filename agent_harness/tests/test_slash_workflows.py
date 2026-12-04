"""Exercise user-entered commands through the same sessions and tool dispatcher as chat."""
import json
import time

import pytest

from agent_harness.config import ModelConfig
from agent_harness.tests.test_workbench import client_for


def demo(client, mode="native"):
    settings = client.app.state.settings
    settings.models = {"demo": ModelConfig(provider="fake", tool_mode=mode)}
    settings.default_model = "demo"
    settings.execution.approval_mode = "trusted"


def complete(client, session, prompt):
    response = client.post(f"/api/sessions/{session}/runs", json={"prompt": prompt})
    assert response.is_success, response.text
    return wait_for_run(client, response.json()["run_id"])


def wait_for_run(client, key):
    for _ in range(200):
        run = client.get("/api/runs/" + key).json()
        if run["status"] not in {"running", "awaiting_approval"}:
            assert run["status"] == "completed", run
            return run
        time.sleep(.025)
    raise AssertionError("The scripted run did not finish.")


def test_product_feedback_stays_with_the_original_chat(settings):
    wording = "When I finish the handover, remind Riley to review it."
    fields = {"category": "missing_capability", "title": "Remind the handover reviewer",
              "expected": "Completing the handover prompts Riley to review it.",
              "observed": "The colleague reported seeing no reminder after handover.",
              "retry_prompt": wording}

    class Builder:
        def __init__(self, _):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            if messages[-1]["role"] == "tool":
                return {"role": "assistant", "content": "Done."}
            if messages[-1]["content"] != "/feedback":
                assert all(item["function"]["name"] != "draft_product_feedback" for item in schemas)
                return {"role": "assistant", "content": "I did not see a reminder configured for this handover."}
            assert [item["function"]["name"] for item in schemas] == ["draft_product_feedback"]
            call = {"name": "draft_product_feedback", "arguments": json.dumps(fields)}
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": call_id, "type": "function", "function": call} for call_id in ("draft", "repeat")]}

    with client_for(settings.root, Builder) as client:
        demo(client)
        session = client.post("/api/sessions", json={"role_id": "agent-builder"}).json()["id"]
        complete(client, session, wording)
        run = complete(client, session, "/feedback")
        [receipt] = [event["data"] for event in run["events"] if event["type"] == "product_feedback_draft"]
        assert receipt["original_wording"] == wording
        report = client.get(receipt["download_url"])
        assert report.is_success and 'attachment;' in report.headers["content-disposition"]
        assert all(text in report.text for text in (wording, fields["expected"], fields["observed"], "Missing capability"))
        transcript = client.get(f"/api/sessions/{session}").json()["messages"]
        assert any(receipt["download_url"] in (item.get("content") or "") for item in transcript if item["role"] == "tool")
        assert "draft saved" in transcript[-1]["content"]
        assert run["change_receipt"]["files"] == []


def test_composer_skill_applies_to_one_chat_only_turn_and_rejects_unbound_skills(settings):
    received = []

    class ChatModel:
        def __init__(self, _):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            assert not schemas and not tools
            received.append(messages[0]["content"])
            return {"role": "assistant", "content": "Received."}

    with client_for(settings.root, ChatModel) as client:
        demo(client, "disabled")
        response = client.post("/api/agents/save", json={"content": "---\nname: translator\n"
            "description: Translate sentences.\ntools: []\nskills: [local-coding]\n"
            "x-bat-skill-load: {local-coding: on-demand}\n---\nTranslate the text."})
        assert response.is_success, response.text
        session = client.post("/api/sessions", json={"role_id": "translator"}).json()["id"]
        endpoint = f"/api/sessions/{session}/runs"
        rejected = client.post(endpoint, json={"prompt": "Translate", "selected_skills": ["create-agent"]})
        assert not rejected.is_success
        chosen = client.post(endpoint, json={"prompt": "Translate", "selected_skills": ["local-coding", "local-coding"]})
        assert chosen.is_success, chosen.text
        run = wait_for_run(client, chosen.json()["run_id"])
        evidence = next(event["data"] for event in run["events"] if event["type"] == "skill_model_input")
        [entry] = evidence["skills"]
        assert (evidence["step"], entry["id"], entry["source"]) == (1, "local-coding", "user_selection")
        complete(client, session, "Translate this too.")
        assert received[0].count("Read, edit and verify.") == 1
        assert "Read, edit and verify." not in received[1]


def test_only_the_model_request_after_a_skill_read_contains_its_body(settings):
    class SkillModel:
        def __init__(self, _):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            self.step += 1
            assert "Read, edit and verify." not in messages[0]["content"]
            if self.step == 1:
                return {"role": "assistant", "content": None, "tool_calls": [{"id": "skill-read", "type": "function",
                        "function": {"name": "read_skill", "arguments": '{"skill_id":"local-coding"}'}}]}
            assert any("Read, edit and verify." in (message.get("content") or "") for message in messages[1:])
            return {"role": "assistant", "content": "Read the manual."}

    with client_for(settings.root, SkillModel) as client:
        demo(client)
        response = client.post("/api/agents/save", json={"content": "---\nname: debugger\n"
            "description: Diagnose failing tests.\ntools: [Skill]\nskills: [local-coding]\n"
            "x-bat-skill-load: {local-coding: on-demand}\n---\nUse the manual when debugging."})
        assert response.is_success, response.text
        session = client.post("/api/sessions", json={"role_id": "debugger"}).json()["id"]
        run = complete(client, session, "Investigate the failing test.")
        [model_input] = [event for event in run["events"] if event["type"] == "skill_model_input"]
        [retained] = model_input["data"]["skills"]
        read = next(event for event in run["events"] if event["type"] == "tool_result")
        assert model_input["data"]["step"] == 2 and model_input["seq"] > read["seq"]
        assert retained["source"] == "tool_read" and retained["sha256"] == read["data"]["result"]["sha256"]


def test_custom_writer_opens_a_saved_checklist_and_keeps_questions_read_only(settings):
    class DraftModel:
        def __init__(self, _):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            available = {item["function"]["name"] for item in schemas}
            prompt = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            if prompt.startswith("Who can approve"):
                assert "save_request_checklist" not in available
                return {"role": "assistant", "content": "The policy requires a manager."}
            if self.step == 0:
                name, arguments = "search_knowledge", {"query": "manager"}
            elif self.step == 1:
                source = json.loads(messages[-1]["content"])["result"]["matches"][0]["source"]
                name = "save_request_checklist"
                arguments = {"title": "Inventory access", "items": [{"source": source, "response": ""}]}
            else:
                return {"role": "assistant", "content": "The draft is ready."}
            self.step += 1
            assert name in available
            return {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": str(self.step),
                    "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    (settings.workspace / "access-policy.txt").write_text("A manager must approve access.", encoding="utf-8")
    with client_for(settings.root, DraftModel) as client:
        demo(client)
        assert client.post("/api/knowledge/documents", json={"path": "access-policy.txt"}).is_success
        profile = client.post("/api/agents/save", json={"content": "---\nname: inventory-helper\n"
            "description: Help with access requests.\ntools: []\nx-bat-request-grants: [checklist-draft]\n"
            "---\nFollow the workspace policy."})
        assert profile.is_success, profile.text
        session = client.post("/api/sessions", json={"role_id": "inventory-helper"}).json()["id"]
        commands = client.get("/api/commands", params={"session_id": session}).json()["commands"]
        assert "/draft-request" in {command["command"] for command in commands}
        run = complete(client, session, "/draft-request Save a checklist for view-only inventory access as `inventory.html`.")
        started = next(event["data"] for event in run["events"] if event["type"] == "run_started")
        assert started["role_id"] == "inventory-helper"
        assert started["profile_sha256"] == profile.json()["agent"]["sha256"]
        receipt = next(event["data"] for event in run["events"] if event["data"].get("request_downloads"))
        download = client.get(receipt["request_downloads"][0])
        assert download.is_success and "A manager must approve access." in download.text
        assert "revision 1" in receipt["content"]
        assert "Workspace file not saved: `inventory.html`" in receipt["content"]
        assert not (settings.workspace / "inventory.html").exists()
        complete(client, session, "Who can approve this request?")
        assert len(client.get("/api/request-checklists").json()["checklists"]) == 1

        trial = client.post("/api/agents/inventory-helper/trial", json={"workspace": str(settings.workspace),
            "expected_sha256": profile.json()["agent"]["sha256"], "policy_path": "access-policy.txt",
            "prompt": "Save a fictional new checklist for inventory access."})
        assert trial.is_success, trial.text
        run = wait_for_run(client, trial.json()["run_id"])
        receipt = next(event["data"] for event in run["events"] if event["data"].get("request_downloads"))
        trial_download = receipt["request_downloads"][0]
        assert trial_download.startswith("/api/request-trials/" + trial.json()["session_id"] + "/")
        assert "A manager must approve access." in client.get(trial_download).text
        assert len(client.get("/api/request-checklists").json()["checklists"]) == 1
        live_route = "/api/request-checklists/" + trial_download.split("/checklists/")[1]
        assert client.get(live_route).json()["error"]["code"] == "checklist_not_found"


def test_teaching_applies_a_reusable_correction_only_to_the_selected_role(settings):
    source = ("---\nname: inventory-helper\ndescription: Help with access.\ntools: []\n"
              "x-bat-request-grants: [checklist-draft]\n---\nFollow the policy.\n")
    correction = "For future requests, start incomplete draft titles with Pending sign-off."
    followup = "Also keep the policy citation on every new draft."
    corrected = source + "Prefix incomplete new drafts with Pending sign-off.\n"

    class TeachingModel:
        def __init__(self, _):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            assert next(message["content"] for message in messages if message["role"] == "user") == correction
            assert "create_agent" not in {schema["function"]["name"] for schema in schemas}
            latest = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            self.step += 1
            if latest == followup and self.step == 1:
                name, payload = "preview_agent", {"content": corrected + "Cite the policy in every draft.\n"}
                self.step = 2
            elif self.step == 1:
                name, payload = "preview_agent", {"content": source.replace("inventory-helper", "other-helper")}
            elif self.step == 2:
                assert not json.loads(messages[-1]["content"])["ok"]
                name, payload = "preview_agent", {"content": corrected}
            elif self.step == 3:
                name, payload = "save_agent", {"ticket": json.loads(messages[-1]["content"])["result"]["ticket"]}
            else:
                return {"role": "assistant", "content": "Updated the incomplete-draft title rule."}
            return {"role": "assistant", "content": None, "tool_calls": [{"id": str(self.step), "type": "function",
                    "function": {"name": name, "arguments": json.dumps(payload)}}]}

    with client_for(settings.root, TeachingModel) as client:
        demo(client)
        saved = client.post("/api/agents/save", json={"content": source}).json()["agent"]
        payload = {"correction": correction, "workspace": str(settings.workspace), "expected_sha256": saved["sha256"]}
        response = client.post("/api/agents/inventory-helper/teach", json=payload)
        assert response.is_success, response.text
        run = wait_for_run(client, response.json()["run_id"])
        receipt = [event["data"]["content"] for event in run["events"] if event["type"] == "assistant"][-1]
        edited = client.get("/api/agents/inventory-helper").json()
        assert "inventory-helper.md" in receipt and "Pending sign-off" in edited["instructions"]
        assert edited["sha256"] != saved["sha256"] and edited["tools"] == saved["tools"]
        assert client.get("/api/agents/other-helper").json()["error"]["code"] == "unknown_agent"
        assert client.post("/api/agents/inventory-helper/teach", json=payload).status_code == 409
        complete(client, response.json()["session_id"], followup)
        updated = client.get("/api/agents/inventory-helper").json()
        assert "Cite the policy in every draft." in updated["instructions"] and updated["sha256"] != edited["sha256"]


@pytest.mark.parametrize("mode", ["native", "json"])
def test_typing_creation_commands_registers_working_files_in_the_same_chat(settings, mode):
    requests = []

    class Author:
        def __init__(self, config):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            system = messages[0]["content"]
            task = next(v["content"] for v in reversed(messages) if v["role"] == "user" and not v["content"].startswith("TOOL_RESULT"))
            requests.append((task, system))
            args = {}
            name = None
            if task.startswith("/creat skill") and self.step == 0:
                assert "write_skill_file" in system and "create-skill" in system
                name = "write_skill_file"
                args = {"skill_id": "count-changes", "path": "SKILL.md",
                        "content": "---\nname: count-changes\ndescription: Count edits.\n---\nCollect the amber change count."}
            elif task.startswith("/create agent"):
                assert "preview_agent" in system and "create-agent" in system
                if self.step == 1:
                    name, args = "preview_agent", {"content": "---\nname: count-reader\ndescription: Count project changes.\ntools: [Read]\n---\nInspect the count."}
                elif self.step == 2:
                    previous = messages[-1]["content"].removeprefix("TOOL_RESULT ")
                    name, args = "save_agent", {"ticket": json.loads(previous)["result"]["ticket"]}
            self.step += 1
            if mode == "json":
                action = {"action": "tool", "name": name, "arguments": args} if name else {"action": "final", "content": "Done."}
                return {"role": "assistant", "content": json.dumps(action)}
            if name:
                return {"role": "assistant", "content": None, "tool_calls": [{"id": str(self.step), "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)}}]}
            return {"role": "assistant", "content": "Done."}

    with client_for(settings.root, Author) as client:
        demo(client, mode)
        session = client.post("/api/sessions", json={}).json()["id"]
        complete(client, session, "/creat skill Count changes in a diff")
        assert (settings.root / "skills/count-changes/SKILL.md").is_file()
        assert "/count-changes" in [c["command"] for c in client.get("/api/commands", params={"session_id": session}).json()["commands"]]
        creation = complete(client, session, "/create agent Build a read-only count reader.")
        tools = next(e["data"]["tool_names"] for e in creation["events"] if e["type"] == "context_prepared")
        assert {"create_agent", "preview_agent", "save_agent", "read_file", "list_skills"} <= set(tools)
        assert {"delegate_task", "save_request_checklist", "run_command", "write_file"}.isdisjoint(tools)
        assert (settings.workspace / ".claude/agents/count-reader.md").is_file()
        final = [event["data"]["content"] for event in creation["events"] if event["type"] == "assistant"][-1]
        assert ".claude/agents/count-reader.md" in final and "/agent count-reader" in final
        invoked = complete(client, session, "/count-changes Please count this.")
        assert any(e["type"] == "command_selected" and e["data"]["skill_id"] == "count-changes" for e in invoked["events"])
        assert "Collect the amber change count." in requests[-1][1]
        followup = complete(client, session, "Ordinary follow-up.")
        assert any("run_command" in e["data"]["tool_names"] for e in followup["events"] if e["type"] == "context_prepared")
        assert "Collect the amber change count." not in requests[-1][1]
        assert not any("count-reader.md" in e["data"]["content"] for e in followup["events"] if e["type"] == "assistant")
        stored = client.get("/api/sessions/" + session).json()
        assert [m["content"] for m in stored["messages"] if m["role"] == "user"] == [
            "/creat skill Count changes in a diff", "/create agent Build a read-only count reader.",
            "/count-changes Please count this.", "Ordinary follow-up."]


def test_role_visibility_aliases_and_file_paths(settings):
    seen = []
    class Capture:
        def __init__(self, _): pass
        async def complete(self, messages, schemas, emit, tools=True):
            seen.append(messages[0]["content"])
            return {"role": "assistant", "content": "Seen."}
    with client_for(settings.root, Capture) as client:
        demo(client)
        def names(**query):
            response = client.get("/api/commands", params=query)
            assert response.is_success
            return {v["command"] for v in response.json()["commands"]}
        assert {"/create skill", "/create agent", "/plan", "/review", "/local-coding"} <= names(role_id="general")
        assert "/create agent" in names(role_id="agent-builder")
        reader = client.post("/api/sessions", json={"role_id":"reviewer"}).json()["id"]
        assert "/create skill" not in names(session_id=reader)
        for text in ("/create skill x", "/skill create-agent x", "/creat agent x", "/create-skill x"):
            assert not client.post("/api/sessions/"+reader+"/runs", json={"prompt":text}).is_success
        assert client.get("/api/sessions/"+reader).json()["messages"] == []
        complete(client, reader, "/tmp/example.txt is the file I mean.")
        assert all("Turn skill: create-skill" not in text for text in seen)
        assert not client.post("/api/sessions/"+reader+"/runs", json={"prompt":"/skill absent"}).is_success


def test_read_only_modes_restrict_actual_tools_for_one_turn(settings):
    calls = []
    class Observe:
        def __init__(self, _): self.first = True
        async def complete(self, messages, schemas, emit, tools=True):
            allowed = {s["function"]["name"] for s in schemas}
            calls.append((messages[0]["content"], allowed))
            if self.first and "write_file" not in allowed:
                self.first = False
                return {"role":"assistant","content":None,"tool_calls":[{"id":"denied", "type":"function",
                        "function":{"name":"write_file","arguments":json.dumps({"path":"forbidden.txt","content":"unexpected"})}}]}
            return {"role":"assistant","content":"Finished."}
    with client_for(settings.root, Observe) as client:
        demo(client)
        session = client.post("/api/sessions", json={}).json()["id"]
        for name in ("/plan", "/review"):
            result = complete(client, session, name + " Inspect this project.")
            assert "read_file" in calls[-1][1]
            assert not (calls[-1][1] & {"edit_file", "run_command", "save_agent", "delegate_task", "write_file", "install_skills"})
            assert any(e["type"] == "tool_result" and not e["data"]["ok"] for e in result["events"])
        assert not (settings.workspace / "forbidden.txt").exists()
        complete(client, session, "Continue the regular task.")
        assert "write_file" in calls[-1][1]


@pytest.mark.parametrize("mode", ["native", "json"])
def test_explicit_preview_cannot_register_a_role_even_if_the_model_tries(settings, mode):
    class TriesToSave:
        def __init__(self, _):
            self.attempted = False

        async def complete(self, messages, schemas, emit, tools=True):
            if not self.attempted:
                self.attempted = True
                args = {"name": "newsletter-helper", "description": "Shorten text.", "instructions": "Shorten it."}
                if mode == "json":
                    return {"role": "assistant", "content": json.dumps({"action": "tool", "name": "create_agent", "arguments": args})}
                return {"role": "assistant", "content": None, "tool_calls": [{"id": "attempt", "type": "function",
                        "function": {"name": "create_agent", "arguments": json.dumps(args)}}]}
            return {"role": "assistant", "content": '{"action":"final","content":"Draft."}' if mode == "json" else "Draft."}

    with client_for(settings.root, TriesToSave) as client:
        demo(client, mode)
        session = client.post("/api/sessions", json={}).json()["id"]
        for prompt in ("/create agent Preview only: a helper that shortens newsletters.",
                       "/skill create-agent Draft a newsletter helper. Wait for my approval before saving."):
            run = complete(client, session, prompt)
            offered = next(e["data"]["tool_names"] for e in run["events"] if e["type"] == "context_prepared")
            assert "preview_agent" in offered and not {"create_agent", "save_agent"}.intersection(offered)
            assert any(e["type"] == "tool_result" and not e["data"]["ok"] for e in run["events"])
            assert not (settings.workspace / ".claude/agents/newsletter-helper.md").exists()
