"""Exercise the shipped shell command against disposable BAT and HTTP model servers."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import httpx


ROOT = Path(__file__).resolve().parents[2]


def test_terminal_lists_selects_and_chats_in_the_workbench_session(tmp_path):
    scratch = tmp_path / "terminal"
    scratch.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in {"BAT_HARNESS_TOKEN", "AGENT_HARNESS_ROOT"}}
    env["PYTHONIOENCODING"] = "utf-8"
    with subprocess.Popen([sys.executable, "-u", str(ROOT / "scripts/slash_workbench_fixture.py"), str(scratch)],
                          cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as service:
        try:
            port = service.stdout.readline().strip()
            assert port.isdigit()
            origin = f"http://127.0.0.1:{port}"
            with httpx.Client(base_url=origin, trust_env=False) as http:
                for _ in range(120):
                    try:
                        page = http.get("/").raise_for_status().text
                        break
                    except httpx.ConnectError:
                        time.sleep(.05)
                token = re.search(r'name="harness-token" content="([^"]+)"', page)[1]
                http.headers["X-Harness-Token"] = token

                def call(*args, token_env=None, success=True):
                    result = subprocess.run([sys.executable, "-m", "agent_harness", "agent", "--port", port, *args],
                                            cwd=ROOT, env={**env, **(token_env or {})}, capture_output=True,
                                            text=True, encoding="utf-8", timeout=30)
                    assert (result.returncode == 0) == success, result.stderr
                    return result.stdout if success else result.stderr

                assert "brief-reader" in call("list")
                sid = http.post("/api/sessions", json={"role_id": "general"}).json()["id"]
                assert sid in call("sessions")
                assert "general" in call("status", "--session", sid)
                assert "brief-reader" in call("select", "brief-reader", "--session", sid)
                assert "Brief tag present." in call("chat", "--session", sid, "check the brief tag")
                selected = http.get("/api/sessions/" + sid).json()
                assert selected["role_id"] == "brief-reader"
                assert any(m["content"] == "check the brief tag" for m in selected["messages"])
                fresh = call("chat", "general", "check the brief tag")
                assert "Brief tag absent." in fresh and sid not in fresh
                assert "token" in call("list", success=False, token_env={"BAT_HARNESS_TOKEN": "invalid"}).lower()
        finally:
            service.stdin.close()
            service.wait(timeout=12)
