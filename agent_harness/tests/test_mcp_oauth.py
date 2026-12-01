import asyncio
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from agent_harness.errors import HarnessError
from agent_harness.mcp_connections import McpConnections
from agent_harness.mcp_oauth import BrowserAuthorization


CALLBACK = "http://127.0.0.1:8765/oauth/mcp/callback"


def fixture_flow(tmp_path, preset="atlassian", wrong_host=False):
    settings = McpConnections(tmp_path)
    item = settings.add(name="Fixture", preset=preset, auth="oauth")
    host = "auth.atlassian.com" if preset == "atlassian" else "github.com"
    resource = "https://mcp.atlassian.com/v2/mcp" if preset == "atlassian" else "https://api.githubcopilot.com/mcp"
    issuer = "https://" + host + "/tenant"
    forms = []
    def fixture(request):
        path = request.url.path
        if "oauth-protected-resource" in path:
            body = {"resource": resource, "authorization_servers": ["https://unexpected.example" if wrong_host else issuer]}
        elif "oauth-authorization-server" in path:
            body = {"issuer": issuer, "authorization_endpoint": issuer + "/authorize", "token_endpoint": issuer + "/token",
                    "code_challenge_methods_supported": ["S256"]}
            if preset == "atlassian":
                body["registration_endpoint"] = issuer + "/register"
        elif path.endswith("/register"):
            body = {"client_id": "public-fixture"}
        else:
            forms.append(parse_qs(request.content.decode("ascii")))
            body = {"access_token": "temporary-fixture-token", "token_type": "bearer", "expires_in": 120}
        return httpx.Response(200, json=body)
    return BrowserAuthorization(settings, transport=httpx.MockTransport(fixture)), item["id"], forms


@pytest.mark.parametrize("preset", ["github", "atlassian"])
def test_pkce_sign_in_binds_resource_and_single_use_state(tmp_path, monkeypatch, preset):
    monkeypatch.setenv("BAT_GITHUB_MCP_CLIENT_ID", "fixture-github-app")
    monkeypatch.delenv("BAT_ATLASSIAN_MCP_CLIENT_ID", raising=False)
    flow, key, forms = fixture_flow(tmp_path, preset)
    result = asyncio.run(flow.start(key, CALLBACK))
    query = parse_qs(urlsplit(result["authorization_url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    state, = query["state"]
    asyncio.run(flow.finish(state, "fixture-code", CALLBACK))
    form, = forms
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest()).decode().rstrip("=")
    assert [challenge] == query["code_challenge"]
    assert form["resource"] == query["resource"] and form["redirect_uri"] == [CALLBACK]
    assert flow.service.get(key)["credential_ready"]
    assert b"temporary-fixture-token" not in (tmp_path / "mcp.sqlite3").read_bytes()
    with pytest.raises(HarnessError):
        asyncio.run(flow.finish(state, "fixture-code", CALLBACK))


def test_untrusted_issuer_or_changed_connection_cannot_accept_code(tmp_path):
    flow, key, _ = fixture_flow(tmp_path, wrong_host=True)
    with pytest.raises(HarnessError):
        asyncio.run(flow.start(key, CALLBACK))
    second = tmp_path / "second"
    second.mkdir()
    flow, key, forms = fixture_flow(second)
    result = asyncio.run(flow.start(key, CALLBACK))
    state, = parse_qs(urlsplit(result["authorization_url"]).query)["state"]
    flow.service.remove(key, flow.service.get(key)["revision"])
    with pytest.raises((HarnessError, KeyError)):
        asyncio.run(flow.finish(state, "fixture-code", CALLBACK))
    assert not forms
