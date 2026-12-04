"""Model tools bound to the current workspace, file permissions and chat identity."""
from functools import partial
import sqlite3
from .errors import HarnessError

from .request_knowledge import AuditInput, DraftInput
from .skill_import_routes import run_worker


def _parameters(model):
    schema = model.model_json_schema()
    definitions = schema.get("$defs", {})

    # ToolRegistry wraps the properties in its own schema, so local references must be expanded.
    def expand(value):
        if isinstance(value, dict):
            if "$ref" in value:
                return expand(definitions[value["$ref"].rsplit("/", 1)[1]])
            return {key: expand(item) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item) for item in value]
        return value

    return expand(schema["properties"]), schema["required"]


def register_request_tools(register, service, *, role_id, session_id, can_save, file_tools=None, writer=None,
                           audit_handoff=None):
    def add(name, description, properties, required, function, kind="read", **identity):
        async def invoke(**args):
            return await run_worker(partial(function, **args, **identity, file_tools=file_tools))
        register(name, description, properties, required, invoke, kind)

    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    key = {"type": "string", "minLength": 1, "maxLength": 100}
    add("list_knowledge", "List documents deliberately learned in this workspace, source hashes, extraction "
        "warnings and current file status.", {}, [], service.list_knowledge)
    def search(**kwargs):
        result = service.search_knowledge(**kwargs)
        return writer.references(result) if writer else result

    def read(checklist_id, *, file_tools):
        if audit_handoff and checklist_id != audit_handoff["checklist_id"]:
            raise HarnessError("audit_target", "Review the checklist selected for this audit.", "requests")
        record = service.get_request_checklist(checklist_id, file_tools=file_tools)
        if audit_handoff and record["revision"] != audit_handoff["revision"]:
            raise HarnessError("file_conflict", "The selected draft revision changed. Open an independent audit for the current revision.", "requests")
        if writer:
            writer.snapshots[record["id"]] = record
        return record

    add("search_knowledge", "Search current learned document passages by case-insensitive literal text, filename "
        "or location. An empty query lists passages. Copy the exact path, location and SHA256 for citations. "
        "Continue at next_offset for additional matches.",
        {"query": {"type": "string", "maxLength": 500}, "path": path, "offset": {"type": "integer", "minimum": 0}},
        [], search)
    add("list_request_checklists", "List ticket checklists saved in this workspace, their revisions and audit status.",
        {}, [], service.list_request_checklists)
    add("get_request_checklist", "Read a saved ticket, criteria, responses, sources and independent audit.",
        {"checklist_id": key}, ["checklist_id"], read)
    add("learn_document", "Learn or refresh an explicitly selected workspace document for future chats. "
        "Reads it locally and returns its canonical path, version, item count and extraction warnings.",
        {"path": path}, ["path"], service.learn_document, "coordination")
    if session_id and can_save:
        properties, required = _parameters(DraftInput)
        save = service.save_request_checklist
        description = "Save a ticket draft with responses and learned evidence. Leave unknown responses empty. Updates require the ID and current revision."
        if writer:
            item = properties["items"]["items"]
            item["properties"]["source"] = {"type": "string", "description": "Source handle from search_knowledge, e.g. S1."}
            item["required"] = []
            required = ["items"]
            description = ("Save now, including incomplete drafts. For a new policy-based draft supply title and items: "
                           "one {source, response} per applicable requirement from search_knowledge. Use an empty "
                           "response for an unknown answer. For an edit, first read the checklist, then supply "
                           "checklist_id, expected_revision and only the {id, response} pairs to update.")

            def save(*, author_session, file_tools, **args):
                draft = writer.draft(**args)
                try:
                    result = service.save_request_checklist(**draft, author_session=author_session, file_tools=file_tools)
                except sqlite3.OperationalError as exc:
                    error = HarnessError("checklist_store_unavailable",
                                         "The checklist store is unavailable. Check the request library before retrying.",
                                         "requests")
                    writer.failed = (draft, error.message)
                    raise error from exc
                except HarnessError as exc:
                    if exc.code == "checklist_store_unavailable":
                        writer.failed = (draft, exc.message)
                    raise
                writer.saved[result["id"]] = result
                writer.failed = None
                return result
        add("save_request_checklist", description, properties, required, save,
            "coordination", author_session=session_id)
    if session_id and role_id == "request-auditor":
        def audit(**args):
            if audit_handoff:
                if (args["checklist_id"], args["expected_revision"]) != (audit_handoff["checklist_id"], audit_handoff["revision"]):
                    raise HarnessError("audit_target", "Use the checklist ID and revision selected for this audit.", "requests")
                args.update(expected_audit_version=audit_handoff["audit_version"], guide_versions=audit_handoff["guides"])
            return service.audit_request_checklist(**args)

        add("audit_request_checklist", "Audit the saved revision independently. Record exactly one finding per item. "
            "A pass requires a response and verified current evidence. Record absent requirements in omissions with "
            "new IDs and source evidence. Replacing a review requires its current expected_audit_version.",
            *_parameters(AuditInput), audit, "coordination", reviewer_session=session_id)
