# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""CPU identity, execution ordering and archived compiler metadata."""
from hashlib import sha256
import re
from uuid import UUID
from xml.etree import ElementTree as ET

from plc.identifiers import GX3_IDENTIFIER
from plc.target_identity import gx3_target_identity

from .container import has_table, read_database
from .models import AnalysisState, GX3FormatError

_CONFIGS = ("!!Config.xml", "Config.xml")
_PRM_PROGRAM = re.compile(rb"\x01\x00\x0e\x00(..)", re.S)
# The final byte of this record prefix varies by CPU family.
_PRM_POU_FILES = re.compile(rb"\xff\xff....\x02\x37\x00.", re.S)
# QPG counts bytes (including the UTF-16 terminator), CPU.PRM counts code units.
_QPG_NAMES = re.compile(rb"(?=([\x04-\xff]\x00|[\x00\x02]\x01))")


def _program_names(data, *, qpg):
    for match in (_QPG_NAMES if qpg else _PRM_PROGRAM).finditer(data):
        size = int.from_bytes(match[1], "little") * (1 if qpg else 2)
        start = match.end(1)
        end = start + size
        if size % 2 or not 4 <= size <= 258 or data[end - 2:end] != b"\0\0":
            continue
        try:
            name = data[start:end - 2].decode("utf-16le")
        except UnicodeDecodeError:
            continue
        # Arbitrary binary fields can look like single UTF-16 characters.
        # Native QPG POU names are followed by a zero-filled reserved area.
        if qpg and not name.isascii() and end != len(data) and data[end:end + 32] != bytes(32):
            continue
        if GX3_IDENTIFIER.fullmatch(name) or re.fullmatch(r"[0-9][A-Za-z0-9_]*", name):
            yield name


def normalize_guid(value):
    try:
        return str(UUID(str(value).removeprefix("_guid/").strip("{}")))
    except ValueError as error:
        raise GX3FormatError(f"Invalid GX3 block GUID {value!r}") from error


def _cpu_metadata(container):
    configs = []
    for name in _CONFIGS:
        if name not in container.members:
            continue
        root = ET.fromstring(container.members[name])
        config = root if root.tag == "Config" else root.find("Config")
        if config is None or not config.get("Unit") or not config.get("UnitId"):
            raise GX3FormatError(f"{name} lacks CPU identity")
        configs.append((name, dict(config.attrib)))
    if not configs:
        raise GX3FormatError("GX3 has no CPU configuration XML")
    primary, values = configs[0]
    unit, unit_id = values["Unit"], int(values["UnitId"])
    identity = gx3_target_identity(unit)
    if any((gx3_target_identity(other["Unit"]) or other["Unit"], int(other["UnitId"])) != (identity or unit, unit_id)
           for _, other in configs[1:]):
        raise GX3FormatError("GX3 configuration XML files disagree on CPU identity")
    series, cpu = identity or (None, unit)
    return dict(cpu=cpu, series=series, unit=unit, unit_id=unit_id, config_source=primary, config=values)


def _hardware(container):
    data = container.members.get("UnitConfig.dat")
    if data is None:
        return None
    with read_database(data, "UnitConfig.dat") as db:
        objects = [dict(row) for row in db.execute(
            "SELECT o.ObjectID, o.ObjectName, o.UnitSeries, u.SlotNumber, u.CPUNumber,"
            " o.ObjectType, u.IONumber, u.IOOccupation FROM Object o JOIN Unit u USING(ObjectID)"
            " ORDER BY o.ObjectID"
        )]
        for table, column in (("FXCPUUnit", "CPUType"), ("BaselessCPUUnit", "PackageType"),
                              ("CPUUnit", "PackageType")):
            if has_table(db, table):
                entries = dict(db.execute(f"SELECT ObjectID, {column} FROM {table}"))
                for obj in objects:
                    if obj["ObjectID"] in entries:
                        obj[column] = entries[obj["ObjectID"]]
        return objects


def _read_steps(container):
    steps = {}
    for name in container.with_suffix("_StepInfo.db"):
        pou_id = name.removesuffix("_StepInfo.db")
        with read_database(container.members[name], name) as db:
            number = 0
            for row in db.execute("SELECT BlockID, StepSize, BodyID FROM T_Block ORDER BY Pos"):
                guid = normalize_guid(row["BlockID"])
                step = dict(pou_id=pou_id, body_id=f'{row["BodyID"] & ((1 << 64) - 1):016x}',
                            step=number, size=row["StepSize"])
                steps.setdefault(guid, []).append(step)
                number += row["StepSize"]
    return steps


def _compiled_members(container):
    paths, links = {}, {}
    for name, data in container.members.items():
        parts = name.split("/")
        if len(parts) != 3 or parts[0] != "ConvertData" or not parts[1].isdigit() or not parts[2]:
            continue
        owner = paths.setdefault(parts[1], {"members": [], "pou_links": [], "name_candidates": []})
        owner["members"].append(name)
        if parts[2] == "PouLinkOrder.info":
            ids = data.decode("ascii").split()
            if any(not key.isdecimal() for key in ids):
                raise GX3FormatError(f"Invalid POU link order in {name}")
            owner["pou_links"] = ids
            for key in ids:
                links.setdefault(key, []).append(parts[1])
        elif parts[2] == "Program.qpg":
            owner["name_candidates"] = list(dict.fromkeys(_program_names(data, qpg=True)))
    return paths, links


def pou_parameter_entries(parameters: bytes) -> tuple[tuple[int, str], ...]:
    """Read the file type codes and names from the CPU.PRM 0x3702 record."""
    record = _PRM_POU_FILES.search(parameters)
    if record is None:
        return ()
    offset = record.end()
    count = int.from_bytes(parameters[offset:offset + 2], "little")
    offset += 2
    if offset > len(parameters) or count > (len(parameters) - offset) // 8:
        raise GX3FormatError("Invalid CPU.PRM POU file count")
    entries = []
    for _ in range(count):
        file_type = int.from_bytes(parameters[offset:offset + 2], "little")
        length = int.from_bytes(parameters[offset + 2:offset + 4], "little")
        start = offset + 4
        offset = start + length * 2
        if not 2 <= length <= 257 or offset > len(parameters) or parameters[offset - 2:offset] != b"\0\0":
            raise GX3FormatError("Invalid CPU.PRM POU file entry")
        try:
            name = parameters[start:offset - 2].decode("utf-16-le")
        except UnicodeDecodeError as error:
            raise GX3FormatError("Invalid CPU.PRM POU file name") from error
        if "\0" in name:
            raise GX3FormatError("Invalid CPU.PRM POU file name")
        entries.append((file_type, name))
    return tuple(entries)


def pou_parameter_files(parameters: bytes) -> tuple[str, ...]:
    """Read the FB/FUN file names from the CPU.PRM 0x3702 record."""
    return tuple(name for _, name in pou_parameter_entries(parameters))


def read_metadata(container):
    try:
        result = _cpu_metadata(container)
    except (ET.ParseError, ValueError) as error:
        raise GX3FormatError(f"Unreadable GX3 CPU configuration: {error}") from error
    issues = {}
    if result["series"] is None:
        issues["cpu"] = AnalysisState("unsupported", ("CPU identity is outside the registered targets",))
    parameters = {name: sha256(data).hexdigest() for name, data in container.members.items()
                  if "/" not in name and name.upper().endswith((".PRM", ".W3PA"))}
    if parameters:
        issues["parameters"] = AnalysisState("partial", ("Parameter payloads are inventoried; parameter semantics are opaque",))

    readers = {"hardware": _hardware, "steps": _read_steps, "convert_data": _compiled_members}
    values = {"hardware": None, "steps": {}, "convert_data": ({}, {})}
    for section, reader in readers.items():
        try:
            values[section] = reader(container)
        except (TypeError, ValueError) as error:
            issues[section] = AnalysisState("unreadable", (str(error),))
    programs = list(dict.fromkeys(_program_names(container.members.get("CPU.PRM", b""), qpg=False)))
    convert_data, links = values["convert_data"]
    return dict(result, programs=programs, hardware=values["hardware"], parameters=parameters,
                steps=values["steps"], convert_data=convert_data, pou_links=links, section_states=issues)


def pou_names(metadata, guids):
    candidates = {name for guid in guids for step in metadata["steps"].get(guid, ())
                  for owner in metadata["pou_links"].get(step["pou_id"], ())
                  for name in metadata["convert_data"][owner]["name_candidates"]}
    return sorted(candidates)
