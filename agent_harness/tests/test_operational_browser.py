import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from jsonschema import Draft202012Validator

from agent_harness.errors import HarnessError


def test_browser_api_alias_and_separate_native_desktop_status(settings):
    from agent_harness.tests.test_workbench import client_for

    with client_for(settings.root) as client:
        session = client.post("/api/sessions", json={}).json()["id"]
        base = f"/api/sessions/{session}"
        assert client.get(base + "/browser-use").json() == {"state": "closed"}
        assert client.get(base + "/computer-use").json() == {"state": "closed"}
        assert client.get(base + "/desktop-use").json() == {
            "surface": "native_desktop", "available": False, "reason": "desktop_driver_unavailable"}
        assert client.get("/api/sessions/nonexistent/desktop-use").status_code != 200


def test_native_window_never_uses_an_unrelated_page_receipt():
    from agent_harness.runtime.read_recovery import ReadRecovery

    tools = {"computer_open", "computer_observe", "computer_act"}
    url = "http://localhost:8894/"
    for prompt in ("Click Save in the native Windows dialog.", "请点击系统文件对话框里的按钮。"):
        native = ReadRecovery.for_request(prompt, tools, url)
        assert native.kind == "native desktop" and not native.routes
        with pytest.raises(HarnessError, match="native window"):
            native.validate_target("computer_act", {}, url, {})
        assert not native.confirmed and "?" in native.failure()

    mixed = ReadRecovery.for_request(f"Open {url} and then click OK in the Windows file dialog.", {"computer_open"})
    assert mixed.followup() and mixed.read_fallback() == ("computer_open", {"url": url})
    mixed.validate_target("computer_open", {"url": url}, "", {})
    mixed.refresh(tools, url)
    mixed.record("computer_observe", {"ok": True, "result": {"url": url, "text": "ok"}}, browser_url=url)
    assert not mixed.confirmed and mixed.observed["computer_observe"] == "confirmed" and not mixed.read_fallback()
    assert mixed.pending_request() == {"kind": "native desktop"}
    def resume(answer):
        messages = [{"role": "assistant", "_pending_read": mixed.pending_request()},
                    {"role": "user", "content": answer, "_explicit_answer": True, "_input_answer": "previous-run"}]
        return ReadRecovery.resume_after_input(messages, tools, url)
    assert resume("continue").waiting_for_desktop
    assert resume("The native dialog now shows three matches.") is None
    with pytest.raises(HarnessError):
        mixed.validate_target("computer_open", {"url": "http://localhost:4444/"}, "", {})
    assert ReadRecovery.for_request(f"Read the page about native desktop applications at {url}", tools).kind == "browser result"
    assert ReadRecovery.for_request("Open Notepad from the CLI.", tools) is None
    assert ReadRecovery.for_request("Read notepad.txt in the workspace.", tools) is None


def test_chat_waits_for_native_result_instead_of_dispatching_an_unrequested_page(settings, skills):
    from agent_harness.tests.test_task_recovery import run_chat

    run, reply, _ = run_chat(settings, skills, "Click OK in the Windows file dialog.", [
        ("computer_open", {"url": "http://localhost:8901/"}), "Done.",
    ])
    assert run["status"] == "needs_input" and "native window" in reply and "?" in reply
    assert not any(e["type"] == "tool_started" and e["data"]["name"] == "computer_open" for e in run["events"])


def test_visible_browser_returns_fresh_results_and_saves_the_requested_file(tmp_path):
    pytest.importorskip("playwright.async_api")
    from agent_harness import operational_browser
    from agent_harness.browser_apps import LocalBrowserApps

    class QueryPage(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/start":
                self.send_response(302)
                self.send_header("Location", "/query?view=default")
                self.end_headers()
                return
            if path == "/export":
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", 'attachment; filename="fixture.csv"')
                content = b"count\r\n0\r\n"
            elif path == "/details":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                content = b'<title>Inventory details</title><a href="/query">Back to query</a>'
            elif path == "/query":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                content = b"""<!doctype html><title>Inventory preview</title>
                    <label for="filter">Filter</label><input id="filter">
                    <label for="source">Source</label><select id="source"><option>Archive</option><option>Current</option></select>
                    <button onclick="run()">Run</button><a href="/export" download>Export</a>
                    <a href="/details">Open details</a>
                    <table aria-label="Results"><tbody id="rows"><tr><td>A17</td><td>12</td></tr></tbody></table>
                    <script>
                    function run() {
                      document.querySelector('table').setAttribute('aria-busy', 'true');
                      setTimeout(() => {
                        const empty = document.querySelector('#filter').value === 'Missing' &&
                          document.querySelector('#source').value === 'Current';
                        if (empty) document.querySelector('#rows').replaceChildren();
                        document.querySelector('table').removeAttribute('aria-busy');
                      }, 400);
                    }
                    </script>"""
            else:
                self.send_error(404)
                return
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_):
            pass

    async def scenario(url):
        manager = operational_browser.OperationalBrowsers()
        (tmp_path / "config").mkdir()
        (tmp_path / "config" / "browser_apps.yaml").write_text(
            f"apps:\n  - name: inventory\n    url: {url}\n    cwd: .\n    args: [app.py]\n", encoding="utf-8"
        )
        apps = LocalBrowserApps(SimpleNamespace(root=tmp_path))
        registered = {}

        def add(name, description, properties, required, fn, kind):
            schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
            registered[name] = {"fn": fn, "description": description, "kind": kind, "schema": schema}
            return registered[name]

        tool = operational_browser.register_computer_open(add, manager, apps, "query-chat", tmp_path)
        assert tool["browser_app_urls"] == {"inventory": url}
        assert tool["kind"] == "browser_action" and "inventory" in tool["description"]
        schema = Draft202012Validator(tool["schema"])
        assert schema.is_valid({"app": "inventory"}) and schema.is_valid({"url": url})
        assert not schema.is_valid({}) and not schema.is_valid({"app": "inventory", "url": url})
        open_page = tool["fn"]
        try:
            try:
                status = await open_page(app="inventory")
            except HarnessError as exc:
                if "distribution 'msedge' is not found" in str(exc.__cause__):
                    pytest.skip("Installed Edge is required for the visible browser workflow.")
                raise
            query_url = url.removesuffix("start") + "query"
            assert status["state"] == "agent" and status["url"] == query_url
            assert manager.current("other-chat", tmp_path) is None
            assert manager.current("query-chat", tmp_path / "other") is None
            browser = manager.current("query-chat", tmp_path)
            assert browser.target_url == query_url + "?view=default"
            await browser.context.add_cookies([{"name": "fixture", "value": "kept", "url": url}])
            await browser.takeover()
            assert (await open_page(url=url))["state"] == "manual"
            assert manager.current("query-chat", tmp_path) is browser
            with pytest.raises(HarnessError, match="control"):
                await browser.observe()
            waiting = asyncio.create_task(browser.wait_for_agent())
            await asyncio.sleep(0)
            assert not waiting.done()
            await browser.resume()
            assert (await waiting)["state"] == "agent"
            view = await browser.observe()
            assert view["title"] == "Inventory preview"
            assert view["regions"][0]["rows"] == [["A17", "12"]]

            def ref(observation, label):
                return next(control["ref"] for control in observation["controls"] if control["label"] == label)

            latest = await browser.act(view["id"], "fill", ref(view, "Filter"), "Missing")
            with pytest.raises(HarnessError, match="fresh observation"):
                await browser.act(view["id"], "click", ref(view, "Run"))
            baseline = await browser.act(latest["id"], "select", ref(latest, "Source"), "Current")
            await browser.act(baseline["id"], "click", ref(baseline, "Run"))
            fresh = await browser.wait(baseline["id"], region="Results")
            assert fresh["changed"] and fresh["regions"][0]["rows"] == []
            saved = await browser.download(fresh["id"], ref(fresh, "Export"), "checked.csv")
            assert saved["path"] == "checked.csv" and saved["size"] == 10
            assert (tmp_path / "checked.csv").read_bytes() == b"count\r\n0\r\n"
            latest = await browser.observe()
            with pytest.raises(HarnessError, match="already exists"):
                await browser.download(latest["id"], ref(latest, "Export"), "checked.csv")
            navigate = {"observation": latest["id"], "action": "navigate", "element": ref(latest, "Open details")}
            preview = browser.approval_preview("computer_act", navigate)
            assert preview["destination"].endswith("/details")
            latest = await browser.act(**navigate)
            assert latest["title"] == "Inventory details"
            await browser.takeover()
            assert (await open_page(url=url))["url"].endswith("/details")
            with pytest.raises(HarnessError, match="control"):
                await browser.observe()
            await browser.resume()
            with pytest.raises(HarnessError, match="fresh observation"):
                await browser.act(latest["id"], "navigate", ref(latest, "Back to query"))
            assert (await open_page(url=url))["url"] == query_url
            assert manager.current("query-chat", tmp_path) is browser
            assert browser.target_url == query_url + "?view=default"
            assert any(cookie["name"] == "fixture" for cookie in await browser.context.cookies(url))
            await browser.takeover()
            waiting = asyncio.create_task(browser.wait_for_agent())
            await manager.stop("query-chat")
            with pytest.raises(HarnessError, match="stopped"):
                await waiting
            with pytest.raises(HarnessError, match="stopped"):
                await open_page(url=url)
            new_turn = operational_browser.register_computer_open(add, manager, apps, "query-chat", tmp_path)
            assert (await new_turn["fn"](url=url))["url"] == query_url
        finally:
            await manager.close()
        assert manager.current("query-chat", tmp_path) is None

    with ThreadingHTTPServer(("127.0.0.1", 0), QueryPage) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(asyncio.wait_for(scenario(f"http://127.0.0.1:{server.server_port}/start"), timeout=45))
        finally:
            server.shutdown()
            thread.join()
