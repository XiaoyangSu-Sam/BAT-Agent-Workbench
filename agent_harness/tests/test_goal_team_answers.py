import asyncio

import pytest

from agent_harness.tests.test_goals import make_manager, tool
from agent_harness.tests.test_runtime import wait_approval


@pytest.mark.parametrize(("ended", "legacy"), [(False, False), (True, False), (False, True)])
def test_answer_preserves_nested_goal_authority(settings, skills, ended, legacy):
    settings.execution.approval_mode = "trusted"

    async def scenario():
        parent_dispatched = False
        middle_dispatched = False
        hold = asyncio.Event()

        async def model(messages, names, config):
            nonlocal parent_dispatched, middle_dispatched
            if "update_goal" in names:
                if parent_dispatched:
                    await hold.wait()
                parent_dispatched = True
                return tool("delegate_task", role_id="product-manager", prompt="Coordinate the report.")
            if "delegate_task" in names:
                if middle_dispatched:
                    return {"role": "assistant", "content": "The worker requested the reporting month."}
                middle_dispatched = True
                return tool("delegate_task", role_id="coding", prompt="Prepare the report.")
            if any("Use May" in str(message.get("content")) for message in messages):
                return tool("write_file", path="report.txt", content="May")
            return tool("ask_user", question="Which month?")

        manager = make_manager(settings, skills, model)
        board = manager.teams.create("Reporting", ["product-manager", "coding"])
        members = {member["role_id"]: member["id"] for member in board["members"]}
        lead, middle, worker = (members[role] for role in ("general", "product-manager", "coding"))
        manager.store.set_approval_mode(middle, "all")
        root = (await manager.goals.handle(lead, "/goal Prepare a report."))["run_id"]
        try:
            async with asyncio.timeout(6):
                while not (pending := manager.pending_input(manager.session(worker))):
                    for rid, approval in list(manager.approvals.items()):
                        if not approval.future.done():
                            manager.decide(rid, approval.id, True)
                    await asyncio.sleep(.01)
            original = pending["run_id"]
            if legacy:
                with manager.store.connect() as db:
                    db.execute("UPDATE events SET data=json_remove(data,'$.delegated_goal') "
                               "WHERE run_id=? AND type='run_started'", (original,))
            if ended:
                await manager.cancel(root)
                replacement = (await manager.goals.handle(lead, "/goal resume"))["run_id"]
                assert replacement != root
            # Current settings are more permissive than the original nested assignment.
            manager.store.set_approval_mode(middle, "trusted")
            resumed = manager.supplement(worker, original, "answer-1", "Use May")["run_id"]
            approval = await wait_approval(manager, resumed)
            assert (manager.budgets[resumed].goal_run == root) is (not ended)
            if not ended:
                assert manager.budgets[resumed] is manager.budgets[root]
            assert manager.budgets[resumed].goal_policies[resumed] == "all"
            assert not (settings.workspace / "report.txt").exists()
            assert manager.approvals[resumed].id == approval
            await manager.cancel(root if legacy else resumed)
            assert manager.goals.get(lead)["status"] == ("active" if ended else "paused")
            if ended:
                assert manager.goals.get(lead)["run_id"] == replacement
            assert manager.run(resumed)["status"] == "cancelled"
            assert not (settings.workspace / "report.txt").exists()
        finally:
            await manager.close()

    asyncio.run(scenario())
