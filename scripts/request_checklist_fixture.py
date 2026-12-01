"""Scripted responses for a fictional request. Every citation comes from an actual tool result."""
import json


POLICY = ("Requirement,Instruction\n"
          "Owner,Name the team that owns the dashboard.\n"
          "Approval,Attach written approval from the dashboard owner.\n")


def _call(name, **args):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def request_reply(messages, prompt):
    tools = {}
    for msg in messages:
        if msg["role"] == "tool":
            body = json.loads(msg["content"])
            if not body["ok"]:
                return {"role": "assistant", "content": "Fixture tool failed: " + body["error"]["message"]}
            tools[msg["tool_call_id"]] = body["result"]
    auditing = prompt.startswith("/audit-request")
    if auditing and "get_request_checklist" not in tools:
        return _call("get_request_checklist", checklist_id=prompt.split()[1])
    if "search_knowledge" not in tools:
        return _call("search_knowledge", path="access-policy.csv")
    citations = {hit["location"]: {key: hit[key] for key in ("path", "location", "sha256")}
                 for hit in tools["search_knowledge"]["matches"]}
    if auditing:
        if "audit_request_checklist" not in tools:
            draft = tools["get_request_checklist"]
            return _call("audit_request_checklist", checklist_id=draft["id"], expected_revision=draft["revision"],
                findings=[{"item_id": "owner", "status": "pass", "note": "The requester named the Reporting Team.",
                           "evidence": [citations["row 2"]]}],
                omissions=[{"item_id": "approval", "criterion": "Attach the dashboard owner's written approval.",
                            "note": "The application has no approval attachment. Obtain the owner's written approval.",
                            "evidence": [citations["row 3"]]}])
        return {"role": "assistant", "content": "Audit saved. Written approval is missing."}
    if "save_request_checklist" not in tools:
        return _call("save_request_checklist", title="Example request for dashboard access",
            request="Grant read-only access to the fictional demo dashboard. Its owner is the Reporting Team.",
            items=[{"id": "owner", "criterion": "Name the team that owns the dashboard.",
                    "response": "Reporting Team", "evidence": [citations["row 2"]]}])
    return {"role": "assistant", "content": "Request checklist saved."}
