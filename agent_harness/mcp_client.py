"""A request-scoped, handshake-based Streamable HTTP MCP client."""
import asyncio
import json
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx

from . import __version__
from .errors import HarnessError, redact


VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_RESPONSE_BYTES = 4_000_000
MAX_CATALOG_BYTES = 12_000_000
MAX_RESULT_CHARS = 24_000
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def error(code, message):
    return HarnessError("mcp_" + code, message, "mcp")


def protocol():
    return error("protocol", "The MCP server returned an invalid or unsupported protocol response.")


def parse_json(data):
    try:
        return json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        raise protocol() from None


async def chunks(response):
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise error("limit", "The MCP response exceeded the size limit.")
        yield chunk


async def sse_messages(response):
    # Decode whole SSE data fields after the blank line, including multiline JSON.
    tail, fields, previous_cr = b"", [], False
    async for chunk in chunks(response):
        if previous_cr and chunk.startswith(b"\n"):
            chunk = chunk[1:]
        if not chunk:
            continue
        previous_cr = chunk.endswith(b"\r")
        lines = (tail + chunk.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).split(b"\n")
        tail = lines.pop()
        for line in lines:
            if line == b"":
                if fields and any(fields):
                    yield parse_json(b"\n".join(fields))
                fields.clear()
            elif line == b"data" or line.startswith(b"data:"):
                value = line[5:]
                fields.append(value[1:] if value.startswith(b" ") else value)


class McpClient:
    def __init__(self, http, url, secrets):
        self.http, self.url, self.secrets = http, url, secrets
        self.session_id, self.sequence = "", 0

    def safe(self, value):
        secrets = (*self.secrets, self.session_id)
        if isinstance(value, str):
            return redact(value, secrets)
        if isinstance(value, list):
            return [self.safe(item) for item in value]
        if isinstance(value, dict):
            return {redact(key, secrets): self.safe(item) for key, item in value.items()}
        return value

    async def send(self, message):
        method = message.get("method")
        try:
            async with asyncio.timeout(75), self.http.stream("POST", self.url, json=message) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise error("redirect", "The MCP endpoint redirected. Enter the final trusted URL directly.")
                if status in {401, 403}:
                    raise error("auth", "The MCP server denied access. Check the credential, scopes and organization policy.")
                if status >= 400:
                    raise error("upstream" if status >= 500 else "http", f"The MCP endpoint returned HTTP {status}.")
                if method == "initialize" and response.headers.get("Mcp-Session-Id"):
                    session = response.headers["Mcp-Session-Id"]
                    if not re.fullmatch(r"[!-~]{1,4096}", session):
                        raise protocol()
                    self.session_id = session
                    self.http.headers["Mcp-Session-Id"] = session
                if "id" not in message or method is None:
                    if status not in {200, 202, 204}:
                        raise protocol()
                    return None
                media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if media == "application/json":
                    body = b"".join([part async for part in chunks(response)])
                    return self.result(parse_json(body), message["id"])
                if media == "text/event-stream":
                    async for item in sse_messages(response):
                        if not isinstance(item, dict) or item.get("jsonrpc") != "2.0":
                            raise protocol()
                        if "method" in item:
                            if "id" in item:
                                answer = {"result": {}} if item["method"] == "ping" else {
                                    "error": {"code": -32601, "message": "Client method unavailable."}}
                                await self.send({"jsonrpc": "2.0", "id": item["id"], **answer})
                        elif item.get("id") == message["id"]:
                            return self.result(item, message["id"])
                raise protocol()
        except (httpx.HTTPError, TimeoutError):
            raise error("transport", "The MCP connection failed or timed out. Check the endpoint and network.") from None

    def result(self, item, request_id):
        if (not isinstance(item, dict) or item.get("jsonrpc") != "2.0" or item.get("id") != request_id
                or ("result" in item) == ("error" in item)):
            raise protocol()
        if "error" in item:
            info = item["error"]
            if not isinstance(info, dict) or not isinstance(info.get("message"), str):
                raise protocol()
            raise error("rpc", "MCP server error: " + self.safe(info["message"])[:500])
        if not isinstance(item["result"], dict):
            raise protocol()
        return item["result"]

    async def request(self, method, params):
        self.sequence += 1
        return await self.send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})

    async def initialize(self):
        info = await self.request("initialize", {"protocolVersion": VERSIONS[0], "capabilities": {},
            "clientInfo": {"name": "bat-agent-lab", "version": __version__}})
        version, capabilities = info.get("protocolVersion"), info.get("capabilities")
        if version not in VERSIONS or not isinstance(capabilities, dict) or not isinstance(capabilities.get("tools"), dict):
            raise error("capabilities", "This endpoint must support MCP tools and a supported handshake protocol version.")
        self.http.headers["MCP-Protocol-Version"] = version
        await self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def tools(self):
        found, cursors, params, total = {}, set(), {}, 0
        for _ in range(100):
            page = await self.request("tools/list", params)
            batch = page.get("tools")
            if not isinstance(batch, list):
                raise protocol()
            total += len(json.dumps(batch, ensure_ascii=False).encode("utf-8"))
            if total > MAX_CATALOG_BYTES or len(found) + len(batch) > 2000:
                raise error("limit", "The MCP tool catalog exceeded the size limit.")
            for tool in batch:
                if not isinstance(tool, dict):
                    raise protocol()
                name, schema = tool.get("name"), tool.get("inputSchema")
                if (not isinstance(name, str) or not re.fullmatch(r"[\w.\-]{1,128}", name, re.ASCII)
                        or name in found or not isinstance(schema, dict) or schema.get("type") != "object"):
                    raise protocol()
                annotations = tool.get("annotations") or {}
                if not isinstance(annotations, dict) or not isinstance(tool.get("description", ""), str):
                    raise protocol()
                # A server may omit optional annotations. A contradiction always vetoes a hosted read.
                found[name] = self.safe({"name": name, "description": tool.get("description", "")[:900],
                                         "inputSchema": schema, "annotations": annotations})
                if found[name]["name"] != name:
                    raise protocol()
            cursor = page.get("nextCursor")
            if cursor is None:
                return found
            if not isinstance(cursor, str) or cursor in cursors or len(cursor) > 8192:
                raise protocol()
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise error("limit", "The MCP tool catalog exceeded the page limit.")

    async def call(self, name, arguments, *, write):
        try:
            result = await self.request("tools/call", {"name": name, "arguments": arguments})
            content = result.get("content")
            if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
                raise protocol()
            output = {"text": [str(b.get("text", "")) for b in content if b.get("type") == "text"]}
            if "structuredContent" in result:
                output["structuredContent"] = result["structuredContent"]
            if len(output["text"]) != len(content):
                output["other_content_types"] = [str(b.get("type")) for b in content if b.get("type") != "text"]
            if "isError" in result and not isinstance(result["isError"], bool):
                raise protocol()
            output = self.safe(output)
            if result.get("isError"):
                raise error("tool_error", ("The MCP tool reported an error. " + " ".join(output["text"]))[:700])
            serialized = json.dumps(output, ensure_ascii=False)
            if len(serialized) > MAX_RESULT_CHARS:
                return {"truncated": True, "excerpt": serialized[:MAX_RESULT_CHARS]}
            return output
        except HarnessError as exc:
            if write and exc.code in {"mcp_transport", "mcp_protocol", "mcp_upstream", "mcp_limit"}:
                raise error("outcome_unknown", "The remote operation may have completed. Check the service before retrying.") from None
            raise


@asynccontextmanager
async def connect(url, headers, secrets):
    headers = {"Accept": "application/json, text/event-stream", **headers}
    async with httpx.AsyncClient(headers=headers, follow_redirects=False, timeout=httpx.Timeout(45, connect=10),
                                 trust_env=urlsplit(url).hostname not in LOOPBACK) as http:
        client = McpClient(http, url, secrets)
        try:
            await client.initialize()
            yield client
        finally:
            if client.session_id:
                try:
                    async with asyncio.timeout(3), http.stream("DELETE", url):
                        pass
                except (httpx.HTTPError, TimeoutError):
                    pass
