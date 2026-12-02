"""Operator-owned connections and per-tool grants for remote MCP servers."""
import base64
import json
import math
import os
import re
import sqlite3
import uuid
from contextlib import closing
from time import monotonic
from urllib.parse import urlsplit

from .mcp_client import LOOPBACK, MAX_RESULT_CHARS, connect, error
from .runtime.processes import set_private_environment_names


PRESETS = {
    "github": {"name": "GitHub", "url": "https://api.githubcopilot.com/mcp/", "auth": "bearer"},
    "atlassian": {"name": "Atlassian Jira and Confluence", "url": "https://mcp.atlassian.com/v2/mcp?tools=all",
                  "auth": "basic"},
    "custom": {"name": "Custom HTTP server", "url": "", "auth": "none"},
}

# Only exact operations on the pinned provider endpoints qualify for unapproved reads.
HOSTED_READS = {
    "github": frozenset("""
        get_me get_file_contents get_commit list_commits list_branches list_tags get_tag
        list_releases get_latest_release get_release_by_tag search_repositories search_code
        issue_read list_issues search_issues get_label list_issue_types
        pull_request_read list_pull_requests search_pull_requests list_pull_request_files
    """.split()),
    "atlassian": frozenset("""
        atlassianUserInfo getAccessibleAtlassianResources getJiraIssue listJiraProjects
        getVisibleJiraProjects searchJiraIssuesUsingJql listJiraIssueComments listJiraIssueTransitions
        listJiraIssueRemoteIssueLinks getConfluencePage getConfluenceSpaces getPagesInConfluenceSpace
        getConfluencePageDescendants getConfluencePageFooterComments getConfluencePageInlineComments
        getConfluenceContent listConfluenceContent listConfluenceSpaces getConfluenceSpace
        listConfluenceComments getConfluenceComment listConfluenceContentVersions getConfluenceContentVersion
        diffConfluenceContentVersions searchConfluence searchConfluenceUsingCql search fetch
    """.split()),
}
DISPATCHERS = {"atlassian": {"execute", "executeTool", "execute_tool", "executeRead", "executeWrite", "executeDestructive"},
               "github": {"enable_toolset"}}


def endpoint(preset, url):
    if preset != "custom":
        expected = PRESETS[preset]["url"]
        if url and url != expected:
            raise error("config", "Use Custom HTTP server to configure a different endpoint.")
        return expected
    url = url.strip()
    try:
        parsed = urlsplit(url)
        if (not url or any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url or "?" in url or "#" in url
                or parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.port == 0
                or parsed.username is not None or parsed.password is not None
                or (parsed.scheme != "https" and parsed.hostname not in LOOPBACK)):
            raise ValueError()
    except ValueError:
        raise error("config", "Enter an HTTPS endpoint without credentials, query or fragment. HTTP is available on loopback.") from None
    return url


def access(server, tool):
    preset, name = server["preset"], tool["name"]
    if name in DISPATCHERS.get(preset, ()):
        return "blocked"
    annotations = tool["annotations"]
    if (name in HOSTED_READS.get(preset, ()) and server["url"] == PRESETS[preset]["url"]
            and annotations.get("readOnlyHint", True) is True and annotations.get("destructiveHint") is not True):
        return "read"
    return "approval"


def validate_credentials(token, email):
    if (not isinstance(token, str) or not isinstance(email, str) or len(token) > 16384 or len(email) > 320
            or any(ord(c) < 32 or ord(c) == 127 for c in token + email) or ":" in email):
        raise error("config", "The credential contains an unsupported character or exceeds its length limit.")


class McpConnections:
    def __init__(self, state_dir):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.file = state_dir / "mcp.sqlite3"
        self.credentials, self.catalogs = {}, {}
        self.expiries = {}
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS servers (id TEXT PRIMARY KEY, revision TEXT NOT NULL, data TEXT NOT NULL)")
        self.reserve_environment()

    def reserve_environment(self):
        names = {item[key] for item in self.records().values() for key in ("token_env", "email_env")}
        set_private_environment_names(self, names)

    def records(self):
        with closing(sqlite3.connect(self.file)) as db:
            return {key: {**json.loads(raw), "id": key, "revision": rev}
                    for key, rev, raw in db.execute("SELECT id, revision, data FROM servers ORDER BY rowid")}

    def record(self, server_id, revision=None):
        item = self.records().get(server_id)
        if not item or (revision is not None and item["revision"] != revision):
            raise error("changed", "The connection or tool permissions changed. Refresh MCP servers and try again.")
        return item

    def write(self, item, *, create=False):
        key, revision = item["id"], item.get("revision")
        new = uuid.uuid4().hex
        raw = json.dumps({k: v for k, v in item.items() if k not in {"id", "revision"}})
        with closing(sqlite3.connect(self.file)) as db, db:
            if create:
                db.execute("INSERT INTO servers (id, revision, data) VALUES (?,?,?)", (key, new, raw))
            elif db.execute("UPDATE servers SET revision=?, data=? WHERE id=? AND revision=?",
                            (new, raw, key, revision)).rowcount != 1:
                raise error("changed", "The saved connection changed. Refresh MCP servers and try again.")
        self.catalogs.pop(key, None)
        item["revision"] = new

    def credential(self, item):
        deadline = self.expiries.get(item["id"])
        if deadline is not None and monotonic() >= deadline:
            self.credentials.pop(item["id"], None)
            self.expiries.pop(item["id"], None)
        token, email = self.credentials.get(item["id"], ("", ""))
        return (token or os.environ.get(item["token_env"], ""),
                email or os.environ.get(item["email_env"], ""))

    def public(self, item):
        token, email = self.credential(item)
        return {k: item[k] for k in ("id", "revision", "name", "preset", "url", "auth", "token_env", "email_env")} | {
            "selected": list(item["grants"]), "allow_writes": "approval" in item["grants"].values(),
            "credential_ready": item["auth"] == "none" or bool(token and (item["auth"] != "basic" or email))}

    def get(self, server_id):
        return self.public(self.record(server_id))

    def approval_target(self, server_id):
        item = self.record(server_id)
        return item["name"] + " (" + urlsplit(item["url"]).netloc + ")"

    def index(self):
        return {"presets": [dict(id=key, **v) for key, v in PRESETS.items()],
                "servers": [self.public(item) for item in self.records().values()]}

    def add(self, *, name, preset, url="", auth=None, token="", email="", token_env="", email_env=""):
        name = name.strip()
        if preset not in PRESETS or not name or any(ord(c) < 32 for c in name) or len(name) > 80:
            raise error("config", "Choose a server preset and enter a short display name.")
        auth = auth or PRESETS[preset]["auth"]
        allowed = {"github": {"bearer", "oauth"}, "atlassian": {"basic", "bearer", "oauth"},
                   "custom": {"none", "bearer", "basic"}}[preset]
        if auth not in allowed:
            raise error("config", "Choose a supported authentication method for this server.")
        if any(value and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", value) for value in (token_env, email_env)):
            raise error("config", "Enter the environment variable name without a dollar sign.")
        if (auth in {"none", "oauth"} and (token or email or token_env or email_env)) or (auth != "basic" and (email or email_env)):
            raise error("config", "The supplied credentials do not match the selected authentication method.")
        validate_credentials(token, email)
        item = {"id": uuid.uuid4().hex, "name": name, "preset": preset, "url": endpoint(preset, url),
                "auth": auth, "token_env": token_env, "email_env": email_env, "grants": {}}
        self.write(item, create=True)
        self.reserve_environment()
        if token or email:
            self.credentials[item["id"]] = (token, email)
        return self.public(item)

    def credential_update(self, server_id, revision, token="", email=""):
        item = self.record(server_id, revision)
        if item["auth"] == "none" or (item["auth"] == "oauth" and token) or (item["auth"] != "basic" and email):
            raise error("config", "Use the credential method configured for this server.")
        validate_credentials(token, email)
        self.write(item)
        self.expiries.pop(server_id, None)
        self.credentials[server_id] = (token, email)
        return self.public(item)

    def set_session_bearer(self, server_id, expected_url, access_token, *, expected_revision=None, expires_in=None):
        item = self.record(server_id, expected_revision)
        if item["url"] != expected_url or item["auth"] != "oauth" or not access_token:
            raise error("changed", "The browser login no longer matches this connection.")
        validate_credentials(access_token, "")
        if expires_in is not None and (type(expires_in) not in {int, float} or not math.isfinite(expires_in) or expires_in <= 0):
            raise error("auth", "The browser returned an invalid credential lifetime.")
        self.write(item)
        self.expiries.pop(server_id, None)
        if expires_in is not None:
            self.expiries[server_id] = monotonic() + expires_in
        self.credentials[server_id] = (access_token, "")
        return self.public(item)

    def remove(self, server_id, revision):
        with closing(sqlite3.connect(self.file)) as db, db:
            if db.execute("DELETE FROM servers WHERE id=? AND revision=?", (server_id, revision)).rowcount != 1:
                raise error("changed", "The saved connection changed. Refresh MCP servers and try again.")
        self.credentials.pop(server_id, None)
        self.expiries.pop(server_id, None)
        self.catalogs.pop(server_id, None)
        self.reserve_environment()
        return {"removed": True}

    def connection(self, item, *, read=False):
        auth = item["auth"]
        headers, secrets = {}, []
        if auth != "none":
            token, email = self.credential(item)
            if not token or (auth == "basic" and not email):
                raise error("auth", "Provide the configured credential in MCP servers or in Agentlab's environment.")
            validate_credentials(token, email)
            if auth == "basic":
                encoded = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
                headers["Authorization"] = "Basic " + encoded
                secrets.extend([encoded, email])
            else:
                if not token.isascii():
                    raise error("auth", "Use an ASCII bearer token.")
                headers["Authorization"] = "Bearer " + token
            secrets.extend([token, headers["Authorization"]])
        if read and item["preset"] == "github":
            headers["X-MCP-Readonly"] = "true"
        return connect(item["url"], headers, tuple(sorted(secrets, key=len, reverse=True)))

    async def catalog(self, item):
        async with self.connection(item) as client:
            catalog = await client.tools()
        self.record(item["id"], item["revision"])
        self.catalogs[item["id"]] = (item["revision"], catalog)
        return catalog

    async def discover(self, server_id):
        item = self.record(server_id)
        catalog = await self.catalog(item)
        return {"revision": item["revision"], "tools": [
            {"name": name, "description": tool["description"], "access": access(item, tool)}
            for name, tool in catalog.items()]}

    def grant(self, server_id, revision, tools, allow_writes=False):
        item = self.record(server_id, revision)
        cached = self.catalogs.get(server_id)
        if tools and (not cached or cached[0] != revision):
            raise error("discover", "Test the connection and discover tools before selecting them.")
        grants = {}
        for name in tools:
            tool = cached[1].get(name)
            kind = access(item, tool) if tool else "blocked"
            if kind == "blocked" or (kind != "read" and not allow_writes):
                raise error("permission", "Choose a discovered tool and enable per-call approval for writes or unclassified tools.")
            grants[name] = kind
        item["grants"] = grants
        self.write(item)
        return self.public(item)

    def snapshot(self):
        return {item["id"]: (item["revision"], dict(item["grants"])) for item in self.records().values()
                if item["grants"] and self.public(item)["credential_ready"]}

    def allowed(self, snapshot, server_id, name, kind):
        bound = snapshot.get(server_id)
        if not bound or bound[1].get(name) != kind:
            raise error("permission", "This tool is outside the selected MCP permissions.")
        item = self.record(server_id, bound[0])
        if item["grants"].get(name) != kind:
            raise error("permission", "This tool is outside the selected MCP permissions.")
        return item

    async def model_list(self, snapshot, kinds, *, server="", tool="", offset=0):
        if tool and not server:
            raise error("permission", "Provide the server identifier from mcp_list_tools.")
        if server and tool:
            kind = snapshot.get(server, ("", {}))[1].get(tool)
            if kind not in kinds:
                raise error("permission", "This tool is outside the selected MCP permissions.")
            item = self.allowed(snapshot, server, tool, kind)
            cached = self.catalogs.get(server)
            catalog = cached[1] if cached and cached[0] == item["revision"] else await self.catalog(item)
            detail = catalog.get(tool)
            if not detail or access(item, detail) == "blocked" or (kind == "read" and access(item, detail) != "read"):
                raise error("changed", "This tool changed. Discover the server's tools and review its permissions.")
            if len(json.dumps(detail["inputSchema"], ensure_ascii=False)) > MAX_RESULT_CHARS:
                raise error("limit", "This tool's input schema exceeds the model tool-result limit.")
            return {"server": server, "tool": tool, "access": kind, "description": detail["description"],
                    "inputSchema": detail["inputSchema"]}
        rows = []
        for item in self.records().values():
            key = item["id"]
            if key not in snapshot or snapshot[key][0] != item["revision"] or (server and server != key):
                continue
            rows.extend({"server": key, "server_name": item["name"], "tool": name, "access": kind}
                        for name, kind in item["grants"].items() if kind in kinds)
        return {"tools": rows[offset:offset + 30], "next_offset": offset + 30 if len(rows) > offset + 30 else None}

    async def call(self, snapshot, kind, server, tool, arguments):
        item = self.allowed(snapshot, server, tool, kind)
        if len(json.dumps(arguments, ensure_ascii=False)) > 100_000:
            raise error("limit", "The MCP tool arguments exceeded the size limit.")
        async with self.connection(item, read=kind == "read") as client:
            # Check the actual tool in this session before presenting an approved call to the provider.
            catalog = await client.tools()
            current = catalog.get(tool)
            if not current or access(item, current) == "blocked" or (kind == "read" and access(item, current) != "read"):
                raise error("changed", "This tool changed. Discover the server's tools and review its permissions.")
            self.allowed(snapshot, server, tool, kind)
            return await client.call(tool, arguments, write=kind == "approval")


def register_mcp_tools(add, service, profile):
    snapshot = service.snapshot()
    if not snapshot:
        return
    kinds = set()
    if "mcp_read" in profile["tools"]:
        kinds.add("read")
    if "mcp_write" in profile["tools"]:
        kinds.add("approval")
    enabled = {kind for _, grants in snapshot.values() for kind in grants.values()} & kinds
    if not enabled:
        return
    selector = {"server": {"type": "string", "maxLength": 128}, "tool": {"type": "string", "maxLength": 128}}

    async def list_tools(**args):
        return await service.model_list(snapshot, kinds, **args)

    add("mcp_list_tools", "List enabled MCP tools for this role. Pass a returned server and tool to read its input schema.",
        {**selector, "offset": {"type": "integer", "minimum": 0}}, [], list_tools)
    params = {**selector, "arguments": {"type": "object"}}

    async def read(server, tool, arguments):
        return await service.call(snapshot, "read", server, tool, arguments)

    async def write(server, tool, arguments):
        return await service.call(snapshot, "approval", server, tool, arguments)

    if "read" in enabled:
        entry = add("mcp_read", "Call an enabled read-only MCP tool. Use the server, tool and argument schema from mcp_list_tools.",
                    params, list(params), read)
        entry["preflight"] = lambda args: service.allowed(snapshot, args["server"], args["tool"], "read")
    if "approval" in enabled:
        entry = add("mcp_write", "Request approval for one enabled remote write or unclassified tool. Review the target and arguments.",
                    params, list(params), write, "mcp_write")
        entry["preflight"] = lambda args: service.allowed(snapshot, args["server"], args["tool"], "approval")
