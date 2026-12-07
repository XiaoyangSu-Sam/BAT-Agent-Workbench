"""Resolve a chat command in the active actor's scope before creating the run."""
import json
import re

from .agent_formats import REQUEST_GRANTS, SKILL_LOAD_MODES
from .agent_profiles import BUILDER, SKILL_READ
from .errors import HarnessError
from .product_feedback import COMMAND as FEEDBACK_COMMAND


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
              "read_skill_resource", "team_board", "read_team_chat", "read_team_task", "inspect_changes"}
AGENT_CREATION_TOOLS = BUILDER | SKILL_READ | REQUEST_GRANTS["knowledge-read"] | {
    "list_files", "read_file", "read_document", "search_files",
}
SIMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
RESERVED = {"create", "creat", "skill", "goal", "agent", FEEDBACK_COMMAND[1:], *MODES, *CREATORS}
AGENT_ACTIONS = {"status", "list", "use", "bind", "unbind"}
AGENT_DRAFT_REQUEST = re.compile(
    r"(?:^|[.!?;。！？；\n]|\bbut\b)\s*(?:please\s+)?(?:"
    r"(?:preview|draft|design)[ -]only\b|only (?:preview|draft|design)\b|"
    r"(?:do not|don't|don’t)\s+save\b|"
    r"wait for (?:my|our) (?:approval|confirmation) before saving\b|(?:只|仅|先)预览|不要保存)", re.I
)
AGENT_SAVE_REQUEST = re.compile(
    r"^(?:(?:actually|yes|please)[ ,]+)*save(?:\s+(?:it|now|this (?:agent|profile)|the (?:agent|profile|preview))\b|[.!]?\s*$)"
    r"|^(?:请)?(?:现在)?保存(?:这个|该|智能体|专家|配置|[。！]?\s*$)", re.I
)
NATURAL_AGENT_CREATION = re.compile(
    r"^(?:(?:please|(?:can|could|would) you|help me|i (?:want|need) you to)\s+)*"
    r"(?:create|build|make|set up)\s+(?:(?:me|us)\s+)?(?:(?:a|an|another|my|our)\s+)?"
    r"(?:(?!(?:for|with|using|to|from|about)\b)[\w-]+\s+){0,6}"
    r"(?:agent|assistant|expert|helper|specialist)\b(?![ -]+team\b)"
    r"|^(?:请)?(?:帮我|给我)?(?:创建|建立|建|做)(?:一?个)?[^。！？\n]{0,24}(?:助手|助理|专家|智能体)(?!团队|小组)", re.I
)


def skill_available(skill_id, tool_names):
    request_tool = {"draft-request": "save_request_checklist", "audit-request": "audit_request_checklist"}.get(skill_id.casefold())
    if request_tool:
        return request_tool in tool_names
    creator = CREATORS.get(skill_id.casefold())
    return creator is None or creator[1].issubset(tool_names)


def catalog(skills, profile):
    commands = [{"command": "/" + name, "description": description, "kind": "mode", "aliases": []}
                for name, description in MODES.items()]
    if profile.get("id") not in {None, "testing"}:
        commands.append({"command": FEEDBACK_COMMAND, "description": "Save a local Agent Lab product feedback draft.",
                         "kind": "feedback", "aliases": []})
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
    if "save_request_checklist" in profile["tools"] and not any(
            entry["command"] == "/draft-request" for entry in commands):
        commands.append({"command": "/draft-request", "description": "Draft a workspace request checklist.",
                         "kind": "workflow", "aliases": []})
    return {"commands": commands, "warnings": skills.warnings}


def begins(prompt, spelling):
    return prompt == spelling or (prompt.startswith(spelling) and prompt[len(spelling):len(spelling) + 1].isspace())


def agent_preview_only(wording, previous=False):
    if AGENT_DRAFT_REQUEST.search(wording):
        return True
    return previous and not AGENT_SAVE_REQUEST.match(wording.strip())


def is_goal_command(prompt):
    return begins(prompt.lstrip().casefold(), "/goal")


def is_agent_command(prompt):
    return begins(prompt.lstrip().casefold(), "/agent")


def agent_commands(agents, *, team, personal):
    def entry(spelling, description, **fields):
        return {"command": spelling, "kind": "agent", "aliases": [], "description": description, **fields}

    entries = [entry("/agent status", "Show the active role, team seat and Skill bindings."),
               entry("/agent list", "List the agents in this workspace.")]
    if not team:
        entries.append(entry("/agent use", "Choose an agent ID for future turns in this chat."))
        for agent in agents:
            role_id = agent["id"]
            spelling = "/agent use " if role_id in AGENT_ACTIONS else "/agent "
            entries.append(entry(spelling + role_id, "Use " + agent["name"] + " for future turns in this chat.",
                                 agent_id=role_id))
        if personal:
            entries.extend([entry("/agent bind", "Bind a Skill for future turns. Add --always to preload it."),
                            entry("/agent unbind", "Remove a Skill binding from this workspace agent.")])
    return entries


def agent_control(manager, session_id, prompt):
    """User control, resolved locally before the model or delegation can receive the text."""
    scope = manager._check_session(manager.store.session_scope(session_id))
    parts = prompt.strip().split(None, 2)
    action = parts[1].lower() if len(parts) >= 2 else "status"
    argument = parts[2] if len(parts) == 3 else ""
    if (scope.get("request_trial") or scope.get("agent_teaching")) and action not in {"status", "list"}:
        raise HarnessError("command_unavailable", "This chat is tied to its selected agent. Open a new chat for a different profile.", "command")
    role_id = scope["profile_id"] or scope["role_id"]
    listing = manager.profiles.catalog()
    by_id = {a["id"]: a for a in listing["agents"]}
    if action in {"list", "status"} and argument:
        raise HarnessError("invalid_agent_command", "Send /agent list or /agent status on its own.", "agents")
    if action in {"bind", "unbind"}:
        if not argument:
            raise HarnessError("invalid_agent_command", f"Supply a Skill id after /agent {action}.", "agents")
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for current work to finish before editing a workspace agent.", "agents")
        with manager.store.connect() as db:
            manager.store.require_agent_edit(db, session_id)
        mode = None
        if action == "bind":
            name, separator, option = argument.rpartition(" --")
            if separator and option in SKILL_LOAD_MODES:
                argument, mode = name.strip(), option
        if argument.startswith('"'):
            try:
                argument = json.loads(argument)
            except ValueError as exc:
                raise HarnessError("invalid_agent_command", "Use a Skill id or a double-quoted Skill name.", "agents") from exc
        if not isinstance(argument, str) or not argument.strip() or len(argument) > 160:
            raise HarnessError("invalid_agent_command", "Supply a Skill id or name of up to 160 characters.", "agents")
        by_id[role_id] = manager.profiles.bind_skill(role_id, argument, remove=action == "unbind", mode=mode)
    elif action not in {"list", "status"}:
        target = argument if action == "use" else action
        if (action != "use" and argument) or not target or any(c.isspace() for c in target):
            raise HarnessError("invalid_agent_command", "Send /agent <id> on its own, then send your task.", "agents")
        profile = manager.profiles.get(target)
        if target != role_id or scope["team_id"]:
            manager.store.set_session_agent(session_id, target, manager.role_workspace(profile))
        role_id = target
    role = by_id.get(role_id)
    summary = {"id": role_id, "name": role["name"] if role else role_id,
               "available": role is not None, "skills": role["skills"] if role else [],
               "model_id": role["model_id"] if role else None}
    message = "Active agent: " + role_id
    if scope["team_id"]:
        message += " · Team seat: " + scope["role_id"]
    if not role:
        message += " (definition unavailable)"
    result = {"run_id": None, "session_id": session_id, "agent": summary, "team_id": scope["team_id"]}
    if action == "list":
        result["agents"] = [{k: a[k] for k in ("id", "name", "description")} for a in listing["agents"]]
        message += "\n\n" + "\n".join("- " + a["id"] + " — " + a["description"] for a in result["agents"])
    else:
        skills = summary["skills"]
        if skills is None:
            message += "\n\nSkills load on demand."
        else:
            modes = role.get("skill_load_modes", {}) if role else {}
            preloaded = [name for name in skills if modes.get(name) != "on-demand"]
            on_demand = [name for name in skills if modes.get(name) == "on-demand"]
            message += "\n\nPreloaded Skills: " + (", ".join(preloaded) or "none")
            if on_demand:
                message += "\n\nOn-demand Skills: " + ", ".join(on_demand)
        if action in {"bind", "unbind"}:
            message += "\n\nSaved for future turns and new chats using this workspace agent."
    return {**result, "message": message}


def select(prompt, skills, profile):
    """Unknown standalone paths remain ordinary chat. Explicit /skill requests fail closed."""
    text = re.sub(r"^/(create|creat|skill)[ \t]+", r"/\1 ", prompt.lstrip().casefold(), count=1)
    for entry in catalog(skills, profile)["commands"]:
        spelling = next((value for value in (entry["command"], *entry["aliases"]) if begins(text, value.casefold())), None)
        if spelling:
            if entry["kind"] in {"mode", "goal", "workflow", "feedback"}:
                return entry, None
            if entry.get("skill_id") == "create-agent" and AGENT_DRAFT_REQUEST.search(text[len(spelling):]):
                entry = {**entry, "preview_only": True}
            return entry, load_selected_skill(skills, entry["skill_id"], profile)
    protected = ("/create", "/creat", "/create-skill", "/create-agent", "/skill", "/draft-request")
    if any(begins(text, prefix) for prefix in protected):
        raise HarnessError("command_unavailable", "This command is unavailable in the current role. Type / to see its commands.", "command")
    return None, None


def load_selected_skill(skills, skill_id, profile):
    if not skill_available(skill_id, profile["tools"]):
        raise HarnessError("command_unavailable", "This Skill is unavailable in the active role.", "command")
    selected = skills.read_skill(skill_id)
    if selected["truncated"]:
        raise HarnessError("skill_too_large", "The selected Skill exceeds the 30,000 character turn limit.", "command")
    return {"id": selected["skill_id"], "instructions": selected["instructions"], "sha256": selected["sha256"]}


def mode_profile(profile, command, root):
    from .prompts import prompt_text
    mode = command["command"][1:]
    return {**profile, "tools": sorted(READ_TOOLS.intersection(profile["tools"])),
            "instructions": profile["instructions"] + "\n\n" + prompt_text("mode-" + mode, root)}
