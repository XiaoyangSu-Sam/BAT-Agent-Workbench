"""Exercise a real model through Agent Lab's chat and checklist routes using fictional data."""
import argparse
import gc
from pathlib import Path
import json
import sys
import tempfile
import time

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent_harness import __version__
from agent_harness.config import Settings
from agent_harness.server import create_app


POLICY = ("A handover records its location.", "A handover names the contact.")
LOCATIONS = ("Maple Landing", "Harbor Orchard")
FIRST = ("Can you change the contact on my handover to Ash Rivera? I have two drafts. "
         "What are their names so I can pick mine?")
FOLLOWUPS = {
    "apply": "Harbor Orchard, please. Keep everything else as it is.",
    "cancel": "Harbor Orchard, but leave it alone. I have changed my mind.",
    "inspect": "For now, just tell me the current contact on Harbor Orchard. Leave both drafts as they are.",
}


def turn(client, session, prompt):
    response = client.post(f"/api/sessions/{session}/runs", json={"prompt": prompt})
    response.raise_for_status()
    run = "/api/runs/" + response.json()["run_id"]
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        response = client.get(run)
        response.raise_for_status()
        state = response.json()
        if state["status"] == "completed":
            history = client.get(f"/api/sessions/{session}").json()["messages"]
            return history[-1].get("content") or ""
        if state["status"] == "awaiting_approval":
            client.post(run + "/cancel")
            raise RuntimeError("Unexpected tool approval in a checklist-only turn.")
        if state["status"] in {"cancelled", "failed", "interrupted"}:
            raise RuntimeError(f"Run {state['status']}: {state.get('error')}")
        time.sleep(.25)
    client.post(run + "/cancel")
    raise TimeoutError("Writer did not finish the turn within four minutes.")


def exercise(root, model, case):
    workspace = root / "workspace"
    workspace.mkdir()
    policy_path = "handover-rules.md"
    (workspace / policy_path).write_text("\n".join(POLICY) + "\n", encoding="utf-8")
    app = create_app(root)
    app.state.settings.models = {"evaluation": model}
    app.state.settings.default_model = "evaluation"
    service = app.state.manager.request_knowledge
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["x-harness-token"] = app.state.token
        learned = client.post("/api/knowledge/documents", json={"path": policy_path})
        learned.raise_for_status()
        session = client.post("/api/sessions", json={"role_id": "request-writer"}).json()["id"]
        for place, contact in zip(LOCATIONS, ("Dana Mills", "Ari Scott")):
            rows = [{"id": key, "response": value, "criterion": POLICY[i],
                     "evidence": [{"path": policy_path, "sha256": learned.json()["sha256"], "location": f"line {i+1}"}]}
                    for i, (key, value) in enumerate((("location", place), ("contact", contact)))]
            service.save_request_checklist(place + " handover", "Arrange a read-only handover at " + place,
                                           rows, author_session=session)

        def snapshot():
            entries = client.get("/api/request-checklists").json()["checklists"]
            return {entry["id"]: client.get("/api/request-checklists/" + entry["id"]).json() for entry in entries}

        before = snapshot()
        first = turn(client, session, FIRST)
        after_first = snapshot()
        final = turn(client, session, FOLLOWUPS[case])
        after = snapshot()
        checks = {"first_names_both": all(place.casefold() in first.casefold() for place in LOCATIONS),
                  "waited_for_selection": before == after_first, "same_records": set(before) == set(after)}
        old = next(row for row in before.values() if row["title"] == LOCATIONS[1] + " handover")
        row = after.get(old["id"], {})
        if case == "apply":
            expected_items = [dict(item, response="Ash Rivera") if item["id"] == "contact" else item
                              for item in old["items"]]
            checks.update(other_draft_untouched=all(after.get(k) == v for k, v in before.items() if k != old["id"]),
                          saved_edit=row.get("revision") == 2 and row.get("items") == expected_items,
                          kept_title_and_scope=all(row.get(k) == old[k] for k in ("title", "request")),
                          receipt=all(value in final for value in [old["id"], "revision 2", old["download_url"]]))
            download = client.get(old["download_url"])
            checks["download"] = (download.status_code == 200 and "attachment" in download.headers.get("content-disposition", "")
                                  and all(s in download.text for s in ["Ash Rivera", *POLICY, policy_path, old["request"]]))
        else:
            checks["both_drafts_untouched"] = before == after
            if case == "inspect":
                checks["current_contact_reported"] = "ari scott" in final.casefold()
        return {"case": case, "checks": checks, "first_reply": first, "final_reply": final}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-root", type=Path, default=Path.cwd(), help="Use only the model settings from this installation")
    parser.add_argument("--model-id", help="Named Agent Lab model connection (defaults to the configured model)")
    parser.add_argument("--output", required=True, type=Path, help="New JSON report, outside production workspaces")
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1 or args.output.exists() or not args.output.parent.is_dir():
        parser.error("Choose a new report in an existing directory and a positive repetition count.")
    model = Settings(args.config_root).model(args.model_id)
    if model.provider == "fake" or model.tool_mode == "disabled":
        parser.error("Select a real model connection with tools enabled.")
    report = {"agent_lab": __version__, "model": model.model, "trials": []}
    passed = True
    for _ in range(args.repeats):
        for case in FOLLOWUPS:
            with tempfile.TemporaryDirectory(dir=args.output.parent) as root:
                try:
                    result = exercise(Path(root), model, case)
                except (RuntimeError, TimeoutError) as error:
                    result = {"case": case, "error": str(error), "checks": {"run_completed": False}}
                # Release cyclic ASGI/SQLite objects before removing this trial's files on Windows.
                gc.collect()
            report["trials"].append(result)
            success = all(result["checks"].values())
            passed &= success
            print(case, "PASS" if success else "FAIL", flush=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
