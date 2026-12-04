import asyncio
import json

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


def test_stop_after_a_committed_draft_keeps_the_download_in_chat(settings, skills):
    from agent_harness.runtime.manager import RunManager
    from agent_harness.store import Store

    async def scenario():
        waiting_for_reply = asyncio.Event()

        class DraftModel:
            def __init__(self, _):
                self.step = 0

            async def complete(self, messages, schemas, emit, tools=True):
                self.step += 1
                if self.step == 1:
                    name, payload = "search_knowledge", {"query": "owner"}
                elif self.step == 2:
                    source = json.loads(messages[-1]["content"])["result"]["matches"][0]["source"]
                    name = "save_request_checklist"
                    payload = {"title": "Inventory", "items": [{"source": source, "response": ""}]}
                else:
                    waiting_for_reply.set()
                    await asyncio.Future()
                return {"role": "assistant", "content": None, "tool_calls": [{"id": str(self.step),
                        "type": "function", "function": {"name": name, "arguments": json.dumps(payload)}}]}

        settings.execution.approval_mode = "trusted"
        store = Store(settings.state_dir / "run.sqlite3")
        manager = RunManager(settings, store, skills, DraftModel)
        (settings.workspace / "access.txt").write_text("Name the owner.", encoding="utf-8")
        manager.request_knowledge.learn_document("access.txt")
        session = manager.create_session(role_id="request-writer")["id"]
        run = manager.start(session, "Save a checklist for inventory access.")
        await asyncio.wait_for(waiting_for_reply.wait(), timeout=4)
        await manager.cancel(run)
        assert store.run(run)["status"] == "cancelled"
        records = manager.request_knowledge.list_request_checklists()["checklists"]
        assert len(records) == 1
        final = store.session(session)["messages"][-1]
        assert final["role"] == "assistant" and final["_request_downloads"] == [records[0]["download_url"]]

    asyncio.run(scenario())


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


@pytest.fixture
def writer_library(settings, skills):
    from agent_harness.tests.test_agent_teams import manager_for
    from agent_harness.runtime.tools import ToolRegistry
    manager = manager_for(settings, skills)
    sid = manager.create_session(role_id="request-writer")["id"]
    service = manager.request_knowledge
    for title in ("Maple Hill roster", "Silver Bay roster"):
        service.save_request_checklist(title, "Keep the morning schedule.",
            [{"id": "event", "criterion": "Name the event.", "response": title.removesuffix(" roster")},
             {"id": "lead", "criterion": "Name the shift lead.", "response": "Sam Doe"}], author_session=sid)
    def prepare(wording, previous=None):
        registry = ToolRegistry(settings, skills, session_id=sid, profiles=manager.profiles,
                                profile=manager.profiles.get("request-writer"), request_knowledge=service,
                                user_wording=wording)
        history = ([previous] if previous else []) + [{"role": "user", "content": wording}]
        registry.writer.prepare(service, registry.files, registry.entries, history)
        return registry
    return service, prepare


def test_title_selection_retains_the_edit_across_turns_and_binds_a_patch(writer_library):
    import asyncio
    service, prepare = writer_library
    question = prepare("Could you swap in Alex Moreno as shift lead on my roster? I forget which roster is mine.")
    choice = question.writer.clarification
    assert "Maple Hill roster" in choice["content"] and "Silver Bay roster" in choice["content"]
    assert [row["revision"] for row in service.list_request_checklists()["checklists"]] == [1, 1]
    selected = prepare("我说的是枫山那份（Maple Hill）。前面给你的领班姓名就是最终的，请直接改好，用英文回复。", choice)
    assert "Alex Moreno" in selected.writer.form_context
    fields = selected.entries["save_request_checklist"]["model_schema"]["properties"]
    assert "A2" in fields and not {"title", "request"}.intersection(fields)
    result = asyncio.run(selected.call("save_request_checklist", {"A2": "Alex Moreno"}))
    assert (result["title"], result["request"], result["revision"]) == ("Maple Hill roster", "Keep the morning schedule.", 2)
    assert [(item["id"], item["response"]) for item in result["items"]] == [("event", "Maple Hill"), ("lead", "Alex Moreno")]
    other, = (r for r in service.list_request_checklists()["checklists"] if r["id"] != result["id"])
    assert other["revision"] == 1


@pytest.mark.parametrize("wording", [
    "Don't update the Maple Hill roster.",
    "Not the Maple Hill roster.",
    "What would change on the Maple Hill roster?",
    "I only want an explanation of the Maple Hill roster.",
    "先别修改 Maple Hill 那份。",
])
def test_declines_and_questions_cannot_apply_pending_roster_change(writer_library, wording):
    service, prepare = writer_library
    choice = prepare("Update the lead to Riley on my roster. Which rosters are on file?").writer.clarification
    turn = prepare(wording, choice)
    assert "save_request_checklist" not in turn.entries
    assert all(row["revision"] == 1 for row in service.list_request_checklists()["checklists"])


def test_two_titles_do_not_bind_to_the_first_even_with_an_exact_match(writer_library):
    _, prepare = writer_library
    turn = prepare("Update the lead on the Maple Hill roster or Silver Bay to Casey. Which is mine?")
    assert turn.writer.clarification and turn.writer.target is None


def test_replacement_value_sharing_a_title_word_cannot_identify_a_record(writer_library):
    _, prepare = writer_library
    turn = prepare("Change the lead to Maple on my roster.")
    assert turn.writer.clarification and turn.writer.target is None


def test_an_answer_name_and_a_preserved_title_are_not_a_rename(writer_library):
    import asyncio
    _, prepare = writer_library
    turn = prepare("Change the shift lead's name to Alexis on the Maple Hill roster. Keep the title unchanged.")
    result = asyncio.run(turn.call("save_request_checklist", {"A2": "Alexis"}))
    assert result["title"] == "Maple Hill roster" and result["items"][1]["response"] == "Alexis"


def test_recheck_after_revision_changed_while_choosing(writer_library):
    import asyncio
    service, prepare = writer_library
    question = prepare("Update the lead to Jordan on my roster. Which available roster is mine?")
    concurrent = prepare("Update the lead on the Maple Hill roster to Alex.")
    saved = asyncio.run(concurrent.call("save_request_checklist", {"A2": "Alex"}))
    answer = prepare("Maple Hill", question.writer.clarification)
    assert answer.writer.clarification and "save_request_checklist" not in answer.entries
    assert service.get_request_checklist(saved["id"]) == saved


def test_selection_with_a_preservation_clause_applies_only_the_named_field(writer_library):
    import asyncio
    _, prepare = writer_library
    choice = prepare("Update the shift lead to Parker James on my roster. Which roster is mine?").writer.clarification
    turn = prepare("Silver Bay, please. Keep everything else as it is.", choice)
    result = asyncio.run(turn.call("save_request_checklist", {"A2": "Parker James"}))
    assert result["title"] == "Silver Bay roster" and result["items"][1]["response"] == "Parker James"


def test_lookup_after_a_pending_edit_has_current_answers_and_no_save(writer_library):
    _, prepare = writer_library
    choice = prepare("Update the lead to Lee on my roster. Which roster is mine?").writer.clarification
    turn = prepare("For now, just tell me the current lead on Silver Bay. Leave them both as they are.", choice)
    assert "Sam Doe" in turn.writer.form_context and "save_request_checklist" not in turn.entries


def test_a_declined_change_is_never_implied_by_the_title(writer_library):
    _, prepare = writer_library
    choice = prepare("Update the lead to Lee on my roster. Which roster is mine?").writer.clarification
    turn = prepare("Silver Bay, but leave it alone. I have changed my mind.", choice)
    assert "save_request_checklist" not in turn.entries and turn.writer.target is None


def test_explicit_title_only_edit_preserves_answers_and_cannot_bypass_revision_check(writer_library):
    import asyncio
    service, prepare = writer_library
    turn = prepare("Rename the Maple Hill roster to Dawn Crew.")
    target = turn.writer.target
    assert target and set(turn.entries["save_request_checklist"]["model_schema"]["properties"]) == {"title"}
    other = prepare("Change the description of the Maple Hill roster to Cover the morning desk.")
    result = asyncio.run(other.call("save_request_checklist", {"request": "Cover the morning desk."}))
    assert result["items"] == target["items"] and result["title"] == target["title"]
    with pytest.raises(HarnessError) as conflict:
        asyncio.run(turn.call("save_request_checklist", {"title": "Dawn Crew"}))
    assert conflict.value.code == "file_conflict"
    assert service.get_request_checklist(target["id"])["title"] == "Maple Hill roster"


def test_explicit_id_supports_the_same_metadata_edit_as_a_title(writer_library):
    import asyncio
    service, prepare = writer_library
    first, _ = service.checklist_titles()
    turn = prepare(f"Rename my saved checklist {first['id']} to Dawn Crew.")
    result = asyncio.run(turn.call("save_request_checklist", {"title": "Dawn Crew"}))
    assert (result["title"], result["revision"], result["id"]) == ("Dawn Crew", 2, first["id"])


def test_explicit_id_answer_edit_identifies_loaded_record_and_accepts_only_its_changed_item(writer_library):
    import asyncio
    import json
    service, prepare = writer_library
    selected, other = service.checklist_titles()
    turn = prepare(f"For the checklist {selected['id']}, the shift lead is now Avery Park. Update that same checklist.")
    reference = json.loads(turn.writer.form_context.split("\n")[-1])
    assert reference.get("id") == selected["id"] and reference["current_revision"] == 1
    assert reference["current_answers"]["A2"] == {
        "item_id": "lead", "criterion": "Name the shift lead.", "answer": "Sam Doe"}
    assert reference["current_answers"]["A1"]["answer"] == "Maple Hill"
    save = "save_request_checklist"
    for args in ({"title": "Wrong title", "A2": "Avery Park"}, {"items": [{"id": "event", "response": "Avery Park"}]},
                 {"items": [{"id": "lead", "response": "Avery Park"}], "A2": "Someone else"}):
        with pytest.raises(HarnessError):
            asyncio.run(turn.call(save, args))
    updated = asyncio.run(turn.call(save, {"items": [{"id": "lead", "response": "Avery Park"}]}))
    assert updated["id"] == selected["id"] and updated["revision"] == 2
    assert [row["response"] for row in updated["items"]] == ["Maple Hill", "Avery Park"]
    assert service.get_request_checklist(other["id"])["revision"] == 1


def test_equivalent_flat_and_item_answers_apply_one_revision(writer_library):
    import asyncio
    service, prepare = writer_library
    selected, _ = service.checklist_titles()
    turn = prepare(f"Change the lead on checklist {selected['id']} to Taylor Gray.")
    result = asyncio.run(turn.call("save_request_checklist", {
        "A2": "Taylor Gray", "items": [{"id": "lead", "response": "Taylor Gray"}]}))
    assert result["revision"] == 2 and result["items"][1]["response"] == "Taylor Gray"


def test_presenting_an_updated_record_requires_a_receipt_on_a_bound_edit():
    writer = WriterTurn("The Harbor Orchard one, please.")
    writer.patch_keys = {"A2"}
    assert writer.unsupported_claim("Here is the updated draft with the contact changed to Ash Rivera.")
    assert not writer.unsupported_claim("Who should I enter as the contact?")


def test_negative_followup_cannot_be_promoted_by_an_earlier_affirmative_clause(writer_library):
    _, prepare = writer_library
    choice = prepare("Can you fix my roster? Change the lead to Lee.").writer.clarification
    turn = prepare("I mean Silver Bay. Leave it alone for now.", choice)
    assert "save_request_checklist" not in turn.entries


def test_shared_title_suffix_cannot_be_combined_with_a_replacement_value():
    from agent_harness.request_selection import resolve_selection
    choices = [{"id": "a", "title": "Green Office Shift", "revision": 1},
               {"id": "b", "title": "Blue Office Shift", "revision": 1}]
    target, message, _, blocked = resolve_selection("Change my office shift contact to Green.", choices, None)
    assert target is None and message and blocked


def test_leave_everything_else_unchanged_limits_the_saved_fields(writer_library):
    import asyncio
    _, prepare = writer_library
    turn = prepare("Change the lead on the Silver Bay roster to Drew. Leave everything else unchanged.")
    with pytest.raises(HarnessError):
        asyncio.run(turn.call("save_request_checklist", {"A1": "Drew", "A2": "Drew"}))
    result = asyncio.run(turn.call("save_request_checklist", {"A2": "Drew"}))
    assert [item["response"] for item in result["items"]] == ["Silver Bay", "Drew"]
