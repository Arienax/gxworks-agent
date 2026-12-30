# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX3 offline cases generated independently in temporary SQLite and archives."""
import io
import json
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

import py7zr
import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.offline_project import inspect_project_container
from gx3.analysis import build_gx3_xref, diff_gx3_projects, lint_gx3_project, trace_gx3_device
from gx3.container import read_container, read_database
from gx3.fbddb import plan_fbddb_edits, read_fbddb
from gx3.lddb import parse_ladder, verify_lddb_roundtrip
from gx3.models import GX3FormatError, GX3ProtectionError
from gx3.offline_project import read_gx3_project, read_gx3_source
from gx3.writer import edit_device_comments, edit_inline_st_source, edit_ld_operand, edit_st_source, reconcile_comment_import
from gx3.writer import apply_fbddb_edits, validate_fbddb_edits


RUNG = "00000000-0000-0000-0000-000000000005"
INLINE = "00000000-0000-0000-0000-000000000006"
ST = "00000000-0000-0000-0000-000000000007"
LD_MEMBER = "body_LDDB.db"
ST_MEMBER = "logic_STDB.db"
COMMENT_MEMBER = "tag_DC.db"
COMMENT_SCHEMA = """
    CREATE TABLE DEVICE_DATA (SEQ INTEGER PRIMARY KEY, DevCode INTEGER, ExtCode INTEGER,
        ExtNo INTEGER, IsLocal INTEGER, DevNoHigh INTEGER, DevNoLow INTEGER, BitNo INTEGER);
    CREATE TABLE COMMENT_DATA (SEQ INTEGER PRIMARY KEY, DeviceSEQ INTEGER,
        CmtNo INTEGER, CmtData TEXT, DelFlag INTEGER);
    CREATE TABLE DEVICE_COMPINFO (DevCode INTEGER, ExtCode INTEGER, IsLocal INTEGER,
        ExtNo INTEGER, TypeOrder INTEGER, StartDeviceNoHigh INTEGER, StartDeviceNoLow INTEGER,
        EndDeviceNoHigh INTEGER, EndDeviceNoLow INTEGER);
    CREATE INDEX COMMENT_DATA_DEVICE_IDX ON COMMENT_DATA (DeviceSEQ, CmtNo);
    CREATE INDEX DEVICE_DATA_ALL_IDX ON DEVICE_DATA (DevCode, ExtCode, ExtNo, IsLocal, DevNoHigh, DevNoLow, BitNo);
    CREATE INDEX DEVICE_DATA_DEVICENO_IDX ON DEVICE_DATA (DevNoHigh, DevNoLow, BitNo);
    CREATE INDEX DEVICE_DATA_DEVICE_IDX ON DEVICE_DATA (DevCode, ExtCode, ExtNo, IsLocal);
"""
_CONTACT = "ce{op=ct{op=#:ct=a:as=[as{vt=Abl}]}:args=[%s]}"
_COIL = "ce{op=cl{op=#:ct=a:as=[as{vt=Abl}]}:args=[%s]}"


def db(tmp_path, name, schema, values=()):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / (name + ".sqlite")
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.executescript(schema)
            for statement, rows in values:
                connection.executemany(statement, rows)
    finally:
        connection.close()
    return path.read_bytes()


def archive(entries):
    raw = io.BytesIO()
    with ZipFile(raw, "w") as container:
        container.comment = b"synthetic"
        for name, data in entries.items():
            container.writestr(name, data)
    return raw.getvalue()


def config(cpu="FX5U", unit=528):
    return f'<Project><Config Unit="{cpu}" UnitId="{unit}"/></Project>'


def ladder(symbols, cells, width, height=1):
    fields = ":".join(["V1", str(len(symbols)), *["1"] * len(symbols), *symbols])
    elements = ":".join(f"e{{s={value}:pos={x},{y}}}" for value, x, y in cells)
    return f"{fields}:cb{{fg=fg{{dim={width}x{height}:es=[{elements}]}}}}"


def dev(number):
    return f"d{{s=#:a={number}:vt=nn}}"


def word_bit(number, bit):
    return f"M{{b={dev(number)}:m=c{{s=#:v={bit}}}}}"


def test_fbd_connections_preserve_worksheet_ports_and_unresolved_ids(tmp_path):
    xml = '''<body><FBD>
      <inVariable localId="1"><expression>D0</expression><connectionPointOut/></inVariable>
      <block localId="2"><inputVariables><variable formalParameter="IN">
        <connectionPointIn><connection refLocalId="1" formalParameter="Q"/>
          <connection refLocalId="99"/></connectionPointIn>
      </variable></inputVariables></block>
      <outVariable localId="3"><connectionPointIn><connection refLocalId="2"/></connectionPointIn>
        <expression>D1</expression></outVariable>
    </FBD></body>'''
    member = 'sample_FBDDB.db'
    database = db(tmp_path, 'fbd-graph', 'CREATE TABLE worksheet(id TEXT, data BLOB)', [
        ('INSERT INTO worksheet VALUES (?,?)', [('sheet', xml.encode('utf-16le'))])])
    project = read_gx3_project(archive({'Config.xml': config('R04'), member: database}))
    source, = project['sources']
    sheet, = source['worksheets']
    assert sheet['edges'] == [dict(source='1', target='2', source_port='Q', target_port='IN'),
                              dict(source='2', target='3', source_port=None, target_port=None)]
    assert sheet['unresolved_edges'] == [dict(source='99', target='2', source_port=None, target_port='IN')]
    assert source['analysis_state'].status == 'partial'
    refs = build_gx3_xref(project)['references']
    assert [(r['device'], r['access']) for r in refs] == [('D0', 'reference'), ('D1', 'reference')]


def test_fbd_wire_geometry_and_index_records(tmp_path):
    from xml.etree import ElementTree as ET

    from gx3.fbd_diagnostics import render_fbd_svg
    from gx3.fbddb import read_fbddb

    xml = '''<body><LD>
      <leftPowerRail localId="1" width="4" height="4" executionOrderId="1">
        <position x="5" y="8"/>
        <connectionPointOut formalParameter="2"><relPosition x="4" y="2"/>
          <addData><data name="linkInformation"><linkInformation localId="2" executionOrder="1"/></data></addData>
        </connectionPointOut>
      </leftPowerRail>
      <block localId="4" typeName="MOV" width="13" height="12" executionOrderId="3">
        <position x="23" y="8"/><inputVariables><variable formalParameter="EN">
        <connectionPointIn><relPosition x="0" y="6"/>
          <connection refLocalId="1" formalParameter="2"><position x="23" y="14"/>
            <position x="15" y="14"/><position x="15" y="10"/><position x="9" y="10"/>
          </connection>
        </connectionPointIn></variable></inputVariables>
        <addData><data name="parameterInformations"><parameterInformations>
          <parameterInformation formalParameter="EN" localId="5" executionOrder="3"/>
        </parameterInformations></data></addData>
      </block>
      <contact localId="8" width="13" height="4" executionOrderId="4" edge="rising">
        <position x="40" y="8"/><variable>M0</variable>
      </contact>
    </LD></body>'''
    data = db(tmp_path, "wire", "CREATE TABLE worksheet (id text primary key, data TEXT)",
              [("INSERT INTO worksheet VALUES (?, ?)", [("r1", xml.encode("utf-16-le"))])])
    sheet, = read_fbddb(data, "test_FBDDB.db")["worksheets"]
    assert [node["local_id"] for node in sheet["nodes"]] == ["1", "4", "8"]
    assert sheet["unknown_records"] == []
    block = sheet["nodes"][1]
    assert block["execution_order"] == 3
    assert [record["id"] for record in block["parameters"]] == ["5"]
    wire, = sheet["wires"]
    assert wire["resolved"] and wire["target_port"] == "EN" and wire["source_port"] == "2"
    assert wire["positions"] == [(23, 14), (15, 14), (15, 10), (9, 10)]
    assert (wire["target_anchor"], wire["source_anchor"]) == ((23, 14), (9, 10))
    svg = ET.fromstring(render_fbd_svg(sheet))
    assert svg.find("{*}polyline").get("points") == "23,14 15,14 15,10 9,10"
    assert svg.find("{*}polyline").get("class") == "wire"
    contact = svg.find("{*}g[@data-local-id='8']")
    marker, operand = contact.findall("{*}text")
    assert (marker.text, marker.get("class"), operand.text) == ("↑", "marker", "M0")
    assert float(marker.get("y")) - float(operand.get("y")) >= 1.5


def test_fbd_noop_keeps_unknown_storage_and_other_pous(tmp_path):
    from gx3.fbddb import read_fbddb
    from gx3.writer import roundtrip_fbddb

    xml = ('<body><LD><futureShape localId="90" privateId="42"><unmodeled/></futureShape>'
           '<comment localId="91"><content><p>Test &amp; inspect</p></content></comment></LD>'
           '<addData><data name="futureExtension"><payload /></data></addData></body>')
    stored = "\ufeff" + xml
    database = db(tmp_path, "opaque-fbd", """
        CREATE TABLE worksheet (id text primary key, data TEXT, future BLOB);
        CREATE TABLE FutureData (id INTEGER PRIMARY KEY, payload BLOB);
        CREATE INDEX FutureIndex ON FutureData(payload);
    """, [
        ("INSERT INTO worksheet VALUES (?, ?, ?)", [
            ("blob", stored.encode("utf-16-le"), b"\x00\xff"), ("text", xml, b"\xff\x00")]),
        ("INSERT INTO FutureData VALUES (?, ?)", [(1, b"opaque")]),
    ])
    member = "one_FBDDB.db"
    source = archive({member: database, "other_STDB.db": b"unread by FBD", "side/unknown": b"\xff"})
    decoded = read_fbddb(database, member)
    assert decoded["extra_worksheet_columns"] == ["future"]
    assert {row["name"] for row in decoded["opaque_schema"]} == {"FutureData", "FutureIndex"}
    assert [sheet["storage"] for sheet in decoded["worksheets"]] == ["blob", "text"]
    for sheet in decoded["worksheets"]:
        assert sheet["xml"] == xml
        assert "futureShape" in sheet["unknown_records"][0]["xml"]
        assert "futureExtension" in sheet["unknown_records"][1]["xml"]
        assert sheet["nodes"][1]["content"]["text"] == "Test & inspect"
    result = roundtrip_fbddb(source)
    assert result.raw == source and result.changed_member == member
    assert result.compile_state == "unconfirmed_offline"


FBD_MEMBER = "body_FBDDB.db"
FBD_MIL_MEMBER = "body_MilDB.db"
FBD_SCHEMA = "CREATE TABLE worksheet (id text primary key, data TEXT)"


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
@pytest.mark.parametrize("version", [None, "1.127.0.1", "1.128.0.1", "1.130.0.1", "2.0.0.0"])
def test_fbd_native_catalog_and_planner_share_exact_cpu_version_forms(cpu, version):
    from gx3.fbd_edits import _block_specs
    from gxworks3.catalog_cache import fbd_block_catalog

    catalog = fbd_block_catalog(cpu, version)
    specs = _block_specs((), cpu=cpu, version=version)
    expected = {"MOV", "TON", "TOF", "CTU", "GE", "SEL", "LIMIT", "TP", "CTD", "CTUD", "R_TRIG", "F_TRIG",
                "EQ", "NE", "GT", "LE", "LT", "ADD", "SUB", "MUL", "DIV", "MAX", "MIN", "MUX"}
    conditional = {"ADD", "SUB", "MUL", "DIV", "EQ", "NE", "GT", "GE", "LT", "LE",
                   "MAX", "MIN", "SEL", "LIMIT", "MUX"}
    expected |= {name + "_E" for name in conditional}
    expected |= {"INT_TO_REAL", "REAL_TO_INT", "INT_TO_DINT", "DINT_TO_INT", "DINT_TO_REAL", "REAL_TO_DINT"}
    assert catalog.keys() == specs.keys() == expected
    assert all(tuple(pin["name"] for pin in form["inputs"]) == specs[name][0] and
               tuple(pin["name"] for pin in form["outputs"]) == specs[name][1]
               for name, form in catalog.items())
    assert {p["name"]: p["type"] for p in catalog["CTU"]["inputs"]} == {"CU": "BOOL", "R": "BOOL", "PV": "INT"}
    assert catalog["MOV"]["en_eno"] and catalog["MOV"]["library"] == "mitsubishi"
    assert all(catalog[name]["en_eno"] == name.endswith("_E") and catalog[name]["library"] == "standard"
               for name in expected - {"MOV"})
    assert catalog["DIV_E"]["value_types"] == ("INT", "DINT", "REAL")
    assert [(p["name"], p["type"]) for p in catalog["INT_TO_REAL"]["outputs"]] == [("INT_TO_REAL", "REAL")]
    assert [pin["name"] for pin in catalog["CTUD"]["inputs"]] == ["CU", "CD", "R", "LD", "PV"]
    assert not _block_specs((), cpu="R08CPU", version=version)


_BATCH2_ADMISSION = {
    "FX5S": 0, "FX5U": 45, "FX5UC": 0, "FX5UJ": 6,
    "R00CPU": 0, "R01CPU": 0, "R02CPU": 0, "R04CPU": 45, "R08CPU": 0, "R16CPU": 0,
    "R32CPU": 0, "R120CPU": 0, "R04ENCPU": 6, "R08ENCPU": 0, "R16ENCPU": 0, "R32ENCPU": 0,
    "R120ENCPU": 0, "R08PCPU": 0, "R16PCPU": 0, "R32PCPU": 0, "R120PCPU": 0,
}


@pytest.mark.parametrize("cpu,count", _BATCH2_ADMISSION.items())
@pytest.mark.parametrize("version", ["1.128.0.1", "1.130.0.1", "1.135.0.1"])
def test_fbd_cpu_matrix_catalog_planner_and_authoring(cpu, count, version, tmp_path, monkeypatch):
    from time import monotonic

    from agent_runtime.tool_errors import ToolPreconditionError
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection
    from gx3.fbd_edits import _block_specs
    from gxworks3.catalog_cache import fbd_block_catalog, fbd_catalog_capability
    from plc.gx3_support import DECLARATION_CPUS

    assert DECLARATION_CPUS == _BATCH2_ADMISSION.keys()
    monkeypatch.setattr("gxworks3.finder.find_gxworks3", lambda: SimpleNamespace(executable_version=version))
    policy = fbd_catalog_capability(cpu, version)
    catalog = fbd_block_catalog(cpu, version)
    assert catalog.keys() == _block_specs((), cpu=cpu, version=version).keys()
    assert len(catalog) == count
    assert policy["previously_verified"] is (bool(count) and version in {"1.128.0.1", "1.130.0.1"})
    if not policy["previously_verified"]:
        assert "verified" not in policy["strategy"]
    source = archive({"Config.xml": config(cpu=cpu), FBD_MEMBER: db(tmp_path, "empty", FBD_SCHEMA)})
    edit = dict(op="add_node", kind="leftPowerRail", key="rail", position=(5, 8), execution_order=1)
    service = GX3Authoring(GX3Inspection(monotonic, 60))
    if count:
        assert policy["available"]
        context = service.get_gx3_fbd_context(plc_model=cpu, requirement="条件除法和 REAL 换算")
        assert context["context"]["cpu_capability"] == policy
        assert context["context"]["total_blocks"] == count
        plan = plan_fbddb_edits(source, edits=[edit], create=True, version=version)
        assert plan.cpu == cpu and plan.version == version
        assert apply_fbddb_edits(source, plan).plan == plan
        if count == 6:
            assert policy["reference_cpu"] == ("FX5U" if cpu == "FX5UJ" else "R04CPU")
            assert catalog.keys() == {"DIV_E", "NE", "INT_TO_REAL", "MUL", "LIMIT", "LT"}
            assert catalog["DIV_E"]["value_types"] == ("INT",)
            assert catalog["MUL"]["value_types"] == ("INT", "REAL")
            assert catalog["LIMIT"]["value_types"] == ("INT", "REAL")
    else:
        assert policy["strategy"] == "target_validation_pending"
        with pytest.raises(GX3FormatError) as planner:
            plan_fbddb_edits(source, edits=[edit], create=True, version=version)
        assert str(planner.value) == policy["message"]
        with pytest.raises(ToolPreconditionError) as context_error:
            service.get_gx3_fbd_context(plc_model=cpu, requirement="条件除法")
        with pytest.raises(ToolPreconditionError) as author_error:
            service.author_gx3_fbd(plc_model=cpu, requirement="条件除法", candidate={},
                                   output_path=str(tmp_path / "must-not-publish.gx3"))
        for error in (context_error.value, author_error.value):
            assert error.code == "GX3_FBD_CPU_UNSUPPORTED"
            assert error.details["capability"] == policy
        assert not (tmp_path / "must-not-publish.gx3").exists()


def test_fbd_context_distinguishes_offline_from_unverified_installation(monkeypatch):
    from application.gx3_authoring import GX3Authoring

    service = GX3Authoring(None)
    monkeypatch.setattr("gxworks3.finder.find_gxworks3", lambda: None)
    offline = service.get_gx3_fbd_context(plc_model="FX5U", requirement="TON")
    assert offline["version"] is None and offline["context"]["version"] is None
    assert offline["context"]["cpu_capability"]["previously_verified"] is False
    installation = SimpleNamespace(executable_version="1.135.0.1")
    monkeypatch.setattr("gxworks3.finder.find_gxworks3", lambda: installation)
    installed = service.get_gx3_fbd_context(plc_model="FX5U", requirement="TON")
    assert installed["version"] == installation.executable_version
    assert installed["context"]["cpu_capability"]["previously_verified"] is False
    assert installed["context"]["total_blocks"] == offline["context"]["total_blocks"] == 45


def _flow_link(source, target, source_port=None, target_port=None):
    a, b = {"node": source}, {"node": target}
    if source_port is not None:
        a["port"] = source_port
    if target_port is not None:
        b["port"] = target_port
    return dict(source=a, target=b)


@pytest.mark.parametrize("cpu", ("FX5UJ", "R04ENCPU"))
def test_fbd_layout_routes_shared_divisor_past_the_comparison(cpu):
    from gx3.fbd_edits import _block_specs
    from gx3.fbd_layout import layout_fbddb

    nodes = [dict(key=key, kind="inVariable", symbol=symbol)
             for key, symbol in (("den", "iDen"), ("zero", "iZero"), ("num", "iNum"))]
    nodes.extend([dict(key="guard", kind="block", type_name="NE"),
                  dict(key="divide", kind="block", type_name="DIV_E"),
                  dict(key="valid", kind="outVariable", symbol="bValid"),
                  dict(key="quot", kind="outVariable", symbol="iQuot")])
    wires = [_flow_link("den", "guard", target_port="IN1"), _flow_link("zero", "guard", target_port="IN2"),
             _flow_link("guard", "divide", "NE", "EN"), _flow_link("num", "divide", target_port="IN1"),
             _flow_link("den", "divide", target_port="IN2"), _flow_link("divide", "valid", "ENO"),
             _flow_link("divide", "quot", "DIV_E")]
    layout = layout_fbddb([dict(nodes=nodes, connections=wires)], specs=_block_specs((), cpu=cpu))

    assert [layout["metrics"][key] for key in ("crossings", "node_overlaps", "wire_node_collisions")] == [0, 0, 0]
    assert [(wire["source"], wire["target"]) for wire in layout["wires"]] == [
        (wire["source"]["node"], wire["target"]["node"]) for wire in wires]
    assert len({wire["source_anchor"] for wire in layout["wires"] if wire["source"] == "den"}) == 1
    assert [node["key"] for node in layout["nodes"]] == ["den", "zero", "guard", "num", "divide", "valid", "quot"]


@pytest.mark.parametrize("count", [2, 3, 4, 28])
def test_fbd_mux_variant_layout_and_write_use_selected_pins(tmp_path, count):
    from gx3.fbd_edits import _block_specs
    from gx3.fbd_layout import layout_fbddb

    pins = ["K", *(f"IN{i}" for i in range(count))]
    nodes = [dict(key=pin, kind="inVariable", symbol=f"D{i}") for i, pin in enumerate(pins)]
    nodes += [dict(key="mux", kind="block", type_name="MUX", input_count=count),
              dict(key="selected", kind="outVariable", symbol="D100")]
    links = [_flow_link(pin, "mux", target_port=pin) for pin in pins]
    links.append(_flow_link("mux", "selected", "MUX"))
    network = dict(nodes=nodes, connections=links)
    specs = _block_specs(())
    layout = layout_fbddb([network], specs=specs)
    assert all(layout["metrics"][key] == 0 for key in
               ("node_overlaps", "wire_node_collisions", "crossings", "bottom_bus_fallbacks"))
    source = archive({"Config.xml": config(), FBD_MEMBER: db(tmp_path, "mux", FBD_SCHEMA)})
    plan = plan_fbddb_edits(source, edits=layout["edits"], create=True)
    written = apply_fbddb_edits(source, plan)
    sheet, = read_fbddb(read_container(written.raw).members[FBD_MEMBER], FBD_MEMBER)["worksheets"]
    block, = [node for node in sheet["nodes"] if node.get("type_name") == "MUX"]
    assert [pin["formal_parameter"] for pin in block["ports"] if pin["direction"] == "input"] == pins
    assert block["height"] == 4 + 4 * len(pins)
    assert len(sheet["wires"]) == len(links)
    nodes[-2]["input_count"] = 29
    with pytest.raises(GX3FormatError, match="input_count"):
        layout_fbddb([network], specs=specs)
    mux_edit = next(edit for edit in layout["edits"] if edit.get("key") == "mux")
    mux_edit["input_count"] = 29
    with pytest.raises(GX3FormatError, match="input_count"):
        plan_fbddb_edits(source, edits=layout["edits"], create=True)


def test_fbd_flow_layout_roundtrips_and_appends_geometry(tmp_path):
    from gx3.fbd_edits import _block_specs
    from gx3.fbd_layout import layout_fbddb

    network = dict(
        nodes=[
            dict(key="coil", kind="coil", symbol="M10"),
            dict(key="right", kind="contact", symbol="M2", negated=True),
            dict(key="rail", kind="leftPowerRail"),
            dict(key="left", kind="contact", symbol="M1"),
        ],
        connections=[
            _flow_link("rail", "left"), _flow_link("rail", "right"),
            _flow_link("left", "coil"), _flow_link("right", "coil"),
        ],
    )
    specs = _block_specs(())
    first = layout_fbddb([network], specs=specs)
    assert layout_fbddb([network], specs=specs) == first
    assert all(first["metrics"][key] == 0 for key in
               ("node_overlaps", "wire_node_collisions", "crossings", "bottom_bus_fallbacks"))
    source = archive({"Config.xml": config(), FBD_MEMBER: db(tmp_path, "flow", FBD_SCHEMA)})
    plan = plan_fbddb_edits(source, edits=first["edits"], create=True)
    written = apply_fbddb_edits(source, plan)
    before, = read_fbddb(read_container(written.raw).members[FBD_MEMBER], FBD_MEMBER)["worksheets"]
    assert {tuple(wire["positions"]) for wire in before["wires"]} == {
        tuple(wire["positions"]) for wire in first["wires"]
    }
    extra = dict(
        nodes=[
            dict(key="enable", kind="leftPowerRail"),
            dict(key="value", kind="inVariable", symbol="D0"),
            dict(key="copy", kind="block", type_name="MOV"),
            dict(key="next", kind="block", type_name="MOV"),
            dict(key="done", kind="coil", symbol="M11"),
            dict(key="result", kind="outVariable", symbol="D10"),
        ],
        connections=[
            _flow_link("enable", "copy", target_port="EN"),
            _flow_link("value", "copy", target_port="s"),
            _flow_link("copy", "next", "ENO", "EN"),
            _flow_link("copy", "next", "d", "s"),
            _flow_link("next", "done", "ENO"),
            _flow_link("next", "result", "d"),
        ],
    )
    layout = layout_fbddb([extra], specs=specs, existing=before)
    assert all(layout["metrics"][key] == 0 for key in
               ("node_overlaps", "wire_node_collisions", "crossings", "bottom_bus_fallbacks"))
    assert min(node["position"][1] for node in layout["nodes"]) > max(
        max(node["position"][1] + node["height"] for node in before["nodes"]),
        max(y for wire in before["wires"] for _, y in wire["positions"]),
    )
    assert min(node["execution_order"] for node in layout["nodes"]) > max(
        node["execution_order"] for node in before["nodes"]
    )
    append = plan_fbddb_edits(written.raw, edits=layout["edits"])
    assert append.untouched_node_ids == tuple(node["local_id"] for node in before["nodes"])
    applied = apply_fbddb_edits(written.raw, append)
    after, = read_fbddb(read_container(applied.raw).members[FBD_MEMBER], FBD_MEMBER)["worksheets"]
    assert after["wires"][:len(before["wires"])] == before["wires"]
    assert all(wire["positions"][0] == wire["target_anchor"] and wire["positions"][-1] == wire["source_anchor"]
               for wire in after["wires"])


def test_fbd_flow_layout_routes_counter_operand_beside_control_branches():
    from gx3.fbd_edits import _block_specs
    from gx3.fbd_layout import layout_fbddb

    network = dict(
        nodes=[
            dict(key="rail", kind="leftPowerRail"),
            dict(key="count", kind="contact", symbol="X0", edge="rising"),
            dict(key="reset", kind="contact", symbol="X1"),
            dict(key="preset", kind="inVariable", symbol="D0"),
            dict(key="counter", kind="block", type_name="CTU", instance_name="batchCounter"),
            dict(key="done", kind="coil", symbol="M10"),
        ],
        connections=[
            _flow_link("rail", "count"), _flow_link("rail", "reset"),
            _flow_link("count", "counter", target_port="CU"), _flow_link("reset", "counter", target_port="R"),
            _flow_link("preset", "counter", target_port="PV"), _flow_link("counter", "done", source_port="Q"),
        ],
    )
    layout = layout_fbddb([network], specs=_block_specs(()))
    locations = {node["key"]: node["position"] for node in layout["nodes"]}
    assert locations["preset"][0] == locations["count"][0]
    assert layout["metrics"]["crossings"] == layout["metrics"]["bottom_bus_fallbacks"] == 0


def test_fbd_flow_layout_rejects_cross_network_wires_cycles_and_ambiguous_pins():
    from gx3.fbd_edits import _block_specs
    from gx3.fbd_layout import layout_fbddb

    specs = _block_specs(())
    a = dict(key="a", kind="contact", symbol="M2")
    b = dict(key="b", kind="contact", symbol="M3")
    block = dict(key="block", kind="block", type_name="MOV")
    with pytest.raises(GX3FormatError, match="same network"):
        layout_fbddb([dict(nodes=[a], connections=[_flow_link("b", "a")]),
                      dict(nodes=[b], connections=[])], specs=specs)
    with pytest.raises(GX3FormatError, match="acyclic"):
        layout_fbddb([dict(nodes=[a, b], connections=[_flow_link("a", "b"), _flow_link("b", "a")])], specs=specs)
    with pytest.raises(GX3FormatError, match="ambiguous"):
        layout_fbddb([dict(nodes=[a, block], connections=[_flow_link("a", "block")])], specs=specs)


def test_fbd_blank_plan_allocates_worksheet_node_and_rail_pin_ids_deterministically(tmp_path):
    source = archive({"Config.xml": config(), FBD_MEMBER: db(tmp_path, "blank", FBD_SCHEMA)})
    edits = [
        dict(op="add_node", kind="leftPowerRail", key="rail", position=(5, 8), execution_order=1),
        dict(op="add_node", kind="contact", key="contact", position=(11, 8), execution_order=2, symbol="M0"),
        dict(op="add_node", kind="coil", key="coil", position=(31, 8), execution_order=3, symbol="M10"),
        dict(op="connect", source={"node": "rail", "port": "2"}, target={"node": "contact"}),
        dict(op="connect", source={"node": "contact"}, target={"node": "coil"}),
    ]
    plan = plan_fbddb_edits(source, edits=edits, create=True)
    repeat = plan_fbddb_edits(source, edits=edits, create=True)
    assert plan == repeat
    assert plan.worksheet_id.startswith("_guid/")
    assert plan.assigned_ids == {"rail": "1", "contact": "3", "coil": "4"}
    result = apply_fbddb_edits(source, plan)
    assert result.raw == apply_fbddb_edits(source, repeat).raw
    assert result.changed_members == (FBD_MEMBER,)
    assert result.compile_state == "stale"
    sheet, = read_fbddb(read_container(result.raw).members[FBD_MEMBER], FBD_MEMBER)["worksheets"]
    assert (sheet["id"], sheet["storage"]) == (plan.worksheet_id, "blob")
    assert sheet["nodes"][0]["ports"][0]["formal_parameter"] == "2"
    assert [(wire["source"], wire["target"], wire["positions"]) for wire in sheet["wires"]] == [
        ("1", "3", [(11, 10), (9, 10)]), ("3", "4", [(31, 10), (24, 10)]),
    ]
    move = dict(op="move_node", node="3", position=(11, 12))
    with pytest.raises(GX3FormatError, match="without a matching route"):
        plan_fbddb_edits(result.raw, edits=[move])
    links = [
        dict(source={"node": "1", "port": "2"}, target={"node": "3"}, bends=[(10, 14), (10, 10)]),
        dict(source={"node": "3"}, target={"node": "4"}, bends=[(27, 10), (27, 14)]),
    ]
    reroute = plan_fbddb_edits(result.raw, edits=[
        *(dict(op="disconnect", source=link["source"], target=link["target"]) for link in links),
        move,
        *(dict(op="connect", **link) for link in links),
    ])
    patched = apply_fbddb_edits(result.raw, reroute)
    sheet, = read_fbddb(read_container(patched.raw).members[FBD_MEMBER], FBD_MEMBER)["worksheets"]
    assert reroute.untouched_node_ids == ("1",)
    assert [wire["positions"] for wire in sheet["wires"]] == [
        [(11, 14), (10, 14), (10, 10), (9, 10)], [(31, 10), (27, 10), (27, 14), (24, 14)],
    ]

    with pytest.raises(GX3FormatError, match="output pin"):
        bad_pin = {**edits[3], "source": {"node": "rail", "port": "9"}}
        plan_fbddb_edits(source, edits=[*edits[:3], bad_pin, edits[4]], create=True)
    with pytest.raises(GX3FormatError, match="overlaps"):
        plan_fbddb_edits(source, edits=[edits[0], {
            **edits[1], "kind": "inVariable", "position": (6, 8),
        }], create=True)
    changed = archive({**read_container(source).members, "opaque": b"different revision"})
    with pytest.raises(GX3FormatError, match="different project revision"):
        apply_fbddb_edits(changed, plan)


def test_fbd_appends_a_scalar_to_a_registered_global_group_without_an_adapter(tmp_path):
    labels = db(tmp_path, "registered-global-labels", """
        CREATE TABLE ColumnDefineMst (ColumnID INTEGER);
        CREATE TABLE ColumnMappingMst (LabelTypeID INTEGER);
        CREATE TABLE LabelTbl (LabelID TEXT, LabelTypeID INTEGER);
        CREATE TABLE ColumnDataTbl (LabelID TEXT, RowID INTEGER, ColumnID INTEGER, ColumnStrValue TEXT, ColumnIntValue INTEGER);
        CREATE TABLE ArrayInfoTbl (LabelID TEXT, RowID INTEGER, ArrayNo INTEGER, StartNo INTEGER, ArrayCount INTEGER);
        CREATE TABLE RowRelationTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT);
        CREATE TABLE StructureLayerTbl (LabelID TEXT);
        CREATE TABLE InstanceLayerTbl (InstanceID INTEGER, RootLabelID TEXT, RootRowID INTEGER, LayerLevel INTEGER,
            ParentLabelID TEXT, ParentRowID INTEGER, LabelID TEXT, RowID INTEGER, ParentInstanceID INTEGER);
        CREATE TABLE DeviceAssignTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT, RelatedRowID INTEGER,
            InstanceID INTEGER, MELSECDevice TEXT, IECAddress TEXT, InitialValue TEXT, Offset INTEGER, UseBit INTEGER,
            BaseRegister INTEGER, BaseRegisterNo INTEGER, BaseRegisterOffset INTEGER, BaseRegisterBitPosition INTEGER,
            AliasInstanceID INTEGER, ManualSet INTEGER);
        CREATE TABLE RowTbl (LabelID TEXT, RowID INTEGER, RowNo INTEGER, VarType INTEGER, BitCount TEXT,
            StateFlag INTEGER, CheckerState INTEGER);
        INSERT INTO LabelTbl VALUES ('101', 5122);
    """)
    xml = '<body><LD><inVariable localId="1"><expression>D0</expression></inVariable></LD></body>'
    worksheet = db(tmp_path, "populated", FBD_SCHEMA, [("INSERT INTO worksheet VALUES (?,?)", [("one", xml)])])
    source = archive({"Config.xml": config(), "LabelData.db": labels, FBD_MEMBER: worksheet, "_Project.txc": b"registered"})
    plan = plan_fbddb_edits(source, FBD_MEMBER, "one", [dict(op="set_symbol", node="1", symbol="rSample")],
                           global_labels=[dict(name="rSample", data_type="REAL", initial=12.5, device="D062")])
    assert plan.declaration_mode == "offline_scalar_in_registered_group"
    written = apply_fbddb_edits(source, plan)
    assert written.declaration_receipt is None
    assert written.changed_members == ("LabelData.db", FBD_MEMBER)
    assert read_container(written.raw).members["_Project.txc"] == b"registered"
    row, = read_gx3_project(written.raw)["labels"]["groups"]["101"]["rows"]
    assert (row["name"], row["type"], row["initial"], row["device"]) == ("rSample", "REAL", "12.5", "D62")


def test_fbd_edit_preserves_opaque_records_and_invalidates_only_the_edited_mil_row(tmp_path):
    opaque = '<futureShape localId="90" privateId="42"><payload /></futureShape>'
    xml = ('<body><LD>' + opaque + '<contact localId="1"><variable>M0</variable></contact></LD></body>')
    payload = ("\ufeff" + xml).encode("utf-16-le")
    other = b"<\x00L\x00D\x00/\x00>\x00"
    worksheet = db(tmp_path, "worksheets", """
        CREATE TABLE worksheet (id text primary key, data TEXT, future BLOB);
        CREATE TABLE FutureData (payload BLOB);
        INSERT INTO FutureData VALUES (X'1234');
    """, [("INSERT INTO worksheet VALUES (?, ?, ?)", [
        ("target", payload, b"\x00\xff"), ("other", other, b"\xff\x00"),
    ])])
    mil_schema = "CREATE TABLE MIL (id text primary key, pos REAL, data TEXT, ConvTarget INTEGER)"
    sibling_mil = ("other", 2.0, "compiled other", 1)
    mil = db(tmp_path, "mil", mil_schema, [("INSERT INTO MIL VALUES (?, ?, ?, ?)", [
        ("target", 1.0, "compiled target", 1), sibling_mil,
    ])])
    source = archive({"Config.xml": config(), FBD_MEMBER: worksheet, FBD_MIL_MEMBER: mil,
                      "other_FBDDB.db": worksheet, "other_MilDB.db": mil, "_Project.txc": b"opaque"})
    plan = plan_fbddb_edits(source, FBD_MEMBER, "target", [dict(op="set_symbol", node="1", symbol="M2")])
    result = apply_fbddb_edits(source, plan)
    assert result.changed_members == (FBD_MEMBER, FBD_MIL_MEMBER)
    assert plan.untouched_node_ids == ("90",)
    original, updated = read_container(source), read_container(result.raw)
    assert read_gx3_project(result.raw)["compile_state"] == "stale"
    for name in original.members.keys() - set(result.changed_members):
        assert updated.members[name] == original.members[name]
    with read_database(updated.members[FBD_MEMBER], FBD_MEMBER) as connection:
        rows = [tuple(row) for row in connection.execute("SELECT * FROM worksheet ORDER BY id")]
        assert rows == [
            ("other", other, b"\xff\x00"),
            ("target", payload.replace("M0".encode("utf-16-le"), "M2".encode("utf-16-le")), b"\x00\xff"),
        ]
        assert connection.execute("SELECT payload FROM FutureData").fetchone()[0] == b"\x12\x34"
    with read_database(updated.members[FBD_MIL_MEMBER], FBD_MIL_MEMBER) as connection:
        assert [tuple(row) for row in connection.execute("SELECT * FROM MIL")] == [sibling_mil]


@pytest.mark.parametrize("failure", [None, "warning", "worksheet"], ids=["clean", "warning", "worksheet-mismatch"])
def test_fbd_declarations_and_cold_readback_control_publication(tmp_path, monkeypatch, failure):
    from gxworks3.adapter import (
        ColdReopenReceipt, CompileAndReopenReceipt, CompileReceipt, GxWorks3Adapter, ProjectArtifact,
        SaveReceipt, StageReceipt, WorkerReceipt,
    )

    empty = db(tmp_path, "blank-declarations", FBD_SCHEMA)
    source = archive({"Config.xml": config(), FBD_MEMBER: empty})
    labels = db(tmp_path, "local-labels", """
        CREATE TABLE ColumnDefineMst (ColumnID INTEGER, ColumnType INTEGER);
        CREATE TABLE ColumnMappingMst (LabelTypeID INTEGER, ColumnID INTEGER);
        CREATE TABLE LabelTbl (LabelID TEXT, LabelTypeID INTEGER);
        CREATE TABLE ColumnDataTbl (LabelID TEXT, RowID INTEGER, ColumnID INTEGER,
            ColumnStrValue TEXT, ColumnIntValue INTEGER);
        CREATE TABLE ArrayInfoTbl (LabelID TEXT, RowID INTEGER, ArrayNo INTEGER, StartNo INTEGER, ArrayCount INTEGER);
        CREATE TABLE RowRelationTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT);
        CREATE TABLE DeviceAssignTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT, RelatedRowID INTEGER,
            MELSECDevice TEXT);
        CREATE TABLE InstanceLayerTbl (LabelID TEXT, RowID INTEGER, ParentInstanceID INTEGER);
        CREATE TABLE StructureLayerTbl (LabelID TEXT, RowID INTEGER, LeftPt INTEGER, RightPt INTEGER);
        CREATE TABLE RowTbl (LabelID TEXT, RowID INTEGER, RowNo INTEGER);
        INSERT INTO LabelTbl VALUES ('101', 5121);
        INSERT INTO RowTbl VALUES ('101', 1, 1);
        INSERT INTO ColumnDataTbl VALUES ('101', 1, 2, 'LocalInput', 0), ('101', 1, 3, '', 4);
    """)
    adapter = GxWorks3Adapter(installation=SimpleNamespace(executable_version="1.135.0.1", call_dll_version="test"))
    declaration = dict(name="LocalInput", data_type="INT", **{"class": "VAR"})

    def fake_import(path, output, *, plc_model, local_labels, new_pous, global_labels, fbd_library_types):
        assert path.read_bytes() == source
        assert (plc_model, local_labels, new_pous, fbd_library_types) == (
            "FX5U", [dict(pou="ProgPou", declarations=[declaration])], [], (),
        )
        output.write_bytes(archive({**read_container(path).members, "LabelData.db": labels}))
        return StageReceipt("passed")

    monkeypatch.setattr(adapter, "import_project_declarations", fake_import)
    plan = plan_fbddb_edits(source, edits=[
        dict(op="add_node", kind="inVariable", key="value", position=(5, 8), execution_order=1, symbol="LocalInput"),
    ], create=True, program="ProgPou", local_labels=[declaration])
    result = apply_fbddb_edits(source, plan, adapter=adapter)
    assert plan.version is None and result.plan.version == "1.135.0.1"
    assert result.declaration_receipt.status == "passed"
    assert read_container(result.raw).members["LabelData.db"] == labels

    def fake_compile(_installation, directory, candidate, _timeout, **options):
        assert candidate.read_bytes() == result.raw
        assert options["export_xml"] and options["check_program"]
        cold = directory / "cold" / "compiled.gx3"
        cold.parent.mkdir()
        cold.write_bytes(archive({**read_container(candidate).members, FBD_MEMBER: empty})
                         if failure == "worksheet" else candidate.read_bytes())
        cold.with_suffix(".xml").write_text("<project/>", encoding="utf-16")
        return CompileAndReopenReceipt(
            "passed",
            compile=CompileReceipt("passed", compiled_after=True, errors=0, warnings=int(failure == "warning"),
                                   check_warnings=0),
            save=SaveReceipt("passed", artifact=ProjectArtifact(cold.stat().st_size, "", cold)),
            cold_reopen=ColdReopenReceipt("passed", compiled=True,
                                          worker=WorkerReceipt("inspect_cold", 2, 0, 0, None, None)),
            worker=WorkerReceipt("compile", 1, 0, 0, None, None),
        ), cold

    monkeypatch.setattr(adapter, "_compile_copy", fake_compile)
    output = tmp_path / "published.gx3"
    adapter.installation.executable_version = "1.136.0.1"
    with pytest.raises(GX3FormatError, match="changed from"):
        validate_fbddb_edits(source, result, output_path=output, adapter=adapter)
    assert not output.exists()
    adapter.installation.executable_version = result.plan.version
    verified = validate_fbddb_edits(source, result, output_path=output, adapter=adapter)
    assert verified.cold_export_xml == "<project/>"
    assert verified.comparison["independent_cold_process"]
    assert verified.comparison["declarations_match"]
    assert verified.comparison["rebuilt"] is (failure != "warning")
    assert verified.comparison["worksheet_matches"] is (failure != "worksheet")
    if failure is None:
        assert verified.status == "passed"
        assert output.read_bytes() == result.raw
    else:
        assert verified.status == "failed"
        assert verified.native.code == "cold_source_mismatch"
        assert not output.exists()


@pytest.mark.parametrize('edge, expected', [('p', 'rising'), ('f', 'falling')])
def test_ld_parallel_paths_preserve_spans_polarity_and_edge(tmp_path, edge, expected):
    text = ladder(["a","M","b","M","a","M","c","M"], [
        (_CONTACT % dev(0), 0, 0), (_CONTACT % dev(1), 1, 0),
        ((_CONTACT % dev(2)).replace("ct=a", "ct=" + edge), 1, 1), (_COIL % dev(20), 2, 0),
    ], 3, 2)
    text = text[:-2] + ":vs=[v{pos=1,1}:v{pos=2,1}]}}"
    database = db(tmp_path, 'ladder', '''CREATE TABLE LadderBlocks(
        id TEXT, pos REAL, blocktype INTEGER, data TEXT, rowsize INTEGER, translated INTEGER, ConvTarget INTEGER)''',
        [('INSERT INTO LadderBlocks VALUES (?,1,0,?,2,1,0)', [(RUNG,text)])])
    project = read_gx3_project(archive({'Config.xml': config(), LD_MEMBER: database}))
    rung, = project['sources'][0]['blocks']
    assert rung['verticals'] == [(1,1),(2,1)]
    assert verify_lddb_roundtrip(text, rung, 'FX5U')
    path, = trace_gx3_device(project, 'M20')['writers'][0]['enable_paths']
    assert path['condition']['operator'] == 'parallel' and not path['unresolved_paths']
    legs = path['condition']['paths']
    assert [[c['device'] for c in leg['contacts']] for leg in legs] == [['M0','M1'], ['M0','M2']]
    assert legs[0]['contacts'][-1]['polarity'] == 'normally_closed'
    assert legs[1]['contacts'][-1]['edge'] == expected


def test_signed_ld_comparison_has_two_reads_and_connects_to_its_output(tmp_path):
    comparison = 'ce{op=ct{op=#:ct=a:as=[as{vt=A16s}:as{vt=A16s}]}:args=[d{s=#:a=0:vt=nn}:c{s=#:v=7:si=s}]}'
    text = ladder(['=', 'D', 'K_1', 'c', 'M'], [(comparison, 0, 0), (_COIL % dev(0), 3, 0)], 4)
    database = db(tmp_path, 'compare', '''CREATE TABLE LadderBlocks(
        id TEXT, pos REAL, blocktype INTEGER, data TEXT, rowsize INTEGER, translated INTEGER, ConvTarget INTEGER)''',
        [('INSERT INTO LadderBlocks VALUES (?,1,0,?,1,1,0)', [(RUNG, text)])])
    project = read_gx3_project(archive({'Config.xml': config(), LD_MEMBER: database}))
    rung, = project['sources'][0]['blocks']
    assert verify_lddb_roundtrip(text, rung, 'FX5U')
    assert [operand['access'] for operand in rung['cells'][0]['operands']] == ['read', 'read']
    path, = trace_gx3_device(project, 'M0')['writers'][0]['enable_paths']
    predicate, = path['condition']['contacts']
    assert predicate['comparison'] == '=' and not path['unresolved_paths']
    assert predicate['operands'][0]['device'] == 'D0' and predicate['operands'][1]['constant'] == 7


def test_ld_constant_preserves_conflicting_text_and_numeric_fields():
    expression = 'ce{op=ct{op=#:ct=a:as=[as{vt=A16s}:as{vt=A16s}]}:args=[d{s=#:a=0:vt=nn}:c{s=#:v=7:t=#:si=s}]}'
    text = ladder(['=', 'D', 'K_1', '4', 'c', 'M'], [(expression, 0, 0), (_COIL % dev(0), 3, 0)], 4)
    decoded = parse_ladder(text, 'FX5U')
    operand = decoded['cells'][0]['operands'][1]
    assert operand['literal_uncertain'] and operand['literal_text'] == '4' and operand['value'] == 7
    assert decoded['analysis_state'].status == 'partial' and verify_lddb_roundtrip(text, decoded, 'FX5U')


def synthetic(tmp_path, *, unit="R04", unit_id=4097, partial=False, prm=False, duplicate=False, unbound_inline=False):
    rung = ladder(["a", "X", "a", "D", "Dots", "c", "Y"], [
        (_CONTACT % dev(31 if unit == "R04" else 16), 0, 0),
        ("-", 1, 0), (_CONTACT % word_bit(0, 0), 2, 0), (_COIL % dev(3), 3, 0),
    ], 4)
    inline = ladder(["a", "W", "Dots", ".I+ST" + INLINE.replace("-", ""), ""], [
        (_CONTACT % word_bit(0, 15), 0, 0), ("ist{st=#:t=#:dim=1x1}", 1, 0),
    ], 2)
    end = "00000000-0000-0000-0000-000000000008"
    second = "00000000-0000-0000-0000-000000000009"
    lddb = db(tmp_path, "ladder", """
        CREATE TABLE LadderBlocks (id TEXT PRIMARY KEY, pos REAL, blocktype INTEGER,
            data TEXT, rowsize INTEGER, translated INTEGER, ConvTarget INTEGER);
        CREATE TABLE IstBlocks (id TEXT PRIMARY KEY, pos REAL, data TEXT);
    """, [("INSERT INTO LadderBlocks VALUES (?, ?, ?, ?, ?, ?, ?)", [
        ("_guid/" + RUNG, 1, 0, rung, 1, 1, 0),
        ("_guid/" + INLINE, 2, 0, inline, 1, 1, 0),
        ("_guid/" + end, 3, 5, "V1:0:end{type=end:dim=1x1}", 1, 1, 0),
        *([("_guid/" + second, 2.5, 0, rung, 1, 1, 0)] if duplicate else []),
    ]), ("INSERT INTO IstBlocks VALUES (?, ?, ?)", [
        ("_guid/" + INLINE, 1, "IF M19 THEN\r\nD90 := D10 + 3;\r\nEND_IF;"),
        *([("_guid/" + second, 2, "D90 := 1;")] if unbound_inline else []),
    ])])
    stdb = db(tmp_path, "st", """
        CREATE TABLE StBlocks (id TEXT PRIMARY KEY, pos REAL, data TEXT)
    """, [("INSERT INTO StBlocks VALUES (?, ?, ?)", [
        ("_guid/" + ST, 1, "/* generated */\r\nPROGRAM Sequence\r\n"
                          "outputWord := D90 + INT#2;\r\nY3 := X0;\r\nEND_PROGRAM"),
    ])])
    comments = db(tmp_path, "comments", COMMENT_SCHEMA, [("INSERT INTO DEVICE_DATA VALUES (?, ?, 0, 0, 0, 0, ?, ?)", [
        (1, 16, 31 if unit == "R04" else 8, 0), (2, 32, 0, 0), (3, 32, 0, 1), (4, 48, 0, 16),
        *([(5, 991, 5, 0)] if partial else []),
    ]), ("INSERT INTO COMMENT_DATA VALUES (?, ?, 7, ?, NULL)", [
        (1, 1, "permissive"), (2, 2, "word"), (3, 3, "low bit"), (4, 4, "high bit"),
        *([(5, 5, "unknown code")] if partial else []),
    ])])
    memory = db(tmp_path, "memory", """
        CREATE TABLE MEMORY_DATA (MemorySEQ INTEGER, DevCode INTEGER, ExtCode INTEGER,
            ExtNo INTEGER, DevNo INTEGER, MemSize INTEGER, MemData BLOB)
    """, [("INSERT INTO MEMORY_DATA VALUES (?, ?, 0, 0, 0, ?, ?)", [
        (1, 32, 11, b"\0" * 20 + int(1234).to_bytes(2, "little")),
        (2, 1, 1, b"\0\x04"),
    ])])
    labels = db(tmp_path, "labels", """
        CREATE TABLE ColumnDefineMst (ColumnID INTEGER, ColumnType INTEGER);
        CREATE TABLE ColumnMappingMst (LabelTypeID INTEGER, ColumnID INTEGER);
        CREATE TABLE LabelTbl (LabelID TEXT, LabelTypeID INTEGER);
        CREATE TABLE ColumnDataTbl (LabelID TEXT, RowID INTEGER, ColumnID INTEGER,
            ColumnStrValue TEXT, ColumnIntValue INTEGER);
        CREATE TABLE ArrayInfoTbl (LabelID TEXT, RowID INTEGER, ArrayNo INTEGER, StartNo INTEGER, ArrayCount INTEGER);
        CREATE TABLE RowRelationTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT);
        CREATE TABLE DeviceAssignTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT, RelatedRowID INTEGER, MELSECDevice TEXT);
        CREATE TABLE InstanceLayerTbl (LabelID TEXT, RowID INTEGER, ParentInstanceID INTEGER);
        CREATE TABLE StructureLayerTbl (LabelID TEXT, RowID INTEGER, LeftPt INTEGER, RightPt INTEGER);
        CREATE TABLE RowTbl (LabelID TEXT, RowID INTEGER, RowNo INTEGER);
        INSERT INTO ColumnDefineMst VALUES (2, 1);
        INSERT INTO ColumnMappingMst VALUES (5122, 2);
        INSERT INTO LabelTbl VALUES ('g',5122), ('a',5123), ('b',5123), ('f',5126);
        INSERT INTO RowTbl VALUES ('g',1,1), ('a',1,1), ('a',2,2), ('b',1,1), ('f',1,1);
        INSERT INTO ColumnDataTbl VALUES ('g',1,1,'VAR_GLOBAL',1), ('g',1,2,'outputWord',0),
          ('g',1,3,'',2), ('g',1,7,'D100',0), ('a',1,2,'nested',0), ('a',1,3,'Inner',99),
          ('a',2,2,'cube',0), ('b',1,2,'leaf',0), ('f',1,1,'VAR_IN_OUT',11), ('f',1,2,'value',0);
        INSERT INTO RowRelationTbl VALUES ('a',1,'b');
        INSERT INTO ArrayInfoTbl VALUES ('a',2,1,0,2), ('a',2,2,-1,3), ('a',2,3,2,4);
        INSERT INTO DeviceAssignTbl VALUES ('g',1,'g',1,'D100');
    """)
    steps = db(tmp_path, "steps", """
        CREATE TABLE T_Block (Pos REAL, BlockID TEXT, StepSize INTEGER, BodyID INTEGER)
    """, [("INSERT INTO T_Block VALUES (?, ?, ?, 42)", [(1, "{" + RUNG.upper() + "}", 4),
                                                      (2, "{" + INLINE.upper() + "}", 2)])])
    entries = {"Config.xml": config(unit, unit_id), LD_MEMBER: lddb, ST_MEMBER: stdb, COMMENT_MEMBER: comments,
               "seed_DM.db": memory, "LabelData.db": labels, "31_StepInfo.db": steps,
               "ConvertData\\3\\PouLinkOrder.info": "31\n",
               "ConvertData/3/Program.qpg": b"\x0c\0" + "Logic".encode("utf-16le") + b"\0\0",
               "ConvertData/31/PouPCode.pcode": b"opaque", "_Project.txc": bytes(range(256))}
    if partial:
        entries["view_FBDDB.db"] = db(tmp_path, "fbd", "CREATE TABLE worksheet(id TEXT, data BLOB)",
            [("INSERT INTO worksheet VALUES (?, ?)", [("mock",
                ('<?xml version="1.0" encoding="utf-16"?><body><LD>'
                 '<contact localId="1"><variable>???</variable></contact>'
                 '<inOutVariable localId="2"><expression>X10</expression></inOutVariable>'
                 '</LD></body>').encode("utf-16le"))])])
        entries["sequence_SFCDB.db"] = b"opaque"
    if prm:
        entries["CPU.PRM"] = b"\x01\0\x0e\0\x05\0" + "MAIN".encode("utf-16le") + b"\0\0"
    source = tmp_path / "synthetic.gx3"
    source.write_bytes(archive(entries))
    return source


def test_container_protection_cpu_and_format(tmp_path):
    plain = tmp_path / "container.gx3"
    plain.write_bytes(archive({"!!Config.xml": config("L04H", 4625), "side\\opaque": b"not a cipher"}))
    assert read_container(plain).members["side/opaque"] == b"not a cipher"
    inspected = inspect_project_container(plain.read_bytes(), filename=plain)
    assert (inspected["status"], inspected["cpu"], inspected["metadata"]["hardware"]) == (
        "inspected", "L04HCPU", None)
    json.dumps(inspected)
    raw = bytearray(plain.read_bytes())
    raw[6] |= 1
    assert inspect_project_container(bytes(raw))["status"] == "protected"
    raw[6] &= ~1
    raw[raw.index(b"PK\x01\x02") + 8] |= 1
    assert inspect_project_container(bytes(raw))["status"] == "protected"
    for password in (None, "synthetic-test-only"):
        path = tmp_path / "archive.gx3"
        with py7zr.SevenZipFile(path, "w", password=password) as output:
            output.writestr(config("R16NC", 4120).encode(), "Config.xml")
        if password:
            with pytest.raises(GX3ProtectionError):
                read_container(path)
            assert inspect_project_container(path.read_bytes())["status"] == "protected"
        else:
            assert inspect_project_container(path.read_bytes())["cpu"] == "R16NCCPU"
    assert inspect_project_container(b"7z\xbc\xaf\x27\x1c")["status"] == "unreadable"


@pytest.mark.parametrize(("unit", "unit_id", "address"), [("FX5U", 528, "X10"), ("R04", 4097, "X1F")])
def test_read_flat_devices_bits_and_sources(tmp_path, unit, unit_id, address):
    project = read_gx3_project(synthetic(tmp_path, unit=unit, unit_id=unit_id, prm=True))
    assert project["metadata"]["programs"] == ["MAIN"]
    assert project["metadata"]["pou_links"] == {"31": ["3"]}
    assert project["metadata"]["steps"][INLINE][0]["step"] == 4
    assert {address, "D0", "D0.0", "W0.F"} <= {row["device"] for row in project["comments"]}
    assert {row["device"]: row["BitNo"] for row in project["comments"]}["W0.F"] == 16
    ld = next(s for s in project["sources"] if s["language"] == "LD")
    rung = ld["blocks"][0]
    assert rung["cells"][0]["operands"][0]["raw_address"] == (31 if unit == "R04" else 16)
    assert rung["cells"][0]["operands"][0]["device"] == address
    assert not rung["cells"][0]["operands"][0]["address_uncertain"]
    assert rung["cells"][2]["operands"][0]["bit"] == 0
    assert ld["blocks"][1]["cells"][0]["operands"][0]["bit"] == 15
    assert verify_lddb_roundtrip(rung["data"], rung, project["cpu"])
    assert not verify_lddb_roundtrip(rung["data"], dict(rung, cells=rung["cells"][1:]), project["cpu"])
    assert ld["inline_st"][INLINE]["ast"][0].kind == "if"
    assert read_gx3_source(synthetic(tmp_path / "another", unit=unit, unit_id=unit_id), ST_MEMBER)[0]["language"] == "ST"


def test_fx5u_ld_address_edit_encodes_the_display_digits(tmp_path):
    raw = synthetic(tmp_path, unit='FX5U', unit_id=528)
    original = read_gx3_project(raw)['sources'][0]['blocks'][0]
    operand = original['cells'][0]['operands'][0]
    start, end = operand['value_span']
    change = edit_ld_operand(raw, original['id'], (0, 0), 0, 'X17', member=LD_MEMBER)
    edited = read_gx3_project(change.raw)['sources'][0]['blocks'][0]
    assert edited['data'] == original['data'][:start] + '23' + original['data'][end:]
    assert edited['cells'][0]['operands'][0]['device'] == 'X17'
    assert verify_lddb_roundtrip(edited['data'], edited, 'FX5U')


def test_labels_memory_analysis_and_partial(tmp_path):
    project = read_gx3_project(synthetic(tmp_path, partial=True))
    groups = project["labels"]["groups"]
    assert groups["a"]["rows"][0]["related_labels"] == ["b"]
    assert [dim["count"] for dim in groups["a"]["rows"][1]["dimensions"]] == [2, 3, 4]
    assert groups["f"]["rows"][0]["class"] == "VAR_IN_OUT"
    assert project["comments"][-1]["device"] == "unknown_devcode:991"
    assert any(p["language"] == "SFC" and p["analysis_state"].status == "unsupported" for p in project["sources"])
    fbd = next(p for p in project["sources"] if p["language"] == "FBD")
    assert fbd["analysis_state"].status == "partial"
    assert fbd["worksheets"][0]["objects"][1]["fields"]["expression"] == "X10"
    refs = build_gx3_xref(project)["devices"]
    assert [(ref["language"], ref["access"]) for ref in refs["D100"]] == [("ST", "write"), ("Label", "allocation")]
    assert [r["value"] for r in refs["D10"] if r["language"] == "DM"] == [1234]
    assert [r["value"] for r in refs["M10"] if r["language"] == "DM"] == [1]
    assert all(r["comment"] == "high bit" for r in refs["W0.F"])
    trace = trace_gx3_device(project, "Y3")
    assert trace["analysis_state"].status == "partial"
    ld_writer = next(row for row in trace["writers"] if row["language"] == "LD")
    condition = ld_writer["enable_paths"][0]["condition"]
    assert condition["operator"] == "series"
    assert [row["device"] for row in condition["contacts"]] == ["X1F", "D0.0"]
    assert condition["contacts"][0]["polarity"] == "normally_open"
    assert condition["contacts"][0]["comment"] == "permissive"
    assert trace_gx3_device(project, "D90")["writers"][0]["guards"][0][1].kind == "atom"
    lint = lint_gx3_project(project)
    assert lint["absence_checks"] == "partial"
    assert any(row["code"] == "multiple_writers" and row["device"] == "Y3" for row in lint["findings"])
    assert not any(row["code"] in {"not_read", "not_written"} for row in lint["findings"])


def test_unbound_inline_st_is_readable_but_not_an_executing_writer(tmp_path):
    project = read_gx3_project(synthetic(tmp_path, unbound_inline=True))
    ld = next(pou for pou in project["sources"] if pou["language"] == "LD")
    assert len(ld["inline_st"]) == 2
    assert any(reason.startswith("Unbound inline ST") for reason in ld["analysis_state"].reasons)
    assert trace_gx3_device(project, "D90")["writer_count"] == 1
    assert not any(row["code"] == "multiple_writers" and row["device"] == "D90"
                   for row in lint_gx3_project(project)["findings"])


def test_writes_preserve_untargeted_members_and_diff(tmp_path):
    src = synthetic(tmp_path)
    original = src.read_bytes()
    before = read_gx3_project(src)
    ld = edit_ld_operand(src, RUNG, (0, 0), 0, "X1E")
    inline = edit_inline_st_source(ld.raw, INLINE, "D90 := D10 + 6;")
    st = edit_st_source(inline.raw, ST, "outputWord := 54;")
    comment = edit_device_comments(st.raw, {"D0": None, "W0.F": "revised", "M90": "new"})
    assert src.read_bytes() == original
    assert all(edit.compile_state == "stale" for edit in (ld, inline, st, comment))
    for source, result in zip((original, ld.raw, inline.raw, st.raw), (ld, inline, st, comment)):
        left, right = read_container(source), read_container(result.raw)
        assert left.members.keys() == right.members.keys()
        assert [k for k in left.members if left.members[k] != right.members[k]] == [result.changed_member]
    after = read_gx3_project(comment.raw)
    assert after["dirty_rungs"] == [RUNG, INLINE]
    with read_database(after["container"].members[LD_MEMBER], LD_MEMBER) as conn:
        assert list(map(tuple, conn.execute("SELECT translated, ConvTarget FROM LadderBlocks ORDER BY pos"))) == [
            (0, 1), (0, 1), (1, 0)]
    assert {r["device"]: r["text"] for r in after["comments"]} == {
        "X1F": "permissive", "D0.0": "low bit", "W0.F": "revised", "M90": "new"}
    diff = diff_gx3_projects(before, after)["sections"]
    assert {key for key, value in diff.items() if value["status"] == "changed"} == {
        "ladder", "inline_st", "st", "comments", "compile_state"}
    assert diff["ladder"]["changes"][0]["operands"][0]["after"] == "X1E"
    assert diff["hardware"]["status"] == "missing"
    assert diff["labels"]["status"] == "same"
    with pytest.raises(GX3FormatError):
        edit_ld_operand(src, RUNG, (0, 0), 0, "D6")
    with pytest.raises(GX3FormatError):
        edit_inline_st_source(src, INLINE, "D90 := ;")


def test_comment_edits_require_native_storage_and_reuse_existing_column(tmp_path):
    source = synthetic(tmp_path)
    members = dict(read_container(source).members)
    original = members.pop(COMMENT_MEMBER)
    with pytest.raises(GX3FormatError, match="Import device comments with GX Works3"):
        edit_device_comments(archive(members), {"X1F": "更新"})

    members["old_orphan_DC.db"] = db(tmp_path, "old-orphan", COMMENT_SCHEMA.split("CREATE TABLE DEVICE_COMPINFO")[0])
    with pytest.raises(GX3FormatError, match="Import device comments with GX Works3"):
        edit_device_comments(archive(members), {"X1F": "更新"})

    native = tmp_path / "native.sqlite"
    native.write_bytes(original)
    with sqlite3.connect(native) as connection:
        connection.execute("UPDATE COMMENT_DATA SET CmtNo=0, DelFlag=1 WHERE DeviceSEQ=1")
        connection.execute("UPDATE COMMENT_DATA SET CmtNo=0 WHERE DeviceSEQ<>1")
    connection.close()
    members[COMMENT_MEMBER] = native.read_bytes()
    assert {row["device"]: row["text"] for row in read_gx3_project(archive(members))["comments"]}["X1F"] == "permissive"
    edited = edit_device_comments(archive(members), {"X1F": "更新", "M19": "新增"})
    archive_after = read_container(edited.raw)
    assert archive_after.members["old_orphan_DC.db"] == members["old_orphan_DC.db"]
    assert archive_after.members["_Project.txc"] == members["_Project.txc"]
    with read_database(archive_after.members[COMMENT_MEMBER], COMMENT_MEMBER) as connection:
        rows = list(map(tuple, connection.execute("SELECT CmtNo, CmtData, DelFlag FROM COMMENT_DATA ORDER BY SEQ")))
    assert rows[0] == (0, "更新", None)
    assert rows[-1] == (0, "新增", None)


@pytest.mark.parametrize("replacement_is_native", [False, True])
def test_comment_import_prunes_only_proven_orphans(tmp_path, replacement_is_native):
    orphan = db(tmp_path, "orphan", COMMENT_SCHEMA.split("CREATE TABLE DEVICE_COMPINFO")[0])
    legacy = {name: orphan for name in (COMMENT_MEMBER, "old_orphan_DC.db")}
    before = archive(legacy)
    imported_members = dict(legacy)
    if replacement_is_native:
        imported_members[COMMENT_MEMBER] = db(tmp_path, "replacement", COMMENT_SCHEMA)
    imported = archive(imported_members)
    result, changed = reconcile_comment_import(before, imported, original_orphans=legacy)
    if replacement_is_native:
        assert dict(read_container(result).members) == {COMMENT_MEMBER: imported_members[COMMENT_MEMBER]}
        assert set(changed) == set(legacy)
    else:
        assert result == imported and not changed


def test_lint_checked_duplicates_and_unreadable_section(tmp_path):
    src = synthetic(tmp_path, duplicate=True)
    project = read_gx3_project(src)
    lint = lint_gx3_project(project)
    assert lint["absence_checks"] == "checked"
    findings = {(row["code"], row["device"]) for row in lint["findings"]}
    assert {("duplicate_coil", "Y3"), ("not_read", "Y3"), ("not_written", "X1F")} <= findings

    entries = dict(project["container"].members)
    entries[ST_MEMBER] = b"invalid SQLite"
    damaged = read_gx3_project(archive(entries))
    assert damaged["analysis_state"].status == "partial"
    assert damaged["section_states"][ST_MEMBER].status == "unreadable"
    assert diff_gx3_projects(project, damaged)["sections"]["st"]["status"] == "unreadable"


@pytest.mark.parametrize("clean", [False, True], ids=["findings", "guarded"])
def test_ladder_safety_lint(tmp_path, clean):
    from gx3.writer import write_ld_rungs
    from tests.test_gx3_ld_builder import blank_ladder, contact, group, output, rung

    def compare(device, op, value):
        return dict(kind="compare", op=op, left=device, right=value)

    raw = blank_ladder(tmp_path, cpu="R04CPU")
    members = dict(read_container(raw).members)
    members[COMMENT_MEMBER] = db(tmp_path, "safety-comments", COMMENT_SCHEMA, [
        ("INSERT INTO DEVICE_DATA VALUES (?, 16, 0, 0, 0, 0, ?, 0)", [(1, 0), (2, 6), (3, 7)]),
        ("INSERT INTO COMMENT_DATA VALUES (?, ?, 7, ?, NULL)", [
            (1, 1, "自动模式旋钮"), (2, 2, "备用泵阀位"), (3, 3, "保留位"),
        ]),
    ])
    mode = contact("X0")
    select = contact("M0")
    release = contact("X5", "rising")
    state0, state1 = (compare("D10", "=", n) for n in range(2))
    other_branch = group("series", contact("M0", "nc"), *([contact("X8")] if clean else []))
    rungs = [
        rung(group("series", contact("X2", "rising"), mode), output("SET", "M1")),
        rung(group("series", contact("M1"), *([mode] if clean else [])), output("OUT", "M20")),
        rung(group("parallel", group("series", select, contact("X8")), other_branch), output("OUT", "M30")),
        rung(group("series", contact("M20"), contact("M30")), output("OUT", "Y0")),
        rung(group("series", release, compare("D20", ">", 0), contact("X4")) if clean else release,
             output("RST", "M1"), output("MOV", 0, "D10")),
        rung(state1, output("OUT", "M50")),
        rung(state0, output("MOV", 1, "D10")),
        rung(contact("M50") if clean else state1, output("MOV", 2, "D10")),
        rung([], output("DIV", "D0", 4, "D50")),
        rung([], output("MOV", 7, "D52" if clean else "D51")),
        rung(group("series", compare("D20", "=", 0), contact("M20")), output("OUT", "M21")),
        rung(contact("M21"), output("OUT", "Y1")),
        rung(contact("X4", "nc"), output("MOV", 1, "D20") if not clean else output("MOV", 1, "D30")),
    ]
    if clean:
        rungs.append(rung(contact("X6"), output("OUT", "Y2")))
    raw = write_ld_rungs(archive(members), rungs).raw
    project = read_gx3_project(raw)
    findings = lint_gx3_project(project)["findings"]
    codes = {"asymmetric_interlock_branch", "mode_interlock_start_only", "unguarded_reset_clears_run_state",
             "same_scan_step_cascade", "word_pair_overlap", "commented_io_unused"}
    safety = {row["code"]: row for row in findings if row["code"] in codes}
    if clean:
        assert safety == {}
        return
    assert safety.keys() == codes
    asymmetric = safety["asymmetric_interlock_branch"]
    assert (asymmetric["device"], asymmetric["interlock"], asymmetric["unguarded_branches"]) == ("M30", "X8", [2])
    assert safety["mode_interlock_start_only"]["downstream_outputs"] == ["Y0", "Y1"]
    assert safety["unguarded_reset_clears_run_state"]["reset_latches"] == ["M1"]
    assert safety["same_scan_step_cascade"]["states"] == [0, 1, 2]
    assert safety["word_pair_overlap"]["device"] == "D51"
    assert [row["device"] for row in findings if row["code"] == "commented_io_unused"] == ["X6"]
    delayed = next(row for row in findings if row["code"] == "read_before_write_scan_delay" and row["device"] == "D20")
    assert delayed["downstream_outputs"] == ["Y1"]

    members = dict(project["container"].members)
    members["other_STDB.db"] = b"unreadable source"
    partial = lint_gx3_project(read_gx3_project(archive(members)))["findings"]
    assert not any(row["code"] == "commented_io_unused" for row in partial)


def test_long_preset_lddb_reads_the_second_word_and_keeps_decimal_sign(tmp_path):
    form = 'ce{op=cl{op=#:ct=a:as=[as{vt=Abl}:as{vt=A32}]}:args=[%s:%s]}'
    def block(symbol, value):
        return ladder(['a', 'M', 'OUT__32', 'LC', symbol],
                      [(_CONTACT % dev(0), 0, 0), (form % (dev(5), value), 1, 0)], 4)

    text = block('K_2', 'c{s=#:v=4294967295:si=u}')
    assert verify_lddb_roundtrip(text, parse_ladder(text, 'FX5U'), 'FX5U')
    for invalid in ('4294967296', '-1'):
        with pytest.raises(GX3FormatError):
            parse_ladder(text.replace('4294967295', invalid), 'FX5U')
    database = db(tmp_path, 'long', '''CREATE TABLE LadderBlocks(
        id TEXT, pos REAL, blocktype INTEGER, data TEXT, rowsize INTEGER, translated INTEGER, ConvTarget INTEGER)''',
        [('INSERT INTO LadderBlocks VALUES (?,1,0,?,1,1,0)', [(RUNG, block('D', dev(8)))])])
    raw = archive({'Config.xml': config(), LD_MEMBER: database})
    refs = build_gx3_xref(read_gx3_project(raw))['devices']
    assert refs['D9'][0]['base_device'] == 'D8' and refs['D9'][0]['access'] == 'read'
    assert 'LC6' not in refs and 'D10' not in refs
