# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX Works2 communication fields verified against native Param.wpa saves."""
from ipaddress import IPv4Address
from struct import pack_into, unpack_from

from plc.communication import (Allocation, Communication, Ethernet, Listener, Location, Refresh, Serial,
                               Station, explicit_ipv4)

from .container_writer import replace_stream_within_allocation
from .integrity import read_project_hdb, rebuild_project_integrity
from .models import GXWFormatError
from .offline_project import read_offline_project
from .token_q_encoder import q_storage_context

_PARAMETER = "Param.wpa"
# MELSEC device codes stored by the Ver.1 auto-refresh record.
_DEVICES = {0x90: "M", 0xa8: "D"}
_REFRESH = (("RX", 6, 32, "bus_to_plc"), ("RY", 12, 32, "plc_to_bus"),
            ("RWr", 30, 4, "bus_to_plc"), ("RWw", 36, 4, "plc_to_bus"))


def _records(data):
    records = {}
    offset = 0
    if not data.endswith(b"\xff\xff"):
        raise GXWFormatError("Missing Param.wpa terminator")
    data = data[:-2]
    while offset < len(data):
        if offset + 4 > len(data):
            raise GXWFormatError("Truncated Param.wpa record header")
        length, tag = unpack_from("<HH", data, offset)
        if length < 4 or offset + length > len(data):
            raise GXWFormatError(f"Invalid Param.wpa record at 0x{offset:x}")
        records.setdefault(tag, []).append((offset, data[offset:offset + length]))
        offset += length
    return records


def _one(records, tag, length):
    rows = records.get(tag, ())
    if len(rows) != 1 or len(rows[0][1]) != length:
        raise GXWFormatError(f"Unrecognized Param.wpa record 0x{tag:04x}")
    return rows[0]


def _ethernet(records, location):
    offset, record = _one(records, 0x1016, 190)
    if record[0x24:0x28] != bytes.fromhex("02 90 10 00"):
        raise GXWFormatError("Unrecognized Q03UDV Open Setting table")
    ip = IPv4Address(record[4:8][::-1])
    eth = Ethernet(str(ip) if int(ip) else None, (location(offset + 4, "ipv4"),),
                   "configured" if int(ip) else "unset")
    listeners, coverage = [], []
    for row in range(16):
        start = 0x28 + 6 * row
        transport, mode, port = unpack_from("<HHH", record, start)
        if mode == 1 and port == 0 and transport in (0, 1):
            continue
        if mode == 2 and port and transport == 0:
            listeners.append(Listener("MC", port, row + 1, location(offset + start + 4, "tcp_port")))
        else:
            coverage.append(f"Open Setting row {row + 1}: unrecognized transport or service at 0x{offset + start:x}")
    return eth, tuple(listeners), coverage


def _cc_link(records, location):
    if not any(tag in records for tag in (0xc000, 0xc101, 0xc102)):
        return (), (), ()
    _, count = _one(records, 0xc000, 14)
    offset, module = _one(records, 0xc102, 466)
    refresh_offset, refresh = _one(records, 0xc101, 54)
    # Ver.1 Remote Net, exactly one occupied remote-device station; verify
    # the remainder of the station list uses the native unused descriptor.
    first = 0x6c
    if (count[4:] != b"\x01" + bytes(9) or module[0x20:0x28] != b"CCPS\x01\x00\x08\x00"
            or module[first:first + 2] != b"\x01\x11"
            or module[first + 2:first + 128] != bytes(v for n in range(2, 65) for v in (n, 1))
            or refresh[4:6] != b"\x33\x00"):
        return (), (), ("CC-Link: unrecognized station inventory, mode or refresh layout",)
    start_io, = unpack_from("<H", module, 4)
    network = f"CC-Link@{start_io:04X}"
    stations = (Station(network, 0, "master", location(offset + 4, "start_io")),
                Station(network, 1, "remote_device", location(offset + first, "station_descriptor")))
    maps, coverage = [], []
    for channel, start, points, direction in _REFRESH:
        code, address = unpack_from("<HI", refresh, start)
        if code not in _DEVICES:
            coverage.append(f"{channel}: unrecognized device code 0x{code:x} at 0x{refresh_offset + start:x}")
            continue
        maps.append(Refresh(network, channel, _DEVICES[code], address, points, direction,
                            location(refresh_offset + start + 2, f"{channel}_head")))
    return stations, tuple(maps), tuple(coverage)


def _serial(records, location):
    offset, record = _one(records, 0xffeb, 18)
    origin = location(offset + 4, "CH1")
    if record[4:] == bytes(14):
        return (Serial(1, False, None, None, None, None, None, None, origin),), ()
    if record[4:] == bytes.fromhex("0000010007000000000000000001"):
        return (Serial(1, True, "nonprocedural", 4800, 7, "odd", 1, "RS-232C Regular", origin),), ()
    return (), (f"FX3U CH1: unrecognized configuration at 0x{offset + 4:x}",)


def _parameter(project):
    if _PARAMETER not in project.streams:
        raise GXWFormatError("Missing Param.wpa stream")
    physical = project.mapping[_PARAMETER]

    def location(offset, field):
        return Location(_PARAMETER, offset, field, f"_hdb/{physical}")

    return physical, project.streams[_PARAMETER], location


def read_communication(raw):
    """Read verified communication parameters after checking project protection."""
    return project_communication(read_offline_project(raw))


def project_communication(project):
    _, data, location = _parameter(project)
    cpu = project.context["cpu"]
    records = _records(data)
    if cpu == "Q03UDV":
        ethernet, listeners, notes = _ethernet(records, location)
        stations, maps, bus_notes = _cc_link(records, location)
        allocations = ()
        allocation_rows = records.get(0x2000, ())
        if len(allocation_rows) == 1:
            offset, record = allocation_rows[0]
            try:
                storage = q_storage_context(record, cpu=cpu)
                allocations = tuple(Allocation(_DEVICES[code], points, location(offset, "device_allocation"))
                                    for code, points in storage.device_limits if code in _DEVICES)
            except GXWFormatError as error:
                notes.append(f"Device allocation: {error}")
        return Communication(cpu, ethernet, listeners, stations, maps, coverage=(*notes, *bus_notes),
                             allocations=allocations)
    if cpu in {"FX3U", "FX3UC", "FX3U/FX3UC"}:
        bits, notes = _serial(records, location)
        return Communication(cpu, serial=bits, coverage=notes)
    raise GXWFormatError(f"No verified GXW communication layout for {cpu}")


def rewrite_ethernet(raw, *, ip=None, tcp_port=None, slot=None):
    """Replace existing Q03UDV IP and/or MC TCP port without changing allocations."""
    project = read_offline_project(raw)
    cpu = project.context["cpu"]
    if cpu != "Q03UDV":
        raise GXWFormatError(f"GXW Ethernet rewriting requires the Q03UDV layout; found {cpu}")
    physical, original, location = _parameter(project)
    ethernet, listeners, _ = _ethernet(_records(original), location)
    if not listeners:
        raise GXWFormatError("Q03UDV project has no configured MC TCP Open Setting slot")
    if slot is not None and tcp_port is None:
        raise ValueError("An Open Setting slot requires tcp_port")
    replacement = bytearray(original)
    if ip is not None:
        start = ethernet.locations[0].offset
        replacement[start:start + 4] = explicit_ipv4(ip).packed[::-1]
    if tcp_port is not None:
        if type(tcp_port) is not int or not 1 <= tcp_port <= 65535:
            raise ValueError("MC TCP port must be in 1..65535")
        if slot is not None and (type(slot) is not int or not 1 <= slot <= 16):
            raise ValueError("Open Setting slot must be in 1..16")
        matches = [row for row in listeners if slot is None or slot == row.slot]
        if not matches:
            raise ValueError(f"Slot {slot} is not a configured MC TCP Open Setting slot")
        if len(matches) != 1:
            raise ValueError("Select one existing MC TCP Open Setting slot")
        selected = matches[0]
        if any(row.slot != selected.slot and row.port == tcp_port for row in listeners):
            raise ValueError("MC TCP port is already used by another Open Setting")
        pack_into("<H", replacement, selected.location.offset, tcp_port)
    if ip is None and tcp_port is None:
        raise ValueError("Supply an IP address or MC TCP port")
    if replacement == original:
        return raw
    envelope = read_project_hdb(project.outer)
    hdb = replace_stream_within_allocation(envelope.data, physical, replacement)
    expected = rebuild_project_integrity(envelope, project.outer, hdb)
    result = raw
    for member in ("_hdb", "Project.gd2"):
        if member in expected and expected[member] != project.outer.get(member):
            result = replace_stream_within_allocation(result, member, expected[member])
    after = read_offline_project(result)
    saved = read_project_hdb(after.outer)
    if (after.outer != expected or saved.payloads != {**envelope.payloads, physical: bytes(replacement)}
            or saved.opaque_suffix != envelope.opaque_suffix):
        raise GXWFormatError("GXW Ethernet rewrite did not preserve other stream payloads")
    return result
