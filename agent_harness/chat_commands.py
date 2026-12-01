"""Resolve a chat command in the active actor's scope before creating the run."""
import json
import re

from .errors import HarnessError


CREATORS = {
    "create-skill": ("skill", {"write_skill_file"}),
    "create-agent": ("agent", {"preview_agent", "save_agent"}),
}
MODES = {
    "plan": "Plan the current request using read-only tools for this turn.",
    "review": "Review the current request and available evidence using read-only tools for this turn.",
}
READ_TOOLS = {"list_files", "read_file", "read_document", "list_knowledge", "search_knowledge",
              "list_request_checklists", "get_request_checklist", "search_files", "read_diff", "list_skills", "read_skill",
              "read_skill_resource", "team_board", "read_team_chat", "inspect_changes"}
SIMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
RESERVED = {"create", "creat", "skill", "goal", *MODES, *CREATORS}


def skill_available(skill_id, tool_names):
    request_tool = {"draft-request": "save_request_checklist", "audit-request": "audit_request_checklist"}.get(skill_id.casefold())
    if request_tool:
        return request_tool in tool_names
    creator = CREATORS.get(skill_id.casefold())
    return creator is None or creator[1].issubset(tool_names)


def catalog(skills, profile):
    commands = [{"command": "/" + name, "description": description, "kind": "mode", "aliases": []}
                for name, description in MODES.items()]
    if "run_command" in profile["tools"]:
        commands.extend([
            {"command": "/goal", "kind": "goal", "aliases": ["/goal --deploy"],
             "description": "Pursue an outcome through verification, deployment and a health check."},
            {"command": "/goal --local", "kind": "goal", "aliases": [],
             "description": "Pursue an outcome through local verification."},
        ])
    for entry in skills.list_skills()["skills"]:
        key = entry["id"]
        if not skill_available(key, profile["tools"]):
            continue
        simple = SIMPLE_ID.fullmatch(key)
        explicit = "/skill " + (key if simple else json.dumps(key, ensure_ascii=False))
        creator = CREATORS.get(key.casefold())
        if creator:
            noun, _ = creator
            spelling, aliases, kind = "/create " + noun, [explicit, "/create-" + noun, "/creat " + noun], "create"
        elif simple and key.casefold() not in RESERVED:
            spelling, aliases, kind = "/" + key, [explicit], "skill"
        else:
            spelling, aliases, kind = explicit, [], "skill"
        commands.append({"command": spelling, "aliases": aliases, "kind": kind, "skill_id": key,
                         "description": entry["description"]})
    return {"commands": commands, "warnings": skills.warnings}


def begins(prompt, spelling):
    return prompt == spelling or (prompt.startswith(spelling) and prompt[len(spelling):len(spelling) + 1].isspace())


def is_goal_command(prompt):
    return begins(prompt.lstrip().casefold(), "/goal")


def select(prompt, skills, profile):
    """Unknown standalone paths remain ordinary chat. Explicit /skill requests fail closed."""
    text = re.sub(r"^/(create|creat|skill)[ \t]+", r"/\1 ", prompt.lstrip().casefold(), count=1)
    for entry in catalog(skills, profile)["commands"]:
        if any(begins(text, value.casefold()) for value in (entry["command"], *entry["aliases"])):
            if entry["kind"] in {"mode", "goal"}:
                return entry, None
            selected = skills.read_skill(entry["skill_id"])
            if selected["truncated"]:
                raise HarnessError("skill_too_large", "The selected Skill exceeds the 30,000 character turn limit.", "command")
            return entry, {"id": selected["skill_id"], "instructions": selected["instructions"], "sha256": selected["sha256"]}
    protected = ("/create", "/creat", "/create-skill", "/create-agent", "/skill")
    if any(begins(text, prefix) for prefix in protected):
        raise HarnessError("command_unavailable", "This command is unavailable in the current role. Type / to see its commands.", "command")
    return None, None


def mode_profile(profile, command, root):
    from .prompts import prompt_text
    mode = command["command"][1:]
    return {**profile, "tools": sorted(READ_TOOLS.intersection(profile["tools"])),
            "instructions": profile["instructions"] + "\n\n" + prompt_text("mode-" + mode, root)}
