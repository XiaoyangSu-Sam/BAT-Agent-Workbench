import pytest

from agent_harness.agent_formats import markdown, parse_profile
from agent_harness.errors import HarnessError


@pytest.mark.parametrize(("filename", "role_id"), [
    ("Team_Notes.agent.md", "team-notes"), ("Team_Notes.md", "team-notes"),
    ("Agent.md", "agent"), ("agent.md", "agent"),
])
def test_local_filename_identifies_the_role_and_frontmatter_names_it(filename, role_id):
    source = markdown({"name": "Review · Troubleshooting", "description": "Trace evidence.", "tools": []}, "Explain the evidence.")
    info = {}
    fields, body, _, _, _ = parse_profile(source, "copilot", filename, source_info=info)
    assert fields == {"name": role_id, "description": "Trace evidence.", "tools": []}
    assert info["display_name"] == "Review · Troubleshooting"
    assert body == "Explain the evidence."


def test_hidden_filename_is_not_an_agent_profile():
    with pytest.raises(HarnessError, match="agent.md"):
        parse_profile("Summarize release notes.", "copilot", ".agent.md")


@pytest.mark.parametrize(("body", "description"), [
    ("# Release review\n\nReview the notes.", "Release review"),
    ("Summarize release notes.\n\nCite changed files.", "Summarize release notes."),
])
def test_plain_vscode_agent_uses_filename_and_first_line(body, description):
    info = {}
    fields, instructions, _, _, warnings = parse_profile("\ufeff" + body.replace("\n", "\r\n"),
                                                         "copilot", "Team Notes.agent.md", source_info=info)
    assert fields == {"name": "team-notes", "description": description, "tools": ["Read", "Glob", "Grep"]}
    assert instructions == body
    assert info["display_name"] == "Team Notes"
    assert any("Read, Glob and Grep" in note for note in warnings)


def test_vscode_description_fallback_preserves_an_explicit_empty_tool_list():
    source = markdown({"target": "vscode", "tools": []}, "## Inspect recorded decisions ##\n\nFollow up.")
    fields, *_ = parse_profile(source, "copilot", "decisions.md")
    assert fields == {"name": "decisions", "description": "Inspect recorded decisions", "tools": []}


def test_empty_commented_header_is_equivalent_to_omitting_header_in_a_role_file():
    fields, body, *_ = parse_profile("---\n# Add tools here.\n---\nExplain the result.", "copilot", "trace.md")
    assert fields["tools"] == ["Read", "Glob", "Grep"]
    assert fields["description"] == body == "Explain the result."


@pytest.mark.parametrize("content", [
    markdown({"target": "github-copilot"}, "Has no description."),
    markdown({"target": "vscode", "description": ""}, "Has an invalid description."),
    markdown({"name": ["Invalid"], "description": "Read."}, "Check."),
    markdown({"name": "Split\nLabel", "description": "Read."}, "Check."),
])
def test_invalid_native_metadata_cannot_fall_back_to_the_filename_or_prompt(content):
    with pytest.raises(HarnessError):
        parse_profile(content, "copilot", "trace.agent.md")


@pytest.mark.parametrize(("tool", "portable"), [
    ("read/readFile", ["Read"]), ("search/fileSearch", ["Glob"]),
    ("search/listDirectory", ["Glob"]), ("search/textSearch", ["Grep"]),
    ("edit/editFiles", ["Edit"]), ("execute/runInTerminal", ["Bash"]),
])
def test_vscode_qualified_tools_map_individually(tool, portable):
    source = markdown({"description": "Read the evidence.", "tools": [tool]}, "Check.")
    fields, *_ = parse_profile(source, "copilot", "trace.md")
    assert fields["tools"] == portable


@pytest.mark.parametrize("tool", [
    "edit/createFile", "edit/editNotebook", "execute/runNotebookCell", "execute/getTerminalOutput",
    "search/codebase", "custom/readFile", "github/*", "duplicate/read/readFile", "READ/READFILE",
])
def test_scoped_or_unavailable_tools_never_enable_a_whole_group(tool):
    content = markdown({"description": "Inspect evidence.", "tools": [tool]}, "Check.")
    fields, _, _, _, warnings = parse_profile(content, "copilot", "trace.md")
    assert fields["tools"] == []
    assert any(tool in note for note in warnings)
    if tool == "edit/createFile":
        assert any("overwrite" in note for note in warnings)


def test_cloud_target_does_not_treat_a_server_tool_as_a_vscode_tool():
    source = markdown({"target": "github-copilot", "description": "Read.", "tools": "read/readFile, search"}, "Check.")
    fields, _, _, _, warnings = parse_profile(source, "copilot", "trace.md")
    assert fields["tools"] == ["Glob", "Grep"]
    assert any("read/readFile" in note for note in warnings)


def test_display_hint_and_default_invocation_flags_are_safe_to_import():
    source = markdown({"description": "Read.", "argument-hint": "Select a file.", "tools": [],
                       "user-invocable": True, "disable-model-invocation": False, "infer": True}, "Check.")
    fields, _, _, _, warnings = parse_profile(source, "copilot", "trace.md")
    assert fields == {"name": "trace", "description": "Read.", "tools": []}
    assert any("argument-hint" in note for note in warnings)


@pytest.mark.parametrize(("key", "value"), [
    ("user-invocable", False), ("disable-model-invocation", True), ("infer", False),
    ("user-invocable", "true"), ("mcp-servers", {"local-server": {"command": "sample"}}),
    ("hooks", {}), ("unknown-option", True), ("metadata", {"priority": 1}), ("target", "unknown"),
])
def test_unenforceable_or_invalid_native_settings_block_registration(key, value):
    source = markdown({"description": "Read.", key: value}, "Check.")
    with pytest.raises(HarnessError, match=key):
        parse_profile(source, "copilot", "trace.agent.md")


@pytest.mark.parametrize("content", [
    "---\nuser-invocable: false\n", "  ---  \nuser-invocable: false\n---\nRead.",
    "\n---\ntools: []\ntools: [execute]\n---\nRead.",
    "tools: []\n---\nRead.", "user-invocable: false\n\nHidden role.",
    "unknown-setting: true\ntools: []\n---\nRead.",
])
def test_malformed_or_restricted_frontmatter_stays_unavailable(content):
    with pytest.raises(HarnessError):
        parse_profile(content, "copilot", "trace.md")


@pytest.mark.parametrize(("format", "filename"), [
    ("copilot", ""), ("copilot", "../trace.md"), ("copilot", "trace.txt"), ("claude", "trace.md"),
])
def test_plain_instructions_require_an_explicit_copilot_role_filename(format, filename):
    with pytest.raises(HarnessError):
        parse_profile("Inspect the notes.", format, filename)


def test_invalid_yaml_scalar_is_a_profile_error():
    source = "---\nname: 2026-13-01\ndescription: Inspect the notes.\n---\nRead."
    with pytest.raises(HarnessError, match="metadata"):
        parse_profile(source, "copilot", "trace.agent.md")
