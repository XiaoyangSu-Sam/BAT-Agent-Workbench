import asyncio
import json

import pytest

from agent_harness.browser_testing import BROWSER_TOOLS, BrowserJob, BrowserTest, render_browser_report
from agent_harness.tests.test_slash_workflows import demo, wait_for_run
from agent_harness.tests.test_workbench import client_for
from agent_harness.errors import HarnessError


def test_edge_counts_visible_row_headers_and_skips_hidden_id_cells():
    playwright = pytest.importorskip("playwright.async_api")
    target = "http://127.0.0.1:9876/fixture"
    html = """<table aria-label="Results"><thead><tr><th>Id</th><th>Owner</th></tr></thead><tbody>
        <tr><td hidden>Hidden</td><th scope="row">T01</th><td>Riley</td></tr>
        <tr><td hidden>Hidden</td><td>T02</td><td>Casey</td></tr>
        </tbody></table>"""

    async def scenario():
        async with playwright.async_playwright() as engine:
            try:
                browser = await engine.chromium.launch(channel="msedge", headless=True)
            except playwright.Error:
                pytest.skip("Installed Edge is required to validate actual table observations.")
            async with browser:
                page = await browser.new_page()
                await page.route(target, lambda route: route.fulfill(status=200, content_type="text/html", body=html))
                await page.goto(target)
                job = BrowserJob(url=target, task="Check visible results.", checks=[
                    {"id": "empty", "kind": "row_count", "expected": 0, "region": "Results"},
                    {"id": "ids", "kind": "row_ids", "expected": ["T01", "T02"], "region": "Results"}])
                test = BrowserTest(job)
                test.page.page = page
                observation = await test.observe()
                assert test.check("empty", observation["id"])["actual"] == 2
                assert test.check("ids", observation["id"])["verdict"] == "passed"

    asyncio.run(scenario())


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


def test_team_coding_gets_failed_and_repaired_reports_for_the_same_scenario(settings):
    class FixturePage:
        def __init__(self, _url):
            pass

        async def observe(self):
            rows = [] if (settings.workspace / "fix.txt").exists() else [["T01"]]
            return {"controls": [], "regions": [{"name": "Results", "rows": rows, "complete": True}], "alerts": []}

        async def close(self):
            pass

    class TeamModel:
        def __init__(self, _):
            self.step = 0
            self.first_task = None

        async def complete(self, messages, schemas, emit, tools=True):
            self.step += 1
            if "Active agent: Testing Agent" in messages[0]["content"]:
                if self.step == 1:
                    assert len(messages) == 2
                    name, args = "browser_observe", {}
                elif self.step == 2:
                    record = json.loads(messages[-1]["content"])["result"]
                    name, args = "browser_check", {"check_id": "empty", "observation": record["id"]}
                else:
                    return {"role": "assistant", "content": "Observed."}
            else:
                scenario = next(message["content"].split()[-1] for message in reversed(messages) if message["role"] == "user")
                if self.step == 1:
                    name, args = "test_browser_scenario", {"scenario_id": scenario}
                elif self.step == 2:
                    failed = json.loads(messages[-1]["content"])["result"]
                    assert failed["verdict"] == "failed"
                    self.first_task = failed["task_id"]
                    name, args = "write_file", {"path":"fix.txt", "content":"Clear old rows."}
                elif self.step == 3:
                    name, args = "test_browser_scenario", {"scenario_id": scenario, "follow_up_of": self.first_task}
                else:
                    assert json.loads(messages[-1]["content"])["result"]["verdict"] == "passed"
                    return {"role": "assistant", "content": "The original case passed after the repair."}
            assert name in {schema["function"]["name"] for schema in schemas}
            return {"role": "assistant", "content": None, "tool_calls": [{"type":"function", "id": str(self.step),
                    "function": {"name": name, "arguments": json.dumps(args)}}]}

    with client_for(settings.root, TeamModel) as client:
        demo(client)
        client.app.state.manager.browser_page_factory = FixturePage
        team = client.post("/api/teams", json={"name":"Browser pilot", "role_ids":["coding"]}).json()
        coding = next(member["id"] for member in team["members"] if member["role_id"] == "coding")
        response = client.post("/api/browser-tests", json={"team_id": team["id"], "task":"Check empty results.",
            "url":"http://127.0.0.1:9876/", "checks":[{"id":"empty", "kind":"row_count", "expected":0}]})
        assert response.is_success, response.text
        approved = response.json()
        wait_for_run(client, approved["run_id"])
        run = client.post(f"/api/sessions/{coding}/runs", json={"prompt": "Check and repair scenario " + approved["scenario_id"]})
        assert run.is_success, run.text
        reports = [event["data"] for event in wait_for_run(client, run.json()["run_id"])["events"]
                   if event["type"] == "browser_report_returned"]
        assert [report["verdict"] for report in reports] == ["failed", "passed"]
        assert reports[0]["revision"] != reports[1]["revision"]
        assert all(report["scenario_id"] == approved["scenario_id"] for report in reports)
        assert all(client.get(report["download_url"]).is_success for report in reports)
