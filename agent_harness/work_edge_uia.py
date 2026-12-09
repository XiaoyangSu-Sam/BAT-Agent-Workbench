"""Read a single approved Edge document through the Windows UI Automation COM interfaces."""
import ctypes
from ctypes import wintypes
from contextlib import ExitStack
from enum import IntEnum
import json
import re
import sys
import time
from urllib.parse import parse_qs, urlsplit
from uuid import UUID


_POINTER = ctypes.c_void_p
_OUT = ctypes.POINTER(_POINTER)
_HRESULT = wintypes.LONG
_DESCENDANTS = 4
_DOCUMENT = 50030
_BUTTON, _COMBO, _EDIT, _LINK, _TEXT = 50000, 50003, 50004, 50005, 50020
_CONTROL_TYPE, _OFFSCREEN, _IS_PASSWORD, _ARIA_ROLE, _HEADING_LEVEL = 30003, 30022, 30019, 30101, 30173
_VT_INT, _VT_TEXT, _VT_BOOL = 3, 8, 11


# COM slot numbers include IUnknown. They match the Windows SDK UIAutomationClient.h interfaces.
class Automation(IntEnum):
    COMPARE = 3
    FROM_HANDLE = 6
    CONTROL_WALKER = 14
    PROPERTY_CONDITION = 23
    AND_CONDITION = 25


class Element(IntEnum):
    FIND_FIRST = 5
    PROPERTY = 10
    PATTERN = 14
    PROCESS = 20
    CONTROL_TYPE = 21
    LOCAL_ROLE = 22
    NAME = 23
    CLASS_NAME = 30
    PASSWORD = 35


class TreeWalker(IntEnum):
    FIRST_CHILD = 4
    NEXT_SIBLING = 6


def guid(value):
    return (ctypes.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


class _Record(ctypes.Structure):
    _fields_ = [("record", _POINTER), ("info", _POINTER)]


class _VariantData(ctypes.Union):
    _fields_ = [("integer", wintypes.LONG), ("boolean", ctypes.c_short), ("text", _POINTER), ("record", _Record)]


class _Variant(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3), ("data", _VariantData)]


def check(result):
    if result < 0:
        raise OSError(f"Windows accessibility returned 0x{result & 0xFFFFFFFF:08X}")


def api(library, name, restype, *types):
    function = getattr(library, name)
    function.argtypes, function.restype = types, restype
    return function


class Interface:
    def __init__(self, ptr):
        self.ptr = ptr
        self.table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents if ptr else None

    def __bool__(self):
        return bool(self.ptr)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self:
            self.method(2, wintypes.ULONG)(self.ptr)

    def method(self, slot, result, *types):
        return ctypes.WINFUNCTYPE(result, _POINTER, *types)(self.table[slot])

    def get(self, slot, result_type, types=(), args=()):
        value = result_type()
        method = self.method(slot, _HRESULT, *types, ctypes.POINTER(result_type))
        check(method(self.ptr, *args, ctypes.byref(value)))
        return value

    def interface(self, slot, types=(), args=()):
        return Interface(self.get(slot, _POINTER, types, args))

    def text(self, slot):
        value = self.get(slot, _POINTER)
        try:
            return ctypes.wstring_at(value) if value else ""
        finally:
            free_string(value)

    def property(self, identifier):
        value = self.get(Element.PROPERTY, _Variant, (ctypes.c_int,), (identifier,))
        try:
            if value.type == _VT_INT:
                return value.data.integer
            if value.type == _VT_TEXT and value.data.text:
                return ctypes.wstring_at(value.data.text)
            return None
        finally:
            clear_variant(ctypes.byref(value))


ole = ctypes.WinDLL("ole32", use_last_error=True)
oleacc = ctypes.WinDLL("oleacc", use_last_error=True)
oleaut = ctypes.WinDLL("oleaut32", use_last_error=True)
free_string = api(oleaut, "SysFreeString", None, _POINTER)
clear_variant = api(oleaut, "VariantClear", _HRESULT, ctypes.POINTER(_Variant))
initialize = api(ole, "CoInitializeEx", _HRESULT, _POINTER, wintypes.DWORD)
uninitialize = api(ole, "CoUninitialize", None)
create_instance = api(ole, "CoCreateInstance", _HRESULT, _POINTER, _POINTER, wintypes.DWORD, _POINTER, _OUT)
accessible_window = api(oleacc, "AccessibleObjectFromWindow", _HRESULT, wintypes.HWND, wintypes.DWORD, _POINTER, _OUT)
_UIA_CLSID = guid("FF48DBA4-60EF-4201-AA87-54103EEF594E")
_UIA_ID = guid("30CBE57D-D9D0-452A-AB13-7AC5AC4825EE")
_VALUE_ID = guid("A94CD8B1-0844-4CD6-9D2D-640537AB39E9")
_ACCESSIBLE_ID = guid("618736E0-3C3D-11CF-810C-00AA00389B71")


def condition(automation, property_id, value):
    option = _Variant()
    if isinstance(value, bool):
        option.type, option.data.boolean = _VT_BOOL, -1 if value else 0
    else:
        option.type, option.data.integer = _VT_INT, value
    return automation.interface(Automation.PROPERTY_CONDITION, (ctypes.c_int, _Variant), (property_id, option))


def find_first(element, condition):
    return element.interface(Element.FIND_FIRST, (ctypes.c_int, _POINTER), (_DESCENDANTS, condition.ptr))


def document_url(document):
    if document:
        with document.interface(Element.PATTERN, (ctypes.c_int, _POINTER), (10002, _VALUE_ID)) as value:
            if value:
                return value.text(4)  # IUIAutomationValuePattern::get_CurrentValue
    return ""


def origin(url):
    return url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80)


def item_id(url):
    if key := re.search(r"/(?:browse|issues)/([A-Z][A-Z0-9_]*-[1-9][0-9]*)(?:/|$)", url.path, re.I):
        return "jira", key[1].upper()
    if page := re.search(r"/spaces/[^/]+/pages/([0-9]+)(?:/|$)", url.path):
        return "confluence", page[1]
    if url.path.endswith("/viewpage.action"):
        page_ids = parse_qs(url.query).get("pageId", [])
        if len(page_ids) == 1 and page_ids[0].isdecimal():
            return "confluence", page_ids[0]
    return "path", url.path.rstrip("/")


def document_rows(document, walker):
    rows = []
    remaining = 1800

    def visit(parent, depth):
        nonlocal remaining
        if depth > 25:
            return
        child = walker.interface(TreeWalker.FIRST_CHILD, (_POINTER,), (parent.ptr,))
        while child:
            with child:
                if not remaining or len(rows) >= 360:
                    return
                remaining -= 1
                control = child.get(Element.CONTROL_TYPE, ctypes.c_int).value
                if control not in {_EDIT, _COMBO, _DOCUMENT} and not child.get(Element.PASSWORD, wintypes.BOOL).value:
                    role = child.property(_ARIA_ROLE) or child.text(Element.LOCAL_ROLE)
                    kind = role if role in {"heading", "alert"} else {
                        _TEXT: "text", _LINK: "link", _BUTTON: "button",
                    }.get(control)
                    name = " ".join(child.text(Element.NAME).split()) if kind else ""
                    if name:
                        row = {"kind": kind, "name": name[:1600]}
                        if kind == "heading":
                            level = child.property(_HEADING_LEVEL)
                            if isinstance(level, int) and 80051 <= level <= 80059:
                                row["level"] = level - 80050
                        rows.append(row)
                    else:
                        visit(child, depth + 1)
                child = walker.interface(TreeWalker.NEXT_SIBLING, (_POINTER,), (child.ptr,))

    visit(document, 0)
    return rows


def probe(hwnd, owner_pid, expected, read_content):
    check(initialize(None, 2))
    try:
        pointer = _POINTER()
        check(create_instance(_UIA_CLSID, None, 1, _UIA_ID, ctypes.byref(pointer)))
        with Interface(pointer) as automation, ExitStack() as stack:
            window = stack.enter_context(automation.interface(Automation.FROM_HANDLE, (wintypes.HWND,), (hwnd,)))
            if (not window or window.get(Element.PROCESS, ctypes.c_int).value != owner_pid
                    or window.text(Element.CLASS_NAME) != "Chrome_WidgetWin_1"):
                return {"closed": True}
            document_type = stack.enter_context(condition(automation, _CONTROL_TYPE, _DOCUMENT))
            visible = stack.enter_context(condition(automation, _OFFSCREEN, False))
            in_view = stack.enter_context(automation.interface(Automation.AND_CONDITION, (_POINTER, _POINTER),
                                                              (document_type.ptr, visible.ptr)))
            document = stack.enter_context(find_first(window, in_view))
            if not document:
                pointer = _POINTER()
                if accessible_window(hwnd, 0xFFFFFFFC, _ACCESSIBLE_ID, ctypes.byref(pointer)) >= 0 and pointer:
                    stack.enter_context(Interface(pointer))
                for _ in range(8):
                    time.sleep(.15)
                    document = stack.enter_context(find_first(window, in_view))
                    if document:
                        break
            address = document_url(document)
            current = urlsplit(address)
            if current.scheme not in {"http", "https"} or current.username is not None:
                return {}
            expected = urlsplit(expected)
            result = {"url": address, "target": False}
            if origin(current) != origin(expected) or item_id(current) != item_id(expected):
                return result

            with condition(automation, _IS_PASSWORD, True) as password, automation.interface(
                    Automation.AND_CONDITION, (_POINTER, _POINTER), (password.ptr, visible.ptr)) as visible_password:
                with find_first(document, visible_password) as password_field:
                    title = document.text(Element.NAME)
                    if password_field or re.match(r"^\s*(?:sign in|log in|verify your identity)\b", title, re.I):
                        return {**result, "sign_in": True}
            result["target"] = True
            if read_content:
                with automation.interface(Automation.CONTROL_WALKER) as walker:
                    rows = document_rows(document, walker)
                with find_first(window, in_view) as current_document:
                    if not current_document or document_url(current_document) != address or not automation.get(
                            Automation.COMPARE, wintypes.BOOL, (_POINTER, _POINTER),
                            (document.ptr, current_document.ptr)).value:
                        return {}
                return {**result, "title": title, "rows": rows}
            return result
    finally:
        uninitialize()


if __name__ == "__main__":
    print(json.dumps(probe(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4] == "read")))
