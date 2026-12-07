import asyncio
import sqlite3

from agent_harness.store import Store
from agent_harness.tests.test_agent_teams import members
from agent_harness.tests.test_goals import make_manager, tool


def test_team_question_resumes_the_original_assignment(settings, skills):
    question = "Which records should the export include?"
    entered = asyncio.Event()
    finish = asyncio.Event()
    calls = 0

    async def model(messages, names, config):
        nonlocal calls
        calls += 1
        if calls == 1:
            return tool("ask_user", question=question)
        entered.set()
        await finish.wait()
        return {"role": "assistant", "content": "The export will include filtered records."}

    async def scenario():
        profile_dir = settings.workspace / ".github" / "agents"
        profile_dir.mkdir(parents=True)
        (profile_dir / "export-engineer.md").write_text(
            "---\nname: Export Engineer\ndescription: Work on exports.\ntools: [read]\n---\nImplement exports.",
            encoding="utf-8",
        )
        manager = make_manager(settings, skills, model)
        teams = manager.teams
        board = teams.create("Exports", ["coding"], {"coding": "export-engineer"})
        tid = board["id"]
        lead, worker = (members(board)[role] for role in ("general", "coding"))
        other = teams.create("Unrelated", [])
        task = teams.dispatch(tid, lead, worker, "Implement the agreed export.")
        await manager.tasks[task["run_id"]]
        assert manager.run(task["run_id"])["status"] == "needs_input"
        pending = manager.pending_input(manager.session(worker))
        assert pending and pending["question"] == question
        waiting, = teams.board(tid)["pending_questions"]
        assert (waiting["session_id"], waiting["run_id"], waiting["task_id"]) == (worker, task["run_id"], task["id"])
        assert (waiting["role_id"], waiting["profile_id"], waiting["question"]) == ("coding", "export-engineer", question)
        summary = {team["id"]: team for team in teams.activity()["teams"]}
        assert summary[tid]["question_count"] == 1 and question not in str(summary)
        assert summary[other["id"]]["question_count"] == 0 and not teams.board(other["id"])["pending_questions"]
        next_run = manager.supplement(worker, task["run_id"], "answer-1", "Filtered records")["run_id"]
        await asyncio.wait_for(entered.wait(), timeout=3)
        assert teams.board(tid)["pending_questions"] == []
        resumed, = teams.board(tid)["tasks"]
        assert (resumed["id"], resumed["run_id"], resumed["from_session"], resumed["status"]) == (
            task["id"], next_run, lead, "running")
        assert resumed["prompt"] == task["prompt"]
        assert manager.supplement(worker, task["run_id"], "answer-1", "Filtered records")["run_id"] == next_run
        decisions = [message for message in teams.board(tid)["messages"] if message["kind"] == "operator_answer"]
        assert [(message["content"], message["task_id"]) for message in decisions] == [("Filtered records", task["id"])]
        finish.set()
        await manager.tasks[next_run]
        assert teams.task(tid, task["id"])["status"] == "completed"
        assert manager.run(task["run_id"])["status"] == "needs_input"
        assert {t["id"]: t["counts"] for t in teams.activity()["teams"]}[tid] == {"completed": 1}

    asyncio.run(scenario())


def test_team_question_queue_uses_only_the_last_visible_member_run(settings, skills):
    async def unused_model(*args):
        raise AssertionError("This test inspects saved runs.")

    manager = make_manager(settings, skills, unused_model)
    board = manager.teams.create("Planning", ["planner"])
    sid = members(board)["planner"]
    run = manager.store.create_run(sid, "demo")
    manager.store.save_messages(sid, [{"role": "assistant", "content": "Which report?",
                                       "_pending_read": {"kind": "report"}}])
    manager.store.status(run, "needs_input")
    question, = manager.teams.board(board["id"])["pending_questions"]
    assert question["question"] == "Which report?" and question["task_id"] is None
    manager.store.status(manager.store.create_run(sid, "demo"), "completed")
    assert manager.teams.board(board["id"])["pending_questions"] == []
    assert manager.teams.activity()["teams"][0]["question_count"] == 0


def test_existing_team_activity_survives_message_kind_migration(tmp_path):
    path = tmp_path / "workbench.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE team_messages(id INTEGER PRIMARY KEY, team_id TEXT NOT NULL,
            from_session TEXT NOT NULL, to_session TEXT, content TEXT NOT NULL, created REAL NOT NULL,
            task_id TEXT, run_id TEXT)""")
        db.execute("INSERT INTO team_messages VALUES (7,'team','lead','worker','Original handoff',10,'task','run')")
    for _ in range(2):
        with Store(path).connect() as db:
            assert tuple(db.execute("SELECT * FROM team_messages").fetchone()) == (
                7, "team", "lead", "worker", "Original handoff", 10, "task", "run", None)
