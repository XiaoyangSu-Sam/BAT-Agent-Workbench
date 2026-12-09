import asyncio

import pytest

from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowser, OperationalBrowsers
from agent_harness.runtime.read_recovery import ReadRecovery


SITE = "https://example.invalid"
ISSUE = SITE + "/browse/OPS-17"
PAGE = SITE + "/wiki/spaces/OPS/pages/218/Release+guide"
PASSAGE = "The duty lead confirms the release window."


def test_authorized_reads_in_a_scoped_browser(tmp_path):
    playwright = pytest.importorskip("playwright.async_api")

    async def scenario():
        async with playwright.async_playwright() as engine:
            try:
                edge = await engine.chromium.launch(channel="msedge", headless=True)
            except playwright.Error as exc:
                if "distribution 'msedge' is not found" in str(exc):
                    pytest.skip("The browser fixture requires the installed Edge channel.")
                raise
            context = await edge.new_context()
            page = await context.new_page()
            signed_in = False
            responses = {
                "/login": (200, "<h1>Log in</h1><input type=password value=private>"),
                "/browse/OPS-17": (200, "<main><a>OPS-17</a><h1>Restore alerts</h1>"
                                       "<dl><dt>Status</dt><dd>In progress</dd></dl></main>"),
                "/wiki/spaces/OPS/pages/218/Release+guide": (200, "<main><h1>Release guide</h1><p>" + "A" * 6000 +
                    "</p><h2>Approval</h2><p hidden>Private draft</p><p>The duty <b>lead</b> confirms the release "
                    "<i>window</i>.</p>"
                    "<h2>Recovery</h2><p>Use the recovery copy.</p></main>"),
                "/browse/OPS-19": (200, "<main><h1>Access denied</h1></main>"),
                "/browse/OPS-20": (404, "<main><h1>Issue not found</h1></main>"),
                "/browse/OPS-21": (200, "<main><h1>Issue not found</h1>"
                                        "<p>It may have been deleted or you do not have permission to view it.</p></main>"),
                "/browse/OPS-22": (403, "<main><h1>Forbidden</h1></main>"),
                "/browse/OPS-23": (200, "<main><h1>Log in to continue</h1><form>"
                                        "<input type=email><button>Continue</button></form></main>"),
            }

            async def route(request):
                path = request.request.url.removeprefix(SITE)
                if path == "/browse/OPS-17" and not signed_in:
                    status, html = responses["/login"]
                elif path == "/wiki/x/short":
                    status, html = responses[PAGE.removeprefix(SITE)]
                    html += f'<script>history.replaceState(null, "", "{PAGE}")</script>'
                else:
                    status, html = responses[path]
                await request.fulfill(status=status, content_type="text/html", body=html)

            await context.route("**/*", route)

            def session(url):
                browser = OperationalBrowser("fixture", tmp_path, url)
                browser.context, browser.page = context, page
                return browser

            try:
                issue = session(ISSUE)
                await issue.navigate_entry(for_agent=True)
                assert issue.status()["state"] == "manual"
                with pytest.raises(HarnessError):
                    await issue.observe()
                signed_in = True
                await page.goto(SITE + "/browse/OPS-19")
                await issue.resume()
                observed = await issue.observe()
                assert observed["url"] == ISSUE
                assert observed["jira_issue"] == {"key": "OPS-17", "title": "Restore alerts", "status": "In progress"}
                assert issue.status()["read_only"]
                login = session(SITE + "/browse/OPS-23")
                await login.navigate_entry(for_agent=True)
                assert login.status()["state"] == "manual"
                responses["/browse/OPS-23"] = (403, "<h1>Restricted</h1>")
                await page.goto(SITE + "/browse/OPS-23")
                assert (await login.resume())["state"] == "agent"
                with pytest.raises(HarnessError) as denied:
                    await login.observe()
                assert denied.value.code == "browser_access_denied"

                wiki = session(SITE + "/wiki/x/short")
                await wiki.navigate_entry(for_agent=True)
                view = await wiki.observe(heading="Approval")
                assert view["url"] == PAGE
                assert view["section"] == {"title": "Release guide", "heading": "Approval", "passage": PASSAGE}
                assert "Private draft" not in str(view)
                assert (await wiki.observe(heading="Absent")).get("section") is None
                await page.locator("main").evaluate("""main => main.insertAdjacentHTML('beforeend',
                    '<h2>Fallback</h2><h3>Approval</h3><p>Call the backup lead.</p>')""")
                duplicates = await wiki.observe(heading="Approval")
                assert duplicates["section_matches"] == 2 and not duplicates.get("section")
                assert (await wiki.observe(heading="Fallback > Approval"))["section"]["passage"] == "Call the backup lead."

                for key, code in (("19", "browser_access_denied"), ("20", "browser_item_not_found"),
                                  ("21", "browser_item_unavailable"), ("22", "browser_access_denied")):
                    target = session(SITE + "/browse/OPS-" + key)
                    with pytest.raises(HarnessError) as caught:
                        await target.navigate_entry(for_agent=True)
                        await target.observe()
                    assert caught.value.code == code
            finally:
                await edge.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("url,wording,fields,expected", [
    (ISSUE, "Read this Jira issue and report its status", {"jira_issue": {
        "key": "OPS-17", "title": "Restore alerts", "status": "In progress"}}, "In progress"),
    (PAGE, 'Read the Confluence passage under the heading "Approval"', {"section": {
        "title": "Release guide", "heading": "Approval", "passage": PASSAGE}}, PASSAGE),
])
def test_only_matching_read_evidence_confirms_the_item(url, wording, fields, expected):
    prompt = f"{wording} at {url}"
    recovery = ReadRecovery.for_request(prompt, {"computer_observe"}, url)
    for result in ({"url": url, "title": "Loading"}, {"url": url, "text": "Other fields"}):
        recovery.record("computer_observe", {"ok": True, "result": result}, browser_url=url)
        assert not recovery.confirmed
    if "section" in fields:
        other = {"url": url, "section": {**fields["section"], "heading": "Other"}}
        recovery.record("computer_observe", {"ok": True, "result": other}, browser_url=url)
        assert not recovery.confirmed
    recovery.record("computer_observe", {"ok": True, "result": {"url": url, **fields}}, browser_url=url)
    assert recovery.confirmed
    reply = recovery.answer_with_source("")
    assert expected in reply and url in reply


@pytest.mark.parametrize("mode,url,wording,receipt,required", [
    ("json", ISSUE, f"请读取 Jira 工单 {ISSUE}，返回编号、标题、状态和链接。", {"jira_issue": {
        "key": "OPS-17", "title": "Restore alerts", "status": "In progress"}}, ["OPS-17", "Restore alerts", "In progress"]),
    ("native", PAGE, f'Quote the passage under the heading "Approval" at {PAGE}.', {"section": {
        "title": "Release guide", "heading": "Approval", "passage": PASSAGE}}, ["Release guide", PASSAGE]),
])
def test_chat_recovers_from_premature_finish_to_read_and_cite_item(settings, skills, monkeypatch,
                                                                   mode, url, wording, receipt, required):
    from agent_harness.tests.test_task_recovery import run_chat
    pytest.importorskip("playwright.async_api")
    monkeypatch.setattr(OperationalBrowsers, "uses_work_edge", lambda self, url: False)
    async def serve_fixture(self, route):
        if route.request.url != url:
            await route.abort()
            return
        if item := receipt.get("jira_issue"):
            html = f"<main><a>{item['key']}</a><h1>{item['title']}</h1><dl><dt>Status</dt><dd>{item['status']}</dd></dl></main>"
        else:
            section = receipt["section"]
            html = f"<main><h1>{section['title']}</h1><h2>{section['heading']}</h2><p>{section['passage']}</p></main>"
        await route.fulfill(status=200, content_type="text/html", body=html)

    monkeypatch.setattr(OperationalBrowser, "route_request", serve_fixture)
    steps = [("computer_open", {"url": url}), ("computer_observe", {}), "Done."]
    run, reply, _ = run_chat(settings, skills, wording, steps, mode=mode)
    if any("installed Microsoft Edge channel could not be found" in event["data"].get("error", {}).get("message", "")
           for event in run["events"] if event["type"] == "tool_result"):
        pytest.skip("The browser fixture requires the installed Edge channel.")
    assert run["status"] == "completed", (run.get("error"), reply)
    assert all(field in reply for field in [url, *required])
    assert any(event["type"] == "read_evidence" and event["data"]["confirmed"] for event in run["events"])


def test_legacy_confluence_link_keeps_only_its_page_identity():
    from agent_harness.operational_browser import _shown_url
    url = SITE + "/pages/viewpage.action"
    assert _shown_url(url + "?ticket=private&pageId=218#state") == url + "?pageId=218"


def test_section_verification_uses_item_id_heading_and_the_operator_correction():
    tools = {"computer_open", "computer_observe"}
    old = SITE + "/pages/viewpage.action?pageId=218"
    recovery = ReadRecovery.for_request(f"Read {old} and quote the passage under Release Approval.", tools, PAGE)
    assert recovery.routes == ("computer_observe",)
    assert not recovery.matches_browser(PAGE.replace("218", "219"))
    other = "https://other.invalid/wiki/spaces/OPS/pages/218"
    assert not recovery.matches_browser(other)
    receipt = {"url": PAGE, "section": {"title": "Guide", "heading": "Approval", "passage": PASSAGE}}
    recovery.record("computer_observe", {"ok": True, "result": receipt}, {"heading": "Approval"}, browser_url=PAGE)
    assert not recovery.confirmed
    recovery.record("computer_observe", {"ok": True, "result": {"url": PAGE, "section_matches": 0}},
                    {"heading": "Release Approval"}, browser_url=PAGE)
    assert "?" in recovery.failure()
    messages = [{"role": "assistant", "_pending_read": recovery.pending_request()},
                {"role": "user", "content": "Fallback > Approval", "_explicit_answer": True, "_input_answer": {"run_id": "one"}}]
    resumed = ReadRecovery.resume_after_input(messages, tools, PAGE)
    assert resumed.heading == "Fallback > Approval" and resumed.expected_url == old
    unrelated = ReadRecovery.for_request("Read the section under Foods at https://example.invalid/wiki/Pear", tools)
    assert unrelated.kind == "browser result"
    issue = ReadRecovery.for_request(f"What is the status of Jira issue #17 at {ISSUE}?", tools)
    assert issue.kind == "browser Jira issue" and issue.reference == ISSUE


def test_chat_reports_the_observed_access_barrier_and_stops(settings, skills, monkeypatch):
    from agent_harness.tests.test_task_recovery import run_chat
    monkeypatch.setattr(OperationalBrowsers, "uses_work_edge", lambda self, url: False)

    async def denied(self, *, for_agent):
        raise HarnessError("browser_access_denied", "The approved page denied access (HTTP 403).", "browser")

    monkeypatch.setattr(OperationalBrowser, "open", denied)
    run, reply, _ = run_chat(settings, skills, f"Read the Jira issue at {ISSUE}.", [
        ("computer_open", {"url": ISSUE}), ("list_files", {}), "The issue is resolved."])
    assert run["status"] == "blocked" and "denied access (HTTP 403)" in reply
    assert [e["data"]["name"] for e in run["events"] if e["type"] == "tool_started"] == ["computer_open"]


@pytest.mark.parametrize("url,wording,item", [
    (ISSUE, "Read the Jira issue", {"jira_issue": {"key": "OPS-17", "title": "Backlog", "status": "Open",
                                                 "description_state": "empty"}}),
    (SITE + "/wiki/x/short", 'Read the Confluence section "Approval"', {
        "section": {"title": "Home", "heading": "Approval", "passage": PASSAGE}}),
])
def test_item_link_cannot_be_verified_by_dashboard_content(url, wording, item):
    recovery = ReadRecovery.for_request(f"{wording} at {url}", {"computer_observe"}, url)
    recovery.record("computer_observe", {"ok": True, "result": {"url": SITE + "/dashboard", **item}},
                    {"heading": "Approval"}, browser_url=url)
    assert not recovery.confirmed
    assert "landing" in recovery.failure()
    canonical = ISSUE if "jira_issue" in item else PAGE
    recovery.record("computer_observe", {"ok": True, "result": {"url": canonical, **item}},
                    {"heading": "Approval"}, browser_url=url)
    assert recovery.confirmed and canonical in recovery.answer_with_source("")


@pytest.mark.parametrize("prompt,active,target,heading", [
    (f"请读取 Jira 工单 {ISSUE}，返回状态和链接。", "", ISSUE, ""),
    (f"Quote the passage under the heading Approval at {PAGE}.", "", PAGE, "Approval"),
    ("Read the current Jira issue and return its key, title, and status.", ISSUE, ISSUE, ""),
    ("What is this issue?", ISSUE, ISSUE, ""),
    ("请查看当前 Confluence 页面中「审批」章节下的段落。", PAGE, PAGE, "审批"),
    ("请摘录当前页面“发布条件”下的一段，并附上链接。", PAGE, PAGE, "发布条件"),
    ("Get the passage under Release Approval on the current Confluence page.", PAGE, PAGE, "Release Approval"),
])
def test_natural_atlassian_read_binds_the_requested_or_current_item(prompt, active, target, heading):
    tools = {"computer_open", "computer_observe", "read_github_issue"}
    request = ReadRecovery.for_request(prompt, tools, active)
    assert request and request.kind == ("browser Jira issue" if target == ISSUE else "browser Confluence section")
    assert request.expected_url == target and request.heading == heading


def test_current_jira_page_preserves_an_explicit_github_selection():
    tools = {"computer_open", "computer_observe", "read_github_issue"}
    active_issue = ReadRecovery.for_request("What is this issue?", tools, ISSUE,
                                            issue_reference="https://github.com/example/project/issues/7")
    assert active_issue.kind == "GitHub issue" and active_issue.issue_number == 7


def test_content_question_needs_the_observed_description():
    tools = {"computer_open", "computer_observe"}
    request = ReadRecovery.for_request("请帮我看一下这个 ticket 里面写了什么？", tools, ISSUE)
    assert request.kind == "browser Jira issue" and request.expected_url == ISSUE
    item = {"key": "OPS-17", "title": "Restore alerts", "status": "Open"}
    receipt = {"ok": True, "result": {"url": ISSUE, "jira_issue": item}}
    request.record("computer_observe", receipt, browser_url=ISSUE)
    assert not request.confirmed
    item.update(description_state="present", description="Alert routing moved to the standby queue.")
    request.record("computer_observe", receipt, browser_url=ISSUE)
    assert request.confirmed
    assert "standby queue" in request.answer_with_source("OPS-17 is open.")


def test_jira_sign_in_continues_once_in_the_original_chat(settings, skills):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from agent_harness.tests.test_goals import make_manager

    pytest.importorskip("playwright.async_api")
    description = "Alert routing moved to the standby queue."
    signed_in = False

    class JiraPage(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/browse/OPS-17" and not signed_in:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
                return
            pages = {
                "/login": "<h1>Sign in</h1><input type=password>",
                "/dashboard": "<h1>Welcome</h1>",
                "/browse/OPS-17": f"""<main><a>OPS-17</a><h1>Restore alerts</h1><h2>Description</h2>
                    <div id="description-val" aria-busy="true"></div>
                    <script>setTimeout(() => {{
                        const field = document.querySelector('#description-val');
                        field.textContent = '{description}';
                        field.removeAttribute('aria-busy');
                    }}, 450);</script></main>""",
            }
            if self.path not in pages:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(pages[self.path].encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), JiraPage)
    site = f"http://127.0.0.1:{server.server_port}"
    issue = site + "/browse/OPS-17"
    objective = f"请帮我看一下这个 ticket 里面写了什么？ {issue}"

    async def scenario():
        nonlocal signed_in
        model_calls = 0

        async def reply(messages, names, config):
            nonlocal model_calls
            model_calls += 1
            return {"role": "assistant", "content": "Should I use Browser Use for the Jira ticket?" if model_calls == 1 else "Done."}

        manager = make_manager(settings, skills, reply)
        sid = manager.create_session()["id"]

        async def wait(run):
            await asyncio.wait_for(manager.tasks[run], 20)
            return manager.run(run)

        try:
            first = manager.start(sid, objective)
            assert (await wait(first))["status"] == "needs_input"
            consent = manager.supplement(sid, first, "jira-ok", "OK, use Browser Use")["run_id"]
            ready = await wait(consent)
            if "installed Microsoft Edge channel could not be found" in str(ready.get("error")):
                pytest.skip("The browser fixture requires the installed Edge channel.")
            assert ready["status"] == "needs_input", ready.get("error")
            pending = manager.pending_input(manager.store.session(sid))
            assert pending["objective"] == objective and pending["browser_read"]["action"] == "sign_in"
            assert model_calls == 1

            early = manager.return_to_browser_read(sid, consent)
            assert (await wait(early))["status"] == "needs_input"
            assert manager.return_to_browser_read(sid, consent) == early
            assert model_calls == 1

            browser = manager.operational_browsers.current(sid, settings.workspace)
            signed_in = True
            await browser.page.goto(site + "/dashboard")
            async with asyncio.timeout(5):
                while not browser.status().get("sign_in_ready"):
                    await asyncio.sleep(.1)
            resumed = manager.supplement(sid, early, "jira-proceed", "proceed")["run_id"]
            assert manager.return_to_browser_read(sid, early) == resumed
            assert (await wait(resumed))["status"] == "completed"
            final = manager.store.session(sid)["messages"][-1]["content"]
            assert description in final and issue in final
            assert model_calls == 2
        finally:
            await manager.close()

    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_chinese_source_and_heading_corrections_are_applied_independently():
    tools = {"computer_open", "computer_observe"}
    source = ReadRecovery.for_request(f'Quote the section "Approval" at {PAGE}', tools)
    different = PAGE.replace("218", "219")
    corrected = source.corrected_target(f"请改用这个链接：{different}。", tools, PAGE)
    assert corrected and corrected.expected_url == different and corrected.heading == "Approval"
    corrected = corrected.corrected_target("把标题改成「发布条件」。", tools, PAGE)
    assert corrected and corrected.heading == "发布条件" and corrected.expected_url == different
