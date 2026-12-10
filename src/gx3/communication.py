# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""FX5U Ethernet parameter copies observed in GX Works3."""
from contextlib import closing
from ipaddress import IPv4Address
import sqlite3

from plc.communication import Communication, Ethernet, Location, explicit_ipv4

from .container import read_container, read_database
from .metadata import read_metadata
from .models import GX3FormatError
from .writer import _rewrite_zip

_W3PA = "145a829b6cf0d4d8.w3pa"
_PRM = "UNIT.PRM"
_UNIT = "UnitConfig.dat"
_CPU_ROW = "Identificationkey = 0 AND UnitType = 147 AND UnitNWType = 256 AND StartIO = 65535"
_IP_COLUMN = "ParameterUnit.IPAddressArray (CPU identification key 0)"
_COPIES = {
    _W3PA: ((0x64, "04000000", "ffffffff"),
            (0x6e71, "00000000", "00000000"),
            (0x6ef1, "00220000", "13000000")),
    _PRM: ((0x98a, "00010000", "00000000"),
           (0xad2, "00000000", "00000000"),
           (0xb52, "00220000", "13000000")),
}


def _database_ip(connection):
    rows = connection.execute(f"SELECT ObjectID, IPAddressArray FROM ParameterUnit WHERE {_CPU_ROW}").fetchall()
    if len(rows) != 1 or not isinstance(rows[0][1], bytes) or len(rows[0][1]) != 4:
        raise GX3FormatError("Expected one FX5U CPU IPv4 BLOB in UnitConfig.dat")
    return rows[0][0], rows[0][1]


def _inspect(container):
    cpu = read_metadata(container)["cpu"]
    if cpu != "FX5U":
        raise GX3FormatError(f"No verified GX3 communication layout for {cpu}")
    try:
        w3pa, prm, database = (container.members[name] for name in (_W3PA, _PRM, _UNIT))
    except KeyError as error:
        raise GX3FormatError(f"Missing FX5U Ethernet member {error}") from error
    if w3pa[:8] != bytes.fromhex("50000000d6170000") or prm[:8] != bytes.fromhex("0001580004000200"):
        raise GX3FormatError("Unrecognized FX5U Ethernet parameter headers")
    with read_database(database, _UNIT) as db:
        object_id, packed = _database_ip(db)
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


def read_communication(raw):
    return _inspect(read_container(raw))[0]


def _rewrite_database(data, object_id, old, new):
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(data)
            db.execute("PRAGMA trusted_schema=OFF")
            schema = db.execute("SELECT type FROM sqlite_schema WHERE name = 'ParameterUnit'").fetchone()
            if schema != ("table",) or db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'trigger'").fetchone():
                raise GX3FormatError("Unexpected UnitConfig.dat schema for an offline write")
            with db:
                changed = db.execute(
                    f"UPDATE ParameterUnit SET IPAddressArray = ? WHERE {_CPU_ROW} AND ObjectID = ? AND IPAddressArray = ?",
                    (new, object_id, old),
                ).rowcount
                if changed != 1 or _database_ip(db) != (object_id, new):
                    raise GX3FormatError("UnitConfig.dat CPU row rewrite failed")
            return db.serialize()
    except sqlite3.Error as error:
        raise GX3FormatError(f"UnitConfig.dat: {error}") from error


def rewrite_ethernet(raw, *, ip):
    """Publish the same IPv4 value to all seven existing copies in a ZIP GX3."""
    target = explicit_ipv4(ip)
    container = read_container(raw)
    if container.kind != "zip":
        raise GX3FormatError("FX5U Ethernet rewriting requires a ZIP project")
    config, object_id = _inspect(container)
    eth = config.ethernet
    if eth.state == "inconsistent":
        raise GX3FormatError("FX5U Ethernet IP copies are inconsistent: " + "; ".join(config.coverage))
    if eth.state != "configured":
        raise GX3FormatError(f"FX5U Ethernet requires consistent, explicit copies; state is {eth.state}")
    if eth.ip == str(target):
        return raw
    members = dict(container.members)
    for member, copies in _COPIES.items():
        data = bytearray(members[member])
        for offset, _, _ in copies:
            data[offset:offset + 4] = target.packed[::-1]
        members[member] = bytes(data)
    members[_UNIT] = _rewrite_database(members[_UNIT], object_id, IPv4Address(eth.ip).packed, target.packed)
    result = _rewrite_zip(raw, members)
    saved = read_container(result)
    verified, _ = _inspect(saved)
    if (saved.members != members or verified.ethernet.ip != str(target)
            or verified.ethernet.state != "configured"):
        raise GX3FormatError("FX5U Ethernet rewrite did not preserve unmodified members")
    return result
