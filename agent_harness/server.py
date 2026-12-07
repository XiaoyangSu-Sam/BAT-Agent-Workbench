import asyncio
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from fastapi.exceptions import RequestValidationError
from .config import ApprovalMode, Settings
from .capabilities import CapabilityChecks, OutputProbe
from . import __version__
from . import chat_commands, product_feedback
from .errors import HarnessError
from .store import Store, service_lock
from .runtime.skills import SkillRegistry
from .runtime.manager import RunManager
from .agent_routes import register_agent_routes
from .browser_apps import register_browser_app_routes
from .browser_testing import BrowserJob, render_browser_report
from .request_routes import register_request_routes
from .mcp_routes import register_mcp_routes
from .mcp_oauth import register_mcp_oauth
from .team_routes import register_team_routes
from .hub_routes import register_hub_routes
from .git_workflow import register_git_routes
from .issue_handoff import register_issue_handoff_routes
from .operational_browser import register_operational_browser_routes
from .skill_import_routes import register_skill_import_routes
from .source_control import register_source_control_routes
from .model_settings import ModelInput, save_model, connection_config
from .diagnostics import diagnose, diagnose_vision
from .model_discovery import deployment_capabilities, discover_models
from .runtime.model import ModelClient
from .runtime.compaction import available_output_tokens
from .runtime.files import FileTools
from .workspace import read_document, save_document, open_workspace, workspace_directory, workspace_folders

class Prompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=50000)
    model_id: str | None = None
    expected_role_id: str | None = Field(default=None, min_length=1, max_length=128)
    selected_skills: list[str] = Field(default_factory=list, max_length=16)
    issue_reference: str | None = Field(default=None, max_length=2048)

class Decision(BaseModel):
    approval_id: str
    approved: bool
    allow_all_execution: bool = False

class RunMessageInput(BaseModel):
    message_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=50000)
    delivery: Literal["steer", "after_success"] = "steer"

class SupplementalInput(BaseModel):
    run_id: str | None = Field(default=None, min_length=1, max_length=128)
    message_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=50000)

class BrowserStart(BrowserJob):
    team_id: str | None = Field(default=None, min_length=1, max_length=128)

class ExecutionApprovalInput(BaseModel):
    allow_all: bool

class SessionInput(BaseModel):
    role_id: str = Field(default="general", min_length=1, max_length=128)
    title: str = "New task"
    approval_mode: ApprovalMode | None = None
    project_id: str | None = None
    workspace: str | None = None

class ProjectInput(BaseModel):
    name: str

class ProjectMembership(BaseModel):
    project_id: str | None

class ApprovalModeInput(BaseModel):
    approval_mode: ApprovalMode

class DocumentInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    content: str = Field(max_length=1_000_000)
    expected_sha256: str = ""

class WorkspaceInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)

class OutputProbeInput(BaseModel):
    connection: ModelInput
    max_tokens: Literal[8192, 32768]
    capability_check_id: str = Field(min_length=1, max_length=256)


_PROBE_MESSAGES = [{"role": "user", "content": "Reply with OK."}]


async def _until_disconnect(request, operation, timeout=30):
    async def disconnected():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    work = asyncio.create_task(operation)
    watch = asyncio.create_task(disconnected())
    try:
        done, _ = await asyncio.wait((work, watch), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            raise HarnessError("model_timeout", f"The check reached its {timeout}-second time limit.", "response")
        if watch in done:
            raise HarnessError("probe_cancelled", "The client cancelled the check.", "model")
        return work.result()
    finally:
        for task in (work, watch):
            task.cancel()
        await asyncio.gather(work, watch, return_exceptions=True)


def create_app(root=None, model_factory=None):
    settings = Settings(root or os.getenv("AGENT_HARNESS_ROOT", "."))
    capability_checks = CapabilityChecks()
    with service_lock(settings.state_dir):
        store = Store(settings.state_dir / "runs.sqlite3")
        skills = SkillRegistry.installed(settings.root / "skills")
        kwargs = {"model_factory":model_factory} if model_factory else {}
        manager = RunManager(settings, store, skills, **kwargs)
    token = secrets.token_urlsafe(32)
    static = Path(__file__).parent / "static"

    @asynccontextmanager
    async def lifespan(app):
        with service_lock(settings.state_dir):
            try:
                store.recover_interrupted()
                await manager.goals.recover()
                manager.resume_member_answers()
                yield
            finally:
                await manager.close()

    async def check_selection(request: Request):
        revision = request.headers.get("x-bat-workspace-revision")
        if (revision is not None and revision != settings.workspace_revision and request.url.path.startswith("/api/")
                and request.url.path not in {"/api/config", "/api/workspace/state"}):
            raise HarnessError("workspace_changed", "The active working directory changed. Reopen your selection in the current folder.", "workspace")

    app = FastAPI(title="Agent Lab", version=__version__, lifespan=lifespan, dependencies=[Depends(check_selection)])
    app.state.manager, app.state.store, app.state.settings = manager, store, settings
    app.state.token = token
    register_agent_routes(app, manager)
    register_request_routes(app, manager)
    register_mcp_routes(app, manager.mcp)
    register_mcp_oauth(app, manager.mcp)
    register_team_routes(app, manager)
    register_hub_routes(app, manager)
    register_skill_import_routes(app, manager)
    register_source_control_routes(app, settings)
    register_browser_app_routes(app, manager.local_browser_apps)
    register_git_routes(app, manager)
    register_issue_handoff_routes(app, manager)
    register_operational_browser_routes(
        app, manager.operational_browsers,
        lambda session_id: manager._check_session(store.session_scope(session_id)), lambda: settings.workspace,
    )

    def require_idle():
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the active conversation task, or stop it first.")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Do not echo an invalid request body that may contain an API key.
        return JSONResponse({"error": {"code": "invalid_input", "message": "; ".join(
            ".".join(str(p) for p in e["loc"][1:]) + ": " + e["msg"] for e in error.errors())}}, status_code=422)

    @app.middleware("http")
    async def local_boundary(request, call_next):
        host = urlsplit("http://"+request.headers.get("host", "")).hostname
        if host not in ("127.0.0.1","localhost","::1"):
            return JSONResponse({"error":{"code":"invalid_host","message":"Localhost only."}}, status_code=403)
        if request.url.path.startswith("/api/"):
            if not secrets.compare_digest(request.headers.get("x-harness-token", ""), token):
                return JSONResponse({"error":{"code":"invalid_token","message":"Reload the local page."}}, status_code=403)
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
                return JSONResponse({"error":{"code":"invalid_origin","message":"Same-origin requests only."}}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(HarnessError)
    async def error_handler(request, error):
        status = 400
        if error.code in ("workspace_busy", "workspace_changed", "session_workspace", "approval_expired", "file_conflict", "agent_changed", "run_input_closed"):
            status = 409
        elif error.code == "checklist_not_found":
            status = 404
        elif error.code == "skill_preview_expired":
            status = 410
        return JSONResponse({"error":error.as_dict()}, status_code=status)

    @app.exception_handler(KeyError)
    async def not_found(request, error):
        return JSONResponse({"error":{"code":"not_found","message":"Session or run does not exist."}}, status_code=404)

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (static / "index.html").read_text(encoding="utf-8").replace("__HARNESS_TOKEN__", token).replace("__VERSION__", __version__)

    @app.get("/static/{name}")
    async def asset(name: str):
        if name not in ("app.js","ui.js","style.css","chat-layout.css","layout.js","editor.bundle.js","connection.js","workspace.js","workspace.css","hub.js","skill-import.js","agents.js","teams.js","agents.css","slash.js","slash.css","goals.js","goals.css","markdown.bundle.js","projects.js","requests.js","requests.css",
                        "turn-changes.js","turn-changes.css","question-card.js","question-card.css","team-overview.css",
                        "mcp.js","mcp.css","mcp-oauth.js","source-control.js","source-control.css",
                        "git-workflow.js","git-workflow.css","issue-handoff.js","issue-handoff.css",
                        "operational-browser.js","operational-browser.css"):
            return JSONResponse({}, status_code=404)
        return FileResponse(static / name)

    @app.get("/health")
    async def health():
        return {"status":"ok","version":__version__}

    @app.get("/api/config")
    async def config():
        return settings.public()

    def check_client(cfg):
        return (model_factory or ModelClient)(cfg)

    async def text_probe(cfg, observe):
        return await check_client(cfg).complete(_PROBE_MESSAGES, [], observe, tools=False)

    async def check_connection(cfg, *, brief=False):
        if cfg.provider == "fake":
            return {"connected": False, "model": cfg.model, "message": "Offline demo"}
        cfg.secret()
        cfg.max_retries, cfg.timeout = 0, min(cfg.timeout, 30)
        cfg.max_tokens = min(cfg.output_ceiling(), 256)
        cfg.auto_output = False
        checks = [{"phase":"validated", "message":"Endpoint and credentials are configured"}]
        requested = None
        async def observe(kind, data):
            nonlocal requested
            if kind == "communication":
                checks.append(data)
            elif kind == "model_request":
                requested = data.get("output_budget")
        started = time.monotonic()
        reply_status = "complete"
        verification = "Valid model reply received"
        generated = None
        try:
            try:
                reply = await text_probe(cfg, observe)
            except HarnessError as error:
                if brief or not cfg.capabilities.correct_quick_request(error, cfg.output_parameter(), requested):
                    raise
                checks.append({"phase":"corrected", "message": error.message + " Retrying the short check once."})
                reply = await text_probe(cfg, observe)
        except HarnessError as error:
            if not (error.code == "output_truncated" and error.details.get("generated_output")):
                if not brief and cfg.capabilities is not None:
                    evidence = cfg.capabilities
                    evidence.record_enforced_limit(error, cfg.output_parameter(), requested)
                    rejected = error.details.get("parameter") or error.details.get("output_parameter")
                    unsupported = error.code in {"unsupported_output_parameter", "output_parameter_unsupported",
                                                 "model_parameter_unsupported"}
                    if unsupported and rejected in ("max_tokens", "max_completion_tokens", "temperature") and rejected not in evidence.rejected_parameters:
                        evidence.rejected_parameters.append(rejected)
                    evidence.quick_probe = OutputProbe(requested=requested, status="unsupported" if unsupported else "inconclusive",
                                                      message=error.message)
                    error.details["capabilities"] = evidence.model_dump()
                raise
            reply_status = "output_truncated"
            generated = error.details.get("generated_tokens")
            verification = "Endpoint responded. The short probe reached its token limit."
        else:
            if not reply.get("content") or reply.get("tool_calls"):
                raise HarnessError("invalid_model_response", "The endpoint did not return a text response.", "model")
            generated = reply.get("_usage", {}).get("completion_tokens")
        return {"connected": True, "model": cfg.model, "endpoint": cfg.url(),
                "elapsed_ms": round((time.monotonic()-started)*1000), "message": verification,
                "reply_status": reply_status, "generated_tokens": generated, "requested_tokens": requested,
                "checks": checks + [{"phase": "verified" if reply_status == "complete" else "reached", "message": verification}]}

    async def quick_check(value):
        cfg = connection_config(value, settings)
        target = capability_checks.target(value.id, cfg)
        evidence = await deployment_capabilities(cfg, getattr(check_client(cfg), "transport", None))
        if value.id in settings.models:
            saved = settings.model(value.id)
            if saved.capabilities:
                try:
                    same_target = capability_checks.target(value.id, saved) == target and saved.active_capabilities() is not None
                except HarnessError:
                    same_target = False
                if same_target:
                    evidence.retain_newer_enforcement(saved.capabilities)
                    evidence.last_probe = saved.capabilities.last_probe
                    if evidence.supported_parameters is None:
                        evidence.output_token_parameter = saved.capabilities.output_token_parameter
                        evidence.rejected_parameters = saved.capabilities.rejected_parameters.copy()
        capability_checks.refresh_enforcement(target, evidence)
        cfg.capabilities = evidence
        report = await check_connection(cfg)
        evidence.output_token_parameter = cfg.output_parameter()
        evidence.quick_probe = OutputProbe(requested=report["requested_tokens"], generated=report["generated_tokens"],
                                          status="accepted" if report["reply_status"] == "complete" else "truncated",
                                          message=report["message"])
        check_id = capability_checks.issue(target, evidence)
        return {**report, "capabilities": evidence.model_dump(), "capability_check_id": check_id}

    @app.post("/api/models/test")
    async def test_connection(value: ModelInput, request: Request):
        require_idle()
        return await _until_disconnect(request, quick_check(value))

    async def allowance_probe(value):
        cfg = connection_config(value.connection, settings)
        evidence = capability_checks.get(value.capability_check_id, value.connection.id, cfg)
        if evidence is None:
            raise HarnessError("capability_check_required", "Test this connection again before probing its output allowance.", "configuration")
        # Only an explicitly selected probe may reassess an old rejection.
        cfg.capabilities = evidence.model_copy(update={"enforced_output_limit": None})
        cfg.max_retries, cfg.timeout = 0, min(cfg.timeout, 30)
        cfg.max_tokens, cfg.auto_output = value.max_tokens, False
        window = cfg.effective_context_window()
        if value.max_tokens > cfg.output_ceiling():
            probe = OutputProbe(status="skipped", message=f"No request sent. The deployment limit is {cfg.output_ceiling()} tokens.")
        elif window and available_output_tokens(len(json.dumps(_PROBE_MESSAGES)), window, value.max_tokens) < value.max_tokens:
            probe = OutputProbe(status="skipped", message="No request sent. The selected allowance and test prompt exceed the working context window.")
        elif cfg.output_parameter() is None:
            probe = OutputProbe(status="unsupported", message="No request sent. The service lists no supported output allowance field.")
        else:
            requested = None
            async def observe(kind, data):
                nonlocal requested
                if kind == "model_request":
                    requested = data.get("output_budget")
            try:
                reply = await text_probe(cfg, observe)
                if not reply.get("content") or reply.get("tool_calls"):
                    raise HarnessError("invalid_model_response", "The endpoint did not return a text response.", "model")
            except HarnessError as error:
                evidence.record_enforced_limit(error, cfg.output_parameter(), requested)
                status = {"output_limit_rejected": "rejected", "output_parameter_unsupported": "unsupported",
                          "model_parameter_unsupported": "unsupported",
                          "model_context_overflow": "rejected", "model_timeout": "timeout",
                          "output_truncated": "truncated"}.get(error.code, "inconclusive")
                probe = OutputProbe(requested=requested, generated=error.details.get("generated_tokens"),
                                    status=status, message=error.message)
            else:
                probe = OutputProbe(requested=requested, generated=reply.get("_usage", {}).get("completion_tokens"),
                                    status="accepted", message="The service accepted the requested output allowance.")
        evidence.record_generated(probe)
        evidence.last_probe = probe
        return {"capabilities": evidence.model_dump(), "capability_check_id": value.capability_check_id, "probe": probe}

    @app.post("/api/models/probe")
    async def model_probe(value: OutputProbeInput, request: Request):
        require_idle()
        return await _until_disconnect(request, allowance_probe(value))

    @app.post("/api/models/{model_id}/check")
    async def check_saved_model(model_id: str):
        require_idle()
        return await check_connection(settings.model(model_id), brief=True)

    @app.post("/api/models/discover")
    async def model_list(value: ModelInput):
        require_idle()
        cfg = connection_config(value, settings)
        return await discover_models(cfg, getattr(check_client(cfg), "transport", None))

    @app.get("/api/workspace/tree")
    async def tree(path: str = "."):
        settings.workspace.mkdir(parents=True, exist_ok=True)
        return {"root": str(settings.workspace), **FileTools(settings.workspace, settings.state_dir).list_files(path)}

    @app.get("/api/workspace/state")
    async def workspace_state():
        return {"workspace": str(settings.workspace), "workspace_revision": settings.workspace_revision}

    @app.get("/api/workspace/directory")
    async def directory(path: str = ".", offset: int = Query(0, ge=0)):
        settings.workspace.mkdir(parents=True, exist_ok=True)
        return workspace_directory(settings.workspace, path, offset)

    @app.get("/api/workspace/folders")
    async def folders(path: str | None = None, offset: int = Query(0, ge=0)):
        return workspace_folders(path if path is not None else str(settings.workspace), offset)

    @app.get("/api/workspace/file")
    async def document(path: str):
        return read_document(settings, path)

    @app.post("/api/workspace/file")
    async def save_document_route(value: DocumentInput):
        require_idle()
        return save_document(settings, value.path, value.content, value.expected_sha256)

    @app.post("/api/workspace/open")
    async def open_folder(value: WorkspaceInput):
        with manager.hubs.change(manager):
            previous = settings.workspace
            result = open_workspace(settings, value.path)
            if settings.workspace != previous:
                store.default_workspace = str(settings.workspace)
                manager.imports.close()
                store.reset_workspace_grants(settings.execution.approval_mode)
                try:
                    await manager.hubs.close_all()
                except HarnessError as error:
                    # The new workspace is already committed and all old clients have been detached.
                    result["hub_cleanup_warning"] = error.message
                await manager.operational_browsers.close()
        if settings.workspace != previous:
            manager.resume_member_answers()
        return result

    @app.post("/api/models")
    async def model(value: ModelInput):
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the active run before editing model settings.")
        evidence = None
        if value.capability_check_id:
            cfg = connection_config(value, settings)
            evidence = capability_checks.get(value.capability_check_id, value.id, cfg)
        save_model(settings, value, capabilities=evidence.model_copy(deep=True) if evidence is not None else None)
        return settings.public()

    @app.post("/api/diagnostics/{model_id}")
    async def diagnostics(model_id: str, request: Request):
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the active run before running diagnostics.")
        cfg = settings.model(model_id)
        cfg.timeout = min(cfg.timeout, 30)
        return await _until_disconnect(request, diagnose(cfg, **kwargs), timeout=90)

    @app.post("/api/diagnostics/{model_id}/vision")
    async def vision_diagnostics(model_id: str, request: Request):
        require_idle()
        cfg = settings.model(model_id)
        cfg.timeout = min(cfg.timeout, 30)
        return await _until_disconnect(request, diagnose_vision(cfg, **kwargs), timeout=60)

    def visible_skills(session_id, role_id):
        return manager.profiles.scoped_skills(manager.chat_profile(session_id, role_id))

    @app.get("/api/skills")
    async def skill_list(session_id: str | None = None, role_id: str = "general"):
        profile = manager.chat_profile(session_id, role_id)
        listing = manager.profiles.scoped_skills(profile).list_skills()
        return {**listing, "skills": [{**entry, "can_invoke": chat_commands.skill_available(entry["id"], profile["tools"])}
                                      for entry in listing["skills"]]}

    @app.get("/api/commands")
    async def command_list(session_id: str | None = None, role_id: str = "general"):
        profile = manager.chat_profile(session_id, role_id)
        catalog = chat_commands.catalog(manager.profiles.scoped_skills(profile), profile)
        team = session_id and store.session_scope(session_id)["team_id"]
        catalog["commands"].extend(chat_commands.agent_commands(manager.profiles.catalog()["agents"], team=team,
                                                               personal=profile["source_format"] in {"claude", "yaml"}))
        return catalog

    @app.get("/api/skills/{skill_id}")
    async def skill_detail(skill_id: str, session_id: str | None = None, role_id: str = "general",
                           offset: int = Query(0, ge=0), expected_sha256: str | None = Query(None, pattern=r"^[a-f0-9]{64}$")):
        return visible_skills(session_id, role_id).read_skill(skill_id, offset=offset, expected_sha256=expected_sha256)

    @app.post("/api/skills/refresh")
    async def refresh():
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the run before refreshing skills.")
        skills.refresh()
        return skills.list_skills()

    @app.get("/api/projects")
    async def projects():
        return store.projects(str(settings.workspace))

    @app.post("/api/projects")
    async def new_project(value: ProjectInput):
        return store.create_project(str(settings.workspace), value.name)

    @app.get("/api/sessions")
    async def sessions(project_id: str | None = None, q: str = ""):
        return manager.sessions(project_id, q)

    @app.post("/api/sessions")
    async def new_session(value: SessionInput):
        if value.workspace is not None and value.workspace != str(settings.workspace):
            raise HarnessError("workspace_busy", "The active workspace changed. Reload this tab before starting a chat.")
        return manager.create_session(value.title, value.approval_mode, value.role_id, value.project_id)

    @app.post("/api/sessions/{session_id}/project")
    async def move_session(session_id: str, value: ProjectMembership):
        return store.move_session(session_id, str(settings.workspace), value.project_id)

    @app.get("/api/sessions/{session_id}")
    async def session(session_id: str):
        chat = manager.session(session_id)
        return {**chat, "runs":store.runs(session_id), "pending_input": manager.pending_input(chat),
                "delegation_team": manager.teams.origin_team(session_id),
                "git_receipts": manager.git_workflow.receipts(session_id)}

    @app.post("/api/sessions/{session_id}/input")
    async def supplement_session(session_id: str, value: SupplementalInput):
        return manager.supplement(session_id, value.run_id, value.message_id, value.content)

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str):
        manager._check_session(store.session_scope(session_id))
        if manager.hubs.changing:
            raise HarnessError("workspace_busy", "Wait for the JupyterHub connection change to finish.")
        if session_id in manager.hubs.active or session_id in manager.hubs.pending:
            raise HarnessError("workspace_busy", "Disconnect this chat from JupyterHub before deleting its history.")
        store.delete_session(session_id)
        await manager.operational_browsers.close(session_id)
        return {"id": session_id}

    @app.post("/api/sessions/{session_id}/approval-mode")
    async def set_approval_mode(session_id: str, value: ApprovalModeInput):
        manager.session(session_id)
        if manager.session_busy(session_id):
            raise HarnessError("workspace_busy", "Wait for this conversation to finish before changing its approval policy.")
        store.set_approval_mode(session_id, value.approval_mode)
        return {"approval_mode": value.approval_mode, "allow_all_execution": False}

    @app.post("/api/sessions/{session_id}/execution-approval")
    async def execution_approval(session_id: str, value: ExecutionApprovalInput):
        # Enabling requires an actual pending execution approval. This endpoint revokes it.
        if value.allow_all:
            raise HarnessError("invalid_approval_scope", "Use Allow all on a pending execution request.", "approval")
        manager.session(session_id)
        store.set_execution_approval(session_id, False)
        return {"session_id":session_id, "allow_all_execution":False}

    @app.get("/api/sessions/{session_id}/goal")
    async def conversation_goal(session_id: str):
        return {"goal": manager.goals.get(session_id)}

    @app.post("/api/sessions/{session_id}/runs")
    async def run(session_id: str, value: Prompt):
        if value.expected_role_id:
            scope = manager._check_session(store.session_scope(session_id))
            if (scope["profile_id"] or scope["role_id"]) != value.expected_role_id:
                raise HarnessError("agent_changed", "The active agent changed. Check /agent status before sending.", "agents")
        if chat_commands.is_agent_command(value.prompt):
            return chat_commands.agent_control(manager, session_id, value.prompt)
        if chat_commands.is_goal_command(value.prompt):
            return await manager.goals.handle(session_id, value.prompt, value.model_id)
        return {"run_id": manager.start(session_id, value.prompt, value.model_id,
                                         selected_skill_ids=value.selected_skills, issue_reference=value.issue_reference)}

    @app.get("/api/runs/{run_id}")
    async def run_status(run_id: str, after: int=0):
        return manager.run(run_id, max(0, after))

    @app.post("/api/browser-tests")
    async def browser_test(value: BrowserStart):
        job = BrowserJob.model_validate(value.model_dump(exclude={"team_id"}))
        if value.team_id:
            manager.teams.access(value.team_id)
            if not job.checks:
                raise HarnessError("browser_checks_required", "Add a fixed check before sharing a reusable scenario.", "browser")
        session = manager.create_session("Browser test", role_id="testing")
        try:
            run_id = manager.start(session["id"], job.task, browser_job=job)
        except HarnessError:
            store.delete_session(session["id"])
            raise
        result = {"session_id": session["id"], "run_id": run_id}
        if value.team_id:
            result["scenario_id"] = manager.teams.save_browser_scenario(value.team_id, job)
        return result

    @app.get("/api/runs/{run_id}/browser-report")
    async def browser_report(run_id: str):
        return HTMLResponse(render_browser_report(manager.browser_report(run_id)), headers={
            "Content-Disposition": f'attachment; filename="browser-test-{run_id}.html"',
        })

    @app.get("/api/runs/{run_id}/feedback-draft")
    async def feedback_draft(run_id: str):
        manager.run(run_id, 2**63 - 1)
        draft = product_feedback.load_draft(store, run_id)
        if draft is None:
            raise HarnessError("feedback_draft_unavailable", "No product feedback draft was saved in this turn.", "feedback")
        return PlainTextResponse(product_feedback.render_draft(draft), headers={
            "Content-Disposition": f'attachment; filename="product-feedback-{run_id}.md"',
        })

    @app.post("/api/runs/{run_id}/messages")
    async def run_message(run_id: str, value: RunMessageInput):
        return manager.queue_run_message(run_id, value.message_id, value.content, value.delivery)

    @app.get("/api/runs/{run_id}/changes")
    async def run_changes(run_id: str):
        # Reuse the run access check while omitting its event history.
        return manager.run(run_id, 2**63 - 1)["change_receipt"]

    @app.post("/api/runs/{run_id}/approval")
    async def approval(run_id: str, value: Decision):
        manager.run(run_id)
        manager.decide(run_id, value.approval_id, value.approved, value.allow_all_execution)
        return {"accepted":True}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        manager.run(run_id)
        await manager.cancel(run_id)
        return {"status":manager.run(run_id)["status"]}

    return app
