import asyncio
import json

import pytest

from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowsers
from agent_harness.runtime.manager import RunManager
from agent_harness.runtime.read_recovery import ReadRecovery
from agent_harness.store import Store


@pytest.mark.parametrize(("reply", "resume"), [
    ("I corrected the setting. Continue.", True),
    ("好了，继续吧。", True),
    ("Continue writing the release note instead.", False),
])
def test_reply_to_browser_question_preserves_verification_for_the_original_task(settings, skills, monkeypatch, reply, resume):
    url = "http://localhost:7912/"
    observed = "Verified page title 163"
    replacement = "Release note draft."
    continuation = False
    opens = []

    class Page:
        local = False

        def status(self):
            return {"url": url, "state": "agent", "read_only": True}

        async def observe(self):
            return {"url": url, "title": observed, "text": observed}

        async def wait(self, **kwargs):
            raise AssertionError("A page title requires only an observation.")

    async def open_page(service, session_id, workspace, reference, **kwargs):
        opens.append(reference)
        if not continuation:
            raise HarnessError("computer_use_blocked", "The approved browser setting is missing.", "browser")
        page = Page()
        page.session_id, page.workspace, page.url = session_id, workspace, reference
        service.active = page
        return page.status()

    monkeypatch.setattr(OperationalBrowsers, "open", open_page)

    class Model:
        def __init__(self, config):
            self.first = True

        async def complete(self, messages, schemas, emit, tools=True):
            assert all("_pending_read" not in item for item in messages)
            if not continuation and self.first:
                self.first = False
                return {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "first",
                    "function": {"name": "computer_open", "arguments": json.dumps({"url": url})}}]}
            content = "Can you correct the setting so I can read the title?"
            if continuation:
                content = observed if observed in (messages[-1].get("content") or "") else replacement
            return {"role": "assistant", "content": content}

    async def scenario():
        nonlocal continuation
        store = Store(settings.state_dir / "runs.sqlite3")
        manager = RunManager(settings, store, skills, Model)
        session = store.create_session(approval_mode="trusted")["id"]

        async def send(prompt):
            run_id = manager.start(session, prompt)
            task = manager.tasks[run_id]
            while not task.done():
                approval = manager.approvals.get(run_id)
                if approval and not approval.future.done():
                    manager.decide(run_id, approval.id, True)
                await asyncio.wait({task}, timeout=.01)
            await task
            return store.run(run_id)

        waiting = await send("Open " + url + " and read the title.")
        assert waiting["status"] == "needs_input"
        continuation = True
        result = await send(reply)
        assert result["status"] == "completed", result["error"]
        assert opens == ([url, url] if resume else [url])
        answer = store.session(session)["messages"][-1]["content"]
        assert answer == (observed if resume else replacement)
        assert any(e["type"] == "read_evidence" and e["data"]["confirmed"] for e in result["events"]) is resume

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_reply_can_supply_the_previously_missing_browser_or_issue_target():
    for pending, answer, expected_tool in [
        (ReadRecovery("browser result", app="querybench"), "http://localhost:8090/", "computer_open"),
        (ReadRecovery("GitHub issue"), "#23", "read_github_issue"),
    ]:
        messages = [{"role": "assistant", "_pending_read": pending.pending_request()},
                    {"role": "user", "content": answer}]
        restored = ReadRecovery.resume_after_input(messages, {expected_tool}, "")
        assert restored.reference == answer
        assert restored.routes == (expected_tool,)
