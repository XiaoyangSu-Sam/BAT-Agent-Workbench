"""Workspace role discovery, approved capability mappings and scoped Skill resolution."""
from pathlib import Path
from threading import RLock

from .agent_formats import CLAUDE_TOOLS, MAX_SOURCE, agent_id, export_profile, invalid, markdown, parse_profile
from .errors import HarnessError
from .runtime.files import FileTools
from .runtime.paths import digest, inside, text_file, walk
from .runtime.skills import SkillRegistry


SKILL_DIRS = (".claude/skills", ".agents/skills", ".github/skills")
AGENT_DIRS = (".claude/agents", ".codex/agents", ".github/agents")
SKILL_READ = {"list_skills", "read_skill", "read_skill_resource"}
READ = {"list_files", "read_file", "search_files", "read_diff"} | SKILL_READ
CODE = READ | {"write_file", "edit_file", "run_command", "run_python_script", "run_notebook",
               "run_jupyter_cell", "run_jupyter_script", "run_jupyter_notebook_cell", "web_search"}
BOARD = {"team_board", "read_team_chat", "send_team_message", "inspect_changes"}
LEAD = {"delegate_task", "submit_plan", "prepare_release"}
BUILDER = {"list_agents", "preview_agent", "save_agent", "export_agent"}

# Keep the full legacy tool surface available to the General role on its own.
BUILTINS = {
    "general": ("General", "Coordinate delivery or work directly in a standalone chat.",
                "Own the user's goal and acceptance criteria. Discover role IDs with list_agents and delegate concrete tasks "
                "through delegate_task when available. For requests to create a specialist, use Agent Builder when it is a teammate "
                "or use preview_agent and save_agent to register the requested definition yourself. "
                "Review the plan against the original request. Approve an in-scope plan and ask the user before "
                "material scope changes. Collect independent evidence and report the release decision.",
                CODE | BOARD | LEAD | BUILDER | {"approve_plan", "write_skill_file", "list_available_skills", "install_skills"}),
    "agent-builder": ("Agent Builder", "Create reusable agents from a description or an existing native profile.",
                      "Turn the user's role description into a specific agent with a purpose, working instructions, "
                      "handoff format and only the tools it needs. Use preview_agent to draft a Claude Code file "
                      "with name, description and a portable tools list. Check the preview and its warnings. "
                      "Use save_agent when the user asked to create or update the role. Report its workspace path. "
                      "Previewing alone is enough when the user requested a draft. Use export_agent to produce another native format.",
                      READ | BOARD | BUILDER),
    "product-manager": ("Product Manager", "Translate user intent into acceptance criteria, a plan and handoffs.",
                        "Clarify meaningful product decisions, define observable acceptance criteria and submit_plan. "
                        "Once the plan is approved, hand its bounded implementation to Coding. Track blockers and report "
                        "scope changes to General. Prepare the release only after the required evidence and reviews.",
                        READ | BOARD | LEAD),
    "planner": ("Planner", "Inspect the work and propose an implementable plan.",
                "Gather evidence and separate requirements from assumptions. Submit a plan with scope, dependencies, "
                "deliverables and acceptance checks. Return unresolved decisions to General or the Product Manager.",
                READ | BOARD | {"submit_plan"}),
    "coding": ("Coding", "Implement the approved task and verify its behavior.",
               "Read the approved plan and current files. Make focused changes within its scope. Execute appropriate "
               "checks, report observed results and send exact changed paths, change IDs and remaining gaps to the team.",
               CODE | BOARD),
    "reviewer": ("Reviewer", "Independently review changes against the approved plan.",
                 "Inspect the approved plan, implementation diff and test evidence with inspect_changes. Read relevant "
                 "files, identify concrete defects and missing coverage, and submit_review for this exact revision. "
                 "Use changes_requested when acceptance criteria or evidence are missing.",
                 READ | BOARD | {"submit_review"}),
    "challenger": ("Challenger", "Challenge assumptions, edge cases and evidence before release.",
                   "Independently inspect the actual change with inspect_changes. Exercise counterexamples by tracing "
                   "the source and test results. Challenge the evidence for boundary cases, failure recovery and regressions. "
                   "Submit an evidence-backed review of this revision and request changes where needed.",
                   READ | BOARD | {"submit_review"}),
}


class ScopedSkills(SkillRegistry):
    """A snapshot of the explicitly selected Skill directories. Resource reads share the normal registry checks."""
    def __init__(self, workspace, installed, names):
        self.root = installed.root
        self.skills, self.warnings, self.preloaded = {}, [], []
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
            if key in self.skills:
                if self.skills[key]["root"] == entry["root"]:
                    continue
                raise invalid(f"Two selected Skills have the same folder id '{key}'. Use distinct folder ids.")
            self.skills[key] = entry
            _, instructions = text_file(inside(entry["root"], "SKILL.md", True))
            length += len(instructions)
            if length > 30000:
                raise invalid("Selected Skill instructions exceed the 30,000 character preload limit. Choose fewer or smaller Skills.")
            self.preloaded.append({"id": key, "instructions": instructions})


class AgentProfiles:
    def __init__(self, settings, skills):
        self.settings = settings
        self.skills = skills
        self._lock = RLock()

    def scoped_skills(self, profile):
        if profile is None or profile["skills"] is None:
            return self.skills
        return ScopedSkills(self.settings.workspace, self.skills, profile["skill_names"])

    def _builtin(self, role_id):
        name, description, body, allowed = BUILTINS[role_id]
        return {"id": role_id, "name": name, "description": description, "instructions": body,
                "tools": sorted(allowed), "skills": None, "skill_names": [], "model_id": None,
                "max_turns": None, "builtin": True, "source_path": None, "sha256": "", "warnings": []}

    def _parse(self, content, format, filename, model_id):
        fields, body, native_model, stored_binding, warnings = parse_profile(content, format, filename)
        role_id = fields["name"]
        if role_id in BUILTINS:
            raise invalid(f"'{role_id}' is a built-in role. Choose a different id for a workspace agent.")
        selected = model_id or stored_binding
        if selected is not None:
            if not isinstance(selected, str) or selected not in self.settings.models:
                raise invalid("Choose an existing configured BAT model connection.")
            fields["x-bat-model-connection"] = selected
            warnings.append(f"BAT uses connection '{selected}'. Other hosts use their native model setting.")
        elif native_model != "inherit":
            matches = [k for k, cfg in self.settings.models.items() if cfg.model == native_model]
            if native_model in self.settings.models:
                selected = native_model
            elif len(matches) == 1:
                selected = matches[0]
            else:
                raise invalid(f"Model '{native_model}' needs an explicit configured BAT connection. Choose one or use inherit.")
            if format != "claude":
                fields["x-bat-model-connection"] = selected
        names = fields.get("skills", [])
        scope = ScopedSkills(self.settings.workspace, self.skills, names)
        if names:
            warnings.append("BAT preloads all named Skill instructions and restricts Skill resources and Skill script lookup to that selection.")
        elif "Skill" in fields["tools"]:
            warnings.append("This custom role has an empty Skill catalog. List Skill names in skills to make them available.")
        if "Bash" in fields["tools"]:
            warnings.append("Approved local process execution has the current operating-system account's access. BAT file and Skill scopes apply to BAT tools.")
        allowed = sorted({item for tool in fields["tools"] for item in CLAUDE_TOOLS[tool]})
        role = {"id": role_id, "name": role_id, "description": fields["description"], "instructions": body,
                "tools": allowed, "skills": list(scope.skills), "skill_names": names, "model_id": selected,
                "max_turns": fields.get("maxTurns"), "builtin": False, "warnings": warnings,
                "source_path": f".claude/agents/{role_id}.md", "sha256": ""}
        return role, fields

    def _scan(self):
        root = inside(self.settings.workspace, ".claude/agents")
        found, duplicates, warnings = {}, set(), []
        if not root.exists():
            return found, warnings
        if not root.is_dir():
            raise invalid(".claude/agents must be a workspace directory.")
        for file in walk(root):
            if file.suffix.lower() != ".md":
                continue
            relative = file.relative_to(self.settings.workspace).as_posix()
            try:
                file = inside(self.settings.workspace, relative, True)
                if file.stat().st_size > MAX_SOURCE * 4:
                    raise invalid("Agent file is too large.")
                data, source = text_file(file)
                role, fields = self._parse(source, "claude", file.name, None)
                role.update(sha256=digest(data), source_path=relative)
                role_id = role["id"]
                if role_id in duplicates or role_id in found:
                    duplicates.add(role_id)
                    found.pop(role_id, None)
                    raise invalid(f"Duplicate agent id '{role_id}'. Rename one of its definitions.")
                found[role_id] = (role, fields)
            except (HarnessError, OSError) as exc:
                message = exc.message if isinstance(exc, HarnessError) else "Agent file could not be read."
                warnings.append(f"{relative}: {message}")
        return found, warnings

    def catalog(self):
        with self._lock:
            try:
                custom, warnings = self._scan()
            except (HarnessError, OSError) as exc:
                message = exc.message if isinstance(exc, HarnessError) else "Directory could not be read."
                custom, warnings = {}, [f".claude/agents: {message}"]
            return {"agents": [*(self._builtin(k) for k in BUILTINS), *(v[0] for v in custom.values())],
                    "warnings": warnings}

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

    def preview(self, content, format="claude", model_id=None, filename="", expected_sha256="", target_format=None):
        with self._lock:
            role, fields = self._parse(content, format, filename, model_id)
            custom, scan_warnings = self._scan()
            if role["id"] in custom:
                current = custom[role["id"]][0]
                role.update(source_path=current["source_path"], sha256=current["sha256"])
            if any(f"Duplicate agent id '{role['id']}'" in note for note in scan_warnings):
                raise invalid("Resolve duplicate workspace agent definitions before saving.")
            result = {"agent": role, "filename": Path(role["source_path"]).name,
                      "content": markdown(fields, role["instructions"]), "warnings": role["warnings"]}
            if target_format is not None:
                result["export"] = export_profile(fields, role["instructions"], role["tools"], target_format,
                                                  model_bound=bool(role["model_id"]))
            return result

    def save(self, content, format="claude", model_id=None, filename="", expected_sha256=""):
        with self._lock:
            result = self.preview(content, format, model_id, filename)
            role = result["agent"]
            # Revalidate the target through the same SHA and atomic replace path as workspace edits.
            changed = FileTools(self.settings.workspace, self.settings.state_dir).write_file(
                role["source_path"], result["content"], expected_sha256)
            role["sha256"] = changed["sha256"]
            return result

    def export(self, role_id, format="claude"):
        role, fields = self._lookup(role_id)
        result = export_profile(fields, role["instructions"], role["tools"], format, model_bound=bool(role["model_id"]))
        return {**result, "sha256": role["sha256"]}
