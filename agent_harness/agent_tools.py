"""Run-scoped Agent Builder previews and access checks for model-dispatched files."""
from pathlib import Path
from secrets import token_urlsafe

from .agent_formats import MAX_SOURCE
from .agent_profiles import AGENT_DIRS, SKILL_DIRS, direct_agent_format
from .errors import HarnessError


def file_access(workspace, installed, scoped, profile, installation):
    prompt_roots = (Path(__file__).with_name("prompts").resolve(), installation / "config" / "prompts")
    agent_roots = [workspace / name for name in AGENT_DIRS]
    skill_roots = [installed.root, *(workspace / name for name in SKILL_DIRS)]
    restricted = profile is not None and profile["skills"] is not None
    can_author_skills = profile is None or "write_skill_file" in profile["tools"]
    selected = [entry["root"] for entry in scoped.skills.values()] if restricted else []

    def allowed(target, write):
        if write and target == (installation / "config/delivery.yaml").resolve():
            return False
        if write and any(target.is_relative_to(root) or target in root.parents for root in prompt_roots):
            return False
        if getattr(installed, "bundled", None) and target.is_relative_to(installed.bundled):
            return not write and (not restricted or any(target.is_relative_to(root) for root in selected))
        if write and any(target.is_relative_to(root) or target in root.parents for root in agent_roots):
            return False
        if write and target.is_relative_to(workspace) and direct_agent_format(target.relative_to(workspace)):
            return False
        if any(target.is_relative_to(root) for root in skill_roots):
            if write:
                return can_author_skills and not restricted
            if restricted:
                return any(target.is_relative_to(root) for root in selected)
        return True
    return allowed


def register_builder_tools(add, profiles):
    draft = {}
    text = {"type": "string", "minLength": 1, "maxLength": MAX_SOURCE}
    formats = {"type": "string", "enum": ["claude", "codex", "copilot"]}
    identifier = {"type": "string", "minLength": 1, "maxLength": 64}
    inputs = {"content": text, "format": {"type": "string", "enum": [*formats["enum"], "yaml"]},
              "target_format": formats, "filename": {"type": "string", "maxLength": 255},
              "model_id": {"type": "string", "maxLength": 200},
              "expected_sha256": {"type": "string", "pattern": "^(|[a-f0-9]{64})$"}}

    def preview(**args):
        result = profiles.preview(**args)
        args.pop("target_format", None)
        ticket = token_urlsafe(24)
        draft.clear()
        draft[ticket] = args
        return {**result, "ticket": ticket}

    def save(ticket):
        if ticket not in draft:
            raise HarnessError("agent_preview_expired", "Preview the exact agent source in this run before saving.", "agents")
        return profiles.save(**draft.pop(ticket))

    def catalog():
        data = profiles.catalog()
        return {"agents": [{k: role[k] for k in ("id", "name", "description", "source_format", "source_path", "sha256")}
                           for role in data["agents"]], "warnings": data["warnings"]}

    add("list_agents", "List built-in roles and workspace agent definitions.", {}, [], catalog)
    add("preview_agent", "Validate a draft role. New roles are saved as Claude Code Markdown. Edit existing native files in their original format. "
        "Use the existing source SHA256 for an intended update. Each preview replaces this run's previous ticket.",
        inputs, ["content"], preview)
    add("save_agent", "Save the most recent agent preview locally, at the workspace source path shown by the preview.",
        {"ticket": {"type": "string", "minLength": 1, "maxLength": 100}}, ["ticket"], save, "write")
    add("export_agent", "Return a native agent file and destination compatibility notes.",
        {"role_id": identifier, "format": formats}, ["role_id", "format"], profiles.export)
