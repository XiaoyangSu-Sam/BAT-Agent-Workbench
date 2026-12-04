"""Workspace document catalog, revisioned ticket drafts and independent audit records."""
import hashlib
import json
import os
import re
import stat
import time
import uuid
from contextlib import closing
from copy import copy
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import HarnessError
from .runtime.paths import inside


_LEARNED = """SELECT doc.*,retirement.retired FROM knowledge_documents doc
    LEFT JOIN knowledge_retirements retirement USING(workspace,path,sha256) WHERE doc.workspace=?"""


class RequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


Identifier = Annotated[str, Field(min_length=1, max_length=100)]
PathText = Annotated[str, Field(min_length=1, max_length=4096)]
Criterion = Annotated[str, Field(min_length=1, max_length=2000)]


class Citation(RequestInput):
    path: PathText
    location: Annotated[str, Field(min_length=1, max_length=1024)]
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    quote: Annotated[str, Field(max_length=2000)] = ""


Evidence = Annotated[list[Citation], Field(max_length=8)]


class DraftItem(RequestInput):
    id: Identifier
    criterion: Criterion
    response: Annotated[str, Field(max_length=6000)] = ""
    evidence: Evidence = Field(default_factory=list)


class DraftInput(RequestInput):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    request: Annotated[str, Field(min_length=1, max_length=16000)]
    items: Annotated[list[DraftItem], Field(min_length=1, max_length=100)]
    checklist_id: Identifier | None = None
    expected_revision: Annotated[int, Field(ge=1)] | None = None


class Finding(RequestInput):
    item_id: Identifier
    status: Literal["pass", "missing", "needs_review"]
    note: Annotated[str, Field(min_length=1, max_length=3000)]
    evidence: Evidence = Field(default_factory=list)


class Omission(RequestInput):
    item_id: Identifier
    criterion: Criterion
    note: Annotated[str, Field(min_length=1, max_length=3000)]
    evidence: Annotated[list[Citation], Field(min_length=1, max_length=8)]


class AuditInput(RequestInput):
    checklist_id: Identifier
    expected_revision: Annotated[int, Field(ge=1)]
    findings: Annotated[list[Finding], Field(min_length=1, max_length=100)]
    omissions: Annotated[list[Omission], Field(max_length=100)] = Field(default_factory=list)
    expected_audit_version: Annotated[int, Field(ge=0)] = 0


def _invalid(message):
    return HarnessError("invalid_checklist", message, "requests")


def _validate(model, **values):
    try:
        return model.model_validate(values)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        field = ".".join(str(part) for part in issue["loc"])
        raise _invalid(f"{field}: {issue['msg']}") from exc


def _conflict():
    return HarnessError("file_conflict", "Read the current checklist revision and audit version, then retry.", "requests")


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _audit_status(findings, omissions):
    if omissions or any(row["status"] == "missing" for row in findings):
        return "missing"
    if any(row["status"] == "needs_review" for row in findings):
        return "needs_review"
    return "pass"


class _Sources:
    """Share one workspace and one digest check per file throughout a single operation."""
    def __init__(self, settings, file_tools, trial_id=None):
        self.root = settings.workspace
        self.workspace = f"trial:{trial_id}" if trial_id else os.path.normcase(str(self.root))
        if file_tools is not None and file_tools.root != self.root:
            raise HarnessError("workspace_busy", "The selected workspace changed. Reopen its request tools.")
        self.access = file_tools.access if file_tools is not None else None
        self.documents = {}
        self.checked = {}
        self.retired = {}

    def visible(self, path):
        return self.access is None or self.access(self.root / path, False)

    def target(self, path, must_exist=False):
        if not isinstance(path, str) or not path or Path(path).is_absolute() or PureWindowsPath(path).anchor:
            raise HarnessError("path_denied", "Use a workspace-relative document path.", "requests")
        target = inside(self.root, path, must_exist)
        if not self.visible(target.relative_to(self.root)):
            raise HarnessError("path_denied", "This agent cannot access the requested document.", "requests")
        return target

    def status(self, path, sha256, size):
        key = path, sha256, size
        if key not in self.checked:
            try:
                target = self.target(path)
                info = target.stat()
                if not stat.S_ISREG(info.st_mode):
                    status = "unavailable"
                elif info.st_size != size:
                    status = "changed"
                else:
                    with target.open("rb") as stream:
                        digest = hashlib.sha256(stream.read(size + 1)).hexdigest()
                    status = "current" if digest == sha256 else "changed"
            except FileNotFoundError:
                status = "missing"
            except (HarnessError, OSError, RuntimeError, ValueError):
                status = "unavailable"
            self.checked[key] = status
        return self.checked[key]

    def citation_status(self, db, citation):
        path = citation["path"]
        if not self.visible(path):
            return "restricted"
        version = path, citation["sha256"]
        if version not in self.retired:
            self.retired[version] = db.execute("SELECT 1 FROM knowledge_retirements WHERE workspace=? AND path=? AND sha256=?",
                                               (self.workspace, *version)).fetchone() is not None
        if self.retired[version]:
            return "retired"
        if path not in self.documents:
            self.documents[path] = db.execute(
                "SELECT sha256,size,warnings FROM knowledge_documents WHERE workspace=? AND path=?",
                (self.workspace, path)).fetchone()
        doc = self.documents[path]
        if doc is None:
            return "unavailable"
        if citation["sha256"] != doc["sha256"]:
            return "changed"
        return self.status(path, doc["sha256"], doc["size"])

    def document_status(self, document):
        if document["retired"] is not None:
            return "retired"
        return self.status(document["path"], document["sha256"], document["size"])

    def resolve(self, db, references):
        verified = []
        for reference in references:
            citation = reference.model_dump()
            # Resolve the exact learned path and locator. Quotes in the artifact come from the extracted source.
            if self.citation_status(db, citation) != "current":
                raise HarnessError("invalid_evidence", "Use a current learned source and its SHA256 from search_knowledge.", "requests")
            passage = db.execute("""SELECT p.text FROM knowledge_passages p
                JOIN knowledge_documents d USING(workspace,path)
                WHERE p.workspace=? AND p.path=? AND p.location=? AND d.sha256=?""",
                (self.workspace, citation["path"], citation["location"], citation["sha256"])).fetchone()
            if passage is None or citation["quote"] not in passage["text"]:
                raise HarnessError("invalid_evidence", "The location or quote does not match this learned document.", "requests")
            citation["quote"] = citation["quote"] or passage["text"][:500]
            verified.append(citation)
        return verified

    def flag_stale(self, db, evidence, warnings=None):
        stale = False
        for ref in evidence:
            status = self.citation_status(db, ref)
            if status != "current":
                stale = True
                if status == "restricted":
                    ref.clear()
                elif status != "retired":
                    ref.pop("quote", None)
                ref["source_status"] = status
            elif warnings is not None:
                notes = json.loads(self.documents[ref["path"]]["warnings"])
                if notes:
                    warnings[ref["path"]] = notes
        return stale


class RequestKnowledge:
    def __init__(self, settings, store, extractor=None):
        self.settings, self.store = settings, store
        self.trial_id = None
        if extractor is None:
            from .runtime.documents import extract_document
            extractor = extract_document
        self.extractor = extractor
        with closing(store.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    workspace TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
                    format TEXT NOT NULL, item_count INTEGER NOT NULL, warnings TEXT NOT NULL, learned REAL NOT NULL,
                    PRIMARY KEY(workspace,path));
                CREATE TABLE IF NOT EXISTS knowledge_passages (
                    workspace TEXT NOT NULL, path TEXT NOT NULL, ordinal INTEGER NOT NULL,
                    location TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY(workspace,path,ordinal),
                    UNIQUE(workspace,path,location));
                CREATE TABLE IF NOT EXISTS knowledge_retirements (
                    workspace TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, retired REAL NOT NULL,
                    PRIMARY KEY(workspace,path,sha256));
                CREATE TABLE IF NOT EXISTS request_checklists (
                    workspace TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, request TEXT NOT NULL,
                    items TEXT NOT NULL, revision INTEGER NOT NULL, author_session TEXT NOT NULL, audit TEXT,
                    created REAL NOT NULL, updated REAL NOT NULL, PRIMARY KEY(workspace,id));
                CREATE TRIGGER IF NOT EXISTS remove_request_trial AFTER DELETE ON sessions
                    WHEN OLD.request_trial IS NOT NULL BEGIN
                        DELETE FROM request_checklists WHERE workspace='trial:' || OLD.id;
                        DELETE FROM knowledge_passages WHERE workspace='trial:' || OLD.id;
                        DELETE FROM knowledge_documents WHERE workspace='trial:' || OLD.id;
                    END;
            """)

    def for_trial(self, session_id):
        library = copy(self)
        library.trial_id = session_id
        return library

    def _sources(self, file_tools):
        return _Sources(self.settings, file_tools, self.trial_id)

    def choose_trial_policy(self, session_id, path):
        sources = self._sources(None)
        path = sources.target(path).relative_to(sources.root).as_posix()
        namespace = f"trial:{session_id}"
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(_LEARNED + " AND doc.path=?", (sources.workspace, path)).fetchone()
            if row is None or sources.document_status(row) != "current":
                raise HarnessError("document_unavailable", "Choose a current learned policy for the trial.", "requests")
            db.execute("""INSERT INTO knowledge_documents
                SELECT ?,path,sha256,size,format,item_count,warnings,learned FROM knowledge_documents
                WHERE workspace=? AND path=?""", (namespace, sources.workspace, path))
            db.execute("""INSERT INTO knowledge_passages
                SELECT ?,path,ordinal,location,text FROM knowledge_passages WHERE workspace=? AND path=?""",
                (namespace, sources.workspace, path))

    @staticmethod
    def _document(sources, row):
        return {"path": row["path"], "sha256": row["sha256"], "size": row["size"], "format": row["format"],
                "item_count": row["item_count"], "warnings": json.loads(row["warnings"]), "learned": row["learned"],
                "status": sources.document_status(row), "retired": row["retired"]}

    def learn_document(self, path, *, file_tools=None):
        sources = self._sources(file_tools)
        try:
            target = sources.target(path, True)
            path = target.relative_to(sources.root).as_posix()
            size = target.stat().st_size
            content = self.extractor(sources.root, path)
        except OSError as exc:
            raise HarnessError("document_unavailable", "The selected document could not be read. Check the file and retry.", "requests") from exc
        items, sha256 = content["items"], content["sha256"]
        if len({item["location"] for item in items}) != len(items):
            raise HarnessError("invalid_document", "The reader returned duplicate source locations.", "requests")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if sources.status(path, sha256, size) != "current":
                raise HarnessError("file_conflict", "The document changed during extraction. Learn it again.", "requests")
            db.execute("""INSERT OR REPLACE INTO knowledge_documents
                (workspace,path,sha256,size,format,item_count,warnings,learned) VALUES (?,?,?,?,?,?,?,?)""",
                (sources.workspace, path, sha256, size, content["format"], len(items),
                 _json(content.get("warnings", [])), time.time()))
            db.execute("DELETE FROM knowledge_passages WHERE workspace=? AND path=?", (sources.workspace, path))
            db.executemany("INSERT INTO knowledge_passages(workspace,path,ordinal,location,text) VALUES (?,?,?,?,?)",
                ((sources.workspace, path, number, item["location"], item["text"]) for number, item in enumerate(items)))
            db.execute("DELETE FROM knowledge_retirements WHERE workspace=? AND path=? AND sha256=?",
                       (sources.workspace, path, sha256))
            row = db.execute(_LEARNED + " AND doc.path=?", (sources.workspace, path)).fetchone()
        return self._document(sources, row)

    def retire_document(self, path, expected_sha256):
        sources = self._sources(None)
        path = sources.target(path).relative_to(sources.root).as_posix()
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(_LEARNED + " AND doc.path=?", (sources.workspace, path)).fetchone()
            if row is None or row["sha256"] != expected_sha256:
                raise HarnessError("file_conflict", "The learned source changed. Reopen the library before retiring it.", "requests")
            db.execute("INSERT OR IGNORE INTO knowledge_retirements(workspace,path,sha256,retired) VALUES (?,?,?,?)",
                       (sources.workspace, path, expected_sha256, time.time()))
            result = db.execute(_LEARNED + " AND doc.path=?", (sources.workspace, path)).fetchone()
        return self._document(sources, result)

    def mentioned_sources(self, wording, *, file_tools):
        """Resolve explicitly mentioned learned paths within this agent's file access."""
        sources = self._sources(file_tools)
        normalized = wording.replace("\\", "/")
        with closing(self.store.connect()) as db:
            paths = db.execute(_LEARNED + " AND retirement.retired IS NULL ORDER BY doc.path", (sources.workspace,))
            return [row["path"] for row in paths if sources.visible(row["path"]) and re.search(
                r"(?<![\w/.-])" + re.escape(row["path"]) + r"(?![\w/-]|\.\w)", normalized, re.IGNORECASE)]

    def list_knowledge(self, *, file_tools=None):
        sources = self._sources(file_tools)
        with closing(self.store.connect()) as db, db:
            rows = db.execute(_LEARNED + " ORDER BY doc.path", (sources.workspace,))
            return {"documents": [self._document(sources, row) for row in rows if sources.visible(row["path"])]}

    def search_knowledge(self, query="", path=None, offset=0, *, file_tools=None):
        sources = self._sources(file_tools)
        if offset < 0:
            raise HarnessError("invalid_range", "Use a nonnegative search offset.", "requests")
        if path is not None:
            path = sources.target(path).relative_to(sources.root).as_posix()
        needle = query.casefold().strip()
        matches, unavailable, warnings, size, skipped = [], [], [], 0, 0
        result = {"matches": matches, "unavailable": unavailable, "warnings": warnings, "next_offset": None}
        with closing(self.store.connect()) as db, db:
            # A simultaneous refresh must not pair old catalog digests with newer passage text.
            db.execute("BEGIN")
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            docs = db.execute(_LEARNED + " AND (? IS NULL OR doc.path=?) ORDER BY doc.path", (sources.workspace, path, path))
            for doc in docs:
                if not sources.visible(doc["path"]):
                    continue
                state = sources.document_status(doc)
                if state != "current":
                    unavailable.append({"path": doc["path"], "status": state})
                    continue
                notes = json.loads(doc["warnings"])
                if notes:
                    warnings.append({"path": doc["path"], "warnings": notes})
                rows = db.execute("""SELECT location,text FROM knowledge_passages WHERE workspace=? AND path=?
                    AND (instr(casefold(path),?) OR instr(casefold(location),?) OR instr(casefold(text),?))
                    ORDER BY ordinal""", (sources.workspace, doc["path"], needle, needle, needle))
                for row in rows:
                    if skipped < offset:
                        skipped += 1
                        continue
                    if matches and (len(matches) >= 20 or size + len(row["text"]) > 12000):
                        result["next_offset"] = offset + len(matches)
                        return result
                    matches.append({"path": doc["path"], "sha256": doc["sha256"], **dict(row)})
                    size += len(row["text"])
        return result

    @staticmethod
    def _row(db, sources, checklist_id):
        row = db.execute("SELECT * FROM request_checklists WHERE workspace=? AND id=?",
                         (sources.workspace, checklist_id)).fetchone()
        if row is None:
            raise HarnessError("checklist_not_found", "This workspace has no checklist with that ID.", "requests")
        return row

    def _view(self, db, sources, row):
        record = dict(row)
        record.pop("workspace")
        record["items"] = json.loads(record["items"])
        if self.trial_id:
            record["download_url"] = f"/api/request-trials/{self.trial_id}/checklists/{row['id']}/download"
        else:
            record["download_url"] = f"/api/request-checklists/{row['id']}/download"
        warnings = {}
        stale_items = {item["id"] for item in record["items"] if sources.flag_stale(db, item["evidence"], warnings)}
        if record["audit"]:
            audit = record["audit"] = json.loads(record["audit"])
            for finding in audit["findings"]:
                stale = sources.flag_stale(db, finding["evidence"], warnings)
                if finding["status"] == "pass" and (stale or finding["item_id"] in stale_items):
                    finding["recorded_status"], finding["status"] = "pass", "needs_review"
            for omission in audit["omissions"]:
                sources.flag_stale(db, omission["evidence"], warnings)
            effective = _audit_status(audit["findings"], audit["omissions"])
            if effective != audit["status"]:
                audit["recorded_status"], audit["status"] = audit["status"], effective
        record["source_warnings"] = [{"path": path, "warnings": notes} for path, notes in warnings.items()]
        return record

    def get_request_checklist(self, checklist_id, *, file_tools=None):
        sources = self._sources(file_tools)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN")
            return self._view(db, sources, self._row(db, sources, checklist_id))

    def list_request_checklists(self, *, file_tools=None):
        sources = self._sources(file_tools)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN")
            rows = db.execute("SELECT * FROM request_checklists WHERE workspace=? ORDER BY updated DESC,id",
                              (sources.workspace,))
            records = []
            for row in rows:
                view = self._view(db, sources, row)
                records.append({**{k: view[k] for k in ("id", "title", "revision", "updated", "download_url")},
                                "item_count": len(view["items"]),
                                "audit_status": view["audit"]["status"] if view["audit"] else "unaudited"})
        return {"checklists": records}

    def checklist_titles(self, *, file_tools=None):
        """Look up titles without opening all the supporting documents."""
        sources = self._sources(file_tools)
        with closing(self.store.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT id,title,revision FROM request_checklists WHERE workspace=? ORDER BY title COLLATE NOCASE,id",
                (sources.workspace,))]

    def save_request_checklist(self, title, request, items, checklist_id=None, expected_revision=None, *,
                               author_session, file_tools=None):
        sources = self._sources(file_tools)
        draft = _validate(DraftInput, title=title, request=request, items=items, checklist_id=checklist_id,
                          expected_revision=expected_revision)
        if not author_session or bool(draft.checklist_id) != bool(draft.expected_revision):
            raise _invalid("Updates require a checklist ID, its current revision and a writer session.")
        if len({item.id for item in draft.items}) != len(draft.items):
            raise _invalid("Each checklist item needs a unique ID.")
        with closing(self.store.connect()) as db, db:
            verified = [{**item.model_dump(exclude={"evidence"}), "evidence": sources.resolve(db, item.evidence)}
                        for item in draft.items]
            items_json = _json(verified)
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            if draft.checklist_id:
                row = self._row(db, sources, draft.checklist_id)
                if row["revision"] != draft.expected_revision:
                    raise _conflict()
                if (draft.title, draft.request, items_json) != (row["title"], row["request"], row["items"]):
                    db.execute("""UPDATE request_checklists SET title=?, request=?, items=?, revision=revision+1,
                        author_session=?, updated=?, audit=NULL WHERE workspace=? AND id=?""",
                        (draft.title, draft.request, items_json, author_session, now, sources.workspace, draft.checklist_id))
                key = draft.checklist_id
            else:
                key = uuid.uuid4().hex
                db.execute("""INSERT INTO request_checklists
                    (workspace,id,title,request,items,revision,author_session,created,updated) VALUES (?,?,?,?,?,1,?,?,?)""",
                    (sources.workspace, key, draft.title, draft.request, items_json, author_session, now, now))
            return self._view(db, sources, self._row(db, sources, key))

    def audit_request_checklist(self, checklist_id, expected_revision, findings, omissions=None, expected_audit_version=0,
                               *, reviewer_session, file_tools=None, guide_versions=None):
        sources = self._sources(file_tools)
        review = _validate(AuditInput, checklist_id=checklist_id, expected_revision=expected_revision, findings=findings,
                           omissions=[] if omissions is None else omissions, expected_audit_version=expected_audit_version)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, sources, review.checklist_id)
            previous = json.loads(row["audit"]) if row["audit"] else None
            version = previous["version"] if previous else 0
            if row["revision"] != review.expected_revision or version != review.expected_audit_version:
                raise _conflict()
            if not reviewer_session or reviewer_session == row["author_session"]:
                raise HarnessError("independent_audit_required", "Use an auditor session distinct from the draft author.", "requests")
            if any(sources.citation_status(db, {"path": path, "sha256": sha256}) != "current"
                   for path, sha256 in (guide_versions or {}).items()):
                raise HarnessError("audit_source_changed", "A guide changed after this audit started. Refresh the draft before sending it again.", "requests")
            items = {item["id"]: item for item in json.loads(row["items"])}
            if len(review.findings) != len(items) or {f.item_id for f in review.findings} != items.keys():
                raise _invalid("Audit every saved item exactly once. Put newly discovered requirements in omissions.")
            all_ids = [*items, *(o.item_id for o in review.omissions)]
            if len(set(all_ids)) != len(all_ids):
                raise _invalid("Each omitted requirement needs a new unique item ID.")
            verified_findings = []
            for finding in review.findings:
                evidence = sources.resolve(db, finding.evidence)
                item = items[finding.item_id]
                if finding.status == "pass" and (not evidence or not item["response"]
                                                  or sources.flag_stale(db, item["evidence"])):
                    raise _invalid("A pass requires a completed item, current draft sources and verified audit evidence.")
                verified_findings.append({**finding.model_dump(exclude={"evidence"}), "evidence": evidence})
            verified_omissions = [{**omission.model_dump(exclude={"evidence"}), "status": "missing",
                                   "evidence": sources.resolve(db, omission.evidence)} for omission in review.omissions]
            now = time.time()
            audit = {"revision": review.expected_revision, "version": version + 1, "reviewer_session": reviewer_session,
                     "reviewed": now, "status": _audit_status(verified_findings, verified_omissions),
                     "findings": verified_findings, "omissions": verified_omissions}
            db.execute("UPDATE request_checklists SET audit=?, updated=? WHERE workspace=? AND id=?",
                       (_json(audit), now, sources.workspace, review.checklist_id))
            return self._view(db, sources, self._row(db, sources, review.checklist_id))
