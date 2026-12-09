"""Read evidence from the visible issue or section in the approved browser tab."""
import asyncio
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote_plus, urlsplit

from .errors import HarnessError


def page_parts(url):
    try:
        return urlsplit(url)
    except ValueError:
        return urlsplit("")


def jira_key(url):
    path = page_parts(url).path
    match = re.search(r"/(?:browse|issues)/([A-Z][A-Z0-9_]*-[1-9][0-9]*)(?:/|$)", path, re.I)
    return match.group(1).upper() if match else ""


def confluence_id(url):
    parts = page_parts(url)
    match = re.search(r"/spaces/[^/]+/pages/([0-9]+)(?:/|$)", parts.path)
    if match:
        return match.group(1)
    if parts.path.endswith("/viewpage.action"):
        values = parse_qs(parts.query).get("pageId", [])
        if len(values) == 1 and re.fullmatch(r"[0-9]+", values[0]):
            return values[0]
    return ""


def is_confluence(url):
    parts = page_parts(url)
    return bool(confluence_id(url) or re.search(r"/(?:wiki/x/[^/]+|display/[^/]+/.+)$", parts.path)
                or ("confluence" in (parts.hostname or "").split(".") and parts.path.startswith("/x/")))


def confluence_landing(expected, observed):
    expected_id, actual_id = confluence_id(expected), confluence_id(observed)
    if expected_id:
        return expected_id == actual_id
    original, actual = page_parts(expected).path, page_parts(observed).path
    legacy = re.search(r"/display/([^/]+)/([^/]+)/?$", original)
    if legacy:
        if actual.rstrip("/") == original.rstrip("/"):
            return True
        canonical = re.search(r"/spaces/([^/]+)/pages/\d+/([^/]+)/?$", actual)
        return bool(canonical and tuple(map(unquote_plus, legacy.groups())) == tuple(map(unquote_plus, canonical.groups())))
    return bool(actual_id or re.search(r"/display/[^/]+/[^/]+/?$", actual))


_VIEW = "(" + Path(__file__).with_name("atlassian_view.js").read_text(encoding="utf-8") + ")"


def check_barrier(view):
    # Only the page heading or an alert can establish an access barrier. A passage may discuss these terms.
    title, alert = view.pop("title"), view.pop("alert")
    banners = (alert,) if view.get("jira_issue") or view.get("section") else (title, alert)
    for banner in banners:
        if not banner:
            continue
        denied = r"(?:access denied|forbidden|(?:you (?:do not|don't|don’t) have (?:permission|access)))"
        missing = r"(?:(?:page|issue|item) (?:not found|does(?:n.t| not) exist)|(?:we )?(?:could not|couldn.t) find (?:that|this|the) (?:issue|page))"
        if not re.match(rf"^(?:403\s*[-:–]?\s*|404\s*[-:–]?\s*)?(?:{denied}|{missing})(?:\b|$)", banner, re.I):
            continue
        notice = f"{banner} {view['detail']}"
        if re.search(r"\bor\b", notice, re.I) and re.search(r"permission|access", notice, re.I):
            code = "browser_item_unavailable"
        elif re.search(denied, banner, re.I):
            code = "browser_access_denied"
        else:
            code = "browser_item_not_found"
        raise HarnessError(code, f"Edge displayed: {notice.strip()}", "browser")
    view.pop("detail")


def has_jira_fields(item, fields):
    return bool(item and all(
        (item.get("description_state") == "empty" or
         (item.get("description_state") == "present" and item.get("description")))
        if field == "description" else item.get(field) for field in fields
    ))


async def read_atlassian(page, key, heading, *, wait, jira_fields=(), guard=None):
    deadline = asyncio.get_running_loop().time() + 2.5
    while True:
        if guard:
            await guard()
        view = await page.evaluate(_VIEW, {"key": key, "heading": heading})
        check_barrier(view)
        if (not wait or not (key or heading) or (not view["busy"] and
                (has_jira_fields(view.get("jira_issue"), jira_fields) if key else view.get("section")))
                or asyncio.get_running_loop().time() >= deadline):
            return view
        await asyncio.sleep(0.15)
