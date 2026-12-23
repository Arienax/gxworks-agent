# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Plan source-bound physical edits from GX Works2's native block lists."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from time import perf_counter

from plc.target_identity import target_family

from .csv_manager import GXWORKS2_STATEMENT_MAX_BYTES
from .live_ladder import (
    LiveLadderDiffError, _OPERANDS, _annotation_lengths, _annotation_width, _editable_circuit,
    _editable_instruction, _instruction_role, _program_control, _rung_signature,
    _signature, _step_width, _version_receipt,
)


LIST_SCOPE = "ladder_block_list"
NATIVE_SCOPE = "ladder_block_native"
READBACK_SOURCE = "independent_ladder_block_list"
LIST_OPERATIONS = {"replace_instruction", "insert_instruction", "delete_instruction"}
NATIVE_OPERATIONS = {"insert_rung", "delete_rung", "replace_rung"}
NEW_OPERATIONS = ("insert_instruction", "delete_instruction", "replace_rung")
_LIST_CODE = re.compile(r'(?:[^";]|"(?:[^"]|"")*")*')


class LocalLadderUnsupported(LiveLadderDiffError):
    def __init__(self, message):
        super().__init__("local_block_unsupported", message)


def _fail(code, message):
    raise LiveLadderDiffError(code, message)


def _operand(value):
    if re.fullmatch(r"[XY][0-9A-F]+", value):
        return value[0] + value[1:].lstrip("0").rjust(1, "0")
    return value


def _semantic(signature):
    if signature is None:
        return None
    return {"op": signature["op"], "args": [_operand(value) for value in signature["args"]]}


@dataclass(frozen=True)
class ListRow:
    step: int
    text: str

    @property
    def code(self):
        code = _LIST_CODE.match(self.text)[0]
        if len(code) < len(self.text) and self.text[len(code)] != ";":
            _fail("invalid_block_list", "原生列表包含无法定界的指令或注解。")
        return code

    @property
    def instruction(self):
        code = self.code
        if not code:
            return None
        words = _OPERANDS.findall(code)
        if not words:
            _fail("invalid_block_list", "原生列表含空白指令。")
        op, *args = words
        return {"op": op, "args": args}

    @property
    def note(self):
        return self.text[len(self.code):]

    @property
    def enter_text(self):
        # The grid displays a note as ;*. Enter List expects a plain semicolon.
        note = self.note
        return self.code + (";" + note[2:] if note.startswith(";*") else note)

    @property
    def annotation(self):
        return self.enter_text[len(self.code) + 1:]


@dataclass(frozen=True)
class Block:
    rows: tuple[ListRow, ...]

    @classmethod
    def parse(cls, text):
        rows = []
        for line in text.splitlines():
            step, separator, value = line.partition("\t")
            if not separator or not re.fullmatch(r"[0-9]{1,9}", step) or not value or "\t" in value:
                _fail("invalid_block_list", "原生梯块列表含无法确认的 Unicode 行。")
            rows.append(ListRow(int(step), value))
        if not rows or any(a.step > b.step for a, b in zip(rows, rows[1:])):
            _fail("invalid_block_list", "原生梯块列表为空或步号倒序。")
        block = cls(tuple(rows))
        if not block.instructions:
            _fail("invalid_block_list", "原生梯块列表没有可定位的指令。")
        return block

    @property
    def text(self):
        return "".join(f"{row.step}\t{row.text}\n" for row in self.rows)

    @property
    def instructions(self):
        return tuple(row for row in self.rows if row.instruction)

    @property
    def signatures(self):
        return [_semantic(row.instruction) for row in self.instructions]

    @property
    def start(self):
        return self.rows[0].step

    def shift(self, delta):
        return Block(tuple(replace(row, step=row.step + delta) for row in self.rows))

    def check(self, observed, *, normalize_devices=False):
        if self == observed:
            return
        if normalize_devices and len(self.rows) == len(observed.rows) and all(
            old == new or (old.instruction and new.instruction and old.step == new.step
                           and _semantic(old.instruction) == _semantic(new.instruction)
                           and old.note == new.note)
            for old, new in zip(self.rows, observed.rows)
        ):
            return
        _fail("block_list_mismatch", f"步号 {self.start} 的完整梯块列表与预期不同。")

    def editable(self, layout):
        signatures = self.signatures
        if any(item["op"] == "END" or _program_control(item["op"]) for item in signatures):
            _fail("unsupported_edit", "END、指针及程序控制边界不允许物理局部写入。")
        try:
            _editable_circuit(signatures, layout.cpu, layout.storage_context)
        except LiveLadderDiffError as error:
            if error.code not in {"unsupported_edit", "unknown_step_width"}:
                raise
            raise LocalLadderUnsupported(str(error)) from error


@dataclass(frozen=True)
class BlockLayout:
    cpu: str
    codepages: tuple[int, ...]
    storage_context: object = None

    @property
    def fx(self):
        return target_family(self.cpu) == "FX"

    def width_options(self, row):
        instruction = row.instruction
        if instruction is None:
            if self.fx:
                if not row.note.startswith(";*"):
                    raise LocalLadderUnsupported("FX 独立带步号声明无法作为附属文本编辑。")
                return (0,)
            return (_annotation_width(row.note[1:], self.cpu, self.codepages),)
        width = _step_width(instruction["op"], instruction["args"], self.cpu, self.storage_context)
        if not width:
            raise LocalLadderUnsupported("无法从工程和列表确认原生指令步宽。")
        if self.fx or not row.note:
            return (width,)
        extra = _annotation_width(row.note[1:], self.cpu, self.codepages)
        return (width, width + extra)

    def widths(self, block, successor_step):
        following = [row.step for row in block.rows[1:]] + [successor_step]
        widths = tuple(step - row.step for row, step in zip(block.rows, following))
        if any(width not in self.width_options(row) for row, width in zip(block.rows, widths)):
            raise LocalLadderUnsupported("梯块的原生步号与指令或附属文本步宽不同。")
        return widths

    def successor(self, transport, block):
        last = block.rows[-1]
        for width in self.width_options(last):
            step = last.step + width
            observed = transport.read(step)
            if observed.start == step:
                self.widths(block, step)
                return observed
            block.check(observed)
        raise LocalLadderUnsupported("无法确认梯块末尾注解的原生边界。")

    @staticmethod
    def arrange(rows, widths, start):
        result = []
        for row, width in zip(rows, widths):
            result.append(replace(row, step=start))
            start += width
        return Block(tuple(result))


def local_operation(edits, target):
    if (target_family(target.cpu) not in {"FX", "Q", "L"} or target.language not in {"en", "zh-CN", "ja"}
            or getattr(target, "version_support_tier", None) not in {"verified", "adapted"}):
        raise LocalLadderUnsupported("未确认 FX、Q 或 L 简单 LD 的原生布局及语言。")
    if not isinstance(edits, (list, tuple)) or len(edits) != 1 or not isinstance(edits[0], dict):
        raise LocalLadderUnsupported("物理局部编辑每次只接受一条指令或一个梯块。")
    edit = edits[0]
    operation = edit.get("operation", "replace_instruction")
    if not isinstance(operation, str) or operation not in LIST_OPERATIONS | NATIVE_OPERATIONS:
        raise LocalLadderUnsupported("当前差分类型没有物理局部编辑入口。")
    required = {"step", "before", "after"}
    if operation in {"replace_instruction", "insert_instruction", "insert_rung", "replace_rung"}:
        required.add("replacement")
    if operation != "insert_rung":
        required.add("expected")
    if operation != "replace_instruction":
        required.add("operation")
    optional = {"expected_block"}
    if operation in {"insert_rung", "replace_rung"}:
        optional.update(("statement", "notes"))
    if (not required <= edit.keys() <= required | optional or type(edit["step"]) is not int
            or edit["step"] < 0):
        _fail("invalid_edit", "物理局部编辑需要合法步号、原内容和相邻锚点。")
    return operation


def _text(value, codepages):
    if (not isinstance(value, str) or not value.strip() or value.startswith("*")
            or any(char in value for char in "\r\n\t\0;")):
        _fail("invalid_edit", "声明和指令注解须为单行原生文本。")
    lengths = _annotation_lengths(value, codepages)
    if not lengths or max(lengths) > GXWORKS2_STATEMENT_MAX_BYTES:
        _fail("invalid_edit", "声明或指令注解超出已确认的原生编码或长度。")
    return value


def _new_block(edit, start, layout):
    forms = _editable_circuit(_rung_signature(edit["replacement"]), layout.cpu, layout.storage_context)
    notes = edit.get("notes", [None] * len(forms))
    if not isinstance(notes, list) or len(notes) != len(forms):
        _fail("invalid_edit", "notes 要为每条新指令指定一条注解或 null。")
    rows = []
    widths = []
    separator = ";*" if layout.fx else ";"
    if "statement" in edit:
        row = ListRow(start, separator + _text(edit["statement"], layout.codepages))
        rows.append(row)
        widths.append(layout.width_options(row)[0])
    for (op, args, width, _), note in zip(forms, notes):
        suffix = "" if note is None else separator + _text(note, layout.codepages)
        rows.append(ListRow(start, " ".join((op, *args)) + suffix))
        widths.append(width)  # The offline writer emits a same-step note.
    return layout.arrange(rows, widths, start)


def _pasted_block(donor, layout):
    # Q/L native clipboard converts same-step donor notes to starred notes
    # that occupy one step. Their Unicode payload is preserved.
    rows = tuple(replace(row, text=row.code + ";*" + row.annotation)
                 if not layout.fx and row.instruction and row.note else row for row in donor.rows)
    widths = tuple(max(layout.width_options(row)) for row in rows)
    return layout.arrange(rows, widths, donor.start), sum(widths)


def _match(anchor, expected, *, block=False):
    if expected is not None:
        expected = ([_semantic(item) for item in _rung_signature(expected)] if block
                    else _semantic(_signature(expected)))
    if anchor != expected:
        _fail("stale_instruction", "目标步号的原指令或相邻内容已经变化。")


def _check_explicit_block(edit, old):
    if "expected_block" in edit:
        if not isinstance(edit["expected_block"], str):
            _fail("invalid_edit", "expected_block 须为完整的原生 Unicode 梯块列表文本。")
        Block.parse(edit["expected_block"]).check(old)


def _list_plan(transport, layout, step, old, edit, operation, total):
    cpu = layout.cpu
    instructions = old.instructions
    matches = [index for index, row in enumerate(instructions) if row.step == step]
    if len(matches) != 1:
        _fail("stale_instruction", "指定步号无法唯一定位到列表中的指令。")
    index, = matches
    row = instructions[index]
    _match(_semantic(row.instruction), edit["expected"])
    previous = (instructions[index - 1] if index
                else transport.read(old.start - 1).instructions[-1] if old.start else None)
    successor = layout.successor(transport, old)
    widths = layout.widths(old, successor.start)
    following = (instructions[index + 1] if index + 1 < len(instructions)
                 else successor.instructions[0])
    _match(_semantic(previous.instruction) if previous else None, edit["before"])
    _match(_semantic(following.instruction), edit["after"])
    offset = old.rows.index(row)
    old_op, old_args = row.instruction["op"], row.instruction["args"]
    old_width = _step_width(old_op, old_args, cpu, layout.storage_context)
    if operation == "delete_instruction":
        if row.note or any(item.step == step for item in old.rows[:offset]):
            raise LocalLadderUnsupported("带原生声明或注解的单条指令不可从列表删除。")
        new_widths, new_rows, value = (), (), None
    else:
        op, args, new_width, role = _editable_instruction(_signature(edit["replacement"]), cpu, layout.storage_context)
        if operation == "replace_instruction":
            if role != _instruction_role(old_op, cpu, old_args):
                _fail("unsupported_edit", "替换会改变原生梯级连接方式。")
            new_widths, suffix = (new_width + widths[offset] - old_width,), row.note
        else:
            if not index or any(item.step == step for item in old.rows[:offset]):
                raise LocalLadderUnsupported("单条插入须锚定梯块中未附声明的指令。")
            new_widths, suffix = (new_width,), ""
        value = " ".join((op, *args)) + suffix
        new_rows = (ListRow(step, value),)
    after = offset if operation == "insert_instruction" else offset + 1
    revised_rows = (*old.rows[:offset], *new_rows, *old.rows[after:])
    revised_widths = (*widths[:offset], *new_widths, *widths[after:])
    if not layout.fx:
        # When committing its list editor, Q/L serializes inline notes with
        # their own stored width, including a previously same-step note.
        revised_widths = tuple(max(layout.width_options(item)) for item in revised_rows)
    new = layout.arrange(revised_rows, revised_widths, old.start)
    if not new.instructions:
        _fail("unsupported_edit", "单条列表删除会移除整个梯块。")
    new.editable(layout)
    return offset, value, new, total + sum(revised_widths) - sum(widths)


@dataclass
class _Progress:
    completed: list[str] = field(default_factory=list)
    pending: str | None = None
    block: Block | None = None
    dispatched: bool = False

    def dispatch(self, phase):
        self.pending = phase
        self.dispatched = True

    def confirm(self, observed):
        self.block = observed
        self.completed.append(self.pending)
        self.pending = None

    def receipt(self):
        return {"completed_phases": self.completed, "pending_phase": self.pending,
                "current_state": ("unconfirmed_after_dispatch" if self.pending
                                  else self.completed[-1] if self.completed else "no_write_dispatched"),
                **({"last_verified_block": self.block.text} if self.block else {})}


def _verify(transport, expected, total, progress, *, normalize_devices=False):
    observed = transport.read(expected.start)
    try:
        expected.check(observed, normalize_devices=normalize_devices)
        transport.assert_total(total)
    except LiveLadderDiffError as error:
        error.receipt["observed_block"] = observed.text
        raise
    progress.confirm(observed)


def _native_apply(transport, layout, edit, operation, old, total, progress):
    step = old.start
    if edit["step"] not in {step, old.instructions[0].step}:
        _fail("stale_instruction", "指定步号不是原生梯块起点。")
    inserting = operation == "insert_rung"
    at_end = old.signatures == [{"op": "END", "args": []}]
    if not (inserting and at_end):
        old.editable(layout)
    if not inserting:
        _match(old.signatures, edit["expected"], block=True)
    previous = transport.read(step - 1) if step else None
    successor = old if inserting else layout.successor(transport, old)
    if previous and any(_program_control(item["op"]) for item in previous.signatures):
        raise LocalLadderUnsupported("整块编辑紧邻指针或程序控制边界。")
    after = None if successor.signatures == [{"op": "END", "args": []}] else successor.signatures
    _match(previous.signatures if previous else None, edit["before"], block=True)
    _match(after, edit["after"], block=True)
    shift = 0
    if operation != "delete_rung":
        donor_block = _new_block(edit, step, layout)
        new, shift = _pasted_block(donor_block, layout)
        with transport.donor(donor_block) as donor:
            old.check(transport.read(step))
            transport.assert_total(total)
            # A Q/L declaration owns a step but has no circuit gutter. Jump
            # to the first instruction before moving left to the gutter.
            donor.copy_block(donor_block.instructions[0].step - donor_block.start)
            transport.paste(old.instructions[0].step, donor.session.process_id, total,
                            lambda: progress.dispatch("insert_verified"))
            _verify(transport, new, total + shift, progress, normalize_devices=True)
        old.shift(shift).check(transport.read(step + shift))
        if inserting:
            return
    else:
        old.check(transport.read(step))
    width = successor.start - step
    transport.assert_total(total + shift)
    transport.cut(old.instructions[0].step + shift, lambda: progress.dispatch("cut_verified"))
    final_total = total + shift - width
    _verify(transport, successor.shift(shift - width), final_total, progress)
    if shift:
        new.check(transport.read(step), normalize_devices=True)


def apply_local(transport, edit, operation):
    started = perf_counter()
    scope = LIST_SCOPE if operation in LIST_OPERATIONS else NATIVE_SCOPE
    progress = _Progress()
    target = transport.target
    layout = BlockLayout(target.cpu, target.codepages, getattr(transport, "storage_context", None))
    unchanged = False
    readback = {"source": READBACK_SOURCE, "status": "not_attempted"}
    try:
        with transport.clipboard():
            # Jump/List are the native full-program unconverted checks. No write
            # can be issued solely on the strength of a window title or MidData.
            total = transport.total_steps()
            old = transport.read(edit["step"])
            _check_explicit_block(edit, old)
            if scope == LIST_SCOPE:
                old.editable(layout)
                offset, value, new, new_total = _list_plan(transport, layout, edit["step"], old, edit, operation, total)
                unchanged = old == new
                if not unchanged:
                    transport.assert_total(total)
                    transport.edit_list(old, offset, operation, value,
                                        lambda: progress.dispatch("list_commit_verified"))
                    _verify(transport, new, new_total, progress, normalize_devices=True)
            else:
                _native_apply(transport, layout, edit, operation, old, total, progress)
    except Exception as error:
        if not isinstance(error, LiveLadderDiffError):
            error = LiveLadderDiffError("local_block_failed", f"原生梯块操作中止：{error}")
        if progress.dispatched:
            error.outcome = "unknown" if progress.pending else "partial_observed"
            readback["status"] = ("different_content_observed" if error.code == "block_list_mismatch"
                                  else "unavailable" if progress.pending else "partial")
        error.receipt = {**error.receipt, **_version_receipt(target), **progress.receipt(),
                         "write_scope": scope if progress.dispatched else "none", "readback": readback,
                         "atomic_undo": False, "clipboard_status": transport.clipboard_status,
                         "csv_exports": 0, "csv_imports": 0,
                         "elapsed_ms": round((perf_counter() - started) * 1000),
                         **transport.donor_receipt}
        raise error
    return {"status": "unchanged" if unchanged else "applied", "submitted": not unchanged, "verified": True,
            "write_scope": "none" if unchanged else scope,
            "readback": {**readback, "status": "not_required" if unchanged else "matched"},
            "atomic_undo": False, "clipboard_status": transport.clipboard_status,
            "csv_exports": 0, "csv_imports": 0,
            "elapsed_ms": round((perf_counter() - started) * 1000),
            **progress.receipt(), **_version_receipt(target), **transport.donor_receipt}
