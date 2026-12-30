# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read-only GX3 cases through the registry, runtime, MCP adapter and SDK server."""
import base64
import json
from uuid import UUID

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

pytest.importorskip("mcp")

import anyio
from jsonschema import Draft202012Validator
from mcp import Client
import py7zr

from agent_runtime.plc_tools import (
    DISCOVERY_TOOL_NAMES, FORBIDDEN_TOOL_NAMES, READ_ONLY_TOOL_NAMES, SAFE_TOOL_NAMES, build_tool_context,
)
from agent_runtime.runtime import build_default_tool_runtime
from agent_runtime.tool_policy import GX3_INSPECTION_TOOL_NAMES, GX3_VALIDATION_TOOL_NAMES
from application.gx3_inspection import GX3Inspection
from agent_runtime.tool_errors import ToolPreconditionError
from gx3.container import read_container
from gx3.writer import write_ld_rungs
from gxw.container import CFB_SIGNATURE
from integrations.mcp.context_provider import StaticToolContextProvider
from integrations.mcp.server import create_server
from tests.test_gx3_ld_builder import blank_ladder, contact, output, rung
from tests.test_gx3_offline import (
    COMMENT_MEMBER, COMMENT_SCHEMA, INLINE, LD_MEMBER, ST, ST_MEMBER, _COIL, _CONTACT,
    archive, config, db, dev, ladder, synthetic,
)


def _server():
    return create_server(StaticToolContextProvider(build_tool_context({})), build_default_tool_runtime())


async def _call(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    body = result.structured_content
    assert len(result.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")) < 16000
    assert body == json.loads(result.content[0].text)
    assert body["ok"] is not result.is_error
    return body["data"] if body["ok"] else body["error"]


def test_simulator_rejects_stale_and_protected_before_native_launch(tmp_path, monkeypatch):
    from gxworks3.adapter import GxWorks3Adapter, SimulatorReadReceipt

    initial = blank_ladder(tmp_path)
    stale = tmp_path / "stale.gx3"
    stale.write_bytes(write_ld_rungs(initial, [rung(contact("M0"), output("OUT", "Y0"))]).raw)
    protected = tmp_path / "protected.gx3"
    with py7zr.SevenZipFile(protected, "w", password="test-password") as output_zip:
        output_zip.writestr(config().encode(), "Config.xml")
    uncompiled = tmp_path / "uncompiled.gx3"
    uncompiled.write_bytes(initial)

    calls = []

    def sample(self, raw, devices, *, plc_model, timeout):
        calls.append((raw, devices, plc_model, timeout))
        return SimulatorReadReceipt("failed", "uncompiled_project")

    monkeypatch.setattr(GxWorks3Adapter, "read_simulator3_devices", sample)
    monkeypatch.setattr("shared.paths.local_data_dir", lambda: tmp_path / "native-state")

    async def exercise():
        async with Client(_server()) as client:
            error = await _call(client, "read_gx3_simulator_devices", path=str(stale), devices=["D20"])
            assert error["code"] == "GX3_SIMULATOR_REQUIRES_COMPILE"
            assert error["next_actions"][0]["tool"] == "compile_gx3_project"
            error = await _call(client, "read_gx3_simulator_devices", path=str(protected), devices=["D20"])
            assert error["code"] == "GX3_PROTECTED" and error["next_actions"] == []
            assert calls == []
            error = await _call(client, "read_gx3_simulator_devices", path=str(uncompiled), devices=["D20"])
            assert error["code"] == "GX3_SIMULATOR_REQUIRES_COMPILE"
            assert error["next_actions"][0]["tool"] == "compile_gx3_project"
            assert calls == [(uncompiled.read_bytes(), ("D20",), "FX5U", 90)]

    anyio.run(exercise)


def test_simulator_reports_cpu_error_and_withholds_values(tmp_path, monkeypatch):
    from gxworks3.adapter import (CallReceipt, GxWorks3Adapter, SimulationReceipt, SimulatorDiagnostics,
                                  SimulatorReadReceipt, WorkerReceipt)

    path = tmp_path / "simulation.gx3"
    path.write_bytes(blank_ladder(tmp_path))
    diagnostic = CallReceipt("ReadDeviceRandom", 1, 0, 0, {"phase": "diagnostics"})
    worker = WorkerReceipt("simulate_read", None, 1, 1, "simulator_cpu_error", "CPU error", (diagnostic,))
    simulation = SimulationReceipt("failed", "simulator_cpu_error", active=True, stopped=True,
                                   diagnostics=SimulatorDiagnostics(0x21A0, 2, 3, 1))
    monkeypatch.setattr(GxWorks3Adapter, "read_simulator3_devices",
                        lambda *a, **kw: SimulatorReadReceipt("failed", "simulator_cpu_error", simulation, worker))
    monkeypatch.setattr("shared.paths.local_data_dir", lambda: tmp_path / "native-state")

    async def exercise():
        async with Client(_server()) as client:
            reply = await _call(client, "read_gx3_simulator_devices", path=str(path), devices=["D20"])
            assert (reply["status"], reply["code"], reply["values"]) == ("failed", "simulator_cpu_error", {})
            assert reply["simulation"]["run_status"] == "STOP"
            assert reply["simulation"]["error_code"] == "0x21A0"
            assert reply["simulation"]["diagnostics"]["sm403"] is False
            assert reply["native_diagnostic"]["method"] == "ReadDeviceRandom"

    anyio.run(exercise)


def test_gx3_mcp_source_and_format_routes(tmp_path):
    source = synthetic(tmp_path, prm=True)
    original = source.read_bytes()
    protected = tmp_path / "protected.gx3"
    with py7zr.SevenZipFile(protected, "w", password="test-password") as output:
        output.writestr(config().encode(), "Config.xml")
    gxw = tmp_path / "control.gxw"
    gxw.write_bytes(CFB_SIGNATURE)
    gx3_misnamed = tmp_path / "misnamed.gxw"
    gx3_misnamed.write_bytes(original)

    async def exercise():
        async with Client(_server()) as client:
            listed = await client.list_tools()
            names = set(GX3_INSPECTION_TOOL_NAMES)
            assert names <= set(SAFE_TOOL_NAMES) & READ_ONLY_TOOL_NAMES & DISCOVERY_TOOL_NAMES
            assert not names & FORBIDDEN_TOOL_NAMES
            tools = {tool.name: tool for tool in listed.tools if "gx3" in tool.name}
            assert set(tools) == names.union(GX3_VALIDATION_TOOL_NAMES)
            for tool in tools.values():
                assert tool.annotations.read_only_hint and tool.annotations.destructive_hint is False
                Draft202012Validator.check_schema(tool.input_schema)
                Draft202012Validator.check_schema(tool.output_schema)
            inspected = await _call(client, "inspect_gx3_project", path=str(source), limit=1)
            assert inspected["cpu"] == "R04CPU"
            assert inspected["execution_programs"] == ["MAIN"] and inspected["total_sources"] == 2
            assert inspected["truncated"] and inspected["next_offset"] == 1
            assert inspected["sources"][0]["source_id"] == LD_MEMBER
            ref = inspected["gx3_ref"]
            assert ref and {item["tool"] for item in inspected["next_actions"]} == {
                "read_gx3_source", "trace_gx3_device", "lint_gx3_project",
            }
            follow = await _call(client, "inspect_gx3_project", path=str(source), offset=inspected["next_offset"])
            assert follow["gx3_ref"] == ref and follow["sources"][0]["source_id"] == ST_MEMBER
            assert follow["execution_programs"] == ["MAIN"] and follow["total_execution_programs"] == 1
            assert follow["next_offset"] is None and not follow["truncated"]
            result = await _call(client, "read_gx3_source", path=str(source), source="Logic", limit=1)
            first, = result["items"]
            assert first["cells"][0]["operands"][0]["comment"] == "permissive"
            assert "data" not in first and result["next_offset"] == 1
            trace = await _call(client, "trace_gx3_device", gx3_ref=ref, device="D90")
            assert trace["writers"][0]["language"] == "Inline ST"
            assert trace["writers"][0]["enable_paths"][0]["condition"]["contacts"][0]["comment"] == "high bit"
            trace = await _call(client, "trace_gx3_device", gx3_ref=ref, device="D100")
            assert trace["writers"][0]["symbol"] == "OUTPUTWORD"
            for arguments in (dict(path=str(source)), dict(path=str(gx3_misnamed)),
                              dict(data_base64=base64.b64encode(original).decode())):
                error = await _call(client, "inspect_gxw_project", **arguments)
                assert error["code"] == "GX3_PROJECT_USE_GX3_TOOL"
                assert error["next_actions"][0]["tool"] == "inspect_gx3_project"
            error = await _call(client, "inspect_gx3_project", path=str(gxw))
            assert error["code"] == "GXW_PROJECT_USE_GXW_TOOL"
            assert error["next_actions"] == [{"tool": "inspect_gxw_project", "arguments": {"path": str(gxw)}}]
            result = await _call(client, "inspect_gx3_project", data_base64=base64.b64encode(original).decode())
            assert result["status"] == "inspected"
            result = await _call(client, "inspect_gx3_project", path=str(protected))
            assert result["status"] == "protected" and result["archive_format"] == "7z"
            assert result["visible_member_count"] == 1 and result["cpu"] is result["gx3_ref"] is None
            assert result["compile_state"] == "unavailable" and result["sources"] == result["next_actions"] == []
            assert "容器受保护" in " ".join(result["evidence_boundary"])

    anyio.run(exercise)
    assert source.read_bytes() == original


def test_gx3_mcp_paging_bounds_st_and_fbd(tmp_path):
    code = "D0 := 1; // 示例\r\n" * 420 + "// " + "長" * 1800
    st = db(tmp_path, "large-st", "CREATE TABLE StBlocks(id TEXT, pos REAL, data TEXT)",
            [("INSERT INTO StBlocks VALUES (?, ?, ?)", [(ST, 1, code)])])
    xml = "<FBD><inVariable localId='1'><expression>D0</expression></inVariable>" + "".join(
        f"<outVariable localId='{i}'><expression>D{i}</expression><connectionPointIn>"
        "<connection refLocalId='1' formalParameter='Q'/></connectionPointIn></outVariable>" for i in range(2, 350)
    ) + "</FBD>"
    fbd = db(tmp_path, "large-fbd", "CREATE TABLE worksheet(id TEXT, data BLOB)",
             [("INSERT INTO worksheet VALUES (?, ?)", [("1", xml), ("2", xml)])])
    source = tmp_path / "large.gx3"
    member = "chart_FBDDB.db"
    source.write_bytes(archive({"Config.xml": config(), ST_MEMBER: st, member: fbd}))

    async def exercise():
        async with Client(_server()) as client:
            inspected = await _call(client, "inspect_gx3_project", path=str(source))
            ref = inspected["gx3_ref"]
            unknown = await _call(client, "read_gx3_source", gx3_ref=ref, source="missing")
            assert unknown["code"] == "GX3_SOURCE_NOT_FOUND" and unknown["sources"]
            chunks, offset = [], 0
            while offset is not None:
                result = await _call(client, "read_gx3_source", gx3_ref=ref, source=ST_MEMBER, offset=offset)
                assert result["total_blocks"] == 1 and result["offset_unit"] == "text_chunk"
                assert result["items"][0]["static_check"]["dialect"] == "gx3_strict"
                if offset == 0:
                    first = result["items"][0]
                    following = await _call(client, "read_gx3_source", gx3_ref=ref, source=ST_MEMBER,
                                            offset=first["item_offset"], detail_offset=first["next_detail_offset"])
                    second, = following["items"]
                    assert second["detail_offset"] == len(first["references"])
                    assert second["references"][0]["line"] == first["references"][-1]["line"] + 1
                    assert second["references"][0]["binding"]["device"] == "D0"
                chunks.extend(row["source"] for row in result["items"])
                assert result["next_offset"] is None or result["next_offset"] > offset
                offset = result["next_offset"]
            assert "".join(chunks) == code
            page = await _call(client, "read_gx3_source", gx3_ref=ref, source=member, limit=1)
            worksheet, = page["items"]
            assert page["next_offset"] == 1 and page["total_items"] == 2
            assert worksheet["total_nodes"] == 349 and worksheet["total_edges"] == 348
            assert worksheet["truncated"] and worksheet["edges"][0]["from_local_id"] == "1"
            assert "xml" not in worksheet and "<FBD>" not in json.dumps(worksheet)
            assert worksheet["analysis_state"]["status"] == "partial"
            continuation = await _call(client, "read_gx3_source", gx3_ref=ref, source=member,
                                       offset=worksheet["item_offset"], detail_offset=worksheet["next_detail_offset"])
            next_nodes, = continuation["items"]
            assert next_nodes["id"] == worksheet["id"]
            assert next_nodes["nodes"][0]["local_id"] not in {node["local_id"] for node in worksheet["nodes"]}

    anyio.run(exercise)


def test_gx3_mcp_parallel_and_unresolved_paths_lint(tmp_path):
    sample = synthetic(tmp_path, partial=True)
    entries = dict(read_container(sample).members)
    raw = ladder(["a", "M", "b", "M", "a", "M", "c", "M"], [
        (_CONTACT % dev(0), 0, 0), (_CONTACT % dev(1), 1, 0),
        (_CONTACT % dev(2), 1, 1), (_COIL % dev(20), 2, 0),
    ], 3, 2)
    raw = raw[:-2] + ":vs=[v{pos=1,1}:v{pos=2,1}]}}"
    orphan = ladder(["c", "M"], [(_COIL % dev(21), 1, 0)], 2)
    inline = ladder(["a", "M", ".I+ST" + INLINE.replace("-", ""), ""], [
        (_CONTACT % dev(21), 0, 0), ("ist{st=#:t=#:dim=1x1}", 1, 0)], 2)
    entries[LD_MEMBER] = db(tmp_path, "combined", """
        CREATE TABLE LadderBlocks(id TEXT,pos REAL, blocktype INTEGER,data TEXT,
            rowsize INTEGER, translated INTEGER, ConvTarget INTEGER);
        CREATE TABLE IstBlocks(id TEXT,pos REAL,data TEXT);
    """, [
        ("INSERT INTO LadderBlocks VALUES (?, ?, 0, ?, 1, 0, 1)",
         [(str(UUID(int=index)), index, rung) for index, rung in enumerate((raw, orphan, inline), 1)]),
        ("INSERT INTO IstBlocks VALUES (?, 3, ?)", [(INLINE, "D90 := 1;")]),
    ])
    entries["Config.xml"] = config()
    sample.write_bytes(archive(entries))

    async def exercise():
        async with Client(_server()) as client:
            data = await _call(client, "inspect_gx3_project", path=str(sample))
            ref = data["gx3_ref"]
            assert data["counts"]["unknown_devcode_rows"] == 1
            assert "未知 DevCode" in " ".join(data["evidence_boundary"])
            trace = await _call(client, "trace_gx3_device", gx3_ref=ref, device="M20")
            condition = trace["writers"][0]["enable_paths"][0]["condition"]
            assert condition["operator"] == "parallel"
            branches = [[(c["device"], c["polarity"]) for c in series["contacts"]] for series in condition["paths"]]
            assert branches == [[("M0", "normally_open"), ("M1", "normally_closed")],
                                [("M0", "normally_open"), ("M2", "normally_open")]]
            trace = await _call(client, "trace_gx3_device", gx3_ref=ref, device="M21")
            assert trace["unresolved_path_count"] == 1 and trace["analysis_state"]["status"] == "partial"
            trace = await _call(client, "trace_gx3_device", gx3_ref=ref, device="D90", max_depth=1)
            assert trace["writers"][0]["language"] == "Inline ST"
            lint = await _call(client, "lint_gx3_project", gx3_ref=ref)
            assert lint["compile_state"] == "stale" and lint["dirty_rung_count"] == 3
            assert lint["absence_checks"] == "partial"
            assert sum(lint["st_validation"]["inline_st"][key] for key in ("passed", "failed", "unverified")) == 1
            assert "st_validation" not in await _call(client, "lint_gx3_project", gx3_ref=ref, include_st_validation=False)

    anyio.run(exercise)


@pytest.mark.parametrize("missing", [None, "DEVICE_COMPINFO", "DEVICE_DATA_DEVICENO_IDX"])
def test_inspect_gx3_warns_for_nonnative_comment_schema(tmp_path, missing):
    raw = blank_ladder(tmp_path)
    members = dict(read_container(raw).members)
    schema = COMMENT_SCHEMA
    if missing == "DEVICE_COMPINFO":
        schema = schema.split("CREATE TABLE DEVICE_COMPINFO")[0]
    elif missing:
        schema += f"DROP INDEX {missing};"
    members[COMMENT_MEMBER] = db(tmp_path, "comments", schema)
    path = tmp_path / "comments.gx3"
    path.write_bytes(archive(members))

    async def exercise():
        async with Client(_server()) as client:
            data = await _call(client, "inspect_gx3_project", path=str(path))
            for messages in (data["evidence_boundary"], data["analysis_state"]["reasons"]):
                assert any("非原生结构" in text and "界面中不可见" in text for text in messages) == bool(missing)

    anyio.run(exercise)


@pytest.mark.parametrize("with_orphan", [False, True])
def test_inspect_gx3_warns_about_multiple_comment_members(tmp_path, with_orphan):
    members = dict(read_container(blank_ladder(tmp_path)).members)
    members[COMMENT_MEMBER] = db(tmp_path, "native", COMMENT_SCHEMA)
    other_schema = COMMENT_SCHEMA.split("CREATE TABLE DEVICE_COMPINFO")[0] if with_orphan else COMMENT_SCHEMA
    members["other_DC.db"] = db(tmp_path, "other", other_schema)
    path = tmp_path / "multiple-comments.gx3"
    path.write_bytes(archive(members))

    async def exercise():
        async with Client(_server()) as client:
            data = await _call(client, "inspect_gx3_project", path=str(path))
            messages = data["evidence_boundary"]
            assert any("多个 `_DC.db` 成员（共 2 个）" in text for text in messages)
            assert any("非原生结构" in text for text in messages) == with_orphan

    anyio.run(exercise)


@pytest.mark.parametrize("mode", ["direct", "compact"])
def test_shared_scan_warnings_reach_mcp_and_fit_both_gx3_limits(tmp_path, mode):
    from integrations.mcp.discovery import DiscoveryAdapter, DISCOVER
    from integrations.mcp.tool_adapter import MCPToolAdapter
    from plc.ir import ir_to_ladder
    from plc.scan_diagnostics import SNAPSHOT
    from tests.test_scan_flow import _source

    ir = _source("LD= D19 K1 | MOV K2 D23", "LD= D19 K2 | MOV K3 D23")
    context = build_tool_context(dict(id="p", plc_model="FX3U"), version=dict(id="v1", target_mode="ladder"),
                                 program_ir=ir, ladder=ir_to_ladder(ir))
    direct = MCPToolAdapter(build_default_tool_runtime(), StaticToolContextProvider(context))
    compact = DiscoveryAdapter(direct, mode="standalone")
    tools = {tool.name: tool for tool in direct.list_tools()}

    def call(name, **arguments):
        if mode == "direct":
            reply = direct.call_tool(name, arguments, name)
        else:
            detail = compact.call_tool(DISCOVER, dict(name=name), "describe")
            route = json.loads(detail.content[0].text)["data"]["via"]
            reply = compact.call_tool(route, dict(name=name, arguments=arguments), name)
        text = reply.content[0].text
        assert not reply.is_error, text
        payload = json.loads(text)
        if name.endswith("gx3_ladder") or name == "lint_gx3_project":
            Draft202012Validator(tools[name].output_schema).validate(payload)
            serialized = reply.model_dump_json(by_alias=True, exclude_none=True)
            size = len((text if name == "validate_gx3_ladder" else serialized).encode("utf-8"))
            assert size < (8000 if name == "validate_gx3_ladder" else 16000)
            print(mode, name, size)
        return payload["data"]

    for tool in ("get_diagnostics", "validate_project", "validate_current_program"):
        result = call(tool)
        assert result["counts"]["error"] == 0
        row, = [r for r in result["findings"] if r["code"] == SNAPSHOT]
        assert row["severity"] == "warning" and row["addresses"] == ["D19", "D23"]
        assert "flow=D23->D19" in row["evidence"]

    rungs = [rung(dict(kind="compare", op="=", left="D19", right=k), output("MOV", k+1, "D23"))
             for k in (1, 2)]
    for candidate in (rungs, [dict(conditions=r["conditions"], branches=[dict(outputs=r["outputs"])])
                               for r in rungs]):
        report = call("validate_gx3_ladder", plc_model="FX5U", rungs=candidate)
        assert report["status"] == "passed" and report["error_count"] == 0
        assert report["warning_count"] == 1 and report["diagnostics"][0]["code"] == SNAPSHOT
    invalid = call("validate_gx3_ladder", plc_model="FX5U", rungs=[
        rung(contact("X8"), output("OUT", "Y0"))])
    assert invalid["status"] == "failed" and invalid["diagnostics"][0]["code"] == "GX3_LD_DEVICE_RADIX"
    source = tmp_path / "snapshot.gx3"
    source.write_bytes(write_ld_rungs(blank_ladder(tmp_path), rungs).raw)
    lint = call("lint_gx3_project", path=str(source), include_st_validation=False)
    row, = [f for f in lint["findings"] if f["code"] == SNAPSHOT]
    assert row["severity"] == "warning" and "flow=D23->D19" in row["note"]
    assert [r["rung_pos"] for r in row["rungs"]] == [1, 2]
    many = [dict(rung(dict(kind="compare", op="=", left=f"D{10*i+1}", right=k),
                      output("MOV", k+1, f"D{10*i+2}")), comment="生产记录" * 24)
            for i in range(4) for k in range(1, 17)]
    batch = call("validate_gx3_ladder", plc_model="FX5U", rungs=many)
    assert batch["truncated"] and batch["warning_count"] == 4 and batch["diagnostics"]
    large = tmp_path / "many.gx3"
    large.write_bytes(write_ld_rungs(blank_ladder(tmp_path / "large"), many).raw)
    page = call("lint_gx3_project", path=str(large), include_st_validation=False)
    assert page["truncated"] and page["next_offset"] > 0
    assert any(f["code"] == SNAPSHOT and f.get("rung_count") == 16 for f in page["findings"])


def test_gx3_lint_writer_pairs_and_scan_order(tmp_path):
    source = tmp_path / "scan-order.gx3"
    rungs = [
        rung(contact("M0"), output("OUT", "M0")),
        rung(contact("M1"), output("OUT", "Y0")),
        rung(contact("X0"), output("SET", "M1")),
        rung(contact("X1"), output("RST", "M1")),
        rung(contact("X0"), dict(op="OUT_C", device="C0", preset=5)),
        rung(contact("X1"), output("RST", "C0")),
        rung(contact("X0"), output("OUT", "M3")),
        rung(contact("X1"), output("SET", "M3")),
        rung(contact("X0"), dict(op="OUT_T", device="T0", preset=5)),
        rung(contact("X1"), dict(op="OUT_T", device="T0", preset=10)),
        rung(contact("X2"), output("RST", "T0")),
        rung(contact("X0"), output("SET", "M5")),
        rung(contact("X1"), output("ZRST", "M5", "M7")),
        rung(contact("X0"), output("MOV", "D0", "D1")),
        rung(contact("X1"), output("MOV", 1, "D0")),
    ]
    source.write_bytes(write_ld_rungs(blank_ladder(tmp_path), rungs).raw)

    async def exercise():
        async with Client(_server()) as client:
            tool = next(tool for tool in (await client.list_tools()).tools if tool.name == "lint_gx3_project")
            reply = await client.call_tool(tool.name, dict(path=str(source), include_st_validation=False))
            assert len(reply.content[0].text.encode("utf-8")) < 8000
            Draft202012Validator(tool.output_schema).validate(reply.structured_content)
            findings = reply.structured_content["data"]["findings"]
            assert {row["device"] for row in findings if row["code"] == "multiple_writers"} == {"M3", "T0"}
            delay, = [row for row in findings if row["code"] == "read_before_write_scan_delay"]
            assert delay["device"] == "M1" and delay["severity"] == "warning"
            assert (delay["first_read_pos"], delay["first_write_pos"]) == (2, 3)
            assert [ref["access"] for ref in delay["references"]] == ["read", "write"]

    anyio.run(exercise)


def test_gx3_reference_expiry_and_path_revision(tmp_path):
    source = tmp_path / "basic.gx3"
    source.write_bytes(archive({"Config.xml": config()}))
    now = [0]
    view = GX3Inspection(lambda: now[0], ttl=10)
    first = view.inspect_gx3_project(path=source)
    source.write_bytes(archive({"Config.xml": config("R04", 4097)}))
    second = view.inspect_gx3_project(path=source)
    assert second["gx3_ref"] != first["gx3_ref"] and second["cpu"] == "R04CPU"
    assert view.load(gx3_ref=first["gx3_ref"]).project["cpu"] == "FX5U"
    now[0] = 11
    with pytest.raises(ToolPreconditionError, match="已过期"):
        view.load(gx3_ref=first["gx3_ref"])


def test_gx3_fbd_context_prioritizes_admitted_call_forms():
    from application.gx3_fbd_context import build_gx3_fbd_context
    from gxworks3.catalog_cache import fbd_block_catalog

    version = "1.128.0.1"
    requirement = "用条件传送、选择、限幅、断开延时和脉冲计数。"
    for cpu in ("FX5U", "R04CPU"):
        context = build_gx3_fbd_context(cpu, version, requirement)
        catalog = fbd_block_catalog(cpu, version)
        assert {block["name"]: block for block in context["blocks"]} == catalog
        assert [block["name"] for block in context["blocks"][:5]] == ["SEL", "LIMIT", "MOV", "TOF", "CTU"]
        assert catalog["SEL"]["inputs"] == [dict(name="G", type="BOOL"), dict(name="IN0", type="INT"),
                                             dict(name="IN1", type="INT")]
    unverified = build_gx3_fbd_context("FX5U", "1.135.0.1", requirement)
    assert len(unverified["blocks"]) == 45
    unavailable = build_gx3_fbd_context("R08CPU", "1.135.0.1", requirement)
    assert unavailable["blocks"] == []
    assert {item["status"] for item in unavailable["intents"]} == {"interface_unavailable"}


def test_gx3_fbd_context_ranks_new_blocks_by_process_intent():
    from application.gx3_fbd_context import build_gx3_fbd_context

    def context(requirement):
        return build_gx3_fbd_context("FX5U", "1.128.0.1", requirement)

    down = context("下降沿减计数，等于零时产生单脉冲。")
    assert [block["name"] for block in down["blocks"][:5]] == ["F_TRIG", "CTD", "EQ", "TP", "GT"]
    assert down["intents"][0]["intent"] == "count_to_zero_pulse"
    assert down["intents"][1]["blocks"] == ["F_TRIG", "CTD"]
    recipe = context("四路配方选择后条件传送")
    assert recipe["blocks"][0]["name"] == "MUX"
    assert recipe["blocks"][0]["input_variants"]["counts"] == list(range(2, 29))
    assert "从 0 开始" in recipe["intents"][0]["conditions"]
    scale = context("区间比较，模拟量线性换算和四则运算")
    assert set(block["name"] for block in scale["blocks"][:8]) == {"GE", "LE", "GT", "LT", "ADD", "SUB", "MUL", "DIV"}


def test_gx3_fbd_unpowered_contact_reports_rail_at_the_root():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    ctx = build_gx3_fbd_context("FX5U", "1.128.0.1", "启动触点驱动输出")
    assert "leftPowerRail" in ctx["authoring_rules"][0]
    assert ctx["declaration_support"]["new_local_labels"] == "offline_scalar_in_registered_group"
    nodes = [dict(key="start", kind="contact", symbol="X0"), dict(key="run", kind="coil", symbol="Y0")]
    links = [dict(source=dict(node="start"), target=dict(node="run"))]
    candidate = dict(networks=[dict(nodes=nodes, connections=links)])
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert (issue["code"], issue["path"]) == ("FBD_LD_ROOT_UNPOWERED", "networks[0].nodes[0]")
    nodes.append(dict(key="rail", kind="leftPowerRail"))
    links.append(dict(source=dict(node="rail"), target=dict(node="start")))
    assert lint_gx3_fbd_candidate(candidate, ctx) == []


def test_gx3_fbd_lint_requires_wired_physical_io_instead_of_an_alias_comment():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    ctx = build_gx3_fbd_context("FX5U", "1.128.0.1", "X0 接通时使能条件传送")
    nodes = [dict(key="rail", kind="leftPowerRail"), dict(key="enable", kind="contact", symbol="bEnable"),
             dict(key="output", kind="coil", symbol="Y0")]
    links = [dict(source=dict(node="rail"), target=dict(node="enable")),
             dict(source=dict(node="enable"), target=dict(node="output"))]
    candidate = dict(networks=[dict(nodes=nodes, connections=links)],
                     global_labels=[dict(name="bEnable", data_type="BOOL", comment="使能 X0")])
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert issue["code"] == "FBD_ADDRESS_IN_LABEL_COMMENT"
    assert issue["evidence"]["addresses"] == ["X0"]
    nodes[1]["symbol"] = "X0"
    assert lint_gx3_fbd_candidate(candidate, ctx) == []


def test_gx3_fbd_lint_repairs_fx5u_integer_constants():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    ctx = build_gx3_fbd_context("FX5U", "1.128.0.1", "小于固定阈值 12")
    operand = dict(key="threshold", kind="inVariable", symbol="INT#12")
    candidate = dict(networks=[dict(nodes=[operand], connections=[])])
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert issue["code"] == "FBD_INT_LITERAL_SYNTAX" and "K12" in issue["repair"]
    operand["symbol"] = "K12"
    assert lint_gx3_fbd_candidate(candidate, ctx) == []


def test_fbd_wiring_uses_declared_int_pin_and_preserves_ambiguous_values():
    from application.gx3_fbd_context import build_gx3_fbd_context, normalize_fbd_wiring

    context = build_gx3_fbd_context("FX5U", "1.128.0.1", "比较")
    source = dict(key="n", kind="inVariable", symbol="INT#+12")
    target = dict(key="cmp", kind="block", type_name="EQ")
    edge = dict(source=dict(node="n"), target=dict(node="cmp", port="in1"))
    candidate = dict(networks=[dict(nodes=[source, target], connections=[edge])])
    fixed, changes = normalize_fbd_wiring(candidate, context)
    assert len(changes) == 2 and source["symbol"] == "INT#+12" and edge["target"]["port"] == "in1"
    assert fixed["networks"][0]["nodes"][0]["symbol"] == "K12"
    assert fixed["networks"][0]["connections"][0]["target"]["port"] == "IN1"
    for symbol, port in (("INT#32768", "IN1"), ("INT#12", "missing"), ("DINT#12", "IN1")):
        source["symbol"], edge["target"]["port"] = symbol, port
        assert normalize_fbd_wiring(candidate, context) == (candidate, [])


def test_gx3_fbd_lint_checks_mux_arity_and_pin_types():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    ctx = build_gx3_fbd_context("R04CPU", "1.128.0.1", "三路选择与相等比较")
    mux = dict(key="select", kind="block", type_name="MUX", input_count=3)
    nodes = [
        mux, dict(key="equal", kind="block", type_name="EQ"),
        dict(key="selector", kind="inVariable", symbol="myIndex"),
        dict(key="data", kind="inVariable", symbol="D10"),
        dict(key="result", kind="outVariable", symbol="D20"),
    ]
    connections = [
        dict(source=dict(node="selector"), target=dict(node="select", port="K")),
        dict(source=dict(node="data"), target=dict(node="select", port="IN2")),
        dict(source=dict(node="select", port="MUX"), target=dict(node="equal", port="IN1")),
        dict(source=dict(node="equal", port="EQ"), target=dict(node="result")),
    ]
    declarations = [dict(name="myIndex", data_type="UINT")]
    candidate = dict(networks=[dict(nodes=nodes, connections=connections)], local_labels=declarations)
    issues = lint_gx3_fbd_candidate(candidate, ctx)
    assert [issue["code"] for issue in issues] == ["FBD_PORT_TYPE_MISMATCH", "FBD_PORT_TYPE_MISMATCH"]
    assert issues[0]["path"] == "networks[0].connections[0]"
    assert issues[0]["evidence"]["expected"] == "INT"
    assert "BOOL" in issues[1]["repair"]
    declarations[0]["data_type"] = "INT"
    nodes[-1]["symbol"] = "D20.1"
    assert lint_gx3_fbd_candidate(candidate, ctx) == []
    mux["input_count"] = 2
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert issue["code"] == "FBD_UNKNOWN_PORT"
    assert issue["evidence"]["allowed"] == ["K", "IN0", "IN1"]
    mux["input_count"] = 29
    issue, *_ = lint_gx3_fbd_candidate(candidate, ctx)
    assert issue["code"] == "FBD_INPUT_COUNT_UNAVAILABLE"
    mux["input_count"] = 3
    nodes.append(dict(key="rail", kind="leftPowerRail"))
    connections.append(dict(source=dict(node="rail"), target=dict(node="data")))
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert (issue["code"], issue["path"]) == ("FBD_INVALID_SIGNAL_DIRECTION", "networks[0].connections[4].target")


def test_gx3_lint_checks_explicit_wide_numeric_signature():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    ctx = build_gx3_fbd_context("R04CPU", "1.128.0.1", "模拟量 REAL 换算与限幅")
    nodes = [dict(key="raw", kind="inVariable", symbol="D0"),
             dict(key="mul", kind="block", type_name="MUL", data_type="REAL"),
             dict(key="result", kind="outVariable", symbol="scaledValue")]
    wires = [dict(source=dict(node="raw"), target=dict(node="mul", port=pin)) for pin in ("IN1", "IN2")]
    wires.append(dict(source=dict(node="mul", port="MUL"), target=dict(node="result")))
    candidate = dict(networks=[dict(nodes=nodes, connections=wires)],
                     global_labels=[dict(name="scaledValue", data_type="REAL", device="D10")])
    issue, = lint_gx3_fbd_candidate(candidate, ctx)
    assert issue["code"] == "FBD_WIDE_TYPE_NEEDS_TYPED_INPUT"
    nodes[0]["symbol"] = "rawValue"
    candidate["local_labels"] = [dict(name="rawValue", data_type="DINT")]
    assert {item["code"] for item in lint_gx3_fbd_candidate(candidate, ctx)} == {
        "FBD_PORT_TYPE_MISMATCH", "FBD_WIDE_TYPE_NEEDS_TYPED_INPUT",
    }
    candidate["local_labels"][0]["data_type"] = "REAL"
    assert lint_gx3_fbd_candidate(candidate, ctx) == []


def test_gx3_fbd_context_saved_fb_uses_observed_pins():
    from application.gx3_fbd_context import build_gx3_fbd_context

    rows = [dict(RowID=-1, name="iSaved", type_code=None),
            {"RowID": 1, "name": "Request", "type_code": 1, "type": "BOOL", "class": "VAR_INPUT"},
            {"RowID": 2, "name": "Value", "type_code": 4, "type": "INT", "class": "VAR_OUTPUT"},
            {"RowID": 3, "name": "State", "type_code": 1, "type": "BOOL", "class": "VAR"}]
    project = dict(labels={"groups": {1: dict(LabelID=1, scope="function_block", rows=rows)}},
                   sources=[dict(language="ST", kind="FUNCTION_BLOCK", name="iSaved")])
    context = build_gx3_fbd_context("FX5U", "1.128.0.1", "复用 iSaved", project)
    assert context["blocks"][0] == dict(name="iSaved", source="saved_st_fb", requires_instance=True,
                                        inputs=[dict(name="Request", type="BOOL")],
                                        outputs=[dict(name="Value", type="INT")])


def test_gx3_fbd_lint_blocks_one_off_wrapper_and_checks_explicit_reuse():
    from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate

    pou = dict(name="iBlend", pou_type="function_block", st_text="ResultValue := InputValue;", local_labels=[
        {"name": "InputValue", "data_type": "INT", "class": "VAR_INPUT"},
        {"name": "ResultValue", "data_type": "INT", "class": "VAR_OUTPUT"},
    ])
    context = build_gx3_fbd_context("FX5U", "1.128.0.1", "用条件传送")
    calls = [dict(key=f"blend{index}", kind="block", type_name="iBlend", instance_name=f"Blend{index}")
             for index in range(3)]
    candidate = dict(networks=[dict(nodes=calls[:1], connections=[])], new_pous=[pou])
    issue, = lint_gx3_fbd_candidate(candidate, context)
    assert (issue["code"], issue["severity"]) == ("FBD_ONE_OFF_ST_WRAPPER", "error")
    assert issue["evidence"]["candidate_blocks"] == ["MOV"]

    requirement = dict(type_name="iBlend", min_instances=3, visible_blocks=["TON"],
                       protection_symbols=["X0"], output_symbols=["Y0"])
    codes = {row["code"] for row in lint_gx3_fbd_candidate(candidate, context, reuse_requirements=[requirement])}
    assert codes == {"FBD_REUSE_INSTANCE_COUNT", "FBD_REUSE_PRIVATE_STATE", "FBD_REUSE_VISIBLE_BLOCK",
                     "FBD_REUSE_VISIBLE_PROTECTION", "FBD_REUSE_VISIBLE_OUTPUT"}
    nodes = [*calls, dict(key="protect", kind="inVariable", symbol="X0"),
             dict(key="preset", kind="inVariable", symbol="T#1s"),
             dict(key="delay", kind="block", type_name="TON", instance_name="Timer01"),
             dict(key="output", kind="outVariable", symbol="Y0")]
    connections = [dict(source=dict(node="protect"), target=dict(node="delay", port="IN")),
                   dict(source=dict(node="preset"), target=dict(node="delay", port="PT")),
                   dict(source=dict(node="delay", port="Q"), target=dict(node="output"))]
    candidate["networks"] = [dict(nodes=nodes, connections=connections)]
    issue, = lint_gx3_fbd_candidate(candidate, context, reuse_requirements=[requirement])
    assert (issue["code"], issue["severity"]) == ("FBD_REUSE_PRIVATE_STATE", "warning")
    nodes[1]["instance_name"] = nodes[0]["instance_name"].lower()
    assert any(row["code"] == "FBD_REUSE_INSTANCE_COUNT"
               for row in lint_gx3_fbd_candidate(candidate, context, reuse_requirements=[requirement]))

    explicit = build_gx3_fbd_context("FX5U", "1.128.0.1", "复用三个独立 FB 实例，外部保护、TON 和输出在主图可见。")
    nodes[1]["instance_name"] = "Blend1"
    omitted, = lint_gx3_fbd_candidate(candidate, explicit)
    assert omitted["code"] == "FBD_REUSE_REQUIREMENTS_MISSING" and omitted["evidence"]["min_instances"] == 3
    lowered, *_ = lint_gx3_fbd_candidate(candidate, explicit, reuse_requirements=[dict(requirement, min_instances=2)])
    assert lowered["code"] == "FBD_REUSE_REQUIREMENTS_MISSING"
    accepted, = lint_gx3_fbd_candidate(candidate, explicit,
                                       reuse_requirements=[dict(requirement, visible_blocks=["Timer01"])])
    assert accepted["severity"] == "warning"

    candidate["local_labels"] = [dict(name="presetCount", data_type="INT")]
    next(node for node in nodes if node["key"] == "preset")["symbol"] = "presetCount"
    issues = lint_gx3_fbd_candidate(candidate, explicit, reuse_requirements=[requirement])
    mismatch, = [row for row in issues if row["code"] == "FBD_PORT_TYPE_MISMATCH"]
    assert (mismatch["evidence"]["actual"], mismatch["evidence"]["expected"]) == ("INT", "TIME")


def test_gx3_fbd_lint_scopes_an_existing_canvas_symbol_edit():
    from application.gx3_fbd_context import lint_gx3_fbd_candidate

    nodes = [dict(local_id="1", kind="block", type_name="UnknownLegacy", instance_name="Unknown01"),
             dict(local_id="2", kind="outVariable", symbol="Y1")]
    connections = [dict(source=dict(node="1", port="Q"), target=dict(node="2"))]
    context = dict(target=dict(nodes=nodes, connections=connections))
    candidate = dict(symbol_edits=[dict(node="2", symbol="Y0")])
    assert lint_gx3_fbd_candidate(candidate, context, reuse_requirements=[dict(output_symbols=["Y0"])]) == []
