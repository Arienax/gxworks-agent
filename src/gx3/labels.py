# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Relational label, structure, array and device allocation metadata."""
from collections import defaultdict
import re

from plc.identifiers import gx3_name
from plc.st_frontend import parse_initializer
from plc.validation import parse_device_reference

from .container import read_database
from .devices import canonical_device

_COLUMNS = {1: "class", 2: "name", 3: "type", 6: "initial", 7: "device", 15: "comment"}
_TYPES = {5121: "local", 5122: "global", 5123: "struct", 5125: "function", 5126: "function_block"}
_DATA_TYPES = {1: "BOOL", 2: "WORD", 3: "DWORD", 4: "INT", 5: "DINT", 6: "REAL", 8: "TIME"}

DECLARATION_PRIMITIVES = frozenset({"BOOL", "INT", "DINT", "WORD", "DWORD", "REAL", "TIME"})
# PLCopen represents standard FB instances as derived types, never as scalars.
ST_LIBRARY_FB_TYPES = {"ton": "TON"}
# Bare index names rejected on native ST declaration import (case insensitive).
ST_LOCAL_NAME_CONFLICTS = {"I": "iIndex", "K": "iOffset"}
_RESERVED = DECLARATION_PRIMITIVES | frozenset(
    ("ARRAY OF STRUCT END_STRUCT TYPE END_TYPE TRUE FALSE VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL END_VAR "
     "PROGRAM END_PROGRAM FUNCTION END_FUNCTION FUNCTION_BLOCK END_FUNCTION_BLOCK "
     "IF THEN ELSE ELSIF END_IF CASE END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT "
     "RETURN EXIT CONTINUE AND OR XOR NOT MOD").split()
)
# GX Works3 reserves these IEC functions even when the instruction registry does not resolve them.
_IEC_FUNCTIONS = frozenset({"MAX", "MIN"})

def validate_declaration_name(value, cpu):
    if not gx3_name(value):
        raise ValueError(f"Invalid GX Works3 identifier: {value!r}.")
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY

    token = value.upper()
    if token in _RESERVED:
        conflict = "reserved word"
    elif token in _IEC_FUNCTIONS:
        conflict = "built-in GX Works3 function"
    elif DEFAULT_INSTRUCTION_REGISTRY.resolve_catalog_form(token, cpu=cpu) is not None:
        # The catalog's CPU support covers instruction execution. GX Works3
        # can reserve a mnemonic even when the catalog has no contract for this CPU.
        conflict = "built-in Mitsubishi instruction"
    else:
        if parse_device_reference(value, cpu) is not None:
            raise ValueError(f"Invalid GX Works3 identifier: {value!r}.")
        return value
    suggestion = f"i{value[0].upper()}{value[1:]}"
    raise ValueError(f"GX Works3 identifier {value!r} conflicts with {conflict} {token}. "
                     f"Use a name with a type prefix, such as {suggestion!r}.")


def validate_initial_value(name, data_type, value):
    """The IEC initializer grammar accepts literals that native label import rejects."""
    dtype = data_type.upper()
    try:
        parse_initializer(value, dtype, gx3=True)
    except (ValueError, IndexError) as error:
        raise ValueError(f"Invalid {dtype} initial value for {name!r}: {value!r}.") from error
    token = value.upper().replace("_", "")
    message = f"{name} 的 {dtype} 初值 {value!r} 不匹配。"
    if dtype != "BOOL" and re.fullmatch(r"(?:BOOL#)?(?:TRUE|FALSE)", token):
        raise ValueError(message + "请使用与声明类型一致的数值。")
    if re.fullmatch(r"[+-]?\d+", token):
        number = int(token)
        if dtype == "BOOL" and number not in (0, 1):
            raise ValueError(message + "布尔量建议使用 TRUE 或 FALSE。")
        if dtype in {"INT", "DINT"}:
            limit = 32768 if dtype == "INT" else 2147483648
            if not -limit <= number < limit:
                raise ValueError(message + f"可用范围为 {-limit} 到 {limit - 1}。")


def scalar_label_rows(specs, group, cpu):
    """Prepare append-only INT, TIME and REAL labels for an existing native group."""
    local = group["scope"] == "local"
    storage, storage_code = ("VAR", 4) if local else ("VAR_GLOBAL", 1)
    seen = {row["name"].casefold() for row in group["rows"] if row["name"]}
    types = {name: code for code, name in _DATA_TYPES.items() if name in {"INT", "TIME", "REAL"}}
    result = []
    for spec in specs:
        if not isinstance(spec, dict) or spec.keys() - {"name", "data_type", "class", "initial", "device", "comment"}:
            return None
        dtype = spec.get("data_type")
        name = spec.get("name")
        if not isinstance(dtype, str) or dtype not in types or (spec.get("class") or storage) != storage:
            return None
        try:
            validate_declaration_name(name, cpu)
        except ValueError:
            return None
        if name.casefold() in seen:
            return None
        seen.add(name.casefold())
        device = spec.get("device")
        if device is not None:
            address = parse_device_reference(device, cpu) if isinstance(device, str) else None
            if local or dtype == "TIME" or not address or address["prefix"] != "D" or address["bit"] is not None:
                return None
            device = canonical_device(cpu, device)
        initial = spec.get("initial")
        if initial is not None:
            if type(initial) not in (int, float, str):
                return None
            initial = str(initial).strip()
            if not 0 < len(initial) <= 128 or ";" in initial:
                return None
            try:
                validate_initial_value(name, dtype, initial)
            except ValueError:
                return None
        comment = spec.get("comment")
        if comment is not None and (not isinstance(comment, str) or len(comment) > 1024 or "\0" in comment):
            return None
        columns = [(1, storage, storage_code), (2, name, 0), (3, "", types[dtype])]
        if initial:
            columns.append((6, initial, 0))
        if device:
            columns.extend(((7, device, 0), (29, "0", 0)))
        if comment:
            columns.append((15, comment, 0))
        result.append(dict(group=group["LabelID"], columns=columns, initial=initial or "", device=device or ""))
    return result


_SCALAR_LABEL_COLUMNS = {
    "rowtbl": "LabelID RowID RowNo VarType BitCount StateFlag CheckerState",
    "columndatatbl": "LabelID RowID ColumnID ColumnStrValue ColumnIntValue",
    "instancelayertbl": "InstanceID RootLabelID RootRowID LayerLevel ParentLabelID ParentRowID LabelID RowID ParentInstanceID",
    "deviceassigntbl": ("LabelID RowID RelatedLabelID RelatedRowID InstanceID MELSECDevice IECAddress InitialValue "
                        "Offset UseBit BaseRegister BaseRegisterNo BaseRegisterOffset BaseRegisterBitPosition AliasInstanceID ManualSet"),
}
SCALAR_LABEL_TABLES = set(_SCALAR_LABEL_COLUMNS)


def supports_scalar_label_writes(data):
    if data is None:
        return False
    with read_database(data, "LabelData.db") as db:
        return all([row["name"] for row in db.execute(f'PRAGMA table_info("{table}")')] == columns.split()
                   for table, columns in _SCALAR_LABEL_COLUMNS.items())


def append_scalar_label_rows(db, declarations):
    """Write the native scalar declaration and its root instance in one SQLite transaction."""
    instance = db.execute("SELECT MAX(InstanceID) FROM InstanceLayerTbl").fetchone()[0] or 0
    for item in declarations:
        group, device, initial = item["group"], item["device"], item["initial"]
        row_id, row_no = db.execute("SELECT MAX(RowID), MAX(RowNo) FROM RowTbl WHERE LabelID=?",
                                    (group,)).fetchone()
        row_id, row_no = (row_id or 0) + 1, (row_no or 0) + 1
        db.execute("INSERT INTO RowTbl VALUES (?,?,?,?,?,?,?)", (group, row_id, row_no, 1, "0", 0, 0))
        db.executemany("INSERT INTO ColumnDataTbl VALUES (?,?,?,?,?)",
                       [(group, row_id, *column) for column in item["columns"]])
        instance += 1
        db.execute("INSERT INTO InstanceLayerTbl VALUES (?,?,?,?,?,?,?,?,?)",
                   (instance, group, row_id, 1, group, row_id, group, row_id, -1))
        if device or initial:
            db.execute("INSERT INTO DeviceAssignTbl VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (group, row_id, group, row_id, instance, device, "", initial,
                        -1, 0, 0, 0, 0, 0, -1, int(bool(device))))


def declaration_type(element, bounds):
    """Render ordered inclusive array bounds the same way for XML, drafts and LabelData."""
    shape = ",".join(f"{low}..{high}" for low, high in bounds)
    return f"ARRAY[{shape}] OF {element}" if shape else element


def is_array_type(dtype):
    return re.match(r"ARRAY\s*\[", dtype.lstrip(), re.I) is not None


def label_type(row):
    """Keep storage bounds when comparing LD and ST declaration types."""
    dimensions = row.get("dimensions")
    if not dimensions or is_array_type(row["type"]):
        return row["type"]
    return declaration_type(row["type"], ((d["start"], d["start"] + d["count"] - 1) for d in dimensions))


def label_group_names(groups):
    names = defaultdict(set)
    for group in groups.values():
        for row in group["rows"]:
            if row["RowID"] == -1 and row["name"]:
                names[group["LabelID"]].add(row["name"])
            if row["type_code"] == 99 and row["type"]:
                for label in row["related_labels"]:
                    if groups.get(label, {}).get("scope") in {"struct", "function_block"}:
                        names[label].add(row["type"])
    return {key: next(iter(values)) for key, values in names.items() if len(values) == 1}


def global_label_declarations(labels):
    """Project scalar label names and types from global label groups."""
    return [dict(name=row["name"], data_type=row["type"])
            for group in labels.get("groups", {}).values() if group["scope"] == "global"
            for row in group["rows"] if row["RowID"] > 0 and row["name"] and row["type"]]


def read_labels(data, member):
    with read_database(data, member) as db:
        def rows(table):
            # These table names are part of the verified schema.
            return [dict(row) for row in db.execute(f'SELECT * FROM "{table}"')]

        columns = rows("ColumnDefineMst")
        mapping = rows("ColumnMappingMst")
        groups = {row["LabelID"]: dict(row, scope=_TYPES.get(row["LabelTypeID"], "unknown"), rows=[])
                  for row in rows("LabelTbl")}
        values = defaultdict(dict)
        for value in rows("ColumnDataTbl"):
            key = value["LabelID"], value["RowID"]
            values[key][value["ColumnID"]] = (value["ColumnStrValue"], value["ColumnIntValue"])

        dimensions = defaultdict(list)
        for dim in sorted(rows("ArrayInfoTbl"), key=lambda d: d["ArrayNo"]):
            dimensions[dim["LabelID"], dim["RowID"]].append(
                dict(index=dim["ArrayNo"], start=dim["StartNo"], count=dim["ArrayCount"]))
        relations = defaultdict(list)
        for relation in rows("RowRelationTbl"):
            relations[relation["LabelID"], relation["RowID"]].append(relation["RelatedLabelID"])
        allocations = rows("DeviceAssignTbl")
        instances = rows("InstanceLayerTbl")
        for row in sorted(rows("RowTbl"), key=lambda r: (r["LabelID"], r["RowNo"], r["RowID"])):
            key = row["LabelID"], row["RowID"]
            cells = values[key]
            fields = {field: cells.get(column, ("", None))[0] for column, field in _COLUMNS.items()}
            type_code = cells.get(3, ("", None))[1]
            if type_code == 9 and fields["type"].isdecimal():
                fields["type"] = f'STRING[{fields["type"]}]'
            elif not fields["type"] and type_code is not None:
                fields["type"] = _DATA_TYPES.get(type_code, f"unknown_type:{type_code}")
            groups[row["LabelID"]]["rows"].append(
                dict(row, **fields, type_code=type_code, dimensions=dimensions[key],
                     related_labels=relations[key], cells=cells))
        return dict(columns=columns, column_mapping=mapping, groups=groups,
                    allocations=allocations, instances=instances, structure_layers=rows("StructureLayerTbl"))
