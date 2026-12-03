from agent_harness.request_writer import WriterTurn
from agent_harness.errors import HarnessError
import pytest


def test_source_handles_bind_to_verified_snapshot_and_keep_requested_scope():
    writer = WriterTurn("Please draft view-only access for my team.")
    matches = writer.references({"matches": [{"path": "policy.md", "location": "Line 4",
        "sha256": "a"*64, "text": "Name the sponsor."}]})
    key = matches["matches"][0]["source"]
    draft = writer.draft(title="Access", items=[{"source": key, "response": ""}])
    assert "view-only" in draft["request"]
    assert draft["items"][0]["criterion"] == "Name the sponsor."
    assert draft["items"][0]["evidence"] == [{"path":"policy.md", "location":"Line 4", "sha256":"a"*64}]
    with pytest.raises(HarnessError):
        writer.draft(title="Access", items=[{"source": "unknown"}])


def test_saved_receipt_is_taken_from_tool_and_lists_actual_missing_answer():
    from agent_harness.request_writer import saved_reply
    record = {"id": "example-id", "revision": 4, "download_url": "/api/request-checklists/example-id/download",
              "items": [{"criterion":"Identify the sponsor.", "response":""}]}
    result = saved_reply(record)
    assert all(text in result for text in ("example-id", "revision 4", record["download_url"], "sponsor"))


def test_short_form_preserves_unknown_and_exempts_inapplicable_passage():
    writer = WriterTurn("View-only access, before closing.")
    texts = ["Name the room.", "Name the host.", "After closing only, name a guard."]
    matches = writer.references({"matches": [{"path": "rules.txt", "sha256": "b"*64,
        "location": str(i), "text": text} for i, text in enumerate(texts)]})
    writer.fields = {row["source"]: row["text"] for row in matches["matches"]}
    draft = writer.draft(title="Visit", S1="West Room", S2="", S3=None)
    assert [(row["criterion"], row["response"]) for row in draft["items"]] == list(zip(texts[:2], ["West Room", ""]))
    assert all(row["evidence"][0]["sha256"] == "b"*64 for row in draft["items"])
    echoed = writer.draft(title="Visit", items=[{"id":"S1", "criterion":texts[0], "response":"West Room"},
        {"criterion":texts[1], "response":""}])
    assert [row["evidence"][0]["location"] for row in echoed["items"]] == ["0", "1"]
    with pytest.raises(HarnessError):
        writer.draft(title="Visit", items=[{"id":"S1", "criterion":texts[1]}])
    with pytest.raises(HarnessError):
        writer.draft(title="Visit", S1="West Room")


def test_answer_edit_uses_read_revision_and_retains_other_items():
    writer = WriterTurn("Update the host.")
    original = {"id":"one", "revision":4, "title":"Entry", "request":"View-only",
                "items":[{"id":"room", "criterion":"Room", "response":"West", "evidence":[]},
                         {"id":"host", "criterion":"Host", "response":"", "evidence":[]}]}
    writer.target = writer.snapshots["one"] = original
    writer.fields = {"A1":"Room", "A2":"Host"}
    draft = writer.draft(A2="River")
    assert (draft["checklist_id"], draft["expected_revision"], draft["request"]) == ("one", 4, "View-only")
    assert draft["items"][0] == original["items"][0]
    assert draft["items"][1]["response"] == "River"
    with pytest.raises(HarnessError):
        writer.draft(checklist_id="different", A2="River")


def test_success_words_require_an_observed_write_for_requested_edits():
    writer = WriterTurn("Update this same ticket with the new owner.")
    assert writer.unsupported_claim("The ticket has been updated and saved as revision 2.")
    assert not writer.unsupported_claim("The draft could not be saved.")
    assert not WriterTurn("Which revision was saved yesterday?").unsupported_claim("It was saved as revision 2.")
    assert WriterTurn("The owner is River. Update the same ticket.").unsupported_claim("It was saved as revision 2.")


def test_retry_redundant_save_confirmation_after_selecting_a_record():
    writer = WriterTurn("It is the visitor pass. Please update that one.")
    writer.snapshots["x"] = {"id": "x"}
    assert writer.redundant_confirmation("I will now save the updated checklist. Would you like me to proceed?")
    assert not writer.redundant_confirmation("Which of the two passes should I update?")


def test_null_in_a_cited_new_item_means_an_inapplicable_rule():
    writer = WriterTurn("Book daytime access.")
    writer.references({"matches": [{"path":"x.md","sha256":"a"*64,"location":"1","text":"Name the room."},
                                   {"path":"x.md","sha256":"a"*64,"location":"2","text":"After hours, name a guard."}]})
    writer.fields = {"S1":"Name the room.", "S2":"After hours, name a guard."}
    draft = writer.draft(title="Entry", items=[{"id":"S1","response":"Maple"}, {"id":"S2","response":None}])
    assert [row["response"] for row in draft["items"]] == ["Maple"]
