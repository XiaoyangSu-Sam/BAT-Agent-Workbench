"""Local HTTP model fixture and clean app root for browser integration checks only."""
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import uuid
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from agent_harness.server import create_app

automatic = "--auto" in sys.argv[1:]
root = Path(sys.argv[2]) if automatic else Path(tempfile.mkdtemp(prefix="bat-workbench-qa-"))
(root/"workspace").mkdir()
(root/"workspace/README.md").write_text("# Browser test project\n\nOpen a file and talk to the agent.\n")
(root/"workspace/long.py").write_text("\n".join("# line "+str(i)+" "+"x"*90 for i in range(500))+"\n")
(root/"skills/local-coding").mkdir(parents=True)
(root/"skills/local-coding/SKILL.md").write_text("---\nname: Local coding\ndescription: Read, edit and run local code.\n---\nRead the file before editing.\n")
native_sources = {
    ".github/agents/ledger-reader.md": (
        "---\n# Keep this host comment.\nname: Ledger Reader\ndescription: Read ledger entries.\n"
        "tools: [read]\ntarget: vscode\nmetadata:\n  owner: ledger-team\n---\nUse QA_PROFILE_LEDGER.\n"),
    ".codex/agents/table-editor.toml": (
        '# Keep this host comment.\nname = "table_editor"\ndescription = "Edit project tables."\n'
        'sandbox_mode = "workspace-write"\nmodel_reasoning_effort = "low"\n'
        'developer_instructions = "Use QA_PROFILE_TABLE."\n'),
    ".claude/agents/field-guide.md": (
        "---\nname: field-guide\ndescription: Review field notes.\ntools: [Read, Skill]\n"
        "skills: [Field cards]\n---\nUse QA_PROFILE_GUIDE.\n"),
    ".github/skills/reference-cards/SKILL.md": (
        "---\nname: Field cards\ndescription: Verify field notes.\n---\nUse QA_PROFILE_NAMED_SKILL.\n"),
    ".github/agent.md": (
        "---\nname: agent\ndescription: Explain the inbox.\ntools: []\n---\nUse QA_PROFILE_INBOX.\n"),
}
for relative, content in native_sources.items():
    target = root / "workspace" / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8"))
metrics = {"requests":0,"anonymous":0,"authenticated":0,"secondary_probes":0,"secondary_runs":0,"searches":0}
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def respond(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/search":
            query = parse_qs(url.query)
            if query.get("q") != ["Python pathlib docs"] or query.get("format") != ["json"] or self.headers.get("Authorization"):
                return self.respond(400, {"error":"unexpected fixture search request"})
            metrics["searches"] += 1
            return self.respond(200, {"results":[{"title":"Python pathlib documentation",
                "content":"Classes representing filesystem paths.", "url":"https://docs.python.org/3/library/pathlib.html"}]})
        if url.path == "/capabilities/v1/models":
            return self.respond(200, {"data":[{"id":"rich", "scope":"deployment", "context_length":32000,
                "max_output_tokens":16000, "supported_parameters":["max_tokens", "temperature"]}, {"id":"sparse"}]})
        if self.path.endswith("/models"):
            return self.respond(200, {"data":[{"id":"qa-model", "context_length":32768}, {"id":"qa-model-updated","max_model_len":32768}]})
        self.respond(200, {**metrics, "root":str(root)})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        metrics["requests"]+=1
        metrics["authenticated" if self.headers.get("Authorization") else "anonymous"]+=1
        if self.path.startswith("/bad"):
            return self.respond(401, {"error":"fixture authentication error"})
        if self.path.startswith("/capabilities/"):
            if body["model"] == "sparse" and "max_tokens" in body:
                return self.respond(400, {"error":{"message":"Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."}})
            allowance = body.get("max_completion_tokens", body.get("max_tokens"))
            if body["messages"][-1].get("content") == "Confirm the connection budget.":
                metrics["chat_allowance"] = allowance
            if body["model"] == "rich" and allowance and allowance > 8000:
                return self.respond(400, {"error":{"message":"max_tokens cannot exceed 8000."}})
            return self.respond(200, {"choices":[{"message":{"role":"assistant","content":"OK"},
                "finish_reason":"stop"}], "usage":{"prompt_tokens":8,"completion_tokens":2}})
        nemotron = self.path.startswith("/secondary/")
        if nemotron:
            if body["model"] != "nvidia/nemotron-3.5-super-vl-120b-a12b":
                return self.respond(404, {"error":"fixture model mismatch"})
            if not body.get("tools") and body.get("max_tokens", 0) <= 256:
                metrics["secondary_probes"] += 1
                if metrics["secondary_probes"] == 2:
                    return self.respond(503, {"error":"fixture temporary outage"})
                return self.respond(200, {"choices": [{"finish_reason":"length","message":{
                    "role":"assistant", "content": None, "reasoning":"The readiness prompt is still in progress.",
                }}], "usage": {"prompt_tokens": 18, "completion_tokens": body["max_tokens"]}})
            if body.get("tools"):
                metrics["secondary_runs"] += 1
        messages=body["messages"]
        if messages[-1] == {"role": "user", "content": "Check the native instructions for this conversation."}:
            instructions = "\n".join(m["content"] for m in messages if m["role"] == "system")
            markers = sorted(re.findall(r"\bQA_PROFILE_[A-Z_]+\b", instructions))
            reply = {"role": "assistant", "content": " ".join(markers) or "No native instructions."}
            return self.respond(200, {"choices": [{"message": reply, "finish_reason": "stop"}]})
        if not body.get("tools"):
            reply={"role":"assistant","content":"OK"}
        else:
            last=messages[-1]
            last_user=max(i for i,m in enumerate(messages) if m["role"]=="user")
            tool_messages=[m for m in messages[last_user+1:] if m["role"]=="tool"]
            if nemotron:
                if any("reasoning_content" in m for m in messages[:last_user]):
                    return self.respond(400, {"error": "historical reasoning should not be replayed"})
                if last["role"] == "tool" and not (
                    messages[-2].get("reasoning_content") and
                    last.get("tool_call_id") == messages[-2]["tool_calls"][0]["id"]
                ):
                    return self.respond(400, {"error": "expected reasoning and matching tool call id"})
            prompt = messages[last_user]["content"]
            if isinstance(prompt, str) and "Ask a planner to confirm the export scope." in prompt:
                if tool_messages:
                    receipt = json.loads(tool_messages[-1]["content"])
                    if not receipt["ok"] or receipt["result"].get("result") != "The team will export the filtered rows.":
                        return self.respond(400, {"error": "Expected the planner's completed assignment."})
                    reply = {"role": "assistant", "content": "The planner confirmed that only filtered rows will be exported."}
                else:
                    reply = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": uuid.uuid4().hex, "type": "function", "function": {"name": "delegate_task",
                        "arguments": json.dumps({"role_id": "planner", "prompt": "Confirm the export scope for the team smoke check."})}}]}
                return self.respond(200, {"choices": [{"message": reply, "finish_reason": "tool_calls" if "tool_calls" in reply else "stop"}]})
            if prompt == "Create a team to review the field guide.":
                reply = {"role": "assistant", "content": "The team is ready."}
                if not tool_messages:
                    reply.update(content=None, tool_calls=[{"id": uuid.uuid4().hex, "type": "function", "function": {
                        "name": "assemble_team", "arguments": json.dumps({"name": "Field guide", "role_ids": ["reviewer"]})}}])
                return self.respond(200, {"choices": [{"message": reply, "finish_reason": "tool_calls" if not tool_messages else "stop"}]})
            if isinstance(prompt, str) and "Confirm the export scope for the team smoke check." in prompt:
                if "User reply: Filtered rows" in prompt:
                    reply = {"role": "assistant", "content": "The team will export the filtered rows."}
                else:
                    arguments = {"question": "Which rows should the CSV include?", "options": ["Filtered rows", "All rows"],
                                 "follow_up_suggestions": ["What happens to column order?"]}
                    reply = {"role": "assistant", "content": "The export will preserve column order.", "tool_calls": [{
                        "id": uuid.uuid4().hex, "type": "function",
                        "function": {"name": "ask_user", "arguments": json.dumps(arguments)}}]}
                return self.respond(200, {"choices": [{"message": reply, "finish_reason": "tool_calls" if "tool_calls" in reply else "stop"}]})
            if isinstance(prompt, list):
                # A text-only response to the vision probe must never pass.
                return self.respond(200, {"choices":[{"finish_reason":"stop","message":{
                    "role":"assistant", "content":"I could not read the image."}}]})
            if "Search for the Python pathlib docs" in prompt:
                if last["role"] == "tool":
                    result = json.loads(last["content"])["result"]["results"][0]
                    reply = {"role":"assistant","content":f"See [{result['title']}]({result['url']})."}
                else:
                    reply = {"role":"assistant","content":None,"tool_calls":[{"id":uuid.uuid4().hex,"type":"function",
                        "function":{"name":"web_search","arguments":json.dumps({"query":"Python pathlib docs"})}}]}
                reply["reasoning_content"] = "I will use the source returned by the search tool."
                return self.respond(200, {"choices":[{"message":reply,"finish_reason":"tool_calls" if "tool_calls" in reply else "stop"}]})
            script = "qa_full_access.py" if "with Full access" in prompt else "qa_result.py"
            if last["role"]!="tool":
                name,args="write_file",{"path":script,"content":"print(6 * 7)\n"}
            elif len(tool_messages)==1:
                name,args="run_python_script",{"path":script}
            else:
                name=None
            if name:
                reply={"role":"assistant","content":None,"tool_calls":[{"id":uuid.uuid4().hex,"type":"function",
                    "function":{"name":name,"arguments":json.dumps(args)}}]}
            else:
                reply={"role":"assistant","content":f"## Result\n\nCreated and ran **{script}**. The actual output is **42**.\n\n- The script calculates 6 × 7.\n- Execution completed successfully.\n\n```python\nprint(6 * 7)\n```\n\n| Check | Result |\n| --- | --- |\n| Exit code | 0 |\n\n<img src=x onerror=window.unsafe=true>\n[Unsafe](javascript:alert(1))"}
        reply["reasoning" if nemotron else "reasoning_content"]="I will use the registered tools to verify the result."
        time.sleep(1.5 if body.get("tools") else 0.15)
        self.respond(200, {"choices":[{"message":reply,"finish_reason":"stop"}],
            "usage":{"prompt_tokens":2048,"completion_tokens":128,"total_tokens":2176}})

if __name__=="__main__":
    for key in ("AGENT_HARNESS_MODEL_PROVIDER","LLM_ENDPOINT","LLM_MODEL","LLM_API_KEY"):
        os.environ.pop(key,None)
    with socket.socket() as sock, ThreadingHTTPServer(("127.0.0.1", 0 if automatic else 18768), Handler) as model:
        sock.bind(("127.0.0.1", 0 if automatic else 18767))
        sock.listen()
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        model_origin = f"http://127.0.0.1:{model.server_port}"
        os.environ["BAT_SEARXNG_URL"] = model_origin + "/search"
        app = create_app(root)

        @app.get("/_test/workbench-fixture")
        def fixture_info():
            return {"origin": origin, "modelOrigin": model_origin, "root": str(root)}

        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        if automatic:
            def stop_on_eof():
                sys.stdin.buffer.read()
                server.should_exit = True
            threading.Thread(target=stop_on_eof, daemon=True).start()
        threading.Thread(target=model.serve_forever, daemon=True).start()
        print(origin if automatic else "QA_ROOT=" + str(root), flush=True)
        try:
            server.run(sockets=[sock])
        finally:
            model.shutdown()
