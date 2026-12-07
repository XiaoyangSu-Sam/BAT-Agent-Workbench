import asyncio

import pytest

from agent_harness.runtime import change_receipts
from agent_harness.runtime.change_receipts import TurnChanges
from agent_harness.runtime.context import wire_messages
from agent_harness.runtime.files import FileTools
from agent_harness.store import Store


def test_file_save_claim_uses_evidence_for_the_named_file_only(settings):
    store = Store(settings.state_dir / "claim.sqlite3")
    run = store.create_run(store.create_session()["id"], "demo")
    prompt = "Please save `action list.md` and notes.txt."
    reply = "I saved `action list.md` and notes.txt."
    check = lambda text: change_receipts.unconfirmed_file_claim(prompt, text, store, run)
    store.save_receipt(run, {"files": [{"path": "notes.txt", "status": "added"}]})
    assert check(reply) == ["action list.md"]
    store.event(run, "tool_result", {"ok": True, "name": "write_file", "result": {"path": "action list.md"}})
    assert check(reply) == []
    store.save_receipt(run, {"files": [{"path": "notes.txt", "status": "deleted"}]})
    assert check("I saved notes.txt.") == ["notes.txt"]
    assert check("I couldn't save notes.txt.") == []
    assert check("Here is an example:\n```text\nI saved notes.txt.\n```") == []
    assert change_receipts.unconfirmed_file_claim("Explain the text in notes.txt.", reply, store, run) == []


@pytest.mark.parametrize("saved_before_question", [False, True])
def test_resumed_file_claim_uses_writes_from_the_same_task(settings, skills, saved_before_question):
    from agent_harness.tests.test_goals import make_manager, tool

    async def reply(messages, names, config):
        if any(m["role"] == "user" and "User reply: CAD" in str(m.get("content")) for m in messages):
            return {"role": "assistant", "content": "I saved report.md."}
        if saved_before_question and not any(m["role"] == "tool" for m in messages):
            return tool("write_file", path="report.md", content="Cost report")
        return tool("ask_user", question="Which currency should I mention in the chat?")

    async def scenario():
        manager = make_manager(settings, skills, reply)
        session = manager.create_session()["id"]
        first = manager.start(session, "Save report.md and tell me the currency in this chat.")
        await manager.tasks[first]
        assert manager.run(first)["status"] == "needs_input"
        resumed = manager.start(session, "CAD", answer_to=first)
        await manager.tasks[resumed]
        run = manager.run(resumed)
        if saved_before_question:
            assert run["status"] == "completed"
        else:
            assert run["error"]["code"] == "file_save_unconfirmed"

    asyncio.run(scenario())


def test_observed_command_uses_current_dirty_bytes_and_records_failure(settings):
    root = settings.workspace
    (root / "untouched.txt").write_text("existing dirty work")
    (root / "edit.txt").write_bytes(b"dirty start\nsecond\n")
    (root / "gone.txt").write_bytes(b"remove\n")
    (root / ".git").mkdir()
    reports = []
    changes = TurnChanges(FileTools(root, settings.state_dir), reports.append)

    async def command():
        (root / "edit.txt").write_bytes(b"dirty start\nchanged\n")
        (root / "new.txt").write_bytes(b"one\ntwo\n")
        (root / "gone.txt").unlink()
        (root / ".git" / "private").write_text("private")
        (root / ".env").write_text("private")
        (root / "image.bin").write_bytes(b"\0\1")
        raise RuntimeError("process failed after writing")

    with pytest.raises(RuntimeError):
        asyncio.run(changes.observe("run_command", {}, command))
    report = reports[-1]
    assert report["workspace"] == str(root) and report["commands"] and not report["partial"]
    rows = {r["path"]: r for r in report["files"]}
    assert set(rows) == {"edit.txt", "gone.txt", "new.txt", "image.bin"}
    assert (rows["edit.txt"]["added"], rows["edit.txt"]["removed"]) == (1, 1)
    assert " dirty start" in rows["edit.txt"]["diff"]
    assert rows["new.txt"]["added"] == 2 and rows["gone.txt"]["removed"] == 1
    assert rows["image.bin"]["added"] is None


def test_repeated_direct_edits_and_net_revert(settings):
    root = settings.workspace
    changes = TurnChanges(FileTools(root, settings.state_dir), lambda _: None)
    async def update(value):
        async def apply():
            path = root / "draft"
            if value is None:
                path.unlink()
            else:
                path.write_bytes(value)
        await changes.observe("write_file", {"path": "draft"}, apply)
    asyncio.run(update(b"before\n"))
    asyncio.run(update(b"after\nmore\n"))
    row, = changes.report()["files"]
    assert row["status"] == "added" and (row["added"], row["removed"]) == (2, 0)
    asyncio.run(update(None))
    assert changes.report()["files"] == []


def test_bounded_partial_scan_does_not_infer_deleted_paths(settings, monkeypatch):
    root = settings.workspace
    (root / "b").write_text("b")
    (root / "c").write_text("c")
    monkeypatch.setattr(change_receipts, "MAX_ENTRIES", 3)
    changes = TurnChanges(FileTools(root, settings.state_dir), lambda _: None)
    async def shift():
        (root / "a").write_text("a")
    asyncio.run(changes.observe("run_command", {}, shift))
    assert changes.report()["partial"]
    assert [(r["path"], r["status"]) for r in changes.report()["files"]] == [("a", "added")]


def test_interleaved_edit_is_not_counted_as_the_agents_own(settings):
    path = settings.workspace / "draft"
    reports = []
    changes = TurnChanges(FileTools(settings.workspace, settings.state_dir), reports.append)
    async def apply(data):
        path.write_bytes(data)
    asyncio.run(changes.observe("write_file", {"path": "draft"}, lambda: apply(b"first\n")))
    path.write_bytes(b"another conversation\n")
    asyncio.run(changes.observe("edit_file", {"path": "draft"}, lambda: apply(b"another conversation\nlast\n")))
    row, = reports[-1]["files"]
    assert reports[-1]["partial"] and row["added"] is None and "diff" not in row


def test_store_persists_diffs_locally_and_associates_turn(settings):
    store = Store(settings.state_dir / "receipt-test.db")
    chat = store.create_session("Receipt")["id"]
    messages = [{"role": "user", "content": "Please edit this file."}]
    key = store.begin_run(chat, "demo", messages)
    assert store.session(chat)["messages"] == messages
    assert store.runs(chat)[0]["user_turn"] == 1
    assert wire_messages(messages, "native") == [{"role": "user", "content": "Please edit this file."}]
    row = {"path": "x", "status": "added", "added": 1, "removed": 0, "diff": "+x"}
    report = {"workspace": str(settings.workspace), "files": [row], "partial": False, "commands": False}
    store.save_receipt(key, report)
    assert store.run(key)["change_receipt"] == report
    assert "diff" not in store.runs(chat)[0]["change_receipt"]["files"][0]


def test_transcript_uses_the_role_recorded_on_each_run(settings):
    store = Store(settings.state_dir / "transcript.db")
    session = store.create_session("Several agents")["id"]
    untagged = store.create_run(session, "demo")
    older = store.create_run(session, "demo")
    newer = store.create_run(session, "demo")
    store.event(older, "run_started", {"role_id": "general"})
    store.event(newer, "run_started", {"role_id": "reviewer", "role_name": "Release reviewer"})
    rows = {run["id"]: run for run in store.runs(session)}
    assert rows[untagged]["agent_id"] is None
    assert rows[older]["agent_id"] == "general" and rows[older]["agent_name"] is None
    assert rows[newer]["agent_id"] == "reviewer" and rows[newer]["agent_name"] == "Release reviewer"
