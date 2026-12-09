"""Run the same scoped browser session in a trusted, separately configured Python."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    # Isolated Python ignores the working directory. Load only the installed host implementation.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowser, _blocked, _stopped
from agent_harness.runtime.processes import child_environment, stop_tree


def _line(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


class WorkerBrowser(OperationalBrowser):
    """Host-side session. Only one scoped browser operation can be in flight."""

    def __init__(self, session_id, workspace, url, python, missing_module, *, source="configured_execution_python"):
        super().__init__(session_id, workspace, url)
        self.runtime_source = source
        self.python, self.missing_module = python, missing_module
        self.process = self.receiver = self.pending = None
        self._target = url
        self._status = {"state": "opening", "url": self.url, "read_only": not self.local}

    @property
    def target_url(self):
        return self._target

    def status(self):
        result = dict(self._status)
        result["runtime"] = {"source": self.runtime_source, "interpreter": self.python,
                             "server_missing_module": self.missing_module}
        if self.closed or (self.process and self.process.returncode is not None):
            result["state"] = "closed"
        return result

    async def open(self, *, for_agent=False):
        options = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
        script = Path(__file__).resolve()
        context = (f"Agent Lab's Python {sys.executable} could not import Playwright ({self.missing_module}). "
                   f"Configured browser runtime: {self.python}. ")
        try:
            self.process = await asyncio.create_subprocess_exec(
                self.python, "-I", "-B", "-u", str(script), cwd=script.parent,
                env=child_environment(), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=1024 * 1024, **options)
        except (OSError, ValueError) as exc:
            raise HarnessError("computer_use_blocked", context + "The configured Python could not start. Which approved interpreter should be used?",
                               "browser", reason="browser_worker_start_failed", interpreter=self.python) from exc
        self.receiver = asyncio.create_task(self.receive())
        try:
            await self.call("open", {"session_id": self.session_id, "workspace": str(self.workspace),
                                     "url": self.entry_url, "for_agent": for_agent})
        except HarnessError as exc:
            raise HarnessError(exc.code, context + exc.message, exc.stage, **exc.details) from exc

    async def receive(self):
        try:
            while line := await self.process.stdout.readline():
                message = json.loads(line)
                self._status, self._target = message["status"], message["target"]
                self.entry_landing_url = message.get("landing", "")
                state = self._status["state"]
                if state in {"closed", "agent"}:
                    self.control_changed.set()
                else:
                    self.control_changed.clear()
                if state == "closed":
                    self.process.stdin.close()
                if "event" in message:
                    self.latest = None
                elif self.pending is not None and not self.pending.done():
                    self.pending.set_result(message)
        except (OSError, ValueError, KeyError):
            pass
        finally:
            self.process.stdin.close()
            self._status["state"] = "closed"
            self.control_changed.set()
            if self.pending is not None and not self.pending.done():
                self.pending.set_result(None)

    def interrupted(self, method):
        if method == "open":
            return HarnessError("computer_use_blocked", f"The browser worker in {self.python} stopped before opening the page.",
                                "browser", reason="browser_worker_start_failed", interpreter=self.python)
        if method in {"act", "download"}:
            return HarnessError("computer_outcome_unknown",
                "The browser worker stopped responding during an action. Check the page or workspace result before retrying.",
                "browser")
        return _blocked("The configured browser worker stopped responding. Can the operator verify its approved Python installation?")

    async def call(self, method, args):
        async with self.operation:
            if self.closed:
                raise _stopped()
            if self.receiver.done():
                raise self.interrupted(method)
            self.pending = asyncio.get_running_loop().create_future()
            try:
                async with asyncio.timeout(65):
                    self.process.stdin.write(_line({"method": method, "args": args}))
                    await self.process.stdin.drain()
                    response = await self.pending
            except asyncio.CancelledError:
                # An in-flight action may already have been delivered. Stop the worker before reuse.
                await self.close()
                raise
            except (OSError, TimeoutError) as exc:
                await self.close()
                raise self.interrupted(method) from exc
            finally:
                self.pending = None
            if response is None:
                raise self.interrupted(method)
            if err := response.get("error"):
                raise HarnessError(**err)
            value = response["result"]
            if isinstance(value, dict) and "controls" in value:
                self.latest = value
            elif method in {"takeover", "resume", "download"}:
                self.latest = None
            return value

    async def observe(self, heading=None, jira_fields=()):
        return await self.call("observe", {"heading": heading, "jira_fields": jira_fields})

    async def reopen(self):
        return await self.call("reopen", {})

    async def act(self, observation, action, element, value=None):
        return await self.call("act", dict(observation=observation, action=action, element=element, value=value))

    async def wait(self, observation, region=None, timeout_ms=6000):
        return await self.call("wait", dict(observation=observation, region=region, timeout_ms=timeout_ms))

    async def download(self, observation, element, path):
        return await self.call("download", dict(observation=observation, element=element, path=path))

    async def takeover(self):
        return await self.call("takeover", {})

    async def resume(self):
        return await self.call("resume", {})

    async def watch_sign_in(self):
        return await self.call("watch_sign_in", {})

    async def stop_sign_in_watch(self):
        return await self.call("stop_sign_in_watch", {})

    async def close(self):
        if self.closed:
            return
        self.closed = True
        self.control_changed.set()
        if self.process:
            self.process.stdin.close()
            if self.pending or (self.receiver and self.receiver.done() and self.process.returncode is None):
                await stop_tree(self.process)
            else:
                try:
                    await asyncio.wait_for(self.process.wait(), timeout=5)
                except TimeoutError:
                    await stop_tree(self.process)
            if self.receiver:
                await self.receiver
        if self.startup and self.startup is not asyncio.current_task() and not self.startup.done():
            self.startup.cancel()
            await asyncio.gather(self.startup, return_exceptions=True)


async def serve():
    def send(message):
        sys.stdout.buffer.write(_line({**message, "status": browser.status(), "target": browser.target_url,
                                      "landing": browser.entry_landing_url}))
        sys.stdout.buffer.flush()

    class Session(OperationalBrowser):
        def sign_in_changed(self):
            send({"event": "sign_in"})

        def on_navigation(self, frame):
            super().on_navigation(frame)
            if frame == self.page.main_frame:
                send({"event": "navigation"})

        async def on_page_close(self, page):
            await super().on_page_close(page)
            send({"event": "closed"})

    browser = None
    methods = {"observe", "act", "wait", "download", "reopen", "takeover", "resume",
               "watch_sign_in", "stop_sign_in_watch"}
    try:
        while packet := await asyncio.to_thread(sys.stdin.buffer.readline):
            request = json.loads(packet)
            method, args = request["method"], request["args"]
            try:
                if method == "open" and browser is None:
                    for_agent = args.pop("for_agent")
                    browser = Session(**args)
                    await browser.open(for_agent=for_agent)
                    result = browser.status()
                elif browser is not None and method in methods:
                    result = await getattr(browser, method)(**args)
                else:
                    raise _blocked("Unknown browser worker operation.")
                send({"result": result})
            except HarnessError as exc:
                send({"error": exc.as_dict()})
            except Exception as exc:
                send({"error": _blocked(f"Browser operation failed ({type(exc).__name__}).").as_dict()})
    finally:
        if browser is not None:
            with suppress(Exception):
                await browser.close()


if __name__ == "__main__":
    asyncio.run(serve())
