"""Named chat commands use the same workspace roles and permissions as ordinary turns."""
import pytest

from agent_harness.tests.test_native_agent_routing import send, wire_requests
from agent_harness.tests.test_workbench import client_for


YAML_ROLE = """name: field-reader
description: Inspect project notes.
system_prompt: Use the violet reading procedure.
tools: [Read, Bash, Skill]
disallowedTools: [Bash]
skills: []
model: inherit
"""


def command(client, sid, prompt, **options):
    return client.post(f"/api/sessions/{sid}/runs", json={"prompt": prompt, **options})


def install_role(client):
    result = client.post("/api/agents/save", json={"format": "yaml", "filename": "reader.yml", "content": YAML_ROLE})
    assert result.status_code == 200, result.text
    return result.json()["agent"]


def test_yaml_previews_and_imports_only_explicit_capabilities(settings):
    with client_for(settings.root) as client:
        role = install_role(client)
        assert role["source_path"] == ".claude/agents/field-reader.md"
        stored = client.get("/api/agents/field-reader").json()
        assert stored["tools"] == ["list_skills", "read_document", "read_file", "read_skill", "read_skill_resource"]
        assert stored["instructions"] == "Use the violet reading procedure."
        data = {"format": "yaml", "content": YAML_ROLE.replace("field-reader", "quiet-reader")
                .replace("system_prompt:", "instructions:").replace("[Read, Bash, Skill]", "[]")}
        quiet = client.post("/api/agents/preview", json=data)
        assert quiet.status_code == 200 and quiet.json()["agent"]["tools"] == []
        for suffix in ("instructions: secondary prompt", "hooks: {}", "tools: [Write]", "other: !!python/name:foo"):
            assert client.post("/api/agents/preview", json={**data, "content": data["content"] + suffix}).status_code == 400


def test_switch_keeps_history_and_routes_new_turn_with_its_real_allowlist(settings, wire_requests):
    with client_for(settings.root) as client:
        role = install_role(client)
        sid = client.post("/api/sessions", json={"role_id": "general"}).json()["id"]
        entries = client.get("/api/commands", params={"session_id": sid}).json()["commands"]
        assert any(e["command"] == "/agent field-reader" and e.get("agent_id") == role["id"] for e in entries)
        assert any(e["command"] == "/agent use" and "agent_id" not in e for e in entries)
        send(client, sid, "Remember the violet notebook.")
        first = client.get(f"/api/sessions/{sid}").json()
        listed = command(client, sid, "/agent list").json()
        assert listed["run_id"] is None and role["id"] in {a["id"] for a in listed["agents"]}
        assert command(client, sid, "/agent status").json()["agent"]["id"] == "general"
        client.app.state.store.set_execution_approval(sid, True)
        changed = command(client, sid, " /AGENT field-reader")
        assert changed.status_code == 200, changed.text
        assert changed.json()["agent"]["id"] == role["id"]
        active = client.get(f"/api/sessions/{sid}").json()
        assert active["role_id"] == role["id"] and active["messages"] == first["messages"]
        assert not active["allow_all_execution"]
        assert len(wire_requests) == 1
        late = command(client, sid, "Using the old picker", expected_role_id="general")
        assert late.status_code == 409
        send(client, sid, "Read my earlier note.")
        turn = wire_requests[-1]
        assert "violet reading procedure" in turn["messages"][0]["content"]
        assert any(m["content"] == "Remember the violet notebook." for m in turn["messages"])
        assert {t["function"]["name"] for t in turn["tools"]} == set(role["tools"]) | {"ask_user"}
        assert command(client, sid, "/agent missing").status_code == 400
        assert command(client, sid, "/agent general extra words").status_code == 400
        assert len(wire_requests) == 2
        previous = client.get(f"/api/sessions/{sid}").json()["messages"]
        restored = command(client, sid, "/agent use general", expected_role_id=role["id"])
        assert restored.is_success and restored.json()["agent"]["id"] == "general"
        assert client.get(f"/api/sessions/{sid}").json()["messages"] == previous
        assert len(wire_requests) == 2
        run = send(client, sid, "Continue with both notes.")
        context = next(e["data"] for e in run["events"] if e["type"] == "context_prepared")
        assert context["role_id"] == "general" and "write_file" in context["tool_names"]
        assert "violet reading procedure" not in wire_requests[-1]["messages"][0]["content"]
        assert [m["content"] for m in wire_requests[-1]["messages"] if m["role"] == "user"] == [
            "Remember the violet notebook.", "Read my earlier note.", "Continue with both notes."]


@pytest.mark.parametrize("extension", [".yaml", ".yml"])
def test_yaml_discovered_in_workspace_binds_without_rewriting_native_fields(settings, extension):
    directory = settings.workspace / ".claude/agents"
    directory.mkdir(parents=True)
    path = directory / ("field-reader" + extension)
    original = YAML_ROLE.replace("skills: []\n", "")
    path.write_bytes(original.encode())
    with client_for(settings.root) as client:
        source = client.get("/api/agents/field-reader/source").json()
        assert source["format"] == "yaml" and source["source_path"].endswith(extension)
        sid = client.post("/api/sessions", json={"role_id": "field-reader"}).json()["id"]
        assert command(client, sid, "/agent bind code-review").json()["agent"]["skills"] == ["code-review"]
        bindings = path.read_bytes().decode().splitlines()
        assert any(line.startswith("x-bat-skill-load:") and "on-demand" in line for line in bindings)
        assert [line for line in bindings if not line.startswith(("skills:", "x-bat-skill-load:"))] == original.splitlines()


def test_binding_updates_the_active_personal_profile_and_preserves_its_other_fields(settings, wire_requests):
    directory = settings.workspace / ".claude/agents"
    directory.mkdir(parents=True)
    definition = ("---\n# native comment\nname: field-reader\ndescription: Inspect notes.\ntools: [Read]\n"
                  "disallowedTools: [Bash]\nskills:\n  - local-coding\n# Keep this comment.\n"
                  "model: inherit\n---\nRead the notebook.\n")
    path = directory / "field-reader.md"
    path.write_bytes(b"\xef\xbb\xbf" + definition.replace("\n", "\r\n").encode())
    with client_for(settings.root) as client:
        sid = client.post("/api/sessions", json={"role_id": "field-reader"}).json()["id"]
        assert command(client, sid, "/agent bind missing").status_code == 400
        result = command(client, sid, "/agent bind code-review")
        assert result.status_code == 200, result.text
        assert result.json()["agent"]["skills"] == ["local-coding", "code-review"]
        saved = path.read_bytes()
        assert saved.startswith(b"\xef\xbb\xbf---\r\n# native comment\r\n")
        assert b"# Keep this comment.\r\nmodel: inherit" in saved and b"disallowedTools: [Bash]" in saved
        assert command(client, sid, "/agent bind code-review").is_success and path.read_bytes() == saved
        another = client.post("/api/sessions", json={"role_id": "field-reader"}).json()["id"]
        run = send(client, another, "Read the material.")
        context = next(e["data"] for e in run["events"] if e["type"] == "context_prepared")
        assert context["preloaded_skill_ids"] == ["local-coding"]
        assert {t["function"]["name"] for t in wire_requests[-1]["tools"]} == {"read_file", "read_document", "ask_user"}
        assert command(client, sid, "/agent unbind local-coding").json()["agent"]["skills"] == ["code-review"]
        command(client, sid, "/agent general")
        blocked = command(client, sid, "/agent bind code-review")
        assert blocked.status_code == 400 and "/create agent" in blocked.text


def test_team_binding_and_unfinished_work_cannot_be_reassigned(settings):
    with client_for(settings.root) as client:
        manager = client.app.state.manager
        sid = client.post("/api/sessions", json={}).json()["id"]
        team = client.post("/api/teams", json={"name": "Field team"}).json()
        team_sid = next(m["id"] for m in team["members"] if m["role_id"] == "coding")
        team_commands = client.get("/api/commands", params={"session_id": team_sid}).json()["commands"]
        assert {e["command"] for e in team_commands if e["kind"] == "agent"} == {"/agent status", "/agent list"}
        assert command(client, team_sid, "/agent status").json()["agent"]["id"] == "coding"
        assert command(client, team_sid, "/agent reviewer").status_code == 400
        store = manager.store
        run = store.create_run(sid, "example")
        store.status(run, "awaiting_approval")
        assert command(client, sid, "/agent coding").status_code == 409
        store.status(run, "completed")
        with store.connect() as db:
            db.execute("""INSERT INTO goals
                (id,session_id,workspace,objective,status,phase,scope,model_id,run_id,next_step,reason,checkpoint)
                VALUES ('example',?,?,'Verify the notes.','paused','verify','local','example',?,'verify','','ready')""",
                       (sid, str(settings.workspace), run))
        assert command(client, sid, "/agent coding").status_code == 409
        assert command(client, sid, "/agent status").json()["agent"]["id"] == "general"
