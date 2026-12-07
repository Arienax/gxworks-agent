# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Read-only GX3 cases through the registry, runtime, MCP adapter and SDK server."""
import base64
import json
from uuid import UUID

import pytest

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
