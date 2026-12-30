# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound edits to the simple ladder currently open in GX Works2."""
from __future__ import annotations

import csv
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp

from application.execution import DesktopResourceLock
from plc.target_identity import target_family

from .csv_manager import (CSVManager, GXWORKS2_ENGLISH_HEADER, GXWORKS2_HEADER,
                          GXWORKS2_JAPANESE_HEADER, GXWORKS2_STATEMENT_MAX_BYTES)
from .project_profiles import plc_info_target


class LiveLadderDiffError(RuntimeError):
    """Native edit failure with its outcome and the path of any retained CSV files."""

    def __init__(self, code, message, *, outcome="not_submitted"):
        super().__init__(message)
        self.code = code
        self.outcome = outcome
        self.work_directory = None
        self.receipt = {}


@dataclass
class _TransferFiles:
    path: Path
    retain: bool = False


@contextmanager
def _transfer_files():
    files = _TransferFiles(Path(mkdtemp(prefix="gxworks-live-ladder-")))
    try:
        yield files
    except LiveLadderDiffError as error:
        if files.retain:
            error.work_directory = str(files.path)
            error.args = (f"{error} CSV 文件保留于 {files.path}。",)
        raise
    except BaseException as error:
        if files.retain:
            error.add_note(f"CSV 文件保留于 {files.path}。")
        raise
    finally:
        if not files.retain:
            shutil.rmtree(files.path, ignore_errors=True)


_OPERANDS = re.compile(r'"(?:[^"]|"")*"|\S+')
_BIT_ADDRESS = re.compile(r"[A-Z]+[0-9][0-9A-F]*")
_POINTER = re.compile(r"[PI][0-9]+")
_CONTROL_BOUNDARIES = {"FOR", "NEXT", "FEND", "SRET", "RET", "IRET"}


@dataclass(frozen=True)
class _Instruction:
    row: int
    step: int
    operation: str
    operands: tuple[str, ...]
    continuations: tuple[int, ...] = ()
    statement_rows: tuple[int, ...] = ()
    note_rows: tuple[int, ...] = ()

    @property
    def signature(self):
        return {"op": self.operation, "args": list(self.operands)}


def _session_identity(session):
    return (session.process_id, session.window_handle, session.process_started,
            session.executable, session.software_version)


def _read_rows(path, cpu, language):
    try:
        header = {"en": GXWORKS2_ENGLISH_HEADER, "ja": GXWORKS2_JAPANESE_HEADER, "zh-CN": GXWORKS2_HEADER}[language]
        valid = CSVManager().validate(path, program_header=header)
        if valid.valid and plc_info_target(valid.plc_info) == cpu:
            with path.open(encoding="utf-16", newline="") as handle:
                return list(csv.reader(handle, delimiter="\t", strict=True))
    except (OSError, UnicodeError, csv.Error) as error:
        raise LiveLadderDiffError("invalid_export", "原生程序 CSV 无法完整解析。") from error
    raise LiveLadderDiffError("invalid_export", "原生程序 CSV 的完整格式或 CPU 无法确认。")


def _same_program_csv(expected, observed):
    if expected[:3] != observed[:3] or len(expected) != len(observed):
        return False
    for left, right in zip(expected[3:], observed[3:]):
        if left == right:
            continue
        if (len(left) != len(right) or len(left) < 4 or left[:3] != right[:3] or left[4:] != right[4:]
                or not all(re.fullmatch(r"[XY][0-9]+", row[3]) for row in (left, right))
                or left[3][0] != right[3][0] or int(left[3][1:]) != int(right[3][1:])):
            return False
    return True


def _instructions(rows, cpu=None, codepages=()):
    separate_text_steps = target_family(cpu) in {"Q", "L"}
    result = []
    for index, row in enumerate(rows[3:], 3):
        step, statement, opcode, operands, blank, pi, note = _columns(row)
        opcode = opcode.strip().upper()
        values = tuple(_OPERANDS.findall(operands))
        if opcode:
            step = step.strip()
            if not re.fullmatch(r"[0-9]{1,9}", step) or (result and int(step) <= result[-1].step):
                raise LiveLadderDiffError("unsupported_export", "程序指令的步号缺失、重复或发生倒序。")
            result.append(_Instruction(index, int(step), opcode, values))
        elif values:
            if (step.strip() or not result or result[-1].operation == "END"
                    or index != (result[-1].continuations or (result[-1].row,))[-1] + 1):
                raise LiveLadderDiffError("unsupported_export", "CSV 操作数续行没有唯一指令。")
            previous = result[-1]
            if statement or previous.note_rows:
                raise LiveLadderDiffError("unsupported_export", "CSV 续行的声明或注解归属不明确。")
            result[-1] = replace(previous, operands=previous.operands + values,
                                 continuations=(*previous.continuations, index))
        elif step and statement.startswith("*") and not statement.startswith("**") and not (blank or pi or note):
            if not step.isdecimal() or (result and int(step) <= result[-1].step):
                raise LiveLadderDiffError("unsupported_export", "独立行间声明缺少唯一的原生步号。")
            result.append(_Instruction(index, int(step), "*", (), statement_rows=(index,)))
        elif note and not (step or statement or blank or pi) and result:
            previous = result[-1]
            if index == (previous.note_rows or _operand_rows(previous))[-1] + 1 and previous.operation not in {"END", "*"}:
                result[-1] = replace(previous, note_rows=(*previous.note_rows, index))
    for index, item in enumerate(result):
        if item.operation == "*":
            continue
        leading = []
        expected_step = item.step
        number = item.row - 1
        while number >= 3:
            step, statement, opcode, operands, blank, pi, note = _columns(rows[number])
            if (not statement or (statement.startswith("*") and not statement.startswith("**"))
                    or (step and (not step.isdecimal() or int(step) > item.step
                                  or (not separate_text_steps and int(step) != item.step)))
                    or any((opcode, operands, blank, pi, note))):
                break
            if separate_text_steps:
                try:
                    expected_step -= _annotation_width(statement, cpu, codepages)
                except LiveLadderDiffError:
                    break
                if not step or int(step) != expected_step:
                    break
            leading.append(number)
            number -= 1
        result[index] = replace(item, statement_rows=tuple(reversed(leading)))
    return result


def _columns(row):
    return row + [""] * (7 - len(row))


def _unbound_rows(rows, instructions):
    owned = {number for item in instructions
             for number in (*item.statement_rows, *_operand_rows(item), *item.note_rows)}
    return [(number, row) for number, row in enumerate(rows[3:], 3) if number not in owned and any(row)]


def _signature(value):
    if not isinstance(value, dict) or set(value) != {"op", "args"} or not isinstance(value["op"], str):
        raise LiveLadderDiffError("invalid_edit", '预期指令必须提供 "op" 与 "args"。')
    if not isinstance(value["args"], list) or any(not isinstance(arg, str) for arg in value["args"]):
        raise LiveLadderDiffError("invalid_edit", "指令操作数必须是字符串列表。")
    return {"op": value["op"].strip().upper(), "args": value["args"]}


_RUNG_OPERATIONS = {"insert_rung", "delete_rung"}
_FX_TARGETS = {"FX3U", "FX3U/FX3UC", "FX3G", "FX3G/FX3GC", "FX3S"}
_Q_TARGETS = {"Q03UDV"}
_CONTACTS = {"LD", "LDI", "LDP", "LDF", "AND", "ANI", "ANDP", "ANDF", "OR", "ORI", "ORP", "ORF"}
_COIL_ACTIONS = {"SET": {"Y", "M", "S"}, "RST": {"Y", "M", "S", "T", "C", "D"}}
_BRANCH_OPERATIONS = {"ANB", "ORB", "MPS", "MRD", "MPP"}


def _rung_signature(value):
    if not isinstance(value, list) or not value:
        raise LiveLadderDiffError("invalid_edit", "梯级或边界须至少提供一条指令。")
    return [_signature(item) for item in value]


def _instruction_role(op, cpu, args):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY, InstructionCategory, condition_connector

    if connector := condition_connector(op):
        return connector
    if op == "OUT" or op in _COIL_ACTIONS or (op == "ZRST" and cpu in _FX_TARGETS):
        return "action"
    spec = DEFAULT_INSTRUCTION_REGISTRY.resolve(op, cpu=cpu, operand_count=len(args))
    if spec is not None and spec.category == InstructionCategory.ACTION and op != "END":
        return "action"
    return None


def _step_width(op, args, cpu, storage_context):
    from plc.instruction_steps import instruction_step_width

    if _POINTER.fullmatch(op) and not args:
        # GXW label headers use the short form for these observed P/I ranges.
        if cpu in _FX_TARGETS | _Q_TARGETS and op.startswith("P") and int(op[1:]) < 256:
            return 1
    if cpu in _Q_TARGETS and op == "RET" and not args:
        return 1
    return instruction_step_width(op, args, plc_model=cpu, context=storage_context).steps


def _editable_instruction(signature, cpu, storage_context):
    from plc.instruction_constraints import fx_out_preset_error
    from plc.ordered_source import validate_ordered_rung
    from plc.validation import _validate_element, _validate_writable_device, is_bit_device, parse_device_address

    op = signature["op"]
    fx = target_family(cpu) == "FX"
    args = [arg.strip() if arg.strip().startswith('"') else arg.strip().upper() for arg in signature["args"]]
    if any(not _OPERANDS.fullmatch(arg) or any(char in arg for char in "\r\n\t\0") for arg in args):
        raise LiveLadderDiffError("unsupported_edit", f"{op} 包含无法写入一条原生操作数行的操作数。")
    role = _instruction_role(op, cpu, args)
    width = _step_width(op, args, cpu, storage_context)
    if role is None and not width:
        raise LiveLadderDiffError("unknown_step_width", f"无法确认 {cpu} 上 {op} 的指令步宽。")
    try:
        if role is None:
            raise ValueError("需要可识别的触点、比较条件或输出指令")
        if fx and (error := fx_out_preset_error(op, args)):
            raise ValueError(error)
        if op in _CONTACTS:
            if (len(args) != 1 or not _BIT_ADDRESS.fullmatch(args[0]) or not is_bit_device(args[0], cpu)):
                raise ValueError("触点需要直接位软元件")
        elif op in _COIL_ACTIONS:
            target = parse_device_address(args[0], cpu) if len(args) == 1 and _BIT_ADDRESS.fullmatch(args[0]) else None
            allowed = _COIL_ACTIONS[op] if fx else {"Y", "M"}
            if not target or target[0] not in allowed:
                raise ValueError("线圈动作需要已知的直接软元件")
            _validate_writable_device(args[0], op, cpu, opcode=op)
        elif op == "OUT":
            target = parse_device_address(args[0], cpu) if args else None
            element = {"T": "TIMER", "C": "COUNTER"}.get(target[0], "COIL") if target else "COIL"
            if len(args) != (1 if element == "COIL" else 2):
                raise ValueError("OUT 目标和预置操作数不匹配")
            fields = {"type": element, "address": args[0]}
            if len(args) == 2:
                fields["value"] = args[1]
            _validate_element(fields, "OUT", {element}, is_output=True, plc_model=cpu)
            if len(args) == 2 and fx:
                validate_ordered_rung({"rung_id": 0, "ordered_instructions": [{"op": op, "args": args}]},
                                      plc_model=cpu, check_stack=False)
            elif len(args) == 2 and not re.fullmatch(r"K[0-9]+", args[1]):
                raise ValueError("该 CPU 仅验证了直接定时器或计数器的 K 常数预置")
        elif op == "ZRST" and fx:
            devices = [parse_device_address(arg, cpu) if _BIT_ADDRESS.fullmatch(arg) else None for arg in args]
            if (len(devices) != 2 or not all(devices) or devices[0][0] != devices[1][0]
                    or devices[0][0] not in {"M", "Y", "S", "T", "C", "D"}
                    or devices[0][1] > devices[1][1]):
                raise ValueError("ZRST 需要同类、有序且连续的直接软元件范围")
            for arg in args:
                _validate_writable_device(arg, op, cpu, opcode=op)
        else:
            validate_ordered_rung({"rung_id": 0, "ordered_instructions": [{"op": op, "args": args}]},
                                  plc_model=cpu, check_stack=False)
    except ValueError as error:
        raise LiveLadderDiffError("unsupported_edit", f"{op} 无法作为此梯级指令写入：{error}。") from error
    if not width or width < 1:
        raise LiveLadderDiffError("unknown_step_width", f"无法确认 {cpu} 上 {op} 的指令步宽。")
    return op, args, width, role


def _annotation_lengths(text, codepages):
    try:
        return {len(text.encode("cp" + str(codepage) if codepage != 54936 else "gb18030"))
                for codepage in codepages}
    except (UnicodeError, LookupError) as error:
        raise LiveLadderDiffError("unknown_step_width", "无法确认原生声明或注解的编码长度。") from error


def _annotation_width(text, cpu, codepages):
    if cpu in _FX_TARGETS:
        return 0
    if text.startswith("*") and not text.startswith("**"):
        return 1
    lengths = _annotation_lengths(text, codepages)
    if len(lengths) != 1 or text.startswith("*"):
        raise LiveLadderDiffError("unknown_step_width", "无法确认原生声明或注解的步宽。")
    return 2 + (lengths.pop() + 1) // 2


def _statement_start(rows, item, cpu, codepages):
    start = item.step
    if item.operation == "*":
        return start
    for number in reversed(item.statement_rows):
        row = rows[number]
        start -= _annotation_width(row[1], cpu, codepages)
        if (row[0] and int(row[0]) != start) or (not row[0] and cpu in _Q_TARGETS):
            raise LiveLadderDiffError("unknown_step_width", f"步号 {item.step} 的行间声明步号无法确认。")
    return start


def _native_width(rows, current, following, cpu, storage_context, codepages):
    observed = _statement_start(rows, following, cpu, codepages) - current.step
    if current.operation == "*":
        known = 1 if cpu in _Q_TARGETS else None
    else:
        known = _step_width(current.operation, current.operands, cpu, storage_context)
    note_width = sum(_annotation_width(_columns(rows[number])[6], cpu, codepages)
                     for number in current.note_rows)
    if known is None or known + note_width != observed:
        raise LiveLadderDiffError("unknown_step_width", f"步号 {current.step} 的原生步宽无法和已知指令格式确认。")
    return known, note_width


def _partition_rungs(instructions):
    from plc.ordered_source import split_ordered_circuits

    circuits, records = [], []
    for item in instructions:
        if item.operation in _CONTROL_BOUNDARIES or _POINTER.fullmatch(item.operation) or item.operation == "*":
            circuits.extend([record["source"] for record in group] for _, group, _ in split_ordered_circuits(records))
            circuits.append([item])
            records.clear()
        else:
            records.append({**item.signature, "source": item})
    circuits.extend([record["source"] for record in group] for _, group, _ in split_ordered_circuits(records))
    return circuits


def _editable_circuit(signature, cpu, storage_context):
    _require_independent_circuit(signature, cpu)
    forms = []
    for item in signature:
        op = item["op"]
        if op not in _BRANCH_OPERATIONS:
            forms.append(_editable_instruction(item, cpu, storage_context))
            continue
        width = _step_width(op, (), cpu, storage_context)
        if item["args"] or not width or width < 1:
            raise LiveLadderDiffError("unsupported_edit", f"无法确认分支指令 {op} 的原生格式和步宽。")
        forms.append((op, [], width, op))

    roles = [item[3] for item in forms]
    if any(role in _BRANCH_OPERATIONS for role in roles):
        _require_complete_branches(roles)
    elif roles[0] != "LD" or "action" not in roles or any(
            role not in {"AND", "OR"} for role in roles[1:roles.index("action")]) or any(
            role != "action" for role in roles[roles.index("action"):]):
        raise LiveLadderDiffError("unsupported_edit", "该梯级的输出边界无法安全进行结构编辑。")
    return forms


def _require_complete_branches(roles):
    def fail():
        raise LiveLadderDiffError("unsupported_edit", "分支梯级存在缺失的逻辑输入、输出或共享栈边界。")

    logic_depth = 0
    outputs = 0
    active_branch_start = 0
    saved_branches = []
    for role in roles:
        if role == "LD":
            logic_depth += 1
        elif role in {"ANB", "ORB"}:
            if logic_depth < 2:
                fail()
            logic_depth -= 1
        elif role in {"AND", "OR"}:
            if not logic_depth:
                fail()
        elif role == "action":
            if logic_depth != 1:
                fail()
            outputs += 1
        elif role == "MPS":
            if logic_depth != 1:
                fail()
            saved_branches.append(outputs)
        elif role in {"MRD", "MPP"}:
            if (logic_depth != 1 or not saved_branches
                    or outputs <= max(saved_branches[-1], active_branch_start)):
                fail()
            active_branch_start = outputs
            if role == "MPP":
                saved_branches.pop()
            else:
                saved_branches[-1] = outputs
    if logic_depth != 1 or saved_branches or roles[-1] != "action":
        fail()


def _operand_rows(item):
    return (item.row, *item.continuations)


def _has_annotation(row):
    return any(row[1:2]) or any(row[4:])


def _native_instruction_rows(step, op, args):
    return [[str(step), "", op, args[0] if args else "", "", "", ""],
            *[["", "", "", arg, "", "", ""] for arg in args[1:]]]


def _render_rows(rows, instructions, cpu, storage_context, codepages, *, inserts=None, deletes=None, replacements=None):
    inserts, deletes, replacements = inserts or {}, deletes or set(), replacements or {}
    positions = {(item.statement_rows or (item.row,))[0]: index for index, item in enumerate(instructions)}
    consumed = set()
    candidate = [row.copy() for row in rows[:3]]
    delta = 0
    for row_number, row in enumerate(rows[3:], 3):
        if row_number in consumed:
            continue
        index = positions.get(row_number)
        if index is None:
            if delta and row and row[0].strip():
                raise LiveLadderDiffError("numbered_attachment", "无法重定位带有原生步号的附属行。")
            candidate.append(row.copy())
            continue
        item = instructions[index]
        if insertion := inserts.get(item.row):
            forms, statement = insertion
            insertion_step = _statement_start(rows, item, cpu, codepages) + delta
            if statement is not None:
                candidate.append([str(insertion_step), statement, "", "", "", "", ""])
                width = _annotation_width(statement, cpu, codepages)
                insertion_step += width
                delta += width
            for op, args, width, _ in forms:
                candidate.extend(_native_instruction_rows(insertion_step, op, args))
                insertion_step += width
                delta += width
        step = item.step + delta
        if step > 999999999:
            raise LiveLadderDiffError("unsupported_edit", "重排后的步号超出原生格式。")
        row_number = item.row
        form = replacements.get(row_number)
        changing = row_number in deletes or form is not None
        if item.operation != "END" and (changing or delta):
            old_width, note_width = _native_width(rows, item, instructions[index + 1],
                                                 cpu, storage_context, codepages)
            first_step = _statement_start(rows, item, cpu, codepages)
        attached = sorted(set((*item.statement_rows, *_operand_rows(item), *item.note_rows)))
        consumed.update(attached)
        if not changing:
            for number in attached:
                current = rows[number].copy()
                if step != item.step and current[0]:
                    current[0] = str(int(current[0]) + delta)
                candidate.append(current)
            continue
        raw_rows = _operand_rows(item)
        if form is None:
            delta -= item.step - first_step + old_width + note_width
            continue
        op, args, width, _ = form
        if len(item.operands) != sum(bool(rows[number][3].strip()) for number in raw_rows):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {item.step} 无法唯一定位原生操作数行。")
        new_rows = _native_instruction_rows(step, op, args)
        if any(_has_annotation(rows[number]) for number in raw_rows[len(new_rows):]):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {item.step} 的原生续行有需保留的附注。")
        for offset, number in enumerate(raw_rows[:len(new_rows)]):
            decorated = _columns(rows[number])
            new_rows[offset][1] = decorated[1]
            new_rows[offset][4:] = decorated[4:]
        for number in item.statement_rows:
            current = rows[number].copy()
            if step != item.step and current[0]:
                current[0] = str(int(current[0]) + delta)
            candidate.append(current)
        candidate.extend(new_rows)
        candidate.extend(rows[number].copy() for number in item.note_rows)
        delta += width - old_width
    return candidate


def _plan_rungs(rows, instructions, edits, cpu, storage_context, codepages):
    if not instructions:
        raise LiveLadderDiffError("unsupported_export", "没有可确认的原生梯形图指令。")
    end = instructions[-1]
    if end.operation != "END" or end.operands or _statement_start(rows, instructions[0], cpu, codepages) != 0:
        raise LiveLadderDiffError("unsupported_edit", "无法确认原生程序的起始步或 END。")
    rungs = _partition_rungs(instructions)
    rung_values = [[item.signature for item in rung] for rung in rungs]
    slots = {rung[0].step: index for index, rung in enumerate(rungs)}
    slots[end.step] = len(rungs)
    inserts, deletes, touched = {}, set(), set()
    for edit in edits:
        if not isinstance(edit, dict) or not isinstance(edit.get("operation"), str):
            raise LiveLadderDiffError("invalid_edit", "请指定梯级操作及其相邻梯级。")
        operation = edit["operation"]
        change_field = "replacement" if operation == "insert_rung" else "expected"
        required = {"operation", "step", "before", "after", change_field}
        allowed = required | ({"statement"} if operation == "insert_rung" else set())
        if (operation not in _RUNG_OPERATIONS or not required <= edit.keys() <= allowed
                or type(edit["step"]) is not int):
            raise LiveLadderDiffError("invalid_edit", "梯级操作必须提供步号、相邻梯级和插入或删除的内容。")
        step = edit["step"]
        if step not in slots and any(item.step == step for item in instructions):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 不是可确认的梯级起点。")
        if step not in slots or step in touched:
            raise LiveLadderDiffError("stale_instruction", f"步号 {step} 不是唯一的梯级操作位置。")
        touched.add(step)
        index = slots[step]
        inserting = operation == "insert_rung"
        after_index = index if inserting else index + 1
        if not inserting and index == len(rungs):
            raise LiveLadderDiffError("unsupported_edit", "END 无法删除。")
        before = rung_values[index - 1] if index else None
        after = rung_values[after_index] if after_index < len(rungs) else None
        if ((_rung_signature(edit["before"]) if edit["before"] is not None else None) != before
                or (_rung_signature(edit["after"]) if edit["after"] is not None else None) != after
                or (not inserting and _rung_signature(edit["expected"]) != rung_values[index])):
            raise LiveLadderDiffError("stale_instruction", f"步号 {step} 的相邻或预期梯级已经变化。")

        current = rungs[index][0] if index < len(rungs) else end
        if not inserting:
            if any(_program_control(item.operation) for item in rungs[index]):
                raise LiveLadderDiffError("unsupported_edit", "无法删除程序控制指令或独立声明边界。")
            _require_independent_circuit(rung_values[index], cpu)
        for adjacent in (index - 1, after_index):
            if not 0 <= adjacent < len(rungs):
                continue
            neighbor = rungs[adjacent]
            if (_POINTER.fullmatch(neighbor[0].operation)
                    or (inserting and neighbor[0].operation in {"FEND", "SRET", "RET", "IRET", "*"})):
                raise LiveLadderDiffError("unsupported_edit", "改动紧邻标签、子程序或独立声明边界。")
            if len(neighbor) != 1 or neighbor[0].operation not in _CONTROL_BOUNDARIES | {"*"}:
                _require_independent_circuit(rung_values[adjacent], cpu, allow_control=True)
        if inserting:
            statement = edit.get("statement")
            if "statement" in edit and (not isinstance(statement, str) or not statement.strip()
                    or statement.startswith("*") or any(char in statement for char in "\r\n\t\0")):
                raise LiveLadderDiffError("invalid_edit", "新梯级声明须为单行原生声明。")
            if statement is not None:
                lengths = _annotation_lengths(statement, codepages)
                if not lengths or max(lengths) > GXWORKS2_STATEMENT_MAX_BYTES:
                    raise LiveLadderDiffError("invalid_edit", "新梯级声明超出已确认的原生编码或长度范围。")
            inserts[current.row] = (_editable_circuit(_rung_signature(edit["replacement"]), cpu, storage_context),
                                    statement)
        else:
            deletes.update(item.row for item in rungs[index])
    candidate = _render_rows(rows, instructions, cpu, storage_context, codepages, inserts=inserts, deletes=deletes)
    expected_circuits = []
    for rung in rungs:
        start = rung[0].row
        if start in inserts:
            expected_circuits.append([{"op": op, "args": args} for op, args, _, _ in inserts[start][0]])
        if start not in deletes:
            expected_circuits.append([item.signature for item in rung])
    if end.row in inserts:
        expected_circuits.append([{"op": op, "args": args} for op, args, _, _ in inserts[end.row][0]])
    actual_circuits = [[item.signature for item in rung]
                       for rung in _partition_rungs(_instructions(candidate, cpu, codepages))]
    if actual_circuits != expected_circuits:
        raise LiveLadderDiffError("unsupported_edit", "编辑后的指令无法按原位置拆分成独立梯级。")
    return candidate


def _program_control(op):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY, InstructionCategory

    return (op in _CONTROL_BOUNDARIES | {"*"} or _POINTER.fullmatch(op)
            or DEFAULT_INSTRUCTION_REGISTRY.category_of(op) == InstructionCategory.PROGRAM_CONTROL)


def _require_independent_circuit(signature, cpu, *, allow_control=False):
    from plc.instructions import condition_connector
    from plc.ordered_source import project_ordered_graph, split_ordered_circuits, validate_ordered_rung

    if any(_program_control(item["op"]) for item in signature):
        if (not allow_control or signature[-1]["op"] not in {"CALL", "CALLP", "CJ"}
                or any(_program_control(item["op"]) for item in signature[:-1])):
            raise LiveLadderDiffError("unsupported_edit", "无法确认程序控制指令所在的梯级边界。")
        # A terminal conditional jump/call consumes the circuit's logic just like an output.
        signature = [*signature[:-1], {"op": "OUT", "args": ["M0"]}]
    circuit = {"rung_id": 0, "ordered_instructions": signature}
    try:
        validate_ordered_rung(circuit, plc_model=cpu, require_catalogued=False, syntax_only=True)
    except ValueError as error:
        raise LiveLadderDiffError("unsupported_edit", f"不能唯一确定独立梯级：{error}。") from error
    groups = split_ordered_circuits(signature)
    events = project_ordered_graph(circuit)
    if (len(groups) != 1 or groups[0][1] != signature or condition_connector(signature[0]["op"]) != "LD"
            or any(item["kind"] == "barrier" for item in events)
            or not any(item["kind"] == "output" for item in events)):
        raise LiveLadderDiffError("unsupported_edit", "不能证明梯级有独立的逻辑入口和输出。")


def _plan_edits(rows, edits, cpu, storage_context=None, codepages=()):
    if not isinstance(edits, (list, tuple)) or not edits:
        raise LiveLadderDiffError("invalid_edit", "请至少提供一条局部梯形图编辑。")
    if cpu not in _FX_TARGETS | _Q_TARGETS:
        raise LiveLadderDiffError("unknown_step_width", f"尚未确认 {cpu} 的活动 CSV 步宽规则。")
    if cpu in _FX_TARGETS and any(text.startswith("*") for row in rows[3:]
                                 for text in (_columns(row)[1], _columns(row)[6])):
        raise LiveLadderDiffError("unsupported_edit", "FX 的星号声明或注解无法确认 CSV 导入后原样保留。")
    instructions = _instructions(rows, cpu, codepages)
    if unattached := _unbound_rows(rows, instructions):
        raise LiveLadderDiffError("unsupported_edit", f"CSV 第 {unattached[0][0] + 1} 行的附属内容归属不明。")
    if any(isinstance(edit, dict) and "operation" in edit for edit in edits):
        return _plan_rungs(rows, instructions, edits, cpu, storage_context, codepages)
    indices = {instruction.step: index for index, instruction in enumerate(instructions)}
    matched = set()
    replacements = {}
    for edit in edits:
        if (not isinstance(edit, dict) or set(edit) != {"step", "expected", "replacement", "before", "after"}
                or type(edit["step"]) is not int):
            raise LiveLadderDiffError("invalid_edit", "每条替换必须附带步号、原指令、替换指令及前后指令。")
        step = edit["step"]
        if step not in indices or step in matched:
            raise LiveLadderDiffError("stale_instruction", f"步号 {step} 无对应指令或重复指定。")
        matched.add(step)
        index = indices[step]
        old = instructions[index]
        before = instructions[index - 1].signature if index else None
        after = instructions[index + 1].signature if index + 1 < len(instructions) else None
        if (_signature(edit["expected"]) != old.signature
                or (_signature(edit["before"]) if edit["before"] is not None else None) != before
                or (_signature(edit["after"]) if edit["after"] is not None else None) != after):
            raise LiveLadderDiffError("stale_instruction", f"步号 {step} 的原指令或相邻指令已经变化。")

        replacement = _signature(edit["replacement"])
        if after is None or _program_control(old.operation):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 是程序控制或结束边界。")
        new = _editable_instruction(replacement, cpu, storage_context)
        if _instruction_role(old.operation, cpu, old.operands) != new[3]:
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 的替换会改变梯级连接方式。")
        if old.signature != {"op": new[0], "args": new[1]}:
            replacements[old.row] = new
    if replacements:
        return _render_rows(rows, instructions, cpu, storage_context, codepages, replacements=replacements)
    return rows


def _storage_context(target):
    if target.cpu not in _Q_TARGETS:
        return None
    from gxw.offline_project import read_offline_project
    from gxw.models import GXWFormatError
    from gxw.protection import GXWProtectionError

    try:
        return read_offline_project(target.project_path.read_bytes()).token_storage_context()
    except GXWProtectionError:
        raise
    except (OSError, GXWFormatError) as error:
        raise LiveLadderDiffError("unknown_step_width", "无法从已绑定的 Q 工程读取软元件分配。") from error


def _instruction_text(rows, item):
    fields = {
        "statements": [{"row": number + 1, "text": _columns(rows[number])[1]}
                       for number in dict.fromkeys((*item.statement_rows, *_operand_rows(item)))
                       if _columns(rows[number])[1]],
        "notes": [{"row": number + 1, "text": _columns(rows[number])[6]}
                  for number in (*_operand_rows(item), *item.note_rows) if _columns(rows[number])[6]],
    }
    return {key: value for key, value in fields.items() if value}


class LiveLadderDiff:
    def __init__(self, finder, automation):
        self.finder, self.automation = finder, automation

    def _bind(self, original, project_path, program_name, *, activate=False):
        identity = _session_identity(original)
        if not all(identity):
            raise LiveLadderDiffError("unbound_session", "运行中的 GX Works2 会话身份不完整。")
        session = self.finder.find_running(process_id=original.process_id)
        if session is None or _session_identity(session) != identity:
            raise LiveLadderDiffError("stale_session", "已选择的 GX Works2 会话发生变化。")
        return session, self.automation.inspect_live_ladder_target(
            session, project_path=project_path, program_name=program_name, activate=activate,
        )

    def _export(self, original, target, files, name):
        session, current = self._bind(original, target.project_path, target.program_name)
        if current != target:
            raise LiveLadderDiffError("stale_target", "活动梯形图编辑页面已经改变。")
        path = files.path / name
        previously_retained = files.retain
        files.retain = True
        try:
            self.automation.export_live_ladder_program(session, path, target=target)
        except LiveLadderDiffError as error:
            if error.code == "unconverted_program" and not path.exists():
                files.retain = previously_retained
            raise
        except Exception as error:
            raise LiveLadderDiffError("export_failed", f"GX Works2 CSV 导出未确认完成：{error}。") from error
        else:
            files.retain = previously_retained
        _, current = self._bind(original, target.project_path, target.program_name)
        if current != target:
            raise LiveLadderDiffError("stale_target", "导出期间活动梯形图编辑页面已经改变。")
        return _read_rows(path, target.cpu, target.language)

    def read(self, original, *, project_path, program_name):
        with DesktopResourceLock(), _transfer_files() as files:
            _, target = self._bind(original, project_path, program_name, activate=True)
            rows = self._export(original, target, files, "program.csv")
            instructions = _instructions(rows, target.cpu, getattr(target, "codepages", ()))
            result = {"project_path": str(target.project_path), "program_name": target.program_name,
                      "cpu": target.cpu, **_version_receipt(target), "instructions": [
                          {"step": item.step, **item.signature, **_instruction_text(rows, item)}
                          for item in instructions
                      ]}
            if unattached := [{"row": number + 1, "cells": row}
                              for number, row in _unbound_rows(rows, instructions)]:
                result["unbound_rows"] = unattached
            if target_family(target.cpu) in {"FX", "Q", "L"}:
                result["rungs"] = [{"step": rung[0].step, "instructions": [item.signature for item in rung]}
                                   for rung in _partition_rungs(instructions)]
            return result

    def apply(self, original, *, project_path, program_name, edits, write_mode="auto"):
        from .live_ladder_local import NEW_OPERATIONS, LocalLadderUnsupported, apply_local, local_operation
        from .ui_observations import live_editor_version_tier

        version = getattr(original, "software_version", None)
        receipt = {"software_version": version, "version_support_tier": live_editor_version_tier(version),
                   "write_scope": "none", "readback": {"status": "not_attempted"},
                   "atomic_undo": False, "clipboard_status": "unchanged"}
        local_only = isinstance(edits, (list, tuple)) and any(
            isinstance(edit, dict) and ({"expected_block", "notes"} & edit.keys()
                                       or edit.get("operation") in NEW_OPERATIONS) for edit in edits)
        try:
            if write_mode not in ("auto", "local_block", "csv"):
                raise LiveLadderDiffError("invalid_edit", "write_mode 须为 auto、local_block 或 csv。")
            with DesktopResourceLock():
                session, target = self._bind(original, project_path, program_name, activate=True)
                receipt.update(_version_receipt(target))
                if write_mode != "csv":
                    try:
                        operation = local_operation(edits, target)
                        if not hasattr(self.automation, "local_ladder"):
                            raise LocalLadderUnsupported("此编辑器未提供物理局部通道。")
                        return apply_local(self.automation.local_ladder(session, target), edits[0], operation)
                    except LocalLadderUnsupported as error:
                        if (write_mode == "local_block" or local_only or error.outcome != "not_submitted"
                                or error.receipt.get("clipboard_status") not in (None, "restored", "unchanged")):
                            raise
                        if error.receipt:
                            receipt["clipboard_status"] = error.receipt["clipboard_status"]
                if local_only:
                    raise LocalLadderUnsupported("该编辑需要原生梯块列表，无法通过整程序 CSV 提交。")
                result = self._apply_csv(original, target, edits)
                if result["submitted"]:
                    receipt.update(write_scope="active_program_csv",
                                   readback={"source": "independent_csv_export", "status": "matched"})
                else:
                    receipt["readback"] = {"status": "not_required"}
                return {**receipt, **result}
        except LiveLadderDiffError as error:
            if not error.receipt and error.outcome in {"unknown", "original_observed", "different_content_observed"}:
                readback = "unavailable" if error.outcome == "unknown" else error.outcome
                receipt.update(write_scope="active_program_csv",
                               readback={"source": "independent_csv_export", "status": readback})
            error.receipt = {**receipt, **error.receipt}
            raise

    def _apply_csv(self, original, target, edits):
        with _transfer_files() as files:
            initial = self._export(original, target, files, "original.csv")
            storage_context = _storage_context(target)
            candidate = _plan_edits(initial, edits, target.cpu, storage_context, getattr(target, "codepages", ()))
            if candidate == initial:
                return {"status": "unchanged", "submitted": False, "verified": True, **_version_receipt(target)}
            candidate_path = files.path / "candidate.csv"
            with candidate_path.open("w", encoding="utf-16", newline="") as handle:
                csv.writer(handle, delimiter="\t", quoting=csv.QUOTE_ALL,
                           lineterminator="\r\n").writerows(candidate)
            if _read_rows(candidate_path, target.cpu, target.language) != candidate:
                raise LiveLadderDiffError("invalid_candidate", "写回的程序 CSV 与计划内容不同。")
            if self._export(original, target, files, "before_submit.csv") != initial:
                raise LiveLadderDiffError("concurrent_edit", "当前程序在提交前发生变化。")
            session, current = self._bind(original, target.project_path, target.program_name)
            if current != target:
                raise LiveLadderDiffError("stale_target", "写回前活动梯形图编辑页面已经改变。")
            if _storage_context(target) != storage_context:
                raise LiveLadderDiffError("concurrent_edit", "写回前 Q 工程的已保存软元件分配已改变。")

            submit_error = None
            files.retain = True
            try:
                self.automation.import_live_ladder_program(session, candidate_path, target=target)
            except LiveLadderDiffError as error:
                if error.outcome == "not_submitted":
                    raise
                submit_error = error
            except Exception as error:
                submit_error = error
            else:
                files.retain = False
            try:
                observed = self._export(original, target, files, "after_submit.csv")
            except Exception as error:
                files.retain = True
                context = f" 写回回执：{submit_error}" if submit_error else ""
                raise LiveLadderDiffError(
                    "readback_unavailable", f"写回后无法重新读取活动梯形图：{error}。{context}",
                    outcome="unknown",
                ) from error
            if _same_program_csv(candidate, observed):
                return {"status": "applied", "submitted": True, "verified": True,
                        **_version_receipt(target),
                        **({"import_diagnostic": str(submit_error), "work_directory": str(files.path)}
                           if submit_error else {})}
            if observed == initial:
                raise LiveLadderDiffError(
                    "write_not_observed", f"重新导出显示原程序。{submit_error or ''}",
                    outcome="original_observed",
                ) from submit_error
            files.retain = True
            raise LiveLadderDiffError("readback_mismatch", "重新导出的程序与完整写回计划不同。",
                                      outcome="different_content_observed") from submit_error


def _version_receipt(target):
    return {key: getattr(target, key) for key in ("software_version", "version_support_tier")
            if getattr(target, key, None)}
