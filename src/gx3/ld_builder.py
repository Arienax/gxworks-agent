# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Validate a structured GX3 ladder and build deterministic LDDB grids."""
from dataclasses import dataclass
import json
import re

from plc.device_profiles import DEVICE_LIMITS
from plc.validation import parse_device_reference

from .devices import ld_device_number
from .lddb import (_COMPARISONS, _INPLACE_ARITHMETIC, _LD_OUTPUT_FORMS, parse_ladder, statement_length,
                   verify_lddb_roundtrip)
from .models import GX3FormatError
from .native_support import IQF_LD_CPUS, IQR_LD_CPUS, LD_M8000_UNAVAILABLE, PROTECTED_DEFAULT_CPUS


MAX_RUNGS = 512
MAX_COLUMNS = 32
MAX_ROWS = 64
MAX_COMMENT_UNITS = 1024
_INVALID_COMMENT_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_MAX_DEPTH = 16
_INTEGER_WIDTHS = {"int16": 16, "int32": 32}
_CONTACTS = {"no": ("a", "a"), "nc": ("b", "a"), "rising": ("a", "p"), "falling": ("a", "f")}
_BIT_READ = frozenset({"X", "Y", "M", "SM", "T", "C"})
_BIT_WRITE = frozenset({"Y", "M"})
_TIMER_OUTPUTS = {"OUT_T": "T", "OUT_C": "C", "OUTH": "T"}
_COUNT_OUTPUTS = {"BMOV", "FMOV"}
_ARITHMETIC_PAIRS = {"*", "/", "MUL", "DIV"}


@dataclass(frozen=True)
class _Operand:
    data: str
    symbols: tuple[tuple[int, str], ...]
    number: int
    prefix: str | None = None


@dataclass(frozen=True)
class _Cell:
    category: str
    symbol: str
    code: int
    flag: str
    types: tuple[str, ...]
    operands: tuple[_Operand, ...]
    width: int


@dataclass(frozen=True)
class _Rung:
    data: str
    width: int
    height: int
    comment: str


class _InvalidRung(ValueError):
    def __init__(self, path, code, message, suggestion):
        super().__init__(message)
        self.diagnostic = dict(path=path, code=code, message=message, suggestion=suggestion)


def _require(valid, path, code, message, suggestion):
    if not valid:
        raise _InvalidRung(path, code, message, suggestion)


def _fields(value, keys, path):
    _require(isinstance(value, dict), path, "GX3_LD_OBJECT_REQUIRED", "此字段应为对象。", "按梯形图 JSON 契约填写。")
    _require(value.keys() <= keys, path, "GX3_LD_UNKNOWN_FIELD", "对象包含不支持的字段。",
             "仅使用 " + "、".join(sorted(keys)) + "。")


def _device(value, cpu, path, prefixes, *, span=1, word_bit=False):
    text = value.strip().upper() if isinstance(value, str) and len(value) <= 32 else ""
    if cpu in LD_M8000_UNAVAILABLE and re.fullmatch(r"M0*8000", text):
        raise _InvalidRung(path, "GX3_DEVICE_UNAVAILABLE", f"{cpu} 梯形图不可用 M8000。",
                           "常开运行条件请改用 SM400。")
    if cpu in IQF_LD_CPUS and re.fullmatch(r"[XY][0-9A-F]+", text) and any(digit not in "01234567" for digit in text[1:]):
        raise _InvalidRung(path, "GX3_LD_DEVICE_RADIX", f"{cpu} 的 X/Y 地址只允许八进制数位 0–7。",
                           "X7/Y7 后的地址为 X10/Y10，请按实际 I/O 分配填写。")
    address = parse_device_reference(text, cpu)
    _require(address is not None, path, "GX3_LD_DEVICE_ADDRESS", "软元件地址无效或超出型号范围。",
             "请核对软元件编号及目标 CPU。")
    prefix, number, bit = (address[key] for key in ("prefix", "number", "bit"))
    if not (word_bit and prefix == "D" and bit is not None):
        _require(prefix in prefixes and bit is None, path, "GX3_LD_OPERAND_TYPE", "软元件类型不符合此操作数。",
                 "请使用 " + "、".join(sorted(prefixes)) + " 地址" + ("，也可使用 D0.0 形式的字位。" if word_bit else "。"))
    limit = DEVICE_LIMITS[cpu][prefix]
    _require(limit is None or number + span - 1 <= limit, path, "GX3_LD_DEVICE_SPAN",
             "指令占用的连续软元件超出型号范围。", "降低起始地址或缩短操作长度。")
    stored = ld_device_number(cpu, prefix, number)
    data = f"d{{s=#:a={stored}:vt=nn}}"
    symbols = ((len(prefix), prefix),)
    if bit is not None:
        data = f"M{{b={data}:m=c{{s=#:v={bit}}}}}"
        symbols += ((4, "Dots"),)
    return _Operand(data, symbols, number, prefix)


def _number(value, cpu, path, bits, *, writable=False, literal_min=None, span=1, unsigned=False):
    if type(value) is int and not writable:
        limit = 1 << (bits if unsigned else bits - 1)
        minimum = -limit if literal_min is None else literal_min
        _require(minimum <= value < limit, path, "GX3_LD_CONSTANT_RANGE", "整数常量超出操作数范围。",
                 f"请使用 {minimum} 到 {limit - 1} 的整数。")
        sign = "u" if value >= 1 << (bits - 1) else "s"
        return _Operand(f"c{{s=#:v={value}:si={sign}}}", ((3, "K_2" if bits == 32 else "K_1"),), value)
    _require(isinstance(value, str), path, "GX3_LD_OPERAND_TYPE", "此处需要数值软元件或整数。",
             "请使用 D0 形式的地址。" if writable else "请填写 D0 或 JSON 整数，例如 5。")
    return _device(value, cpu, path, {"D"}, span=max(span, bits // 16))


def _contact(node, cpu, path):
    kind = node.get("kind")
    if kind == "compare":
        _fields(node, {"kind", "op", "left", "right", "width", "data_type"}, path)
        kind_name = node.get("data_type", "int16")
        width = _INTEGER_WIDTHS.get(kind_name) if isinstance(kind_name, str) else None
        bits, op = node.get("width", width), node.get("op")
        _require("data_type" not in node or (width is not None and bits == width),
                 path + ".data_type", "GX3_LD_COMPARE_WIDTH",
                 "整数比较类型与位宽不匹配。", "请选择 int16 或 int32，并省略 width 或提供一致的位宽。")
        _require(type(bits) is int and bits in (16, 32), path + ".width", "GX3_LD_COMPARE_WIDTH",
                 "比较位宽应为 16 或 32。", "省略 width 可使用 16 位比较。")
        _require(op in _COMPARISONS, path + ".op", "GX3_LD_COMPARE_OP",
                 "不支持此比较符。", "可用比较符为 " + "、".join(_COMPARISONS) + "。")
        operands = tuple(_number(node.get(key), cpu, path + "." + key, bits) for key in ("left", "right"))
        return _Cell("ct", op, len(op), "a", (f"A{bits}s",) * 2, operands, 3)
    _fields(node, {"kind", "device"}, path)
    _require(isinstance(kind, str) and kind in _CONTACTS, path + ".kind", "GX3_LD_CONTACT_KIND",
             "未知的触点类型。", "请使用 no、nc、rising、falling 或 compare。")
    op, flag = _CONTACTS[kind]
    operand = _device(node.get("device"), cpu, path + ".device", _BIT_READ, word_bit=True)
    return _Cell("ct", op, 1, flag, ("Abl",), (operand,), 1)


def _output(node, cpu, path):
    if isinstance(node, dict) and isinstance(node.get("op"), str) and node["op"].upper() == "INLINE_ST":
        raise _InvalidRung(path + ".op", "GX3_INLINE_ST_SYNTHESIS_UNSUPPORTED",
                           "结构化梯级无法新建 Inline ST 框。",
                           "如工程已包含 Inline ST 框，请用 inline_st_edits 编辑现有正文。")
    _fields(node, {"op", "device", "preset", "args"}, path)
    op = node.get("op")
    op = op.upper() if isinstance(op, str) else ""
    forms = _LD_OUTPUT_FORMS[cpu]
    if cpu in IQR_LD_CPUS and op in {"ALT", "ALTP"}:
        raise _InvalidRung(path + ".op", "GX3_LD_OUTPUT_OP", f"{cpu} 不支持 {op}。", "iQ-R 的位反转请使用 FF。")
    _require(op in forms and op != "RST_WORD", path + ".op", "GX3_LD_OUTPUT_OP",
             f"{cpu} 的梯级合成不支持输出形式 {op!r}。", "请从 supported_ops.outputs 选择。")
    form = forms[op]
    if op in _TIMER_OUTPUTS:
        _fields(node, {"op", "device", "preset"}, path)
        operands = (_device(node.get("device"), cpu, path + ".device", {_TIMER_OUTPUTS[op]}),
                    _number(node.get("preset"), cpu, path + ".preset", 16, literal_min=0, unsigned=op == "OUT_C"))
    else:
        _fields(node, {"op", "device", "args"}, path)
        if "device" in node:
            _require(len(form.types) == 1 and "args" not in node, path + ".device", "GX3_LD_ARGUMENTS",
                     "device 仅用于一个操作数，且不能与 args 同时使用。", "请只填写 device 或 args。")
            values, paths = [node["device"]], [path + ".device"]
        else:
            values = node.get("args")
            # On iQ-F ADD and SUB also set flags and take three operands.
            # Only iQ-R treats these editor names as aliases of + and -.
            symbol = {"ADD": "+", "SUB": "-"}.get(op, op) if cpu in IQR_LD_CPUS else op
            inplace = _INPLACE_ARITHMETIC.get(symbol)
            if inplace and isinstance(values, list) and len(values) == 2:
                form = inplace
            suggestion = "请提供 2 或 3 个操作数。" if inplace else f"请提供 {len(form.types)} 个操作数。"
            _require(isinstance(values, list) and len(values) == len(form.types), path + ".args",
                     "GX3_LD_ARGUMENTS", "操作数个数与指令不符。", suggestion)
            paths = [f"{path}.args[{index}]" for index in range(len(values))]
        if op == "RST" and "RST_WORD" in forms and isinstance(values[0], str) and re.fullmatch(
                r"D[0-9]+", values[0].strip().upper()):
            form = forms["RST_WORD"]
        count = 1
        if op in _COUNT_OUTPUTS:
            count = values[2]
            _require(type(count) is int and 1 <= count <= 32767, paths[2], "GX3_LD_TRANSFER_COUNT",
                     "块传送长度须为正的 16 位整数常量。", "请填写 1 到 32767 的整数。")
        args = []
        for index, (value, field, kind, direction) in enumerate(zip(values, paths, form.types, form.directions)):
            if kind in {"Abl", "Aea"}:
                prefixes = _BIT_WRITE | {"T", "C"} if op == "RST" else _BIT_WRITE
                arg = _device(value, cpu, field, prefixes)
            else:
                span = count if index == 1 or index == 0 and op == "BMOV" else 1
                if op in _ARITHMETIC_PAIRS and index == 2:
                    span = 2
                arg = _number(value, cpu, field, 32 if "32" in kind else 16,
                              writable=direction != "read" or op == "BMOV" and index == 0, span=span)
            args.append(arg)
        if op == "ZRST":
            start, end = args
            _require(start.prefix == end.prefix and start.number <= end.number, paths[1], "GX3_LD_RESET_RANGE",
                     "ZRST 两端须为同类型，且起始地址应小于或等于结束地址。", "可使用 M0、M10 或 Y0、Y7。")
        operands = tuple(args)
    return _Cell("cl", form.symbol, form.code, form.flag, form.types, operands, form.width)


def _dimensions(width, height, path):
    _require(width <= MAX_COLUMNS and height <= MAX_ROWS, path, "GX3_LD_GRID_LIMIT",
             f"梯级超过 {MAX_COLUMNS} 列或 {MAX_ROWS} 行。", "请拆成多个梯级，必要时用中间 M 软元件连接。")


class _Grid:
    def __init__(self, cpu):
        self.cpu = cpu
        self.cells = {}
        self.verticals = set()

    def condition(self, node, x, y, path, depth=0):
        _require(depth <= _MAX_DEPTH, path, "GX3_LD_DEPTH_LIMIT", "条件树嵌套过深。", "请展平同类分组或拆成梯级。")
        _require(isinstance(node, dict), path, "GX3_LD_OBJECT_REQUIRED", "条件应为对象。", "请提供触点或条件分组。")
        if "kind" in node:
            cell = _contact(node, self.cpu, path)
            _dimensions(x + cell.width, y + 1, path)
            self.cells[x, y] = cell
            return cell.width, 1
        _fields(node, {"op", "items"}, path)
        op, items = node.get("op"), node.get("items")
        _require(op in ("series", "parallel"), path + ".op", "GX3_LD_CONDITION_OP", "未知的条件分组。",
                 "请使用 series 串联或 parallel 并联。")
        _require(isinstance(items, list) and 1 <= len(items) <= MAX_ROWS, path + ".items",
                 "GX3_LD_CONDITION_ITEMS", "分组项数无效。", f"请提供 1 到 {MAX_ROWS} 个条件。")
        shapes = []
        width, height = 0, 0
        for index, child in enumerate(items):
            column = x + width if op == "series" else x
            row = y + height if op == "parallel" else y
            child_width, child_height = self.condition(child, column, row, f"{path}.items[{index}]", depth + 1)
            shapes.append((row, child_width))
            if op == "series":
                width, height = width + child_width, max(height, child_height)
            else:
                width, height = max(width, child_width), height + child_height
        if op == "parallel":
            for row, child_width in shapes:
                for column in range(x + child_width, x + width):
                    self.cells[column, row] = None
            self.join(x, y, height)
            self.join(x + width, y, height)
        return width, height

    def join(self, x, y, height):
        if x > 0:  # All rows already share the left rail.
            self.verticals.update((x, row) for row in range(y + 1, y + height))

    def serialize(self, width, height):
        symbols, entries = [], []
        for (x, y), cell in sorted(self.cells.items()):
            if cell is None:
                text = "-"
            else:
                symbols.append((cell.code, cell.symbol))
                types = ":".join(f"as{{vt={kind}}}" for kind in cell.types)
                args = ":".join(arg.data for arg in cell.operands)
                text = f"ce{{op={cell.category}{{op=#:ct={cell.flag}:as=[{types}]}}:args=[{args}]}}"
                for arg in cell.operands:
                    symbols.extend(arg.symbols)
            entries.append(f"e{{s={text}:pos={x},{y}}}")
        header = ":".join(["V1", str(len(symbols)), *(str(code) for code, _ in symbols),
                           *(symbol for _, symbol in symbols)])
        joins = ""
        if self.verticals:
            joins = ":vs=[" + ":".join(f"v{{pos={x},{y}}}" for x, y in sorted(self.verticals)) + "]"
        return f"{header}:cb{{fg=fg{{dim={width}x{height}:es=[{':'.join(entries)}]{joins}}}}}"


def _rung_comment(comment, path):
    _require(isinstance(comment, str), path + ".comment", "GX3_LD_COMMENT",
             "注释须为文本。", "请填写文本，或省略 comment。")
    _require(not _INVALID_COMMENT_CHAR.search(comment), path + ".comment", "GX3_LD_COMMENT",
             "行声明含无法导出到 XML 的字符。", "请删除非法控制字符或无效 Unicode 字符。")
    comment = comment.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    _require(statement_length(comment) <= MAX_COMMENT_UNITS, path + ".comment", "GX3_LD_COMMENT",
             "行声明超出长度限制。", f"请将注释缩短至 {MAX_COMMENT_UNITS} 个 UTF-16 码元以内（换行占两个）。")
    return comment


def _build_rung(rung, cpu, path):
    _fields(rung, {"conditions", "outputs", "comment"}, path)
    outputs = rung.get("outputs")
    _require(isinstance(outputs, list) and 1 <= len(outputs) <= MAX_ROWS, path + ".outputs", "GX3_LD_OUTPUTS",
             "每条梯级必须有输出。", f"请填写 1 到 {MAX_ROWS} 个输出。")
    comment = _rung_comment(rung.get("comment", ""), path)
    conditions = rung.get("conditions", [])
    grid = _Grid(cpu)
    # A bare output and an explicit wire from the left rail are rejected by
    # the native converter. SM400 provides the unconditional enable.
    if conditions == []:
        conditions = {"kind": "no", "device": "SM400"}
    width, height = grid.condition(conditions, 0, 0, path + ".conditions")
    cells = [_output(value, cpu, f"{path}.outputs[{index}]") for index, value in enumerate(outputs)]
    grid.join(width, 0, len(cells))
    for row, cell in enumerate(cells):
        grid.cells[width, row] = cell
    width += max(cell.width for cell in cells)
    height = max(height, len(cells))
    _dimensions(width, height, path)
    raw = grid.serialize(width, height)
    try:
        decoded = parse_ladder(raw, cpu)
        passed = decoded["analysis_state"].status == "checked" and verify_lddb_roundtrip(raw, decoded, cpu)
    except GX3FormatError:
        passed = False
    _require(passed, path, "GX3_LD_ROUNDTRIP", "生成的梯级未通过 LDDB 回读。",
             "请拆分该梯级或换用已支持的操作数形式。")
    return _Rung(raw, width, height, comment)


def _visible_diagnostics(diagnostics):
    visible = []
    used = 0
    for item in diagnostics[:12]:
        used += len(json.dumps(item, ensure_ascii=False).encode("utf-8", errors="replace"))
        if used > 2400:
            break
        visible.append(item)
    return visible


def build_ld_rungs(rungs, *, plc_model):
    """Return diagnostics and checked rungs. Any error prevents the whole write."""
    cpu = plc_model.strip().upper()[:100] if isinstance(plc_model, str) else ""
    forms = _LD_OUTPUT_FORMS.get(cpu, {})
    supported = dict(conditions=[*_CONTACTS, "series", "parallel", "compare"] if forms else [],
                     outputs=[op for op in forms if op != "RST_WORD"])
    diagnostics, summaries, built = [], [], []
    rung_count = len(rungs) if isinstance(rungs, list) else 0
    try:
        if not forms:
            suggestion = ("此 CPU 默认使用受保护工程，请在 GX Works3 中编辑。" if cpu in PROTECTED_DEFAULT_CPUS else
                          "请选择支持梯形图合成的 iQ-F 或 iQ-R 型号：" + "、".join(sorted(_LD_OUTPUT_FORMS)) + "。")
            raise _InvalidRung("plc_model", "GX3_LD_CPU_UNSUPPORTED", "此 CPU 未开放梯形图合成。", suggestion)
        _require(isinstance(rungs, list) and rung_count <= MAX_RUNGS, "rungs", "GX3_LD_RUNG_COUNT",
                 "梯级列表结构或数量无效。", f"请提交不超过 {MAX_RUNGS} 条梯级的数组。")
    except _InvalidRung as error:
        diagnostics.append(dict(error.diagnostic, rung_index=None))
    else:
        for index, rung in enumerate(rungs):
            try:
                result = _build_rung(rung, cpu, f"rungs[{index}]")
            except _InvalidRung as error:
                diagnostics.append(dict(error.diagnostic, rung_index=index))
                continue
            built.append(result)
            summary = dict(rung_index=index, width=result.width, height=result.height, output_count=len(rung["outputs"]))
            if "comment" in rung:
                summary["comment"] = result.comment.replace("\r\n", "\n")[:80]
            summaries.append(summary)

    # Keep MCP responses compact even for the maximum batch size.
    visible_diagnostics = _visible_diagnostics(diagnostics)
    report = dict(plc_model=cpu, status="failed" if diagnostics else "passed", error_count=len(diagnostics),
                  warning_count=0, rung_count=rung_count, diagnostics=visible_diagnostics,
                  rung_summaries=summaries[:12], supported_ops=supported,
                  truncated=len(diagnostics) != len(visible_diagnostics) or len(summaries) > 12)
    return report, built


def validate_gx3_ladder(rungs, *, plc_model):
    """Validate structured GX3 LD rungs without reading or writing a project."""
    from .ld_mld import review_ld_plan
    result = build_ld_rungs(rungs, plc_model=plc_model)[0]
    review_ld_plan(result, rungs)
    return result
