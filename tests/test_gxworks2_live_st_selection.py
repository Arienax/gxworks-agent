# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

import ctypes
import sys
from types import SimpleNamespace

import pytest

from gxworks2 import rich_edit
from gxworks2.engineering_errors import NativeEngineeringDriverError
from gxworks2.engineering_programs import ProgramEditor
from gxworks2.live_st import page_st_source, source_digest
from agent_runtime.tool_errors import ToolPreconditionError


def test_st_pages_join_exact_native_lines_and_stay_within_the_read_budget():
    source = ("(* 中文注释 *)\r\nD0 := (D0 +\r\n  1);\r\n" * 1600) + "D2 := 17;"
    read = {"status": "read", "source": source}
    with pytest.raises(ToolPreconditionError) as failure:
        page_st_source(read)
    assert failure.value.code == "READ_OBJECT_TOO_LARGE"
    pages = []
    start = 1
    while start is not None:
        page = page_st_source(read, start_line=start)
        assert page["source_sha256"] == source_digest(source)
        assert page["total_lines"] == 4801
        assert page["returned_range"]["start_line"] == start
        assert page["truncated"]
        pages.append(page["source"])
        start = page["next_start_line"]
    assert len(pages) > 1 and "".join(pages) == source


@pytest.mark.parametrize(("source", "digest", "replacement", "error_code"), [
    ("D0 := 17;\r\n", "stale", "42", "GX2_ST_STALE_SOURCE"),
    ("D0 := 17;\r\nD0 := 17;\r\n", None, "42", None),
    ("D0 := 17;\r\n", None, "(", "GX2_ST_SYNTAX_ERROR"),
])
def test_selection_preconditions_reject_before_writing(monkeypatch, source, digest, replacement, error_code):
    from gxworks2 import engineering_programs as programs

    document = SimpleNamespace(handle=5, window_text=lambda: "POU_01")
    desktop = SimpleNamespace(inspect=lambda: {}, _program_page=lambda *args: document,
                              _verify_read_page=lambda *args: None, _window=lambda: document, session=None,
                              ui=SimpleNamespace(_child_window_titles=lambda session: []))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        IsChild=lambda *args: True, GetClassName=lambda hwnd: "RichEdit20W",
        GetDlgCtrlID=lambda hwnd: 100, IsWindowEnabled=lambda hwnd: True, GetWindowLong=lambda *args: 0))
    monkeypatch.setattr(programs, "editor_handle", lambda doc: 10)
    monkeypatch.setattr(programs, "read_text", lambda hwnd: source)
    monkeypatch.setattr(programs, "replace_text", lambda *args, **kwargs: pytest.fail("selection write dispatched"))
    with pytest.raises(NativeEngineeringDriverError) as failure:
        ProgramEditor(desktop).edit_st_selection("POU_01", "17", replacement, prefix="D0 := ", suffix=";",
            expected_sha256="0" * 64 if digest == "stale" else source_digest(source), syntax_check=True)
    assert failure.value.observation.get("code") == error_code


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
