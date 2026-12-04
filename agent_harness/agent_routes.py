from typing import Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from .agent_formats import MAX_SOURCE
from .agent_profiles import source_conflict
from .errors import HarnessError


AgentFormat = Literal["claude", "codex", "copilot"]
AgentInputFormat = Literal["claude", "codex", "copilot", "yaml"]


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_SOURCE)
    format: AgentInputFormat = "claude"
    filename: str = Field(default="", max_length=255)
    model_id: str | None = Field(default=None, max_length=200)
    expected_sha256: str = Field(default="", pattern=r"^(|[a-f0-9]{64})$")
    workspace: str | None = Field(default=None, min_length=1)

class AgentPreview(AgentInput):
    target_format: AgentFormat | None = None


class AgentSourceEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_SOURCE)
    expected_sha256: str = Field(pattern=r"^(|[a-f0-9]{64})$")
    source_path: str = Field(min_length=1)
    workspace: str = Field(min_length=1)


class AgentTeaching(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correction: str = Field(min_length=1, max_length=8000)
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    workspace: str = Field(min_length=1)


def register_agent_routes(app, manager):
    def ensure_idle():
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the current work to finish before editing agent definitions.", "agents")

    @app.get("/api/agents")
    async def catalog(workspace: str | None = None):
        manager.profiles.check_workspace(workspace)
        return manager.profiles.catalog()

    @app.post("/api/agents/preview")
    async def preview(value: AgentPreview):
        return manager.profiles.preview(**value.model_dump())

    @app.post("/api/agents/save")
    async def save(value: AgentInput):
        ensure_idle()
        return manager.profiles.save(**value.model_dump())

    @app.get("/api/agents/{role_id}/source")
    async def source(role_id: str, workspace: str | None = None):
        return manager.profiles.source(role_id, workspace)

    @app.post("/api/agents/{role_id}/source/preview")
    async def preview_source(role_id: str, value: AgentSourceEdit):
        return manager.profiles.edit_source(role_id, **value.model_dump(), save=False)

    @app.post("/api/agents/{role_id}/source")
    async def save_source(role_id: str, value: AgentSourceEdit):
        ensure_idle()
        return manager.profiles.edit_source(role_id, **value.model_dump(), save=True)

    @app.post("/api/agents/{role_id}/teach")
    async def teach(role_id: str, value: AgentTeaching):
        ensure_idle()
        manager.profiles.check_workspace(value.workspace)
        role = manager.profiles.get(role_id)
        if role["builtin"]:
            raise HarnessError("invalid_agent", "Choose a workspace agent to teach.", "agents")
        if role["sha256"] != value.expected_sha256:
            raise source_conflict()
        correction = value.correction.strip()
        if not correction:
            raise HarnessError("invalid_agent", "Enter a reusable correction.", "agents")
        session = manager.create_session(f"Teach {role_id}", role_id="agent-builder")
        try:
            run_id = manager.start(session["id"], correction, teaching=role)
        except HarnessError:
            manager.store.delete_session(session["id"])
            raise
        return {"session_id": session["id"], "run_id": run_id}

    @app.get("/api/agents/{role_id}/export")
    async def export(role_id: str, format: AgentFormat = Query(default="claude"), workspace: str | None = None):
        manager.profiles.check_workspace(workspace)
        return manager.profiles.export(role_id, format)

    @app.get("/api/agents/{role_id}")
    async def detail(role_id: str, workspace: str | None = None):
        manager.profiles.check_workspace(workspace)
        return manager.profiles.get(role_id)
