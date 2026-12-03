import json
import uuid
from ..chat_commands import skill_available
from ..errors import HarnessError
from ..prompts import prompt_text


HUB_EXECUTION = {"run_jupyter_cell", "run_jupyter_script", "run_jupyter_notebook_cell"}
TOOL_GUIDES = {
    "workspace-edits": {"edit_file", "write_file"},
    "local-execution": {"run_command", "run_python_script", "run_notebook"},
    "hub-connected": HUB_EXECUTION,
    "web-search": {"web_search"},
    "skill-discovery": {"list_skills"},
    "skill-authoring": {"write_skill_file"},
    "agent-definitions": {"preview_agent"},
    "team-delegation": {"delegate_task"},
    "request-drafting": {"save_request_checklist"},
}


def system_prompt(skills, mode, profile=None, *, tool_names=None, hub_status=None, prompt_root=None,
                  requested_skill=None):
    # Direct catalog previews may not have a resolved run registry. Only advertise known capabilities.
    if tool_names is None:
        tool_names = {"list_skills"} & set((profile or {}).get("tools", ["list_skills"]))
    names = set() if mode == "disabled" else set(tool_names)
    sections = [prompt_text("shared", prompt_root)]
    if profile is not None:
        sections.append(f"Active agent: {profile['name']} ({profile['id']})\n{profile['instructions']}")
        if profile.get("builtin") is False:
            sections.append(prompt_text("workspace-agent", prompt_root))
    sections.extend(prompt_text(guide, prompt_root) for guide, tools in TOOL_GUIDES.items() if names & tools)
    if not names:
        sections.append(prompt_text("text-only", prompt_root))
    if (mode != "disabled" and hub_status and hub_status["target"] == "jupyterhub" and not hub_status["connected"]
            and (profile is None or HUB_EXECUTION.intersection(profile.get("tools", ())))):
        sections.append(prompt_text("hub-disconnected", prompt_root))
    if "list_skills" in names:
        catalog = [entry for entry in skills.list_skills()["skills"] if skill_available(entry["id"], names)]
        available = json.dumps(catalog, ensure_ascii=False) if len(json.dumps(catalog)) <= 12000 else f"{len(catalog)} entries."
        sections.append("Available Skills (catalog metadata)\n" + available)

    preloaded = [item for item in getattr(skills, "preloaded", ())
                 if requested_skill is None or item["id"] != requested_skill["id"]]
    if preloaded:
        sections.append("Role-preloaded Skill guidance within the active permissions\n" + json.dumps(preloaded, ensure_ascii=False))
    if requested_skill is not None:
        selected = {"id": requested_skill["id"], "instructions": requested_skill["instructions"]}
        sections.append("User-selected Skill for this turn only, within the active role and permissions\n"
                        + json.dumps(selected, ensure_ascii=False))

    if mode == "json":
        sections.append(prompt_text("json-protocol", prompt_root))
        if names:
            sections.append(prompt_text("json-tools", prompt_root))
    return "\n\n".join(sections)

def json_action(message):
    try:
        value = json.loads(message["content"])
        if not isinstance(value, dict):
            raise ValueError()
        if value.get("action") == "final" and set(value) == {"action","content"} and isinstance(value["content"],str):
            return value["content"], []
        if (value.get("action") == "tool" and set(value) == {"action","name","arguments"}
                and isinstance(value["name"],str) and isinstance(value["arguments"],dict)):
            return None, [{"id":uuid.uuid4().hex, "type":"function",
                           "function":{"name":value["name"],"arguments":json.dumps(value["arguments"])}}]
        raise ValueError()
    except (ValueError, TypeError, KeyError) as exc:
        raise HarnessError("invalid_tool_protocol", "Expected a single JSON action object. No code was executed.", "model") from exc

def repair_incomplete(messages):
    # Native protocol must have a result for every prior call, including interrupted calls.
    result = []
    index = 0
    while index < len(messages):
        msg = messages[index]
        result.append(msg)
        index += 1
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            returned = set()
            while index < len(messages) and messages[index].get("role") in ("tool", "system", "developer"):
                if messages[index]["role"] == "tool":
                    returned.add(messages[index].get("tool_call_id"))
                result.append(messages[index])
                index += 1
            for call in msg["tool_calls"]:
                if call["id"] not in returned:
                    result.append({"role":"tool", "tool_call_id":call["id"],
                        "content":json.dumps({"ok":False,"error":{"code":"execution_unknown",
                        "message":"Previous run interrupted. Verify files/results before acting; do not blindly replay."}})})
    return result

def wire_messages(messages, mode, *, continue_tool_reasoning=False):
    # Session persistence is protocol-neutral enough to switch model/tool modes.
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
    result = []
    for i, m in enumerate(messages):
        # Legacy transcripts can carry an old role. The runtime owns the current system message.
        if m["role"] in ("system", "developer"):
            continue
        if mode in ("json", "disabled") and m.get("tool_calls"):
            for call in m["tool_calls"]:
                result.append({"role":"assistant","content":json.dumps({
                    "action":"tool","name":call["function"]["name"],
                    "arguments":json.loads(call["function"]["arguments"])})})
        elif mode in ("json", "disabled") and m["role"] == "tool":
            result.append({"role":"user","content":"TOOL_RESULT " + m["content"]})
        else:
            outgoing = {k:v for k,v in m.items() if not k.startswith("_")}
            if (continue_tool_reasoning and mode == "native" and i > last_user >= 0
                    and m["role"] == "assistant" and m.get("tool_calls") and m.get("_reasoning")):
                outgoing["reasoning_content"] = m["_reasoning"]
            result.append(outgoing)
    return result
