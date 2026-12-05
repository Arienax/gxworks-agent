# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Decode sampled LD grid records with operand spans for lossless edits."""
import re
from dataclasses import dataclass

from .container import has_table, read_database
from .devices import DEVICE_PREFIXES, device_radix, format_ld_device
from .metadata import normalize_guid, pou_names
from .models import AnalysisState, GX3FormatError, project_coverage
from .stdb import parse_st

_DEVICE = re.compile(r"d\{s=#:a=(-?\d+):vt=nn\}")
_LITERAL = re.compile(r"c\{s=#:v=(-?\d+)(?::t=(#))?(?::si=s)?\}")
_BIT = re.compile(r"M\{b=(d\{[^{}]+\}):m=(c\{[^{}]+\})\}")
_DIMENSIONS = re.compile(r"(\d+)x(\d+)")
_POSITION = re.compile(r"(\d+),(\d+)")
_ARG_TYPES = {"Abl", "A16", "A32"}
_EDGES = {"p": "rising", "f": "falling"}
# GX Works3 1.128.0.1 compiled NC, edge, parallel and parallel-coil controls.
_TESTED_GRID_CPUS = frozenset({"FX5U", "R04CPU"})
_INLINE = re.compile(r"\.I\+ST([0-9a-fA-F]{32})")
_INLINE_CELL = re.compile(r"ist\{st=#:t=#:dim=(\d+)x(\d+)\}")
_APP_OPERANDS = {"MOV": ("read", "write"), "DMOV": ("read", "write"),
                 "OUT__16": ("write", "read"), "OUTH__16": ("write", "read"),
                 "OUTHS__16": ("write", "read"), "OUT__32": ("write", "read")}
_BIT_APP_WRITERS = {"FX5U": {"SET", "RST", "PLS", "PLF"}, "R04CPU": {"SET", "RST"}}
_COMPARISONS = ("=", "<>", ">", ">=", "<", "<=")


@dataclass(frozen=True)
class _OutputForm:
    symbol: str
    code: int
    types: tuple[str, ...]
    directions: tuple[str, ...]
    flag: str = "a"

    @property
    def width(self):
        return 1 if self.symbol == "c" else len(self.types) + 1


def _output_form(symbol, code, types, directions, flag="a"):
    return _OutputForm(symbol, code, tuple(types.split()), tuple(directions.split()), flag)


_COMMON_OUTPUTS = {
    "OUT": _output_form("c", 1, "Abl", "write"),
    "SET": _output_form("SET", 3, "Abl", "write"),
    "RST": _output_form("RST", 3, "Abl", "write"),
}
_FX5U_OUTPUTS = {
    **_COMMON_OUTPUTS,
    "PLS": _output_form("PLS", 3, "Abl", "write"),
    "PLF": _output_form("PLF", 3, "Abl", "write"),
    "ALT": _output_form("ALT", 3, "Abl", "read_write"),
    "RST_WORD": _output_form("RST__16", 7, "A16", "write"),
    "ZRST": _output_form("ZRST", 4, "Aea Aea", "write write"),
    "OUT_T": _output_form("OUT__16", 7, "Abl A16", "write read"),
    "OUT_C": _output_form("OUT__16", 7, "Abl A16", "write read"),
    "OUTH": _output_form("OUTH__16", 8, "Abl A16", "write read"),
    "MOV": _output_form("MOV", 3, "A16 A16", "read write"),
    "MOVP": _output_form("MOVP", 4, "A16 A16", "read write", "p"),
    "DMOV": _output_form("DMOV", 4, "A32 A32", "read write"),
    "BMOV": _output_form("BMOV", 4, "A16 A16 A16", "read write read"),
    "FMOV": _output_form("FMOV", 4, "A16 A16 A16", "read write read"),
    **{op: _output_form(op, len(op), "A16s", "read_write", "p" if op.endswith("P") else "a")
       for op in ("INC", "INCP", "DEC", "DECP")},
    **{op: _output_form(op, len(op), f"A16s A16s {dest}", "read read write")
       for op, dest in (("ADD", "A16s"), ("SUB", "A16s"), ("MUL", "A32s"), ("DIV", "A32s"),
                        ("+", "A16s"), ("-", "A16s"), ("*", "A32s"), ("/", "A32s"))},
}
_LD_OUTPUT_FORMS = {"FX5U": _FX5U_OUTPUTS, "R04CPU": {
    **_COMMON_OUTPUTS,
    **{op: _FX5U_OUTPUTS[op] for op in ("RST_WORD", "OUT_T", "OUT_C", "OUTH", "MOV", "MOVP", "DMOV", "BMOV", "FMOV",
                                       "INC", "INCP", "DEC", "DECP", "+", "-", "*", "/")},
    **{op: _FX5U_OUTPUTS[symbol] for op, symbol in zip(("ADD", "SUB", "MUL", "DIV"), ("+", "-", "*", "/"))},
    "PLS": _output_form("PLS", 3, "Abl", "write", "p"),
    "PLF": _output_form("PLF", 3, "Abl", "write", "f"),
}}
_LD_OUTPUT_DECODERS = {
    cpu: {(form.symbol, form.flag, form.types): form for form in forms.values()}
    for cpu, forms in _LD_OUTPUT_FORMS.items()
}
_INPLACE_ARITHMETIC = {op: _output_form(op, 1, "A16s A16s", "read read_write") for op in ("+", "-")}
for _decoder in _LD_OUTPUT_DECODERS.values():
    _decoder.update({(form.symbol, form.flag, form.types): form for form in _INPLACE_ARITHMETIC.values()})
for _op, _flag in (("PLS", "p"), ("PLF", "f")):
    _form = _output_form(_op, 3, "Abl", "write", _flag)
    _LD_OUTPUT_DECODERS["FX5U"][_form.symbol, _form.flag, _form.types] = _form


def _parts(text):
    """Yield complete grammar segments and their starting offsets."""
    start = 0
    closing = []
    for offset, char in enumerate(text):
        if char in "{[":
            closing.append("}" if char == "{" else "]")
        elif char in "}]":
            if not closing or closing.pop() != char:
                raise GX3FormatError("Unbalanced LD expression")
        elif char == ":" and not closing:
            yield text[start:offset], start
            start = offset + 1
    if closing:
        raise GX3FormatError("Unbalanced LD expression")
    if text:
        yield text[start:], start


def _record(text, tag, offset=0):
    prefix = tag + "{"
    if not text.startswith(prefix) or not text.endswith("}"):
        raise GX3FormatError(f"Unsupported LD {tag} record")
    fields = {}
    for part, start in _parts(text[len(prefix):-1]):
        key, sep, value = part.partition("=")
        if not sep or key in fields:
            raise GX3FormatError(f"Invalid or repeated LD {tag} field")
        fields[key] = value, offset + len(prefix) + start + len(key) + 1
    return fields


def _list(field):
    value, offset = field
    if not value.startswith("[") or not value.endswith("]"):
        raise GX3FormatError("Unsupported LD list")
    return [(item, offset + start + 1) for item, start in _parts(value[1:-1])]


def _pair(field, pattern, reason):
    match = pattern.fullmatch(field[0])
    if match is None:
        raise GX3FormatError(reason)
    try:
        return tuple(map(int, match.groups()))
    except ValueError as error:
        raise GX3FormatError(reason) from error


def _grid(raw, offset):
    container = _record(raw, "cb", offset)
    if "fg" not in container or container.keys() - {"fg", "pg"}:
        raise GX3FormatError("Unsupported LD grid envelope")
    grid, grid_offset = container["fg"]
    fields = _record(grid, "fg", grid_offset)
    if not {"dim", "es"} <= fields.keys() or fields.keys() - {"dim", "es", "vs"}:
        raise GX3FormatError("Unsupported LD grid fields")
    width, height = _pair(fields["dim"], _DIMENSIONS, "Unsupported LD grid dimensions")
    verticals = []
    seen = set()
    for item, start in _list(fields.get("vs", ("[]", 0))):
        record = _record(item, "v", start)
        if record.keys() != {"pos"}:
            raise GX3FormatError("Unsupported LD vertical record")
        pos = _pair(record["pos"], _POSITION, "Unsupported LD vertical position")
        if pos in seen or not (pos[0] <= width and pos[1] <= height):
            raise GX3FormatError("Invalid or repeated LD vertical position")
        seen.add(pos)
        verticals.append(pos)
    pointer = container["pg"][0] if "pg" in container else None
    if pointer is not None and _record(pointer, "pg").keys() != {"ps"}:
        raise GX3FormatError("Unsupported LD pointer grid")
    return width, height, _list(fields["es"]), verticals, pointer


def _instruction(text, offset):
    fields = _record(text, "ce", offset)
    if fields.keys() not in ({"op", "args"}, {"op"}):
        raise GX3FormatError("Unsupported LD instruction fields")
    operator, operator_offset = fields["op"]
    category = operator.partition("{")[0]
    if category not in {"ct", "cl"}:
        raise GX3FormatError("Unsupported LD instruction category")
    spec = _record(operator, category, operator_offset)
    if spec.keys() not in ({"op", "ct", "as"}, {"op", "ct"}) or spec["op"][0] != "#":
        raise GX3FormatError("Unsupported LD operator fields")
    operands = _list(fields.get("args", ("[]", 0)))
    types = []
    for text, start in _list(spec.get("as", ("[]", 0))):
        arg = _record(text, "as", start)
        if arg.keys() != {"vt"} or arg["vt"][0] not in _ARG_TYPES | {"A16s", "A32s", "Aea"}:
            raise GX3FormatError("LD instruction and operand type counts disagree")
        types.append(arg["vt"][0])
    if len(operands) != len(types):
        raise GX3FormatError("LD instruction and operand type counts disagree")
    return category, spec["ct"][0], operands, types


def _operand(raw, offset, take, cpu, access):
    token = take()
    bit, bit_span = None, None
    device = _DEVICE.fullmatch(raw)
    literal = _LITERAL.fullmatch(raw)
    viewed = _BIT.fullmatch(raw)
    if viewed:
        token_bit, constant = take(), _LITERAL.fullmatch(viewed[2])
        if token_bit != "Dots" or constant is None or constant[2] or not 0 <= int(constant[1]) <= 15:
            raise GX3FormatError("Unsupported LD word-bit selector")
        bit = int(constant[1])
        bit_start = offset + viewed.start(2)
        bit_span = (bit_start + constant.start(1), bit_start + constant.end(1))
        offset += viewed.start(1)
        device = _DEVICE.fullmatch(viewed[1])
    if literal and token in {"K_1", "K_2"}:
        value = int(literal[1])
        result = dict(kind="constant", symbol=token, value=value, access=access,
                      value_span=(offset + literal.start(1), offset + literal.end(1)), raw=raw)
        if literal[2]:
            if cpu not in _TESTED_GRID_CPUS:
                raise GX3FormatError("LD constant text field is unverified for this CPU")
            # The native XML uses this spelling even when v differs. Both
            # fields remain available without resolving an effective value.
            result.update(literal_text=take(), literal_uncertain=True)
        return result
    if device and token in DEVICE_PREFIXES and int(device[1]) >= 0:
        value = int(device[1])
        address = format_ld_device(cpu, token, value, bit)
        uncertain = (address is None or cpu != "FX5U" and value != 0 and token in {"X", "Y"}
                     and device_radix(cpu, token) == 8)
        return dict(kind="device", symbol=token, device=address, access=access,
                    raw_address=value, bit=bit, bit_span=bit_span, address_uncertain=uncertain,
                    value_span=(offset + device.start(1), offset + device.end(1)), raw=raw)
    raise GX3FormatError(f"Unsupported LD operand {token!r}")


def parse_ladder(raw, cpu):
    """Decode V1 grid source, in original cell and operand order."""
    if not isinstance(raw, str):
        raise GX3FormatError("LD block source is not SQLite text")
    prefix, sep, grid_text = raw.partition("cb{")
    if not sep or not prefix.startswith("V1:") or not prefix.endswith(":"):
        raise GX3FormatError("Unsupported LD block header")
    tokens = prefix[:-1].split(":")
    if len(tokens) < 2 or not tokens[1].isdecimal():
        raise GX3FormatError("Invalid LD symbol count")
    count = int(tokens[1])
    codes, symbols = tokens[2:2 + count], tokens[2 + count:]
    if len(codes) != count or len(symbols) != count or any(not key.isdecimal() for key in codes):
        raise GX3FormatError("LD symbol count and header disagree")
    symbol_index = 0

    def take():
        nonlocal symbol_index
        if symbol_index == len(symbols):
            raise GX3FormatError("LD cell has no corresponding symbol")
        symbol_index += 1
        return symbols[symbol_index - 1]

    width, height, entries, verticals, pointer = _grid(sep + grid_text, len(prefix))
    if not width or not height:
        raise GX3FormatError("Empty LD grid dimensions")
    cells, positions, reasons = [], set(), []
    for item, start in entries:
        cell = _record(item, "e", start)
        if cell.keys() != {"s", "pos"}:
            raise GX3FormatError("Unsupported LD cell record")
        text, text_offset = cell["s"]
        x, y = _pair(cell["pos"], _POSITION, "Unsupported LD cell position")
        if (x, y) in positions or not (x < width and y < height):
            raise GX3FormatError("Invalid or repeated LD cell position")
        positions.add((x, y))
        info = dict(pos=(x, y), raw=item, operands=[])
        if text == "-":
            info["kind"] = "wire"
        elif _INLINE_CELL.fullmatch(text):
            marker, reserved = _INLINE.fullmatch(take()), take()
            if not marker or reserved:
                raise GX3FormatError("Invalid inline ST symbol record")
            info.update(kind="inline_st", inline_id=normalize_guid(marker[1]))
        elif text.startswith("ce{"):
            category, flag, args, argtypes = _instruction(text, text_offset)
            op = take()
            info["arg_types"] = argtypes
            if category == "ct" and op in {"a", "b"} and len(args) == 1:
                polarity = "normally_open" if op == "a" and flag == "a" else None
                if cpu in _TESTED_GRID_CPUS:
                    if op == "b" and flag == "a":
                        polarity = "normally_closed"
                    elif op == "a" and flag in _EDGES:
                        polarity = "normally_open"
                        info["edge"] = _EDGES[flag]
                info.update(kind="contact", operator=op, polarity=polarity)
                if polarity is None:
                    reasons.append(f"LD contact polarity is unverified for {op!r}")
                access = ("read",)
            elif (category == "ct" and flag == "a" and cpu in _TESTED_GRID_CPUS and op in _COMPARISONS
                  and argtypes in (["A16s", "A16s"], ["A32s", "A32s"])):
                info.update(kind="contact", operator=op, polarity="normally_open", comparison=op, width=3)
                access = ("read", "read")
            elif category == "cl" and op == "c" and flag == "a":
                info.update(kind="coil", operator=op)
                access = ("write",)
            elif category == "cl" and (form := _LD_OUTPUT_DECODERS.get(cpu, {}).get((op, flag, tuple(argtypes)))):
                info.update(kind="instruction", operator=op, width=form.width)
                access = form.directions
            elif category == "cl" and flag == "a" and op in _APP_OPERANDS and set(argtypes) <= _ARG_TYPES:
                info.update(kind="instruction", operator=op)
                access = _APP_OPERANDS[op]
            elif category == "cl" and flag == "a" and argtypes == ["Abl"] and op in _BIT_APP_WRITERS.get(cpu, ()):
                info.update(kind="instruction", operator=op)
                access = ("write",)
            elif category == "cl" and flag == "a" and argtypes == ["Abl"] and op == "ALT" and cpu == "FX5U":
                info.update(kind="instruction", operator=op)
                access = ("read_write",)
            elif all(_DEVICE.fullmatch(arg) or ((literal := _LITERAL.fullmatch(arg)) and not literal[2])
                     for arg, _ in args):
                # These scalar forms consume one symbol each. Preserve the cell
                # and its position while withholding any unverified direction.
                for _ in args:
                    take()
                info.update(kind="opaque", operator=op)
                reasons.append(f"Unsupported LD operator {op!r}")
                cells.append(info)
                continue
            else:
                raise GX3FormatError(f"Unsupported LD operator {op!r}")
            if len(args) != len(access):
                raise GX3FormatError("LD operand count differs from decoded instruction")
            info["operands"] = [_operand(arg, index, take, cpu, direction)
                                for (arg, index), direction in zip(args, access)]
            if info["kind"] in {"contact", "coil"} and not info.get("comparison") and info["operands"][0]["kind"] != "device":
                raise GX3FormatError("An LD contact or coil requires a device operand")
            if any(operand.get("literal_uncertain") for operand in info["operands"]):
                reasons.append("LD constant text and numeric value require separate verification")
            if any(operand["kind"] == "device" and operand["device"] is None for operand in info["operands"]):
                if cpu == "FX5U" and any(operand.get("symbol") in {"X", "Y"} and operand.get("device") is None
                                         for operand in info["operands"]):
                    reasons.append("FX5 LD X/Y token contains an invalid octal digit")
                else:
                    reasons.append(f"LD device radix is unavailable for {cpu}")
            elif any(operand.get("address_uncertain") for operand in info["operands"]):
                reasons.append("FX5 LD X/Y numeric storage differs from comment storage in CSV-authored samples")
        else:
            raise GX3FormatError(f"Unsupported LD graphical cell {text[:40]!r}")
        cells.append(info)
    if symbol_index != len(symbols):
        raise GX3FormatError("LD grid left one or more source symbols unused")
    if (height != 1 or verticals) and (cpu not in _TESTED_GRID_CPUS or not verticals or any(
            y == 0 or y == height for _, y in verticals)):
        reasons.append("Multi-row LD wiring and branch joins are unverified")
    if pointer is not None:
        reasons.append("LD pointer grid semantics are unverified")
    return dict(cells=cells, dimensions=(width, height), verticals=verticals, pointer_grid=pointer,
                analysis_state=AnalysisState("partial", tuple(dict.fromkeys(reasons))) if reasons else AnalysisState())


def verify_lddb_roundtrip(raw, decoded, cpu):
    """Check every raw cell and operand, including exact edit spans and symbol order."""
    try:
        original = parse_ladder(raw, cpu)
    except GX3FormatError:
        return False
    return (not any(cell["kind"] == "opaque" for cell in original["cells"])
            and all(original[key] == decoded.get(key) for key in ("dimensions", "cells", "pointer_grid"))
            and original["verticals"] == decoded.get("verticals", [])
            and all(raw[start:end] == str(operand.get("raw_address", operand.get("value")))
                    for cell in original["cells"] for operand in cell["operands"]
                    for start, end in (operand["value_span"],)))


def _read_mil(container, keys):
    rows = {}
    for member in keys:
        with read_database(container.members[member], member) as db:
            rows[member] = [dict(row) for row in db.execute("SELECT id, data FROM MIL ORDER BY id")]
    return rows


def read_lddb(data, member, cpu, metadata, interfaces, container):
    blocks, inline, reasons = [], {}, []
    with read_database(data, member) as db:
        if has_table(db, "IstBlocks"):
            for key, pos, source in db.execute("SELECT id, pos, data FROM IstBlocks ORDER BY pos, id"):
                if not isinstance(source, str):
                    raise GX3FormatError(f"{member}: Inline ST block {key} source is not SQLite text")
                guid = normalize_guid(key)
                inline[guid] = dict(id=guid, row_id=key, pos=pos, source=source, **parse_st(source, interfaces))
        for row in db.execute("SELECT id, pos, blocktype, data, rowsize, translated, ConvTarget "
                              "FROM LadderBlocks ORDER BY pos, id"):
            block = dict(row)
            guid = normalize_guid(row["id"])
            stale = row["translated"] == 0 or row["ConvTarget"] == 1
            block.update(id=guid, row_id=row["id"], steps=metadata["steps"].get(guid, []),
                         compile_state="stale" if stale else "translated", cells=[])
            if row["blocktype"] == 5:
                state = AnalysisState()
                block["kind"] = "end"
            elif row["blocktype"] != 0:
                state = AnalysisState("unsupported", (f"Unsupported LD block type {row['blocktype']}",))
                block["kind"] = "unknown"
            else:
                block["kind"] = "rung"
                try:
                    block.update(parse_ladder(row["data"], cpu))
                    state = block["analysis_state"]
                except (GX3FormatError, TypeError) as error:
                    state = AnalysisState("partial", (str(error),))
            block["analysis_state"] = state
            blocks.append(block)

        for table in ("McMcrTable", "FoldBlockTable", "NopTemporaryTable"):
            if has_table(db, table) and db.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                reasons.append(f"LD control metadata {table} is not decoded")

    owners = {}
    for block in blocks:
        for cell in block["cells"]:
            if cell["kind"] != "inline_st":
                continue
            key = cell["inline_id"]
            owners.setdefault(key, []).append(block["id"])
            if key not in inline:
                reasons.append(f"Missing inline ST source {key}")
    for key, source in inline.items():
        source["rung_ids"] = owners.get(key, [])
        if not source["rung_ids"]:
            reasons.append(f"Unbound inline ST source {key}")

    mil_members = [key for key in container.with_suffix("_MilDB.db") if key == member.replace("_LDDB.db", "_MilDB.db")]
    if inline:
        mil_members += [key for key in container.with_suffix("_MilDB.db") if key not in mil_members
                        and key.replace("_MilDB.db", "_STDB.db") not in container.members]
    try:
        mil = _read_mil(container, mil_members)
    except GX3FormatError as error:
        mil = {}
        reasons.append(str(error))
    names = pou_names(metadata, [block["id"] for block in blocks])
    return dict(member=member, language="LD", name=names[0] if len(names) == 1 else member,
                blocks=blocks, inline_st=inline, mil=mil,
                analysis_state=project_coverage([AnalysisState("partial", tuple(reasons)),
                                                 *(block["analysis_state"] for block in blocks),
                                                 *(source["analysis_state"] for source in inline.values())]))
