# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Source-bound edits to the simple ladder currently open in GX Works2."""
from __future__ import annotations

import csv
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp

from application.execution import DesktopResourceLock

from .csv_manager import CSVManager, GXWORKS2_ENGLISH_HEADER, GXWORKS2_HEADER
from .project_profiles import plc_info_target


class LiveLadderDiffError(RuntimeError):
    """Native edit failure with its outcome and the path of any retained CSV files."""

    def __init__(self, code, message, *, outcome="not_submitted"):
        super().__init__(message)
        self.code = code
        self.outcome = outcome
        self.work_directory = None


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
_SHAPES = {
    "LD": "load", "LDI": "load",
    "AND": "and", "ANI": "and",
    "OR": "or", "ORI": "or",
    "OUT": "OUT", "SET": "SET", "RST": "RST",
}


@dataclass(frozen=True)
class _Instruction:
    row: int
    step: int
    operation: str
    operands: tuple[str, ...]
    continuations: tuple[int, ...] = ()

    @property
    def signature(self):
        return {"op": self.operation, "args": list(self.operands)}


def _session_identity(session):
    return (session.process_id, session.window_handle, session.process_started,
            session.executable, session.software_version)


def _read_rows(path, cpu, language):
    try:
        header = GXWORKS2_ENGLISH_HEADER if language == "en" else GXWORKS2_HEADER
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


def _instructions(rows):
    result = []
    for index, row in enumerate(rows[3:], 3):
        step, _, opcode, operands, *_ = row + [""] * (7 - len(row))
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
            result[-1] = _Instruction(previous.row, previous.step, previous.operation,
                                      previous.operands + values, (*previous.continuations, index))
    return result


def _signature(value):
    if not isinstance(value, dict) or set(value) != {"op", "args"} or not isinstance(value["op"], str):
        raise LiveLadderDiffError("invalid_edit", '预期指令必须提供 "op" 与 "args"。')
    if not isinstance(value["args"], list) or any(not isinstance(arg, str) for arg in value["args"]):
        raise LiveLadderDiffError("invalid_edit", "指令操作数必须是字符串列表。")
    return {"op": value["op"].strip().upper(), "args": value["args"]}


_RUNG_OPERATIONS = {"insert_rung", "delete_rung"}
_FX_TARGETS = {"FX3U", "FX3U/FX3UC"}
_FX_CONTACTS = {"LD", "LDI", "LDP", "LDF", "AND", "ANI", "ANDP", "ANDF", "OR", "ORI", "ORP", "ORF"}
_FX_COIL_ACTIONS = {"SET": {"Y", "M", "S"}, "RST": {"Y", "M", "S", "T", "C", "D"}}
_FX_BRANCH_OPERATIONS = {"ANB", "ORB", "MPS", "MRD", "MPP"}


def _rung_signature(value):
    if not isinstance(value, list) or len(value) < 2:
        raise LiveLadderDiffError("invalid_edit", "梯级至少需要一条条件和一条输出指令。")
    return [_signature(item) for item in value]


def _fx_role(op, cpu, args):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY, InstructionCategory, condition_connector

    if connector := condition_connector(op):
        return connector
    if op == "OUT" or op in _FX_COIL_ACTIONS:
        return "action"
    spec = DEFAULT_INSTRUCTION_REGISTRY.resolve(op, cpu="FX3U" if cpu in _FX_TARGETS else cpu,
                                                operand_count=len(args))
    if spec is not None and spec.category == InstructionCategory.ACTION and op != "END":
        return "action"
    return None


def _fx_instruction(signature, cpu):
    from plc.instruction_steps import instruction_step_width
    from plc.instruction_constraints import fx_out_preset_error
    from plc.ordered_source import validate_ordered_rung
    from plc.validation import _validate_element, _validate_writable_device, is_bit_device, parse_device_address

    op = signature["op"]
    args = [arg.strip() if arg.strip().startswith('"') else arg.strip().upper() for arg in signature["args"]]
    if any(not _OPERANDS.fullmatch(arg) or any(char in arg for char in "\r\n\t\0") for arg in args):
        raise LiveLadderDiffError("unsupported_edit", f"{op} 包含无法写入一条原生操作数行的操作数。")
    role = _fx_role(op, cpu, args)
    try:
        if role is None:
            raise ValueError("需要可识别的触点、比较条件或输出指令")
        if error := fx_out_preset_error(op, args):
            raise ValueError(error)
        if op in _FX_CONTACTS:
            if (len(args) != 1 or not _BIT_ADDRESS.fullmatch(args[0]) or not is_bit_device(args[0], cpu)):
                raise ValueError("触点需要直接位软元件")
        elif op in _FX_COIL_ACTIONS:
            target = parse_device_address(args[0], cpu) if len(args) == 1 and _BIT_ADDRESS.fullmatch(args[0]) else None
            if not target or target[0] not in _FX_COIL_ACTIONS[op]:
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
            if len(args) == 2:
                validate_ordered_rung({"rung_id": 0, "ordered_instructions": [{"op": op, "args": args}]},
                                      plc_model="FX3U", check_stack=False)
        else:
            validate_ordered_rung({"rung_id": 0, "ordered_instructions": [{"op": op, "args": args}]},
                                  plc_model="FX3U", check_stack=False)
    except ValueError as error:
        raise LiveLadderDiffError("unsupported_edit", f"{op} 无法作为此梯级指令写入：{error}。") from error
    width = instruction_step_width(op, args, plc_model=cpu).steps
    if not width or width < 1:
        raise LiveLadderDiffError("unknown_step_width", f"无法确认 {op} 的指令步宽。")
    return op, args, width, role


def _native_width(current, following, cpu):
    from plc.instruction_steps import instruction_step_width

    observed = following.step - current.step
    known = instruction_step_width(current.operation, current.operands, plc_model=cpu).steps
    if known != observed:
        raise LiveLadderDiffError("unknown_step_width", f"步号 {current.step} 的原生步宽无法和已知指令格式确认。")
    return observed


def _partition_rungs(instructions):
    from plc.ordered_source import split_ordered_circuits

    records = [{**item.signature, "source": item} for item in instructions]
    return [[record["source"] for record in group] for _, group, _ in split_ordered_circuits(records)]


def _editable_fx_circuit(signature, cpu):
    from plc.instruction_steps import instruction_step_width

    _require_independent_circuit(signature, cpu)
    forms = []
    for item in signature:
        op = item["op"]
        if op not in _FX_BRANCH_OPERATIONS:
            forms.append(_fx_instruction(item, cpu))
            continue
        width = instruction_step_width(op, (), plc_model=cpu).steps
        if item["args"] or not width or width < 1:
            raise LiveLadderDiffError("unsupported_edit", f"无法确认分支指令 {op} 的原生格式和步宽。")
        forms.append((op, [], width, op))

    roles = [item[3] for item in forms]
    if any(role in _FX_BRANCH_OPERATIONS for role in roles):
        _require_complete_fx_branches(roles)
    elif roles[0] != "LD" or "action" not in roles or any(
            role not in {"AND", "OR"} for role in roles[1:roles.index("action")]) or any(
            role != "action" for role in roles[roles.index("action"):]):
        raise LiveLadderDiffError("unsupported_edit", "该梯级的输出边界无法安全进行结构编辑。")
    return forms


def _require_complete_fx_branches(roles):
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


def _render_fx_rows(rows, instructions, cpu, *, inserts=None, deletes=None, replacements=None):
    inserts, deletes, replacements = inserts or {}, deletes or set(), replacements or {}
    positions = {item.row: index for index, item in enumerate(instructions)}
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
        step = item.step + delta
        for op, args, width, _ in inserts.get(row_number, ()):
            candidate.extend(_native_instruction_rows(step, op, args))
            step += width
            delta += width
        form = replacements.get(row_number)
        changing = row_number in deletes or form is not None
        old_width = _native_width(item, instructions[index + 1], cpu) if (
            item.operation != "END" and (changing or delta)) else None
        if not changing:
            current = row.copy()
            if step != item.step:
                current[0] = str(step)
            candidate.append(current)
            continue
        raw_rows = _operand_rows(item)
        consumed.update(raw_rows)
        if form is None:
            delta -= old_width
            continue
        op, args, width, _ = form
        if len(item.operands) != sum(bool(rows[number][3].strip()) for number in raw_rows):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {item.step} 无法唯一定位原生操作数行。")
        new_rows = _native_instruction_rows(step, op, args)
        if any(_has_annotation(rows[number]) for number in raw_rows[len(new_rows):]):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {item.step} 的原生续行有需保留的附注。")
        for offset, number in enumerate(raw_rows[:len(new_rows)]):
            decorated = rows[number] + [""] * (7 - len(rows[number]))
            new_rows[offset][1] = decorated[1]
            new_rows[offset][4:] = decorated[4:]
        candidate.extend(new_rows)
        delta += width - old_width
    return candidate


def _plan_rungs(rows, edits, cpu):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY, InstructionCategory

    instructions = _instructions(rows)
    end = instructions[-1]
    if cpu not in _FX_TARGETS or end.operation != "END" or end.operands or instructions[0].step != 0:
        raise LiveLadderDiffError("unsupported_edit", "无法确认可结构编辑的 FX3U/FX3UC 梯形图程序。")
    if any(DEFAULT_INSTRUCTION_REGISTRY.category_of(item.operation) == InstructionCategory.PROGRAM_CONTROL
           for item in instructions[:-1]):
        raise LiveLadderDiffError("unsupported_edit", "含程序控制指令时无法确认结构编辑的执行范围。")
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
        if (operation not in _RUNG_OPERATIONS or set(edit) != {"operation", "step", "before", "after", change_field}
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

        start = rungs[index][0].row if index < len(rungs) else end.row
        preceding = _operand_rows(rungs[index - 1][-1])[-1] + 1 if index else 3
        affected = range(preceding, start)
        if not inserting:
            _editable_fx_circuit(rung_values[index], cpu)
            next_row = rungs[after_index][0].row if after_index < len(rungs) else end.row
            delete_rows = {number for item in rungs[index] for number in _operand_rows(item)}
            affected = range(preceding, next_row)
            annotated = any(_has_annotation(rows[number]) if number in delete_rows else any(rows[number])
                            for number in affected)
        else:
            annotated = any(any(rows[number]) for number in affected)
        if annotated:
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 附近有声明或注解，无法确认其归属。")
        # The neighboring circuits must not depend on our accumulator or save stack.
        for adjacent in (index - 1, after_index):
            if 0 <= adjacent < len(rungs):
                _require_independent_circuit(rung_values[adjacent], cpu)
        if inserting:
            inserts[start] = _editable_fx_circuit(_rung_signature(edit["replacement"]), cpu)
        else:
            deletes.update(item.row for item in rungs[index])
    candidate = _render_fx_rows(rows, instructions, cpu, inserts=inserts, deletes=deletes)
    expected_circuits = []
    for rung in rungs:
        start = rung[0].row
        if start in inserts:
            expected_circuits.append([{"op": op, "args": args} for op, args, _, _ in inserts[start]])
        if start not in deletes:
            expected_circuits.append([item.signature for item in rung])
    if end.row in inserts:
        expected_circuits.append([{"op": op, "args": args} for op, args, _, _ in inserts[end.row]])
    actual_circuits = [[item.signature for item in rung] for rung in _partition_rungs(_instructions(candidate))]
    if actual_circuits != expected_circuits:
        raise LiveLadderDiffError("unsupported_edit", "编辑后的指令无法按原位置拆分成独立梯级。")
    return candidate


def _require_independent_circuit(signature, cpu):
    from plc.instructions import condition_connector
    from plc.ordered_source import project_ordered_graph, split_ordered_circuits, validate_ordered_rung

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


def _plan_edits(rows, edits, cpu):
    from plc.instruction_steps import instruction_step_width
    from plc.validation import PLCJsonValidationError, _validate_writable_device, is_bit_device, parse_device_address

    if not isinstance(edits, (list, tuple)) or not edits:
        raise LiveLadderDiffError("invalid_edit", "请至少提供一条局部梯形图编辑。")
    if any(isinstance(edit, dict) and "operation" in edit for edit in edits):
        return _plan_rungs(rows, edits, cpu)
    instructions = _instructions(rows)
    indices = {instruction.step: index for index, instruction in enumerate(instructions)}
    candidate = [row.copy() for row in rows]
    matched = set()
    fx_replacements = {}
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
        if cpu in _FX_TARGETS:
            new = _fx_instruction(replacement, cpu)
            if _fx_role(old.operation, cpu, old.operands) != new[3]:
                raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 的替换会改变梯级连接方式。")
            if old.signature != {"op": new[0], "args": new[1]}:
                fx_replacements[old.row] = new
            continue
        op, args = replacement["op"], replacement["args"]
        if (len(old.operands) != 1 or len(args) != 1 or len(rows[old.row]) < 4
                or not rows[old.row][3].strip() or old.operation not in _SHAPES
                or _SHAPES[old.operation] != _SHAPES.get(op)):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 只支持同类的基本单软元件指令。")
        previous, new = old.operands[0].upper(), args[0].strip().upper()
        addresses = [parse_device_address(arg, cpu) if _BIT_ADDRESS.fullmatch(arg) else None
                     for arg in (previous, new)]
        if (not all(addresses) or addresses[0][0] != addresses[1][0]
                or not all(is_bit_device(arg, cpu) for arg in (previous, new))
                or (op in {"OUT", "SET", "RST"} and addresses[1][0] not in {"Y", "M"})):
            raise LiveLadderDiffError("unsupported_edit", f"步号 {step} 需要同类型的直接位软元件。")
        if op in {"OUT", "SET", "RST"}:
            try:
                _validate_writable_device(new, f"步号 {step}", cpu, opcode=op)
            except PLCJsonValidationError as error:
                raise LiveLadderDiffError("unsupported_edit", str(error)) from error
        widths = [instruction_step_width(code, [arg], plc_model=cpu).steps
                  for code, arg in ((old.operation, previous), (op, new))]
        if (widths[0] is None or widths[0] != widths[1]
                or after is None or instructions[index + 1].step - step != widths[0]):
            raise LiveLadderDiffError("unsupported_edit", f"无法确认步号 {step} 的替换占用相同程序步数。")
        if old.operation != op or previous != new:
            candidate[old.row][2] = op
            candidate[old.row][3] = new
    if fx_replacements:
        return _render_fx_rows(rows, instructions, cpu, replacements=fx_replacements)
    return candidate


class LiveLadderDiff:
    def __init__(self, finder, automation):
        self.finder, self.automation = finder, automation

    def _bind(self, original, project_path, program_name):
        identity = _session_identity(original)
        if not all(identity):
            raise LiveLadderDiffError("unbound_session", "运行中的 GX Works2 会话身份不完整。")
        session = self.finder.find_running(process_id=original.process_id)
        if session is None or _session_identity(session) != identity:
            raise LiveLadderDiffError("stale_session", "已选择的 GX Works2 会话发生变化。")
        return session, self.automation.inspect_live_ladder_target(
            session, project_path=project_path, program_name=program_name,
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
        except LiveLadderDiffError:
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
            _, target = self._bind(original, project_path, program_name)
            rows = self._export(original, target, files, "program.csv")
            instructions = _instructions(rows)
            result = {"project_path": str(target.project_path), "program_name": target.program_name,
                      "cpu": target.cpu, "instructions": [
                          {"step": item.step, **item.signature} for item in instructions
                      ]}
            if target.cpu in _FX_TARGETS:
                result["rungs"] = [{"step": rung[0].step, "instructions": [item.signature for item in rung]}
                                   for rung in _partition_rungs(instructions)]
            return result

    def apply(self, original, *, project_path, program_name, edits):
        with DesktopResourceLock(), _transfer_files() as files:
            _, target = self._bind(original, project_path, program_name)
            initial = self._export(original, target, files, "original.csv")
            candidate = _plan_edits(initial, edits, target.cpu)
            if candidate == initial:
                return {"status": "unchanged", "submitted": False, "verified": True}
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

            submit_error = None
            files.retain = True
            try:
                self.automation.import_live_ladder_program(session, candidate_path, target=target)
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
