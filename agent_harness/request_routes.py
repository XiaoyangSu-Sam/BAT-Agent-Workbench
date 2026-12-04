"""Local document catalog and downloadable, self-contained ticket checklists."""
import json
from contextlib import closing
from datetime import datetime, timezone
from functools import partial
from html import escape
from pathlib import Path
from typing import Annotated

from fastapi import Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .errors import HarnessError
from .request_audits import observed_audit, report_url
from .skill_import_routes import run_worker


_LABELS = {"pass": "Pass", "missing": "Missing", "needs_review": "Needs review", "unaudited": "Awaiting audit"}


def _date(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _evidence(refs):
    if not refs:
        return "<p>No source cited.</p>"
    lines = []
    for ref in refs:
        if ref.get("source_status") == "restricted":
            lines.append("<li>Source outside the current role’s file scope.</li>")
            continue
        lines.append("<li><strong>" + escape(ref["path"]) + "</strong> · " + escape(ref["location"]))
        if ref.get("source_status") == "retired":
            lines.append("<p>Source retired. The excerpt is from the cited version.</p>")
            if ref.get("quote"):
                lines.append("<blockquote>" + escape(ref["quote"]) + "</blockquote>")
        elif ref.get("source_status"):
            lines.append("<p>Source " + escape(ref["source_status"]) + ". Refresh this citation.</p>")
        elif ref.get("quote"):
            lines.append("<blockquote>" + escape(ref["quote"]) + "</blockquote>")
        lines.append("<small>SHA256 <code>" + escape(ref["sha256"]) + "</code></small></li>")
    return '<ul class="sources">' + "".join(lines) + "</ul>"


def render_checklist(record, handoff=None):
    audit = record.get("audit")
    outcome = audit["status"] if audit else "unaudited"
    checks = {row["item_id"]: row for row in audit["findings"]} if audit else {}
    now = datetime.now(timezone.utc).timestamp()
    sheet = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>"""
    css = """</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f6;color:#203137;font:16px/1.5 system-ui,sans-serif}
main{max-width:54rem;margin:2rem auto;padding:2.5rem;background:white;border:1px solid #d6dedd}
h1,h2,h3,h4,p,ul,blockquote{margin:0 0 .65rem}h1{font-size:2.1rem;line-height:1.2}h2{font-size:1.45rem}
h3{font-size:1.08rem}h4{font-size:.95rem}header,article{border-bottom:1px solid #d6dedd;padding-bottom:1rem}
section{margin-top:1.8rem}article{padding:1rem 0}article:last-child{border:0}
.meta,small{color:#475d63}.status{font-weight:700}.prose,blockquote{white-space:pre-wrap}
blockquote{padding-left:.8rem;border-left:3px solid #b4c9c8}.sources{padding-left:1.4rem}
li{margin-bottom:.7rem}code,main{overflow-wrap:anywhere}.sources small{font-size:.75rem}
@media(max-width:600px){main{margin:0;padding:1.2rem;border:0}}
@media print{body{background:white}main{max-width:none;margin:0;border:0;padding:0}h2,h3,h4{break-after:avoid}li{break-inside:avoid}}
</style></head><body><main>"""
    title = escape(record["title"])
    parts = [sheet, title, css, "<header><p>Request checklist</p><h1>", title, "</h1>",
             f'<p class="meta">Draft revision {record["revision"]} · Exported {_date(now)}</p>',
             '<p class="status">Audit status at export · ', _LABELS[outcome], "</p>"]
    if audit:
        parts.append(f'<p class="meta">Audit version {audit["version"]} · Reviewed {_date(audit["reviewed"])}</p>')
    if handoff:
        parts.extend(['<h2>Historical independent audit</h2><p class="prose">', escape(handoff["question"]), "</p>"])
        if handoff["guides"]:
            parts.append('<ul class="sources">')
            for path, sha256 in handoff["guides"].items():
                parts.extend(["<li>", escape(path), " · <code>", escape(sha256), "</code></li>"])
            parts.append("</ul>")
    parts.extend(["</header><section><h2>Ticket request</h2><p class='prose'>", escape(record["request"]),
                  "</p></section><section><h2>Checklist and audit</h2>"])
    for index, item in enumerate(record["items"], 1):
        check = checks.get(item["id"])
        parts.extend(["<article><h3>", f"{index}. ", escape(item["criterion"]), "</h3>",
                      '<p class="meta">Item ', escape(item["id"]), "</p><h4>Response</h4><p class='prose'>",
                      escape(item["response"]) or "Information needed.", "</p><h4>Draft evidence</h4>",
                      _evidence(item["evidence"]), '<p class="status">Audit · ',
                      _LABELS[check["status"] if check else "unaudited"], "</p>"])
        if check:
            if check.get("recorded_status"):
                parts.append("<p>The recorded pass requires rechecking because a cited source changed or is unavailable.</p>")
            parts.extend(["<p class='prose'>", escape(check["note"]), "</p><h4>Audit evidence</h4>",
                          _evidence(check["evidence"])])
        parts.append("</article>")
    parts.append("</section>")
    if audit and audit["omissions"]:
        parts.append("<section><h2>Required items missing from the draft</h2>")
        for omission in audit["omissions"]:
            parts.extend(["<article><h3>", escape(omission["criterion"]), "</h3><p class='meta'>Item ",
                          escape(omission["item_id"]), "</p><p class='status'>Audit · Missing</p><p class='prose'>",
                          escape(omission["note"]), "</p><h4>Audit evidence</h4>",
                          _evidence(omission["evidence"]), "</article>"])
        parts.append("</section>")
    if record["source_warnings"]:
        parts.append("<section><h2>Source reading notes</h2><ul>")
        for source in record["source_warnings"]:
            for note in source["warnings"]:
                parts.extend(["<li><strong>", escape(source["path"]), "</strong> · ", escape(note), "</li>"])
        parts.append("</ul></section>")
    parts.append("</main></body></html>")
    return "".join(parts)


class DocumentSelection(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class RetireDocument(DocumentSelection):
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class AuditHandoffInput(BaseModel):
    origin_session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    revision: int = Field(ge=1)
    question: str = Field(default="Which requirements are satisfied, missing or need review?", min_length=1, max_length=2000)
    model_id: str | None = Field(default=None, min_length=1, max_length=200)


WorkspaceQuery = Annotated[str | None, Query(min_length=1, max_length=4096)]


def register_request_routes(app, manager):
    service = manager.request_knowledge

    async def in_workspace(workspace, function, *args, **kwargs):
        selected = manager.settings.workspace
        async with manager.workspace_lock:
            if selected != manager.settings.workspace or (workspace is not None and Path(workspace) != selected):
                raise HarnessError("workspace_busy", "The selected workspace changed. Reload the workbench and reopen its request library.")
            return await run_worker(partial(function, *args, **kwargs))

    @app.get("/api/knowledge/documents")
    async def list_documents(workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.list_knowledge)

    @app.post("/api/knowledge/documents")
    async def learn_document(value: DocumentSelection, workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.learn_document, value.path)

    @app.post("/api/knowledge/documents/retire")
    async def retire_document(value: RetireDocument, workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.retire_document, value.path, value.expected_sha256)

    @app.get("/api/knowledge/search")
    async def search(query: str = Query("", max_length=500), path: str | None = Query(None, max_length=4096),
                     offset: int = Query(0, ge=0), workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.search_knowledge, query, path, offset)

    @app.get("/api/knowledge/preview")
    async def preview(path: str = Query(min_length=1, max_length=4096), start: int = Query(1, ge=1),
                      limit: int = Query(30, ge=1, le=60), workspace: WorkspaceQuery = None):
        from .runtime.documents import read_document
        return await in_workspace(workspace, read_document, manager.settings.workspace, path, start=start, limit=limit)

    @app.get("/api/request-checklists")
    async def list_checklists(workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.list_request_checklists)

    @app.get("/api/request-checklists/{checklist_id}")
    async def get_checklist(checklist_id: str, workspace: WorkspaceQuery = None):
        return await in_workspace(workspace, service.get_request_checklist, checklist_id)

    def html_download(record):
        return HTMLResponse(render_checklist(record), headers={
            "Content-Disposition": f'attachment; filename="request-{record["id"]}.html"'
        })

    @app.get("/api/request-checklists/{checklist_id}/download")
    async def download(checklist_id: str, workspace: WorkspaceQuery = None):
        record = await in_workspace(workspace, service.get_request_checklist, checklist_id)
        return html_download(record)

    @app.post("/api/request-checklists/{checklist_id}/audit-handoffs")
    async def start_audit(checklist_id: str, value: AuditHandoffInput, workspace: WorkspaceQuery = None):
        origin = manager.session(value.origin_session_id)
        record = await in_workspace(workspace, service.get_request_checklist, checklist_id)
        if record["revision"] != value.revision or record["author_session"] != value.origin_session_id:
            raise HarnessError("file_conflict", "Open the latest draft in its authoring chat before starting an audit.", "requests")
        guides = {}
        for item in record["items"]:
            for ref in item["evidence"]:
                if ref.get("source_status"):
                    raise HarnessError("audit_source_changed", "Refresh the draft's source citations before starting an independent audit.", "requests")
                guides[ref["path"]] = ref["sha256"]
        handoff = {"checklist_id": checklist_id, "revision": value.revision, "origin_session_id": value.origin_session_id,
                   "guides": guides, "question": value.question, "audit_version": (record["audit"] or {}).get("version", 0)}
        session = manager.create_session("Independent audit · " + record["title"], approval_mode=origin["approval_mode"],
                                         role_id="request-auditor", project_id=origin["project_id"])
        try:
            run_id = manager.start(session["id"], f"/audit-request {checklist_id}\n\n{value.question}", value.model_id,
                                   audit_handoff=handoff)
        except HarnessError:
            manager.store.delete_session(session["id"])
            raise
        return {"session_id": session["id"], "run_id": run_id}

    @app.get("/api/request-checklists/{checklist_id}/audit-handoffs")
    async def audit_handoffs(checklist_id: str, origin_session_id: str, revision: int = Query(ge=1)):
        manager.session(origin_session_id)
        with closing(manager.store.connect()) as db:
            rows = db.execute("""SELECT e.run_id,r.session_id,r.status FROM events e JOIN runs r ON r.id=e.run_id
                WHERE e.type='request_audit_handoff' AND json_extract(e.data,'$.checklist_id')=?
                AND json_extract(e.data,'$.origin_session_id')=? AND json_extract(e.data,'$.revision')=?
                ORDER BY e.seq DESC""", (checklist_id, origin_session_id, revision)).fetchall()
            result = []
            for row in rows:
                status, record = observed_audit(db, row["run_id"], row["status"])
                result.append({**dict(row), "status": status, "download_url": report_url(row["run_id"]) if record else None})
        return {"audits": result}

    @app.get("/api/runs/{run_id}/request-audit-report")
    async def audit_report(run_id: str):
        run = manager.run(run_id, 2**63 - 1)
        with closing(manager.store.connect()) as db:
            handoff = db.execute("SELECT data FROM events WHERE run_id=? AND type='request_audit_handoff'", (run_id,)).fetchone()
            _, record = observed_audit(db, run_id, run["status"]) if handoff else (None, None)
        if not record:
            raise HarnessError("audit_report_unavailable", "This run has no recorded revision-specific audit.", "requests")
        return HTMLResponse(render_checklist(record, json.loads(handoff["data"])), headers={
            "Content-Disposition": f'attachment; filename="request-audit-{run_id}.html"',
        })

    @app.get("/api/request-trials/{session_id}/checklists/{checklist_id}/download")
    async def download_trial(session_id: str, checklist_id: str, workspace: WorkspaceQuery = None):
        if not manager.session(session_id).get("request_trial"):
            raise HarnessError("checklist_not_found", "This chat has no trial checklist.", "requests")
        record = await in_workspace(workspace, service.for_trial(session_id).get_request_checklist, checklist_id)
        return html_download(record)
