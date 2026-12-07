"""Workspace role discovery, approved capability mappings and scoped Skill resolution."""
from codecs import BOM_UTF8
from pathlib import Path
from threading import RLock

from .agent_formats import (CLAUDE_TOOLS, MAX_BODY, MAX_SOURCE, REQUEST_GRANTS, REQUEST_READ, SKILL_LOAD_MODES, agent_id,
                            export_profile, invalid, markdown, parse_profile)
from .agent_formats import with_profile_field
from .browser_testing import BROWSER_TOOLS
from .errors import HarnessError
from .prompts import prompt_path, prompt_text
from .runtime.files import FileTools
from .runtime.paths import digest, inside, text_file, walk
from .runtime.skills import SkillRegistry


SKILL_DIRS = (".claude/skills", ".agents/skills", ".github/skills")
AGENT_DIRS = {".claude/agents": ("claude", ".md"), ".codex/agents": ("codex", ".toml"),
              ".github/agents": ("copilot", ".md")}
PROJECT_NOTES = {"agents.md", "claude.md", "copilot-instructions.md", "readme.md", "skill.md"}
SKILL_READ = {"list_skills", "read_skill", "read_skill_resource"}
MCP_READ = {"mcp_list_tools", "mcp_read"}
READ = {"list_files", "read_file", "read_document", "search_files", "read_diff"} | SKILL_READ | MCP_READ
REQUEST_DRAFT = REQUEST_READ | {"learn_document", "save_request_checklist"}
CODE = READ | {"write_file", "edit_file", "run_command", "run_python_script", "run_notebook",
               "run_jupyter_cell", "run_jupyter_script", "run_jupyter_notebook_cell", "web_search",
               "read_github_issue", "computer_open"}
BOARD = {"team_board", "read_team_chat", "read_team_task", "send_team_message", "inspect_changes"}
BROWSER_TEAM_TOOLS = {"list_browser_scenarios", "test_browser_scenario"}
LEAD = {"delegate_task", "submit_plan", "prepare_release", "answer_team_question"}
BUILDER = {"create_agent", "list_agents", "preview_agent", "save_agent", "export_agent"}


def direct_agent_format(relative):
    folder, name = relative.parent.as_posix().lower(), relative.name.lower()
    return {".github": "copilot", ".claude": "claude"}.get(folder) if name == "agent.md" else None


def source_conflict():
    return HarnessError("file_conflict", "The workspace or agent source changed. Reopen the agent before saving.", "agents")

# Keep the full legacy tool surface available to the General role on its own.
BUILTINS = {
    "general": ("General", "Help with questions, writing, analysis and tasks that call for tools or teammates.",
                CODE | BOARD | LEAD | BUILDER | REQUEST_DRAFT | {"mcp_write", "assemble_team", "approve_plan", "write_skill_file", "list_available_skills", "install_skills"}),
    "agent-builder": ("Agent Builder", "Create reusable agents from a description or an existing native profile.",
                      READ | BOARD | BUILDER | REQUEST_GRANTS["knowledge-read"]),
    "product-manager": ("Product Manager", "Translate user intent into acceptance criteria, a plan and handoffs.",
                        READ | BOARD | LEAD | REQUEST_DRAFT),
    "request-writer": ("Request Writer", "Draft a request checklist using the workspace's reference documents.",
                       READ | REQUEST_DRAFT),
    "request-auditor": ("Request Auditor", "Check a saved request against the source requirements and record gaps.",
                        READ | REQUEST_READ | {"audit_request_checklist"}),
    "testing": ("Testing Agent", "Exercise a local web application and report its visible behavior.", BROWSER_TOOLS),
    "planner": ("Planner", "Inspect the work and propose an implementable plan.",
                READ | BOARD | {"submit_plan"}),
    "coding": ("Coding", "Implement the approved task and verify its behavior.",
               CODE | BOARD | BROWSER_TEAM_TOOLS),
    "reviewer": ("Reviewer", "Independently review changes against the approved plan.",
                 READ | BOARD | {"submit_review"}),
    "challenger": ("Challenger", "Challenge assumptions, edge cases and evidence before release.",
                   READ | BOARD | {"submit_review"}),
}


class ScopedSkills(SkillRegistry):
    """A snapshot of the permitted Skills and any instructions configured for preload."""
    def __init__(self, workspace, installed, names, modes=None):
        self.root = installed.root
        self.skills, self.warnings, self.preloaded = {}, [], []
        self.load_modes = {}
        modes = modes or {}
        if not names:
            return
        catalogs = [installed]
        roots = {installed.root}
        for name in SKILL_DIRS:
            folder = inside(workspace, name)
            if folder.is_dir() and folder not in roots:
                catalogs.append(SkillRegistry(folder))
                roots.add(folder)
        length = 0
        for name in names:
            matches = {entry["root"]: entry for catalog in catalogs for entry in catalog.skills.values()
                       if name in (entry["id"], entry["name"])}
            if len(matches) != 1:
                reason = "matches multiple Skill folders" if matches else "is unavailable"
                raise invalid(f"Skill '{name}' {reason}. Use a unique installed or workspace Skill id or name.")
            entry = next(iter(matches.values()))
            key = entry["id"]
            mode = modes.get(name, modes.get(key, "always"))
            if key in self.skills:
                if self.skills[key]["root"] == entry["root"]:
                    if self.load_modes[key] != mode:
                        raise invalid(f"Choose one load mode for Skill '{key}'.")
                    continue
                raise invalid(f"Two selected Skills have the same folder id '{key}'. Use distinct folder ids.")
            self.skills[key] = entry
            self.load_modes[key] = mode
            if mode == "on-demand":
                continue
            data, instructions = text_file(inside(entry["root"], "SKILL.md", True))
            length += len(instructions)
            if length > 30000:
                raise invalid("Selected Skill instructions exceed the 30,000 character preload limit. Choose fewer or smaller Skills.")
            self.preloaded.append({"id": key, "instructions": instructions, "sha256": digest(data)})


class AgentProfiles:
    def __init__(self, settings, skills):
        self.settings = settings
        self.skills = skills
        self._lock = RLock()

    def scoped_skills(self, profile):
        if profile is None or profile["skills"] is None:
            return self.skills
        return ScopedSkills(self.settings.workspace, self.skills, profile["skill_names"], profile.get("skill_load_modes"))

    def _builtin(self, role_id):
        name, description, allowed = BUILTINS[role_id]
        return {"id": role_id, "name": name, "description": description,
                "instructions": prompt_text(role_id, self.settings.root),
                "tools": sorted(allowed), "skills": [] if role_id == "testing" else None, "skill_names": [], "model_id": None,
                "max_turns": None, "builtin": True, "source_format": "prompt",
                "source_path": None, "sha256": "", "warnings": []}

    def _parse(self, content, format, filename, model_id):
        source_info = {}
        fields, body, native_model, stored_binding, warnings = parse_profile(content, format, filename, source_info=source_info)
        role_id = fields["name"]
        if role_id in BUILTINS:
            raise invalid(f"'{role_id}' is a built-in role. Choose a different id for a workspace agent.")
        selected = model_id or stored_binding
        if selected is not None:
            if not isinstance(selected, str) or selected not in self.settings.models:
                raise invalid("Choose an existing configured Agentlab model connection.")
            fields["x-bat-model-connection"] = selected
            warnings.append(f"Agentlab uses connection '{selected}'. Other hosts use their native model setting.")
        elif native_model != "inherit":
            matches = [k for k, cfg in self.settings.models.items() if cfg.model == native_model]
            if native_model in self.settings.models:
                selected = native_model
            elif len(matches) == 1:
                selected = matches[0]
            else:
                raise invalid(f"Model '{native_model}' needs an explicit configured Agentlab connection. Choose one or use inherit.")
            if format != "claude":
                fields["x-bat-model-connection"] = selected
        names = fields.get("skills", [])
        scope = ScopedSkills(self.settings.workspace, self.skills, names, fields.get("x-bat-skill-load"))
        if names:
            warnings.append("Agent Lab restricts Skill instructions, resources and scripts to the bound Skills.")
        elif "Skill" in fields["tools"]:
            warnings.append("This custom role has an empty Skill catalog. List Skill names in skills to make them available.")
        if "Bash" in fields["tools"]:
            warnings.append("Approved local process execution has the current operating-system account's access. Agentlab file and Skill scopes apply to Agentlab tools.")
        allowed = {item for tool in fields["tools"] for item in CLAUDE_TOOLS[tool]}
        for grant in fields.get("x-bat-request-grants", ()):
            allowed.update(REQUEST_GRANTS[grant])
        if fields.get("x-bat-mcp") in {"read", "write"}:
            allowed |= MCP_READ
        if fields.get("x-bat-mcp") == "write":
            allowed.add("mcp_write")
        allowed = sorted(allowed)
        role = {"id": role_id, "name": source_info.get("display_name", role_id), "description": fields["description"], "instructions": body,
                "tools": allowed, "skills": list(scope.skills), "skill_names": names, "skill_load_modes": scope.load_modes,
                "model_id": selected,
                "max_turns": fields.get("maxTurns"), "builtin": False, "warnings": warnings,
                "source_format": format, "source_path": f".claude/agents/{role_id}.md", "sha256": ""}
        return role, fields

    def _sources(self, warnings):
        workspace = self.settings.workspace
        for folder in (*AGENT_DIRS, ".github", ".claude"):
            try:
                root = inside(workspace, folder)
                if not root.exists():
                    continue
                if not root.is_dir():
                    raise invalid("Expected an agent directory.")
                if folder not in AGENT_DIRS:
                    for file in sorted(root.iterdir()):
                        format = direct_agent_format(file.relative_to(workspace))
                        if format:
                            yield file, format
                else:
                    format, suffix = AGENT_DIRS[folder]
                    for file in walk(root):
                        name = file.name.lower()
                        if folder == ".claude/agents" and file.suffix.lower() in (".yaml", ".yml"):
                            yield file, "yaml"
                        elif file.suffix.lower() == suffix and name not in PROJECT_NOTES and not name.endswith(".agent.md"):
                            yield file, format
            except (HarnessError, OSError) as exc:
                warnings.append(f"{folder}: {exc.message if isinstance(exc, HarnessError) else 'Directory could not be read.'}")

    def _scan(self):
        found, paths, warnings = {}, {}, []
        for file, format in self._sources(warnings):
            relative = file.relative_to(self.settings.workspace).as_posix()
            try:
                file = inside(self.settings.workspace, relative, True)
                if file.stat().st_size > MAX_SOURCE * 4:
                    raise invalid("Agent file is too large.")
                data, source = text_file(file)
                role, fields = self._parse(source, format, file.name, None)
                role.update(sha256=digest(data), source_path=relative)
                role_id = role["id"]
                paths.setdefault(role_id, []).append(relative)
                found[role_id] = (role, fields)
            except (HarnessError, OSError) as exc:
                message = exc.message if isinstance(exc, HarnessError) else "Agent file could not be read."
                warnings.append(f"{relative}: {message}")
        for role_id, sources in paths.items():
            if len(sources) > 1:
                del found[role_id]
                warnings.append(f"Duplicate agent id '{role_id}' in {', '.join(sources)}. Rename one of its definitions.")
        return found, warnings

    def catalog(self):
        with self._lock:
            custom, warnings = self._scan()
            builtins = []
            for role_id in BUILTINS:
                try:
                    builtins.append(self._builtin(role_id))
                except HarnessError as exc:
                    warnings.append(f"{role_id}: {exc.message}")
            return {"agents": builtins + [entry[0] for entry in custom.values()], "warnings": warnings,
                    "workspace": str(self.settings.workspace)}

    def _lookup(self, role_id):
        agent_id(role_id)
        if role_id in BUILTINS:
            role = self._builtin(role_id)
            allowed = set(role["tools"])
            portable = [key for key, group in CLAUDE_TOOLS.items() if set(group) <= allowed]
            return role, {"name": role_id, "description": role["description"], "tools": portable}
        with self._lock:
            custom, _ = self._scan()
            if role_id not in custom:
                raise HarnessError("unknown_agent", f"Agent '{role_id}' is unavailable in the current workspace. Check the agent catalog warnings.", "agents")
            return custom[role_id]

    def get(self, role_id="general"):
        return self._lookup(role_id)[0]

    def check_workspace(self, workspace):
        if workspace is not None and Path(workspace) != self.settings.workspace:
            raise source_conflict()

    def _source(self, role):
        role_id = role["id"]
        if role["builtin"]:
            target = f"config/prompts/{role_id}.md"
            path = prompt_path(role_id, self.settings.root)
            override = path == inside(self.settings.root, target)
            loaded = target if override else f"agent_harness/prompts/{role_id}.md"
        else:
            target = loaded = role["source_path"]
            path = inside(self.settings.workspace, target, True)
            override = True
        data, content = text_file(path)
        return {"role_id": role_id, "format": role["source_format"], "source_path": target, "loaded_from": loaded,
                "content": content, "sha256": digest(data) if override else "",
                "workspace": str(self.settings.workspace)}, data.startswith(BOM_UTF8)

    def source(self, role_id, workspace=None):
        with self._lock:
            self.check_workspace(workspace)
            return self._source(self.get(role_id))[0]

    def bind_skill(self, role_id, name, *, remove=False, mode=None):
        with self._lock:
            role, fields = self._lookup(role_id)
            if role["source_format"] not in {"claude", "yaml"}:
                raise invalid("Bind persistent Skills to a workspace Claude or YAML agent. Ask General to /create agent "
                              "with your Skills, or use /skill <id> for one turn.")
            def skill_id(label):
                scope = ScopedSkills(self.settings.workspace, self.skills, [label], {label: "on-demand"})
                return next(iter(scope.skills))

            selected = skill_id(name)
            names = role["skill_names"]
            bound = [label for label in names if skill_id(label) == selected]
            modes = dict(fields.get("x-bat-skill-load", {}))
            if remove:
                updated = [label for label in names if label not in bound]
                for label in bound:
                    modes.pop(label, None)
            else:
                updated = names if bound else [*names, selected]
                if mode is not None and mode not in SKILL_LOAD_MODES:
                    raise invalid("Choose on-demand or always for the Skill load mode.")
                if mode is not None or not bound:
                    for label in bound or [selected]:
                        modes[label] = mode or "on-demand"
            if updated == names and modes == fields.get("x-bat-skill-load", {}):
                return role
            source, _ = self._source(role)
            if source["sha256"] != role["sha256"]:
                raise source_conflict()
            content = with_profile_field(source["content"], source["format"], "skills", updated)
            if modes or "x-bat-skill-load" in fields:
                content = with_profile_field(content, source["format"], "x-bat-skill-load", modes)
            return self.edit_source(role_id, content=content, source_path=source["source_path"],
                                    expected_sha256=source["sha256"], workspace=source["workspace"], save=True)["agent"]

    def edit_source(self, role_id, *, content, source_path, expected_sha256, workspace, save):
        """Validate and optionally save the original file pinned by the editor."""
        with self._lock:
            self.check_workspace(workspace)
            try:
                role = self.get(role_id)
                opened, bom = self._source(role)
            except HarnessError as exc:
                if exc.code in {"unknown_agent", "file_not_found", "invalid_prompt"}:
                    raise source_conflict() from exc
                raise
            if source_path != opened["source_path"] or expected_sha256 != opened["sha256"]:
                raise source_conflict()
            content = content.removeprefix("\ufeff")
            old = opened["content"]
            if "\r\n" in old and "\n" not in old.replace("\r\n", ""):
                content = content.replace("\r\n", "\n").replace("\n", "\r\n")
            if role["builtin"]:
                if not content.strip() or len(content.strip()) > MAX_BODY or "\x00" in content:
                    raise invalid(f"Provide prompt instructions of 1 to {MAX_BODY} characters.")
                try:
                    content.encode("utf-8")
                except UnicodeError as exc:
                    raise invalid("Use valid UTF-8 prompt text.") from exc
                role["instructions"] = content.strip()
                root = self.settings.root
            else:
                role, _ = self._parse(content, opened["format"], Path(source_path).name, None)
                if role["id"] != role_id:
                    raise invalid("Keep the existing agent id so saved conversations can reopen. Create a new role for a new id.")
                role.update(source_path=source_path, sha256=expected_sha256)
                root = self.settings.workspace
            if save:
                changed = FileTools(root, self.settings.state_dir).write_file(
                    source_path, ("\ufeff" if bom else "") + content, expected_sha256)
                role["sha256"] = changed["sha256"]
            return {"agent": role, "warnings": role["warnings"]}

    def preview(self, content, format="claude", model_id=None, filename="", expected_sha256="", target_format=None,
                workspace=None):
        with self._lock:
            self.check_workspace(workspace)
            if isinstance(filename, str) and filename.lower() == ".agent.md":
                raise invalid("Use agent.md as the profile filename.")
            role, fields = self._parse(content, format, filename, model_id)
            custom, scan_warnings = self._scan()
            if any(f"Duplicate agent id '{role['id']}'" in note for note in scan_warnings):
                raise invalid("Resolve duplicate workspace agent definitions before saving.")
            target_content = markdown(fields, role["instructions"])
            role["source_format"] = "claude"
            if role["id"] in custom:
                current = custom[role["id"]][0]
                role.update(source_path=current["source_path"], source_format=current["source_format"], sha256=current["sha256"])
                if format == current["source_format"] and model_id is None:
                    target_content = content
                elif current["source_format"] != "claude":
                    role["warnings"].append("Edit the existing native source in its original format to save this role.")
            elif format == "copilot":
                role["name"] = role["id"]
            result = {"agent": role, "filename": Path(role["source_path"]).name,
                      "content": target_content, "warnings": role["warnings"]}
            if target_format is not None:
                result["export"] = export_profile(fields, role["instructions"], role["tools"], target_format,
                                                  model_bound=bool(role["model_id"]))
            return result

    def save(self, content, format="claude", model_id=None, filename="", expected_sha256="", workspace=None):
        with self._lock:
            result = self.preview(content, format, model_id, filename, workspace=workspace)
            role = result["agent"]
            if role["sha256"]:
                if role["source_format"] != "claude" and (format != role["source_format"] or model_id is not None):
                    raise invalid("Edit the existing native source in its original format. Set a compatible model in that file.")
                if not expected_sha256:
                    raise HarnessError("file_conflict", "Read the existing file and supply its current SHA256 before saving.", "agents")
                changed = self.edit_source(role["id"], content=result["content"], source_path=role["source_path"],
                                           expected_sha256=expected_sha256, workspace=workspace, save=True)
                return {**result, **changed}
            # Revalidate the target through the same SHA and atomic replace path as workspace edits.
            changed = FileTools(self.settings.workspace, self.settings.state_dir).write_file(
                role["source_path"], result["content"], expected_sha256)
            role["sha256"] = changed["sha256"]
            return result

    def export(self, role_id, format="claude"):
        role, fields = self._lookup(role_id)
        result = export_profile(fields, role["instructions"], role["tools"], format, model_bound=bool(role["model_id"]))
        return {**result, "sha256": role["sha256"]}
