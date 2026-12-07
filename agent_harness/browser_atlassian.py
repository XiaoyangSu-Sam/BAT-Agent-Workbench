"""Read evidence from the visible issue or section in the approved browser tab."""
import asyncio
import re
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


_VIEW = r"""({key, heading}) => {
    const root = document.querySelector('main,[role=main]') || document.body;
    const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
        && el.checkVisibility?.({opacityProperty: true, visibilityProperty: true}) !== false
        && !el.closest('[hidden],[aria-hidden=true],input,textarea,[contenteditable=true],script,style,template');
    const text = el => visible(el) ? (el.innerText || '').trim().replace(/\s+/g, ' ') : '';
    const first = (selector, within=root) => [...within.querySelectorAll(selector)].find(el => text(el));
    const title = text(first('#summary-val,[data-testid$="summary.heading"]') ||
        first('h1,[role=heading][aria-level="1"]')).slice(0, 300);
    const alert = text(first('[role=alert]', document)).slice(0, 400);
    const result = {title, alert, detail: ''};
    if (title || alert) {
        result.detail = text(first('p')).slice(0, 400);
    }
    if (key) {
        const keyNode = [...root.querySelectorAll('#key-val,a,span,[data-testid*="breadcrumbs"]')]
            .find(el => text(el).toUpperCase() === key);
        let status = first('#status-val,[data-testid$="status-field-wrapper"],[data-testid$="status-field"]');
        if (!status) {
            const label = [...root.querySelectorAll('dt,label,th,span')].find(el => /^status:?$/i.test(text(el)));
            status = label?.control || label?.nextElementSibling;
        }
        const value = text(status).replace(/^Status\s*:\s*/i, '').trim().slice(0, 160);
        if (keyNode && title && value) result.jira_issue = {key: text(keyNode), title, status: value};
    }
    if (heading) {
        const content = first('article,#main-content,[data-testid="page-content"]') || root;
        const headings = [...content.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')].filter(visible);
        const level = el => Number(el.getAttribute('aria-level') || el.tagName.slice(1)) || 6;
        const parents = [], paths = new Map();
        for (const el of headings) {
            while (parents.length && level(parents.at(-1)) >= level(el)) parents.pop();
            parents.push(el);
            paths.set(el, parents.map(text).join(' > '));
        }
        const query = heading.toLowerCase().trim();
        const matches = headings.filter(el => text(el).toLowerCase() === query ||
            (' > ' + paths.get(el).toLowerCase()).endsWith(' > ' + query));
        result.section_matches = matches.length;
        if (matches.length !== 1) result.heading_choices = (matches.length ? matches : headings)
            .slice(0, 8).map(el => paths.get(el).slice(0, 240));
        if (matches.length === 1) {
            const start = matches[0];
            const end = headings.slice(headings.indexOf(start) + 1).find(el => level(el) <= level(start));
            const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
            walker.currentNode = start;
            let node, lastBlock, passage = '';
            while (passage.length < 1200 && (node = walker.nextNode())) {
                if (end && !(node.compareDocumentPosition(end) & Node.DOCUMENT_POSITION_FOLLOWING)) break;
                if (start.contains(node) || !visible(node.parentElement) ||
                    node.parentElement.closest('nav,aside,footer,[role=navigation]')) continue;
                const block = node.parentElement.closest('p,li,td,th,blockquote,pre,h1,h2,h3,h4,h5,h6,div');
                if (lastBlock !== block) passage += ' ';
                passage += node.textContent.replace(/\s+/g, ' ');
                lastBlock = block;
            }
            passage = passage.replace(/\s+/g, ' ').trim();
            if (title && passage) {
                result.section = {title, heading: text(start), passage: passage.slice(0, 1200)};
                if (query.includes(' > ')) result.section.path = paths.get(start);
            }
        }
    }
    return result;
}"""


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


async def read_atlassian(page, key, heading, *, wait):
    deadline = asyncio.get_running_loop().time() + 2.5
    while True:
        view = await page.evaluate(_VIEW, {"key": key, "heading": heading})
        check_barrier(view)
        if (not wait or not (key or heading) or view.get("jira_issue") or view.get("section")
                or asyncio.get_running_loop().time() >= deadline):
            return view
        await asyncio.sleep(0.15)
