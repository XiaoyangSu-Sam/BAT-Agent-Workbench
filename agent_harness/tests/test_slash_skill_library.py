"""Local Skill overrides and quoted IDs remain usable after installing the bundle."""
import hashlib

import pytest

from agent_harness import chat_commands
from agent_harness.errors import HarnessError
from agent_harness.runtime.skills import SkillRegistry


def install(root, name, body):
    folder = root / name
    folder.mkdir(parents=True)
    raw = f"---\nname: {name}\ndescription: A local workflow.\n---\n{body}\n".encode()
    (folder / "SKILL.md").write_bytes(raw)
    return raw


def test_local_variant_survives_refresh_and_packaged_sources_remain_readable(tmp_path):
    root = tmp_path / "local skills"
    local = install(root, "CODE-REVIEW", "The operator's existing rules.")
    registry = SkillRegistry.installed(root)
    ids = [s["id"] for s in registry.list_skills()["skills"]]
    assert sum(v.casefold() == "code-review" for v in ids) == 1
    entry, loaded = chat_commands.select("/code-review compare", registry, {"tools": []})
    assert entry["skill_id"] == "CODE-REVIEW"
    assert loaded["sha256"] == hashlib.sha256(local).hexdigest()
    assert "operator's existing rules" in loaded["instructions"]
    assert registry.get("CODE-REVIEW")["source"] == "installed"
    assert registry.get("frontend-design")["source"] == "bundled"
    with pytest.raises(HarnessError, match="new id"):
        registry.write_skill_file("FRONTEND-DESIGN", "SKILL.md", "# private")
    assert registry.read_skill_resource("frontend-design", "LICENSE.txt")["content"]


def test_explicit_quoted_and_reserved_ids_and_oversized_instructions(tmp_path):
    root = tmp_path / "skills"
    install(root, "Release Notes", "Use a local release checklist.")
    install(root, "plan", "A locally installed Skill named plan.")
    install(root, "long-skill", "A" * 30000)
    registry = SkillRegistry.installed(root)
    role = {"tools": []}
    assert chat_commands.select('/skill "Release Notes" summarize a change', registry, role)[1]["id"] == "Release Notes"
    assert chat_commands.select('/skill  "Release Notes" summarize', registry, role)[1]["id"] == "Release Notes"
    assert chat_commands.select("/CreAt   SKILL outline a review", registry, {"tools": ["write_skill_file"]})[0]["command"] == "/create skill"
    assert chat_commands.select("/plan a change", registry, role)[0]["kind"] == "mode"
    assert chat_commands.select("/skill plan a change", registry, role)[1]["id"] == "plan"
    with pytest.raises(HarnessError, match="30,000"):
        chat_commands.select("/long-skill count", registry, role)
