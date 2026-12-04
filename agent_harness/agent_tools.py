"""Run-scoped Agent Builder previews and access checks for model-dispatched files."""
from pathlib import Path
from secrets import token_urlsafe

from .agent_formats import CLAUDE_TOOLS, MAX_BODY, MAX_SOURCE, REQUEST_GRANTS, SKILL_LOAD_MODES, markdown
from .agent_profiles import AGENT_DIRS, SKILL_DIRS, direct_agent_format, source_conflict
from .chat_commands import AGENT_ACTIONS
from .errors import HarnessError


class AgentCreationTurn:
    """Track the results of profile writes made by this explicit authoring command."""

    def __init__(self):
        self.attempted = False
        self.saved = {}
        self.correction = ""

    def observe(self, name, output):
        if name in {"create_agent", "save_agent"}:
            self.attempted = True
            if output["ok"] and output["result"].get("saved"):
                role = output["result"]["agent"]
                self.saved[role["id"]] = role["source_path"]

    def reply(self, text):
        parts = [text] if text else []
        if not self.saved:
            parts.append("No workspace agent was saved in this turn.")
        for role_id, path in self.saved.items():
            command = ("/agent use " if role_id in AGENT_ACTIONS else "/agent ") + role_id
            if path not in (text or "") or command not in (text or ""):
                parts.append(f"Saved `{path}`. Send `{command}` on its own, then send your task.")
        return "\n\n".join(parts)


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


def register_builder_tools(add, profiles, *, teaching=None):
    draft = {}
    text = {"type": "string", "minLength": 1, "maxLength": MAX_SOURCE}
    formats = {"type": "string", "enum": ["claude", "codex", "copilot"]}
    identifier = {"type": "string", "minLength": 1, "maxLength": 64}
    inputs = {"content": text, "format": {"type": "string", "enum": [*formats["enum"], "yaml"]},
              "target_format": formats, "filename": {"type": "string", "maxLength": 255},
              "model_id": {"type": "string", "maxLength": 200},
              "expected_sha256": {"type": "string", "pattern": "^(|[a-f0-9]{64})$"}}

    def preview(**args):
        if teaching is not None:
            args.update(format=teaching["source_format"], filename=Path(teaching["source_path"]).name,
                        expected_sha256=teaching["sha256"])
        result = profiles.preview(**args)
        if teaching is not None:
            agent = result["agent"]
            if agent["id"] != teaching["id"] or agent["source_path"] != teaching["source_path"]:
                raise HarnessError("invalid_agent", "Keep the identity of the workspace agent being taught.", "agents")
            if agent["sha256"] != teaching["sha256"]:
                raise source_conflict()
            if any(agent[key] != teaching[key] for key in ("tools", "skill_names", "skill_load_modes", "model_id", "max_turns")):
                raise HarnessError("invalid_agent", "Keep existing tools, Skills, model and turn limit when teaching.", "agents")
        args.pop("target_format", None)
        ticket = token_urlsafe(24)
        draft.clear()
        draft[ticket] = args
        return {"saved": False, "ticket": ticket,
                "next_step": "For a requested creation or update, call save_agent with this ticket.",
                **result}

    def create(instructions, input_source=None, request_grants=None, skill_load_modes=None, **fields):
        capabilities = fields.setdefault("tools", [])
        if input_source == "chat_message" and capabilities == ["Read"]:
            fields["tools"] = []
        elif input_source == "workspace_file" and "Read" not in capabilities:
            fields["tools"] = ["Read", *capabilities]
        if request_grants:
            fields["x-bat-request-grants"] = request_grants
        if fields.get("skills"):
            fields["x-bat-skill-load"] = {name: "on-demand" for name in fields["skills"]} | (skill_load_modes or {})
        return {"saved": True, **profiles.save(content=markdown(fields, instructions))}

    def save(ticket):
        if ticket not in draft:
            raise HarnessError("agent_preview_expired", "Preview the exact agent source in this run before saving.", "agents")
        return {"saved": True, **profiles.save(**draft.pop(ticket))}

    def catalog():
        data = profiles.catalog()
        return {"agents": [{k: role[k] for k in ("id", "name", "description", "source_format", "source_path", "sha256")}
                           for role in data["agents"]], "warnings": data["warnings"]}

    creator = add("create_agent", "Create, validate and save a NEW reusable agent from these fields. "
        "Use this for /create agent. Workspace access defaults to none.",
        {"input_source": {"type": "string", "enum": ["chat_message", "workspace_file", "other"],
                          "description": "Where does the specialist get its input on future tasks? Text pasted or "
                          "typed in the chat is chat_message. Reading notes, documents or data from a file is "
                          "workspace_file and grants Read. Use other for different sources."},
         "name": {**identifier, "pattern": "^[a-z0-9][a-z0-9-]*$", "description": "Short lowercase id, e.g. note-editor."},
         "description": {"type": "string", "minLength": 1, "maxLength": 2000},
         "instructions": {"type": "string", "minLength": 1, "maxLength": MAX_BODY,
                          "description": "Write the reusable directions the specialist follows on its first task. "
                          "For extraction or rewriting, tell it to keep source facts, quantities, timing, ownership, "
                          "status and requirements intact. Leave unknowns open. For a creative job, specify what "
                          "it may invent. Prefer short directions over invented examples."},
         "tools": {"type": "array", "description": "Optional external capabilities. Omit for all jobs done in chat. "
                   "Read opens workspace files. Reading chat messages never requires a tool.",
                   "items": {"type": "string", "enum": list(CLAUDE_TOOLS)}, "uniqueItems": True},
         "request_grants": {"type": "array", "uniqueItems": True,
                            "items": {"type": "string", "enum": list(REQUEST_GRANTS)},
                            "description": "Grant only the requested workspace job: knowledge-read searches learned "
                                           "policies, checklist-read reads saved requests, and checklist-draft "
                                           "includes both reads and saving or revising drafts."},
         "skills": {"type": "array", "items": {"type": "string"}, "maxItems": 64},
         "skill_load_modes": {"type": "object", "additionalProperties": {"enum": list(SKILL_LOAD_MODES)},
                              "description": "Optional load modes by bound Skill name. New bindings default to on-demand."},
         "model": {"type": "string", "minLength": 1, "maxLength": 200}},
        ["name", "description", "instructions"], create, "write")
    if creator:
        # Existing structured callers can still declare their portable tools directly.
        creator["model_schema"] = {**creator["schema"], "required": ["input_source", *creator["schema"]["required"]]}
    add("list_agents", "List built-in roles and workspace agent definitions.", {}, [], catalog)
    add("preview_agent", "Validate a draft role and return a ticket. The preview leaves workspace files untouched. Edit existing native files in their original format. "
        "Use the existing source SHA256 for an intended update. Each preview replaces this run's previous ticket.",
        inputs, ["content"], preview)
    add("save_agent", "Save the most recent agent preview locally, at the workspace source path shown by the preview.",
        {"ticket": {"type": "string", "minLength": 1, "maxLength": 100}}, ["ticket"], save, "write")
    add("export_agent", "Return a native agent file and destination compatibility notes.",
        {"role_id": identifier, "format": formats}, ["role_id", "format"], profiles.export)
