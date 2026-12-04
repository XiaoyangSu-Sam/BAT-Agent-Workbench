"""Read revision-bound audit results from the tool outcomes of the independent run."""
import json


def observed_audit(db, run_id, run_status=None):
    rows = db.execute("""SELECT data FROM events WHERE run_id=? AND type='tool_result'
        AND json_extract(data,'$.name') IN ('get_request_checklist','audit_request_checklist') ORDER BY seq""", (run_id,))
    superseded = False
    for row in rows:
        outcome = json.loads(row["data"])
        if outcome["ok"] and outcome["name"] == "audit_request_checklist":
            record = outcome["result"]
            return record["audit"]["status"], record
        if not outcome["ok"] and outcome["error"]["code"] in {"file_conflict", "audit_source_changed"}:
            superseded = True
    if superseded:
        return "superseded", None
    return ("not_recorded" if run_status in {None, "completed"} else run_status), None


def report_url(run_id):
    return f"/api/runs/{run_id}/request-audit-report"
