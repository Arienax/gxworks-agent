# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

from contextlib import contextmanager, nullcontext
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from gxworks2.live_ladder import LiveLadderDiff, LiveLadderDiffError
from gxworks2.live_ladder_local import Block, apply_local
from gxworks2.live_ladder_local_ui import LocalLadderWindow, _Clipboard, _new_sequence


def sig(op, *args):
    return {"op": op, "args": list(args)}


OLD = Block.parse("0\t;*传送声明\r\n0\tLD X001\r\n1\tMOV K10 D0;*原注解\r\n")
NEXT = Block.parse("6\tLD X002\n7\tOUT M2;*邻块注解\n")
NEW = Block.parse("0\t;*新声明\n0\tLD X003\n1\tOUT M3;*新注解\n")
TARGET = SimpleNamespace(cpu="FX3U", software_version="1.635.0.1", version_support_tier="verified",
                         language="en", codepages=(936,), project_path="test.gxw", program_name="MAIN")
REPLACE_INSTRUCTION = {"step": 1, "expected": sig("MOV", "K10", "D0"),
                       "replacement": sig("MOV", "K12", "D0"),
                       "before": sig("LD", "X1"), "after": sig("LD", "X2")}
DELETE = {"operation": "delete_rung", "step": 0, "expected": OLD.signatures,
          "before": None, "after": NEXT.signatures}
REPLACE = {**DELETE, "operation": "replace_rung", "replacement": NEW.signatures,
           "statement": "新声明", "notes": [None, "新注解"]}


class _Transport:
    target = TARGET
    donor_receipt = {}

    def __init__(self):
        self.clipboard_status = "unchanged"
        self.total = 9
        self.blocks = {0: OLD, 6: NEXT}
        self.actions = []
        self.grey = False
        self.interrupt_cut = False

    @contextmanager
    def clipboard(self):
        try:
            yield
        finally:
            self.clipboard_status = "restored"

    def total_steps(self):
        return self.total

    def assert_total(self, expected):
        assert self.total == expected

    def read(self, step):
        if self.grey:
            raise LiveLadderDiffError("unconverted_program", "No")
        return next(block for block in self.blocks.values() if step in {r.step for r in block.rows})

    def edit_list(self, old, offset, operation, value, dispatch):
        assert old == self.read(0)
        dispatch()
        self.actions.append(operation)
        self.blocks[0] = Block.parse(f"0\t;*传送声明\n0\tLD X001\n1\t{value}\n")

    @contextmanager
    def donor(self, new):
        assert new.signatures == NEW.signatures
        self.actions.append("donor_started")
        yield SimpleNamespace(session=SimpleNamespace(process_id=25), copy_block=lambda _: None)
        self.actions.append("donor_exited")

    def paste(self, step, donor_pid, expected_total, dispatch):
        assert step == 0 and donor_pid == 25 and expected_total == self.total
        dispatch()
        self.actions.append("paste")
        self.blocks = {0: NEW, 2: OLD.shift(2), 8: NEXT.shift(2)}
        self.total += 2

    def cut(self, step, dispatch):
        assert self.read(step).signatures == OLD.signatures
        dispatch()
        self.actions.append("cut")
        if self.interrupt_cut:
            raise LiveLadderDiffError("focus_changed", "cut unconfirmed")
        del self.blocks[step]
        self.blocks[step] = NEXT.shift(step - NEXT.start)
        self.total -= 6


def test_list_replacement_checks_full_old_and_new_unicode_content():
    transport = _Transport()
    result = apply_local(transport, {**REPLACE_INSTRUCTION, "expected_block": OLD.text}, "replace_instruction")
    assert result["write_scope"] == "ladder_block_list"
    assert result["last_verified_block"].endswith("MOV K12 D0;*原注解\n")
    assert "传送声明" in result["last_verified_block"]
    assert result["clipboard_status"] == "restored"
    assert result["csv_exports"] == result["csv_imports"] == 0
    assert result["atomic_undo"] is False
    assert transport.actions == ["replace_instruction"]


def test_changed_annotation_conflicts_before_write():
    transport = _Transport()
    with pytest.raises(LiveLadderDiffError, match="完整梯块列表") as failure:
        apply_local(transport, {**REPLACE_INSTRUCTION, "expected_block": OLD.text.replace("原注解", "旧注解")},
                    "replace_instruction")
    assert failure.value.receipt["write_scope"] == "none"
    assert transport.actions == []


@pytest.mark.parametrize("edit,operation", [(REPLACE_INSTRUCTION, "replace_instruction"), (DELETE, "delete_rung")])
def test_any_unconverted_block_stops_native_write(edit, operation):
    transport = _Transport()
    transport.grey = True
    with pytest.raises(LiveLadderDiffError) as failure:
        apply_local(transport, edit, operation)
    assert failure.value.code == "unconverted_program"
    assert failure.value.receipt["write_scope"] == "none"
    assert transport.actions == []


@pytest.mark.parametrize("op", ["END", "P0", "FEND", "SRET", "CALL P0"])
def test_protected_blocks_are_rejected_before_native_cut(op):
    transport = _Transport()
    transport.blocks[0] = Block.parse(f"0\t{op}\n")
    with pytest.raises(LiveLadderDiffError) as failure:
        apply_local(transport, DELETE, "delete_rung")
    assert failure.value.code == "unsupported_edit"
    assert transport.actions == []


def test_replace_reports_partial_when_cut_was_dispatched_but_unconfirmed():
    transport = _Transport()
    transport.interrupt_cut = True
    with pytest.raises(LiveLadderDiffError) as failure:
        apply_local(transport, REPLACE, "replace_rung")
    assert failure.value.receipt["completed_phases"] == ["insert_verified"]
    assert failure.value.receipt["pending_phase"] == "cut_verified"
    assert failure.value.receipt["current_state"] == "unconfirmed_after_dispatch"
    assert "新声明" in failure.value.receipt["last_verified_block"]
    assert failure.value.receipt["atomic_undo"] is False
    assert transport.actions == ["donor_started", "paste", "donor_exited", "cut"]


@pytest.mark.parametrize("mode,expect_csv", [("local_block", False), ("auto", True), ("csv", True)])
def test_mode_dispatch_keeps_csv_out_of_forced_local(monkeypatch, mode, expect_csv):
    monkeypatch.setattr("gxworks2.live_ladder.DesktopResourceLock", nullcontext)
    service = LiveLadderDiff(None, SimpleNamespace())
    service._bind = Mock(return_value=(None, TARGET))
    service._apply_csv = Mock(return_value={"status": "applied", "submitted": True, "verified": True})
    args = dict(project_path=TARGET.project_path, program_name=TARGET.program_name,
                edits=[REPLACE_INSTRUCTION, REPLACE_INSTRUCTION], write_mode=mode)
    if expect_csv:
        assert service.apply(TARGET, **args)["write_scope"] == "active_program_csv"
        service._apply_csv.assert_called_once()
    else:
        with pytest.raises(LiveLadderDiffError, match="每次只接受") as failure:
            service.apply(TARGET, **args)
        assert failure.value.receipt["write_scope"] == "none"
        service._apply_csv.assert_not_called()


def test_auto_does_not_fall_back_when_the_program_has_unconverted_ladder(monkeypatch):
    monkeypatch.setattr("gxworks2.live_ladder.DesktopResourceLock", nullcontext)
    transport = _Transport()
    service = LiveLadderDiff(None, SimpleNamespace(local_ladder=lambda *_: transport))
    service._bind = Mock(return_value=(None, TARGET))
    service._apply_csv = Mock()
    transport.grey = True
    with pytest.raises(LiveLadderDiffError) as failure:
        service.apply(TARGET, project_path=TARGET.project_path, program_name=TARGET.program_name,
                      edits=[REPLACE_INSTRUCTION])
    assert failure.value.code == "unconverted_program"
    assert failure.value.receipt["write_scope"] == "none"
    service._apply_csv.assert_not_called()


def test_list_keeps_semicolons_inside_quoted_operands_and_notes():
    row, = Block.parse('0\tASC "A;*B" D0;*中文;注解\n').rows
    assert row.instruction == sig("ASC", '"A;*B"', "D0")
    assert row.enter_text == 'ASC "A;*B" D0;中文;注解'


def test_native_modal_uses_idno_and_never_accepts_grey_discard(monkeypatch):
    gui = SimpleNamespace(GetForegroundWindow=lambda: 33, GetWindowText=lambda _: "MELSOFT Series GX Works2",
                          IsWindowVisible=lambda _: False, IsWindowEnabled=lambda _: True,
                          GetDlgCtrlID=lambda _: 7)
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    win = SimpleNamespace(_read_control_text=lambda _: "Do you want to discard unconverted ladders to continue?",
                          _children_with_class=lambda *_: [34])
    local = LocalLadderWindow(win, SimpleNamespace(window_handle=30), TARGET)
    local._modal = Mock()
    local._press = Mock()
    with pytest.raises(LiveLadderDiffError) as failure:
        local._active_modal(allow_end=True)
    assert failure.value.code == "unconverted_program"
    local._press.assert_called_once_with(33, 7)


def test_native_cut_requires_fresh_gutter_copy_and_only_sends_cut():
    local = LocalLadderWindow(None, SimpleNamespace(window_handle=30, process_id=31), TARGET)
    local._gutter = Mock(return_value=32)
    local.clip = Mock()
    local._keys = Mock()
    local._wait_editor = Mock()
    local._copy = Mock(side_effect=LiveLadderDiffError("invalid_clipboard_format", "CirData"))
    dispatch = Mock()
    with pytest.raises(LiveLadderDiffError):
        local.cut(4, dispatch)
    dispatch.assert_not_called()
    local._keys.assert_not_called()
    local._copy = Mock()
    local.cut(4, dispatch)
    local._copy.assert_called_once_with(30, 32, native=True)
    local._keys.assert_called_once_with(30, 32, "^x")
    dispatch.assert_called_once()


@pytest.mark.parametrize("sequence,owner,focus,code", [
    (11, 31, True, None),
    (11, 91, True, "clipboard_changed"),
    (10, 31, True, "local_block_timeout"),
    (9, 31, True, "local_block_timeout"),
    (11, 31, False, "focus_changed"),
])
def test_clipboard_copy_requires_new_sequence_expected_pid_and_live_control(monkeypatch, sequence, owner, focus, code):
    def poll(predicate, *_):
        if not predicate():
            raise LiveLadderDiffError("local_block_timeout", "no new copy")

    def focused():
        if not focus:
            raise LiveLadderDiffError("focus_changed", "output panel")

    monkeypatch.setattr("gxworks2.live_ladder_local_ui._poll", poll)
    monkeypatch.setattr("gxworks2.live_ladder_local_ui._pid", lambda handle: handle)
    clip = _Clipboard.__new__(_Clipboard)
    clip.api = SimpleNamespace(GetClipboardSequenceNumber=lambda: sequence, GetClipboardOwner=lambda: owner,
                               IsClipboardFormatAvailable=lambda _: True)
    clip.mid = 313
    clip.sequence = 10
    clip.open = nullcontext
    if code:
        with pytest.raises(LiveLadderDiffError) as failure:
            clip.capture(31, focused, native=True)
        assert failure.value.code == code
    else:
        assert clip.capture(31, focused, native=True)
        assert clip.sequence == 11
    assert _new_sequence(0xFFFFFFFF, 0)
