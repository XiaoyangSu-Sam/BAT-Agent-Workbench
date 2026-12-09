"""Open one ordinary Edge work window and read its approved page through Windows accessibility."""
import asyncio
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from contextlib import suppress
from urllib.parse import urlsplit

from .browser_atlassian import check_barrier, has_jira_fields, jira_key
from .operational_browser import LOGIN_ROUTE, OperationalBrowser, _blocked, _shown_url, _stopped
from .runtime.processes import child_environment


def edge_window_args(executable, url, profile):
    args = [str(executable), "--new-window"]
    if profile:
        args.append(f"--profile-directory={profile}")
    return [*args, url]


def find_edge():
    import winreg

    app_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        with suppress(OSError):
            with winreg.OpenKey(hive, app_path) as key:
                path = Path(winreg.QueryValueEx(key, None)[0].strip('"'))
                if path.is_absolute() and path.is_file():
                    return path
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        if root := os.environ.get(variable):
            path = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return path
    raise _blocked("Windows could not find Microsoft Edge. Open the work profile in Edge and try the requested link again.")


def window_process(hwnd):
    get_pid = ctypes.windll.user32.GetWindowThreadProcessId
    get_pid.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    pid = wintypes.DWORD()
    get_pid(hwnd, ctypes.byref(pid))
    return pid.value


def edge_windows(executable):
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    expected = os.path.normcase(str(Path(executable).resolve()))
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows = set()

    @callback
    def visit(hwnd, _):
        name = ctypes.create_unicode_buffer(64)
        if not user.IsWindowVisible(hwnd) or not user.GetClassNameW(hwnd, name, len(name)) or name.value != "Chrome_WidgetWin_1":
            return True
        pid = window_process(hwnd)
        process = kernel.OpenProcess(0x1000, False, pid)
        if process:
            try:
                path = ctypes.create_unicode_buffer(4096)
                length = wintypes.DWORD(len(path))
                if kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(length)):
                    if os.path.normcase(path.value) == expected:
                        windows.add((hwnd, pid))
            finally:
                kernel.CloseHandle(process)
        return True

    user.EnumWindows(visit, 0)
    return windows


_LABELS = {"description", "issue description", "描述", "工单描述", "status", "状态",
           "assignee", "reporter", "priority", "components", "labels", "activity", "comments"}
_EMPTY = re.compile(r"^(?:no description(?: (?:has been )?(?:provided|added))?|add (?:a )?description"
                    r"|click to add(?: a)? description|暂无描述|没有描述|添加描述)(?:[.!。…]+)?$", re.I)


def work_edge_evidence(view, heading):
    rows = view.get("rows") or []
    headings = [(index, row) for index, row in enumerate(rows) if row["kind"] == "heading"]
    title = (headings[0][1]["name"] if headings else view.get("title", ""))[:300]
    view_title = view.get("title", "")
    alert = next((row["name"] for row in rows if row["kind"] == "alert"), "")
    detail = next((row["name"] for row in rows if row["kind"] == "text"), "")[:400]
    result = {"url": _shown_url(view["url"]), "title": title or view_title, "alert": alert[:400], "detail": detail}
    key = jira_key(result["url"])
    if key and title and any(row["name"].strip().upper() == key for row in rows):
        issue = result["jira_issue"] = {"key": key, "title": title}
        for index, row in enumerate(rows):
            label, _, value = row["name"].partition(":")
            label = label.strip().casefold()
            if label in {"status", "状态"}:
                following = rows[index + 1]["name"] if index + 1 < len(rows) and rows[index + 1]["kind"] in {
                    "text", "button"
                } else ""
                if status := (value.strip() or following):
                    issue["status"] = status[:160]
            if label in {"description", "issue description", "描述", "工单描述"} and "description_state" not in issue:
                parts = [value.strip()] if value.strip() else []
                for following in rows[index + 1:]:
                    name = following["name"]
                    if following["kind"] in {"heading", "alert"} or name.strip(": ").casefold() in _LABELS:
                        break
                    if following["kind"] in {"text", "link"} or _EMPTY.fullmatch(name):
                        parts.append(name)
                description = " ".join(parts).strip()
                if description:
                    if _EMPTY.fullmatch(description):
                        issue["description_state"] = "empty"
                    else:
                        issue.update(description_state="present", description=description[:1600])
                        if len(description) > 1600:
                            issue["description_truncated"] = True

    if heading:
        parents, sections = [], []
        for index, row in headings:
            level = row.get("level") or 2
            while parents and parents[-1][0] >= level:
                parents.pop()
            parents.append((level, row["name"]))
            sections.append((index, level, row["name"], " > ".join(name for _, name in parents)))
        query = heading.casefold()
        matches = [item for item in sections if item[2].casefold() == query or
                   (" > " + item[3].casefold()).endswith(" > " + query)]
        result["section_matches"] = len(matches)
        if len(matches) == 1:
            start, level, name, path = matches[0]
            end = next((index for index, depth, _, _ in sections if index > start and depth <= level), len(rows))
            if passage := " ".join(row["name"] for row in rows[start + 1:end] if row["kind"] in {"text", "link"}):
                result["section"] = {"title": title, "heading": name, "path": path, "passage": passage[:1200]}
        else:
            result["heading_choices"] = [item[3][:240] for item in (matches or sections)[:8]]
    check_barrier(result)
    return result


class WorkEdgeBrowser(OperationalBrowser):
    observe_only = True

    def __init__(self, session_id, workspace, url, profile=""):
        super().__init__(session_id, workspace, url)
        self.profile, self.executable = profile, find_edge()
        self.window = None
        self.visible_url = url

    @property
    def target_url(self):
        return self.visible_url

    def status(self):
        state = "closed" if self.closed or (self.window and window_process(self.window[0]) != self.window[1]) else (
            "opening" if not self.window or (self.startup and not self.startup.done()) else
            "manual" if self.manual else "agent")
        result = {"state": state, "url": _shown_url(self.visible_url), "read_only": True, "work_edge": True}
        if state == "manual" and self.manual_reason:
            result.update(reason=self.manual_reason, sign_in_ready=self.sign_in_ready)
        return result

    async def _new_window(self):
        previous = edge_windows(self.executable)
        try:
            subprocess.Popen(edge_window_args(self.executable, self.entry_url, self.profile),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise _blocked("Windows could not open a new window in your regular Edge profile.") from exc
        deadline = asyncio.get_running_loop().time() + 9
        while asyncio.get_running_loop().time() < deadline and not self.closed:
            opened = edge_windows(self.executable) - previous
            if len(opened) == 1:
                self.window = opened.pop()
                return
            if len(opened) > 1:
                break
            await asyncio.sleep(.15)
        if self.closed:
            raise _stopped()
        raise _blocked("Agent Lab could not identify its new Edge window. Open the requested page again.")

    async def _probe(self, *, read=False):
        if not self.window or self.closed or window_process(self.window[0]) != self.window[1]:
            raise _stopped()
        hwnd, pid = self.window
        script = Path(__file__).with_name("work_edge_uia.py")
        command = [sys.executable, "-I", "-B", str(script), str(hwnd), str(pid), self.entry_url, "read" if read else "status"]
        try:
            process = await asyncio.create_subprocess_exec(*command, stdin=subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=child_environment(),
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            raise _blocked("The work Edge window opened. Windows could not start its accessibility reader.") from exc
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), 12)
        except (TimeoutError, asyncio.CancelledError) as exc:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise _blocked("The work Edge window opened. Windows accessibility did not respond.") from exc
        try:
            data = json.loads(stdout)
            if process.returncode or not isinstance(data, dict):
                raise ValueError()
        except ValueError as exc:
            raise _blocked("The work Edge window opened. Windows could not read the approved page through accessibility.") from exc
        if data.get("closed"):
            raise _stopped()
        if (url := data.get("url", "")).startswith(("https://", "http://")):
            self.visible_url = url
        return data

    def _login_reason(self, view):
        if not view.get("url"):
            return "Wait for the requested page in your work Edge window, then select Return to Agent."
        if view.get("sign_in") or not self.same_origin(view["url"]) or LOGIN_ROUTE.search(urlsplit(view["url"]).path):
            return "Complete any sign-in in the work Edge window, then select Return to Agent."
        return ""

    async def _wait_for_page(self):
        deadline = asyncio.get_running_loop().time() + 5
        while True:
            view = await self._probe()
            if view.get("target") and not view.get("sign_in"):
                return view
            if asyncio.get_running_loop().time() >= deadline:
                return view
            await asyncio.sleep(.2)

    async def open(self, *, for_agent=False):
        await self._new_window()
        view = await self._wait_for_page() if for_agent else await self._probe()
        self.manual = not for_agent or not view.get("target") or bool(self._login_reason(view))
        self.manual_reason = self._login_reason(view) or (
            "Open the approved item in your work Edge window, then select Return to Agent." if self.manual else "")

    async def page_blocker(self):
        return self._login_reason(await self._probe())

    async def takeover(self):
        async with self.operation:
            self.manual, self.manual_reason = True, ""
            self.control_changed.clear()
        return self.status()

    async def resume(self):
        async with self.operation:
            view = await self._probe()
            self.manual_reason = self._login_reason(view)
            if not self.manual_reason and not view.get("target"):
                # Sign-in sometimes ends on the site home page. Use the same normal profile to reopen the exact item.
                await self._new_window()
                view = await self._wait_for_page()
                self.manual_reason = self._login_reason(view)
            if not view.get("target") and not self.manual_reason:
                self.manual_reason = "Open the requested item in your work Edge window, then select Return to Agent."
            if self.manual_reason:
                self.manual = True
                raise _blocked(self.manual_reason)
            self.manual = False
            self.control_changed.set()
        return self.status()

    async def reopen(self):
        return self.status()

    async def observe(self, heading=None, jira_fields=()):
        async with self.operation:
            if self.manual:
                raise _blocked("Return control of the work Edge window before reading.")
            deadline = asyncio.get_running_loop().time() + 4
            while True:
                view = await self._probe(read=True)
                reason = self._login_reason(view)
                if reason or not view.get("target"):
                    self.manual = True
                    self.manual_reason = reason or "Return to the requested item in your work Edge window."
                    self.control_changed.clear()
                    raise _blocked(self.manual_reason)
                result = work_edge_evidence(view, heading)
                if (has_jira_fields(result.get("jira_issue"), jira_fields) or result.get("section")
                        or asyncio.get_running_loop().time() >= deadline):
                    return result
                await asyncio.sleep(.2)

    async def close(self):
        self.closed = True
        self.control_changed.set()
        await self.stop_sign_in_watch()
        if self.startup and not self.startup.done() and self.startup is not asyncio.current_task():
            self.startup.cancel()
            await asyncio.gather(self.startup, return_exceptions=True)
