# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bounded, Unicode-aware edits using system-marshalled RichEdit messages."""
import ctypes
from functools import lru_cache
from ctypes import wintypes
from .engineering_errors import NativeEngineeringDriverError


def editor_handle(document):
    controls = [w for w in document.descendants(class_name='RichEdit20W') if w.control_id() == 100]
    if len(controls) != 1:
        raise NativeEngineeringDriverError('ST 编辑器的原生文本控件不明确。')
    return controls[0].handle


def require_writable_editor(document, editor, process_id):
    import win32gui
    import win32process

    if (not win32gui.IsChild(document.handle, editor)
            or win32gui.GetClassName(editor) != 'RichEdit20W'
            or win32gui.GetDlgCtrlID(editor) != 100
            or win32process.GetWindowThreadProcessId(editor)[1] != process_id
            or not win32gui.IsWindowEnabled(editor)
            or win32gui.GetWindowLong(editor, -16) & 0x800):  # ES_READONLY
        raise NativeEngineeringDriverError('目标 ST 编辑器结构、进程或写入状态无法确认。',
                                           observation={'code': 'GX2_ST_UI_LAYOUT_UNCONFIRMED'})


@lru_cache(maxsize=1)
def _timeout_message():
    send = ctypes.WinDLL('user32', use_last_error=True).SendMessageTimeoutW
    send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    send.restype = wintypes.LPARAM
    return send


def _send(hwnd, message, wparam=0, lparam=0):
    result = ctypes.c_size_t()
    send = _timeout_message()
    if not send(hwnd, message, wparam, lparam, 0x22, 2000, ctypes.byref(result)):
        raise NativeEngineeringDriverError("RichEdit 消息未获确认；需重新读取当前编辑页。")
    return result.value


def read_text(hwnd):
    size = _send(hwnd, 0x000E) + 1  # WM_GETTEXTLENGTH
    buf = ctypes.create_unicode_buffer(size)
    count = _send(hwnd, 0x000D, size, ctypes.addressof(buf))
    if count != size - 1 or _send(hwnd, 0x000E) != size - 1:
        raise NativeEngineeringDriverError("RichEdit 正文在读取期间发生变化。")
    return buf.value


def normalized(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def changed_range(old, new):
    start = 0
    limit = min(len(old), len(new))
    while start < limit and old[start] == new[start]:
        start += 1
    suffix = 0
    while suffix < limit - start and old[-1-suffix] == new[-1-suffix]:
        suffix += 1
    return start, len(old) - suffix, new[start:len(new) - suffix]


def _selection(hwnd):
    left, right = wintypes.DWORD(), wintypes.DWORD()
    _send(hwnd, 0x00B0, ctypes.addressof(left), ctypes.addressof(right))
    return left.value, right.value


def replace_text(hwnd, expected, target, check_page, *, span=None, expected_raw=None):
    check_page()
    raw = read_text(hwnd)
    old, new = normalized(raw), normalized(target)
    if '\x00' in new or old != normalized(expected) or (expected_raw is not None and raw != expected_raw):
        raise NativeEngineeringDriverError("活动 ST 正文与预期旧值不同，或新正文包含空字符。")
    lo, hi, inserted = span if span is not None else changed_range(old, new)
    if not 0 <= lo <= hi <= len(old) or old[:lo] + inserted + old[hi:] != new:
        raise NativeEngineeringDriverError("ST 选区与目标文本不匹配。")
    if old != new:
        # RichEdit 2.0 uses one CR per paragraph; wrapped display lines cannot
        # be used as logical source lines.
        start = len(old[:lo].encode('utf-16-le')) // 2
        end = start + len(old[lo:hi].encode('utf-16-le')) // 2
        check_page()
        original = _selection(hwnd)
        first_line = _send(hwnd, 0x00CE)  # EM_GETFIRSTVISIBLELINE
        _send(hwnd, 0x00B1, start, end)  # EM_SETSEL
        check_page()
        if read_text(hwnd) != raw:
            raise NativeEngineeringDriverError("设置选区后 ST 正文发生变化。")
        if _selection(hwnd) != (start, end):
            raise NativeEngineeringDriverError("ST 选区已改变。")
        buf = ctypes.create_unicode_buffer(inserted.replace('\n', '\r'))
        try:
            _send(hwnd, 0x00C2, 1, ctypes.addressof(buf))  # undoable EM_REPLACESEL
        except NativeEngineeringDriverError:
            # A synchronous call may have timed out after dispatch. Read the
            # bound document once before reporting an indeterminate outcome.
            pass
        try:
            check_page()
            actual = read_text(hwnd)
            if normalized(actual) != new:
                raise NativeEngineeringDriverError("ST 编辑命令后，当前正文与预期结果不同。")
            caret = start + len(inserted.encode('utf-16-le')) // 2
            if _selection(hwnd) == (caret, caret):
                def relocated(position):
                    if position <= start:
                        return position
                    if position >= end:
                        return position + caret - end
                    return min(position, caret)

                _send(hwnd, 0x00B1, *map(relocated, original))
                scroll = first_line - _send(hwnd, 0x00CE)
                if scroll:
                    _send(hwnd, 0x00B6, 0, scroll)  # EM_LINESCROLL
            check_page()
            actual = read_text(hwnd)
            if normalized(actual) != new:
                raise NativeEngineeringDriverError("ST 正文在完成核对期间改变。")
        except Exception as error:
            raise NativeEngineeringDriverError(str(error), observation={
                'edit_dispatched': True, 'status': 'unconfirmed', 'write_scope': 'selection',
                'read_source': 'active_richedit'}) from error
        return actual
    return raw
