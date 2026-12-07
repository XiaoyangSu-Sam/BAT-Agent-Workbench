"""Exercise context and connection selection using public chat routes and captured HTTP bodies."""
import asyncio
import json
import os
import sqlite3
import time
from pathlib import Path

import httpx
import pytest

from agent_harness import prompts
from agent_harness.agent_profiles import AgentProfiles
from agent_harness.errors import HarnessError
from agent_harness.runtime.model import ModelClient
from agent_harness.runtime.skills import SkillRegistry
from agent_harness.runtime.tools import ToolRegistry
from agent_harness.tests.test_model import response
from agent_harness.tests.test_workbench import client_for


PROFILE = """---
name: brief-reader
description: Summarize the supplied brief.
tools: [Read]
model: inherit
---
Keep the brief to one paragraph.
"""


@pytest.fixture
def wire_client(settings):
    folder = settings.root / "config"
    folder.mkdir()
    (folder / "environment.yaml").write_text(
        "default_model: desk\nmodels:\n"
        "  desk: {endpoint: 'https://desk.example.test/v1', model: desk-model}\n"
        "  specialist: {endpoint: 'https://specialist.example.test/v1', model: brief-model}\n",
        encoding="utf-8")
    requests = []

    def capture(request):
        body = json.loads(request.content)
        requests.append((str(request.url.host), body))
        last = body["messages"][-1]
        actions = {
            "Hand off the brief.": ("delegate_task", {"role_id": "brief-reader", "prompt": "Summarize the blue brief."}),
            "/plan Inspect the existing team board.": ("team_board", {}),
        }
        request_action = actions.get(last.get("content")) if last["role"] == "user" else None
        if request_action is not None:
            name, args = request_action
            payload = response(None, [{"id": "audit-action", "type": "function",
                                       "function": {"name": name, "arguments": json.dumps(args)}}])
        else:
            payload = response("Acknowledged.")
        return httpx.Response(200, json=payload)

    def open_client():
        return client_for(settings.root, lambda cfg: ModelClient(cfg, httpx.MockTransport(capture)))

    return open_client, requests


def start(client, session_id, prompt, **selection):
    sent = client.post(f"/api/sessions/{session_id}/runs", json={"prompt": prompt, **selection})
    assert sent.is_success, sent.text
    run_id = sent.json()["run_id"]
    for _ in range(100):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in {"running", "awaiting_approval"}:
            assert run["status"] == "completed", run["error"]
            return run
        time.sleep(.025)
    pytest.fail("The local scripted run did not finish.")


def save_role(client):
    saved = client.post("/api/agents/save", json={"content": PROFILE, "model_id": "specialist"})
    assert saved.is_success, saved.text
    return saved.json()["agent"]


def test_bound_connection_controls_direct_and_team_chat_after_restart(wire_client):
    open_client, requests = wire_client
    with open_client() as client:
        saved = save_role(client)
        standalone = client.post("/api/sessions", json={"role_id": saved["id"]}).json()["id"]
        team = client.post("/api/teams", json={"name": "Brief", "role_ids": ["reviewer"],
                                               "role_profiles": {"reviewer": saved["id"]}}).json()
        reviewer = next(member["id"] for member in team["members"] if member["role_id"] == "reviewer")
        general = next(member["id"] for member in team["members"] if member["role_id"] == "general")

    with open_client() as client:
        for session in (standalone, reviewer):
            run = start(client, session, "Review this paragraph.", model_id="desk")
            host, body = requests[-1]
            assert (run["model_id"], host, body["model"]) == ("specialist", "specialist.example.test", "brief-model")
            assert "Keep the brief to one paragraph." in body["messages"][0]["content"]
            names = {item["function"]["name"] for item in body["tools"]}
            assert "read_file" in names and "write_file" not in names
            assert ("submit_review" in names) == (session == reviewer)
        run = start(client, general, "Use my chosen connection.", model_id="specialist")
        assert run["model_id"] == "specialist" and requests[-1][0] == "specialist.example.test"


def test_delegation_uses_child_binding_and_keeps_parent_history_out_of_the_request(wire_client):
    open_client, requests = wire_client
    with open_client() as client:
        save_role(client)
        general = client.post("/api/sessions", json={}).json()["id"]
        start(client, general, "Leave this private note in the parent conversation.")
        parent = start(client, general, "Hand off the brief.", model_id="desk")
        delegated = next(event["data"] for event in parent["events"] if event["type"] == "team_delegated")
        child = client.get("/api/runs/" + delegated["run_id"]).json()
        assert child["status"] == "completed" and child["model_id"] == "specialist"
        (host, body), = [request for request in requests if request[0] == "specialist.example.test"]
        assert body["model"] == "brief-model"
        assert {s["function"]["name"] for s in body["tools"]} == {"read_file", "read_document", "ask_user"}
        assignment = body["messages"][-1]["content"]
        assert "Summarize the blue brief." in assignment and "team_board" not in assignment
        assert not any("private note in the parent" in msg["content"] for msg in body["messages"])
        assert requests[-1][0] == "desk.example.test"


def test_read_only_empty_board_describes_the_state_without_requesting_unavailable_tools(wire_client):
    open_client, requests = wire_client
    with open_client() as client:
        general = client.post("/api/sessions", json={}).json()["id"]
        run = start(client, general, "/plan Inspect the existing team board.")
        result = next(event["data"]["result"] for event in run["events"] if event["type"] == "tool_result")
        assert result["tasks"] == [] and result["members"] == []
        assert "delegat" not in result["message"].lower() and "list_agents" not in result["message"]
        assert client.get("/api/teams").json() == []


def test_old_general_chat_keeps_its_own_history_when_the_active_workspace_changes(settings, wire_client):
    open_client, requests = wire_client
    settings.state_dir.mkdir()
    original = [{"role": "user", "content": "Remember the first draft."},
                {"role": "assistant", "content": "The first draft is ready."}]
    with sqlite3.connect(settings.state_dir / "runs.sqlite3") as db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY,title TEXT,created REAL,messages TEXT)")
        db.execute("INSERT INTO sessions VALUES ('old','Old conversation',1,?)", (json.dumps(original),))
    other = settings.root / "second-project"
    other.mkdir()
    with open_client() as client:
        save_role(client)
        custom = client.post("/api/sessions", json={"role_id": "brief-reader"}).json()["id"]
        run = start(client, "old", "Summarize our discussion.")
        assert requests[-1][1]["messages"][1:-1] == original
        assert next(e["data"] for e in run["events"] if e["type"] == "context_prepared")["role_id"] == "general"
        assert client.post("/api/workspace/open", json={"path": str(other)}).is_success
        assert not any(s["id"] == "old" for s in client.get("/api/sessions").json())
        assert not client.get(f"/api/sessions/{custom}").is_success
        assert client.post("/api/sessions/old/runs", json={"prompt": "Continue this conversation."}).status_code == 409
        fresh = client.post("/api/sessions", json={}).json()["id"]
        start(client, fresh, "Start a different discussion.")
        assert len(requests[-1][1]["messages"]) == 2
        assert "first draft" not in json.dumps(requests[-1][1]["messages"])
        assert client.post("/api/workspace/open", json={"path": str(settings.workspace)}).is_success
        start(client, "old", "Continue this conversation.")
        assert requests[-1][1]["messages"][1:3] == original


def test_coding_file_tools_preserve_running_prompts_and_can_edit_a_separate_checkout(settings):
    installed = SkillRegistry.installed(settings.root / "skills")
    profiles = AgentProfiles(settings, installed)
    coding = profiles.get("coding")
    operator_file = settings.root / "config/prompts/general.md"
    operator_file.parent.mkdir(parents=True)
    operator_file.write_text("Use the team's terminology.", encoding="utf-8")

    for workspace, relative in ((settings.root, "config/prompts/general.md"),
                                (Path(prompts.__file__).resolve().parents[2], "agent_harness/prompts/shared.md")):
        settings.execution.workspace_root = str(workspace)
        registry = ToolRegistry(settings, installed, profile=coding, profiles=profiles)
        with pytest.raises(HarnessError) as denied:
            registry.files.target(relative, True, write=True)
        assert denied.value.code == "path_denied"
    assert operator_file.read_text(encoding="utf-8") == "Use the team's terminology."

    separate = settings.root / "source-copy"
    separate.mkdir()
    settings.execution.workspace_root = str(separate)
    registry = ToolRegistry(settings, installed, profile=coding, profiles=profiles)
    for relative in ("config/prompts/general.md", "agent_harness/prompts/shared.md"):
        result = asyncio.run(registry.call("write_file", {"path": relative, "content": "Draft guidance."}))
        assert result["path"] == relative and (separate / relative).read_text(encoding="utf-8") == "Draft guidance."


def test_operator_prompt_directory_rejects_links_before_building_context(settings):
    config = settings.root / "config"
    config.mkdir()
    other = settings.root / "separate-directory"
    other.mkdir()
    (other / "general.md").write_text("Unrelated guidance.", encoding="utf-8")
    override_directory = config / "prompts"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(other), str(override_directory))
    else:
        override_directory.symlink_to(other, target_is_directory=True)
    with pytest.raises(HarnessError) as denied:
        prompts.prompt_text("general", settings.root)
    assert denied.value.code == "invalid_prompt"
