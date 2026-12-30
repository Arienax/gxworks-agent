# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import csv
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import mkdtemp
from types import SimpleNamespace

import pytest

from gxworks2.csv_manager import GXWORKS2_ENGLISH_HEADER, GXWORKS2_HEADER
from gxworks2.live_ladder import LiveLadderDiff, LiveLadderDiffError
from gxworks2.live_ladder_ui import LiveLadderWindow, _PROGRESS_TRANSITION, editor_blocked_state
from gxworks2.models import GXWorks2Session


def _program_rows():
    return [
        ["Project"],
        ["PLC信息:", "FXCPU FX3U/FX3UC"],
        GXWORKS2_HEADER.copy(),
        ["", "中文  声明", "", "", "", "", ""],
        ["0", "", "LD", "X0", "", "", ""],
        ["1", "", "OUT", "Y0", "", "PI 标记", "输出注解"],
        ["2", "", "MOV", "K100", "", "", ""],
        ["", "", "", "D10", "", "", ""],
        ["7", "", "END", "", "", "", ""],
    ]


def _edit():
    return [{
        "step": 0,
        "expected": {"op": "LD", "args": ["X0"]},
        "replacement": {"op": "LDI", "args": ["X1"]},
        "before": None,
        "after": {"op": "OUT", "args": ["Y0"]},
    }]


class _Window:
    def __init__(self, path):
        self.identity = SimpleNamespace(project_path=path, program_name="MAIN",
                                        cpu="FX3U/FX3UC", document=3, language="zh-CN")
        self.rows = _program_rows()
        self.exports = []
        self.imports = []
        self.change_before_submit = False
        self.apply_import = True
        self.drop_annotation = False
        self.timeout_after_import = False
        self.block_readback = False
        self.import_dialog_open = False
        self.timeout_after_export = False

    def inspect_live_ladder_target(self, session, *, project_path, program_name, activate=False):
        assert (self.identity.project_path, self.identity.program_name) == (project_path, program_name)
        if self.imports and self.import_dialog_open:
            raise LiveLadderDiffError("window_busy", "CSV dialog is still open")
        return self.identity

    def export_live_ladder_program(self, session, path, *, target):
        assert target == self.identity
        self.exports.append(path.name)
        if path.name == "before_submit.csv" and self.change_before_submit:
            self.rows[5][6] = "刚修改的注解"
        if path.name == "after_submit.csv" and self.block_readback:
            raise TimeoutError("readback unavailable")
        with path.open("w", encoding="utf-16", newline="") as handle:
            csv.writer(handle, delimiter="\t", quoting=csv.QUOTE_ALL).writerows(self.rows)
        if self.timeout_after_export:
            raise TimeoutError("native export has not completed")

    def import_live_ladder_program(self, session, path, *, target):
        assert target == self.identity
        assert self.exports == ["original.csv", "before_submit.csv"]
        self.imports.append(path.name)
        if self.apply_import:
            with path.open(encoding="utf-16", newline="") as handle:
                self.rows = list(csv.reader(handle, delimiter="\t"))
        if self.drop_annotation:
            self.rows[5][6] = ""
        if self.timeout_after_import:
            raise TimeoutError("native acknowledgment unavailable")


def _service(tmp_path, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr("gxworks2.live_ladder.DesktopResourceLock", nullcontext)
    monkeypatch.setattr("gxworks2.live_ladder.mkdtemp", lambda *, prefix: mkdtemp(prefix=prefix, dir=tmp_path))
    session = GXWorks2Session(1, 2, "title", "GD2.exe", process_started="start", software_version="1.635.0.1")
    path = tmp_path / "work.gxw"
    window = _Window(path)
    finder = SimpleNamespace(find_running=lambda *, process_id: session)
    return LiveLadderDiff(finder, window), window, session


def _apply(service, window, session, edits=None):
    return service.apply(session, project_path=window.identity.project_path,
                         program_name="MAIN", edits=_edit() if edits is None else edits)


@pytest.mark.parametrize("language", ["zh-CN", "en"])
def test_live_ladder_reads_and_replaces_only_after_complete_program_comparison(tmp_path, monkeypatch, language):
    service, window, session = _service(tmp_path, monkeypatch)
    window.identity.language = language
    if language == "en":
        window.rows[1][0] = "PLC Information:"
        window.rows[2] = GXWORKS2_ENGLISH_HEADER.copy()
    expected = [row.copy() for row in window.rows]
    read = service.read(session, project_path=window.identity.project_path, program_name="MAIN")
    assert read["instructions"][2] == {"step": 2, "op": "MOV", "args": ["K100", "D10"]}
    window.exports.clear()
    result = _apply(service, window, session)
    expected[4][2:4] = ["LDI", "X1"]
    assert result == {"status": "applied", "submitted": True, "verified": True,
                      "write_scope": "active_program_csv", "atomic_undo": False, "clipboard_status": "unchanged",
                      "readback": {"source": "independent_csv_export", "status": "matched"},
                      "software_version": "1.635.0.1", "version_support_tier": "verified"}
    assert window.rows == expected
    assert window.exports == ["original.csv", "before_submit.csv", "after_submit.csv"]
    assert window.imports == ["candidate.csv"]
    assert list(tmp_path.glob("gxworks-live-ladder-*")) == []


@pytest.mark.parametrize("change,code", [("context", "stale_instruction"), ("comment", "concurrent_edit"),
                                        ("session", "stale_session"), ("unsupported", "unsupported_edit")])
def test_live_ladder_refuses_stale_or_unsupported_work_before_import(tmp_path, monkeypatch, change, code):
    service, window, session = _service(tmp_path, monkeypatch)
    edits = _edit()
    if change == "context":
        edits[0]["after"]["args"] = ["Y1"]
    elif change == "comment":
        window.change_before_submit = True
    elif change == "session":
        session = replace(session, window_handle=100)
    elif change == "unsupported":
        edits[0]["replacement"]["args"] = ["D10"]
    with pytest.raises(LiveLadderDiffError) as caught:
        _apply(service, window, session, edits)
    assert caught.value.code == code
    assert caught.value.outcome == "not_submitted"
    assert window.imports == []


@pytest.mark.parametrize("observation,outcome", [("candidate", None), ("original", "original_observed"),
    ("comment_lost", "different_content_observed"), ("unavailable", "unknown")])
def test_live_ladder_reads_back_once_after_import_timeout(tmp_path, monkeypatch, observation, outcome):
    service, window, session = _service(tmp_path, monkeypatch)
    window.timeout_after_import = True
    window.apply_import = observation != "original"
    window.drop_annotation = observation == "comment_lost"
    window.block_readback = observation == "unavailable"
    if outcome is None:
        result = _apply(service, window, session)
        assert result["status"] == "applied"
        assert result["import_diagnostic"] == "native acknowledgment unavailable"
        work_directory = result["work_directory"]
    else:
        with pytest.raises(LiveLadderDiffError) as caught:
            _apply(service, window, session)
        assert caught.value.outcome == outcome
        work_directory = caught.value.work_directory
    assert window.imports == ["candidate.csv"]
    assert window.exports[-1] == "after_submit.csv"
    assert (Path(work_directory) / "candidate.csv").is_file()


def test_live_ladder_keeps_pending_export_files_and_reports_the_location(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.timeout_after_export = True
    with pytest.raises(LiveLadderDiffError, match="native export has not completed") as caught:
        service.read(session, project_path=window.identity.project_path, program_name="MAIN")
    assert caught.value.code == "export_failed"
    assert (Path(caught.value.work_directory) / "program.csv").is_file()
    assert caught.value.work_directory in str(caught.value)
    assert window.exports == ["program.csv"]
    assert window.imports == []


def test_live_ladder_keeps_pending_import_files_without_exporting_through_its_dialog(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.apply_import = False
    window.timeout_after_import = True
    window.import_dialog_open = True
    with pytest.raises(LiveLadderDiffError, match="CSV dialog is still open") as caught:
        _apply(service, window, session)
    assert caught.value.outcome == "unknown"
    assert (Path(caught.value.work_directory) / "candidate.csv").is_file()
    assert caught.value.work_directory in str(caught.value)
    assert window.exports == ["original.csv", "before_submit.csv"]
    assert window.imports == ["candidate.csv"]


def test_live_ladder_propagates_an_import_dialog_rejection_before_dispatch(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)

    def reject(*args, **kwargs):
        raise LiveLadderDiffError("unexpected_dialog", "The confirmation text changed")

    monkeypatch.setattr(window, "import_live_ladder_program", reject)
    with pytest.raises(LiveLadderDiffError) as failure:
        _apply(service, window, session)
    assert failure.value.code == "unexpected_dialog"
    assert failure.value.outcome == "not_submitted"
    assert window.exports == ["original.csv", "before_submit.csv"]
    assert window.rows == _program_rows()


@pytest.mark.parametrize("message,permitted", [
    ("将当前显示的梯形图写入至CSV文件。\n确定吗？", True),
    ("将当前显示的梯形图写入至CSV文件。\n确定吗？\n放弃未转换梯形图。", False),
    ("写入至指定的文件。\n确定吗？", False),
])
def test_live_ladder_only_accepts_the_known_program_export_prompt(monkeypatch, message, permitted):
    window = LiveLadderWindow(None, program="MAIN")
    target = SimpleNamespace(language="zh-CN")
    monkeypatch.setitem(sys.modules, "win32gui",
                        SimpleNamespace(GetWindowText=lambda handle: "写入至CSV文件"))
    monkeypatch.setattr(window, "_children_with_class", lambda dialog, klass: [13])
    monkeypatch.setattr(window, "_read_control_text", lambda handle: message)
    clicked = []
    monkeypatch.setattr(window, "_click_known", lambda *args: clicked.append(args))
    if permitted:
        window._confirm_csv("session", target, 12, importing=False)
        assert clicked == [("session", target, 12, {"确定", "是", "Yes", "OK"})]
    else:
        with pytest.raises(LiveLadderDiffError) as failure:
            window._confirm_csv("session", target, 12, importing=False)
        assert failure.value.code == ("unconverted_program" if "未转换" in message else "unexpected_dialog")
        assert clicked == []


def test_live_ladder_matches_english_csv_dialog_with_chinese_system_buttons(monkeypatch):
    window = LiveLadderWindow(None, program="MAIN")
    target = SimpleNamespace(language="en")
    win32 = SimpleNamespace(GetWindowText=lambda handle: {12: "MELSOFT Series GX Works2", 14: "是(&Y)"}[handle],
                            GetDlgCtrlID=lambda handle: 6, IsWindowEnabled=lambda handle: True,
                            PostMessage=lambda *args: clicked.append(args))
    monkeypatch.setitem(sys.modules, "win32gui", win32)
    monkeypatch.setitem(sys.modules, "win32process",
                        SimpleNamespace(GetWindowThreadProcessId=lambda handle: (5, 23)))
    monkeypatch.setattr(window, "_children_with_class",
                        lambda dialog, klass: [13] if klass == "Static" else [14])
    monkeypatch.setattr(window, "_read_control_text", lambda handle:
                        "Currently displayed ladder will be written to CSV file.\nAre you sure you want to continue?")
    monkeypatch.setattr(window, "_only_dialog", lambda session, target, dialog: None)
    clicked = []
    window._confirm_csv(SimpleNamespace(process_id=23), target, 12, importing=False)
    assert clicked == [(14, 0x00F5, 0, 0)]


def test_live_ladder_matches_the_english_program_import_confirmation(monkeypatch):
    window = LiveLadderWindow(None, program="MAIN")
    messages = {
        40007: "Read from the specified file.\nAre you sure you want to continue?",
        40008: "- Set Extension Setting as required. (",
        40009: "Default",
        40010: "/",
        40011: "Changed",
        40012: ")",
        40013: "Caution\n- Current setting contents for program editor will be discarded.\n"
               "- It may take several minutes to read if many windows are open.\n"
               "- Please check program after reading.",
    }
    win32 = SimpleNamespace(GetWindowText=lambda handle: {12: "Read from CSV File",
                                                           40014: "&Extension Setting..."}[handle],
                            GetDlgCtrlID=lambda handle: handle, GetDlgItem=lambda dialog, item: item)
    monkeypatch.setitem(sys.modules, "win32gui", win32)
    monkeypatch.setattr(window, "_children_with_class",
                        lambda dialog, klass: list(messages) if klass == "Static" else [40014])
    monkeypatch.setattr(window, "_read_control_text", messages.__getitem__)
    clicked = []
    monkeypatch.setattr(window, "_click_known", lambda *args: clicked.append(args))
    target = SimpleNamespace(language="en")
    window._confirm_csv("session", target, 12, importing=True)
    assert len(clicked) == 1
    messages[40008] = "Discard unconverted ladder changes?"
    with pytest.raises(LiveLadderDiffError) as failure:
        window._confirm_csv("session", target, 12, importing=True)
    assert failure.value.code == "unconverted_program"
    assert len(clicked) == 1


@pytest.mark.parametrize(("title", "code"), [
    ("[PRG]Monitor MAIN 12 Step", "monitoring_active"),
    ("GX Works2 (Simulating)", "simulation_active"),
    ("GX Works2 Write during RUN", "run_write_active"),
    ("未转换: 1", "unconverted_program"),
])
def test_live_ladder_classifies_blocked_editor_titles(title, code):
    assert editor_blocked_state(["[PRG]Write MAIN 2 Step", title])[0] == code


@pytest.mark.parametrize("caption", ["[PRG]读取 MAIN (只读) 3步", "[PRG]读出 MAIN 3步"])
def test_live_ladder_refuses_simplified_chinese_read_only_program(monkeypatch, caption):
    window = LiveLadderWindow(None, program="MAIN")
    monkeypatch.setattr(window, "_require_offline", lambda session: None)
    monkeypatch.setattr(window, "_mdi_state", lambda session: (11, 12))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetWindowText=lambda handle: caption))
    with pytest.raises(LiveLadderDiffError) as failure:
        window._active_document_handle("session", "MAIN", "zh-CN")
    assert failure.value.code == "read_only_mode"


@pytest.mark.parametrize("version", ["1.615.0.1", "1.640.0.1"])
@pytest.mark.parametrize("damage,code", [
    (None, None), ("mdi", "unsupported_window"), ("tree", "unsupported_window"),
    ("profile", "unsupported_window"), ("menu", "unsupported_window"), ("title", "document_not_writable"),
])
def test_alternate_live_ld_requires_bound_layout_profile_menu_and_title(tmp_path, monkeypatch, version, damage, code):
    from gxw.object_model import default_baseline
    from gxworks2 import live_ladder_ui
    from gxworks2.finder import GXWorks2Finder
    from application import gxw2_ui_profile

    path = tmp_path / "MAIN.gxw"
    path.write_bytes(default_baseline())
    session = SimpleNamespace(window_handle=10, process_id=23, software_version=version, executable="GD2.exe",
                              title="MELSOFT Series GX Works2 MAIN.gxw")
    window = LiveLadderWindow(GXWorks2Finder(), program="MAIN")
    monkeypatch.setattr(window, "_frame", lambda *args: session)
    monkeypatch.setattr(window, "_dialogs", lambda *args: [])
    monkeypatch.setattr(window, "_child_window_titles", lambda *args: [])
    monkeypatch.setattr(window, "_main_window", lambda *args: None)
    monkeypatch.setattr(window, "_find_project_tree_item", lambda *args: (SimpleNamespace(handle=13), None))
    monkeypatch.setattr(window, "_mdi_state", lambda *args: (11, 12))
    monkeypatch.setattr(window, "project_status", lambda *args:
                        (SimpleNamespace(cpu="FX3U", program_supported=True), {"codepage_candidates": [1252]}))
    monkeypatch.setattr(live_ladder_ui, "inspect_native_language", lambda *args: "en")
    monkeypatch.setattr(gxw2_ui_profile, "matching_live_editor_profile", lambda *args: {
        "title_patterns": ["wrong cached title" if damage == "profile" else "MELSOFT Series GX Works2 <project>"]})
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        IsWindow=lambda h: True, IsWindowEnabled=lambda h: True,
        GetClassName={10: "GXW2FrameWnd", 13: "SysTreeView32" if damage != "tree" else "ListBox"}.__getitem__,
        FindWindowEx=lambda frame, after, *args: 0 if after or damage == "mdi" else 11,
        EnumChildWindows=lambda frame, callback, extra: callback(13, extra),
        GetDlgCtrlID=lambda h: 12051,
        GetWindowText=lambda h: "[PRG]Write MAIN 1 Step" if damage != "title" else "[PRG]Unknown MAIN 1 Step"))
    monkeypatch.setitem(sys.modules, "win32process",
                        SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, 23)))

    def menu(observed, language, commands):
        assert observed is session and language == "en"
        assert commands == {"Read from CSV File": 0x755, "Write to CSV File": 0x756}
        if damage == "menu":
            raise ValueError("CSV menu commands differ")

    monkeypatch.setattr(live_ladder_ui, "native_edit_menu_commands", menu)
    if code:
        with pytest.raises(LiveLadderDiffError) as error:
            window.inspect_live_ladder_target(session, project_path=path, program_name="MAIN")
        assert error.value.code == code
    else:
        target = window.inspect_live_ladder_target(session, project_path=path, program_name="MAIN")
        assert target.software_version == version and target.version_support_tier == "adapted"


def test_live_ladder_detects_unconverted_notice_in_place_of_the_save_dialog(monkeypatch, tmp_path):
    window = LiveLadderWindow(None, program="MAIN")
    target = SimpleNamespace(language="en")
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        GetWindowText=lambda handle: "MELSOFT Series GX Works2"))
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace())
    monkeypatch.setattr(window, "_only_dialog", lambda *args: None)
    monkeypatch.setattr(window, "_children_with_class", lambda *args: [13])
    monkeypatch.setattr(window, "_read_control_text", lambda handle: "An unconverted ladder block exists.")
    monkeypatch.setattr(window, "_click_known", lambda *args: pytest.fail("unexpected dialog confirmation"))
    with pytest.raises(LiveLadderDiffError) as failure:
        window._choose_csv("session", target, 12, tmp_path / "program.csv", importing=False)
    assert failure.value.code == "unconverted_program"


@pytest.mark.parametrize("starting_with_unpopulated_controls", [False, True])
def test_live_ladder_waits_for_stable_export_when_progress_closes_mid_read(
        tmp_path, monkeypatch, starting_with_unpopulated_controls):
    window = LiveLadderWindow(None, program="MAIN")
    output = tmp_path / "read.csv"
    visibility = {30: True}
    session = SimpleNamespace(window_handle=10)
    target = SimpleNamespace(language="en")
    monkeypatch.setitem(sys.modules, "win32gui",
                        SimpleNamespace(error=OSError, IsWindowEnabled=lambda handle: True,
                                        IsWindowVisible=lambda handle: visibility[handle]))
    monkeypatch.setattr(window, "_dialogs", lambda session: [30, 30] if visibility[30] else [])
    monkeypatch.setattr(window, "_bound", lambda actual_session, actual_target: None)
    sightings = []

    def progress(*args, **kwargs):
        sightings.append(True)
        if starting_with_unpopulated_controls and len(sightings) == 1:
            return _PROGRESS_TRANSITION
        visibility[30] = False
        output.write_bytes(b"finished")
        raise TimeoutError("progress window closed")

    monkeypatch.setattr(window, "_progress_count", progress)
    window._finish(session, target, 20, output)
    assert output.read_bytes() == b"finished"


def _rung(contact, coil):
    return [{"op": "LD", "args": [contact]}, {"op": "OUT", "args": [coil]}]


def _simple_program_rows():
    return [
        *_program_rows()[:5],
        ["1", "", "OUT", "Y0", "", "", "原有注解"],
        ["2", "", "LD", "X1", "", "", ""],
        ["3", "", "OUT", "Y1", "", "", ""],
        ["4", "", "END", "", "", "", ""],
    ]


def test_live_ladder_inserts_and_deletes_rungs_with_exact_steps(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    original = _simple_program_rows()
    window.rows = original
    before, after, added = _rung("X0", "Y0"), _rung("X1", "Y1"), _rung("X2", "Y2")
    result = _apply(service, window, session, [{
        "operation": "insert_rung", "step": 2, "before": before, "after": after, "replacement": added,
    }])
    assert result["verified"]
    assert window.rows == [
        *original[:6],
        ["2", "", "LD", "X2", "", "", ""],
        ["3", "", "OUT", "Y2", "", "", ""],
        ["4", *original[6][1:]],
        ["5", *original[7][1:]],
        ["6", *original[8][1:]],
    ]
    window.exports.clear()
    result = _apply(service, window, session, [{
        "operation": "delete_rung", "step": 2, "before": before, "after": after, "expected": added,
    }])
    assert result["verified"]
    assert window.rows == original


def test_live_ladder_appends_at_end_with_a_null_after_anchor(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = original = _simple_program_rows()
    result = _apply(service, window, session, [{
        "operation": "insert_rung", "step": 4, "before": _rung("X1", "Y1"), "after": None,
        "replacement": [{"op": "LDI", "args": ["X2"]}, {"op": "OUT", "args": ["M5"]}],
    }])
    assert result["verified"]
    assert window.rows == [
        *original[:-1],
        ["4", "", "LDI", "X2", "", "", ""],
        ["5", "", "OUT", "M5", "", "", ""],
        ["6", *original[-1][1:]],
    ]


@pytest.mark.parametrize("change,code", [
    ("anchor", "stale_instruction"), ("ambiguous_annotation", "unsupported_edit"),
    ("instruction", "unsupported_edit"), ("width", "unknown_step_width"),
])
def test_live_ladder_rejects_unsupported_rung_deletion_before_import(tmp_path, monkeypatch, change, code):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = _simple_program_rows()
    edits = [{
        "operation": "delete_rung", "step": 2, "before": _rung("X0", "Y0"),
        "after": None, "expected": _rung("X1", "Y1"),
    }]
    if change == "anchor":
        edits[0]["before"] = _rung("X0", "Y2")
    elif change == "ambiguous_annotation":
        window.rows.insert(6, ["8", "无法确认归属", "", "", "", "", ""])
    elif change == "instruction":
        window.rows[6][2] = "AND"
    else:
        window.rows[-1][0] = "5"
    with pytest.raises(LiveLadderDiffError) as caught:
        _apply(service, window, session, edits)
    assert caught.value.code == code
    assert caught.value.outcome == "not_submitted"
    assert window.imports == []


def _mixed_fx_rows():
    return [
        *_program_rows()[:3],
        ["", "定时逻辑", "", "", "", "", ""],
        ["0", "", "LD", "X000", "", "", ""],
        ["1", "", "OUT", "T0", "", "", "定时附注"],
        ["", "", "", "K10", "", "", ""],
        ["4", "", "LD", "X001", "", "", ""],
        ["5", "", "MOV", "K1", "", "", ""],
        ["", "", "", "D10", "", "", ""],
        ["10", "", "END", "", "", "", ""],
    ]


def test_live_ladder_binds_mixed_fx_rungs_and_preserves_annotated_native_continuations(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = _mixed_fx_rows()
    window.rows[9][6] = "多操作数续行注解"
    dry_read = service.read(session, project_path=window.identity.project_path, program_name="MAIN")
    assert dry_read["rungs"] == [
        {"step": 0, "instructions": [{"op": "LD", "args": ["X000"]}, {"op": "OUT", "args": ["T0", "K10"]}]},
        {"step": 4, "instructions": [{"op": "LD", "args": ["X001"]}, {"op": "MOV", "args": ["K1", "D10"]}]},
    ]
    window.exports.clear()
    expected = [row.copy() for row in window.rows]
    expected[8][3] = "K2"
    assert _apply(service, window, session, [{
        "step": 5, "expected": {"op": "MOV", "args": ["K1", "D10"]},
        "replacement": {"op": "MOV", "args": ["K2", "D10"]},
        "before": {"op": "LD", "args": ["X001"]}, "after": {"op": "END", "args": []},
    }])["verified"]
    assert window.rows == expected


@pytest.mark.parametrize("opcode,last_operand", [("ADD", "D11"), ("CMP", "M10")])
def test_live_ladder_recalculates_following_steps_after_a_wider_fx_instruction(tmp_path, monkeypatch,
                                                                            opcode, last_operand):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = _mixed_fx_rows()
    first_rows = [row.copy() for row in window.rows[:8]]
    assert _apply(service, window, session, [{
        "step": 5, "expected": {"op": "MOV", "args": ["K1", "D10"]},
        "replacement": {"op": opcode, "args": ["K1", "D10", last_operand]},
        "before": {"op": "LD", "args": ["X001"]}, "after": {"op": "END", "args": []},
    }])["verified"]
    assert window.rows == [
        *first_rows,
        ["5", "", opcode, "K1", "", "", ""],
        ["", "", "", "D10", "", "", ""],
        ["", "", "", last_operand, "", "", ""],
        ["12", "", "END", "", "", "", ""],
    ]


def test_live_ladder_inserts_and_deletes_an_independent_mixed_fx_rung(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    original = _mixed_fx_rows()
    window.rows = original
    before = [{"op": "LD", "args": ["X000"]}, {"op": "OUT", "args": ["T0", "K10"]}]
    after = [{"op": "LD", "args": ["X001"]}, {"op": "MOV", "args": ["K1", "D10"]}]
    rung = [{"op": "LD", "args": ["X002"]}, {"op": "AND", "args": ["M0"]},
            {"op": "OUT", "args": ["C0", "K2"]}, {"op": "MOV", "args": ["K3", "D11"]}]
    assert _apply(service, window, session, [{
        "operation": "insert_rung", "step": 4, "before": before, "after": after, "replacement": rung,
    }])["verified"]
    assert window.rows == [
        *original[:7],
        ["4", "", "LD", "X002", "", "", ""],
        ["5", "", "AND", "M0", "", "", ""],
        ["6", "", "OUT", "C0", "", "", ""],
        ["", "", "", "K2", "", "", ""],
        ["9", "", "MOV", "K3", "", "", ""],
        ["", "", "", "D11", "", "", ""],
        ["14", *original[7][1:]],
        ["15", *original[8][1:]],
        original[9],
        ["20", *original[10][1:]],
    ]
    window.exports.clear()
    assert _apply(service, window, session, [{
        "operation": "delete_rung", "step": 4, "before": before, "after": after, "expected": rung,
    }])["verified"]
    assert window.rows == original


def test_live_ladder_rejects_known_opcode_with_unconfirmed_original_step_width(tmp_path, monkeypatch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = _mixed_fx_rows()
    window.rows[-1][0] = "11"
    with pytest.raises(LiveLadderDiffError, match="原生步宽"):
        _apply(service, window, session, [{
            "step": 5, "expected": {"op": "MOV", "args": ["K1", "D10"]},
            "replacement": {"op": "MOV", "args": ["K2", "D10"]},
            "before": {"op": "LD", "args": ["X001"]}, "after": {"op": "END", "args": []},
        }])
    assert window.imports == []


@pytest.mark.parametrize("branch", [
    [("LD", "X002"), ("OR", "X003"), ("LD", "X004"), ("ORI", "X005"), ("ANB",), ("OUT", "Y002")],
    [("LD", "X002"), ("AND", "M3"), ("LD", "X004"), ("ANI", "M4"), ("ORB",), ("SET", "M2")],
    [("LD", "X002"), ("MPS",), ("AND", "M3"), ("OUT", "Y002"), ("MRD",), ("AND", "M4"),
     ("SET", "M2"), ("MPP",), ("AND", "M5"), ("RST", "M4")],
])
def test_live_ladder_roundtrips_one_complete_fx_branch_circuit(tmp_path, monkeypatch, branch):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = original = _simple_program_rows()
    before, after = _rung("X0", "Y0"), _rung("X1", "Y1")
    rung = [{"op": op, "args": args} for op, *args in branch]
    assert _apply(service, window, session, [{
        "operation": "insert_rung", "step": 2, "before": before, "after": after, "replacement": rung,
    }])["verified"]
    assert window.rows == [
        *original[:6],
        *[[str(step), "", op, args[0] if args else "", "", "", ""]
          for step, (op, *args) in enumerate(branch, 2)],
        [str(2 + len(branch)), *original[6][1:]],
        [str(3 + len(branch)), *original[7][1:]],
        [str(4 + len(branch)), *original[8][1:]],
    ]
    window.exports.clear()
    assert _apply(service, window, session, [{
        "operation": "delete_rung", "step": 2, "before": before, "after": after, "expected": rung,
    }])["verified"]
    assert window.rows == original


@pytest.mark.parametrize("invalid", [
    [("LD", "X002"), ("ANB",), ("OUT", "Y002")],
    [("LD", "X002"), ("MPS",), ("OUT", "Y002")],
    [("LD", "X002"), ("MPS",), ("MRD",), ("OUT", "Y002"), ("MPP",), ("OUT", "Y003")],
    [("LD", "X002"), ("OUT", "Y002"), ("LD", "X003"), ("OUT", "Y003")],
])
def test_live_ladder_refuses_ambiguous_or_unbalanced_fx_circuits(tmp_path, monkeypatch, invalid):
    service, window, session = _service(tmp_path, monkeypatch)
    window.rows = _simple_program_rows()
    instructions = [{"op": op, "args": args} for op, *args in invalid]
    with pytest.raises(LiveLadderDiffError) as caught:
        _apply(service, window, session, [{
            "operation": "insert_rung", "step": 2, "before": _rung("X0", "Y0"), "after": _rung("X1", "Y1"),
            "replacement": instructions,
        }])
    assert caught.value.code == "unsupported_edit"
    assert window.imports == []


@pytest.mark.parametrize("cpu", ["FX3U/FX3UC", "FX3G/FX3GC", "FX3S", "Q03UDV"])
def test_annotated_rung_shifts_the_subroutine_and_removes_only_its_own_text(cpu):
    from gxworks2.live_ladder import _instructions, _partition_rungs, _plan_edits

    is_q = cpu == "Q03UDV"
    rows = [
        *_program_rows()[:3],
        ["0", "", "LD", "M10", "", "", ""],
        ["1", "", "CALL", "P0", "", "", ""],
        ["3" if is_q else "4", "原有", "", "", "", "", ""],
        ["7" if is_q else "4", "", "LD", "X0", "", "", ""],
        ["8" if is_q else "5", "", "OUT", "Y0", "", "", ""],
        ["", "", "", "", "", "", "输出"],
        ["13" if is_q else "6", "", "LD", "X1", "", "", ""],
        ["14" if is_q else "7", "", "OUT", "Y1", "", "", ""],
        ["15" if is_q else "8", "", "FEND", "", "", "", ""],
        ["16" if is_q else "9", "", "P0", "", "", "", ""],
        ["17" if is_q else "10", "", "LD", "M3", "", "", ""],
        ["18" if is_q else "11", "", "OUT", "M4", "", "", ""],
        ["19" if is_q else "12", "", "RET" if is_q else "SRET", "", "", "", ""],
        ["20" if is_q else "13", "", "END", "", "", "", ""],
    ]
    before, after = _rung("X0", "Y0"), _rung("X1", "Y1")
    added = _rung("X2", "Y2")
    original_end = int(rows[-1][0])
    codepages = (936, 54936)
    insert = dict(operation="insert_rung", step=13 if is_q else 6, before=before, after=after,
                  replacement=added, statement="新增")
    inserted = _plan_edits(rows, [insert], cpu, codepages=codepages)
    assert int(inserted[-1][0]) == original_end + (6 if is_q else 2)
    assert [row[1] for row in inserted[3:] if row[1]] == ["原有", "新增"]
    parts = _partition_rungs(_instructions(inserted, cpu))
    added_step = next(rung[0].step for rung in parts if [item.signature for item in rung] == added)
    delete = dict(operation="delete_rung", step=added_step, before=before, after=after, expected=added)
    assert _plan_edits(inserted, [delete], cpu, codepages=codepages) == rows
    delete = dict(operation="delete_rung", step=7 if is_q else 4, before=[item.signature for item in parts[0]],
                  after=after, expected=before)
    removed = _plan_edits(rows, [delete], cpu, codepages=codepages)
    assert int(removed[-1][0]) == original_end - (10 if is_q else 2)
    assert not any(row[1] or row[6] for row in removed[3:])
