# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Route structured GX3 ladder to the grid writer or Mitsubishi instruction list."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re

from plc.identifiers import GX3_NAME, GX3_NAME_PART, gx3_name
from plc.device_profiles import native_word_value_layout
from plc.st_frontend import STParseError, parse_body

from .ld_builder import (
    MAX_ROWS, _COMPARISONS, _CONTACTS, _INTEGER_WIDTHS, _INVALID_COMMENT_CHAR, _MAX_DEPTH, _InvalidRung,
    _contact, _fields, _output, _require, _rung_comment, _visible_diagnostics, build_ld_rungs,
)
from .lddb import _LD_OUTPUT_FORMS
from .native_support import IQF_LD_CPUS, IQR_LD_CPUS, LD_M8000_UNAVAILABLE


_MNEMONIC = re.compile(r"[A-Z$+*/-][A-Z0-9_$+*/<>=.-]{0,31}", re.ASCII)
_POINTER = re.compile(r"[PI][0-9]+", re.ASCII)
_OFFLINE_DEVICE = re.compile(r"(?:[XYMTCD]|SM)[0-9A-F]+(?:\.[0-9A-F])?", re.ASCII)
_TOKEN = re.compile(r'[^\s"\x00-\x1f]+|"(?:[^"\r\n]|"")*"', re.ASCII)
_XY = re.compile(r"(?:K[1-8])?[XY]([0-9A-F]+?)(?:\.[0-9A-F]+)?(?:(?:L?Z)[0-9]+)?", re.ASCII)
_CONTACT_TYPES = dict(no="NO", nc="NC", rising="P", falling="F")
_COMPARISON_TYPES = {**_INTEGER_WIDTHS, "float": "float", "string": "string"}
_UNCONDITIONAL = {"FOR", "NEXT", "FEND", "SRET", "IRET"}
_OUT_ALIASES = {"OUT_T", "OUT_C", "OUT_ST", "OUT_LT", "OUT_LST", "OUT_LC"}
_REAL_LITERAL = re.compile(r"E([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))(?:E([+-]?[0-9]+)|([+-][0-9]+))?", re.ASCII | re.I)
_INTEGER_LITERAL = re.compile(r"(?:K[+-]?[0-9]+|H[0-9A-F]+)", re.ASCII | re.I)
_SUBSCRIPT = rf"\[(?:{GX3_NAME_PART}|[.#,:+\-*/\\()])+\]"
_REFERENCE = re.compile(rf"@?{GX3_NAME}(?:[.\\]{GX3_NAME}|{_SUBSCRIPT})*")
_STRUCT_PART = re.compile(rf"({GX3_NAME})(?:\[(-?[0-9]+(?:,-?[0-9]+){{0,2}})\])?")
_BIT_REFERENCE = re.compile(_REFERENCE.pattern + r"\.[0-9]+")
_REFERENCE_ROOT = re.compile(rf"(?:^@?|[\[,(+\-*/])({GX3_NAME})")
_REAL_ARITHMETIC = {prefix + symbol + suffix for prefix in ("E", "ED")
                    for symbol in "+-*/" for suffix in ("", "P")}
_REAL_SOURCES = {op + suffix: count for suffix in ("", "P") for op, count in
                 (("EMOV", 1), ("DEMOV", 1), ("EDMOV", 1), ("ECMP", 2), ("EDCMP", 2),
                  ("EZCP", 3), ("EDZCP", 3))}
_BODY_MLD_CAPABILITIES = ("float_compare", "string_compare", "extended_outputs", "branches",
                          "INLINE_ST", "fb_call", "fun_call", "I[n]")


@dataclass(frozen=True)
class LadderFbCall:
    instance: str
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    enable: tuple[str, ...]
    eno: str | None
    in_outs: tuple[tuple[str, str], ...] = ()

    def check_in_outs(self, names):
        """Unlike optional inputs and outputs, each bidirectional pin needs one binding."""
        required = {n.casefold(): n for n in names}
        for field, bindings in (("inputs", self.inputs), ("outputs", self.outputs)):
            for name, _ in bindings:
                if name.casefold() in required:
                    raise ValueError(f"{self.instance}.{name} is VAR_IN_OUT. Use in_outs instead of {field}.")
        seen = set()
        for name, _ in self.in_outs:
            key = name.casefold()
            if key in seen or key not in required:
                issue = "duplicate" if key in seen else "unknown"
                raise ValueError(f"{self.instance}.in_outs has a {issue} VAR_IN_OUT pin {name}.")
            seen.add(key)
        missing = [name for key, name in required.items() if key not in seen]
        if missing:
            raise ValueError(f"{self.instance}.in_outs missing VAR_IN_OUT: {', '.join(missing)}.")


@dataclass(frozen=True)
class LadderFunCall:
    function: str
    inputs: tuple[tuple[str, str], ...]
    result: str


@dataclass(frozen=True)
class LadderMld:
    instructions: tuple[str | LadderFbCall | LadderFunCall, ...]
    inline_blocks: tuple[tuple[str, ...], ...]
    contact: tuple[str, str] | None = None


def fb_contact_edit(source, edit):
    """Bind a simple left-rail contact to its local BOOL and unique native load."""
    from .models import GX3FormatError

    if (not isinstance(edit, dict) or set(edit) != {"block_id", "expected", "symbol"}
            or edit["expected"] not in ("no", "nc") or source.get("kind") != "FUNCTION_BLOCK"):
        raise GX3FormatError("Expected a bound LD FB contact, block_id, symbol and no/nc polarity.")
    matches = [cell for block in source["blocks"] if block["id"] == edit["block_id"]
               for cell in block["cells"] if cell["pos"] == (0, 0)]
    polarity, old, new = (("normally_open", "LD ", "LDI ") if edit["expected"] == "no"
                          else ("normally_closed", "LDI ", "LD "))
    if (len(matches) != 1 or matches[0].get("kind") != "contact" or matches[0].get("edge")
            or matches[0].get("polarity") != polarity or len(matches[0]["operands"]) != 1):
        raise GX3FormatError("The selected LD FB contact has changed or is not a simple load.")
    operand, = matches[0]["operands"]
    if (not source.get("label_id") or operand.get("label_id") != source["label_id"]
            or not operand.get("symbol") or operand["symbol"] != edit["symbol"]
            or operand.get("label_type") != "BOOL"):
        raise GX3FormatError("The FB contact must match the selected local BOOL.")
    return LadderMld((), (), (old + operand["symbol"], new + operand["symbol"]))


def _extended_operand(value):
    return type(value) is float or (
            isinstance(value, str) and len(value) <= 512 and bool(_TOKEN.fullmatch(value.strip()))
            and not _OFFLINE_DEVICE.fullmatch(value.strip().upper()))


def _extended_output(node, cpu):
    if not isinstance(node, dict) or not isinstance(node.get("op"), str):
        return False
    op = node["op"].upper()
    forms = _LD_OUTPUT_FORMS[cpu]
    if op not in forms:
        return bool(_MNEMONIC.fullmatch(op)) and op != "RST_WORD"
    args = node.get("args")
    if isinstance(args, list):
        if op in _OUT_ALIASES | {"OUTH"} or op == "OUT" and len(args) == 2:
            return True
        if any(_extended_operand(value) for value in args):
            return True
    return any(_extended_operand(node.get(key)) for key in ("device", "preset"))


def _extended_condition(node, depth=0):
    if not isinstance(node, dict) or depth > _MAX_DEPTH:
        return False
    if node.get("kind") == "compare" and (node.get("data_type") in ("float", "string")
                                          or node.get("width") in ("float", "string")):
        return True
    if any(_extended_operand(node.get(key)) for key in ("device", "left", "right")):
        return True
    items = node.get("items")
    return isinstance(items, list) and any(_extended_condition(item, depth + 1) for item in items)


def _real_constant(value, path, cpu, bits):
    from plc.native_arithmetic import gx3_real_value
    precision = "双精度" if bits == 64 else "单精度"
    message = f"该常量不能表示为{precision}实数。"
    suggestion = f"请填写有效的{precision}数值或 E 常量。"
    _require(value.is_finite() and (not value or -308 <= value.adjusted() <= 308),
             path, "GX3_LD_FLOAT_RANGE", message, suggestion)
    if not value:
        _require(not value.is_signed(), path, "GX3_LD_FLOAT_RANGE", message, suggestion)
        return "E0"
    # Plain decimal has a narrower range than exponential input. Never
    # expand an out-of-range exponent into a long decimal character string.
    lo, hi = (-20, 20) if bits == 64 else (-10, 11)
    if lo <= value.adjusted() <= hi:
        literal = format(value, "f")
        token = "E" + (literal.rstrip("0").rstrip(".") if "." in literal else literal)
    else:
        coefficient, exponent = format(value, "E").split("E")
        token = "E" + coefficient + exponent
    _require(len(token) <= 512 and gx3_real_value(token, cpu, bits) is not None,
             path, "GX3_LD_FLOAT_RANGE", message, suggestion)
    return token


def _operand(value, cpu, path, *, real=False, bits=32):
    if type(value) is float or (real and type(value) is int):
        return _real_constant(Decimal(str(value) if type(value) is float else value), path, cpu, bits)
    if type(value) is int and -(1 << 63) <= value < (1 << 63):
        return f"K{value}"
    token = value.strip() if isinstance(value, str) else ""
    if real:
        match = _REAL_LITERAL.fullmatch(token) if len(token) <= 512 else None
        if match:
            try:
                exponent = match[2] or match[3]
                constant = Decimal(match[1] + ("E" + exponent if exponent else ""))
            except InvalidOperation:
                raise _InvalidRung(path, "GX3_LD_FLOAT_RANGE", "实数常量超出可表示范围。",
                                   "请检查有效数字及指数。") from None
            return _real_constant(constant, path, cpu, bits)
        _require(len(token) <= 512 and _REFERENCE.fullmatch(token) and not _INTEGER_LITERAL.fullmatch(token)
                 and token.upper() not in {"TRUE", "FALSE"}, path, "GX3_LD_REAL_OPERAND",
                 "实数源操作数需要 REAL 设备或标签、JSON 数值或 E 常量。",
                 '例如填写 D20、60、75.5 或 "E60"。整数常量 "K60" 请改为 60 或 "E60"。')
    _require(0 < len(token) <= 512 and _TOKEN.fullmatch(token) and not _INVALID_COMMENT_CHAR.search(token)
             and (token.isascii() or token.startswith('"') or _REFERENCE.fullmatch(token)
                  or _BIT_REFERENCE.fullmatch(token)),
             path, "GX3_LD_OPERAND_TYPE", "操作数必须是单个三菱操作数、整数或有限浮点数。", "请逐项填写 args。")
    upper = token.upper()
    if cpu in LD_M8000_UNAVAILABLE and re.fullmatch(r"M0*8000(?:L?Z[0-9]+)?", upper):
        raise _InvalidRung(path, "GX3_DEVICE_UNAVAILABLE", f"{cpu} 梯形图不可用 M8000。", "请改用 SM400。")
    xy = _XY.fullmatch(upper)
    if cpu in IQF_LD_CPUS and xy and any(digit not in "01234567" for digit in xy[1]):
        raise _InvalidRung(path, "GX3_LD_DEVICE_RADIX", f"{cpu} 的 X/Y 地址只允许八进制数位 0–7。",
                           "请按实际 I/O 分配填写，例如 X7 后为 X10。")
    return token


def _check_counter_value(token, cpu, path, bits):
    """bodyMLD uses LC for both the contact and the numeric operand."""
    if cpu not in IQF_LD_CPUS:
        return
    match = re.fullmatch(r"(LCN?)([0-9]+)(?:L?Z[0-9]+)?", token.upper())
    if not match:
        return
    prefix, number = match.groups()
    if prefix == "LCN":
        raise _InvalidRung(path, "GX3_LD_COUNTER_OPERAND", f"{token} 是 ST 当前值写法。",
                           f"{cpu} 梯形图请在双字指令中使用 LC 编号。")
    layout = native_word_value_layout(prefix, int(number), cpu)
    if layout and bits < layout.get("minimum_operand_bits", 0):
        raise _InvalidRung(path, "GX3_LD_COUNTER_WIDTH", f"{token} 的当前值需要 32 位操作数。",
                           "比较触点请使用 width=32，数值指令请使用相应的双字形式。")


def _conditions(node, cpu, path, depth=0):
    _require(depth <= _MAX_DEPTH, path, "GX3_LD_DEPTH_LIMIT", "条件树嵌套过深。", "请展平同类分组或拆成梯级。")
    _require(isinstance(node, dict), path, "GX3_LD_OBJECT_REQUIRED", "条件应为对象。", "请提供触点或条件分组。")
    if "kind" not in node:
        _fields(node, {"op", "items"}, path)
        op, items = node.get("op"), node.get("items")
        _require(op in ("series", "parallel"), path + ".op", "GX3_LD_CONDITION_OP",
                 "未知的条件分组。", "请使用 series 或 parallel。")
        _require(isinstance(items, list) and 1 <= len(items) <= MAX_ROWS, path + ".items",
                 "GX3_LD_CONDITION_ITEMS", "分组项数无效。", f"请提供 1 到 {MAX_ROWS} 个条件。")
        groups = [_conditions(item, cpu, f"{path}.items[{i}]", depth + 1) for i, item in enumerate(items)]
        if op == "series":
            return [element for group in groups for element in group]
        return [{"type": "parallel_block", "branches": groups}]
    kind = node.get("kind")
    if not _extended_condition(node):
        _contact(node, cpu, path)
    if kind == "compare":
        _fields(node, {"kind", "op", "left", "right", "width", "data_type"}, path)
        op = node.get("op")
        data_type = node.get("data_type")
        width = node.get("width", 16)
        if "data_type" in node:
            resolved = _COMPARISON_TYPES.get(data_type) if isinstance(data_type, str) else None
            _require(resolved is not None and ("width" not in node or
                     (type(width) is type(resolved) and width == resolved)), path,
                     "GX3_LD_COMPARE_OP", "比较数据类型无效或与 width 冲突。",
                     "请使用 int16、int32、float 或 string。")
        else:
            data_type = next((name for name, value in _COMPARISON_TYPES.items()
                              if type(width) is type(value) and width == value), None)
        _require(op in _COMPARISONS and data_type is not None, path, "GX3_LD_COMPARE_OP",
                 "比较符或位宽无效。", "请使用 16、32、float 或 string。")
        operands = []
        for key in ("left", "right"):
            token = _operand(node.get(key), cpu, path + "." + key, real=data_type == "float")
            if data_type in ("int16", "int32"):
                _check_counter_value(token, cpu, path + "." + key, _COMPARISON_TYPES[data_type])
            operands.append(token)
        return [dict(type="COMPARE", expression=op, comparison_data_type=data_type, comparison_operands=operands)]
    _fields(node, {"kind", "device"}, path)
    _require(isinstance(kind, str) and kind in _CONTACTS, path + ".kind", "GX3_LD_CONTACT_KIND",
             "未知的触点类型。", "请使用 no、nc、rising、falling 或 compare。")
    value = node.get("device")
    _require(isinstance(value, str), path + ".device", "GX3_LD_DEVICE_ADDRESS",
             "触点需要软元件或标签。", "请填写地址或已声明的标签。")
    return [dict(type=_CONTACT_TYPES[kind], address=_operand(value, cpu, path + ".device"))]


def _inline_source(node, path, inline):
    _fields(node, {"op", "st_text", "args"}, path)
    args = node.get("args")
    if "st_text" not in node and isinstance(args, list) and len(args) == 1:
        source = args[0]
    else:
        _require("args" not in node, path, "GX3_LD_ARGUMENTS", "Inline ST 需要一段正文。", "使用 st_text 或单项 args。")
        source = node.get("st_text")
    _require(isinstance(source, str) and 0 < len(source) <= 512000 and not _INVALID_COMMENT_CHAR.search(source),
             path, "GX3_INLINE_ST_SOURCE", "Inline ST 正文无效。", "请填写有效的 ST 文本。")
    try:
        parsed = parse_body(source, gx3=True)
    except (STParseError, RecursionError) as error:
        raise _InvalidRung(path, "GX3_INLINE_ST_SOURCE", str(error), "请修正 Inline ST 语法。") from error
    _require(bool(parsed.body) and not parsed.declarations and not parsed.types, path, "GX3_INLINE_ST_SOURCE",
             "Inline ST 需要可执行正文。", "请在工程中单独声明标签与类型。")
    inline.append(tuple(source.splitlines()))
    return f"STB{len(inline)}", []


def _command(node, cpu, path, inline):
    _require(isinstance(node, dict), path, "GX3_LD_OBJECT_REQUIRED", "输出须为对象。", "请填写 op 和操作数。")
    code = node.get("op")
    op = code.strip().upper() if isinstance(code, str) else ""
    _require(_MNEMONIC.fullmatch(op) and op not in {"RST_WORD", "END"} and not re.fullmatch(r"STB[0-9]+", op),
             path + ".op", "GX3_LD_OUTPUT_OP", "指令助记符无效。", "请填写 GX Works3 指令名。")
    if cpu in IQR_LD_CPUS and op in {"ALT", "ALTP"}:
        raise _InvalidRung(path + ".op", "GX3_LD_OUTPUT_OP", f"{cpu} 不支持 {op}。", "iQ-R 请使用 FF。")
    if op == "INLINE_ST":
        return _inline_source(node, path, inline)
    _fields(node, {"op", "args", "device", "preset"}, path)
    if not _extended_output(node, cpu):
        _output(node, cpu, path)
    if "args" in node:
        args = node["args"]
        _require("device" not in node and "preset" not in node and isinstance(args, list) and len(args) <= 64,
                 path + ".args", "GX3_LD_ARGUMENTS", "args 必须为独立的操作数列表。", "请勿同时填写 device 或 preset。")
    elif "preset" in node or op in _OUT_ALIASES | {"OUTH"}:
        args = [node.get("device"), node.get("preset")]
        _require(op in _OUT_ALIASES | {"OUTH", "OUTHS"}, path + ".preset", "GX3_LD_ARGUMENTS",
                 "preset 仅用于定时器或计数器。", "其他指令请填写 args。")
    else:
        args = [node["device"]] if "device" in node else []
    if op in _OUT_ALIASES:
        expected = op[4:]
        _require(len(args) == 2, path + ".args", "GX3_LD_ARGUMENTS",
                 f"{op} 需要线圈和设定值。", "请按所选机型的指令图填写。")
        coil = str(args[0]).strip().upper()
        family = re.fullmatch(r"(L?ST|L?T|L?C)[0-9]+(?:L?Z[0-9]+)?", coil)
        _require(not family or family[1] == expected, path + (".args[0]" if "args" in node else ".device"),
                 "GX3_LD_ARGUMENTS", f"{coil} 与 {op} 的线圈类型不符。", f"请使用 {expected} 线圈。")
        _require(cpu not in IQF_LD_CPUS or expected not in ("LT", "LST"), path + ".op",
                 "GX3_LD_OUTPUT_OP", f"{cpu} 没有 {expected}。", "请使用 T 或 ST。")
        op = "OUT"
    if cpu in IQR_LD_CPUS:
        op = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/"}.get(op, op)
    from plc.native_scope import arithmetic_limit
    if arithmetic_limit(op, cpu):
        raise _InvalidRung(path + ".op", "GX3_LD_OUTPUT_OP", f"{cpu} 没有 {op} 梯形图指令。",
                           "请按所选机型的指令符号和数据类型填写。")
    if cpu in IQF_LD_CPUS and op in ("DEBCD", "DEBCDP", "DEBIN", "DEBINP"):
        for i, arg in enumerate(args):
            _require(isinstance(arg, str) and _REFERENCE.fullmatch(arg.strip())
                     and not _INTEGER_LITERAL.fullmatch(arg.strip()) and not _REAL_LITERAL.fullmatch(arg.strip()),
                     f"{path}.args[{i}]", "GX3_LD_REAL_OPERAND", f"{op} 需要软元件或标签。",
                     "请填写存储数值的首地址。")
    real_sources = (1 if len(args) == 2 else 2) if op in _REAL_ARITHMETIC else _REAL_SOURCES.get(op, 0)
    bits = 64 if op.startswith("ED") else 32
    operands = [_operand(value, cpu, f"{path}.args[{i}]", real=i < real_sources, bits=bits)
                for i, value in enumerate(args)]
    if op in ("OUT", "OUTH", "OUTHS"):
        from plc.scan_operands import tc_finding
        if op == "OUTHS" and cpu in IQR_LD_CPUS:
            raise _InvalidRung(path + ".op", "GX3_OUTHS_UNAVAILABLE", f"{cpu} 没有 OUTHS。", "请使用 OUT 或 OUTH。")
        if issue := tc_finding(op, operands, cpu):
            i = issue["operand_index"]
            field = f".args[{i}]" if "args" in node else (".device" if i == 0 else ".preset")
            raise _InvalidRung(path + field, issue["code"], issue["message"], "请检查线圈类型和设定值。")
    if op in ("ABSD", "DABSD", "INCD") and cpu in IQF_LD_CPUS:
        from plc.fx_drum_keys import operand_issue as drum_issue
        _require(len(operands) == 4, path + ".args", "GX3_LD_ARGUMENTS",
                 f"{op} 需要 4 个操作数。", "请填写表首地址、计数器、输出首地址和行数。")
        if issue := drum_issue(op, operands, cpu):
            raise _InvalidRung(f"{path}.args[{issue['operand_index']}]", issue["code"], issue["message"],
                               "请检查表区、计数器和输出范围。")
    from plc.native_block_compare import NAMES as comparisons, operand_issue as comparison_issue
    if op in comparisons:
        _require(len(operands) == 4, path + ".args", "GX3_LD_ARGUMENTS",
                 f"{op} 需要 4 个操作数。", "请依次填写两个比较源、结果位和比较点数。")
        if issue := comparison_issue(op, operands, cpu):
            raise _InvalidRung(f"{path}.args[{issue['operand_index']}]", issue["code"], issue["message"],
                               "请检查比较源、结果位和点数。")
    from plc.native_inplace import ROOTS as updates, order, operand_issue as update_issue
    if op in updates:
        count = len(order(op))
        _require(len(operands) == count, path + ".args", "GX3_LD_ARGUMENTS",
                 f"{op} 需要 {count} 个操作数。", "请填写可同时读写的软元件或标签。")
        if issue := update_issue(op, operands, cpu):
            raise _InvalidRung(f"{path}.args[{issue['operand_index']}]", issue["code"], issue["message"],
                               "请检查可读写的设备及位宽。")
    from plc.native_arithmetic import FORMS, operand_issue
    if (op, "iqf" if cpu in IQF_LD_CPUS else "iqr") in FORMS:
        from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
        signature = DEFAULT_INSTRUCTION_REGISTRY.resolve_catalog_form(op, cpu=cpu).spec
        _require(signature.accepts_arity(len(operands)), path + ".args", "GX3_LD_ARGUMENTS",
                 f"{op} 操作数个数有误。", "请按所选机型的指令图填写。")
        if issue := operand_issue(signature.for_operand_count(len(operands)), operands, cpu):
            raise _InvalidRung(f"{path}.args[{issue['operand_index']}]", "GX3_LD_ARGUMENTS",
                               f"{op} 常量超出当前操作数允许的格式或范围。", "请检查符号、位宽和常量前缀。")
    if cpu in IQF_LD_CPUS:
        # Use the grid operand widths for bodyMLD too. MUL/DIV have a
        # double-word destination even when both sources are single words.
        form = _LD_OUTPUT_FORMS[cpu].get(op.removesuffix("P"))
        if form:
            for i, (token, kind) in enumerate(zip(operands, form.types)):
                if kind.startswith(("A16", "A32")):
                    _check_counter_value(token, cpu, f"{path}.args[{i}]", int(kind[1:3]))
        elif numeric := re.fullmatch(r"(D?)(CMP|ZCP)P?", op):
            count = 3 if numeric[2] == "ZCP" else 2  # CMP/ZCP result is a bit group.
            for i, token in enumerate(operands[:count]):
                _check_counter_value(token, cpu, f"{path}.args[{i}]", 32 if numeric[1] else 16)
        elif re.fullmatch(r"D(?:ADD|SUB|MUL|DIV|INC|DEC|[+*/-])P?", op):
            for i, token in enumerate(operands):
                _check_counter_value(token, cpu, f"{path}.args[{i}]", 32)
    return op, operands


def _row_commands(rows, cpu, path, inline):
    _require(isinstance(rows, list) and 1 <= len(rows) <= MAX_ROWS, path + ".outputs", "GX3_LD_OUTPUTS",
             "每条梯级或输出分支必须有输出。", f"请填写 1 到 {MAX_ROWS} 个输出。")
    return [_command(item, cpu, f"{path}.outputs[{i}]", inline) for i, item in enumerate(rows)]


def _standalone(op):
    return op in _UNCONDITIONAL or _POINTER.fullmatch(op) is not None


def _branch(conditions, commands, cpu, path):
    inputs = [] if conditions == [] else _conditions(conditions, cpu, path + ".conditions")
    return dict(inputs=inputs, outputs=[dict(type="APP_INSTR", opcode=op, operands=args)
                                        for op, args in commands])


def _call_name(value, path):
    _require(gx3_name(value), path, "GX3_LD_CALL_NAME",
             "实例、函数和引脚名称须为标识符。", "请填写声明中的名称。")
    return value


def structure_reference(value):
    """Keep each member's complete constant subscript, including the order of its axes."""
    if not _REFERENCE.fullmatch(value):
        return ()
    parts = []
    for token in value.split("."):
        match = _STRUCT_PART.fullmatch(token)
        if not match:
            return ()
        indices = tuple(map(int, match[2].split(","))) if match[2] else ()
        parts.append((match[1], indices))
    return tuple(parts)


def instruction_roots(line):
    """Read LD operand roots, including index expressions, without treating members as labels."""
    tokens = _TOKEN.findall(line)
    if not tokens or tokens[0].startswith(";") or tokens[0].upper() in {"FBCALL", "FUNCALL"}:
        return set()
    return {name.casefold() for token in tokens[1:]
            if _REFERENCE.fullmatch(token) or _BIT_REFERENCE.fullmatch(token)
            for name in _REFERENCE_ROOT.findall(token)}


def _call_pins(values, cpu, path):
    _require(isinstance(values, dict) and len(values) <= 64, path, "GX3_LD_CALL_PINS",
             "引脚绑定须为对象。", "请提供最多 64 个具名引脚。")
    return tuple((_call_name(pin, path), _operand(value, cpu, path + "." + pin))
                 for pin, value in values.items())


def _fb_call(call, conditions, cpu, path):
    from plc.ir import lower_rung_instructions

    _fields(call, {"instance", "inputs", "outputs", "in_outs", "eno"}, path)
    instance = _call_name(call.get("instance"), path + ".instance")
    inputs = _call_pins(call.get("inputs", {}), cpu, path + ".inputs")
    outputs = _call_pins(call.get("outputs", {}), cpu, path + ".outputs")
    in_outs = _call_pins(call.get("in_outs", {}), cpu, path + ".in_outs")
    seen = set()
    for name, value in in_outs:
        key = name.casefold()
        field = f"{path}.in_outs.{name}"
        _require(key not in seen, field, "GX3_LD_CALL_PINS",
                 f"in_outs 重复绑定了 {name}。", "同名引脚不区分大小写，请只绑定一次。")
        seen.add(key)
        _require(structure_reference(value) and not _INTEGER_LITERAL.fullmatch(value)
                 and not _REAL_LITERAL.fullmatch(value) and value.upper() not in {"TRUE", "FALSE"},
                 field, "GX3_LD_CALL_PINS", f"in_outs.{name} 需要可写实参。", "请使用可写标签、常量下标成员或匹配的软元件。")
    eno = _operand(call["eno"], cpu, path + ".eno") if "eno" in call else None
    enable = ()
    if conditions != []:
        shared = _conditions(conditions, cpu, path.removesuffix(".fb_call") + ".conditions")
        instructions = lower_rung_instructions(dict(shared_inputs=shared), preserve_operand_case=True)
        enable = tuple(" ".join((row["op"], *row["args"])) for row in instructions)
    return LadderFbCall(instance, inputs, outputs, enable, eno, in_outs)


def _fun_call(call, cpu, path):
    _fields(call, {"function", "inputs", "result"}, path)
    name = _call_name(call.get("function"), path + ".function")
    inputs = _call_pins(call.get("inputs", {}), cpu, path + ".inputs")
    result = call.get("result")
    _require(isinstance(result, str), path + ".result", "GX3_LD_CALL_RESULT",
             "FUN 返回值需要写入软元件或标签。", "请填写 result 的目标。")
    return LadderFunCall(name, inputs, _operand(result, cpu, path + ".result"))


def _lower(rung, cpu, path, inline):
    from plc.ir import lower_rung_instructions

    _fields(rung, {"conditions", "outputs", "branches", "fb_call", "fun_call", "comment"}, path)
    comment = _rung_comment(rung.get("comment", ""), path)
    statement = [";*" + comment] if comment else []
    conditions = rung.get("conditions", [])
    if "fb_call" in rung or "fun_call" in rung:
        _require(len(rung.keys() & {"outputs", "branches", "fb_call", "fun_call"}) == 1,
                 path, "GX3_LD_CALL_POSITION", "自定义 POU 调用须独占梯级。", "请在梯级中填写一个调用。")
        if "fb_call" in rung:
            call = _fb_call(rung["fb_call"], conditions, cpu, path + ".fb_call")
        else:
            _require(conditions == [], path + ".conditions", "GX3_LD_CALL_POSITION",
                     "FUN 调用使用无 EN/ENO 的函数框。", "请为 FUN 调用省略 conditions。")
            call = _fun_call(rung["fun_call"], cpu, path + ".fun_call")
        return [*statement, call], 1, None
    if "branches" in rung:
        rows = rung["branches"]
        _require("outputs" not in rung and isinstance(rows, list) and 1 <= len(rows) <= MAX_ROWS,
                 path + ".branches", "GX3_LD_BRANCHES", "输出分支数量或字段无效。",
                 f"请填写 1 到 {MAX_ROWS} 个分支，梯级顶层省略 outputs。")
        branches = []
        for index, row in enumerate(rows):
            branch_path = f"{path}.branches[{index}]"
            _fields(row, {"conditions", "outputs"}, branch_path)
            commands = _row_commands(row.get("outputs"), cpu, branch_path, inline)
            _require(not any(_standalone(op) for op, _ in commands), branch_path, "GX3_LD_CONTROL_POSITION",
                     "无条件流程指令须独占一条梯级。", "请将该指令移到独立梯级。")
            branches.append(_branch(row.get("conditions", []), commands, cpu, branch_path))
    else:
        commands = _row_commands(rung.get("outputs"), cpu, path, inline)
        if any(_standalone(op) for op, _ in commands):
            _require(conditions == [] and len(commands) == 1, path, "GX3_LD_CONTROL_POSITION",
                     "无条件流程指令须独占一条梯级。", "省略 conditions，并将该指令单独放入 outputs。")
            op, args = commands[0]
            _require(not (_POINTER.fullmatch(op) and args), path + ".outputs[0]", "GX3_LD_ARGUMENTS",
                     "指针标签不接受操作数。", "请只填写指针标签的 op。")
            return [*statement, " ".join((op, *args))], 1, None
        branches = [_branch([], commands, cpu, path)]
    shared = {"kind": "no", "device": "SM400"} if conditions == [] else conditions
    shared_inputs = _conditions(shared, cpu, path + ".conditions")
    ordered = lower_rung_instructions(dict(shared_inputs=shared_inputs, branches=branches), preserve_operand_case=True)
    sequence = [" ".join((row["op"], *row["args"])) for row in ordered]
    return [*statement, *sequence], sum(len(branch["outputs"]) for branch in branches), ordered


def review_ld_plan(report, rungs, ordered=None, *, device_comments=None):
    """Project warnings only after successful LD validation. Never change admission."""
    from plc.scan_diagnostics import diagnose_scan, scan_warnings
    from plc.validation import SUPPORTED_PLC_MODELS

    cpu = report["plc_model"]
    if report["error_count"] or cpu not in SUPPORTED_PLC_MODELS:
        return
    if ordered is None:
        try:
            ordered = [_lower(rung, cpu, f"rungs[{i}]", [])[2] for i, rung in enumerate(rungs)]
        except _InvalidRung:
            return  # A grid-only spelling has no verified instruction sequence.
    from plc.scan_operands import tc_allocations
    findings = []
    # Calls and control flow cannot be flattened. Allocation checks still
    # apply to the rungs with independently decoded device operands.
    if all(ordered):
        networks = [dict(id=f"N{i+1:04d}", rung_id=i+1, order=i, instructions=rows,
                         comment=rungs[i].get("comment", "")) for i, rows in enumerate(ordered)]
        devices = {d: {'comment': text} for d, text in (device_comments or {}).items()
                   if isinstance(text, str)} if isinstance(device_comments, dict) else {}
        findings, _, _ = diagnose_scan(networks, plc_model=cpu, devices=devices)
    warnings = []
    allocation_count = 0
    for index, rows in enumerate(ordered):
        seen = set()
        for row in rows or ():
            for issue in tc_allocations(row["op"], row["args"], cpu):
                identifier = issue["operand"], issue["required_points"]
                if identifier in seen:
                    continue
                seen.add(identifier)
                allocation_count += 1
                if len(warnings) < 12:
                    warnings.append(dict(code=issue["code"], severity="warning", rung_index=index,
                                         path=f"rungs[{index}]", message=issue["message"],
                                         suggestion="核对工程分配点数后再编译。", addresses=[issue["operand"]],
                                         evidence=issue["sources"][:1]))
    projected = scan_warnings(findings)
    truncated = report["truncated"] or projected["truncated"] or allocation_count > len(warnings)
    for finding in projected["items"]:
        index = finding["rung_ids"][0] - 1
        warnings.append(dict(code=finding["code"], severity="warning", rung_index=index,
                             path=f"rungs[{index}]", message=finding["message"], suggestion=finding["suggestion"],
                             addresses=finding["addresses"][:12], network_refs=finding["network_refs"][:12],
                             evidence=finding["evidence"]))
    visible = _visible_diagnostics(warnings)
    report.update(warning_count=allocation_count + projected["total_count"], diagnostics=visible,
                  truncated=truncated or len(visible) < len(warnings))
    # Preserve the diagnostic ahead of optional comments on large UTF-8 batches.
    while visible and report["rung_summaries"] and len(json.dumps(report, ensure_ascii=False).encode("utf-8")) > 6800:
        report["rung_summaries"].pop()
        report["truncated"] = True


def plan_ladder_rungs(rungs, *, plc_model, force_mld=False, device_comments=None):
    """Keep the strict offline validation for existing grid inputs."""
    report, _ = build_ld_rungs(rungs, plc_model=plc_model)
    cpu = report["plc_model"]
    report["write_path"] = "lddb"
    if not force_mld and not report["error_count"]:
        review_ld_plan(report, rungs, device_comments=device_comments)
        return report, None
    if cpu not in _LD_OUTPUT_FORMS or not isinstance(rungs, list):
        return report, None
    if not all(isinstance(rung, dict) for rung in rungs):
        return report, None
    if not force_mld and not any(rung.keys() & {"branches", "fb_call", "fun_call"} or _extended_condition(rung.get("conditions")) or
               (isinstance(rung.get("outputs"), list) and
                any(_extended_output(row, cpu) for row in rung["outputs"])) for rung in rungs):
        return report, None
    if any(item["rung_index"] is None for item in report["diagnostics"]):
        return report, None

    instructions, inline, diagnostics, summaries, ordered = [], [], [], [], []
    for i, rung in enumerate(rungs):
        try:
            sequence, output_count, rows = _lower(rung, cpu, f"rungs[{i}]", inline)
            ordered.append(rows)
            instructions.extend(sequence)
        except _InvalidRung as error:
            diagnostics.append(dict(error.diagnostic, rung_index=i))
            continue
        summary = dict(rung_index=i, output_count=output_count)
        if "comment" in rung:
            summary["comment"] = rung["comment"][:80]
        summaries.append(summary)
    visible = _visible_diagnostics(diagnostics)
    report.update(write_path="bodyMLD", status="failed" if diagnostics else "passed",
                  body_mld_capabilities=list(_BODY_MLD_CAPABILITIES),
                  error_count=len(diagnostics), diagnostics=visible, rung_summaries=summaries[:12],
                  truncated=len(diagnostics) != len(visible) or len(summaries) > 12)
    if not inline:
        review_ld_plan(report, rungs, ordered, device_comments=device_comments)
    return report, None if diagnostics else LadderMld(tuple(instructions), tuple(inline))
