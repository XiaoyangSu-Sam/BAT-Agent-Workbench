"""Loopback Agentlab, a scripted model, and a disposable deployed target for goal acceptance."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import threading
import uuid

import uvicorn
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from agent_harness.server import create_app


DRIVER = '''import json
from pathlib import Path
import sys
from urllib.request import urlopen

stage, root, *args = sys.argv[1:]
root = Path(root)
source = root / "workspace" / "feature.txt"
expected = "The release is ready."
if stage == "verify":
    if not source.is_file() or source.read_text(encoding="utf-8").strip() != expected:
        print("Release text is missing or incorrect.")
        sys.exit(1)
    print("Acceptance check passed.")
elif stage == "deploy":
    artifact = {"revision": args[0], "feature": source.read_text(encoding="utf-8").strip()}
    (root / "deployed.json").write_text(json.dumps(artifact), encoding="utf-8")
    with (root / "release-count.txt").open("a", encoding="utf-8") as log:
        log.write("published\\n")
    print("Published disposable release.")
elif stage == "health":
    with urlopen(args[0], timeout=5) as response:
        live = json.load(response)
    if live["feature"] != expected:
        sys.exit(2)
    print("BAT_DEPLOYED_REVISION=" + live["revision"])
'''


def main(root, unattended):
    workspace = root / "workspace"
    workspace.mkdir()
    (root / "config").mkdir()
    (workspace / "release-brief.txt").write_text(
        "Acceptance requires the release text in feature.txt.\n" + ("Prior investigation. " * 1500), encoding="utf-8")
    driver = root / "operator_release.py"
    driver.write_bytes(DRIVER.encode())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        prefix = ["{python}", "-I", str(driver)]
        recipe = {"target": "Disposable release target", "verify": [*prefix, "verify", str(root)],
                  "deploy": [*prefix, "deploy", str(root), "{revision}"],
                  "health": [*prefix, "health", str(root), origin + "/fixture/live"]}
        if unattended:
            recipe.update(approval="preauthorized", driver_sha256=hashlib.sha256(driver.read_bytes()).hexdigest())
        (root / "config/delivery.yaml").write_text(yaml.safe_dump({"projects": {"workspace": recipe}}), encoding="utf-8")
        (root / "config/execution.yaml").write_text(yaml.safe_dump({"max_steps": 2, "max_context_chars": 41000,
            "approval_mode": "trusted", "goal_retry_delay": 0.05}), encoding="utf-8")
        os.environ.pop("LLM_API_KEY", None)
        os.environ.pop("AGENT_HARNESS_MODEL_PROVIDER", None)
        os.environ.update(LLM_ENDPOINT=origin + "/v1", LLM_MODEL="scripted-release")
        app = create_app(root)
        sequence = [
            ("read_file", {"path": "release-brief.txt"}),
            ("verify_goal_project", {}),
            ("write_file", {"path": "feature.txt", "content": "The release is ready."}),
            (None, "Implementation saved. Verification and deployment remain."),
            ("verify_goal_project", {}), ("deploy_goal_project", {}), ("check_goal_health", {}),
            ("update_goal", {"status": "complete", "reason": "The requested release text passed the acceptance check, was published, and was independently read from the live endpoint at the deployed revision."}),
        ]
        calls = []

        @app.get("/fixture/live")
        async def live():
            path = root / "deployed.json"
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"revision": None, "feature": None}

        @app.post("/v1/chat/completions")
        async def respond(body: dict):
            names = {s["function"]["name"] for s in body.get("tools", [])}
            messages = body["messages"]
            objective = messages[0].get("content", "")
            pause_probe = "pause-probe" in objective or any("pause-probe" in (m.get("content") or "") for m in messages if m["role"] == "user")
            reply = {"role": "assistant", "content": "Preserve the release objective, the acceptance check and the observed tool results."}
            if "update_goal" in names and pause_probe:
                await asyncio.sleep(.6)
                reply["content"] = "Reviewing the next acceptance check."
            elif "update_goal" in names and len(calls) < len(sequence):
                name, args = sequence[len(calls)]
                calls.append(name)
                if name is None:
                    reply["content"] = args
                else:
                    reply = {"role": "assistant", "content": None, "tool_calls": [{"id": uuid.uuid4().hex,
                        "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
            return {"choices": [{"message": reply, "finish_reason": "tool_calls" if "tool_calls" in reply else "stop"}]}

        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))

        def stop_on_eof():
            sys.stdin.buffer.read()
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        sock.listen()
        print(sock.getsockname()[1], flush=True)
        server.run(sockets=[sock])


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), "--unattended" in sys.argv[2:])
