"""Shared Playwright page observations and interactions for both browser tools."""
from urllib.parse import urlsplit


CONTROL_SELECTOR = 'button,a[href],input:not([type=file]),textarea,select,[role=button],[contenteditable=true]'
# Persisted grants, approvals and run receipts use the v0.13.2 IDs.
BROWSER_TOOL_NAMES = {f"computer_{verb}": f"browser_use_{verb}" for verb in ("open", "observe", "act", "wait", "download")}
BROWSER_TOOL_IDS = {name: legacy for legacy, name in BROWSER_TOOL_NAMES.items()}


def _origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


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
