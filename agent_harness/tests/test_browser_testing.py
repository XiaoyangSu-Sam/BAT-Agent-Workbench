import asyncio
import json

import pytest

from agent_harness.browser_testing import BROWSER_TOOLS, BrowserJob, BrowserTest, render_browser_report
from agent_harness.tests.test_slash_workflows import demo, wait_for_run
from agent_harness.tests.test_workbench import client_for
from agent_harness.errors import HarnessError


@pytest.mark.parametrize("remaining", [[], [["T01"], ["T02"]]])
def test_report_uses_the_observed_result_and_rejects_stale_action_references(remaining):
    class FixturePage:
        def __init__(self, _url):
            self.current = [["T01"], ["T02"]]

        async def observe(self):
            return {"controls": [{"ref": 1, "label": "Run"}], "regions": [{"name": "Results", "rows": self.current,
                    "complete": True}], "alerts": []}

        async def act(self, *_):
            self.current = remaining

        async def close(self):
            pass

    async def scenario():
        job = BrowserJob(url="http://127.0.0.1:9876/query", task="Check that an empty query clears results.",
                         checks=[{"id": "clears", "kind": "row_count", "expected": 0, "region": "Results"}])
        test = BrowserTest(job, FixturePage)
        view = await test.observe()
        updated = await test.act(view["id"], "click", element=1)
        with pytest.raises(HarnessError, match="fresh observation"):
            await test.act(view["id"], "click", element=1)
        result = test.check("clears", updated["id"])
        assert result["actual"] == len(remaining)
        report = test.report()
        assert report["verdict"] == ("failed" if remaining else "passed")
        assert "Results" in render_browser_report(report)
        await test.close()

    asyncio.run(scenario())


def test_browser_role_reports_through_the_workbench_without_source_tools(settings):
    class FixturePage:
        def __init__(self, _url):
            pass

        async def observe(self):
            return {"controls": [], "regions": [{"name": "Results", "rows": [["T01"]], "complete": True}], "alerts": []}

        async def close(self):
            pass

    class Tester:
        def __init__(self, _):
            self.step = 0

        async def complete(self, messages, schemas, emit, tools=True):
            assert {item["function"]["name"] for item in schemas} == BROWSER_TOOLS
            self.step += 1
            if self.step == 1:
                action, args = "browser_observe", {}
            elif self.step == 2:
                observation = json.loads(messages[-1]["content"])["result"]["id"]
                action, args = "browser_check", {"check_id": "fixture", "observation": observation}
            else:
                return {"role": "assistant", "content": "All tests passed."}
            return {"role": "assistant", "content": None, "tool_calls": [{"type":"function", "id": str(self.step),
                    "function": {"name": action, "arguments": json.dumps(args)}}]}

    with client_for(settings.root, Tester) as client:
        demo(client)
        client.app.state.manager.browser_page_factory = FixturePage
        job = {"task": "Check the fixture results.", "checks": [{"id":"fixture", "kind":"row_count", "expected":0}]}
        assert client.post("/api/browser-tests", json={**job, "url": "https://example.com/"}).status_code == 422
        response = client.post("/api/browser-tests", json={**job, "url": "http://127.0.0.1:9876/"})
        assert response.is_success, response.text
        run_id = response.json()["run_id"]
        run = wait_for_run(client, run_id)
        final = next(event["data"] for event in run["events"] if event["data"].get("request_downloads"))
        assert "Browser test · Failed" in final["content"] and "All tests passed" not in final["content"]
        report = client.get(final["request_downloads"][0])
        assert report.is_success and "Testing Agent · Failed" in report.text and "<td>1</td><td>failed</td>" in report.text
