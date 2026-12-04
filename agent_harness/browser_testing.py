"""Run-scoped browser acceptance checks over a local synthetic test page."""
from contextlib import AsyncExitStack
from html import escape
import json
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .errors import HarnessError


BROWSER_TOOLS = {"browser_freeze_checks", "browser_observe", "browser_act", "browser_check"}
KEYS = {"Tab", "Enter", "Escape", "ArrowDown", "ArrowUp", "Backspace", "Control+A"}
CONTROL_SELECTOR = 'button,a[href],input:not([type=file]),textarea,select,[role=button],[contenteditable=true]'


def _origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def _blocked(message):
    return HarnessError("browser_test_blocked", message, "browser")


async def observe_controls(page, describe, selector=CONTROL_SELECTOR):
    nodes = await page.query_selector_all(selector)
    handles, controls = {}, []
    for node in nodes[:48]:
        if not await node.is_visible():
            continue
        description = await describe(node)
        if description is None:
            continue
        ref = len(controls) + 1
        handles[ref] = node
        controls.append({"ref": ref, **description})
    return handles, controls, len(nodes) > 48


async def describe_test_control(node):
    label = await node.evaluate("node => node.getAttribute('aria-label') || node.labels?.[0]?.textContent || "
                                "node.getAttribute('placeholder') || node.textContent || node.tagName")
    return {"label": label.strip()[:100], "enabled": await node.is_enabled()}


async def observe_tables(page, *, include_editable=True):
    return await page.evaluate("""includeEditable => {
        const visible = node => !!node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
        const editable = 'input,textarea,select,[contenteditable]';
        const text = node => (!includeEditable && (node.closest(editable) || node.querySelector(editable))
            ? '' : node.innerText || '').trim().slice(0, 200);
        const tableSelector = 'table,[role=grid],[role=table]';
        const rowSelector = 'tr,[role=row]';
        const cellSelector = 'th,td,[role=cell],[role=gridcell],[role=rowheader],[role=columnheader]';
        let remaining = 6000;
        const regions = [...document.querySelectorAll(tableSelector)].filter(visible).slice(0, 4).map(table => {
            const observed = [];
            let complete = !table.closest('[aria-busy=true]');
            for (const row of table.querySelectorAll(rowSelector)) {
                const section = row.closest('thead,tfoot');
                if (row.closest(tableSelector) !== table || section?.closest(tableSelector) === table) continue;
                const data = [...row.querySelectorAll(cellSelector)].filter(cell => cell.closest(rowSelector) === row &&
                    visible(cell) && !cell.matches('th[scope=col],th[scope=colgroup],[role=columnheader]'));
                if (!data.length) continue;
                if (data.every(cell => cell.matches('th:not([scope]):not([role])'))) {
                    complete = false;
                    continue;
                }
                const cells = data.slice(0, 6).map(text);
                const size = JSON.stringify(cells).length;
                if (size > remaining || observed.length >= 200) {
                    complete = false;
                    break;
                }
                remaining -= size;
                observed.push(cells);
            }
            const headers = includeEditable ? {} : {headers: [...table.querySelectorAll(
                'thead th,th[scope=col],[role=columnheader]')].filter(cell => cell.closest(tableSelector) === table &&
                visible(cell)).slice(0, 6).map(text)};
            return {name: (table.getAttribute('aria-label') || table.caption?.innerText || '').trim().slice(0, 120), ...headers,
                rows: observed, complete};
        });
        const alerts = [...document.querySelectorAll('[role=alert]')].filter(visible).slice(0, 12).map(text).filter(Boolean);
        return {regions, alerts};
    }""", include_editable)


async def perform_control_action(node, action, value):
    if action == "click":
        await node.click()
    elif action == "type":
        await node.fill(value)
    elif action == "select":
        await node.select_option(label=value)
    elif action == "press":
        await node.press(value)


class BrowserCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=100)
    kind: Literal["row_count", "row_ids", "visible_alert"]
    expected: int | list[str] | bool
    region: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def expected_type(self):
        types = {"row_count": int, "row_ids": list, "visible_alert": bool}
        if type(self.expected) is not types[self.kind]:
            raise ValueError("Choose an expected value that matches the check type.")
        if self.kind == "row_count" and not 0 <= self.expected <= 200:
            raise ValueError("The expected row count must be between 0 and 200.")
        if self.kind == "row_ids" and (len(self.expected) > 200 or any(len(value) > 200 for value in self.expected)):
            raise ValueError("Supply up to 200 short expected row IDs.")
        return self


class BrowserJob(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str = Field(min_length=1, max_length=1500)
    task: str = Field(min_length=1, max_length=8000)
    persona: str = Field(default="", max_length=160)
    checks: list[BrowserCheck] = Field(default_factory=list, max_length=20)
    inputs: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("url")
    @classmethod
    def local_target(cls, value):
        parts = urlsplit(value)
        scheme, host, port = _origin(value)
        if (scheme not in {"http", "https"} or host not in {"localhost", "127.0.0.1", "::1"}
                or parts.username is not None or parts.password is not None or parts.port == 0 or port > 65535):
            raise ValueError("Use an HTTP or HTTPS URL for the local synthetic test application.")
        return value

    @model_validator(mode="after")
    def bounds(self):
        if len({check.id for check in self.checks}) != len(self.checks):
            raise ValueError("Give each check a unique ID.")
        if sum(len(value) for value in self.inputs) > 12000:
            raise ValueError("Keep the combined test inputs below 12,000 characters.")
        return self


class EdgeTestPage:
    def __init__(self, url):
        self.url, self.origin = url, _origin(url)
        self.stack = AsyncExitStack()
        self.page = None
        self.controls = {}

    async def open(self):
        try:
            from playwright.async_api import Error, async_playwright
        except ImportError as exc:
            raise _blocked("The optional Playwright browser dependency is unavailable.") from exc
        try:
            engine = await self.stack.enter_async_context(async_playwright())
            browser = await engine.chromium.launch(channel="msedge", headless=False)
            self.stack.push_async_callback(browser.close)
            context = await browser.new_context(accept_downloads=False, service_workers="block")
            self.stack.push_async_callback(context.close)

            async def route_request(route):
                if _origin(route.request.url) == self.origin and route.request.redirected_from is None:
                    # Prevent a response redirect from escaping the checked origin.
                    response = await route.fetch(max_redirects=0, timeout=10000)
                    if 300 <= response.status < 400:
                        await route.abort()
                    else:
                        await route.fulfill(response=response)
                else:
                    await route.abort()

            async def close_socket(socket):
                await socket.close()

            await context.route("**/*", route_request)
            await context.route_web_socket("**/*", close_socket)
            self.page = await context.new_page()
            self.page.on("popup", lambda popup: popup.close())
            self.page.set_default_timeout(2500)
            response = await self.page.goto(self.url, wait_until="domcontentloaded", timeout=10000)
            if response is None or response.status >= 400:
                raise _blocked("The local target page did not respond successfully.")
        except (Error, NotImplementedError) as exc:
            raise _blocked("Could not open the local test target in the installed Edge browser.") from exc

    async def observe(self):
        if self.page is None:
            await self.open()
        if self.page.is_closed() or _origin(self.page.url) != self.origin:
            raise _blocked("The test page is outside the approved origin or was closed.")
        if await self.page.locator('input[type="password"],input[autocomplete="one-time-code"]').count():
            raise _blocked("The test page requires sign-in. Use a prepared synthetic test page.")
        self.controls, controls, truncated = await observe_controls(self.page, describe_test_control)
        return {**await observe_tables(self.page), "controls": controls, "controls_truncated": truncated}

    async def act(self, action, element, value):
        if action == "scroll":
            await self.page.mouse.wheel(0, 600)
            return
        node = self.controls.get(element)
        if node is None or not await node.is_visible() or not await node.is_enabled():
            raise _blocked("The control is no longer available. Request a fresh observation.")
        await perform_control_action(node, action, value)

    async def close(self):
        await self.stack.aclose()


class BrowserTest:
    def __init__(self, job, factory=EdgeTestPage):
        self.job = job
        self.page = factory(job.url)
        self.latest = None
        self.observations = 0
        self.evidence = {}
        self.actions = []
        self.checks = tuple(job.checks)

    def freeze_checks(self, checks):
        if self.checks or self.actions:
            raise _blocked("The test expectations are already fixed for this run.")
        try:
            approved = tuple(BrowserCheck.model_validate(item) for item in checks)
        except ValueError as exc:
            raise _blocked("Use a supported, explicit test expectation.") from exc
        if not 1 <= len(approved) <= 20 or len({check.id for check in approved}) != len(approved):
            raise _blocked("Give each of the test expectations a unique ID.")
        self.checks = approved
        return {"checks": [check.model_dump() for check in self.checks]}

    async def observe(self):
        if self.observations >= 40:
            raise _blocked("The browser observation limit was reached.")
        try:
            snapshot = await self.page.observe()
        except HarnessError:
            raise
        except Exception as exc:
            raise _blocked("The local test page could not be observed.") from exc
        self.observations += 1
        self.latest = {"id": self.observations, **snapshot}
        return self.latest

    async def act(self, observation, action, element=None, input_index=None, key=None):
        if not self.latest or self.latest["id"] != observation:
            raise _blocked("Request a fresh observation before acting.")
        if len(self.actions) >= 20:
            raise _blocked("The browser action limit was reached.")
        if action in {"type", "select"}:
            if input_index is None or not 0 <= input_index < len(self.job.inputs):
                raise _blocked("Use one of the test inputs supplied by the operator.")
            value = self.job.inputs[input_index]
        elif action == "press":
            if key not in KEYS:
                raise _blocked("Use an editing or navigation key from the test tools.")
            value = key
        elif action in {"click", "scroll"}:
            value = None
        else:
            raise _blocked("Use an available browser action.")
        self.actions.append({"action": action, "observation": observation, "element": element,
                             "control": next((entry["label"] for entry in self.latest["controls"] if entry["ref"] == element), None),
                             "input_index": input_index})
        self.latest = None
        try:
            await self.page.act(action, element, value)
            return await self.observe()
        except HarnessError:
            raise
        except Exception as exc:
            raise _blocked("The page action did not complete. Observe the page before deciding whether to retry.") from exc

    def check(self, check_id, observation):
        check = next((check for check in self.checks if check.id == check_id), None)
        if not check or not self.latest or self.latest["id"] != observation:
            raise _blocked("Use a frozen check and the latest observation.")
        prior = self.evidence.get(check_id)
        if prior and prior["verdict"] in {"passed", "failed"}:
            return prior
        actual = None
        if check.kind == "visible_alert":
            actual = bool(self.latest["alerts"])
        else:
            regions = [region for region in self.latest["regions"] if not check.region or region["name"] == check.region]
            if len(regions) == 1 and regions[0]["complete"]:
                rows = regions[0]["rows"]
                if check.kind == "row_count":
                    actual = len(rows)
                elif all(rows):
                    actual = [row[0] for row in rows]
        verdict = "blocked" if actual is None else "passed" if actual == check.expected else "failed"
        evidence = {**check.model_dump(), "observation": observation, "actual": actual, "verdict": verdict}
        self.evidence[check_id] = evidence
        return evidence

    def report(self, error=None):
        results = [self.evidence.get(check.id, {**check.model_dump(), "verdict": "blocked"}) for check in self.checks]
        outcomes = {item["verdict"] for item in results}
        verdict = "failed" if "failed" in outcomes else "blocked" if error or "blocked" in outcomes else (
            "passed" if results else "needs_confirmation")
        return {"verdict": verdict, "task": self.job.task, "persona": self.job.persona, "url": self.job.url,
                "checks": results, "actions": self.actions, "error": error}

    def receipt(self, run_id):
        result = self.report()
        route = f"/api/runs/{run_id}/browser-report"
        verdict = result["verdict"].replace("_", " ").capitalize()
        outcomes = [f"- {check['id']} · {check['verdict']}" for check in result["checks"]]
        return "\n\n".join([f"Browser test · {verdict}", "\n".join(outcomes), f"[Download test report]({route})"]), route

    async def close(self):
        await self.page.close()


def render_browser_report(report):
    title = f"Testing Agent · {report['verdict'].replace('_', ' ').capitalize()}"
    target = " · ".join(value for value in (report.get("persona"), report["url"]) if value)
    source = f"<p>Workspace revision {escape(report['revision'])}</p>" if report.get("revision") else ""
    reason = "<p>" + escape(report["error"]) + "</p>" if report.get("error") else ""
    rows = []
    for check in report["checks"]:
        cells = [check["id"], check.get("region", ""), json.dumps(check["expected"], ensure_ascii=False),
                 json.dumps(check["actual"], ensure_ascii=False) if check.get("actual") is not None else "Unavailable",
                 check["verdict"], str(check.get("observation", ""))]
        rows.append("<tr>" + "".join("<td>" + escape(value) + "</td>" for value in cells) + "</tr>")
    actions = ["<li>" + escape(f"{item['action'].capitalize()} {item.get('control') or ''} · Observation {item['observation']}")
               + "</li>" for item in report["actions"]]
    return ("<!doctype html><html lang=en><meta charset=utf-8><title>" + escape(title)
            + "</title><style>body{font:1rem system-ui;margin:3rem auto;max-width:52rem;padding:0 1rem}"
            "table{border-collapse:collapse;width:100%}th,td{border:1px solid #b5b5b5;padding:.6rem;text-align:left}"
            "td{overflow-wrap:anywhere}</style><main><h1>" + escape(title) + "</h1><p>" + escape(target) + "</p>"
            + "<p>" + escape(report["task"]) + "</p>" + source + reason + "<h2>Checks</h2><table>"
            "<thead><tr><th>Check</th><th>Region</th><th>Expected</th><th>Observed</th><th>Verdict</th>"
            "<th>Observation</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table><h2>Actions</h2><ol>"
            + "".join(actions) + "</ol></main></html>")


def register_browser_tools(add, test):
    from .request_tools import _parameters

    properties, _ = _parameters(BrowserJob)
    add("browser_freeze_checks", "Before acting, fix explicit expectations stated by the operator when no checks were supplied separately.",
        {"checks": properties["checks"]}, ["checks"], test.freeze_checks)
    integer = {"type": "integer", "minimum": 0}
    add("browser_observe", "Read the current local browser view and its visible controls, results and alerts.", {}, [], test.observe)
    add("browser_act", "Perform one action using the current observation. Type or select only a numbered operator input.",
        {"observation": integer, "element": integer, "input_index": integer,
         "action": {"type": "string", "enum": ["click", "type", "select", "press", "scroll"]},
         "key": {"type": "string", "enum": sorted(KEYS)}}, ["observation", "action"], test.act, "execute")
    add("browser_check", "Grade an operator-supplied check using the current observation. Row IDs come from the first column.",
        {"check_id": {"type": "string", "maxLength": 100}, "observation": integer}, ["check_id", "observation"], test.check)
