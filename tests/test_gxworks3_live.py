# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from contextlib import nullcontext
import csv
from pathlib import PureWindowsPath
import sys
from types import SimpleNamespace

import pytest

from gxworks3.live import (
    GX3LiveError, _program, _project_caption, _replace_st, _replacement_span, read_active_st, replace_active_st,
)
from gxworks3.live_ladder import _ordinary, _read_csv
from gxworks3.live_windows import GxWorks3Window, _Clipboard


def test_caption_path_must_match_or_have_an_exact_file_owner():
    path = PureWindowsPath(r"C:\projects\named-test-directory\LiveST.gx3")
    frame = "MELSOFT GX Works3 {} - [ProgPou [PRG] [ST] 118步]"
    assert _project_caption(frame.format(str(path)), path, lambda: False) == ("full_caption", False)
    assert _project_caption(frame.format(r"...st-directory\LiveST.gx3*"), path, lambda: True) == (
        "file_owner_and_abbreviated_caption", True)
    assert _project_caption(frame.format(r"...st-directory\LiveST.gx3"), path, lambda: False) is None
    assert _project_caption(frame.format(r"C:\other\LiveST.gx3"), path, lambda: True) is None
    assert _project_caption(frame.format("LiveST.gx3"), path, lambda: True) is None
    assert _program(10, "ProgPou [PRG] [ST] 118步").name == "ProgPou"
    assert _program(12, "ProgPou [Local Label]") is None


def test_span_requires_unique_occurrence_and_expected_current_body():
    assert _replacement_span("IF x THEN\r\n  x := 7;\r\nEND_IF;\r\n", "7;", "8;", None) == (
        "IF x THEN\n  x := ", "7;", "8;", "IF x THEN\n  x := 8;\nEND_IF;\n")
    with pytest.raises(GX3LiveError, match="多个匹配"):
        _replacement_span("aaaa", "aa", "b", None)
    with pytest.raises(GX3LiveError, match="预期正文"):
        _replacement_span("x := 7;", "7", "8", "x := 1;")


def test_obscured_st_editor_is_found_from_hwnds_and_must_remain_in_its_host():
    parents = {21: 20, 22: 21, 23: 22, 24: 20}
    info = {
        21: SimpleNamespace(automation_id="TextEditCtrl"),
        22: SimpleNamespace(automation_id="m_splitContainer"),
        23: SimpleNamespace(automation_id="m_editor", control_type="Pane",
                            class_name="WindowsForms10.Window.8.app.0", element=SimpleNamespace(CurrentName="x := 1;")),
        24: SimpleNamespace(automation_id="m_editor", control_type="Pane",
                            class_name="WindowsForms10.Window.8.app.0", element=SimpleNamespace(CurrentName="wrong")),
    }

    def enumerate_children(page, callback, data):
        assert page == 20
        for hwnd in parents:
            callback(hwnd, data)

    def window_from_handle(*, handle):
        assert handle in parents  # Only physical child HWNDs are queried via UIA.
        return SimpleNamespace(wrapper_object=lambda: SimpleNamespace(handle=handle, element_info=info[handle]))

    window = object.__new__(GxWorks3Window)
    window.pid = 100
    window._pid = lambda hwnd: 100
    window.assert_target = lambda: SimpleNamespace(handle=20)
    window.gui = SimpleNamespace(EnumChildWindows=enumerate_children, GetParent=parents.get,
                                 IsWindow=lambda hwnd: hwnd in parents)
    window.pywinauto = SimpleNamespace(Desktop=lambda **_: SimpleNamespace(window=window_from_handle))
    editor = window.st_editor()
    # The covered editor has no writable/focus properties in this observation.
    assert editor.source() == "x := 1;"
    parents[23] = 20
    with pytest.raises(GX3LiveError, match="离开活动页"):
        editor.source()


class _Editor:
    def __init__(self, before, selections, observed_after, *, receipt_error=False):
        self.before = before
        self.selections = iter(selections)
        self.observed_after = observed_after
        self.receipt_error = receipt_error
        self.calls = []
        self.restore_status = "restored"

    def st_editor(self):
        return self

    def source(self):
        return self.before

    def clipboard(self):
        return nullcontext(self)

    def focus(self):
        self.calls.append("focus")

    def keys(self, value):
        self.calls.append(value)

    def select_right(self, length):
        self.calls.append(("selected", length))

    def jump_line(self, line, line_count):
        self.calls.append(("jump", line, line_count))

    def copy(self):
        return next(self.selections)

    def replace(self, new):
        self.calls.append(("replace", new))

    def confirm_source(self, expected):
        assert self.observed_after == expected

    def receipt(self):
        if self.receipt_error:
            raise GX3LiveError("GX3_LIVE_WINDOW_CHANGED", "窗口已改变")
        return dict(program="ProgPou", project_saved=False, plc_downloaded=False)


@pytest.mark.parametrize("version,verified", [
    ("1.128.0.1", True), ("1.130.0.1", True), ("1.123.0.1", False), ("2.0.0.0", False), ("", False),
])
def test_st_window_uses_bound_editor_across_versions(tmp_path, monkeypatch, version, verified, synthetic_gx3_access):
    from gxworks2.finder import GXWorks2Finder
    from gxworks3 import live_windows
    from tests.test_gx3_offline import archive, config

    project = tmp_path / "active.gx3"
    project.write_bytes(archive({"Config.xml": config()}))
    target = dict(process_id=42, project_path=project, program="ProgPou")
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    monkeypatch.setattr(live_windows.ctypes, "windll", SimpleNamespace(kernel32=object()), raising=False)
    monkeypatch.setattr(GXWorks2Finder, "_process_image", lambda kernel, pid: "GXW3.exe")
    monkeypatch.setattr(GXWorks2Finder, "_process_started", lambda kernel, pid: 123)
    monkeypatch.setattr(GXWorks2Finder, "_file_version", lambda image: version)
    event = SimpleNamespace(CreateMutex=lambda *_: SimpleNamespace(Close=lambda: None),
                            WaitForSingleObject=lambda *_: 0, WAIT_OBJECT_0=0, WAIT_ABANDONED=128,
                            ReleaseMutex=lambda lock: None)
    captions = {10: f"MELSOFT GX Works3 {project}", 30: "ProgPou [PRG] [ST]"}
    gui = SimpleNamespace(EnumWindows=lambda callback, data: callback(10, data),
                          GetClassName={10: "GXW3FrameWnd", 20: "MDIClient"}.get,
                          IsWindowVisible=bool, IsWindow=bool, IsWindowEnabled=bool,
                          GetParent={20: 10, 30: 20}.get, GetWindowText=captions.get,
                          SendMessageTimeout=lambda *_: (1, 30))
    process = SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, 42))
    monkeypatch.setattr(live_windows, "_windows", lambda: (gui, process, SimpleNamespace(SMTO_ABORTIFHUNG=2), event, None))
    monkeypatch.setattr(GxWorks3Window, "_children", lambda window, parent: [20])
    monkeypatch.setattr(live_windows, "_project_caption", lambda title, path, owns: ("full_caption", False))
    editor = _Editor("y := 7;", ["y := ", "7"], "y := 8;")
    monkeypatch.setattr(GxWorks3Window, "st_editor", lambda window: editor)

    read = read_active_st(**target)
    assert read["source"] == "y := 7;"
    written = replace_active_st(**target, old="7", new="8", expected_source=read["source"])
    assert written["status"] == "verified" and written["edit_dispatched"]
    for receipt in (read, written):
        assert receipt["software_version"] == (version or None)
        assert receipt["previously_verified"] is verified
        assert not receipt["project_saved"]
    captions[30] = "Other [PRG] [ST]"
    with pytest.raises(GX3LiveError) as failure:
        replace_active_st(**target, old="7", new="8")
    assert failure.value.code == "GX3_LIVE_ACTIVE_PAGE_MISMATCH" and not failure.value.edit_dispatched
    assert editor.calls.count(("replace", "8")) == 1


def test_only_the_verified_st_selection_is_replaced_and_full_source_is_read_back():
    editor = _Editor("x := 1;\r\ny := 7;", ["y := ", "7"], "x := 1;\ny := 8;")
    receipt = _replace_st(editor, "7", "8", None)
    assert receipt == dict(status="verified", edit_dispatched=True, program="ProgPou", project_saved=False,
                           plc_downloaded=False, clipboard_status="restored")
    assert editor.calls == ["focus", ("jump", 2, 2), ("selected", 5), "{RIGHT}", ("selected", 1), ("replace", "8")]


def test_st_rejects_anchor_drift_before_edit_and_reports_drift_after_dispatch():
    editor = _Editor("y := 7;", ["x := "], "y := 8;")
    with pytest.raises(GX3LiveError) as failure:
        _replace_st(editor, "7", "8", None)
    assert failure.value.code == "GX3_ST_ANCHOR_MISMATCH"
    assert not failure.value.edit_dispatched
    assert editor.calls == ["focus", "^{HOME}", ("selected", 5)]

    editor = _Editor("y := 7;", ["y := ", "7"], "y := 8;", receipt_error=True)
    with pytest.raises(GX3LiveError) as failure:
        _replace_st(editor, "7", "8", None)
    assert failure.value.code == "GX3_LIVE_WINDOW_CHANGED"
    assert failure.value.edit_dispatched


def test_clipboard_refuses_opaque_formats_before_the_editor_copies():
    api = SimpleNamespace(CF_TEXT=1, CF_OEMTEXT=7, CF_UNICODETEXT=13, CF_LOCALE=16,
                          EnumClipboardFormats=lambda previous: 49161)
    clipboard = _Clipboard(None, api, 1)
    clipboard._open = nullcontext
    with pytest.raises(GX3LiveError) as failure:
        clipboard.snapshot()
    assert failure.value.code == "GX3_ST_CLIPBOARD_FORMAT_UNSUPPORTED"
    assert not clipboard.modified


def test_ld_csv_rejects_lossy_columns_or_unrecognized_pou_conversion(tmp_path):
    target = tmp_path / "ld.csv"
    header = [["MAIN"], ["PLC Information", "FX5U"], ["Step", "Line", "Instruction", "I/O", "Blank", "PI", "Note"]]

    def write(record):
        with target.open("w", encoding="utf-16", newline="") as out:
            csv.writer(out, delimiter="\t").writerows([*header, record])

    write(["0", "", "OUT", "M0", "", "", ""])
    _ordinary(_read_csv(target))
    write(["0", "", "CALL", "fbInstance", "", "", ""])
    with pytest.raises(GX3LiveError) as failure:
        _ordinary(_read_csv(target))
    assert failure.value.code == "GX3_LD_CSV_NON_ORDINARY"
    write(["0", "", "OUT", "M0", "", "", "", "lost"])
    with pytest.raises(GX3LiveError) as failure:
        _read_csv(target)
    assert failure.value.code == "GX3_LD_CSV_EXTRA_COLUMNS"


def test_ld_accepts_native_fx5u_grouped_operands_and_compatibility_continuations():
    headers = (
        ("MAIN",), ("PLC信息:", "三菱 GX Works2 兼容"),
        ("步号", "行间声明", "指令", "I/O(软元件)", "空白栏", "PI声明", "注解"),
    )
    rows = headers + (
        ("0", "", "LD", "SM400", "", "", ""),
        ("", "", "MOV", "K123 D0", "", "", ""),
        ("", "", "OUT", "T0 K10", "", "", ""),
        ("", "", "OUTH", "T1 K10", "", "", ""),
        ("", "", "OUTHS", "T2 K10", "", "", ""),
        ("", "", "OUT", "ST0 K10", "", "", ""),
        ("", "", "OUT", "LC0 K10", "", "", ""),
        ("", "", "ADD", "D0 D1", "", "", ""),
        ("", "", "", "D2", "", "", ""),
        ("", "", "END", "", "", "", ""),
    )
    _ordinary(rows)
    with pytest.raises(GX3LiveError, match="MOV 操作数个数"):
        _ordinary(headers + (("", "", "MOV", "K123 D0 D1", "", "", ""),))
    with pytest.raises(GX3LiveError, match="未支持的梯形图字段"):
        _ordinary(headers + (("", "", "MOV", "K123\tD0", "", "", ""),))
    with pytest.raises(GX3LiveError, match="续行操作数没有对应指令"):
        _ordinary(headers + (("", "", "", "D0", "", "", ""),))
