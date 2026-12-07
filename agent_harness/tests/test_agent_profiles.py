import asyncio
import json
import os
import tomllib
from pathlib import Path

import pytest
import yaml

from agent_harness.errors import HarnessError
from agent_harness.agent_profiles import AgentProfiles
from agent_harness.request_knowledge import RequestKnowledge
from agent_harness.runtime.context import system_prompt
from agent_harness.runtime.manager import RunManager
from agent_harness.runtime.tools import ToolRegistry
from agent_harness.store import Store
from agent_harness.tests.test_workbench import client_for


def registry(settings, skills):
    return AgentProfiles(settings, skills)


def markdown(name="trace-reader", fields=None, body="Trace the flow and cite the source file."):
    meta = {"name": name, "description": "Review evidence", **(fields or {})}
    return "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\n" + body + "\n"


def test_workspace_mcp_grants_are_explicit_and_scoped_to_bat(settings, skills):
    profiles = registry(settings, skills)
    source = markdown(fields={"tools": ["Read"], "x-bat-mcp": "write"})
    profile = profiles.save(source)["agent"]
    assert {"mcp_read", "mcp_write", "mcp_list_tools"} <= set(profile["tools"])
    for host in ("claude", "copilot", "codex"):
        exported = profiles.export(profile["id"], host)
        assert "x-bat-mcp" not in exported["content"] and "mcp_write" not in exported["content"]
    plan = profiles.preview(markdown("planner-copy", {"tools": ["Read"], "permissionMode": "plan",
                                                     "x-bat-mcp": "write"}))["agent"]
    assert "mcp_read" in plan["tools"] and "mcp_write" not in plan["tools"]
    plain = profiles.preview(markdown("ordinary", {"tools": ["Read"]}))["agent"]
    assert "mcp_read" not in plain["tools"]


def test_request_grants_are_workspace_scoped_and_narrow(settings, skills):
    profiles = registry(settings, skills)
    store = Store(settings.state_dir / "request-grants.sqlite3")
    knowledge = RequestKnowledge(settings, store)
    (settings.workspace / "access-policy.txt").write_text("Only grant view access.", encoding="utf-8")
    knowledge.learn_document("access-policy.txt")
    roles = {
        "ordinary": ([], set()),
        "policy-reader": (["knowledge-read"], {"list_knowledge", "search_knowledge"}),
        "ticket-reader": (["checklist-read"], {"list_request_checklists", "get_request_checklist"}),
        "access-specialist": (["checklist-draft"], {"list_knowledge", "search_knowledge",
                              "list_request_checklists", "get_request_checklist", "save_request_checklist"}),
    }
    for name, (grants, allowed) in roles.items():
        profile = profiles.save(markdown(name, {"tools": [], "x-bat-request-grants": grants}))["agent"]
        tools = ToolRegistry(settings, skills, profile=profile, profiles=profiles, session_id="workspace-chat",
                             request_knowledge=knowledge)
        assert set(profile["tools"]) == set(tools.entries) == allowed
        if "search_knowledge" in allowed:
            assert asyncio.run(tools.call("search_knowledge", {"query": "view"}))["matches"][0]["text"] == "Only grant view access."
        if "save_request_checklist" not in allowed:
            with pytest.raises(HarnessError, match="Unknown tool"):
                asyncio.run(tools.call("save_request_checklist", {}))

    exported = profiles.export("access-specialist", "claude")["content"]
    assert profiles.preview(exported)["agent"]["tools"] == sorted(roles["access-specialist"][1])
    planned = profiles.preview(markdown("plan-access", {"tools": [], "permissionMode": "plan",
                                                        "x-bat-request-grants": ["checklist-draft"]}))["agent"]
    assert set(planned["tools"]) == roles["access-specialist"][1] - {"save_request_checklist"}
    with pytest.raises(HarnessError, match="x-bat-request-grants"):
        profiles.preview(markdown(fields={"x-bat-request-grants": ["audit"]}))


def test_workspace_profile_save_reopen_conflict_and_exports(settings, skills):
    profiles = registry(settings, skills)
    source = markdown(fields={"tools": ["Read", "Glob", "Grep"], "model": "inherit"})
    preview = profiles.preview(source)
    assert not (settings.workspace / preview["agent"]["source_path"]).exists()
    saved = profiles.save(source)["agent"]
    assert (settings.workspace / ".claude/agents/trace-reader.md").read_text("utf-8") == preview["content"]
    reopened = registry(settings, skills)
    assert reopened.get("trace-reader")["sha256"] == saved["sha256"]
    with pytest.raises(HarnessError, match="SHA256"):
        reopened.save(markdown(body="Revised instructions."))
    reopened.save(markdown(body="Revised instructions."), expected_sha256=saved["sha256"])
    codex = reopened.export("trace-reader", "codex")
    assert tomllib.loads(codex["content"])["developer_instructions"] == "Revised instructions."
    assert any("parent" in note.lower() for note in codex["warnings"])
    copilot = reopened.export("trace-reader", "copilot")
    assert copilot["filename"] == "agent.md"
    parsed = reopened.preview(copilot["content"], format="copilot")["agent"]
    assert "write_file" not in parsed["tools"]
    assert parsed["instructions"] == "Revised instructions."


@pytest.mark.parametrize("name", ["../escape", "new/role", "CON", "nul", "coding"])
def test_invalid_or_reserved_profiles_cannot_shadow_or_write(settings, skills, name):
    profiles = registry(settings, skills)
    with pytest.raises(HarnessError):
        profiles.save(markdown(name))
    assert not (settings.workspace / ".claude").exists()
    assert profiles.get("coding")["builtin"]


@pytest.mark.parametrize("fields", [
    {"hooks": {"PreToolUse": []}}, {"permissionMode": "bypassPermissions"},
    {"model": "absent-model"}, {"skills": ["absent-skill"]}, {"sandbox": "custom"},
])
def test_unenforceable_source_fields_block_registration(settings, skills, fields):
    profiles = registry(settings, skills)
    with pytest.raises(HarnessError):
        profiles.save(markdown(fields=fields))
    assert not (settings.workspace / ".claude").exists()


def test_unknown_tools_deny_rules_and_explicit_model_binding(settings, skills):
    profiles = registry(settings, skills)
    source = markdown(fields={"tools": ["Read", "Bash", "SomeFutureTool"],
                              "disallowedTools": ["Bash(git push *)"], "model": "third-party-model"})
    preview = profiles.save(source, model_id="demo")
    assert preview["agent"]["tools"] == ["read_document", "read_file"]
    assert any("SomeFutureTool" in warning for warning in preview["warnings"])
    assert profiles.get("trace-reader")["model_id"] == "demo"
    exported = profiles.export("trace-reader", "claude")["content"]
    assert "third-party-model" in exported
    assert "x-bat-model-connection" not in exported
    assert "demo" not in exported
    assert "x-bat-model-connection" in (settings.workspace / preview["agent"]["source_path"]).read_text()
    with pytest.raises(HarnessError, match="connection"):
        profiles.preview(exported)
    assert "api_key" not in preview["content"]


def test_inherited_native_model_can_clear_local_connection_on_resave(settings, skills):
    profiles = registry(settings, skills)
    bound = profiles.save(markdown(fields={"model": "inherit", "tools": []}), model_id="demo")
    exported = profiles.export("trace-reader", "claude")["content"]
    assert "demo" not in exported
    profiles.save(exported, expected_sha256=bound["agent"]["sha256"])
    assert profiles.get("trace-reader")["model_id"] is None


def test_codex_copilot_import_narrows_tools_and_rejects_unhandled_security(settings, skills):
    profiles = registry(settings, skills)
    source = 'name = "code_reader"\ndescription = "Traces calls"\ndeveloper_instructions = "Follow calls."\n'
    imported = profiles.save(source + 'sandbox_mode = "read-only"\n', format="codex")
    assert imported["agent"]["id"] == "code-reader"
    assert "run_command" not in imported["agent"]["tools"]
    assert profiles.get("code-reader")["instructions"] == "Follow calls."
    with pytest.raises(HarnessError):
        profiles.preview(source + '[mcp_servers.local]\ncommand="anything"\n', format="codex")
    copilot = markdown("Review Notes", {"tools": ["read", "unavailable/tool"]})
    preview = profiles.preview(copilot, format="copilot", filename="team-notes.agent.md")
    assert preview["agent"]["id"] == "team-notes"
    assert preview["agent"]["tools"] == ["read_document", "read_file"]


def test_new_skill_binding_is_on_demand_and_legacy_binding_still_loads(settings, skills):
    profiles = registry(settings, skills)
    legacy = profiles.save(markdown("legacy-helper", {"tools": ["Skill"], "skills": ["local-coding"]}))["agent"]
    fresh = profiles.save(markdown("translation-helper", {"tools": ["Skill"]}))["agent"]
    profiles.bind_skill(fresh["id"], "local-coding")
    fresh = profiles.get(fresh["id"])
    for profile, preloaded in [(legacy, True), (fresh, False)]:
        tools = ToolRegistry(settings, skills, profile=profile, profiles=profiles)
        prompt = system_prompt(tools.skills, "native", profile, tool_names=tools.entries)
        assert ("Read, edit and verify." in prompt) is preloaded
        assert "local-coding" in prompt
        read = asyncio.run(tools.call("read_skill", {"skill_id": "local-coding"}))
        assert "Read, edit and verify." in read["instructions"]


def test_scoped_skill_preload_discovery_resources_and_script_access(settings, skills):
    project = settings.workspace / ".claude/skills/selected"
    project.mkdir(parents=True)
    (project / "SKILL.md").write_text("---\nname: friendly\ndescription: Inherited project notes\n---\nFollow the blue checklist.")
    (project / "notes.txt").write_text("A scoped resource.")
    profiles = registry(settings, skills)
    role = profiles.save(markdown(fields={"tools": ["Read", "Glob", "Grep", "Skill", "Bash"],
                                          "skills": ["friendly"]}))["agent"]
    tools = ToolRegistry(settings, skills, profiles=profiles, profile=role)
    assert role["skills"] == ["selected"]
    assert "Follow the blue checklist." in system_prompt(tools.skills, "json", role)
    installed = asyncio.run(tools.call("list_skills", {}))
    assert [s["id"] for s in installed["skills"]] == ["selected"]
    assert asyncio.run(tools.call("read_skill_resource", {"skill_id": "selected", "path": "notes.txt"}))["content"] == "A scoped resource."
    for name, args in [("read_skill", {"skill_id": "local-coding"}),
                       ("run_python_script", {"path": "scripts/anything.py", "skill_id": "local-coding"})]:
        with pytest.raises(HarnessError):
            asyncio.run(tools.call(name, args))
    assert not {"write_skill_file", "install_skills", "run_jupyter_cell"} & tools.entries.keys()


def test_native_role_paths_and_unselected_skill_files_are_protected(settings, skills):
    profiles = registry(settings, skills)
    role = profiles.save(markdown(fields={"tools": ["Read", "Glob", "Grep", "Write", "Edit"]}))["agent"]
    tools = ToolRegistry(settings, skills, profile=role, profiles=profiles)
    for path in [".claude/agents/no.md", ".github/agents/no.agent.md", ".codex/agents/no.toml"]:
        with pytest.raises(HarnessError):
            asyncio.run(tools.call("write_file", {"path": path, "content": "outside profile registration"}))
        assert not (settings.workspace / path).exists()
    private = settings.workspace / ".agents/skills/other/SKILL.md"
    private.parent.mkdir(parents=True)
    private.write_text("a marker hidden from this role")
    with pytest.raises(HarnessError):
        asyncio.run(tools.call("read_file", {"path": private.relative_to(settings.workspace).as_posix()}))
    assert not asyncio.run(tools.call("search_files", {"query": "a marker hidden"}))["matches"]
    assert ".agents/skills/other/SKILL.md" not in asyncio.run(tools.call("list_files", {}))["files"]


def test_builder_previews_saves_and_reviewer_reads_exact_change(settings, skills):
    profiles = registry(settings, skills)
    builder = ToolRegistry(settings, skills, profile=profiles.get("agent-builder"), profiles=profiles)
    first = asyncio.run(builder.call("preview_agent", {"content": markdown()}))
    assert first["saved"] is False
    assert not (settings.workspace / ".claude").exists()
    with pytest.raises(HarnessError):
        asyncio.run(builder.call("save_agent", {"ticket": "unknown"}))
    saved = asyncio.run(builder.call("save_agent", {"ticket": first["ticket"]}))
    assert saved["saved"] is True
    assert profiles.get("trace-reader")["sha256"] == saved["agent"]["sha256"]
    coding = ToolRegistry(settings, skills, profile=profiles.get("coding"), profiles=profiles)
    written = asyncio.run(coding.call("write_file", {"path": "notes.txt", "content": "actual change\n"}))
    reviewer = ToolRegistry(settings, skills, profile=profiles.get("reviewer"), profiles=profiles)
    assert not {"write_file", "run_command", "save_agent", "install_skills"} & reviewer.entries.keys()
    assert "+actual change" in asyncio.run(reviewer.call("read_diff", {"path": "notes.txt", "change_id": written["change_id"]}))["diff"]
    (settings.workspace / "notes.txt").write_text("newer")
    with pytest.raises(HarnessError):
        asyncio.run(reviewer.call("read_diff", {"path": "notes.txt", "change_id": written["change_id"]}))


def test_builder_can_create_from_fields_and_cannot_replace_an_existing_role(settings, skills):
    profiles = registry(settings, skills)
    builder = ToolRegistry(settings, skills, profile=profiles.get("general"), profiles=profiles)
    definition = {"name": "recap", "description": "Summarize a supplied passage.",
                  "instructions": "Keep the author's main point and the stated date.", "tools": []}
    saved = asyncio.run(builder.call("create_agent", definition))
    role = profiles.get("recap")
    assert saved["saved"] and saved["agent"]["sha256"] == role["sha256"]
    assert role["instructions"] == definition["instructions"] and role["tools"] == []
    assert (settings.workspace / ".claude/agents/recap.md").is_file()
    with pytest.raises(HarnessError, match="current SHA256"):
        asyncio.run(builder.call("create_agent", {**definition, "tools": ["Write"]}))
    assert profiles.get("recap")["sha256"] == role["sha256"]


@pytest.mark.parametrize(("capabilities", "expected"), [
    ({}, []), ({"input_source": "chat_message", "tools": ["Read"]}, []),
    ({"input_source": "workspace_file"}, ["read_document", "read_file"]),
])
def test_source_selection_applies_to_the_registered_role(settings, skills, capabilities, expected):
    profiles = registry(settings, skills)
    builder = ToolRegistry(settings, skills, profile=profiles.get("general"), profiles=profiles)
    fields = {"name": "line-editor", "description": "Edit pasted paragraphs.", "instructions": "Return the edited text."}
    asyncio.run(builder.call("create_agent", {**fields, **capabilities}))
    reopened = registry(settings, skills).get("line-editor")
    assert reopened["tools"] == expected
    assert "tools:" in (settings.workspace / reopened["source_path"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("mode", ["native", "json"])
def test_narrow_role_preloads_skill_and_denies_unadvertised_write_in_both_protocols(settings, skills, mode):
    class RequestWrite:
        def __init__(self, config):
            self.sent = False

        async def complete(self, messages, schemas, emit, tools=True):
            assert {s["function"]["name"] for s in schemas} == {"read_file", "read_document", "ask_user"}
            assert "Read, edit and verify." in messages[0]["content"]
            assert "Trace the flow" in messages[0]["content"]
            if self.sent:
                assert "unknown_tool" in messages[-1]["content"]
                content = json.dumps({"action": "final", "content": "Write denied."}) if mode == "json" else "Write denied."
                return {"role": "assistant", "content": content}
            self.sent = True
            arguments = {"path": "denied.txt", "content": "outside the role"}
            if mode == "json":
                return {"role": "assistant", "content": json.dumps({"action": "tool", "name": "write_file", "arguments": arguments})}
            return {"role": "assistant", "content": None, "tool_calls": [{"id": "attempt", "type": "function",
                    "function": {"name": "write_file", "arguments": json.dumps(arguments)}}]}

    settings.models["demo"].tool_mode = mode
    store = Store(settings.state_dir / "runs.sqlite3")
    manager = RunManager(settings, store, skills, RequestWrite)
    manager.profiles.save(markdown(fields={"tools": ["Read"], "skills": ["local-coding"]}))
    session = manager.create_session("Trace", role_id="trace-reader")

    async def scenario():
        key = manager.start(session["id"], "Inspect the code")
        await manager.tasks[key]
        run = store.run(key)
        assert run["status"] == "blocked", run["error"]
        assert run["error"]["code"] == "task_blocked"
        answer = store.session(session["id"])["messages"][-1]
        assert answer["role"] == "assistant"
        assert answer["content"] == run["error"]["message"]
        assert "write_file" in answer["content"]
        attempts = [event["data"] for event in run["events"] if event["type"] == "tool_result"]
        assert [attempt["error"]["code"] for attempt in attempts] == ["unknown_tool"]
        assert not (settings.workspace / "denied.txt").exists()

    asyncio.run(scenario())


def test_fresh_general_chat_can_draft_save_and_discover_a_new_specialist(settings, skills):
    class BuildRole:
        def __init__(self, config):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            self.step += 1
            if self.step == 1:
                name, arguments = "preview_agent", {"content": markdown()}
            elif self.step == 2:
                draft = json.loads(messages[-1]["content"])
                name, arguments = "save_agent", {"ticket": draft["result"]["ticket"]}
            elif self.step == 3:
                assert json.loads(messages[-1]["content"])["ok"]
                name, arguments = "list_agents", {}
            else:
                found = json.loads(messages[-1]["content"])["result"]["agents"]
                assert any(a["id"] == "trace-reader" for a in found)
                return {"role": "assistant", "content": "Registered and available."}
            assert name in {s["function"]["name"] for s in schemas}
            return {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": str(self.step),
                    "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    store = Store(settings.state_dir / "runs.sqlite3")
    manager = RunManager(settings, store, skills, BuildRole)

    async def scenario():
        run = manager.start(manager.create_session()["id"], "Create a trace reader agent.")
        await manager.tasks[run]
        result = store.run(run)
        assert result["status"] == "completed", result["error"]
        answer = [event["data"]["content"] for event in result["events"] if event["type"] == "assistant"][-1]
        assert ".claude/agents/trace-reader.md" in answer and "/agent trace-reader" in answer
        assert manager.create_session("New independent chat", role_id="trace-reader")["role_id"] == "trace-reader"

    asyncio.run(scenario())


def test_profile_api_roundtrip_uses_active_workspace_and_sha_for_updates(settings, tmp_path):
    other = tmp_path / "other-project"
    other.mkdir()
    with client_for(settings.root) as client:
        before = client.get("/api/agents").json()
        assert {row["id"] for row in before["agents"]} >= {"general", "agent-builder", "reviewer", "coding"}
        draft = {"content": markdown(fields={"tools": []})}
        assert client.post("/api/agents/preview", json=draft).json()["agent"]["tools"] == []
        native = client.post("/api/agents/preview", json={**draft, "target_format": "codex"}).json()["export"]
        assert native["filename"] == "trace-reader.toml"
        assert tomllib.loads(native["content"])["developer_instructions"] == "Trace the flow and cite the source file."
        assert not (settings.workspace / ".claude").exists()
        saved = client.post("/api/agents/save", json=draft).json()["agent"]
        exported = client.get("/api/agents/trace-reader/export", params={"format": "codex"}).json()
        assert exported["sha256"] == saved["sha256"]
        assert tomllib.loads(exported["content"])["name"] == "trace-reader"
        assert client.post("/api/agents/save", json=draft).status_code == 409
        assert client.post("/api/workspace/open", json={"path": str(other)}).status_code == 200
        assert all(row["id"] != "trace-reader" for row in client.get("/api/agents").json()["agents"])
        assert client.get("/api/agents/trace-reader").status_code >= 400


def test_official_style_codex_model_preferences_are_reported_and_workspace_writes_are_scoped(settings, skills):
    profiles = registry(settings, skills)
    source = ('name = "doc_editor"\ndescription = "Checks docs"\nmodel_reasoning_effort = "high"\n'
              'developer_instructions = "Correct broken links."\nsandbox_mode = "workspace-write"\n')
    preview = profiles.preview(source, format="codex")
    assert {"write_file", "edit_file"} <= set(preview["agent"]["tools"])
    assert not {"run_command", "run_python_script"} & set(preview["agent"]["tools"])
    assert any("reasoning" in note for note in preview["warnings"])


def test_external_duplicate_definitions_and_duplicate_yaml_keys_fail_closed(settings, skills):
    profiles = registry(settings, skills)
    first = profiles.save(markdown(fields={"tools": ["Read"]}))["agent"]
    copy = settings.workspace / ".claude/agents/nested/other.md"
    copy.parent.mkdir(parents=True)
    copy.write_text(markdown(fields={"tools": ["Bash"]}))
    assert any("Duplicate" in w for w in profiles.catalog()["warnings"])
    with pytest.raises(HarnessError):
        profiles.get(first["id"])
    with pytest.raises(HarnessError):
        profiles.save(markdown(), expected_sha256=first["sha256"])
    with pytest.raises(HarnessError):
        profiles.preview("---\nname: other\ndescription: review\ntools: []\ntools: [Bash]\n---\nReview")


def test_linked_agent_directory_cannot_register_or_write_through_on_python_311(settings, skills, monkeypatch):
    registered = settings.workspace / ".claude/agents"
    other = settings.workspace / "unrelated"
    registered.parent.mkdir()
    other.mkdir()
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(other), str(registered))
        monkeypatch.delattr(Path, "is_junction", raising=False)
    else:
        registered.symlink_to(other, target_is_directory=True)
    profiles = registry(settings, skills)
    catalog = profiles.catalog()
    assert any(role["id"] == "general" for role in catalog["agents"]) and catalog["warnings"]
    with pytest.raises(HarnessError):
        profiles.save(markdown())
    assert not (other / "trace-reader.md").exists()


def test_general_preserves_existing_workspace_skill_file_editing(settings, skills):
    profiles = registry(settings, skills)
    tools = ToolRegistry(settings, skills, profile=profiles.get("general"), profiles=profiles)
    path = ".claude/skills/project-writing/SKILL.md"
    result = asyncio.run(tools.call("write_file", {"path": path, "content": "# Project writing"}))
    assert result["path"] == path
