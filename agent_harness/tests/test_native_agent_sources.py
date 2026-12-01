import codecs

import pytest

from agent_harness.agent_profiles import AgentProfiles
from agent_harness.agent_tools import file_access
from agent_harness.errors import HarnessError
from agent_harness.tests.test_workbench import client_for


def place(root, relative, data):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)
    return target


def src_edit(profiles, opened, body, *, save=True):
    return profiles.edit_source(opened["role_id"], content=body,
                                source_path=opened["source_path"], expected_sha256=opened["sha256"],
                                workspace=opened["workspace"], save=save)


def test_edit_original_toml_keeps_encoding_comments_and_location(settings, skills):
    text = '# Team note\r\nname = "analyst"\r\ndescription = "Analyze data"\r\ndeveloper_instructions = "Check totals."\r\n'
    path = place(settings.workspace, ".codex/agents/analyst.toml", codecs.BOM_UTF8 + text.encode())
    profiles = AgentProfiles(settings, skills)
    opened = profiles.source("analyst", workspace=str(settings.workspace))
    assert opened["format"] == "codex" and opened["content"] == text
    revised = text.replace("totals", "evidence").replace("\r\n", "\n")
    assert src_edit(profiles, opened, revised, save=False)["agent"]["instructions"] == "Check evidence."
    assert path.read_bytes() == codecs.BOM_UTF8 + text.encode()
    saved = src_edit(profiles, opened, revised)
    assert saved["agent"]["source_format"] == "codex"
    assert path.read_bytes() == codecs.BOM_UTF8 + text.replace("totals", "evidence").encode()
    assert profiles.get("analyst")["instructions"] == "Check evidence."
    assert not (settings.workspace / ".claude").exists()
    with pytest.raises(HarnessError) as stale:
        src_edit(profiles, opened, text)
    assert stale.value.code == "file_conflict"


def test_source_edit_checks_workspace_source_path_identity_and_move(settings, skills):
    text = "---\nname: writer\ndescription: Write requirements\ntools: []\n---\nDescribe the request.\n"
    path = place(settings.workspace, ".claude/agents/writer.md", text)
    profiles = AgentProfiles(settings, skills)
    opened = profiles.source("writer")
    for changes in ({"workspace": str(settings.root)}, {"source_path": "../writer.md"}):
        with pytest.raises(HarnessError) as conflict:
            src_edit(profiles, opened | changes, text + "One.\n")
        assert conflict.value.code == "file_conflict"
    with pytest.raises(HarnessError):
        src_edit(profiles, opened, text.replace("name: writer", "name: reader"))
    path.rename(path.with_name("renamed.md"))
    with pytest.raises(HarnessError) as moved:
        src_edit(profiles, opened, text)
    assert moved.value.code == "file_conflict"
    assert not path.exists()


def test_builtin_local_prompt_only_and_concurrent_creation(settings, skills):
    profiles = AgentProfiles(settings, skills)
    opened = profiles.source("coding")
    assert opened["format"] == "prompt" and opened["sha256"] == ""
    assert opened["loaded_from"] == "agent_harness/prompts/coding.md"
    target = settings.root / opened["source_path"]
    tools = profiles.get("coding")["tools"]
    assert src_edit(profiles, opened, "Use small commits.\n", save=False)["agent"]["tools"] == tools
    assert not target.exists()
    src_edit(profiles, opened, "Use small commits.\n")
    assert target.read_bytes() == b"Use small commits.\n"
    assert profiles.get("coding")["instructions"] == "Use small commits."
    assert profiles.source("coding")["loaded_from"] == "config/prompts/coding.md"
    assert profiles.get("coding")["tools"] == tools
    with pytest.raises(HarnessError) as stale:
        src_edit(profiles, opened, "Stale editor.\n")
    assert stale.value.code == "file_conflict"


def test_native_directory_collision_diagnostic_and_project_instructions(settings, skills):
    root = settings.workspace
    one = ".claude/agents/r.md"
    two = ".github/agents/research.md"
    place(root, one, "---\nname: research\ndescription: Find references\n---\nRead research.")
    place(root, two, "---\nname: Research desk\ndescription: Review sources\n---\nRead.")
    for item in ("AGENTS.md", "CLAUDE.md", ".github/AGENTS.md", ".github/copilot-instructions.md",
                 ".github/instructions/a.instructions.md", ".github/agents/AGENTS.md"):
        place(root, item, "Standard project instructions.")
    profiles = AgentProfiles(settings, skills)
    catalog = profiles.catalog()
    assert all(role["builtin"] for role in catalog["agents"])
    assert any("Duplicate agent id 'research'" in w and one in w and two in w for w in catalog["warnings"])
    assert len(catalog["warnings"]) == 1
    with pytest.raises(HarnessError, match="duplicate"):
        profiles.save("---\nname: research\ndescription: Review data\n---\nNew.")


def test_model_file_tools_protect_direct_github_agents(settings, skills):
    root = settings.workspace
    allowed = file_access(root, skills, skills, None, settings.root)
    for name in (".github/agent.md", ".github/agents/a.md", ".claude/agent.md"):
        assert not allowed(root / name, True)
        assert allowed(root / name, False)
    assert allowed(root / ".github/workflows/test.yml", True)
    assert allowed(root / "docs/Agent.md", True)


def test_single_claude_definition_and_single_github_definition_coexist(settings, skills):
    place(settings.workspace, ".claude/agent.md", "---\nname: clerk\ndescription: Gather evidence\ntools: []\n---\nCheck evidence.\n")
    place(settings.workspace, ".github/agent.md", "Summarize this project's release notes.")
    profiles = AgentProfiles(settings, skills)
    assert profiles.get("clerk")["source_path"] == ".claude/agent.md"
    assert profiles.get("agent")["source_path"] == ".github/agent.md"


def test_discovery_uses_agent_md_and_leaves_dotted_alternatives_alone(settings, skills):
    root = settings.workspace
    excluded = (".github/.agent.md", ".claude/.agent.md", ".github/archive.agent.md",
                ".github/agents/.agent.md", ".github/agents/archive.agent.md", ".claude/agents/archive.agent.md")
    for name in excluded:
        place(root, name, "Leave this file alone.\n")
    place(root, ".github/agent.md", "Prepare the summary.\n")
    profiles = AgentProfiles(settings, skills)
    catalog = profiles.catalog()
    assert [role["source_path"] for role in catalog["agents"] if not role["builtin"]] == [".github/agent.md"]
    assert catalog["warnings"] == []
    with pytest.raises(HarnessError, match="agent.md"):
        profiles.preview("---\nname: shadow\ndescription: Duplicate\n---\nSkip.\n", filename=".agent.md")
    src_edit(profiles, profiles.source("agent"), "Review the summary.\n")
    assert (root / ".github/agent.md").read_bytes() == b"Review the summary.\n"
    for name in excluded:
        assert (root / name).read_bytes() == b"Leave this file alone.\n"


def test_builder_cannot_convert_an_existing_native_source_or_drop_its_comments(settings, skills):
    profiles = AgentProfiles(settings, skills)
    name = "adviser"
    body = '# Local annotation\nname = "adviser"\ndescription = "Provide advice"\ndeveloper_instructions = "Ask why."\n'
    target = place(settings.workspace, ".codex/agents/adviser.toml", body)
    sha = profiles.get(name)["sha256"]
    with pytest.raises(HarnessError, match="original format"):
        profiles.save("---\nname: adviser\ndescription: Provide advice\n---\nAnswer.", expected_sha256=sha)
    assert target.read_bytes() == body.encode()
    updated = body.replace("Ask why.", "Request evidence.")
    profiles.save(updated, format="codex", filename=target.name, expected_sha256=sha)
    assert target.read_bytes() == updated.encode()
    assert not (settings.workspace / ".claude").exists()


def test_source_http_workspace_guards_and_stale_preview(settings):
    content = "---\nname: Archive desk\ndescription: Find sources\ntools: [read]\n---\nLook up a note.\n"
    path = place(settings.workspace, ".github/agents/archive.md", content)
    with client_for(settings.root) as client:
        api = "/api/agents/archive/source"
        opened = client.get(api, params={"workspace": str(settings.workspace)}).json()
        edit = {k: opened[k] for k in ("source_path", "workspace")}
        edit.update(content=content.replace("a note", "a reference"), expected_sha256=opened["sha256"])
        assert client.post(api + "/preview", json=edit).status_code == 200
        assert path.read_bytes() == content.encode()
        stale = {"workspace": str(settings.root)}
        assert client.get("/api/agents", params=stale).status_code == 409
        assert client.get(api, params=stale).status_code == 409
        assert client.post(api, json=edit | stale).status_code == 409
        path.write_bytes(content.replace("a note", "local evidence").encode())
        assert client.post(api + "/preview", json=edit).status_code == 409
        assert client.post(api, json=edit).status_code == 409
        assert "local evidence" in path.read_text(encoding="utf-8")
