import asyncio
import base64
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from agent_harness.tests.test_workbench import client_for


@pytest.fixture
def provider():
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", media="application/json", **headers):
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self):
            self.server.closed.append(self.headers.get("Mcp-Session-Id"))
            self.reply(204)

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append((self.path, dict(self.headers), request))
            method = request.get("method")
            fault = self.server.fault
            if self.path == "/redirect":
                return self.reply(307, Location="/destination")
            if self.path == "/v1/chat/completions":
                answer = self.server.model_replies.pop(0)
                self.server.model_requests.append(request)
                body = {"choices": [{"message": answer, "finish_reason": "tool_calls" if "tool_calls" in answer else "stop"}]}
                return self.reply(200, json.dumps(body).encode())
            if request.get("jsonrpc") != "2.0" or self.headers.get("Accept") != "application/json, text/event-stream":
                return self.reply(400)
            headers = {}
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "fixture", "version": "1"}}
                headers["Mcp-Session-Id"] = "fixture-session-sensitive"
            elif self.headers.get("Mcp-Session-Id") != "fixture-session-sensitive" or self.headers.get("Mcp-Protocol-Version") != "2025-06-18":
                return self.reply(400)
            elif method == "notifications/initialized":
                return self.reply(202)
            elif method == "tools/list":
                schema = {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}
                if request.get("params", {}).get("cursor") == "another":
                    result = {"tools": [{"name": "editJiraIssue", "description": "Edit an issue",
                                        "annotations": {"readOnlyHint": True}, "inputSchema": schema}]}
                    result["tools"].extend({"name": name, "inputSchema": schema} for name in self.server.extra_tools)
                    if fault == "cursor":
                        result["nextCursor"] = "another"
                else:
                    result = {"tools": [{"name": "getJiraIssue", "description": "Read an issue",
                                         "annotations": {"readOnlyHint": self.server.read_hint}, "inputSchema": schema}],
                              "nextCursor": "another"}
            elif method == "tools/call":
                self.server.remote_calls.append(request["params"])
                if fault == "dropped":
                    return self.reply(502)
                if fault == "rpc":
                    return self.reply(200, json.dumps({"jsonrpc": "2.0", "id": request["id"],
                        "error": {"code": -32602, "message": "Invalid example input"}}).encode())
                message = self.headers.get("Authorization", "") + " " + self.headers["Mcp-Session-Id"]
                result = {"content": [{"type": "text", "text": "Example issue " + message}],
                          "structuredContent": {"key": request["params"]["arguments"]["key"]}}
                if fault == "tool":
                    result["isError"] = True
            else:
                return self.reply(400)
            response = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})
            if method in {"tools/list", "tools/call"}:
                stream = (": keepalive\r\n\r\nid: 1\r\ndata:\r\n\r\n"
                          'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\r\n\r\n'
                          "event: message\r\ndata: " + response + "\r\n\r\n")
                return self.reply(200, stream.encode(), "text/event-stream; charset=utf-8")
            return self.reply(200, response.encode(), **headers)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    server.requests, server.closed, server.remote_calls = [], [], []
    server.model_requests, server.model_replies = [], []
    server.read_hint, server.fault = True, None
    server.extra_tools = []
    server.url = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_endpoints_and_nonsecret_metadata_survive_restart(settings):
    with client_for(settings.root) as client:
        index = client.get("/api/mcp/servers")
        assert index.status_code == 200
        presets = {item["id"]: item for item in index.json()["presets"]}
        assert presets["github"]["url"] == "https://api.githubcopilot.com/mcp/"
        assert presets["atlassian"]["url"] == "https://mcp.atlassian.com/v2/mcp?tools=all"
        payload = {"name": "Example tracker", "preset": "atlassian", "auth": "basic",
                   "email": "person@example.test", "token": "memory-placeholder"}
        created = client.post("/api/mcp/servers", json=payload)
        assert created.status_code == 200, created.text
        result = created.json()
        assert result["credential_ready"] and result["selected"] == []
        assert payload["email"] not in created.text and payload["token"] not in created.text
        for url in ["http://insecure.example.test/mcp", "https://user:pass@example.test/mcp",
                    "https://example.test/mcp?key=private", "file:///example/mcp"]:
            assert client.post("/api/mcp/servers", json={"preset": "custom", "name": "Custom", "url": url,
                                                         "auth": "none"}).status_code == 400
    with client_for(settings.root) as reopened:
        item = reopened.get("/api/mcp/servers").json()["servers"][0]
        assert item["id"] == result["id"] and not item["credential_ready"]
    for path in settings.state_dir.rglob("*"):
        if path.is_file():
            assert b"memory-placeholder" not in path.read_bytes()
            assert b"person@example.test" not in path.read_bytes()


def test_protocol_discovery_allowlist_and_no_credential_redirect(settings, provider):
    with client_for(settings.root) as client:
        base = "/api/mcp/servers"
        result = client.post(base, json={"preset": "custom", "name": "Example", "url": provider.url + "/mcp",
                                         "auth": "bearer", "token": "test-mcp-placeholder"})
        assert result.status_code == 200, result.text
        item = result.json()
        url = f"{base}/{item['id']}"
        catalog = client.post(url + "/discover", json={})
        assert catalog.status_code == 200, catalog.text
        assert {t["name"]: t["access"] for t in catalog.json()["tools"]} == {
            "getJiraIssue": "approval", "editJiraIssue": "approval"}
        assert [m["method"] for _, _, m in provider.requests] == [
            "initialize", "notifications/initialized", "tools/list", "tools/list"]
        assert provider.closed == ["fixture-session-sensitive"]
        grant = {"revision": item["revision"], "tools": ["getJiraIssue"]}
        assert client.post(url + "/tools", json=grant).status_code == 400
        enabled = client.post(url + "/tools", json={**grant, "allow_writes": True}).json()
        assert enabled["selected"] == ["getJiraIssue"]
        assert client.post(url + "/tools", json={**grant, "tools": []}).status_code != 200
        redirect = client.post(base, json={"preset": "custom", "name": "Redirect", "url": provider.url + "/redirect",
                                           "auth": "bearer", "token": "test-mcp-placeholder"}).json()
        rejected = client.post(f"{base}/{redirect['id']}/discover", json={})
        assert rejected.json()["error"]["code"] == "mcp_redirect"
        assert not any(path == "/destination" for path, _, _ in provider.requests)
        provider.fault = "cursor"
        assert client.post(url + "/discover", json={}).json()["error"]["code"] == "mcp_protocol"


def test_chat_model_receives_scoped_results_and_waits_for_each_remote_write(settings, provider, monkeypatch):
    from agent_harness.mcp_connections import PRESETS
    # Route only this synthetic hosted preset to the loopback provider.
    monkeypatch.setitem(PRESETS["atlassian"], "url", provider.url + "/mcp")
    monkeypatch.setenv("EXAMPLE_MCP_TOKEN", "synthetic-api-token")
    monkeypatch.setenv("EXAMPLE_MCP_EMAIL", "person@example.test")
    folder = settings.root / "config"
    folder.mkdir()
    (folder / "model.yaml").write_text(f"endpoint: {provider.url}/v1\nmodel: fixture\ntrust_env: false\n", encoding="utf-8")
    secrets = ["synthetic-api-token", "person@example.test", "fixture-session-sensitive",
               base64.b64encode(b"person@example.test:synthetic-api-token").decode()]

    def tool_reply(name, args, nonce):
        return {"role": "assistant", "content": None, "tool_calls": [{"id": nonce, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}]}

    def wait(client, run, states):
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            result = client.get("/api/runs/" + run).json()
            if result["status"] in states:
                return result
            time.sleep(.12)
        pytest.fail(f"Unexpected final state {result['status']}: {result.get('error')}")

    base = "/api/mcp/servers"
    with client_for(settings.root) as client:
        item = client.post(base, json={"name": "Example tracker", "preset": "atlassian", "auth": "basic",
                                       "token_env": "EXAMPLE_MCP_TOKEN", "email_env": "EXAMPLE_MCP_EMAIL"}).json()
        url = f"{base}/{item['id']}"
        catalog = client.post(url + "/discover", json={}).json()
        assert {t["name"]: t["access"] for t in catalog["tools"]} == {"getJiraIssue": "read", "editJiraIssue": "approval"}
        enabled = client.post(url + "/tools", json={"revision": item["revision"], "tools": ["getJiraIssue", "editJiraIssue"],
                                                    "allow_writes": True}).json()
        args = {"server": item["id"], "tool": "getJiraIssue", "arguments": {"key": "EX-1"}}
        edit = {**args, "tool": "editJiraIssue"}
        provider.model_replies.extend([tool_reply("mcp_list_tools", {}, "list"),
            tool_reply("mcp_list_tools", {"server": item["id"], "tool": "getJiraIssue"}, "schema"),
            tool_reply("mcp_read", args, "read"), {"role": "assistant", "content": "Example issue EX-1."}])
        reviewer = client.post("/api/sessions", json={"role_id": "reviewer"}).json()["id"]
        run = client.post(f"/api/sessions/{reviewer}/runs", json={"prompt": "Read example EX-1."}).json()["run_id"]
        assert wait(client, run, {"completed", "failed"})["status"] == "completed"
        request = provider.model_requests[-1]
        names = {t["function"]["name"] for t in request["tools"]}
        assert "mcp_read" in names and "mcp_write" not in names
        results = [json.loads(m["content"]) for m in request["messages"] if m["role"] == "tool"]
        assert [r["tool"] for r in results[0]["result"]["tools"]] == ["getJiraIssue"]
        assert results[1]["result"]["inputSchema"]["required"] == ["key"]
        assert results[2]["result"]["structuredContent"] == {"key": "EX-1"}
        assert len(provider.remote_calls) == 1
        assert all(s not in json.dumps(provider.model_requests) + client.get(f"/api/runs/{run}").text for s in secrets)

        general = client.post("/api/sessions", json={"approval_mode": "trusted"}).json()["id"]
        client.app.state.store.set_execution_approval(general, True)
        provider.model_replies.extend([tool_reply("mcp_write", edit, "change"), {"role": "assistant", "content": "Done."}])
        run = client.post(f"/api/sessions/{general}/runs", json={"prompt": "Edit the example."}).json()["run_id"]
        pending = wait(client, run, {"awaiting_approval", "failed"})
        approval = next(e["data"] for e in pending["events"] if e["type"] == "approval_required")
        assert not approval["can_allow_all"] and approval["arguments"]["tool"] == "editJiraIssue"
        assert len(provider.remote_calls) == 1
        client.post(f"/api/runs/{run}/approval", json={"approval_id": approval["approval_id"], "approved": True})
        assert wait(client, run, {"completed", "failed"})["status"] == "completed"
        assert provider.remote_calls[-1] == {"name": "editJiraIssue", "arguments": {"key": "EX-1"}}
        assert all(h.get("Authorization") == "Basic " + secrets[-1] for p, h, _ in provider.requests if p == "/mcp")

        provider.model_replies.append(tool_reply("mcp_write", edit, "revoke-pending"))
        run = client.post(f"/api/sessions/{general}/runs", json={"prompt": "Edit again."}).json()["run_id"]
        approval = next(e["data"] for e in wait(client, run, {"awaiting_approval"})["events"] if e["type"] == "approval_required")
        assert client.post(url + "/tools", json={"revision": enabled["revision"], "tools": []}).status_code == 200
        provider.model_replies.append({"role": "assistant", "content": "The operator revoked the tool."})
        client.post(f"/api/runs/{run}/approval", json={"approval_id": approval["approval_id"], "approved": True})
        result = wait(client, run, {"completed", "failed"})
        assert any(e["type"] == "tool_result" and e["data"]["error"]["code"] == "mcp_changed" for e in result["events"])
        assert len(provider.remote_calls) == 2
        assert all(s not in client.get(f"/api/sessions/{general}").text for s in secrets)


def test_credentials_expire_and_pending_oauth_is_bound_to_connection(settings, monkeypatch):
    from agent_harness.errors import HarnessError
    from agent_harness import mcp_connections

    service = mcp_connections.McpConnections(settings.state_dir)
    item = service.add(preset="github", name="Browser", auth="oauth")
    monkeypatch.setattr(mcp_connections, "monotonic", lambda: 500)
    connected = service.set_session_bearer(item["id"], item["url"], "transient-oauth",
                                           expected_revision=item["revision"], expires_in=30)
    assert connected["credential_ready"]
    with pytest.raises(HarnessError):
        service.set_session_bearer(item["id"], item["url"], "older-login", expected_revision=item["revision"])
    monkeypatch.setattr(mcp_connections, "monotonic", lambda: 531)
    assert not service.get(item["id"])["credential_ready"]
    with pytest.raises(HarnessError, match="credential"):
        service.connection(service.record(item["id"]))
    assert b"transient-oauth" not in service.file.read_bytes()


def test_unknown_tools_fail_before_approval_and_interrupted_writes_are_not_replayed(settings, skills, provider):
    from agent_harness.errors import HarnessError
    from agent_harness.agent_profiles import AgentProfiles
    from agent_harness.mcp_connections import McpConnections
    from agent_harness.runtime.tools import ToolRegistry

    service = McpConnections(settings.state_dir)
    item = service.add(name="Example", preset="custom", url=provider.url + "/mcp", auth="none")

    async def scenario():
        await service.discover(item["id"])
        service.grant(item["id"], item["revision"], ["editJiraIssue"], allow_writes=True)
        registry = ToolRegistry(settings, skills, profile=AgentProfiles(settings, skills).get(), mcp=service)
        args = {"server": item["id"], "tool": "getJiraIssue", "arguments": {"key": "EX-1"}}
        with pytest.raises(HarnessError) as denied:
            registry.validate("mcp_write", args)
        assert denied.value.code == "mcp_permission"
        args["tool"] = "editJiraIssue"
        for fault, code in [("rpc", "mcp_rpc"), ("tool", "mcp_tool_error"), ("dropped", "mcp_outcome_unknown")]:
            provider.fault = fault
            with pytest.raises(HarnessError) as failed:
                await registry.call("mcp_write", args)
            assert failed.value.code == code
            assert "fixture-session-sensitive" not in failed.value.message
        assert len(provider.remote_calls) == 3

    asyncio.run(scenario())


def test_atlassian_flat_catalog_includes_confluence_and_prevents_indirect_calls(settings, provider, monkeypatch):
    from agent_harness.errors import HarnessError
    from agent_harness.mcp_connections import McpConnections, PRESETS

    monkeypatch.setitem(PRESETS["atlassian"], "url", provider.url + "/mcp")
    provider.extra_tools = ["getConfluenceContent", "searchConfluence", "executeRead", "executeWrite", "executeDestructive"]
    service = McpConnections(settings.state_dir)
    item = service.add(name="Tracker and wiki", preset="atlassian", auth="bearer", token="example-token")

    async def scenario():
        catalog = {t["name"]: t["access"] for t in (await service.discover(item["id"]))["tools"]}
        assert catalog["getConfluenceContent"] == catalog["searchConfluence"] == "read"
        for name in ("executeRead", "executeWrite", "executeDestructive"):
            assert catalog[name] == "blocked"
            with pytest.raises(HarnessError):
                service.grant(item["id"], item["revision"], [name], allow_writes=True)
        service.grant(item["id"], item["revision"], ["getJiraIssue"])
        provider.read_hint = False
        with pytest.raises(HarnessError) as changed:
            await service.call(service.snapshot(), "read", item["id"], "getJiraIssue", {"key": "EX-1"})
        assert changed.value.code == "mcp_changed" and provider.remote_calls == []

    asyncio.run(scenario())


def test_configured_environment_credentials_do_not_reach_existing_process_tools(settings, skills, monkeypatch):
    from agent_harness.mcp_connections import McpConnections
    from agent_harness.runtime.processes import ProcessTools

    monkeypatch.setenv("EXAMPLE_TRACKER_VALUE", "account-credential")
    monkeypatch.setenv("EXAMPLE_TRACKER_OWNER", "person@example.test")
    monkeypatch.setenv("EXAMPLE_ORDINARY", "available")
    tools = ProcessTools(settings.workspace, settings.execution, skills)
    argv = [sys.executable, "-c", "import os; print({k:v for k,v in os.environ.items() if k.startswith('EXAMPLE_')})"]
    service = McpConnections(settings.state_dir)
    service.add(preset="atlassian", name="Example", auth="basic",
                token_env="EXAMPLE_TRACKER_VALUE", email_env="EXAMPLE_TRACKER_OWNER")
    result = asyncio.run(tools.run_command(argv))
    assert result["ok"] and "available" in result["stdout"]
    assert "account-credential" not in result["stdout"] and "person@example.test" not in result["stdout"]
