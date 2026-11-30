"""The offline provider performs its file demo only after an explicit request."""
import json

import pytest

from agent_harness.tests.test_slash_workflows import complete, demo
from agent_harness.tests.test_workbench import client_for


@pytest.mark.parametrize("mode", ["native", "json", "disabled"])
def test_ordinary_requests_do_not_start_the_coding_demo(settings, mode):
    with client_for(settings.root) as client:
        demo(client, mode)
        session = client.post("/api/sessions", json={}).json()["id"]
        for prompt in ("Translate a greeting.", "/review Explain this change."):
            run = complete(client, session, prompt)
            assert not any(e["type"] == "tool_requested" for e in run["events"])
        assert not (settings.workspace / "demo_hello.py").exists()


@pytest.mark.parametrize("mode", ["native", "json"])
def test_explicit_demo_runs_only_with_the_required_capabilities(settings, mode):
    with client_for(settings.root) as client:
        demo(client, mode)
        restricted = client.post("/api/sessions", json={"role_id": "reviewer"}).json()["id"]
        run = complete(client, restricted, "demo")
        assert not any(e["type"] == "tool_requested" for e in run["events"])
        assert not (settings.workspace / "demo_hello.py").exists()
        general = client.post("/api/sessions", json={}).json()["id"]
        complete(client, general, "demo\n\n[Workspace context]\nCurrent file: draft.txt")
        assert json.loads((settings.workspace / "demo_result.json").read_text())["sum"] == 15
        followup = complete(client, general, "TOOL_RESULT Please translate this text.")
        assert not any(e["type"] == "tool_requested" for e in followup["events"])
