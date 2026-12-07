import inspect
from pathlib import PureWindowsPath
from jsonschema import Draft202012Validator
from .files import FileTools
from .documents import read_document
from .processes import ProcessTools
from .skills import SKILL_PAGE_SIZE
from .web_search import MAX_QUERY_CHARS, configured_search_provider, fallback_search_provider, web_search
from ..agent_profiles import AgentProfiles
from ..browser_controls import BROWSER_TOOL_IDS, BROWSER_TOOL_NAMES
from ..browser_testing import register_browser_tools
from ..agent_tools import file_access, register_builder_tools
from ..errors import HarnessError
from ..hub_tools import HubTools
from ..mcp_connections import register_mcp_tools
from ..request_tools import register_request_tools
from ..request_writer import WriterTurn
from ..skill_import_routes import run_worker
from ..source_control import SourceControl

S = {"type": "string"}
MUTATIONS = {"write", "execute", "deployment", "preauthorized_deployment", "mcp_write", "git_write", "browser_action"}
OPERATIONAL_PAGE_TOOLS = ("computer_observe", "computer_wait", "computer_act", "computer_download")
def string(maximum=10000, minimum=0):
    return dict(type="string", minLength=minimum, maxLength=maximum)


def direct_git_command(argv):
    if PureWindowsPath(argv[0]).name.casefold() not in {"git", "git.exe"}:
        return None
    values = iter(argv[1:])
    for arg in values:
        if arg in {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}:
            next(values, None)
        elif not arg.startswith("-"):
            return arg
    return None


class ToolRegistry:
    def __init__(self, settings, skills, *, hubs=None, session_id=None, imports=None,
                 profile=None, profiles=None, team_tools=None, operation_lock=None, request_knowledge=None, mcp=None,
                 user_wording=None, teaching=None, browser_test=None, audit_handoff=None,
                 git_workflow=None, operational_browsers=None, local_browser_apps=None):
        self.entries = {}
        can_save = bool(profile and "save_request_checklist" in profile["tools"])
        writer_flow = can_save and (not profile["builtin"] or profile["id"] == "request-writer")
        self.writer = (WriterTurn(user_wording) if writer_flow and user_wording is not None and session_id
                       and request_knowledge is not None else None)
        self.changes = None
        self.browser_test = browser_test
        self.operational_browser = None
        self._browser_service = None
        self._advertised_browser = None
        self.audit_handoff = audit_handoff
        self.profile, self.team_tools, self.operation_lock = profile, team_tools, operation_lock
        profiles = profiles or AgentProfiles(settings, skills)
        self.skills = profiles.scoped_skills(profile)
        self.files = FileTools(settings.workspace, settings.state_dir,
                               file_access(settings.workspace, skills, self.skills, profile, settings.root))
        skills = self.skills
        self.hub_status = hubs.status(session_id) if hubs is not None else {"target": "local"}
        def add(name, desc, properties, required, fn, kind="read"):
            if profile is not None and name not in profile["tools"]:
                return
            return self.add_runtime_tool(name, desc, properties, required, fn, kind)
        if browser_test is not None:
            register_browser_tools(add, browser_test)
        path = string(1000, 1)
        sha = {"type":"string", "pattern":"^(|[a-f0-9]{64})$"}
        add("list_files", "List files under a workspace directory.", {"path":path}, [], self.files.list_files)
        add("read_file", "Read a workspace file as UTF-8 text and return its SHA256.",
            {"path":path, "start_line":{"type":"integer","minimum":1},
             "end_line":{"type":"integer","minimum":1}}, ["path"], self.files.read_file)
        def read_workspace_document(path, start=1, limit=30):
            self.files.target(path, True)
            return read_document(self.files.root, path, start=start, limit=limit)
        add("read_document", "Read text and source locations from a workspace DOCX, PDF, CSV, XLSX, Markdown or text file. Follow next_start for more items.",
            {"path": path, "start": {"type": "integer", "minimum": 1},
             "limit": {"type": "integer", "minimum": 1, "maximum": 60}}, ["path"], read_workspace_document)
        if request_knowledge is not None and profile is not None:
            register_request_tools(add, request_knowledge, role_id=profile["id"], session_id=session_id,
                                   can_save=can_save, file_tools=self.files, writer=self.writer, audit_handoff=audit_handoff)
        if mcp is not None and profile is not None:
            register_mcp_tools(add, mcp, profile)
        add("search_files", "Search literal text in workspace files.",
            {"query":string(500,1),"path":path}, ["query"], self.files.search_files)
        if profile is not None:
            add("read_diff", "Read an Agentlab edit's unified diff while its workspace file still has the recorded SHA256.",
                {"path": path, "change_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}},
                ["path", "change_id"], self.files.read_diff)
            if profile["builtin"] and profile["id"] in {"general", "agent-builder"}:
                register_builder_tools(add, profiles, teaching=teaching)
            if team_tools is not None:
                team_tools.register(add)
        if configured_search_provider():
            attempted_searches = set()

            async def search(query, alternate=False, *, check_current=None):
                return await web_search(query, alternate, attempted=attempted_searches, check_current=check_current)

            search_properties = {"query": string(MAX_QUERY_CHARS, 1)}
            description = "Search for public sources. Verify the source matches the requested date, location and facts before relying on it."
            if fallback_search_provider():
                search_properties["alternate"] = {"type": "boolean", "description": "Use the alternate provider when the previous results do not answer the request."}
                description += " If the primary provider is temporarily unavailable or returns no results, try the configured alternate once."
            add("web_search", description, search_properties, ["query"], search, "execute")
        add("write_file", "Create a file; overwrite requires the current SHA256 from read_file.",
            {"path":path,"content":string(1000000),"expected_sha256":sha},
            ["path","content"], self.files.write_file, "write")
        add("edit_file", "Replace exactly one occurrence of old_text. Requires current SHA256.",
            {"path":path,"old_text":string(100000,1),"new_text":string(100000),"expected_sha256":sha},
            ["path","old_text","new_text","expected_sha256"], self.files.edit_file, "write")
        add("list_skills", "Find installed Skills by id, name or description. Use next_offset for more results.",
            {"query": string(500), "offset": {"type": "integer", "minimum": 0}}, [], skills.find_skills)
        if imports is not None:
            async def available(**args):
                return await run_worker(lambda: imports.chat_preview(session_id, **args))
            async def install(ticket, selected):
                return await run_worker(imports.chat_apply, session_id, ticket, selected)
            add("list_available_skills", "Preview a GitHub link, configured repository or workspace-relative folder or ZIP. Search by query. Reuse ticket and next_offset for further pages.",
                {"source": {"type": "string", "enum": ["github", "repository", "workspace"]}, "path": string(4096), "ticket": string(128, 1),
                 "query": string(500), "offset": {"type": "integer", "minimum": 0}}, [], available)
            add("install_skills", "Install complete folders by exact preview path. ['*'] installs the entire source, including unlisted pages: use only when explicitly requested. Differing local folders are preserved.",
                {"ticket": string(128, 1), "selected": {"type": "array", "items": string(4096, 1), "minItems": 1, "maxItems": 10000}},
                ["ticket", "selected"], install, "execute")
        skill_page = {"offset": {"type": "integer", "minimum": 0},
                      "limit": {"type": "integer", "minimum": 1, "maximum": SKILL_PAGE_SIZE},
                      "expected_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}
        add("read_skill", "Load instructions and resource names. Follow next_offset with the same SHA256 for more instructions.",
            {"skill_id":path, **skill_page}, ["skill_id"], skills.read_skill)
        add("read_skill_resource", "Read a resource within its Skill. Follow next_offset with the same SHA256 for more text.",
            {"skill_id":path, "path":path, **skill_page}, ["skill_id","path"], skills.read_skill_resource)
        add("write_skill_file", "Create or update SKILL.md or a skill resource. Existing files require SHA256 from read_skill/read_skill_resource. Registers valid skills immediately.",
            {"skill_id":string(80,1), "path":path, "content":string(1000000), "expected_sha256":sha},
            ["skill_id","path","content"], skills.write_skill_file, "write")
        args = {"type":"array","items":string(10000),"maxItems":100}
        if self.hub_status["target"] != "local":
            if self.hub_status["connected"]:
                remote = HubTools(hubs, session_id, self.files)
                source = {"path": path, "expected_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}
                add("run_jupyter_cell", "Execute this code on the conversation's persistent JupyterHub kernel. Files opened by code are on the remote server.",
                    {"code": string(100000, 1)}, ["code"], remote.run_jupyter_cell, "execute")
                add("run_jupyter_script", "Send one local Python script's source to a child of the selected Python kernel. Paths and imported modules resolve on the remote server; transfer dependencies manually in JupyterLab.",
                    {**source, "args": args}, list(source), remote.run_jupyter_script, "execute")
                add("run_jupyter_notebook_cell", "Execute one local notebook code cell on the selected JupyterHub kernel and save outputs to the same local notebook. Cell index starts at zero and counts every cell.",
                    {**source, "cell_index": {"type": "integer", "minimum": 0}},
                    [*source, "cell_index"], remote.run_jupyter_notebook_cell, "execute")
            return
        self.processes = ProcessTools(settings.workspace, settings.execution, skills)
        local_code = profile is None or "run_command" in profile["tools"]
        grants = set(profile["tools"]) if profile else set()
        if git_workflow is not None and local_code:
            from ..git_workflow import register_git_tools

            register_git_tools(self.add_runtime_tool, git_workflow, session_id)
        if git_workflow is not None and (local_code or "read_github_issue" in grants):
            attempted_issues = set()

            async def read_issue(reference):
                key = reference.strip().removeprefix("#").casefold()
                if key in attempted_issues:
                    raise HarnessError("issue_already_attempted", "This issue was already requested in this turn.", "tool")
                attempted_issues.add(key)
                issue = await SourceControl(settings).issue(reference)
                body, comments = issue["body"], issue["comments"]
                return {**issue, "body": body[:16000],
                        "comments": [{**item, "body": item["body"][:1000]} for item in comments],
                        "preview_truncated": len(body) > 16000 or any(len(item["body"]) > 1000 for item in comments)}

            self.add_runtime_tool("read_github_issue",
                                  "Read the title, description and comments of a requested GitHub issue. "
                                  "Use its HTTPS issue URL or its number in the current workspace origin.",
                                  {"reference": string(2048, 1)}, ["reference"], read_issue, "execute")
        if operational_browsers is not None and (local_code or "computer_open" in grants):
            from ..operational_browser import register_computer_open

            self._browser_service = operational_browsers
            self._browser_scope = (session_id, settings.workspace)
            runtime_recovery = None
            if local_code and (profile is None or {"list_files", "read_file"} <= grants):
                from ..browser_runtime import BrowserRuntimeRecovery
                skill_roots = [item["root"] for item in skills.skills.values()] if profile is None or "read_skill" in grants else []
                runtime_recovery = BrowserRuntimeRecovery(self.files, skill_roots, self.processes)
            register_computer_open(self.add_runtime_tool, operational_browsers, local_browser_apps, *self._browser_scope,
                                   recovery=runtime_recovery)
            self.refresh_operational_browser()
        add("run_python_script", "Execute Python in the workspace, optionally from an installed skill's scripts/.",
            {"path":path,"args":args,"skill_id":string(200)}, ["path"],
            self.processes.run_python_script, "execute")
        add("run_command", "Run argv without a shell. cwd is workspace-relative. Commands access your user account.",
            {"argv":dict(args,minItems=1),"cwd":path}, ["argv"], self.processes.run_command, "execute")
        add("run_notebook", "Execute a notebook and save a separate output copy. Requires optional notebook dependencies.",
            {"path":path,"skill_id":string(200)}, ["path"], self.processes.run_notebook, "execute")

    def refresh_operational_browser(self):
        if self._browser_service is None:
            return False
        self.operational_browser = self.current_operational_browser()
        browser = self.operational_browser
        ready = browser if browser is not None and browser.status()["state"] == "agent" else None
        if ready is self._advertised_browser:
            return False
        for name in OPERATIONAL_PAGE_TOOLS:
            self.entries.pop(name, None)
        if ready is not None:
            from ..operational_browser import register_operational_browser_tools

            register_operational_browser_tools(self.add_runtime_tool, ready)
        self._advertised_browser = ready
        return True

    def current_operational_browser(self):
        return self._browser_service.current(*self._browser_scope) if self._browser_service else None

    def add_runtime_tool(self, name, description, properties, required, fn, kind="read"):
        schema = dict(type="object", properties=properties, required=required, additionalProperties=False)
        self.entries[name] = dict(description=description, schema=schema, fn=fn, kind=kind)
        return self.entries[name]

    def schemas(self):
        return [{"type":"function","function":{"name":BROWSER_TOOL_NAMES.get(name, name),"description":e["description"],
                  "parameters":e.get("model_schema", e["schema"])}} for name,e in self.entries.items()]

    def validate(self, name, args):
        name = BROWSER_TOOL_IDS.get(name, name)
        if name not in self.entries:
            raise HarnessError("unknown_tool", "Unknown tool name.", "tool")
        errors = list(Draft202012Validator(self.entries[name]["schema"]).iter_errors(args))
        if errors:
            raise HarnessError("invalid_tool_arguments", "Arguments do not match the tool schema.", "tool",
                               fields=[".".join(map(str,e.path)) or "(root)" for e in errors[:5]])
        if name == "run_command" and "git_apply" in self.entries and direct_git_command(args["argv"]) in {"commit", "push"}:
            raise HarnessError("git_review_required", "Use git_preview and git_apply to review and confirm Git commits and pushes.", "tool")
        if self.entries[name].get("preflight"):
            self.entries[name]["preflight"](args)
        if self.team_tools is not None and self.entries[name]["kind"] in MUTATIONS:
            self.team_tools.check_operation()
        if args.get("skill_id") and name in ("read_skill", "read_skill_resource", "run_notebook", "run_python_script"):
            self.skills.get(args["skill_id"])
        if name in ("run_jupyter_script", "run_jupyter_notebook_cell", "run_python_script", "run_notebook") and not args.get("skill_id"):
            self.files.target(args["path"], write=name == "run_jupyter_notebook_cell")
        return self.entries[name]

    async def call(self, name, args, *, check_current=None):
        name = BROWSER_TOOL_IDS.get(name, name)
        entry = self.validate(name, args)
        async def invoke():
            if check_current is not None:
                check_current()
            if name in ("list_files", "read_file", "read_document", "search_files", "read_diff"):
                return await run_worker(lambda: entry["fn"](**args))
            if name == "web_search":
                return await entry["fn"](**args, check_current=check_current)
            result = entry["fn"](**args)
            return await result if inspect.isawaitable(result) else result

        async def observed():
            return await self.changes.observe(name, args, invoke) if self.changes is not None else await invoke()

        request_changes = {"learn_document", "save_request_checklist", "audit_request_checklist"}
        if self.operation_lock is not None and (entry["kind"] in MUTATIONS or name in request_changes | {"list_available_skills"}):
            async with self.operation_lock:
                if self.team_tools is not None and entry["kind"] in MUTATIONS:
                    self.team_tools.check_operation()
                if self.team_tools is not None and self.team_tools.verifies(name, args):
                    return await self.team_tools.verify(name, args, observed)
                return await observed()
        return await observed()
