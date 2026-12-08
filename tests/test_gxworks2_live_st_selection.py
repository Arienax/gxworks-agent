# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

import ctypes
import sys

import pytest

from gxworks2 import rich_edit
from gxworks2.engineering_errors import NativeEngineeringDriverError


@pytest.mark.skipif(sys.platform != "win32", reason="uses a real Windows RichEdit 2.0 control")
def test_partial_richedit_preserves_unicode_paragraph_positions_and_undo():
    import win32gui

    library = ctypes.WinDLL("riched20.dll")
    handle = win32gui.CreateWindowEx(0, "RichEdit20W", "", 0x80000004, 0, 0, 200, 100, 0, 0, 0, None)
    try:
        old = "甲😀\r\nD0 := 1;\r\n尾"
        new = old.replace("1;", "42;")
        win32gui.SendMessage(handle, 0x000C, 0, old)
        assert rich_edit.replace_text(handle, old, new, lambda: None) == new
        assert win32gui.SendMessage(handle, 0x00C7, 0, 0)  # EM_UNDO
        assert rich_edit.read_text(handle) == old
    finally:
        win32gui.DestroyWindow(handle)
        del library


@pytest.mark.parametrize("current", ["old (edited)", "elsewhere"])
def test_source_change_never_dispatches_selection(monkeypatch, current):
    monkeypatch.setattr(rich_edit, "read_text", lambda hwnd: current)
    monkeypatch.setattr(rich_edit, "_send", lambda *args: pytest.fail("unexpected write"))
    with pytest.raises(NativeEngineeringDriverError, match="旧值"):
        rich_edit.replace_text(1, "old", "new", lambda: None)


@pytest.mark.parametrize("applied", [False, True])
def test_timeout_after_dispatch_reads_back_without_repeating_edit(monkeypatch, applied):
    text, pending, writes = ["old"], [(0, 0)], []
    monkeypatch.setattr(rich_edit, "read_text", lambda hwnd: text[0])
    monkeypatch.setattr(rich_edit, "_selection", lambda hwnd: pending[0])

    def send(hwnd, message, wparam=0, lparam=0):
        if message == 0x00B1:
            pending[0] = wparam, lparam
        elif message == 0x00C2:
            writes.append(ctypes.wstring_at(lparam))
            if applied:
                text[0] = writes[-1]
            raise NativeEngineeringDriverError("timeout")
        return 0

    monkeypatch.setattr(rich_edit, "_send", send)
    if applied:
        assert rich_edit.replace_text(1, "old", "new", lambda: None) == "new"
    else:
        with pytest.raises(NativeEngineeringDriverError) as exc:
            rich_edit.replace_text(1, "old", "new", lambda: None)
        assert exc.value.observation["edit_dispatched"]
    assert writes == ["new"]
