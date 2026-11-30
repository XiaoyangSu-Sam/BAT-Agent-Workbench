from typing import Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from .agent_formats import MAX_SOURCE
from .errors import HarnessError


AgentFormat = Literal["claude", "codex", "copilot"]


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_SOURCE)
    format: AgentFormat = "claude"
    filename: str = Field(default="", max_length=255)
    model_id: str | None = Field(default=None, max_length=200)
    expected_sha256: str = Field(default="", pattern=r"^(|[a-f0-9]{64})$")

class AgentPreview(AgentInput):
    target_format: AgentFormat | None = None


def register_agent_routes(app, manager):
    @app.get("/api/agents")
    async def catalog():
        return manager.profiles.catalog()

    @app.post("/api/agents/preview")
    async def preview(value: AgentPreview):
        return manager.profiles.preview(**value.model_dump())

    @app.post("/api/agents/save")
    async def save(value: AgentInput):
        if manager.busy():
            raise HarnessError("workspace_busy", "Wait for the current work to finish before editing agent definitions.", "agents")
        return manager.profiles.save(**value.model_dump())

    @app.get("/api/agents/{role_id}/export")
    async def export(role_id: str, format: AgentFormat = Query(default="claude")):
        return manager.profiles.export(role_id, format)

    @app.get("/api/agents/{role_id}")
    async def detail(role_id: str):
        return manager.profiles.get(role_id)
