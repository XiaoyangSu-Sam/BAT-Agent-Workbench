from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class LocalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewServer(LocalInput):
    name: str = Field(min_length=1, max_length=80)
    preset: Literal["github", "atlassian", "custom"]
    url: str = Field(default="", max_length=2048)
    auth: Literal["none", "bearer", "basic", "oauth"] | None = None
    token_env: str = Field(default="", max_length=128)
    email_env: str = Field(default="", max_length=128)
    token: SecretStr = SecretStr("")
    email: SecretStr = SecretStr("")


class Revision(LocalInput):
    revision: str = Field(min_length=1, max_length=128)


class Credential(Revision):
    token: SecretStr = SecretStr("")
    email: SecretStr = SecretStr("")


class ToolSelection(Revision):
    tools: list[str] = Field(max_length=2000)
    allow_writes: bool = False


def register_mcp_routes(app, connections):
    base = "/api/mcp/servers"

    @app.get(base)
    async def mcp_servers():
        return connections.index()

    @app.post(base)
    async def add_mcp_server(value: NewServer):
        return connections.add(**value.model_dump(exclude={"token", "email"}),
                               token=value.token.get_secret_value(), email=value.email.get_secret_value())

    @app.post(base + "/{server_id}/credential")
    async def update_mcp_credential(server_id: str, value: Credential):
        return connections.credential_update(server_id, value.revision, value.token.get_secret_value(),
                                             value.email.get_secret_value())

    @app.post(base + "/{server_id}/discover")
    async def discover_mcp_tools(server_id: str):
        return await connections.discover(server_id)

    @app.post(base + "/{server_id}/tools")
    async def grant_mcp_tools(server_id: str, value: ToolSelection):
        return connections.grant(server_id, **value.model_dump())

    @app.delete(base + "/{server_id}")
    async def remove_mcp_server(server_id: str, value: Revision):
        return connections.remove(server_id, value.revision)
