"""Exercise workspace agents through Agentlab's session API and a loopback Chat Completions server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_harness.tests.test_agent_teams import tool
from agent_harness.tests.test_context_compaction import events
from agent_harness.tests.test_hub_runtime import wait_status
from agent_harness.tests.test_model import response
from agent_harness.tests.test_workbench import client_for


CLAUDE = ".claude/agents/notes-guide.md"
COPILOT = ".github/agents/ledger-reader.md"
CODEX = ".codex/agents/editor.toml"
GITHUB_ALIAS = ".github/agent.md"
SKILL_TEXT = "Cross-check the source against the violet reference card."
WRITE_TEST = "Try writing a scratch result."


@pytest.fixture
def native_sources(settings):
    sources = {
        CLAUDE: "---\nname: notes-guide\ndescription: Review project notes.\ntools: [Read, Skill]\n"
                "skills: [Field notes]\n---\nReport the project notes in chronological order.\n",
        COPILOT: "---\nname: Ledger Reader\ndescription: Inspect the ledger.\ntools: [read]\n"
                 "target: vscode\nmetadata:\n  owner: ledger-team\n---\nGroup the ledger by category.\n",
        CODEX: '# Preserve this host comment.\nname = "table_editor"\ndescription = "Edit project tables."\n'
               'sandbox_mode = "workspace-write"\nmodel_reasoning_effort = "low"\n'
               'developer_instructions = "Check the table totals before editing."\n',
        GITHUB_ALIAS: "---\nname: Inbox notes\ndescription: Explain the inbox.\ntools: []\n---\n"
                      "Write the inbox digest in date order.\n",
        ".github/skills/reference-cards/SKILL.md": "---\nname: Field notes\ndescription: Verify references.\n"
                                                   f"---\n{SKILL_TEXT}\n",
    }
    for path, content in sources.items():
        file = settings.workspace / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode("utf-8"))
    return sources


@pytest.fixture
def wire_requests(monkeypatch):
    captured = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/v1/chat/completions":
                return self.send_error(404)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captured.append(body)
            if body["messages"][-1] == {"role": "user", "content": WRITE_TEST}:
                calls = tool("write_file", path="scratch-result.txt", content="changed")["tool_calls"]
                reply = response(None, calls)
            else:
                reply = response("Received.")
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        monkeypatch.setenv("LLM_ENDPOINT", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setenv("LLM_MODEL", "fixture-chat")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield captured
        finally:
            server.shutdown()
            worker.join()


def send(client, session_id, prompt, *, expected_status="completed"):
    started = client.post(f"/api/sessions/{session_id}/runs", json={"prompt": prompt})
    assert started.status_code == 200, started.text
    report = wait_status(client, "/api/runs/" + started.json()["run_id"], "completed", "failed", "blocked", "needs_input")
    assert report["status"] == expected_status, report["error"]
    return report


def test_each_native_definition_routes_its_own_prompt_tools_and_named_skills(settings, native_sources, wire_requests):
    expected = {
        CLAUDE: ("Report the project notes in chronological order.",
                 {"read_document", "read_file", "list_skills", "read_skill", "read_skill_resource"}),
        COPILOT: ("Group the ledger by category.", {"read_document", "read_file"}),
        CODEX: ("Check the table totals before editing.",
                {"read_document", "read_file", "list_files", "search_files", "write_file", "edit_file"}),
        GITHUB_ALIAS: ("Write the inbox digest in date order.", set()),
    }
    with client_for(settings.root) as client:
        catalog = client.get("/api/agents").json()
        role_ids = {a["source_path"]: a["id"] for a in catalog["agents"] if not a["builtin"]}
        assert set(expected) <= role_ids.keys(), catalog["warnings"]
        for path, (instructions, tool_names) in expected.items():
            session = client.post("/api/sessions", json={"role_id": role_ids[path]}).json()
            before = len(wire_requests)
            report = send(client, session["id"], "Review the materials.")
            assert len(wire_requests) == before + 1
            wire = wire_requests[-1]
            system, = [m["content"] for m in wire["messages"] if m["role"] == "system"]
            assert instructions in system
            assert all(other not in system for other, _ in expected.values() if other != instructions)
            assert system.count(SKILL_TEXT) == (1 if path == CLAUDE else 0)
            assert {item["function"]["name"] for item in wire.get("tools", [])} == tool_names | {"ask_user"}
            context, = events(report, "context_prepared")
            assert session["role_id"] == context["role_id"] == role_ids[path]
            assert context["preloaded_skill_ids"] == (["reference-cards"] if path == CLAUDE else [])


def test_builtin_chat_uses_local_prompt_edit_on_its_next_request(settings, wire_requests):
    with client_for(settings.root) as client:
        session = client.post("/api/sessions", json={"role_id": "reviewer"}).json()
        opened = client.get("/api/agents/reviewer/source").json()
        marker = "Check the local evidence receipt for this review."
        changed = client.post("/api/agents/reviewer/source", json={
            "content": opened["content"] + "\n" + marker, "workspace": opened["workspace"],
            "source_path": opened["source_path"], "expected_sha256": opened["sha256"],
        })
        assert changed.status_code == 200, changed.text
        report = send(client, session["id"], "Review the material.")
        system, = [m["content"] for m in wire_requests[-1]["messages"] if m["role"] == "system"]
        assert marker in system
        context, = events(report, "context_prepared")
        names = {tool["function"]["name"] for tool in wire_requests[-1]["tools"]}
        assert context["role_id"] == "reviewer" and set(context["tool_names"]) == names
        assert "read_file" in names and "write_file" not in names


def test_reopened_copilot_chat_uses_current_file_and_denies_a_write_tool(settings, native_sources, wire_requests):
    with client_for(settings.root) as client:
        created = client.post("/api/sessions", json={"role_id": "ledger-reader", "approval_mode": "trusted"})
        assert created.status_code == 200, created.text
        session = created.json()["id"]
        send(client, session, "Review the initial ledger.")
        assert "Group the ledger by category." in wire_requests[-1]["messages"][0]["content"]

    source = settings.workspace / COPILOT
    source.write_bytes(native_sources[COPILOT].replace("by category", "by transaction date").encode("utf-8"))
    with client_for(settings.root) as reopened:
        assert reopened.get(f"/api/sessions/{session}").json()["role_id"] == "ledger-reader"
        report = send(reopened, session, WRITE_TEST, expected_status="blocked")
        assert report["error"]["code"] == "task_blocked"
        answer = reopened.get(f"/api/sessions/{session}").json()["messages"][-1]
        assert answer["role"] == "assistant" and answer["content"] == report["error"]["message"]
        assert "write_file" in answer["content"]
        wire = wire_requests[-1]
        system = wire["messages"][0]["content"]
        assert "Group the ledger by transaction date." in system and "Group the ledger by category." not in system
        assert {"role": "user", "content": "Review the initial ledger."} in wire["messages"]
        assert {item["function"]["name"] for item in wire["tools"]} == {"read_document", "read_file", "ask_user"}
        result, = events(report, "tool_result")
        assert result["name"] == "write_file" and result["error"]["code"] == "unknown_tool"
        assert json.loads(wire["messages"][-1]["content"])["ok"] is False
        assert not (settings.workspace / "scratch-result.txt").exists()
