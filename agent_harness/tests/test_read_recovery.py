from agent_harness.runtime.change_receipts import unconfirmed_file_claim
from agent_harness.runtime.read_recovery import ReadRecovery
from agent_harness.store import Store


def test_issue_and_browser_export_use_observed_results():
    url = "https://github.example/teams/workbench/issues/42"
    issue = ReadRecovery.for_request(f"Read this GitHub issue {url}", {"read_github_issue", "computer_observe"}, url)
    issue.record("read_github_issue", {"ok": False, "error": {"code": "issue_read_failed", "message": "Sign-in is required."}})
    assert "computer_observe" in issue.followup()
    issue.record("computer_observe", {"ok": True, "result": {"url": url, "title": "Check totals"}})
    assert issue.confirmed

    export = ReadRecovery.for_request("Run the QueryBench query and export the results to result.csv.",
                                      {"computer_observe", "computer_wait", "computer_download"})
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
