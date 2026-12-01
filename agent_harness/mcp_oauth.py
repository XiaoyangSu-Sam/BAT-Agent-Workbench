"""Browser authorization for the two hosted MCP presets. Secrets live in process memory."""
import base64
import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import Request
from fastapi.responses import HTMLResponse

from .errors import HarnessError
from .mcp_connections import PRESETS


PROVIDERS = {
    "github": ("api.githubcopilot.com", "github.com", "public_repo"),
    "atlassian": ("mcp.atlassian.com", "auth.atlassian.com",
                  "read:me read:jira:agent-interface search:jira:agent-interface "
                  "read:confluence:agent-interface search:confluence:agent-interface"),
}
CALLBACK = "/oauth/mcp/callback"


def problem(message):
    return HarnessError("mcp_sign_in", message, "mcp")


def trusted(url, host):
    if not isinstance(url, str):
        raise problem("The provider returned an invalid authorization URL.")
    value = urlsplit(url)
    if value.scheme != "https" or value.netloc != host or value.fragment or value.query:
        raise problem("The provider returned an unexpected authorization URL.")
    return url


@dataclass
class Pending:
    server: dict
    redirect: str
    verifier: str
    issuer: str
    resource: str
    client_id: str
    secret: str
    token_url: str
    deadline: float


class BrowserAuthorization:
    def __init__(self, service, *, transport=None):
        self.service = service
        self.transport = transport
        self.pending = {}
        self.clients = {}

    async def request(self, method, url, **kwargs):
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=15, follow_redirects=False) as client:
                async with client.stream(method, url, headers={"Accept": "application/json"}, **kwargs) as response:
                    if not response.is_success:
                        raise problem(f"The authorization service returned HTTP {response.status_code}.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 128_000:
                            raise problem("Authorization metadata exceeded the response limit.")
                    data = json.loads(body)
                    if not isinstance(data, dict):
                        raise ValueError()
                    return data
        except (httpx.HTTPError, ValueError, UnicodeError) as exc:
            raise problem("The authorization service could not be reached or returned an invalid response.") from exc

    async def start(self, server_id, redirect):
        server = self.service.get(server_id)
        preset = server["preset"]
        if preset not in PROVIDERS or server["url"] != PRESETS[preset]["url"] or server["auth"] != "oauth":
            raise problem("Select browser sign-in on a hosted GitHub or Atlassian connection.")
        callback = urlsplit(redirect)
        if (callback.scheme != "http" or callback.hostname not in {"127.0.0.1", "localhost", "::1"} or
                callback.path != CALLBACK or callback.username or callback.password or callback.query or callback.fragment):
            raise problem("Browser sign-in requires a BAT loopback callback.")
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v.deadline > now and v.server["id"] != server_id}
        if len(self.pending) >= 20:
            raise problem("Finish or close pending sign-ins before starting another.")
        api_host, auth_host, defaults = PROVIDERS[preset]
        path = urlsplit(server["url"]).path.rstrip("/")
        resource = f"https://{api_host}{path}"
        protected = await self.request("GET", f"https://{api_host}/.well-known/oauth-protected-resource{path}")
        issuers = protected.get("authorization_servers")
        if protected.get("resource", "").rstrip("/") != resource or not isinstance(issuers, list) or not issuers:
            raise problem("The MCP server did not advertise its expected resource and authorization server.")
        issuer = trusted(issuers[0], auth_host)
        metadata = await self.request("GET", f"https://{auth_host}/.well-known/oauth-authorization-server{urlsplit(issuer).path}")
        if metadata.get("issuer") != issuer or "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise problem("The provider did not confirm its issuer and PKCE S256 support.")
        authorize = trusted(metadata.get("authorization_endpoint"), auth_host)
        token_url = trusted(metadata.get("token_endpoint"), auth_host)
        prefix = "BAT_" + preset.upper() + "_MCP_"
        client_id = os.getenv(prefix + "CLIENT_ID", "").strip()
        secret = os.getenv(prefix + "CLIENT_SECRET", "") if client_id else ""
        if not client_id:
            if not metadata.get("registration_endpoint"):
                raise problem("Set " + prefix + "CLIENT_ID for an approved OAuth app with callback " + redirect +
                              ", or use the provider's token option.")
            cache_key = (issuer, redirect)
            if cache_key not in self.clients:
                registered = await self.request("POST", trusted(metadata["registration_endpoint"], auth_host),
                                                json={"client_name": "BAT Agent Lab", "redirect_uris": [redirect],
                                                      "grant_types": ["authorization_code"], "response_types": ["code"],
                                                      "token_endpoint_auth_method": "none"})
                registered_id = registered.get("client_id")
                if not isinstance(registered_id, str) or not registered_id:
                    raise problem("Client registration did not return a client ID.")
                self.clients[cache_key] = registered_id
            client_id = self.clients[cache_key]
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        query = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code", "state": state,
                 "code_challenge": challenge, "code_challenge_method": "S256", "resource": resource,
                 "scope": os.getenv(prefix + "SCOPES", defaults)}
        self.pending[state] = Pending(server, redirect, verifier, issuer, resource, client_id, secret, token_url,
                                      time.monotonic() + 600)
        return {"authorization_url": authorize + "?" + urlencode(query)}

    async def finish(self, state, code, redirect, *, issuer=None, denied=False):
        pending = self.pending.pop(state, None)
        if (pending is None or pending.deadline <= time.monotonic() or pending.redirect != redirect
                or issuer is not None and issuer != pending.issuer):
            raise problem("The sign-in expired or its callback did not match. Start a new sign-in in BAT.")
        if denied or not code or len(code) > 8192:
            raise problem("Sign-in was declined or the provider did not return an authorization code.")
        server = self.service.get(pending.server["id"])
        if server["revision"] != pending.server["revision"]:
            raise problem("The connection changed during sign-in. Open the current connection and try again.")
        form = {"grant_type": "authorization_code", "code": code, "code_verifier": pending.verifier,
                "client_id": pending.client_id, "redirect_uri": redirect, "resource": pending.resource}
        if pending.secret:
            form["client_secret"] = pending.secret
        result = await self.request("POST", pending.token_url, data=form)
        token = result.get("access_token")
        if str(result.get("token_type", "")).lower() != "bearer" or not isinstance(token, str) or not token:
            raise problem("The provider did not return a bearer access token.")
        ttl = result.get("expires_in")
        if ttl is not None and (type(ttl) is not int or ttl <= 0):
            raise problem("The provider returned an invalid token lifetime.")
        self.service.set_session_bearer(server["id"], server["url"], token, expected_revision=server["revision"],
                                        expires_in=ttl)


def register_mcp_oauth(app, service):
    flow = BrowserAuthorization(service)

    @app.post("/api/mcp/servers/{server_id}/sign-in")
    async def start(server_id: str, request: Request):
        return await flow.start(server_id, str(request.base_url).rstrip("/") + CALLBACK)

    @app.get(CALLBACK, response_class=HTMLResponse)
    async def callback(request: Request, code: str = "", state: str = "", error: str = "", iss: str | None = None):
        try:
            await flow.finish(state, code, str(request.base_url).rstrip("/") + CALLBACK, issuer=iss, denied=bool(error))
            message, status = "Signed in. Return to MCP servers in BAT Agent Lab and discover tools.", 200
        except (HarnessError, KeyError):
            message, status = "Sign-in did not complete. Return to MCP servers and start a new sign-in.", 400
        html = ('<!doctype html><html lang="en"><meta charset="utf-8"><title>BAT Agent Lab</title><p>'
                + message + '</p><script src="/static/mcp-oauth.js"></script></html>')
        return HTMLResponse(html, status_code=status, headers={"Referrer-Policy": "no-referrer",
                            "Content-Security-Policy": "default-src 'none'; script-src 'self'; frame-ancestors 'none'"})
