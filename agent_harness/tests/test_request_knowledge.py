import asyncio
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from agent_harness.errors import HarnessError
from agent_harness import request_knowledge
from agent_harness.request_knowledge import RequestKnowledge
from agent_harness.request_routes import render_checklist
from agent_harness.request_tools import register_request_tools
from agent_harness.runtime.files import FileTools
from agent_harness.store import Store
from agent_harness.tests.test_slash_workflows import demo, wait_for_run
from agent_harness.tests.test_workbench import client_for


def extract_lines(workspace, path):
    data = (workspace / path).read_bytes()
    return {"path": path, "sha256": hashlib.sha256(data).hexdigest(), "format": "txt", "warnings": [],
            "items": [{"location": f"line {n}", "text": line}
                      for n, line in enumerate(data.decode().splitlines(), 1)]}


@pytest.fixture
def knowledge(settings):
    store = Store(settings.state_dir / "runs.sqlite3")
    (settings.workspace / "guide.txt").write_text("Owner must be named.\nShow approval <proof>.", encoding="utf-8")
    return RequestKnowledge(settings, store, extractor=extract_lines)


@pytest.fixture
def citation(knowledge):
    doc = knowledge.learn_document("guide.txt")
    return {"path": doc["path"], "sha256": doc["sha256"], "location": "line 1", "quote": "Owner must be named."}


def draft(knowledge, ref, response="Owner is the Service Desk.", *, author_session="writer"):
    return knowledge.save_request_checklist("Access <ticket>", "Request for A & B",
        [{"id": "owner", "criterion": "Identify the owner", "response": response, "evidence": [ref]}],
        author_session=author_session)


def finding(ref, status="pass"):
    return {"item_id": "owner", "status": status, "note": "Reviewed <criterion> & response.", "evidence": [ref]}


def test_catalog_survives_chat_deletion_and_restart_and_isolates_workspaces(knowledge, settings, citation):
    chat = knowledge.store.create_session("Initiating chat")
    saved = draft(knowledge, citation, author_session=chat["id"])
    knowledge.store.delete_session(chat["id"])
    restarted = RequestKnowledge(settings, Store(knowledge.store.path), extractor=extract_lines)
    assert restarted.search_knowledge("OWNER")["matches"][0] == {"path": "guide.txt", "sha256": citation["sha256"],
        "location": "line 1", "text": "Owner must be named."}
    assert restarted.list_request_checklists()["checklists"][0]["id"] == saved["id"]
    other = settings.root / "another-workspace"
    other.mkdir()
    (other / "guide.txt").write_text("Unrelated", encoding="utf-8")
    settings.execution.workspace_root = str(other)
    assert restarted.list_knowledge()["documents"] == []
    assert restarted.list_request_checklists()["checklists"] == []
    with pytest.raises(HarnessError, match="checklist"):
        restarted.get_request_checklist(saved["id"])


def test_stale_sources_are_withheld_and_refresh_replaces_passages(knowledge, settings, citation):
    path = settings.workspace / "guide.txt"
    stat = path.stat()
    path.write_bytes(path.read_bytes().replace(b"Owner", b"Group"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert knowledge.list_knowledge()["documents"][0]["status"] == "changed"
    assert knowledge.search_knowledge("Owner")["matches"] == []
    doc = knowledge.learn_document("guide.txt")
    assert doc["sha256"] != citation["sha256"] and doc["status"] == "current"
    assert not knowledge.search_knowledge("Owner")["matches"]
    assert knowledge.search_knowledge("Group")["matches"][0]["location"] == "line 1"
    path.unlink()
    assert not knowledge.search_knowledge(path="guide.txt")["matches"]
    assert knowledge.list_knowledge()["documents"][0]["status"] == "missing"


def test_retired_policy_versions_leave_search_and_keep_their_citation(knowledge, settings, citation):
    record = draft(knowledge, citation)
    knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="auditor")
    prior = settings.workspace / "guide.txt"
    current = prior.rename(settings.workspace / "ownership-reference.txt")
    current.write_text("Record the current service owner.", encoding="utf-8")
    retired = knowledge.retire_document("guide.txt", citation["sha256"])
    assert retired["status"] == "retired" and knowledge.retire_document("guide.txt", citation["sha256"]) == retired
    with pytest.raises(HarnessError, match="current learned policy"):
        knowledge.choose_trial_policy("other-trial", "guide.txt")
    knowledge.learn_document(current.name)
    [match] = knowledge.search_knowledge("owner")["matches"]
    assert match["path"] == current.name

    prior.write_text("A different rule is recorded here.", encoding="utf-8")
    latest = knowledge.learn_document(prior.name)
    assert latest["status"] == "current" and latest["sha256"] != citation["sha256"]
    with pytest.raises(HarnessError, match="changed"):
        knowledge.retire_document(prior.name, citation["sha256"])
    history = knowledge.get_request_checklist(record["id"])
    [evidence] = history["items"][0]["evidence"]
    assert evidence == {**citation, "source_status": "retired"}
    assert history["audit"]["status"] == "needs_review"
    assert "Owner must be named." in render_checklist(history)
    with pytest.raises(HarnessError, match="current learned source"):
        draft(knowledge, citation, author_session="new-writer")


def test_foreign_locations_digests_and_invented_quotes_cannot_back_a_pass(knowledge, citation):
    record = draft(knowledge, citation)
    for broken in ({**citation, "location": "line 19"}, {**citation, "quote": "invented"},
                   {**citation, "sha256": "0" * 64}, {**citation, "path": "other.txt"}):
        with pytest.raises(HarnessError):
            knowledge.audit_request_checklist(record["id"], 1, [finding(broken)], reviewer_session="auditor")
    for findings in ([], [finding(citation), finding(citation)], [{**finding(citation), "item_id": "invented"}],
                     [{**finding(citation), "evidence": []}]):
        with pytest.raises(HarnessError):
            knowledge.audit_request_checklist(record["id"], 1, findings, reviewer_session="auditor")
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="writer")
    assert knowledge.get_request_checklist(record["id"])["audit"] is None


def test_independent_audit_covers_omissions_and_blocks_empty_answers(knowledge, citation):
    record = draft(knowledge, citation, response="")
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="auditor")
    omission = {"item_id": "approval", "criterion": "Attach approval", "note": "Missing from this draft.",
                "evidence": [{k: v for k, v in {**citation, "location": "line 2"}.items() if k != "quote"}]}
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation, "missing")],
            omissions=[{**omission, "evidence": []}], reviewer_session="auditor")
    reviewed = knowledge.audit_request_checklist(record["id"], 1, [finding(citation, "needs_review")],
        omissions=[omission], reviewer_session="auditor")
    assert reviewed["audit"]["status"] == "missing"
    assert reviewed["audit"]["omissions"][0]["status"] == "missing"
    assert reviewed["audit"]["omissions"][0]["evidence"][0]["quote"] == "Show approval <proof>."
    html = render_checklist(reviewed)
    assert "Attach approval" in html and "Show approval &lt;proof&gt;." in html


def test_audit_stales_with_evidence_and_download_escapes_content(knowledge, settings, citation):
    record = draft(knowledge, citation)
    reviewed = knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="auditor")
    assert reviewed["audit"]["status"] == "pass" and reviewed["audit"]["revision"] == 1
    html = render_checklist(reviewed)
    for value in ("Access &lt;ticket&gt;", "Request for A &amp; B", "Identify the owner", "Owner is the Service Desk.",
                  "guide.txt", "line 1", citation["sha256"], "Owner must be named.", "Reviewed &lt;criterion&gt;"):
        assert value in html
    assert "<script" not in html.lower() and "<ticket>" not in html
    (settings.workspace / "guide.txt").unlink()
    current = knowledge.get_request_checklist(record["id"])
    assert current["audit"]["status"] == "needs_review"
    check = current["audit"]["findings"][0]
    assert check["recorded_status"] == "pass" and check["status"] == "needs_review"
    assert check["evidence"][0]["source_status"] == "missing" and not check["evidence"][0].get("quote")
    assert knowledge.list_request_checklists()["checklists"][0]["audit_status"] == "needs_review"
    html = render_checklist(current)
    assert "Needs review" in html and "Owner must be named." not in html


def test_revisions_prevent_lost_updates_and_reopen_the_audit(knowledge, citation):
    record = draft(knowledge, citation)
    reviewed = knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="auditor")
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation, "missing")], reviewer_session="peer")
    reviewed = knowledge.audit_request_checklist(record["id"], 1, [finding(citation, "missing")],
        expected_audit_version=reviewed["audit"]["version"], reviewer_session="peer")
    assert reviewed["audit"]["version"] == 2 and reviewed["audit"]["status"] == "missing"

    def edit(title):
        try:
            return knowledge.save_request_checklist(title, record["request"], record["items"], record["id"], 1,
                author_session="writer")["revision"]
        except HarnessError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(edit, ("First revision", "Second revision"))) == {2, "file_conflict"}
    assert knowledge.get_request_checklist(record["id"])["audit"] is None
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="peer")


def test_audit_handoff_returns_the_saved_revision_and_stale_attempt_to_the_writer(settings):
    opened, resume = Event(), Event()

    class Auditor:
        def __init__(self, _):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            self.step += 1
            if self.step == 1:
                name, args = "get_request_checklist", {"checklist_id": saved["id"]}
            elif self.step == 2:
                record = json.loads(messages[-1]["content"])["result"]
                assert record["revision"] == 1
                if "Check the pending handover" in messages[1]["content"]:
                    opened.set()
                    assert await asyncio.to_thread(resume.wait, 5)
                name, args = "audit_request_checklist", {"checklist_id": record["id"], "expected_revision": 1,
                                                        "findings": [finding(ref)]}
            else:
                return {"role": "assistant", "content": "The checklist passes."}
            return {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": str(self.step),
                    "function": {"name": name, "arguments": json.dumps(args)}}]}

    with client_for(settings.root, Auditor) as client:
        demo(client)
        service = client.app.state.manager.request_knowledge
        (settings.workspace / "guide.txt").write_text("Owner must be named.", encoding="utf-8")
        guide = service.learn_document("guide.txt")
        [passage] = service.search_knowledge("Owner")["matches"]
        ref = {**{key: passage[key] for key in ("path", "location", "sha256")}, "quote": passage["text"]}
        origin = client.post("/api/sessions", json={"role_id": "general"}).json()["id"]
        saved = draft(service, ref, author_session=origin)
        route = f'/api/request-checklists/{saved["id"]}/audit-handoffs'

        def start(question):
            started = client.post(route, json={"origin_session_id": origin, "revision": 1, "question": question})
            assert started.is_success, started.text
            assert started.json()["session_id"] != origin
            return started.json()["run_id"]

        completed = start("Check the owner requirement.")
        wait_for_run(client, completed)
        superseded = start("Check the pending handover.")
        try:
            assert opened.wait(5)
            service.save_request_checklist("Revised request", saved["request"], saved["items"], saved["id"], 1,
                                           author_session=origin)
        finally:
            resume.set()
        stale_run = wait_for_run(client, superseded)
        assert any("This audit result was not recorded." in event["data"].get("content", "")
                   for event in stale_run["events"] if event["type"] == "assistant")
        results = client.get(route, params={"origin_session_id": origin, "revision": 1}).json()["audits"]
        assert {item["run_id"]: item["status"] for item in results} == {completed: "pass", superseded: "superseded"}
        report = client.get(next(item["download_url"] for item in results if item["run_id"] == completed))
        assert report.is_success and "Draft revision 1" in report.text and guide["sha256"] in report.text
        assert "Check the owner requirement." in report.text and "Revised request" not in report.text
        assert service.get_request_checklist(saved["id"])["audit"] is None


def test_role_file_scope_applies_to_catalog_search_and_saved_evidence(knowledge, settings, citation):
    record = draft(knowledge, citation)
    files = FileTools(settings.workspace, settings.state_dir, access=lambda target, write: target.name != "guide.txt")
    with pytest.raises(HarnessError):
        knowledge.learn_document("guide.txt", file_tools=files)
    assert knowledge.list_knowledge(file_tools=files)["documents"] == []
    assert not knowledge.search_knowledge("Owner", file_tools=files)["matches"]
    view = knowledge.get_request_checklist(record["id"], file_tools=files)
    assert "guide.txt" not in str(view) and "Owner must be named." not in str(view)
    with pytest.raises(HarnessError):
        knowledge.audit_request_checklist(record["id"], 1, [finding(citation)], reviewer_session="peer", file_tools=files)


def test_tool_registration_binds_real_author_and_reviewer(knowledge, citation):
    def bindings(role, session):
        bound = {}
        def add(name, desc, properties, required, fn, kind="read"):
            bound[name] = fn
        register_request_tools(add, knowledge, role_id=role, session_id=session, can_save=role == "request-writer")
        return bound

    writer = bindings("request-writer", "writer-session")
    reviewer = bindings("request-auditor", "review-session")
    assert "audit_request_checklist" not in writer and "save_request_checklist" not in reviewer
    saved = asyncio.run(writer["save_request_checklist"](title="Ticket", request="Grant access", items=[{
        "id": "owner", "criterion": "Identify owner", "response": "Owner is A", "evidence": [citation]}]))
    result = asyncio.run(reviewer["audit_request_checklist"](checklist_id=saved["id"], expected_revision=1,
        findings=[finding(citation)]))
    assert result["author_session"] == "writer-session" and result["audit"]["reviewer_session"] == "review-session"


def test_concurrently_refreshed_passage_cannot_be_quoted_as_an_old_digest(knowledge, settings, citation, monkeypatch):
    check = request_knowledge._Sources.citation_status
    refresh = True

    def reindex_after_digest_check(sources, db, ref):
        nonlocal refresh
        status = check(sources, db, ref)
        if refresh:
            refresh = False
            (settings.workspace / "guide.txt").write_text("New source text.", encoding="utf-8")
            knowledge.learn_document("guide.txt")
        return status

    monkeypatch.setattr(request_knowledge._Sources, "citation_status", reindex_after_digest_check)
    with pytest.raises(HarnessError):
        draft(knowledge, {k: v for k, v in citation.items() if k != "quote"})
    assert knowledge.list_request_checklists()["checklists"] == []


def test_extraction_warnings_follow_the_sources_into_search_and_the_download(knowledge):
    def partial_reader(root, path):
        return {**extract_lines(root, path), "warnings": ["Page 2 <scan> requires OCR."]}

    knowledge.extractor = partial_reader
    doc = knowledge.learn_document("guide.txt")
    ref = {"path": doc["path"], "location": "line 1", "sha256": doc["sha256"]}
    assert knowledge.search_knowledge("Owner")["warnings"] == [{"path": "guide.txt", "warnings": doc["warnings"]}]
    saved = draft(knowledge, ref)
    assert saved["source_warnings"] == [{"path": "guide.txt", "warnings": doc["warnings"]}]
    assert "Page 2 &lt;scan&gt; requires OCR." in render_checklist(saved)


def test_search_never_pairs_a_refreshed_passage_with_the_previous_hash(knowledge, settings, citation, monkeypatch):
    check = request_knowledge._Sources.status
    refresh = True
    new = "Changed after searching started."

    def concurrent_refresh(sources, path, sha256, size):
        nonlocal refresh
        status = check(sources, path, sha256, size)
        if refresh:
            refresh = False
            (settings.workspace / path).write_text(new, encoding="utf-8")
            knowledge.learn_document(path)
        return status

    monkeypatch.setattr(request_knowledge._Sources, "status", concurrent_refresh)
    matches = knowledge.search_knowledge()["matches"]
    assert all(m["text"] != new or m["sha256"] != citation["sha256"] for m in matches)


def test_routes_bind_the_displayed_workspace_and_block_switches_during_learning(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from agent_harness.server import create_app

    original = settings.workspace
    other = settings.root / "another-workspace"
    other.mkdir()
    (original / "guide.txt").write_text("Original rule", encoding="utf-8")
    (other / "guide.txt").write_text("Different rule", encoding="utf-8")
    app = create_app(settings.root)
    service = app.state.manager.request_knowledge
    entered, release = Event(), Event()
    extract = service.extractor

    def pause_read(workspace, path):
        entered.set()
        assert release.wait(10)
        return extract(workspace, path)

    monkeypatch.setattr(service, "extractor", pause_read)
    old_tab = {"workspace": str(original)}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["x-harness-token"] = app.state.token
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(client.post, "/api/knowledge/documents", json={"path": "guide.txt"}, params=old_tab)
            try:
                assert entered.wait(10)
                switch = client.post("/api/workspace/open", json={"path": str(other)})
                assert switch.status_code == 409
            finally:
                release.set()
            assert pending.result(timeout=10).status_code == 200
        assert client.post("/api/workspace/open", json={"path": str(other)}).status_code == 200
        for route in ("/api/knowledge/documents", "/api/knowledge/search", "/api/knowledge/preview",
                      "/api/request-checklists", "/api/request-checklists/earlier", "/api/request-checklists/earlier/download"):
            res = client.get(route, params={**old_tab, "path": "guide.txt"})
            assert res.status_code == 409, (route, res.text)
        stale = client.post("/api/knowledge/documents", json={"path": "guide.txt"}, params=old_tab)
        assert stale.status_code == 409
        fresh_tab = {"workspace": str(other)}
        assert client.get("/api/knowledge/documents", params=fresh_tab).json()["documents"] == []
        assert client.post("/api/knowledge/documents", params=fresh_tab, json={"path": "guide.txt"}).status_code == 200
        assert client.get("/api/knowledge/search", params=fresh_tab).json()["matches"][0]["text"] == "Different rule"
