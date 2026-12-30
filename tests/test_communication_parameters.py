# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Communication layouts, exact offline writes and cross-project audit evidence."""
from dataclasses import replace
from pathlib import Path
import os
import struct

import pytest

from application.communication_sources import gx3_references, gxw_references
from gx3 import communication as fx5
from gx3.container import read_container
from gx3.models import AnalysisState, GX3FormatError
from gx3.writer import _rewrite_zip
from gxw import communication as qfx
from gxw.integrity import read_project_hdb
from gxw.offline_project import read_offline_project
from gxw.project_writer import write_project_replacements
from gxw.source_header import source_payload_offset
from plc.communication import (Communication, Ethernet, Listener, Location, Reference,
                               Refresh, Station, audit_network, audit_project)


@pytest.fixture
def sample():
    directory = os.environ.get("GXWORKS_COMMUNICATION_SAMPLE_DIR")
    if not directory:
        pytest.skip("Set GXWORKS_COMMUNICATION_SAMPLE_DIR to the unprotected native sample directory")

    def read(name):
        return (Path(directory) / name).read_bytes()

    return read


def test_refresh_audit_separates_general_devices_and_declared_bus_gaps():
    rx = Refresh("bus", "RX", "M", 1024, 32, "bus_to_plc", Location("Param.wpa", 698))
    ry = replace(rx, channel="RY", start=1040, direction="plc_to_bus", location=Location("Param.wpa", 704))
    scope = replace(rx, count=64, direction="reserved", location=Location("bus_windows"))
    refs = (
        Reference("M1024", "write", Location("program.pou", 110), "LD"),
        Reference("M1056", "read", Location("body.pou", field="line 1, column 8"), "ST"),
        Reference("M1152", "write", Location("graph.pou", 184), "FBD"),
    )
    max_d = 2 ** 28
    outside = Refresh("bus", "RWr", "D", max_d, 4, "bus_to_plc", Location("Param.wpa", 722))
    rows = audit_project(Communication("Q03UDV", refresh=(rx, ry, outside)), refs, bus_windows=(scope,))
    assert [(r.code, r.address) for r in rows] == [
        ("refresh_overlap", "M1040–M1055"), ("refresh_out_of_range", f"D{max_d}–D{max_d + 3}"),
        ("write_to_refresh_input", "M1024"), ("unmapped_bus_address", "M1056"),
    ]
    assert rows[0].locations == (rx.location, ry.location)
    assert rows[2].locations == (refs[0].location, rx.location)


def test_network_conflicts_depend_on_ip_transport_and_shared_bus():
    origin = Location("Param.wpa", 236)
    common = Communication("Q03UDV", Ethernet("192.0.2.17", (origin,)),
                           (Listener("MC", 50071, 2, Location("Param.wpa", 282)),),
                           (Station("local", 3, "local", Location("Param.wpa", 852), occupied=2),))
    other = replace(common, stations=(replace(common.stations[0], number=4),))
    configs = {"B": other, "A": common}
    domains = {("A", "local"): "floor", ("B", "local"): "floor"}
    rows = audit_network(configs, station_domains=domains)
    assert [(r.code, r.address, r.projects) for r in rows] == [
        ("duplicate_ip", "192.0.2.17", ("A", "B")),
        ("duplicate_port", "192.0.2.17:50071/TCP", ("A", "B")),
        ("duplicate_station", "floor/4", ("A", "B")),
    ]
    assert not audit_network(configs, ethernet_domains={"A": "left", "B": "right"})
    unique = replace(other, ethernet=Ethernet("192.0.2.18", (origin,)))
    assert not audit_network({"A": common, "B": unique})


def test_native_gxw_parameter_decode(sample):
    q = qfx.read_communication(sample("G2-1.gxw"))
    assert q.ethernet.ip == "192.168.3.47"
    assert q.ethernet.locations[0].offset == 0xec
    row, = q.listeners
    assert (row.slot, row.protocol, row.transport, row.port, row.location.offset) == (2, "MC", "TCP", 50071, 0x11a)
    assert not q.coverage
    ccl = qfx.read_communication(sample("G2-2.gxw"))
    assert [(item.role, item.number, item.occupied) for item in ccl.stations] == [
        ("master", 0, 1), ("remote_device", 1, 1)]
    assert [(r.channel, r.device, r.start, r.count, r.location.offset, r.direction) for r in ccl.refresh] == [
        ("RX", "M", 1024, 32, 0x2ba, "bus_to_plc"), ("RY", "M", 1152, 32, 0x2c0, "plc_to_bus"),
        ("RWr", "D", 1000, 4, 0x2d2, "bus_to_plc"), ("RWw", "D", 1100, 4, 0x2d8, "plc_to_bus"),
    ]
    assert not audit_project(ccl)
    serial, = qfx.read_communication(sample("G2-4.gxw")).serial
    assert (serial.channel, serial.enabled, serial.baud, serial.parity, serial.protocol,
            serial.interface, serial.data_bits, serial.stop_bits) == (
                1, True, 4800, "odd", "nonprocedural", "RS-232C Regular", 7, 1)
    assert not qfx.read_communication(sample("G2-4-default.gxw")).serial[0].enabled


def edited_gxw_bus_sample(original):
    project = read_offline_project(original)
    source, = project.sources()
    name = source["source_name"]
    old = project.streams[name]
    start = source_payload_offset(old)
    body = "M1025 := M1024;\nM1026 := M1058;\n".encode("utf-16le")
    replacement = (old[:start] + b"\xc1" + struct.pack("<4I", len(body) + 18, len(body) + 18, 0,
                                                       len(body) // 2 + 1) + body + bytes(30))
    data = project.streams["Param.wpa"]
    params = bytearray(data)
    struct.pack_into("<I", params, 0x2c0, 1040)
    modified = write_project_replacements(original, {
        "Param.wpa": (project.mapping["Param.wpa"], data, bytes(params)),
        name: (project.mapping[name], old, replacement),
    }).data
    return modified, name, project.mapping


def test_gxw_real_parameter_and_source_mutations_are_detected(sample):
    modified, name, mapping = edited_gxw_bus_sample(sample("G2-2.gxw"))
    config = qfx.read_communication(modified)
    rx, _, _, _ = config.refresh
    refs, notes = gxw_references(read_offline_project(modified))
    assert not notes
    bus_window = replace(rx, count=64, location=Location("bus_windows"))
    rows = audit_project(config, refs, bus_windows=(bus_window,))
    assert {(r.code, r.address) for r in rows} == {
        ("refresh_overlap", "M1040–M1055"), ("write_to_refresh_input", "M1025"),
        ("write_to_refresh_input", "M1026"), ("unmapped_bus_address", "M1058"),
    }
    row = next(r for r in rows if r.address == "M1025")
    assert row.locations == (Location(name, field="line 1, column 1", stream=f"_hdb/{mapping[name]}"),
                             Location("Param.wpa", 0x2ba, "RX_head", f"_hdb/{mapping['Param.wpa']}"))


def test_gx3_fbd_direction_reuses_source_node_identity():
    member = "Program_FBDDB.db"
    output = dict(local_id="9", kind="outVariable", symbol="M1024")
    input_ = dict(local_id="8", kind="inVariable", symbol="M1025")
    source = dict(member=member, name="Program", language="FBD", analysis_state=AnalysisState(),
                  worksheets=[dict(id="chart", nodes=[output, input_])])
    refs, notes = gx3_references(dict(cpu="FX5U", sources=[source], comments=[], memory=[], labels={},
                                      analysis_state=AnalysisState()))
    assert not notes
    assert [(r.address, r.access) for r in refs] == [("M1024", "write"), ("M1025", "read")]
    assert refs[0].location == Location(member, field="block chart, localId 9")
    config = Communication("FX5U", refresh=(
        Refresh("cell", "RX", "M", 1024, 2, "bus_to_plc", Location("parameters", 2)),))
    hit, = audit_project(config, refs)
    assert (hit.code, hit.address) == ("write_to_refresh_input", "M1024")


def test_gxw_rewrite_changes_expected_payload_only(sample):
    raw = sample("G2-1.gxw")
    first = read_offline_project(raw)
    result = qfx.rewrite_ethernet(raw, ip="192.0.2.61", tcp_port=50171, slot=2)
    second = read_offline_project(result)
    assert first.mapping == second.mapping
    nested = read_project_hdb(first.outer).payloads
    expected = bytearray(nested[first.mapping["Param.wpa"]])
    expected[0xec:0xf0] = bytes((61, 2, 0, 192))
    struct.pack_into("<H", expected, 0x11a, 50171)
    assert read_project_hdb(second.outer).payloads == {**nested, first.mapping["Param.wpa"]: bytes(expected)}
    assert first.outer.keys() == second.outer.keys()
    assert all(first.outer[n] == second.outer[n] for n in first.outer if n != "_hdb")
    saved = qfx.read_communication(result)
    assert (saved.ethernet.ip, saved.listeners[0].port) == ("192.0.2.61", 50171)
    assert qfx.rewrite_ethernet(result, ip=saved.ethernet.ip, tcp_port=50171) == result
    with pytest.raises(ValueError, match="Slot 1 is not a configured MC TCP"):
        qfx.rewrite_ethernet(raw, tcp_port=50171, slot=1)


def test_gx3_seven_copy_read_write_and_mismatch(sample):
    blank = fx5.read_communication(sample("G3-0.gx3"))
    assert (blank.ethernet.state, blank.ethernet.ip) == ("default_unmaterialized", "192.168.3.250")
    with pytest.raises(GX3FormatError, match="consistent, explicit"):
        fx5.rewrite_ethernet(sample("G3-0.gx3"), ip="192.0.2.62")
    raw = sample("G3-1-ip.gx3")
    ip = fx5.read_communication(raw).ethernet
    assert (ip.state, ip.ip, len(ip.locations)) == ("configured", "192.0.2.47", 7)
    before = read_container(raw).members
    result = fx5.rewrite_ethernet(raw, ip="192.0.2.62")
    after = read_container(result).members
    assert before.keys() == after.keys()
    assert {name for name in before if before[name] != after[name]} == {x.member for x in ip.locations}
    assert after["_Project.txc"] == before["_Project.txc"]
    saved = fx5.read_communication(result).ethernet
    assert (saved.state, saved.ip, saved.locations) == ("configured", "192.0.2.62", ip.locations)
    altered = dict(before)
    loc = ip.locations[1]
    member = bytearray(altered[loc.member])
    member[loc.offset] = 61
    altered[loc.member] = bytes(member)
    divergent = _rewrite_zip(raw, altered)
    config = fx5.read_communication(divergent)
    assert config.ethernet.state == "inconsistent"
    assert config.coverage == (f"{loc.member}:0x6e71 is 192.0.2.61; ParameterUnit CPU row is 192.0.2.47",)
    with pytest.raises(GX3FormatError, match="inconsistent"):
        fx5.rewrite_ethernet(divergent, ip="192.0.2.62")



def test_q_ladder_instruction_uses_exact_cfb_source_offsets():
    from gxw.offline_project import edit_ladder_project, read_ordered_program
    from gxw.project_templates import blank_ladder_baseline, ladder_generation_support

    if ladder_generation_support("Q03UDV")["status"] != "available":
        pytest.skip("Captured unprotected Q03UDV Ladder template is unavailable")
    raw = blank_ladder_baseline("Q03UDV")
    project = read_offline_project(raw)
    selected = read_ordered_program(project)
    name = selected["selected"]["source_name"]
    end = selected["source_records"][-1]
    result = edit_ladder_project(raw, name, [
        dict(operation="insert_before", record_index=end["record_index"], expected=dict(op="END", args=[]),
             instructions=[dict(op="LD", args=["M1025"]), dict(op="OUT", args=["M1024"])])
    ], save_policy="draft")
    after = read_offline_project(result.data)
    refs, notes = gxw_references(after)
    assert not notes
    assert [(r.address, r.access) for r in refs] == [("M1025", "read"), ("M1024", "write")]
    out = next(r for r in read_ordered_program(after)["source_records"] if r.get("op") == "OUT")
    assert refs[1].location == Location(name, out["source_offset"], "OUT", f"_hdb/{after.mapping[name]}")


def test_gx3_words_and_write_targets_use_program_coordinates():
    from gx3.stdb import parse_st

    text = "D1001 := D1000;"
    block = dict(id="body", source=text, **parse_st(text))
    member = "Main_STDB.db"
    source = dict(member=member, name="Main", language="ST", blocks=[block],
                  analysis_state=block["analysis_state"])
    refs, notes = gx3_references(dict(cpu="FX5U", sources=[source], comments=[], memory=[], labels={},
                                      analysis_state=AnalysisState()))
    assert not notes
    guard = Refresh("link", "RWr", "D", 1000, 4, "bus_to_plc", Location("parameters", 22))
    hit, = audit_project(Communication("FX5U", refresh=(guard,)), refs)
    assert (hit.code, hit.address, hit.locations) == (
        "write_to_refresh_input", "D1001",
        (Location(member, field="block body, line 1, column 1"), guard.location))

@pytest.mark.parametrize(("variant", "changes", "reason"), [
    ("L02", {"ip": "192.0.2.61"}, "Q03UDV layout; found L02"),
    ("R04CPU", {"ip": "192.0.2.61"}, "No verified GX3 communication layout for R04CPU"),
    ("G2-4.gxw", {"ip": "192.0.2.61"}, "Q03UDV layout; found FX3U"),
    ("G2-0.gxw", {"ip": "192.0.2.61"}, "no configured MC TCP Open Setting slot"),
    ("G2-0.gxw", {"tcp_port": 50171, "slot": 2}, "no configured MC TCP Open Setting slot"),
    ("G2-1.gxw", {"tcp_port": 50171, "slot": 1}, "Slot 1 is not a configured MC TCP"),
    ("G3-1-ip-offline.gx3", {"ip": "192.0.2.61"}, "inconsistent: .*0x6e71"),
])
def test_ethernet_write_refusal_preserves_input_and_publishes_nothing(tmp_path, sample, variant, changes, reason, request):
    from application.bus_motion import rewrite_plc_ethernet
    from gxw.project_templates import blank_fbd_baseline
    from tests.test_gx3_offline import archive, config

    if variant == "L02":
        raw, suffix = blank_fbd_baseline("L02/L02-P"), ".gxw"
    elif variant == "R04CPU":
        request.getfixturevalue("synthetic_gx3_access")
        raw, suffix = archive({"!!Config.xml": config("R04", 4097)}), ".gx3"
    else:
        raw, suffix = sample(variant), Path(variant).suffix
    source, output = tmp_path / ("source" + suffix), tmp_path / "new" / ("result" + suffix)
    source.write_bytes(raw)

    with pytest.raises(ValueError, match=reason):
        rewrite_plc_ethernet(path=source, output_path=output, **changes)

    assert source.read_bytes() == raw
    assert not output.parent.exists()


def test_native_cc_link_station_conflict_respects_physical_bus(tmp_path, sample):
    from application.bus_motion import audit_plc_communication

    raw = sample("G2-2.gxw")
    first, second = tmp_path / "first.gxw", tmp_path / "second.gxw"
    first.write_bytes(raw)
    second.write_bytes(qfx.rewrite_ethernet(raw, ip="192.0.2.61"))
    projects = [{"id": label, "path": path, "station_domains": {"CC-Link@0000": "line"}}
                for label, path in (("first", first), ("second", second))]
    result = audit_plc_communication(projects=projects)
    assert [(row["code"], row["address"], row["projects"]) for row in result["network_findings"]] == [
        ("duplicate_station", "line/0", ("first", "second")),
        ("duplicate_station", "line/1", ("first", "second")),
    ]
    for row, field in zip(result["network_findings"], ("start_io", "station_descriptor")):
        assert [loc["field"] for loc in row["locations"]] == [field, field]
    for item in result["projects"].values():
        refresh = item["configuration"]["refresh"]
        assert [(row["channel"], row["start"], row["direction"]) for row in refresh] == [
            ("RX", 1024, "bus_to_plc"), ("RY", 1152, "plc_to_bus"),
            ("RWr", 1000, "bus_to_plc"), ("RWw", 1100, "plc_to_bus"),
        ]
        assert not item["findings"]
    projects[1]["station_domains"]["CC-Link@0000"] = "other line"
    assert not audit_plc_communication(projects=projects)["network_findings"]

def r04_project(ip, *, binary_ip=None, cpu="R04", extra_w3pa=False):
    import sqlite3
    from ipaddress import IPv4Address

    from tests.test_gx3_offline import archive, config

    packed = IPv4Address(ip).packed
    binary = IPv4Address(binary_ip or ip).packed[::-1]
    first = struct.pack("<II", 80, 0x17d6) + bytes(72)
    ethernet = struct.pack("<5I", 80, 0x17d7, 1, 1, 4) + binary + b"\xff" * 4 + bytes(52)
    w3pa = first + ethernet + struct.pack("<II", 96, 0x1a90) + bytes(88)
    prm = bytearray(1040)
    prm[:12] = bytes.fromhex("800058000400020008000300")
    prm[0xb0:0xc2] = bytes.fromhex("080000001200000012a000010000") + packed[::-1]
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE ParameterUnit (ObjectID, Identificationkey, UnitType, UnitNWType, StartIO, IPAddressArray)")
        db.execute("CREATE TABLE Object (ObjectID, ObjectName, ObjectType)")
        db.execute("INSERT INTO ParameterUnit VALUES (1, 0, 192, 256, 15872, ?)", (packed,))
        db.execute("INSERT INTO Object VALUES (1, 'R04CPU', 4)")
        members = {"Config.xml": config(cpu, 4097), "UNIT.PRM": bytes(prm), "UnitConfig.dat": db.serialize(),
                   "_Project.txc": b"opaque", "123456789abcdef0.w3pa": w3pa}
    if extra_w3pa:
        members["023456789abcdef1.w3pa"] = w3pa
    return archive(members)


def test_r04_three_view_audit_and_rewrite(synthetic_gx3_access):
    raw = r04_project("192.0.2.47")
    cfg = fx5.read_communication(raw)
    assert cfg.cpu == "R04CPU"
    assert [(item.member, item.offset) for item in cfg.ethernet.locations] == [
        ("123456789abcdef0.w3pa", 100), ("UNIT.PRM", 190), ("UnitConfig.dat", None)]
    result = fx5.rewrite_ethernet(raw, ip="192.0.2.63")
    before, after = (read_container(data).members for data in (raw, result))
    assert {name for name in before if before[name] != after[name]} == {x.member for x in cfg.ethernet.locations}
    assert fx5.read_communication(result).ethernet.ip == "192.0.2.63"
    assert fx5.rewrite_ethernet(result, ip="192.0.2.63") == result


def test_r04_rejects_divergent_and_ambiguous_views(synthetic_gx3_access):
    inconsistent = r04_project("192.0.2.47", binary_ip="192.0.2.48")
    assert fx5.read_communication(inconsistent).ethernet.state == "inconsistent"
    with pytest.raises(GX3FormatError, match="IP copies are inconsistent"):
        fx5.rewrite_ethernet(inconsistent, ip="192.0.2.63")
    ambiguous = r04_project("192.0.2.47", extra_w3pa=True)
    with pytest.raises(GX3FormatError, match="ambiguous Ethernet members"):
        fx5.rewrite_ethernet(ambiguous, ip="192.0.2.63")
    with pytest.raises(GX3FormatError, match="No verified GX3 communication layout"):
        fx5.rewrite_ethernet(r04_project("192.0.2.47", cpu="R16"), ip="192.0.2.63")
