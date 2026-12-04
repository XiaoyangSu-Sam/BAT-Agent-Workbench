"""One bounded follow-up for explicit work that needs observed read evidence."""
import os
import re
from urllib.parse import urlsplit

from .change_receipts import workspace_export_targets


_COURTESY = r"^\s*(?:(?:can|could|would) you\s+)?(?:please\s+)?"
_WEB = re.compile(
    _COURTESY + r"(?:"
    r"(?:search|browse)\s+(?:the web|online)\s+(?:for|and)\s+\S"
    r"|look up\s+(?:online\s+\S|[^\n.!?]+\bonline\b(?=[.!?]|\s+(?:for|and)\b|$)))",
    re.I,
)
_LOOKUP = re.compile(_COURTESY + r"(?:open|read|get|check|inspect|find|look up|show(?: me)?)\b", re.I)
_ISSUE_URL = re.compile(r"https://[a-z0-9.-]+/[\w.-]+/[\w.-]+/issues/([1-9][0-9]{0,9})\b", re.I)
_ISSUE_NUMBER = re.compile(r"\bissue\s*#?\s*([1-9][0-9]{0,9})\b", re.I)
_ISSUE_ONLY = re.compile(_COURTESY + r"(?:open|read|get|check|inspect|find|look up|show(?: me)?)\s+"
                         r"(?:the\s+)?issue\s*#?\s*[1-9][0-9]{0,9}[.!?]?\s*$", re.I)
_BROWSER = re.compile(r"\b(?:browser|web ?page|website|attached page|visible page|current page|querybench|jira|alation)\b"
                      r"|https?://", re.I)
_PAGE_URL = re.compile(r"""https?://[^\s<>()'"]+""", re.I)
_BROWSER_ACTION = re.compile(
    _COURTESY + r"(?:open|read|inspect|check|find|look up|use|run|rerun|execute|apply|change|select|"
                r"show|export|download|save|verify|what)\b", re.I,
)
_EXPORT = re.compile(r"\b(?:export|download|save (?:the|this) (?:table|query|results?|csv))\b", re.I)
_RESULT_CHANGE = re.compile(r"\b(?:(?:run|execute|rerun)\b.*\bquery|(?:apply|change|select)\b.*\bfilter)\b", re.I | re.S)
_STOP_ERRORS = {"approval_denied", "approval_timeout", "search_access_denied", "computer_use_blocked"}


def _same_page(expected, observed):
    if not observed:
        return False
    try:
        base, actual = urlsplit(expected), urlsplit(observed)
        return (not base.query or base.query == actual.query) and (base.scheme, base.netloc.casefold(), base.path.rstrip("/")) == (
            actual.scheme, actual.netloc.casefold(), actual.path.rstrip("/")
        )
    except ValueError:
        return False


class ReadRecovery:
    def __init__(self, kind, routes, *, expected_url="", issue_number=None, requires_fresh=False, paths=()):
        self.kind, self.routes = kind, routes
        self.expected_url, self.issue_number = expected_url, issue_number
        self.requires_fresh = requires_fresh
        self.expected_paths, self.saved_paths = set(paths), set()
        self.action_baselines = set()
        self.page_seen = not expected_url
        self.fresh = self.confirmed = self.blocked = False
        self.observed = {}
        self.problem = ""
        self.correction = ""

    @classmethod
    def for_request(cls, prompt, tools, browser_url=""):
        if not isinstance(prompt, str):
            return None
        if "web_search" in tools and _WEB.match(prompt):
            return cls("web search", ("web_search",))
        link = _ISSUE_URL.search(prompt)
        number = link or _ISSUE_NUMBER.search(prompt)
        if _LOOKUP.match(prompt) and (link or "github issue" in prompt.casefold() or _ISSUE_ONLY.match(prompt)):
            routes = []
            if "read_github_issue" in tools:
                routes.append("read_github_issue")
            if link and browser_url and "computer_observe" in tools and _same_page(link.group().casefold(), browser_url.casefold()):
                routes.append("computer_observe")
            if routes:
                return cls("GitHub issue", tuple(routes), expected_url=link.group() if link else "",
                           issue_number=int(number.group(1)) if number else None)
        if "computer_observe" in tools and _BROWSER_ACTION.match(prompt) and _BROWSER.search(prompt):
            fresh = bool(_RESULT_CHANGE.search(prompt))
            page = _PAGE_URL.search(prompt)
            url = page.group().rstrip(".,;!") if page else ""
            export = _EXPORT.search(prompt)
            if "computer_download" in tools and export:
                routes = ("computer_observe", "computer_wait", "computer_download")
                paths = workspace_export_targets("export " + prompt[export.end():])
                return cls("browser export", tuple(name for name in routes if name in tools),
                           requires_fresh=fresh, expected_url=url, paths=paths)
            routes = ("computer_observe", "computer_wait")
            if not fresh or "computer_wait" in tools:
                return cls("browser result", tuple(name for name in routes if name in tools),
                           requires_fresh=fresh, expected_url=url)
        return None

    def record(self, name, output, args=None):
        args = args or {}
        if name == "computer_act" and self.requires_fresh and output["ok"] and isinstance(args.get("observation"), int):
            self.action_baselines.add(args["observation"])
            self.observed[name] = "performed"
        if name not in self.routes:
            return
        if not output["ok"]:
            error = output["error"]
            self.observed[name] = error["code"]
            self.blocked |= error["code"] in _STOP_ERRORS
            if error["code"] not in {"search_already_attempted", "issue_already_attempted"}:
                self.problem = error["message"]
            return
        result = output["result"]
        if name == "web_search":
            useful = bool(result.get("results"))
        elif name == "read_github_issue":
            useful = bool(result.get("url") and result.get("title"))
            if self.issue_number is not None:
                useful &= result.get("number") == self.issue_number
            if self.expected_url:
                useful &= _same_page(self.expected_url.casefold(), (result.get("url") or "").casefold())
        elif self.kind == "GitHub issue":
            useful = _same_page(self.expected_url.casefold(), (result.get("url") or "").casefold()) and bool(result.get("title"))
            useful &= not result.get("needs_login", False)
        else:
            if name == "computer_download":
                if self.page_seen and result.get("path") and result.get("size", 0) > 0 and (self.fresh or not self.requires_fresh):
                    self.saved_paths.add(os.path.normcase(os.path.normpath(result["path"])))
            else:
                url = result.get("url")
                self.page_seen = bool(url and (not self.expected_url or _same_page(self.expected_url, url)))
                if name == "computer_wait" and self.page_seen and args.get("observation") in self.action_baselines:
                    self.fresh |= result.get("changed") is True
            useful = (bool(self.saved_paths) and self.expected_paths <= self.saved_paths
                      if self.kind == "browser export" else self.page_seen)
            useful &= self.fresh if self.requires_fresh else True
        self.observed[name] = "confirmed" if useful else "no_matching_evidence"
        self.confirmed |= useful

    def followup(self):
        if self.confirmed or self.correction or self.blocked:
            return ""
        untried = [name for name in self.routes if name not in self.observed]
        if not untried:
            return ""
        if self.kind == "web search":
            return ("Search before answering. The user explicitly requested a web lookup. "
                    "Use the offered web_search tool and cite the source that supports the answer.")
        if self.kind == "GitHub issue":
            return ("Read the requested issue before answering. Use " + " or ".join(untried)
                    + " to verify the issue at its source. Report if it requires the user's sign-in.")
        return ("Verify the requested browser result. Use the attached page and " + ", ".join(untried)
                + ". Check the current result before repeating an action. Confirm a changed result after a query and "
                  "use the download receipt for a requested export. Report any need for manual control.")

    def failure(self):
        if self.problem:
            return self.problem
        if self.kind == "web search":
            return ("The web search returned no usable sources." if self.observed else
                    "The model did not run the requested web search. Try the lookup again or switch models.")
        if self.kind == "browser export":
            return "Agent Lab could not verify a fresh result and the requested browser download."
        return f"Agent Lab could not verify the requested {self.kind} in this turn."
