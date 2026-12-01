"""Model tools bound to the current workspace, file permissions and chat identity."""
from functools import partial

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


def register_request_tools(register, service, *, role_id, session_id, file_tools=None):
    def add(name, description, properties, required, function, kind="read", **identity):
        async def invoke(**args):
            return await run_worker(partial(function, **args, **identity, file_tools=file_tools))
        register(name, description, properties, required, invoke, kind)

    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    key = {"type": "string", "minLength": 1, "maxLength": 100}
    add("list_knowledge", "List documents deliberately learned in this workspace, source hashes, extraction "
        "warnings and current file status.", {}, [], service.list_knowledge)
    add("search_knowledge", "Search current learned document passages by case-insensitive literal text, filename "
        "or location. An empty query lists passages. Copy the exact path, location and SHA256 for citations. "
        "Continue at next_offset for additional matches.",
        {"query": {"type": "string", "maxLength": 500}, "path": path, "offset": {"type": "integer", "minimum": 0}},
        [], service.search_knowledge)
    add("list_request_checklists", "List ticket checklists saved in this workspace, their revisions and audit status.",
        {}, [], service.list_request_checklists)
    add("get_request_checklist", "Read a saved ticket, criteria, responses, sources and independent audit.",
        {"checklist_id": key}, ["checklist_id"], service.get_request_checklist)
    add("learn_document", "Learn or refresh an explicitly selected workspace document for future chats. "
        "Reads it locally and returns its canonical path, version, item count and extraction warnings.",
        {"path": path}, ["path"], service.learn_document, "coordination")
    if session_id and role_id in {"general", "product-manager", "request-writer"}:
        add("save_request_checklist", "Save a ticket draft. Give each criterion an ID, response and exact learned "
            "source references. Leave unknown responses empty. Updates require the saved ID and current revision. "
            "A changed draft reopens its audit.", *_parameters(DraftInput), service.save_request_checklist,
            "coordination", author_session=session_id)
    if session_id and role_id == "request-auditor":
        add("audit_request_checklist", "Audit the saved revision independently. Record exactly one finding per item. "
            "A pass requires a response and verified current evidence. Record absent requirements in omissions with "
            "new IDs and source evidence. Replacing a review requires its current expected_audit_version.",
            *_parameters(AuditInput), service.audit_request_checklist, "coordination", reviewer_session=session_id)
