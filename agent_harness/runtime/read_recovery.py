"""Keep explicit read requests tied to a target and observed tool results."""
import os
import re
from urllib.parse import urlsplit

from ..errors import HarnessError
from ..browser_controls import BROWSER_TOOL_NAMES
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
_ISSUE_NUMBER = re.compile(r"(?:\bissue\s*#?\s*|(?:工单|议题)\s*#?\s*|#\s*)([1-9][0-9]{0,9})\b", re.I)
_ISSUE_ONLY = re.compile(_COURTESY + r"(?:open|read|get|check|inspect|find|look up|show(?: me)?)\s+"
                         r"(?:the\s+)?(?:issue\s*#?\s*|#\s*)[1-9][0-9]{0,9}[.!?]?\s*$", re.I)
_ISSUE_TOPIC = re.compile(r"\b(?:github\s+)?issue\b|工单|议题", re.I)
_ISSUE_QUESTION = re.compile(_COURTESY + r"(?:what(?:'s|\s+(?:is|does))|summarize|describe|explain|tell me about)\b", re.I)
_NUMBER_QUESTION = re.compile(_COURTESY + r"what(?:'s|\s+is)\s+#\s*[1-9][0-9]{0,9}[.!?]?\s*$", re.I)
_ZH_READ = re.compile(r"读一下|打开|查看|看一下|看下|查一下|概括|总结|解释|是什么|讲的什么|什么内容")
_SELECTED_ISSUE = re.compile(_COURTESY + r"(?:what(?:'s|\s+is)|open|read|check|summarize|explain|describe|tell me about)\s+"
                             r"(?:this|that|the selected|the current)\s+(?:github\s+)?issue(?:\s+about)?[.!?]?\s*$", re.I)
_ZH_SELECTED_ISSUE = re.compile(r"(?:这个|这条|当前|刚打开的|所选的)\s*(?:github\s*)?(?:issue|工单|问题)\s*"
                                r"(?:大概|具体)?(?:是什么|讲的什么|什么内容)[。！？?!]?\s*$", re.I)
_BROWSER = re.compile(r"\b(?:browser|web ?page|website|attached page|visible page|current page|querybench|jira|alation)\b"
                      r"|https?://", re.I)
_QUERYBENCH = re.compile(r"(?<![a-z0-9_-])query[- ]?bench(?![a-z0-9_-])", re.I)
_PAGE_URL = re.compile(r"""https?://[^\s<>()'"]+""", re.I)
_BROWSER_ACTION = re.compile(
    _COURTESY + r"(?:open|read|inspect|check|find|look up|use|run|rerun|execute|apply|change|select|"
                r"show|export|download|save|verify|what)\b", re.I,
)
_ACTION_CLAUSES = re.compile(r"[;；。\n]+|(?:,?\s*\b(?:and then|then)\s+|\s+and\s+(?=(?:click|inspect|select|read|open|type|use)\b))|然后|随后", re.I)
_DESKTOP_COMMAND = re.compile(
    _COURTESY + r"(?:click|select|type|press|inspect|observe|read|control|interact|switch|open|use)\b"
    r"|^\s*(?:请)?(?:点击|单击|选择|输入|按下|查看|读取|控制|操作|切换|打开|使用)", re.I)
_DESKTOP_TARGET = re.compile(
    r"\b(?:native (?:desktop |windows )?(?:app(?:lication)?|dialog|window)|desktop (?:app(?:lication)?|window)"
    r"|(?:windows|system|os) (?:file |save as |open file )?(?:dialog|picker)|notepad(?:\.exe)?(?!\.\w)"
    r"|windows (?:taskbar|start menu))\b"
    r"|(?:原生|桌面)(?:应用|窗口|程序)|记事本(?:窗口)?|(?:系统|Windows)\s*(?:文件|另存为)?(?:对话框|选择器)", re.I)
_APP_LAUNCH = re.compile(_COURTESY + r"open\s+(?:the\s+)?(?:notepad(?:\.exe)?|(?:native|desktop) app(?:lication)?)\b"
                         r"|^\s*(?:请)?打开(?:记事本|桌面应用|原生应用)", re.I)
DESKTOP_INPUT = ("Native Computer Use has no built-in desktop driver. "
                 "Can you perform the native window step and tell me its visible result so I can continue?")
_EXPORT = re.compile(r"\b(?:export|download|save (?:the|this) (?:table|query|results?|csv))\b", re.I)
_RESULT_CHANGE = re.compile(r"\b(?:(?:run|execute|rerun)\b.*\bquery|(?:apply|change|select)\b.*\bfilter)\b"
                            r"|(?:运行|执行|重跑|跑).*查询", re.I | re.S)
_STOP_ERRORS = {"approval_denied", "approval_timeout", "search_access_denied", "computer_use_stopped"}
_RESUME_REPLY = re.compile(
    r"(?:(?:yes|ok(?:ay)?|sure|approved|(?:please )?(?:go ahead|continue|proceed|resume|retry|try again)"
    r"(?: (?:with )?the (?:original|previous) task)?|(?:i(?:'ve| have)? )?(?:fixed|corrected|updated|changed)"
    r" (?:it|the (?:browser )?(?:settings?|configuration|interpreter))"
    r"|好(?:了|的)?|可以|已授权|(?:我)?(?:已(?:经)?)?(?:修好|改好|配置好|设置好)了?"
    r"|(?:请)?(?:继续|重试)(?:原(?:来(?:的)?)?任务)?(?:吧)?)[\s.,!;，。！；]*)+",
    re.I,
)


def _issue_url(value):
    if not value or any(char.isspace() for char in value):
        return ""
    try:
        page = urlsplit(value)
    except ValueError:
        return ""
    preserved = f"{page.scheme}://{page.netloc}{page.path.rstrip('/')}"
    return preserved if _ISSUE_URL.fullmatch(preserved) else ""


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
    def __init__(self, kind, *, expected_url="", issue_number=None, app=None, requires_fresh=False, paths=(),
                 requires_desktop=False):
        self.kind, self.routes = kind, ()
        self.expected_url, self.issue_number = expected_url, issue_number
        self.app = app
        self.requires_fresh = requires_fresh
        self.requires_desktop = requires_desktop
        self.expected_paths, self.saved_paths = set(paths), set()
        self.action_baselines = set()
        self.page_seen = not expected_url
        self.fresh = self.confirmed = self.blocked = False
        self.observed = {}
        self.guided = set()
        self.problem = ""
        self.correction = ""
        self.issue_source = None
        self.search_query = None

    @classmethod
    def for_request(cls, prompt, tools, browser_url="", *, issue_reference=None, app_urls=None):
        if not isinstance(prompt, str):
            return None
        prompt = prompt.split("\n\n[Workspace context]\n", 1)[0].strip()
        clauses = _ACTION_CLAUSES.split(prompt)
        native = [clause for clause in clauses if _DESKTOP_COMMAND.match(clause) and _DESKTOP_TARGET.search(clause)
                  and not re.search(r"\b(?:about|documentation|explain)\b|关于|文档", clause, re.I)]
        if native and not (len([c for c in clauses if c.strip()]) == 1 and _APP_LAUNCH.match(prompt)
                           and not re.search(r"\b(?:window|dialog|click|type|inspect|read)\b|窗口|点击|输入|查看", prompt, re.I)):
            # A page observation can complete a separate web step only. It cannot verify a native window.
            other_steps = " and then ".join(clause for clause in clauses if clause.strip() and clause not in native)
            if other_steps:
                page = cls.for_request(other_steps, tools, browser_url, app_urls=app_urls)
                if page and page.kind.startswith("browser"):
                    page.requires_desktop = True
                    return page
            return cls("native desktop")
        request = None
        if "web_search" in tools and _WEB.match(prompt):
            request = cls("web search")
        linked = _ISSUE_URL.search(prompt)
        numbered = _ISSUE_NUMBER.search(prompt)
        selection = _SELECTED_ISSUE.match(prompt) or _ZH_SELECTED_ISSUE.search(prompt)
        github_issue = "github issue" in prompt.casefold()
        issue_question = (_ISSUE_QUESTION.match(prompt) or _ZH_READ.search(prompt)) and (
            linked or github_issue or (numbered and _ISSUE_TOPIC.search(prompt)) or _NUMBER_QUESTION.match(prompt)
        )
        issue_lookup = _LOOKUP.match(prompt) and (linked or github_issue or _ISSUE_ONLY.match(prompt))
        issue_refs = {match.group(0).casefold() for match in _ISSUE_URL.finditer(prompt)}
        issue_numbers = {match.group(1) for match in _ISSUE_NUMBER.finditer(prompt)}
        if linked:
            issue_numbers.add(linked.group(1))
        if request is None and len(issue_refs) < 2 and len(issue_numbers) < 2 and (
                _issue_url(prompt) or issue_question or issue_lookup or selection):
            number = linked or numbered
            url = linked.group() if linked else ""
            if not number and selection:
                url = _issue_url(issue_reference)
                number = _ISSUE_URL.fullmatch(url)
            request = cls("GitHub issue", expected_url=url, issue_number=int(number.group(1)) if number else None)
        apps = {name: url for name, url in (app_urls or {}).items()
                if re.search(r"(?<![a-z0-9_-])" + re.escape(name).replace(r"\-", r"[- ]?") + r"(?![a-z0-9_-])",
                             prompt, re.I)}
        if request is None and (_BROWSER_ACTION.match(prompt) or _ZH_READ.search(prompt) or _RESULT_CHANGE.search(prompt)) and (
                _BROWSER.search(prompt) or _QUERYBENCH.search(prompt) or apps):
            fresh = bool(_RESULT_CHANGE.search(prompt))
            page = _PAGE_URL.search(prompt)
            url = page.group().rstrip(".,;!。！？") if page else ""
            export = _EXPORT.search(prompt)
            if page or fresh or export or "computer_observe" in tools or not _ISSUE_QUESTION.match(prompt):
                app = next(iter(apps)) if not url and len(apps) == 1 else None
                paths = workspace_export_targets("export " + prompt[export.end():]) if export else ()
                request = cls("browser export" if export else "browser result", expected_url=url or apps.get(app, ""),
                              app=app, requires_fresh=fresh, paths=paths)
                if not request.expected_url and _QUERYBENCH.search(prompt):
                    request.app = "querybench"
                    request.problem = "What is the URL of the running QueryBench instance? You can also select its existing local app preset."
        if request:
            request.refresh(tools, browser_url)
        return request

    @property
    def reference(self):
        return self.expected_url or (f"#{self.issue_number}" if self.issue_number is not None else "")

    @property
    def waiting_for_desktop(self):
        return self.kind == "native desktop" or (self.requires_desktop and "confirmed" in self.observed.values())

    def pending_request(self):
        if self.waiting_for_desktop:
            return {"kind": "native desktop"}
        return {"kind": self.kind, "expected_url": self.expected_url, "issue_number": self.issue_number,
                "app": self.app, "requires_fresh": self.requires_fresh, "paths": sorted(self.expected_paths),
                "requires_desktop": self.requires_desktop}

    @classmethod
    def resume_after_input(cls, messages, tools, browser_url):
        if len(messages) < 2 or messages[-1]["role"] != "user" or messages[-2]["role"] != "assistant":
            return None
        pending = messages[-2].get("_pending_read")
        if not pending:
            return None
        answer = messages[-1]["content"].split("\n\n[Workspace context]\n", 1)[0].strip()
        request = cls(**pending)
        explicit = messages[-1].get("_explicit_answer") and messages[-1].get("_input_answer")
        if request.kind == "native desktop":
            # A user may report an observation from an application with no installed driver.
            return request if _RESUME_REPLY.fullmatch(answer) else None
        urls = _PAGE_URL.findall(answer)
        if request.kind.startswith("browser") and not request.expected_url and len(urls) == 1:
            request.expected_url = urls[0].rstrip(".,;!。！？")
        elif request.kind == "GitHub issue" and not request.reference and re.fullmatch(r"#?[1-9]\d{0,9}", answer):
            request.issue_number = int(answer.lstrip("#"))
        elif not explicit and not _RESUME_REPLY.fullmatch(answer):
            return None
        request.refresh(tools, browser_url)
        return request

    def refresh(self, tools, browser_url):
        if self.kind == "native desktop":
            routes = ()
        elif self.kind == "web search":
            routes = ("web_search", "web_search_alternate")
        elif self.kind == "GitHub issue":
            browser_route = "" if not self.expected_url else (
                "computer_observe" if _same_page(self.expected_url.casefold(), browser_url.casefold()) else "computer_open"
            )
            routes = ("read_github_issue", browser_route) if self.reference else ()
        elif self.app and not self.expected_url:
            routes = ()
        elif "computer_observe" not in tools or (browser_url and not self.matches_browser(browser_url)):
            routes = ("computer_open",)
        else:
            routes = ["computer_observe"]
            if self.requires_fresh:
                routes.extend(("computer_act", "computer_wait"))
            if self.kind == "browser export":
                routes.append("computer_download")
        self.routes = tuple(name for name in routes if name in tools)

    def matches_browser(self, url):
        if not self.expected_url:
            return not self.app
        if not self.app:
            return _same_page(self.expected_url, url)
        # A configured app may redirect within its own site after login or startup.
        try:
            expected, actual = urlsplit(self.expected_url), urlsplit(url)
        except ValueError:
            return False
        path = expected.path.rstrip("/")
        return ((expected.scheme, expected.netloc.casefold()) == (actual.scheme, actual.netloc.casefold())
                and (not path or actual.path == path or actual.path.startswith(path + "/")))

    def matches_issue(self, reference):
        reference = reference.strip() if isinstance(reference, str) else ""
        if self.expected_url:
            return _issue_url(reference).casefold() == self.expected_url.casefold()
        return reference.removeprefix("#") == str(self.issue_number)

    def validate_target(self, name, args, browser_url, app_urls):
        if self.waiting_for_desktop and name in {
                "computer_open", "computer_observe", "computer_act", "computer_wait", "computer_download"}:
            raise HarnessError("desktop_driver_unavailable", DESKTOP_INPUT, "tool")
        if self.kind == "GitHub issue" and name == "read_github_issue" and self.reference:
            if not self.matches_issue(args.get("reference")):
                raise HarnessError("issue_target_mismatch", f"Use the requested issue reference {self.reference}.", "tool")
        if self.expected_url or self.app:
            if name == "computer_open" and not _same_page(self.expected_url, args.get("url") or app_urls.get(args.get("app"), "")):
                raise HarnessError("browser_target_mismatch", "Open the page or configured app requested in this turn.", "tool")
            if name in {"computer_observe", "computer_act", "computer_wait", "computer_download"} and not self.matches_browser(browser_url):
                raise HarnessError("browser_target_mismatch", "Open the requested page or configured app before using its controls.", "tool")

    def record(self, name, output, args=None, *, browser_url=""):
        args = args or {}
        if self.kind == "native desktop":
            if not output["ok"] and output["error"]["code"] in _STOP_ERRORS:
                self.blocked = True
                self.problem = output["error"]["message"]
            return
        if name == "computer_act" and self.requires_fresh and output["ok"] and isinstance(args.get("observation"), int):
            self.action_baselines.add(args["observation"])
            self.observed[name] = "performed"
        route = "web_search_alternate" if name == "web_search" and args.get("alternate") else name
        if route not in self.routes and not (route == "computer_open" and self.kind.startswith("browser")):
            return
        if route == "web_search":
            self.search_query = args.get("query")
        self.correction = ""
        if not output["ok"]:
            error = output["error"]
            if error["code"] not in {"issue_target_mismatch", "browser_target_mismatch"}:
                self.observed[route] = error["code"]
            self.blocked |= error["code"] in _STOP_ERRORS
            if error["code"] not in {"search_already_attempted", "issue_already_attempted", "recovery_already_attempted"}:
                self.problem = error["message"]
            return
        result = output["result"]
        if name in {"computer_open", "computer_act"}:
            self.observed[name] = "ready" if name == "computer_open" else "performed"
            self.problem = ""
            return
        if name == "web_search":
            useful = bool(result.get("results"))
        elif name == "read_github_issue":
            useful = bool(result.get("url") and result.get("title"))
            if self.issue_number is not None:
                useful &= result.get("number") == self.issue_number
            if self.expected_url:
                useful &= _same_page(self.expected_url.casefold(), (result.get("url") or "").casefold())
            else:
                useful &= self.matches_issue(args.get("reference"))
        elif self.kind == "GitHub issue":
            useful = _same_page(self.expected_url.casefold(), (result.get("url") or "").casefold()) and bool(result.get("title"))
            useful &= bool(result.get("text")) and not result.get("needs_login", False)
        else:
            if name == "computer_download":
                if self.page_seen and result.get("path") and result.get("size", 0) > 0 and (self.fresh or not self.requires_fresh):
                    self.saved_paths.add(os.path.normcase(os.path.normpath(result["path"])))
            else:
                url = browser_url or result.get("url")
                self.page_seen = bool(url and self.matches_browser(url))
                if name == "computer_wait" and self.page_seen and args.get("observation") in self.action_baselines:
                    self.fresh |= result.get("changed") is True
            useful = (bool(self.saved_paths) and self.expected_paths <= self.saved_paths
                      if self.kind == "browser export" else self.page_seen)
            useful &= self.fresh if self.requires_fresh else True
        self.observed[route] = "confirmed" if useful else "no_matching_evidence"
        self.confirmed |= useful and not self.requires_desktop
        if useful and self.kind == "GitHub issue":
            self.issue_source = result

    def guidance(self):
        if self.kind == "native desktop":
            return ("The request includes a native desktop step. The browser_use_* tools can handle separately requested "
                    "web page work only. Ask for the native window result before claiming the whole task is done.")
        if self.waiting_for_desktop:
            return "The web step has matching evidence. Ask the operator for the native window result."
        if self.kind == "GitHub issue" and self.reference and self.routes:
            return f"The requested GitHub issue is {self.reference}. Read it before answering and cite the verified source."
        if self.kind.startswith("browser") and self.routes == ("computer_open",):
            if self.app:
                return f"Open the requested configured app {self.app} with browser_use_open and verify the page result."
            return "Start the requested browser task with browser_use_open and then verify the page result."
        return ""

    def next_route(self):
        if self.confirmed or self.blocked or self.waiting_for_desktop:
            return ""
        return next((name for name in self.routes if name not in self.observed and name not in self.guided), "")

    def followup(self):
        route = self.next_route()
        if not route:
            return ""
        self.guided.add(route)
        if route == "web_search_alternate":
            return "The primary search did not verify the requested result. Call web_search with alternate=true and cite the source."
        if self.kind == "web search":
            return "Use web_search for the requested lookup before answering and cite the matching source."
        if self.kind == "GitHub issue":
            return f"Use {BROWSER_TOOL_NAMES.get(route, route)} to read {self.reference} and verify the issue at its source before answering."
        return (f"Use {BROWSER_TOOL_NAMES.get(route, route)} to continue the requested browser task. Observe current controls, confirm a fresh result "
                "after the query, and use a verified download receipt for a requested export.")

    def read_fallback(self):
        if self.confirmed or self.blocked or self.waiting_for_desktop:
            return None
        if self.search_query and "web_search_alternate" in self.routes and "web_search_alternate" not in self.observed:
            return "web_search", {"query": self.search_query, "alternate": True}
        for name in self.routes:
            if name not in self.guided or name in self.observed:
                continue
            if name == "read_github_issue" and self.reference:
                return name, {"reference": self.reference}
            if name == "computer_open" and self.app:
                return name, {"app": self.app}
            if name == "computer_open" and self.expected_url:
                return name, {"url": self.expected_url}
            if name == "computer_observe":
                return name, {}
        return None

    def answer_with_source(self, text):
        if self.issue_source is None:
            return text
        source = self.issue_source
        if not text:
            text = "\n\n".join(part for part in (source["title"], source.get("body") or source.get("text")) if part)
        url = _issue_url(source["url"])
        return f"{text}\n\n[Open GitHub issue]({url})" if url and url not in text else text

    def failure(self, mode=None):
        if self.problem:
            return self.problem
        if self.waiting_for_desktop:
            return DESKTOP_INPUT
        if self.kind == "GitHub issue" and not self.reference:
            return "Which GitHub issue should I read? Enter its URL or a number from this workspace's origin."
        if mode == "disabled":
            return "The current model connection is in chat-only mode. Select a connection with Native or JSON tool calls to run this lookup."
        if not self.routes:
            return f"The current agent and execution target have no tool for this {self.kind} request."
        if self.kind == "web search":
            return ("The web search returned no usable sources." if self.observed else
                    "The model did not run the requested web search. Try the lookup again or switch models.")
        if self.kind == "browser export":
            return "Agent Lab could not verify a fresh result and the requested browser download."
        return f"Agent Lab could not verify the requested {self.kind} in this turn."
