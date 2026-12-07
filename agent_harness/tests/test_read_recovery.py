import json
import time

import pytest

from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowsers
from agent_harness.runtime.change_receipts import unconfirmed_file_claim
from agent_harness.runtime.read_recovery import ReadRecovery
from agent_harness.source_control import SourceControl
from agent_harness.store import Store
from agent_harness.tests.test_workbench import client_for


def test_issue_and_browser_export_use_observed_results():
    url = "https://github.example/teams/workbench/issues/42"
    issue = ReadRecovery.for_request(f"Read this GitHub issue {url}", {"read_github_issue", "computer_observe"}, url)
    issue.record("read_github_issue", {"ok": False, "error": {"code": "issue_read_failed", "message": "Sign-in is required."}})
    assert "browser_use_observe" in issue.followup()
    issue.record("computer_observe", {"ok": True, "result": {"url": url, "title": "Check totals", "text": "Use the subtotal."}})
    assert issue.confirmed

    export = ReadRecovery.for_request("Run the QueryBench query and export the results to result.csv.",
                                      {"computer_observe", "computer_wait", "computer_download"}, "http://localhost:8901",
                                      app_urls={"querybench": "http://localhost:8901"})
    export.record("computer_observe", {"ok": True, "result": {"url": "http://localhost:8901", "title": "Previous results"}})
    assert not export.confirmed
    export.record("computer_download", {"ok": True, "result": {"path": "old.csv", "size": 73}})
    changed = {"ok": True, "result": {"url": "http://localhost:8901", "changed": True}}
    export.record("computer_wait", changed, {"observation": 1})
    assert not export.fresh
    export.record("computer_act", {"ok": True}, {"observation": 1, "action": "click"})
    export.record("computer_wait", changed, {"observation": 1})
    assert not export.confirmed
    export.record("computer_download", {"ok": True, "result": {"path": "other.csv", "size": 73}})
    assert not export.confirmed
    export.record("computer_download", {"ok": True, "result": {"path": "result.csv", "size": 73}})
    assert export.confirmed
    assert ReadRecovery.for_request("Translate this into English.", {"web_search", "computer_observe"}) is None
    assert ReadRecovery.for_request("Find issue #42 in notes.md.", {"read_github_issue"}) is None
    assert ReadRecovery.for_request("What is causing the issue in this Python script?", {"read_github_issue"}) is None
    assert ReadRecovery.for_request("What is issue #9 and how does it relate to issue #10?", {"read_github_issue"}) is None
    numbered = ReadRecovery.for_request("What is #9?", {"read_github_issue"})
    assert numbered.reference == "#9"
    assert not numbered.matches_issue("https://github.com/other/project/issues/9")
    redirected = ReadRecovery.for_request("Run the known query in QueryBench.", {"computer_open", "computer_observe"},
                                          "http://localhost:8902", app_urls={"querybench": "http://localhost:8901"})
    assert redirected.routes == ("computer_open",)
    assert not redirected.matches_browser("http://localhost:8902")
    page = ReadRecovery.for_request("Read the Jira item https://jira.example/browse/ABC-12.", {"computer_observe"})
    page.record("computer_observe", {"ok": True, "result": {"url": "https://jira.example/browse/ABC-13", "title": "Other"}})
    assert not page.confirmed


def test_verified_browser_download_confirms_the_workspace_file(settings):
    store = Store(settings.state_dir / "runs.sqlite3")
    session = store.create_session()
    run = store.create_run(session["id"], "demo")
    prompt = "Export the QueryBench results to result.csv."
    reply = "Saved result.csv."
    assert unconfirmed_file_claim(prompt, reply, store, run) == ["result.csv"]
    store.event(run, "tool_result", {"name": "computer_download", "ok": True,
                                     "result": {"path": "result.csv", "size": 73}})
    assert unconfirmed_file_claim(prompt, reply, store, run) == []


@pytest.mark.parametrize("mode", ("native", "json"))
def test_issue_question_recovers_and_returns_the_observed_source(settings, monkeypatch, mode):
    directory = settings.root / "config"
    directory.mkdir()
    (directory / "model.yaml").write_text(f"provider: fake\nmodel: scripted\ntool_mode: {mode}\n", encoding="utf-8")
    (directory / "execution.yaml").write_text("approval_mode: trusted\n", encoding="utf-8")
    url = "https://github.com/example/workbench/issues/9"
    requirement = "Keep the column order on export."

    async def read_issue(self, reference):
        assert reference == url
        if mode == "json":
            raise HarnessError("issue_read_failed", "Issues API returned an error.", "source_control")
        return {"number": 9, "url": url, "title": "Export order", "body": requirement, "comments": []}

    monkeypatch.setattr(SourceControl, "issue", read_issue)

    class Page:
        local = False

        def status(self):
            return {"url": self.url, "state": "agent", "read_only": True}

        async def observe(self):
            return {**self.status(), "title": "Export order", "text": requirement}

        async def wait(self, **kwargs):
            raise AssertionError("The issue read only needs one observation.")

        async def close(self):
            pass

    async def open_page(self, session_id, workspace, reference, *, for_agent, stop_revision):
        assert mode == "json" and reference == url and for_agent
        session = Page()
        session.session_id, session.workspace, session.url = session_id, workspace, reference
        self.active = session
        return session.status()

    monkeypatch.setattr(OperationalBrowsers, "open", open_page)

    class ScriptedModel:
        def __init__(self, config):
            assert config.tool_mode == mode

        async def complete(self, messages, schemas, emit, tools=True):
            names = {schema["function"]["name"] for schema in schemas}
            assert {"read_github_issue", "browser_use_open"} <= names
            assert url in messages[0]["content"]
            observed = requirement in messages[-1]["content"]
            if mode == "json" and observed:
                assert "browser_use_observe" in names
                assert '"name": "browser_use_observe"' in messages[0]["content"]
            content = requirement if observed else "I cannot read external websites."
            if mode == "json":
                content = json.dumps({"action": "final", "content": content})
            return {"role": "assistant", "content": content}

    with client_for(settings.root, ScriptedModel) as client:
        session = client.post("/api/sessions", json={"title": "Issue question"}).json()["id"]
        reply = client.post(f"/api/sessions/{session}/runs", json={
            "prompt": "What is this issue?", "issue_reference": url,
        })
        assert reply.is_success, reply.text
        path = "/api/runs/" + reply.json()["run_id"]
        approvals = set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            run = client.get(path).json()
            for event in run["events"]:
                if event["type"] == "approval_required" and event["data"]["approval_id"] not in approvals:
                    approval = event["data"]["approval_id"]
                    response = client.post(path + "/approval", json={"approval_id": approval, "approved": True})
                    assert response.is_success, response.text
                    approvals.add(approval)
            if run["status"] not in {"running", "awaiting_approval"}:
                break
            time.sleep(0.02)
        assert run["status"] == "completed", run
        events = run["events"]
        actual = [event["data"]["name"] for event in events if event["type"] == "tool_result"]
        expected = ["read_github_issue"] if mode == "native" else ["read_github_issue", "computer_open", "computer_observe"]
        assert actual == expected, [event["data"] for event in events if event["type"] == "tool_result"]
        assert any(event["data"]["confirmed"] for event in events if event["type"] == "read_evidence")
        last = [event["data"]["content"] for event in events if event["type"] == "assistant"][-1]
        assert requirement in last and url in last
