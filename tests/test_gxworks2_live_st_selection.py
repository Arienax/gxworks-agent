# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import ctypes
import re
import sys
from types import SimpleNamespace

import pytest

from gxworks2 import rich_edit
from gxworks2.engineering_errors import NativeEngineeringDriverError
from gxworks2.engineering_programs import ProgramEditor
from gxworks2.live_st import page_st_source, source_digest
from agent_runtime.tool_errors import ToolPreconditionError
from gxw.native_locale import function_st_title_pattern


@pytest.mark.parametrize(("locale", "title"), [
    ("en", "F [FUN: Bit] Program [ST] "),
    ("en", "F [FUN: Double Word[Signed]] Program [ST]"),
    ("en", "F [FUN: FLOAT (Single Precision)] Program [ST]"),
    ("en", "F [FUN: String(32)] Program [ST]"),
    ("zh-CN", "F [FUN: Bit] 程序本体 [ST]"),
    ("ja", "F [FUN: ビット] プログラム本体 [ST]"),
])
def test_native_st_function_title_uses_exact_owner_type_language_and_body(locale, title):
    pattern = function_st_title_pattern("F", language=locale)
    assert re.fullmatch(pattern, title)
    for mismatched in ("Foreign" + title[1:], title.replace("[FUN: ", "[FB: "),
                       title.replace("[ST]", "[LD]"), title.replace("F [FUN: ", "F [FUN: Unknown ")):
        assert not re.fullmatch(pattern, mismatched)


@pytest.mark.parametrize("version", ["1.615.0.1", "1.640.0.1"])
def test_unknown_native_version_can_only_create_a_public_live_st_driver(tmp_path, monkeypatch, version):
    from gxworks2 import engineering_driver
    from gxworks2.ui_observations import live_editor_version_tier, visible_engineering_layout_supported

    monkeypatch.setattr(engineering_driver, "inspect_native_language", lambda *args: "en")
    session = SimpleNamespace(process_id=1, window_handle=2, process_started="created",
                              executable="GD2.exe", software_version=version)
    options = (session, tmp_path / "project.gxw", "FX3U")
    with pytest.raises(NativeEngineeringDriverError, match="软件|版本"):
        engineering_driver.NativeEngineeringDriver(*options)
    assert engineering_driver.NativeEngineeringDriver(*options, _live_st=True).live_st_adapted
    assert live_editor_version_tier(version) == "adapted"
    assert not visible_engineering_layout_supported(version)


@pytest.mark.parametrize("damage", [None, "class", "id", "foreign", "readonly"])
def test_adapted_st_editor_requires_writable_process_owned_richedit(monkeypatch, damage):
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        IsChild=lambda *args: True, GetClassName=lambda h: "Edit" if damage == "class" else "RichEdit20W",
        GetDlgCtrlID=lambda h: 101 if damage == "id" else 100, IsWindowEnabled=lambda h: True,
        GetWindowLong=lambda *args: 0x800 if damage == "readonly" else 0))
    monkeypatch.setitem(sys.modules, "win32process",
                        SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, 2 if damage == "foreign" else 3)))
    if damage:
        with pytest.raises(NativeEngineeringDriverError) as error:
            rich_edit.require_writable_editor(SimpleNamespace(handle=5), 6, 3)
        assert error.value.observation["code"] == "GX2_ST_UI_LAYOUT_UNCONFIRMED"
    else:
        rich_edit.require_writable_editor(SimpleNamespace(handle=5), 6, 3)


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
