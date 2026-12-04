"""Translate the portable subset of native agent files into Agentlab capabilities."""
import json
import re
import tomllib
from pathlib import PureWindowsPath

import yaml

from .errors import HarnessError


CLAUDE_TOOLS = {
    "Read": ("read_file", "read_document"), "Glob": ("list_files",), "Grep": ("search_files",),
    "Edit": ("edit_file",), "Write": ("write_file",),
    "Bash": ("run_command", "run_python_script", "run_notebook"),
    "Skill": ("list_skills", "read_skill", "read_skill_resource"), "WebSearch": ("web_search",),
}
REQUEST_GRANTS = {
    "knowledge-read": {"list_knowledge", "search_knowledge"},
    "checklist-read": {"list_request_checklists", "get_request_checklist"},
}
REQUEST_READ = set().union(*REQUEST_GRANTS.values())
REQUEST_GRANTS["checklist-draft"] = REQUEST_READ | {"save_request_checklist"}
SKILL_LOAD_MODES = ("on-demand", "always")
COPILOT_TOOLS = {
    "read": ("Read",), "search": ("Glob", "Grep"), "edit": ("Edit", "Write"),
    "execute": ("Bash",), "web": ("WebSearch",),
}
COPILOT_ALIASES = {
    "notebookread": "read", "glob": "search", "grep": "search", "multiedit": "edit",
    "write": "edit", "notebookedit": "edit", "shell": "execute", "bash": "execute",
    "powershell": "execute", "websearch": "web", "webfetch": "web",
}
VSCODE_TOOLS = {
    "read/readFile": "Read", "search/listDirectory": "Glob", "search/fileSearch": "Glob",
    "search/textSearch": "Grep", "edit/editFiles": "Edit", "execute/runInTerminal": "Bash",
}
COPILOT_INVOCATION_DEFAULTS = {"user-invocable": True, "disable-model-invocation": False, "infer": True}
COPILOT_FIELDS = {
    "name", "description", "model", "tools", "target", "metadata", "argument-hint", *COPILOT_INVOCATION_DEFAULTS,
}
READ_DEFAULT = ["Read", "Glob", "Grep"]
CODEX_FEATURES = {"shell_tool", "apps", "plugins", "memories", "request_permissions_tool"}
CODEX_MODEL_OPTIONS = {"model_reasoning_effort", "model_reasoning_summary", "model_verbosity"}
MAX_SOURCE = 80000
MAX_BODY = 30000
CODEX_NOTE = "Codex inherits its parent sandbox and tools. Set the parent sandbox and permissions for this role before use."
CODEX_MARKER = "# BAT portable tools = "


def invalid(message):
    return HarnessError("invalid_agent", message, "agents")


def agent_id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value)
            or PureWindowsPath(value).is_reserved()):
        raise invalid("Use a portable agent id of up to 64 lowercase letters, numbers and hyphens.")
    return value


def as_names(value, field, maximum=64):
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if (not isinstance(value, list) or len(value) > maximum
            or any(not isinstance(name, str) or not name.strip() or len(name) > 160 for name in value)):
        raise invalid(f"{field} must be a list of up to {maximum} nonempty names.")
    return list(dict.fromkeys(name.strip() for name in value))


class FrontmatterLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent) or len(self.states) > 30:
            raise invalid("Agent frontmatter requires direct values and at most 30 nesting levels.")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in node.value:
            name = self.construct_object(key, deep=deep)
            if not isinstance(name, str) or name in result:
                raise invalid("Agent frontmatter requires unique string keys.")
            result[name] = self.construct_object(value, deep=deep)
        return result


def read_source(content, format, *, allow_plain=False):
    if not isinstance(content, str) or len(content) > MAX_SOURCE or "\x00" in content:
        raise invalid(f"Use a UTF-8 agent file of up to {MAX_SOURCE} characters.")
    try:
        content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise invalid("Use valid UTF-8 agent text.") from exc
    content = content.removeprefix("\ufeff").replace("\r\n", "\n")
    try:
        if format == "yaml":
            meta = yaml.load(content, Loader=FrontmatterLoader)
            if not isinstance(meta, dict):
                raise invalid("Agent YAML must be a mapping.")
            prompts = [key for key in ("instructions", "system_prompt") if key in meta]
            if len(prompts) != 1:
                raise invalid("Provide exactly one YAML instruction field: instructions or system_prompt.")
            body = meta.pop(prompts[0])
        elif format == "codex":
            meta = tomllib.loads(content)
            body = meta.pop("developer_instructions", None)
        elif format in {"claude", "copilot"}:
            start = content.lstrip() if format == "copilot" else content
            lines = start.splitlines(keepends=True)
            if lines and lines[0].rstrip() == "---":
                end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
                if end is None:
                    raise invalid("Close the YAML frontmatter with a --- line.")
                header = lines[1:end]
                meta = yaml.load("".join(header), Loader=FrontmatterLoader)
                if (format == "copilot" and meta is None
                        and all(not line.strip() or line.lstrip().startswith("#") for line in header)):
                    meta = {}
                body = "".join(lines[end + 1:])
            elif format == "copilot" and allow_plain and not re.match(r"---(?:\s|$)", start):
                # A missing opening delimiter must not turn a tool or invocation restriction into prose.
                key = re.match(r"([\w-]+):(?=\s|$)", start)
                if key and (key[1] in COPILOT_FIELDS or key[1] in {"mcp-servers", "hooks", "agents", "strict-tools-list"}
                            or any(line.rstrip() == "---" for line in lines)):
                    raise invalid("Place Copilot metadata between --- lines before the instructions.")
                meta, body = {}, content
            else:
                raise invalid("Place YAML frontmatter between --- lines at the start of the file.")
        else:
            raise invalid("Choose yaml, claude, codex or copilot as the agent format.")
    except (ValueError, OverflowError, yaml.YAMLError, RecursionError) as exc:
        raise invalid("Agent metadata could not be parsed. Check the selected format and syntax.") from exc
    if not isinstance(meta, dict):
        raise invalid("Agent metadata must be a mapping.")
    if not isinstance(body, str) or not body.strip() or len(body.strip()) > MAX_BODY:
        raise invalid(f"Provide agent instructions of 1 to {MAX_BODY} characters.")
    return meta, body.strip()


def markdown(meta, body):
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True) + "---\n\n" + body + "\n"


def with_profile_field(content, format, field, value):
    """Change one validated YAML field while retaining the other source text."""
    before, header, after = "", content, ""
    if format == "claude":
        lines = content.splitlines(keepends=True)
        end = next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")
        before, header, after = lines[0], "".join(lines[1:end]), "".join(lines[end:])
    node = yaml.compose(header, Loader=FrontmatterLoader)
    value = json.dumps(value, ensure_ascii=False)
    for key, old in node.value:
        if key.value != field:
            continue
        start = header.index(":", key.end_mark.index) + 1
        # A block sequence ends at the next key, after intervening comments.
        last = old
        if isinstance(old, yaml.SequenceNode) and not old.flow_style:
            last = old.value[-1]
        elif isinstance(old, yaml.MappingNode) and not old.flow_style:
            last = old.value[-1][1]
        end = last.end_mark.index
        end = start + len(header[start:end].rstrip())
        return before + header[:start] + " " + value + header[end:] + after
    if node.flow_style:
        end = node.end_mark.index - 1
        return before + header[:end] + ", " + field + ": " + value + header[end:] + after
    # Insert at the first mapping key, after any YAML directives and leading comments.
    start = node.value[0][0].start_mark.index
    indent = " " * node.value[0][0].start_mark.column
    newline = "\r\n" if "\r\n" in header else "\n"
    return before + header[:start] + field + ": " + value + newline + indent + header[start:] + after


def copilot_details(meta, filename, body, warnings):
    target = meta.get("target", "vscode")
    if target not in ("vscode", "github-copilot"):
        raise invalid("Copilot target must be vscode or github-copilot.")
    for field, default in COPILOT_INVOCATION_DEFAULTS.items():
        if meta.get(field, default) is not default:
            raise invalid(f"Agentlab supports only {field}: {str(default).lower()} for selectable workspace roles.")
    if "metadata" in meta:
        metadata = meta["metadata"]
        if not isinstance(metadata, dict) or any(not isinstance(value, str) for value in metadata.values()):
            raise invalid("Copilot metadata must be a mapping of string keys to string values.")
    if "argument-hint" in meta and not isinstance(meta["argument-hint"], str):
        raise invalid("Copilot argument-hint must be a string.")
    for field in ("metadata", "argument-hint"):
        if field in meta:
            warnings.append(f"Copilot {field} applies only in the source host.")

    stem = None
    if filename:
        if (not isinstance(filename, str) or "/" in filename or "\\" in filename
                or not filename.lower().endswith(".md")):
            raise invalid("Use a Markdown filename without a directory for the Copilot profile.")
        if filename.startswith("."):
            raise invalid("Use agent.md or a named Markdown file for the Copilot profile.")
        stem = re.sub(r"(?:\.agent)?\.md$", "", filename, flags=re.I)
    display = meta.get("name", stem)
    if not isinstance(display, str) or not display.strip() or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", display):
        raise invalid("Provide a single-line Copilot name or a source filename for the display name.")
    desc = meta.get("description")
    if "description" not in meta and target != "github-copilot":
        first = body.splitlines()[0]
        heading = re.match(r"#{1,6}[ \t]+(.*)", first)
        desc = (re.sub(r"[ \t]#+[ \t]*$", "", heading[1]) if heading else first)[:2000]
    return stem if stem is not None else display, display.strip(), desc


def parse_profile(content, format, filename="", *, source_info=None):
    """Populate optional catalog metadata separately from the portable Claude fields."""
    meta, body = read_source(content, format, allow_plain=bool(filename))
    if format == "yaml":
        format = "claude"
    warnings = []
    base = {"name", "description", "model"}
    supported = {
        "claude": base | {"tools", "disallowedTools", "skills", "maxTurns", "permissionMode", "color", "effort",
                          "x-bat-model-connection", "x-bat-mcp", "x-bat-request-grants", "x-bat-skill-load"},
        "copilot": COPILOT_FIELDS,
        "codex": base | {"features", "sandbox_mode"} | CODEX_MODEL_OPTIONS,
    }
    unsupported = sorted(set(meta) - supported[format])
    if unsupported:
        raise invalid("Agentlab cannot enforce profile fields " + ", ".join(unsupported) + ".")
    name = meta.get("name")
    desc = meta.get("description")
    display_name = None
    if format == "copilot":
        name, display_name, desc = copilot_details(meta, filename, body, warnings)
    if not isinstance(desc, str) or not desc.strip() or len(desc.strip()) > 2000:
        raise invalid("Provide a description of 1 to 2000 characters.")
    if format != "claude" and isinstance(name, str):
        name = re.sub(r"[ _]+", "-", name.strip().lower())
    role_id = agent_id(name)
    fields = {"name": role_id, "description": desc.strip()}
    mode = meta.get("permissionMode", "default")
    if mode not in ("default", "manual", "plan"):
        raise invalid("Agentlab supports default, manual and plan permission modes. Other source permission modes cannot be enforced.")
    if "permissionMode" in meta:
        fields["permissionMode"] = mode
        if mode != "plan":
            warnings.append("Agentlab uses the approval mode selected for this conversation.")
    if "maxTurns" in meta:
        steps = meta["maxTurns"]
        if type(steps) is not int or not 1 <= steps <= 200:
            raise invalid("Use a maxTurns value between 1 and 200.")
        fields["maxTurns"] = steps
    if "color" in meta:
        if meta["color"] not in ("red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"):
            raise invalid("Choose a supported Claude Code color.")
        fields["color"] = meta["color"]
        warnings.append("Color is preserved for Claude Code. Agentlab uses its own role display.")
    if "effort" in meta:
        if meta["effort"] not in ("low", "medium", "high", "xhigh", "max"):
            raise invalid("Choose a supported Claude Code effort level.")
        fields["effort"] = meta["effort"]
        warnings.append("Claude Code effort is preserved in the canonical file. Agentlab uses the connection's model defaults.")
    if "skills" in meta:
        fields["skills"] = as_names(meta["skills"], "skills", maximum=16)
    if "x-bat-skill-load" in meta:
        modes = meta["x-bat-skill-load"]
        if (not isinstance(modes, dict) or set(modes) - set(fields.get("skills", ()))
                or any(mode not in SKILL_LOAD_MODES for mode in modes.values())):
            raise invalid("Use x-bat-skill-load to give a bound Skill the mode on-demand or always.")
        fields["x-bat-skill-load"] = modes
    portable = []
    if format == "codex":
        sandbox = meta.get("sandbox_mode")
        if "sandbox_mode" in meta and sandbox not in ("read-only", "workspace-write"):
            raise invalid("Agentlab supports read-only and workspace-write as narrowed Codex imports.")
        for option in sorted(CODEX_MODEL_OPTIONS & meta.keys()):
            if not isinstance(meta[option], str) or not meta[option]:
                raise invalid(f"{option} must be a native model preference string.")
            warnings.append(f"Agentlab uses its configured model defaults and omits the source preference {option}.")
        features = meta.get("features", {})
        if not isinstance(features, dict) or set(features) - CODEX_FEATURES or any(v is not False for v in features.values()):
            raise invalid("Only supported Codex feature reductions set to false can be imported.")
        portable = READ_DEFAULT.copy()
        if sandbox == "workspace-write":
            portable += ["Edit", "Write"]
        # Our own TOML exports carry the original allow-list as a comment. Native Codex
        # ignores it. Only the first line is metadata, never text inside the prompt.
        first = content.removeprefix("\ufeff").splitlines()[0]
        if first.startswith(CODEX_MARKER):
            try:
                portable = as_names(json.loads(first[len(CODEX_MARKER):]), "portable tools")
            except ValueError as exc:
                raise invalid("Invalid portable tools declaration in Codex export.") from exc
        if features.get("shell_tool") is False:
            portable = [v for v in portable if v != "Bash"]
        if sandbox == "read-only":
            mode = "plan"
            fields["permissionMode"] = "plan"
        elif sandbox == "workspace-write":
            portable = [v for v in portable if v in (*READ_DEFAULT, "Edit", "Write")]
            warnings.append("Agentlab limits workspace-write to its scoped file tools. Local process execution is unavailable for this role.")
        warnings.append("Codex permissions belong to the parent session. Agentlab uses the role's displayed tool list.")
    elif "tools" not in meta:
        portable = READ_DEFAULT.copy()
        warnings.append("The source inherits its host tools. Agentlab defaults this role to Read, Glob and Grep.")
    else:
        for tool in as_names(meta["tools"], "tools"):
            if format == "copilot":
                alias = COPILOT_ALIASES.get(tool.lower(), tool.lower())
                if alias in COPILOT_TOOLS:
                    portable.extend(COPILOT_TOOLS[alias])
                elif meta.get("target") != "github-copilot" and tool in VSCODE_TOOLS:
                    portable.append(VSCODE_TOOLS[tool])
                elif tool == "edit/createFile" and meta.get("target") != "github-copilot":
                    warnings.append("Omitted edit/createFile because Agentlab's Write tool can also overwrite existing files.")
                else:
                    warnings.append(f"Copilot tool omitted because Agentlab has no supported mapping for {tool}.")
            else:
                portable.append(tool)
    denied = set()
    for name in as_names(meta.get("disallowedTools", []), "disallowedTools"):
        # Claude applies a deny specifier to the whole tool for subagents.
        match = re.fullmatch(r"([A-Za-z0-9_-]+)(?:\(.+\))?", name)
        if not match:
            raise invalid(f"Agentlab cannot enforce this disallowedTools pattern: {name}.")
        denied.add(match[1])
    allowed = []
    for name in dict.fromkeys(portable):
        if name not in CLAUDE_TOOLS:
            warnings.append(f"Unavailable Claude tool omitted: {name}.")
        elif name not in denied:
            if mode == "plan" and name not in (*READ_DEFAULT, "Skill"):
                warnings.append(f"Plan mode excludes {name}.")
            else:
                allowed.append(name)
    fields["tools"] = allowed
    if "x-bat-mcp" in meta:
        grant = meta["x-bat-mcp"]
        if grant not in ("read", "write"):
            raise invalid("Choose read or write for x-bat-mcp.")
        if mode == "plan" and grant == "write":
            grant = "read"
            warnings.append("Plan mode restricts MCP access to reads.")
        fields["x-bat-mcp"] = grant
    if "x-bat-request-grants" in meta:
        grants = as_names(meta["x-bat-request-grants"], "x-bat-request-grants", maximum=len(REQUEST_GRANTS))
        if set(grants) - REQUEST_GRANTS.keys():
            raise invalid("Choose knowledge-read, checklist-read or checklist-draft for x-bat-request-grants.")
        if mode == "plan" and "checklist-draft" in grants:
            grants = ["knowledge-read", "checklist-read"]
            warnings.append("Plan mode restricts request access to reads.")
        fields["x-bat-request-grants"] = grants
    native_model = meta.get("model", "inherit")
    if not isinstance(native_model, str) or not native_model.strip() or len(native_model) > 200:
        raise invalid("Choose a single native model name or inherit.")
    if format == "claude":
        if "model" in meta:
            fields["model"] = native_model
    elif native_model != "inherit":
        warnings.append("Agentlab resolves the source model through its configured connections.")
    if source_info is not None:
        source_info["display_name"] = display_name or role_id
    return fields, body, native_model, meta.get("x-bat-model-connection"), warnings


def export_profile(fields, body, runtime_tools, format, *, model_bound=False):
    name = fields["name"]
    warnings = []
    allowed = fields["tools"]
    extra = set(runtime_tools) - {bat for tool in allowed for bat in CLAUDE_TOOLS[tool]}
    if extra:
        warnings.append("Tools available only in Agent Lab include " + ", ".join(sorted(extra)) + ".")
    if fields.get("x-bat-request-grants") and format != "claude":
        warnings.append("Use the Claude-format export to carry request grants to another Agent Lab workspace.")
    if format == "claude":
        fields = {k: v for k, v in fields.items() if k not in {"x-bat-model-connection", "x-bat-mcp"}}
        if model_bound:
            warnings.append("The local Agentlab connection binding is excluded from the portable file.")
        if fields.get("skills") and "Skill" in allowed:
            warnings.append("Claude preloads the named Skills and can discover other host Skills through Skill. Agentlab scopes Skill tools to the named list.")
        if "on-demand" in fields.get("x-bat-skill-load", {}).values():
            warnings.append("On-demand Skill bindings apply in Agent Lab. Claude Code preloads named Skills.")
        result = markdown(fields, body)
        filename = name + ".md"
    elif format == "codex":
        warnings.append(CODEX_NOTE)
        warnings.append("Codex inherits parent Skills. Configure the destination parent to match this role's intended access.")
        if fields.get("skills"):
            warnings.append("Configure these Skills in the Codex parent session: " + ", ".join(fields["skills"]) + ".")
        # Only portable read/edit/execute capabilities can be reconstructed on import.
        # Skill scopes require a separate host configuration.
        ceiling = [tool for tool in allowed if tool != "Skill"]
        lines = [CODEX_MARKER + json.dumps(ceiling), "# " + CODEX_NOTE,
                 "name = " + json.dumps(name), "description = " + json.dumps(fields["description"], ensure_ascii=False),
                 "developer_instructions = " + json.dumps(body, ensure_ascii=False), "", "[features]"]
        reductions = sorted(CODEX_FEATURES - ({"shell_tool"} if "Bash" in ceiling else set()))
        lines.extend(feature + " = false" for feature in reductions)
        result = "\n".join(lines) + "\n"
        filename = name + ".toml"
    elif format == "copilot":
        # A coarse alias can only represent a complete group without granting more tools.
        aliases = [k for k, group in COPILOT_TOOLS.items() if k != "web" and set(group) <= set(allowed)]
        dropped = set(allowed) - {v for k in aliases for v in COPILOT_TOOLS[k]}
        if dropped:
            warnings.append("Omitted tools without an equally narrow Copilot alias: " + ", ".join(sorted(dropped)) + ".")
        if fields.get("skills"):
            warnings.append("Configure these Skills separately in Copilot: " + ", ".join(fields["skills"]) + ".")
        result = markdown({"name": name, "description": fields["description"], "tools": aliases}, body)
        filename = "agent.md"
    else:
        raise invalid("Choose claude, codex or copilot as the export format.")
    if format != "claude" and (model_bound or fields.get("model", "inherit") != "inherit"):
        warnings.append("Select an available model in the destination host. This export inherits its host model.")
    if format != "claude" and "maxTurns" in fields:
        warnings.append("Configure the turn limit in the destination host.")
    return {"content": result, "filename": filename, "warnings": warnings}
