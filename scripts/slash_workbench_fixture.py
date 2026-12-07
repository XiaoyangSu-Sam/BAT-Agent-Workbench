"""A disposable Agentlab server and scripted HTTP model for the slash-command browser check."""
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import threading

import uvicorn

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from agent_harness.server import create_app
from request_checklist_fixture import POLICY, request_reply


def main(root):
    shutil.copytree(REPO / "skills", root / "skills")
    notes = root / "skills/brief-notes"
    notes.mkdir()
    (notes / "SKILL.md").write_text(
        "---\nname: Brief notes\ndescription: Summarize a project update.\n---\n"
        "Keep the checklist tag BRIEF_CHECKLIST_73.\n", encoding="utf-8")
    local = root / "workspace/.agents/skills/project-brief"
    local.mkdir(parents=True)
    (local / "SKILL.md").write_text("# Project brief\n\nCheck the project glossary.\n", encoding="utf-8")
    for workspace, skill in [("workspace", "brief-notes, project-brief"), ("other", "local-coding")]:
        agents = root / workspace / ".claude/agents"
        agents.mkdir(parents=True)
        (agents / "brief-reader.md").write_text(
            f"---\nname: brief-reader\ndescription: Read a brief.\ntools: [Read, Skill]\nskills: [{skill}]\n"
            "---\nSummarize the source notes.\n", encoding="utf-8")
        (agents / "inventory-helper.md").write_text(
            "---\nname: inventory-helper\ndescription: Draft inventory access requests.\ntools: []\n"
            "x-bat-request-grants: [checklist-draft]\n---\nUse the learned policy.\n", encoding="utf-8")
        (root / workspace / "notes.txt").write_text("Project notes.\n", encoding="utf-8")
        (root / workspace / "access-policy.csv").write_text(POLICY, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        os.environ.pop("AGENT_HARNESS_MODEL_PROVIDER", None)
        os.environ.pop("LLM_API_KEY", None)
        os.environ["LLM_ENDPOINT"] = f"http://127.0.0.1:{port}/v1"
        os.environ["LLM_MODEL"] = "fixture"
        (root / "config").mkdir()
        (root / "config/environment.yaml").write_text(
            f"default_model: default\nmodels:\n  text-only:\n    endpoint: http://127.0.0.1:{port}/v1\n"
            "    model: fixture-chat\n    tool_mode: disabled\n", encoding="utf-8")
        app = create_app(root)

        @app.post("/v1/chat/completions")
        async def model(body: dict):
            messages = body["messages"]
            latest = next(m["content"] for m in reversed(messages) if m["role"] == "user")
            instructions = "\n".join(m["content"] for m in messages if m["role"] == "system")
            reply = {"role": "assistant", "content": "Fixture reply."}
            if latest.startswith(("/draft-request", "/audit-request")):
                reply = request_reply(messages, latest)
            elif "Read the selected project notes." in latest:
                if latest.startswith("Original task:"):
                    if messages[-1]["role"] == "tool":
                        reply["content"] = json.loads(messages[-1]["content"])["result"]["content"]
                elif messages[-1]["role"] == "user":
                    reply = {"role": "assistant", "content": None, "tool_calls": [{"id": "missing-notes", "type": "function",
                             "function": {"name": "read_file", "arguments": json.dumps({"path": "missing.txt"})}}]}
            elif latest.startswith("/feedback ") and messages[-1]["role"] != "tool":
                args = {"category": "missing_capability", "title": "Handover reminder",
                        "expected": "Finishing the handover sends Riley a review reminder.",
                        "observed": "The colleague reported no reminder after finishing handover.",
                        "retry_prompt": "Remind Riley to review the completed handover."}
                reply = {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "feedback",
                         "function": {"name": "draft_product_feedback", "arguments": json.dumps(args)}}]}
            elif latest.startswith("/create agent Register violet-reader"):
                last = messages[-1]
                if last["role"] != "tool":
                    name = "preview_agent"
                    args = {"content": "---\nname: violet-reader\ndescription: Read notes.\ntools: [Read]\n---\nRead notes in order."}
                elif last["tool_call_id"] == "preview_agent":
                    name = "save_agent"
                    args = {"ticket": json.loads(last["content"])["result"]["ticket"]}
                else:
                    name = None
                    reply["content"] = "Registered violet-reader." if json.loads(last["content"])["ok"] else "Save declined."
                if name:
                    reply = {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": name,
                             "function": {"name": name, "arguments": json.dumps(args)}}]}
            elif "write release-notes-qa" in latest:
                if messages[-1]["role"] == "tool":
                    reply["content"] = "Skill saved." if json.loads(messages[-1]["content"])["ok"] else "Write declined."
                else:
                    args = {"skill_id": "release-notes-qa", "path": "SKILL.md",
                            "content": "# Release notes\n\nSummarize the changes.\n"}
                    reply = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "make_skill", "type": "function", "function": {
                            "name": "write_skill_file", "arguments": json.dumps(args)}}]}
            elif "check the brief tag" in latest:
                reply["content"] = "Brief tag present." if "BRIEF_CHECKLIST_73" in instructions else "Brief tag absent."
            return {"choices": [{"message": reply, "finish_reason": "tool_calls" if reply.get("tool_calls") else "stop"}]}

        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))

        def stop_on_eof():
            sys.stdin.buffer.read()
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        sock.listen()
        print(port, flush=True)
        server.run(sockets=[sock])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
