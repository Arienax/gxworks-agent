# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Plan source-bound physical edits from GX Works2's native block lists."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from time import perf_counter

from .csv_manager import GXWORKS2_STATEMENT_MAX_BYTES
from .live_ladder import (
    LiveLadderDiffError, _OPERANDS, _annotation_lengths, _editable_circuit,
    _editable_instruction, _instruction_role, _program_control, _rung_signature,
    _signature, _step_width, _version_receipt,
)


LIST_SCOPE = "ladder_block_list"
NATIVE_SCOPE = "ladder_block_native"
READBACK_SOURCE = "independent_ladder_block_list"
LIST_OPERATIONS = {"replace_instruction", "insert_instruction", "delete_instruction"}
NATIVE_OPERATIONS = {"insert_rung", "delete_rung", "replace_rung"}
NEW_OPERATIONS = ("insert_instruction", "delete_instruction", "replace_rung")
LOCAL_VERSION = "1.635.0.1"
LOCAL_CPUS = {"FX3U", "FX3U/FX3UC"}
_LIST_CODE = re.compile(r'(?:[^";]|"(?:[^"]|"")*")*')


class LocalLadderUnsupported(LiveLadderDiffError):
    def __init__(self, message):
        super().__init__("local_block_unsupported", message)


def _fail(code, message):
    raise LiveLadderDiffError(code, message)


def _operand(value):
    if re.fullmatch(r"[XY][0-7]+", value):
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

    def end(self, cpu):
        expected = self.start
        for row in self.instructions:
            instruction = row.instruction
            width = _step_width(instruction["op"], instruction["args"], cpu, None)
            if not width or row.step != expected:
                raise LocalLadderUnsupported("无法从列表确认梯块内的原生指令步宽。")
            expected += width
        if any(row.step not in {item.step for item in self.instructions} for row in self.rows):
            raise LocalLadderUnsupported("梯块包含未能确认归属的声明。")
        return expected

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

    def editable(self, cpu):
        signatures = self.signatures
        if any(item["op"] == "END" or _program_control(item["op"]) for item in signatures):
            _fail("unsupported_edit", "END、指针及程序控制边界不允许物理局部写入。")
        try:
            _editable_circuit(signatures, cpu, None)
        except LiveLadderDiffError as error:
            if error.code not in {"unsupported_edit", "unknown_step_width"}:
                raise
            raise LocalLadderUnsupported(str(error)) from error
        self.end(cpu)


def local_operation(edits, target):
    if (target.cpu not in LOCAL_CPUS or target.language != "en"
            or getattr(target, "software_version", None) != LOCAL_VERSION):
        raise LocalLadderUnsupported("物理局部编辑已验证 GX Works2 1.635.0.1 英文界面的 FX3U 简单 LD。")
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


def _new_block(edit, start, target):
    forms = _editable_circuit(_rung_signature(edit["replacement"]), target.cpu, None)
    notes = edit.get("notes", [None] * len(forms))
    if not isinstance(notes, list) or len(notes) != len(forms):
        _fail("invalid_edit", "notes 要为每条新指令指定一条注解或 null。")
    rows = []
    if "statement" in edit:
        rows.append(ListRow(start, ";*" + _text(edit["statement"], target.codepages)))
    for (op, args, width, _), note in zip(forms, notes):
        suffix = "" if note is None else ";*" + _text(note, target.codepages)
        rows.append(ListRow(start, " ".join((op, *args)) + suffix))
        start += width
    return Block(tuple(rows))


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


def _list_plan(transport, step, old, edit, operation, total):
    cpu = transport.target.cpu
    instructions = old.instructions
    matches = [index for index, row in enumerate(instructions) if row.step == step]
    if len(matches) != 1:
        _fail("stale_instruction", "指定步号无法唯一定位到列表中的指令。")
    index, = matches
    row = instructions[index]
    _match(_semantic(row.instruction), edit["expected"])
    previous = (instructions[index - 1] if index
                else transport.read(old.start - 1).instructions[-1] if old.start else None)
    end = old.end(cpu)
    if end >= total:
        _fail("unsupported_edit", "未确认目标梯块后的程序边界。")
    following = (instructions[index + 1] if index + 1 < len(instructions)
                 else transport.read(end).instructions[0])
    _match(_semantic(previous.instruction) if previous else None, edit["before"])
    _match(_semantic(following.instruction), edit["after"])
    offset = old.rows.index(row)
    old_op, old_args = row.instruction["op"], row.instruction["args"]
    old_width = _step_width(old_op, old_args, cpu, None)
    if operation == "delete_instruction":
        if row.note or any(item.step == step for item in old.rows[:offset]):
            raise LocalLadderUnsupported("带原生声明或注解的单条指令不可从列表删除。")
        width, new_rows, value = -old_width, (), None
    else:
        op, args, new_width, role = _editable_instruction(_signature(edit["replacement"]), cpu, None)
        if operation == "replace_instruction":
            if role != _instruction_role(old_op, cpu, old_args):
                _fail("unsupported_edit", "替换会改变原生梯级连接方式。")
            width, suffix = new_width - old_width, row.note
        else:
            if not index or any(item.step == step for item in old.rows[:offset]):
                raise LocalLadderUnsupported("单条插入须锚定梯块中未附声明的指令。")
            width, suffix = new_width, ""
        value = " ".join((op, *args)) + suffix
        new_rows = (ListRow(step, value),)
    rest = old.rows[offset if operation == "insert_instruction" else offset + 1:]
    new = Block((*old.rows[:offset], *new_rows, *(replace(item, step=item.step + width) for item in rest)))
    if not new.instructions:
        _fail("unsupported_edit", "单条列表删除会移除整个梯块。")
    new.editable(cpu)
    return offset, value, new, total + width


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
    expected.check(observed, normalize_devices=normalize_devices)
    transport.assert_total(total)
    progress.confirm(observed)


def _native_apply(transport, edit, operation, old, total, progress):
    step, cpu = edit["step"], transport.target.cpu
    if old.start != step:
        _fail("stale_instruction", "指定步号不是原生梯块起点。")
    inserting = operation == "insert_rung"
    at_end = old.signatures == [{"op": "END", "args": []}]
    if not (inserting and at_end):
        old.editable(cpu)
    if not inserting:
        _match(old.signatures, edit["expected"], block=True)
    previous = transport.read(step - 1) if step else None
    successor = old if inserting else transport.read(old.end(cpu))
    if previous and any(_program_control(item["op"]) for item in previous.signatures):
        raise LocalLadderUnsupported("整块编辑紧邻指针或程序控制边界。")
    after = None if successor.signatures == [{"op": "END", "args": []}] else successor.signatures
    _match(previous.signatures if previous else None, edit["before"], block=True)
    _match(after, edit["after"], block=True)
    shift = 0
    if operation != "delete_rung":
        new = _new_block(edit, step, transport.target)
        shift = new.end(cpu) - step
        with transport.donor(new) as donor:
            old.check(transport.read(step))
            transport.assert_total(total)
            donor.copy_block(0)
            transport.paste(step, donor.session.process_id, total, lambda: progress.dispatch("insert_verified"))
            _verify(transport, new, total + shift, progress, normalize_devices=True)
        old.shift(shift).check(transport.read(step + shift))
        if inserting:
            return
    else:
        old.check(transport.read(step))
    width = old.end(cpu) - step
    transport.assert_total(total + shift)
    transport.cut(step + shift, lambda: progress.dispatch("cut_verified"))
    final_total = total + shift - width
    _verify(transport, successor.shift(shift - width), final_total, progress)
    if shift:
        new.check(transport.read(step), normalize_devices=True)


def apply_local(transport, edit, operation):
    started = perf_counter()
    scope = LIST_SCOPE if operation in LIST_OPERATIONS else NATIVE_SCOPE
    progress = _Progress()
    target = transport.target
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
                old.editable(target.cpu)
                offset, value, new, new_total = _list_plan(transport, edit["step"], old, edit, operation, total)
                unchanged = old == new
                if not unchanged:
                    transport.assert_total(total)
                    transport.edit_list(old, offset, operation, value,
                                        lambda: progress.dispatch("list_commit_verified"))
                    _verify(transport, new, new_total, progress, normalize_devices=True)
            else:
                _native_apply(transport, edit, operation, old, total, progress)
    except Exception as error:
        if not isinstance(error, LiveLadderDiffError):
            error = LiveLadderDiffError("local_block_failed", f"原生梯块操作中止：{error}")
        if progress.dispatched:
            error.outcome = "unknown" if progress.pending else "partial_observed"
            readback["status"] = ("different_content_observed" if error.code == "block_list_mismatch"
                                  else "unavailable" if progress.pending else "partial")
        error.receipt = {**_version_receipt(target), **progress.receipt(),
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
