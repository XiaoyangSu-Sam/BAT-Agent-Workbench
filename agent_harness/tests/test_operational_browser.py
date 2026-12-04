import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from agent_harness.errors import HarnessError


def test_visible_browser_returns_fresh_results_and_saves_the_requested_file(tmp_path):
    pytest.importorskip("playwright.async_api")
    from agent_harness import operational_browser

    class QueryPage(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/export":
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", 'attachment; filename="fixture.csv"')
                content = b"count\r\n0\r\n"
            elif self.path == "/details":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                content = b'<title>Inventory details</title><a href="/query">Back to query</a>'
            elif self.path == "/query":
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
        try:
            try:
                status = await manager.open("query-chat", tmp_path, url)
            except HarnessError as exc:
                if "distribution 'msedge' is not found" in str(exc.__cause__):
                    pytest.skip("Installed Edge is required for the visible browser workflow.")
                raise
            assert status["state"] == "manual"
            assert manager.current("other-chat", tmp_path) is None
            assert manager.current("query-chat", tmp_path / "other") is None
            browser = manager.current("query-chat", tmp_path)
            with pytest.raises(HarnessError, match="control"):
                await browser.observe()
            await browser.resume()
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
            with pytest.raises(HarnessError, match="control"):
                await browser.observe()
            await browser.resume()
            with pytest.raises(HarnessError, match="fresh observation"):
                await browser.act(latest["id"], "navigate", ref(latest, "Back to query"))
        finally:
            await manager.close()
        assert manager.current("query-chat", tmp_path) is None

    with ThreadingHTTPServer(("127.0.0.1", 0), QueryPage) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(asyncio.wait_for(scenario(f"http://127.0.0.1:{server.server_port}/query"), timeout=45))
        finally:
            server.shutdown()
            thread.join()
