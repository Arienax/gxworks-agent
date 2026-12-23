# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Audited IPv4 views in GX Works3 parameter members."""
from contextlib import closing
from ipaddress import IPv4Address
import re
import sqlite3
from struct import unpack_from

from plc.communication import Communication, Ethernet, Location, explicit_ipv4

from .container import read_container, read_database
from .metadata import read_metadata
from .models import GX3FormatError
from .writer import _rewrite_zip

_W3PA = "145a829b6cf0d4d8.w3pa"
_PRM = "UNIT.PRM"
_UNIT = "UnitConfig.dat"
_FX_CPU_ROW = "Identificationkey = 0 AND UnitType = 147 AND UnitNWType = 256 AND StartIO = 65535"
_R_CPU_ROW = "Identificationkey = 0 AND UnitType = 192 AND UnitNWType = 256 AND StartIO = 15872"
_R_CPU_IDS = {"R04CPU": 4097, "R08CPU": 4098}
_R_W3PA_NAME = re.compile(r"[0-9a-f]{16}\.w3pa", re.I)
_IP_COLUMN = "ParameterUnit.IPAddressArray (CPU identification key 0)"
_COPIES = {
    _W3PA: ((0x64, "04000000", "ffffffff"),
            (0x6e71, "00000000", "00000000"),
            (0x6ef1, "00220000", "13000000")),
    _PRM: ((0x98a, "00010000", "00000000"),
           (0xad2, "00000000", "00000000"),
           (0xb52, "00220000", "13000000")),
}


def _database_ip(connection, predicate):
    rows = connection.execute(f"SELECT ObjectID, IPAddressArray FROM ParameterUnit WHERE {predicate}").fetchall()
    if len(rows) != 1 or not isinstance(rows[0][1], bytes) or len(rows[0][1]) != 4:
        raise GX3FormatError("Expected one CPU IPv4 BLOB in UnitConfig.dat")
    return rows[0][0], rows[0][1]


def _inspect_fx5u(container):
    cpu = "FX5U"
    try:
        w3pa, prm, database = (container.members[name] for name in (_W3PA, _PRM, _UNIT))
    except KeyError as error:
        raise GX3FormatError(f"Missing FX5U Ethernet member {error}") from error
    if w3pa[:8] != bytes.fromhex("50000000d6170000") or prm[:8] != bytes.fromhex("0001580004000200"):
        raise GX3FormatError("Unrecognized FX5U Ethernet parameter headers")
    with read_database(database, _UNIT) as db:
        object_id, packed = _database_ip(db, _FX_CPU_ROW)
    ip = str(IPv4Address(packed))
    location = Location(_UNIT, field=_IP_COLUMN)
    sizes = len(w3pa), len(prm)
    if sizes == (28913, 2868) and w3pa[0x64:0x68] == bytes(4) and prm[0x98a:0x98e] == bytes(4):
        return Communication(cpu, Ethernet(ip, (location,), "default_unmaterialized"),
                             coverage=("Default IP exists in UnitConfig.dat; the six explicit copies are absent.",)), object_id
    if sizes != (29193, 3136):
        raise GX3FormatError("Unrecognized FX5U Ethernet parameter layout")
    locations, divergent = [], []
    for name, copies in _COPIES.items():
        data = container.members[name]
        for offset, before, after in copies:
            if data[offset - 4:offset] != bytes.fromhex(before) or data[offset + 4:offset + 8] != bytes.fromhex(after):
                raise GX3FormatError(f"Unrecognized FX5U IP field at {name}:0x{offset:x}")
            locations.append(Location(name, offset, "ipv4"))
            if data[offset:offset + 4] != packed[::-1]:
                actual = IPv4Address(data[offset:offset + 4][::-1])
                divergent.append(f"{name}:0x{offset:x} is {actual}; ParameterUnit CPU row is {ip}")
    return Communication(cpu, Ethernet(ip, (*locations, location),
                                       "inconsistent" if divergent else "configured"),
                         coverage=tuple(divergent)), object_id


def _r_ethernet_fields(container, cpu):
    candidates = []
    for name in container.with_suffix(".w3pa"):
        data = container.members[name]
        if not _R_W3PA_NAME.fullmatch(name) or not data.startswith(bytes.fromhex("50000000d6170000")):
            continue
        cursor, ethernet, extensions = 0, [], []
        while cursor + 8 <= len(data):
            length, tag = unpack_from("<II", data, cursor)
            if not 8 <= length <= len(data) - cursor:
                raise GX3FormatError(f"Invalid {cpu} W3PA record length")
            if tag == 0x17d7:
                if (length != 80 or data[cursor + 8:cursor + 20] != bytes.fromhex("010000000100000004000000")
                        or data[cursor + 24:cursor + 28] != b"\xff" * 4):
                    raise GX3FormatError(f"Unrecognized {cpu} IPv4 W3PA record")
                ethernet.append(cursor + 20)
            elif tag == 0x1a90:
                extensions.append((cursor, length))
            cursor += length
        if cursor != len(data):
            raise GX3FormatError(f"Truncated {cpu} W3PA record")
        if ethernet:
            extension_size = 96 if cpu == "R04CPU" else 564
            if len(extensions) != 1 or extensions[0][1] != extension_size:
                raise GX3FormatError(f"Unrecognized {cpu} W3PA Ethernet extension")
            candidates.extend((name, offset, extensions[0][0]) for offset in ethernet)
    if len(candidates) != 1 or not {_PRM, _UNIT} <= container.members.keys():
        raise GX3FormatError(f"No verified GX3 communication layout for {cpu}: missing or ambiguous Ethernet members")
    name, offset, extension = candidates[0]
    prm = container.members[_PRM]
    record_count = 8 if cpu == "R04CPU" else 9
    if (not prm.startswith(bytes.fromhex("800058000400020008000300"))
            or prm[0xb0:0xbe] != bytes((record_count,)) + bytes.fromhex("0000001200000012a000010000")):
        raise GX3FormatError(f"Unrecognized {cpu} UNIT.PRM Ethernet record")
    locations = [Location(name, offset, "ipv4"), Location(_PRM, 0xbe, "ipv4")]
    if cpu == "R08CPU":
        # These two records mirror the interface address in one populated extension block.
        w3pa = container.members[name]
        if (len(w3pa), len(prm), extension) != (12680, 1544, 0x2d00):
            raise GX3FormatError("Unrecognized R08CPU additional Ethernet view layout")
        locations.extend(Location(member, at, "ipv4") for member, at in (
            (name, 0x2d98), (name, 0x2e64), (_PRM, 0x2ae), (_PRM, 0x37a)))
    return locations


def _inspect_r(container, cpu):
    locations = _r_ethernet_fields(container, cpu)
    with read_database(container.members[_UNIT], _UNIT) as db:
        object_id, packed = _database_ip(db, _R_CPU_ROW)
        rows = db.execute("SELECT ObjectName, ObjectType FROM Object WHERE ObjectID = ?", (object_id,)).fetchall()
        if [tuple(row) for row in rows] != [(cpu, 4)]:
            raise GX3FormatError(f"UnitConfig.dat CPU row does not identify {cpu}")
    ip = str(IPv4Address(packed))
    divergent = []
    for loc in locations:
        observed = container.members[loc.member][loc.offset:loc.offset + 4]
        if len(observed) != 4:
            raise GX3FormatError(f"Truncated {cpu} IPv4 field")
        if observed != packed[::-1]:
            divergent.append(f"{loc.member}:0x{loc.offset:x} is {IPv4Address(observed[::-1])}; ParameterUnit CPU row is {ip}")
    if not any(packed):
        divergent.append("ParameterUnit CPU IPv4 is unconfigured")
    # The R04CPU layout has one IPv4 field in each binary view. A second
    # occurrence may be another parameter layout or an explicitly set peer.
    if cpu == "R04CPU" and not divergent:
        for loc in locations:
            if container.members[loc.member].count(packed[::-1]) != 1:
                divergent.append(f"{loc.member} contains additional occurrences of the configured IPv4")
    return Communication(cpu, Ethernet(ip, (*locations, Location(_UNIT, field=_IP_COLUMN)),
                                      "inconsistent" if divergent else "configured"),
                         coverage=tuple(divergent)), object_id


def _inspect(container):
    metadata = read_metadata(container)
    cpu = metadata["cpu"]
    if cpu == "FX5U":
        return _inspect_fx5u(container)
    if cpu in _R_CPU_IDS and metadata["unit_id"] == _R_CPU_IDS[cpu]:
        return _inspect_r(container, cpu)
    raise GX3FormatError(f"No verified GX3 communication layout for {cpu}")


def read_communication(raw):
    return _inspect(read_container(raw))[0]


def _rewrite_database(data, object_id, old, new, predicate):
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(data)
            db.execute("PRAGMA trusted_schema=OFF")
            schema = db.execute("SELECT type FROM sqlite_schema WHERE name = 'ParameterUnit'").fetchone()
            if schema != ("table",) or db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'trigger'").fetchone():
                raise GX3FormatError("Unexpected UnitConfig.dat schema for an offline write")
            with db:
                changed = db.execute(
                    f"UPDATE ParameterUnit SET IPAddressArray = ? WHERE {predicate} AND ObjectID = ? AND IPAddressArray = ?",
                    (new, object_id, old),
                ).rowcount
                if changed != 1 or _database_ip(db, predicate) != (object_id, new):
                    raise GX3FormatError("UnitConfig.dat CPU row rewrite failed")
            return db.serialize()
    except sqlite3.Error as error:
        raise GX3FormatError(f"UnitConfig.dat: {error}") from error


def rewrite_ethernet(raw, *, ip):
    """Update all recognized views of a consistent explicit IPv4 in a ZIP GX3."""
    target = explicit_ipv4(ip)
    container = read_container(raw)
    if container.kind != "zip":
        raise GX3FormatError("GX3 Ethernet rewriting requires a ZIP project")
    config, object_id = _inspect(container)
    eth = config.ethernet
    if config.cpu == "R08CPU":
        raise GX3FormatError("R08CPU IPv4 layout is available for read-only audit")
    if eth.state == "inconsistent":
        raise GX3FormatError(f"{config.cpu} Ethernet IP copies are inconsistent: " + "; ".join(config.coverage))
    if eth.state != "configured":
        raise GX3FormatError(f"{config.cpu} Ethernet requires consistent, explicit copies; state is {eth.state}")
    if eth.ip == str(target):
        return raw
    members = dict(container.members)
    for loc in eth.locations:
        if loc.offset is not None:
            data = bytearray(members[loc.member])
            data[loc.offset:loc.offset + 4] = target.packed[::-1]
            members[loc.member] = bytes(data)
    predicate = _FX_CPU_ROW if config.cpu == "FX5U" else _R_CPU_ROW
    members[_UNIT] = _rewrite_database(members[_UNIT], object_id, IPv4Address(eth.ip).packed, target.packed, predicate)
    result = _rewrite_zip(raw, members)
    saved = read_container(result)
    verified, _ = _inspect(saved)
    if (saved.members != members or verified.ethernet.ip != str(target)
            or verified.ethernet.state != "configured" or verified.ethernet.locations != eth.locations):
        raise GX3FormatError("FX5U Ethernet rewrite did not preserve unmodified members")
    return result
