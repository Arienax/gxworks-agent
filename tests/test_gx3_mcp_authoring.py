# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""GX3 authoring through the MCP SDK with clean-room projects and native receipts."""
import base64
import json
from types import SimpleNamespace
from uuid import UUID

import pytest

pytest.importorskip("mcp")
import anyio
from jsonschema import Draft202012Validator
from mcp import Client

from agent_runtime.messages import ToolCall
from agent_runtime.plc_tools import DISCOVERY_TOOL_NAMES, READ_ONLY_TOOL_NAMES, SAFE_TOOL_NAMES, build_tool_context
from agent_runtime.runtime import build_default_tool_runtime
from agent_runtime.tool_policy import GX3_AUTHORING_TOOL_NAMES, GX3_LOCAL_TOOL_NAMES, GX3_SCENARIO_TOOL
from application.engineering_session import EngineeringSession
from gx3.container import read_container, read_database
from gx3.ld_builder import build_ld_rungs
from gx3.models import GX3FormatError
from gx3.native_support import PROTECTED_DEFAULT_CPUS
from gx3.offline_project import read_gx3_project
from gx3.writer import edit_device_comments, seed_empty_st_block
from gxworks3.adapter import (ColdReopenReceipt, CommentVisibilityReceipt, CompileAndReopenReceipt,
                              CompileReceipt, CreateReceipt, GxWorks3Adapter, GxWorks3Error, WorkerReceipt)
from integrations.mcp.server import create_local_server
from integrations.mcp.service_client import ServiceMCPToolAdapter
from tests.test_gx3_ld_builder import blank_ladder, contact, group, output, rung
from tests.test_gx3_mcp import _server
from tests.test_gx3_offline import (COMMENT_MEMBER, COMMENT_SCHEMA, FBD_MEMBER, FBD_SCHEMA, INLINE, LD_MEMBER,
                                   RUNG, ST, ST_MEMBER, archive, config, db, synthetic)


def _raw(tmp_path, *, empty=False, fx5=False):
    path = synthetic(tmp_path / "inputs", **({"unit": "FX5U", "unit_id": 528} if fx5 else {}))
    if not empty:
        return path.read_bytes()
    members = dict(read_container(path).members)
    del members[LD_MEMBER]
    del members[COMMENT_MEMBER]
    members[ST_MEMBER] = db(tmp_path, "empty-st", "CREATE TABLE StBlocks(id TEXT PRIMARY KEY, pos REAL, data TEXT)", [])
    return archive(members)


@pytest.mark.parametrize("cpu", sorted(PROTECTED_DEFAULT_CPUS))
def test_create_native_protected_blank_preserves_the_container(tmp_path, monkeypatch, cpu):
    from time import monotonic
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    data = bytearray(archive({"Config.xml": b"protected GX3 member"}))
    data[6] |= 1
    inspection = GX3Inspection(monotonic, 60)
    authoring = GX3Authoring(inspection)
    calls = []

    def create(self, plc_model, language, destination):
        calls.append(language)
        destination.write_bytes(data)
        return CreateReceipt("passed", None, plc_model, language)

    monkeypatch.setattr(GxWorks3Adapter, "create_gx3_project", create)
    for language in ("ladder", "st", "fbd"):
        path = tmp_path / f"{language}.gx3"
        reply = authoring.create_gx3_project(plc_model=cpu, language=language, output_path=str(path))
        assert reply["status"] == "passed" and reply["gx3_ref"] is None
        assert reply["compile_state"] == "unavailable" and path.read_bytes() == data
        assert inspection.inspect_gx3_project(path=str(path))["status"] == "protected"
    denied = tmp_path / "with_st.gx3"
    result = authoring.create_gx3_project(plc_model=cpu, output_path=str(denied), initial_st_text="M0 := TRUE;")
    assert result["code"] == "GX3_PROTECTED" and not denied.exists()
    assert calls == ["ladder", "st", "fbd"]


def _run(tmp_path, exercise):
    async def run():
        session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
        try:
            async with Client(create_local_server(session)) as client:
                assert not session.project_id
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}

                async def call(name, **arguments):
                    result = await client.call_tool(name, arguments)
                    text = result.content[0].text
                    assert len(text.encode("utf-8")) < 8000
                    envelope = json.loads(text)
                    assert envelope == result.structured_content
                    Draft202012Validator(tools[name].output_schema).validate(envelope)
                    return envelope["data"] if envelope["ok"] else envelope["error"]

                await exercise(client, call, tools)
                assert not session.project_id
        finally:
            session.close()
    anyio.run(run)


@pytest.fixture(autouse=True)
def _native_lock_directory(monkeypatch, tmp_path):
    monkeypatch.setattr("shared.paths.local_data_dir", lambda: tmp_path / "native-state")


def _mock_create(monkeypatch, raw):
    def create(self, plc_model, language, output_path, *, device_comments=None):
        result = raw
        if device_comments:
            members = dict(read_container(raw).members)
            members.setdefault("_Project.txc", b"synthetic native registration")
            members[COMMENT_MEMBER] = db(output_path.parent, "native-comments", COMMENT_SCHEMA)
            result = edit_device_comments(archive(members), device_comments, comment_number=7).raw
        output_path.write_bytes(result)
        return CreateReceipt("passed", cpu=plc_model, language=language)
    monkeypatch.setattr(GxWorks3Adapter, "create_gx3_project", create)


def _mock_compile(monkeypatch, *, errors=0, warnings=0, check_warnings=0, cold_pass=True, receipt_status=None):
    def compile(self, source_path, *, save_output_path, export_xml, timeout, check_program,
                expected_comments, comment_context):
        assert source_path.is_file()
        if save_output_path:
            # A partial native file must stay private if any required stage fails.
            save_output_path.write_bytes(source_path.read_bytes())
        complete = not errors and cold_pass
        count = len(expected_comments or {})
        visibility = (CommentVisibilityReceipt("verified", count, count, count) if complete and count
                      else CommentVisibilityReceipt())
        return CompileAndReopenReceipt(receipt_status or ("passed" if complete else "failed"),
            None if complete else "compile_failed" if errors else "cold_verification_failed",
            CompileReceipt("failed" if errors else "passed", compiled_before=False, compiled_after=not errors,
                           errors=errors, warnings=warnings, check_warnings=check_warnings if check_program else 0,
                           check_program=check_program),
            cold_reopen=ColdReopenReceipt("passed" if complete else "failed", compiled=complete, cpu="R04CPU",
                                          pous=("ProgPou",), comment_visibility=visibility))
    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", compile)


def test_authoring_schemas_modes_and_diagnostics(tmp_path):
    async def exercise(client, call, tools):
        names = set(GX3_AUTHORING_TOOL_NAMES)
        assert names <= set(SAFE_TOOL_NAMES) & DISCOVERY_TOOL_NAMES
        read_tools = {"validate_gx3_st", "validate_gx3_ladder", "get_gx3_fbd_context"}
        assert names & READ_ONLY_TOOL_NAMES == read_tools
        for name in names:
            tool = tools[name]
            Draft202012Validator.check_schema(tool.input_schema)
            Draft202012Validator.check_schema(tool.output_schema)
            assert tool.annotations.read_only_hint is (name in read_tools)
            assert tool.annotations.destructive_hint is False
        invalid = await call("validate_gx3_st", plc_model="FX5U", st_text="M0 := M8000;" * 130,
                             source_plc_model="FX3U")
        assert invalid["status"] == "failed" and invalid["error_count"] == 130 and invalid["truncated"]
        finding = invalid["diagnostics"][0]
        assert (finding["line"], finding["column"]) == (1, 7)
        assert finding["code"] == "GX3_DEVICE_UNAVAILABLE" and "SM400" in finding["suggestion"]
        assert finding["manual_ref"] and invalid["migration_findings"][0]["manual_ref"]
        converted = await call("validate_gx3_st", plc_model="FX5U", st_text="""
PROGRAM Main
VAR
  wordValue : WORD;
  intValue : INT;
  realValue : REAL;
  timer : TON;
  done : BOOL;
END_VAR
wordValue := wordValue + intValue;
realValue := INT_TO_REAL(intValue);
timer(IN := TRUE, PT := T#1s, Q := done);
END_PROGRAM""")
        assert converted["error_count"] == converted["warning_count"] == 1, converted
        assert [row["code"] for row in converted["diagnostics"]] == ["GX3_MIXED_WORD_INT", "GX3_FB_OUTPUT_ASSOCIATION"]
        assert "=>" in converted["diagnostics"][1]["suggestion"]
        assert (await call("validate_gx3_st", plc_model="FX3U", st_text="M0 := X0;"))["code"] == "GX3_CPU_REQUIRED"
        assert (await call("validate_gx3_st", plc_model="R04CPU", st_text="M0 := LST0;",
                           device_points={"LST": 100}))["unverified_count"] == 1
        project = tmp_path / "labeled.gx3"
        project.write_bytes(_raw(tmp_path))
        bound = await call("validate_gx3_st", plc_model="R04CPU", st_text="outputWord := WORD#1;", path=str(project))
        assert bound["status"] == "passed", bound
        async with Client(_server()) as restricted:
            listed = {tool.name for tool in (await restricted.list_tools()).tools}
            assert read_tools <= listed and not listed.intersection(GX3_LOCAL_TOOL_NAMES)

    _run(tmp_path, exercise)
    runtime = build_default_tool_runtime()
    # Direct HTTP/service registry calls cannot acquire the local output permission.
    result = runtime.invoke(ToolCall("service", "create_gx3_project", dict(plc_model="FX5U",
        output_path=str(tmp_path / "forbidden.gx3"))), build_tool_context({}))
    assert result.data["error"]["code"] == "PERMISSION_DENIED"
    fake_service = SimpleNamespace(list_tools=runtime.list_tools)
    service = ServiceMCPToolAdapter(fake_service, "test-project")
    assert not {tool.name for tool in service.list_tools()}.intersection(GX3_LOCAL_TOOL_NAMES)
    assert service.call_tool("create_gx3_project", {}, "service").is_error


@pytest.mark.parametrize("version", ["1.128.0.1", "1.130.0.1"])
def test_fbd_mcp_preflight_cold_layout_and_existing_symbol_edit(tmp_path, monkeypatch, version):
    blank = archive({"Config.xml": config(), FBD_MEMBER: db(tmp_path, "native-fbd", FBD_SCHEMA)})
    destination = tmp_path / "compiled.gx3"
    edited = tmp_path / "edited.gx3"
    failure = tmp_path / "failed.gx3"
    _mock_create(monkeypatch, blank)
    installation = SimpleNamespace(executable_version=version)
    monkeypatch.setattr("gxworks3.finder.find_gxworks3", lambda: installation)
    monkeypatch.setattr(GxWorks3Adapter, "_installation", lambda self: installation)
    cold_ok = True

    def compile(self, source_path, *, save_output_path, timeout, export_xml, check_program, before_publish,
                include_pou_download_metadata):
        assert check_program and export_xml and not include_pou_download_metadata
        assert save_output_path.parent != tmp_path
        warm, cold = [WorkerReceipt(phase, pid, 0, 0, None, None) for phase, pid in (("compile", 1), ("reopen", 2))]
        receipt = CompileAndReopenReceipt(
            "passed", compile=CompileReceipt("passed", compiled_after=True, errors=0, warnings=0,
                                             check_warnings=0 if cold_ok else 1, check_program=True),
            cold_reopen=ColdReopenReceipt("passed", compiled=True, cpu="FX5U", worker=cold), worker=warm)
        save_output_path.write_bytes(source_path.read_bytes())
        if not before_publish(save_output_path, receipt):
            return CompileAndReopenReceipt("failed", "cold_verification_failed", compile=receipt.compile,
                                           cold_reopen=receipt.cold_reopen, worker=warm)
        return receipt

    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", compile)
    requirement = "常闭 X0 控制 Y0。"
    candidate = {"networks": [{"nodes": [
        {"key": "rail", "kind": "leftPowerRail"}, {"key": "sensor", "kind": "contact", "symbol": "X0", "negated": True},
        {"key": "output", "kind": "coil", "symbol": "Y0"},
    ], "connections": [
        {"source": {"node": "rail"}, "target": {"node": "sensor"}},
        {"source": {"node": "sensor"}, "target": {"node": "output"}},
    ]}]}

    async def exercise(client, call, tools):
        nonlocal cold_ok
        context = await call("get_gx3_fbd_context", plc_model="FX5U", requirement=requirement)
        assert context["status"] == "ready" and context["target"]["program"] == "ProgPou"
        assert context["version"] == context["context"]["cpu_capability"]["version"] == version
        assert context["context"]["blocks"]
        chosen = await call("get_gx3_fbd_context", plc_model="FX5U", requirement=requirement,
                            block_names=["ton", "unknown_fb"])
        assert [item["name"] for item in chosen["context"]["blocks"]] == ["TON"]
        assert chosen["context"]["next_block_offset"] is None
        assert chosen["context"]["missing_block_names"] == ["unknown_fb"]
        repair = await call("author_gx3_fbd", plc_model="FX5U", requirement=requirement,
                            candidate={"networks": []}, output_path=str(failure))
        assert repair["status"] == "needs_repair" and repair["diagnostics"][0]["repair"] and not failure.exists()
        cold_ok = False
        rejected = await call("author_gx3_fbd", plc_model="FX5U", requirement=requirement,
                              candidate=candidate, output_path=str(failure))
        assert rejected["status"] == "failed" and not rejected["comparison"]["rebuilt"] and not failure.exists()
        cold_ok = True
        result = await call("author_gx3_fbd", plc_model="FX5U", requirement=requirement,
                            candidate=candidate, output_path=str(destination))
        assert result["status"] == "passed" and destination.is_file(), result
        assert result["version"] == version
        assert result["comparison"]["independent_cold_process"] and result["topology"]["wire_routes_match"]
        assert result["layout_metrics"]["wire_node_collisions"] == 0
        observed = await call("read_gx3_source", gx3_ref=result["gx3_ref"], source=result["source_id"], kind="fbd")
        sheet = observed["items"][0]
        node = next(node for node in sheet["nodes"] if node["kind"] == "contact")
        assert node["position"] and node["ports"] and node["negated"]
        assert all(wire["positions"][0] == wire["target_anchor"] for wire in sheet["edges"])
        updated = await call("author_gx3_fbd", path=str(destination), plc_model="FX5U", requirement="把 X0 改到 X1。",
                             candidate={"symbol_edits": [{"node": node["local_id"], "symbol": "X1"}]},
                             output_path=str(edited))
        assert updated.get("status") == "passed" and updated["topology"]["symbol_edits_match"], updated
        assert updated["topology"]["retained_node_count"] == 2

    _run(tmp_path, exercise)


def test_simulator_scenario_local_schema_and_result(tmp_path, monkeypatch):
    from gxworks3.adapter import SimulatorDiagnostics, SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    path = tmp_path / "simulation.gx3"
    _, built = build_ld_rungs([
        rung(group("series", contact("XB"), contact("X1")), output("OUT", "Y9")),
        rung(contact("X2"), output("OUT", "YA")),
    ], plc_model="R04CPU")
    members = dict(read_container(blank_ladder(tmp_path, cpu="R04CPU")).members)
    members[LD_MEMBER] = db(tmp_path, "translated-ld",
        "CREATE TABLE LadderBlocks(id TEXT, pos REAL, blocktype INTEGER, data TEXT, "
        "rowsize INTEGER, translated INTEGER, ConvTarget INTEGER)", [
        ("INSERT INTO LadderBlocks VALUES (?, ?, 0, ?, 1, 1, 0)",
         [(f"_guid/{UUID(int=index)}", index, item.data) for index, item in enumerate(built, 1)])])
    path.write_bytes(archive(members))
    original = path.read_bytes()
    steps = [{"label": "observe", "writes": {"xb": True, "X001": 1}, "reads": ["Y9"], "expect": {"Y9": True}},
             {"writes": {"XB": False}}]
    diagnostics = SimulatorDiagnostics(0, 0, 0, 8)
    result = SimulatorScenarioReceipt("failed", "assertion_mismatch",
        SimulationReceipt("failed", "assertion_mismatch", active=True, stopped=True, diagnostics=diagnostics),
        steps=(SimulatorScenarioStepReceipt(0, "observe", False, {"Y9": 0},
               {"Y9": {"expected": 1, "actual": 0}}, diagnostics),
               SimulatorScenarioStepReceipt(1, None, True, {}, {}, diagnostics)),
        completed_writes=({"XB": 1, "X1": 1}, {"XB": 0}))
    seen = []

    def scenario(self, source, inputs, *, plc_model, timeout):
        seen.append((source, inputs, plc_model, timeout))
        return result

    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", scenario)

    async def exercise(client, call, tools):
        tool = tools[GX3_SCENARIO_TOOL]
        Draft202012Validator.check_schema(tool.input_schema)
        Draft202012Validator.check_schema(tool.output_schema)
        assert tool.input_schema["properties"]["timeout"] == {
            "type": "integer", "minimum": 15, "maximum": 300, "default": 180,
        }
        assert not tool.annotations.read_only_hint and not tool.annotations.destructive_hint
        from agent_runtime.tool_policy import SAFE_TOOL_NAMES
        from application.context_units import RESTORE_TOOL
        from application.engineering_session import SESSION_TOOL_NAMES

        assert set(tools) == {*SAFE_TOOL_NAMES, *SESSION_TOOL_NAMES, RESTORE_TOOL}
        project = await call("inspect_gx3_project", path=str(path))
        reply = await call(GX3_SCENARIO_TOOL, gx3_ref=project["gx3_ref"], steps=steps, timeout=45)
        assert reply["code"] == "assertion_mismatch" and reply["passed"] is False
        assert reply["simulation"]["stopped"] and reply["failed_step"] is None
        assert reply["steps"][0]["mismatches"] == {"Y9": {"expected": 1, "actual": 0}}
        coverage = reply["coverage"]
        assert {key: value for key, value in coverage.items() if key != "coverage_warnings"} == {
            "exercised_inputs": ["XB"], "constant_inputs": ["X1"],
            "unexercised_inputs": ["X2"], "unexercised_outputs": ["YA"],
        }
        assert any("X1" in warning for warning in coverage["coverage_warnings"])
        assert any("X2" in warning for warning in coverage["coverage_warnings"])
        assert (await call(GX3_SCENARIO_TOOL, path=str(path), steps=steps))["simulation"]["stopped"]
        assert (await call(GX3_SCENARIO_TOOL, path=str(path), steps=steps, timeout=300))["simulation"]["stopped"]
        async with Client(_server()) as restricted:
            assert GX3_SCENARIO_TOOL not in {tool.name for tool in (await restricted.list_tools()).tools}

    _run(tmp_path, exercise)
    assert seen == [(original, steps, "R04CPU", timeout) for timeout in (45, 180, 300)]
    assert path.read_bytes() == original
    runtime = build_default_tool_runtime()
    denied = runtime.invoke(ToolCall("service", GX3_SCENARIO_TOOL, dict(path=str(path), steps=steps)),
                            build_tool_context({}))
    assert denied.data["error"]["code"] == "PERMISSION_DENIED"
    service = ServiceMCPToolAdapter(SimpleNamespace(list_tools=runtime.list_tools), "test-project")
    assert GX3_SCENARIO_TOOL not in {tool.name for tool in service.list_tools()}
    assert service.call_tool(GX3_SCENARIO_TOOL, {}, "service").is_error


def test_seed_inserts_only_the_empty_layout(tmp_path):
    raw = _raw(tmp_path, empty=True, fx5=True)
    seeded, guid = seed_empty_st_block(raw)
    assert UUID(guid).version == 4 and seeded.changed_member == ST_MEMBER
    with read_database(read_container(seeded.raw).members[ST_MEMBER], ST_MEMBER) as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM StBlocks")] == [("_guid/" + guid, 1.0, "")]
    unchanged, existing = seed_empty_st_block(seeded.raw)
    assert unchanged.raw == seeded.raw and existing == guid
    members = dict(read_container(raw).members)
    members[ST_MEMBER] = db(tmp_path, "extra", "CREATE TABLE StBlocks(id TEXT, pos REAL, data TEXT, other TEXT)", [])
    with pytest.raises(GX3FormatError, match="Unexpected StBlocks columns"):
        seed_empty_st_block(archive(members))


def test_create_st_with_initial_body_comments_and_compile(tmp_path, monkeypatch):
    _mock_create(monkeypatch, _raw(tmp_path, empty=True, fx5=True))
    _mock_compile(monkeypatch, check_warnings=1)
    output = tmp_path / "created.gx3"
    source = "M0 := SM400;"

    async def exercise(client, call, tools):
        sfc = await call("create_gx3_project", plc_model="FX5U", language="sfc", output_path=str(output))
        assert sfc["code"] == "unsupported_headless_sfc" and not output.exists()
        rejected = await call("create_gx3_project", plc_model="FX5U", output_path=str(output), initial_st_text="M0 := M8000;")
        assert rejected["code"] == "GX3_STATIC_ERRORS" and rejected["static_check"]["error_count"] == 1 and not output.exists()
        created = await call("create_gx3_project", plc_model="FX5U", output_path=str(output), initial_st_text=source,
                             device_comments={"M0": "启动"}, compile_after_create=True)
        assert created["status"] == "passed" and created["compile_state"] == "compiled"
        assert created["comment_registration"] == "native_registered"
        assert (created["rung_comment_count"], created["device_comment_count"]) == (0, 1)
        assert created["compile"]["compile"]["check_program_enabled"] is True
        assert any("1 条 check_warnings" in item for item in created["evidence_boundary"])
        assert created["compile"]["cold_reopen"]["comment_visibility"] == dict(status="verified", requested=1, read=1, matched=1)
        assert created["compile"]["cold_reopen"]["status"] == "passed" and created["static_check"]["status"] == "passed"
        assert UUID(created["st_block_id"]).version == 4 and created["st_member"] == ST_MEMBER
        read = await call("read_gx3_source", gx3_ref=created["gx3_ref"], source=ST_MEMBER)
        assert read["items"][0]["source"] == source
        assert (await call("trace_gx3_device", gx3_ref=created["gx3_ref"], device="M0"))["comment"] == "启动"
        original = output.read_bytes()
        assert (await call("create_gx3_project", plc_model="FX5U", output_path=str(output)))["code"] == "GX3_OUTPUT_EXISTS"
        assert output.read_bytes() == original
    _run(tmp_path, exercise)


def test_ladder_authoring_validation_create_edit_and_compile(tmp_path, monkeypatch):
    _mock_create(monkeypatch, blank_ladder(tmp_path))
    _mock_compile(monkeypatch)
    initial = tmp_path / "original-ld.gx3"
    edited = tmp_path / "edited-ld.gx3"
    compiled = tmp_path / "compiled-ld.gx3"
    start = dict(conditions=dict(op="series", items=[
        dict(kind="nc", device="X1"), dict(kind="nc", device="X2"),
        dict(op="parallel", items=[dict(kind="no", device="X10"), dict(kind="no", device="M0")]),
    ]), outputs=[dict(op="OUT", device="M0"), dict(op="OUT", device="Y10")])
    bad = dict(start, conditions=dict(kind="no", device="X8"))
    extra = dict(outputs=[dict(op="MOV", args=[2, "D0"])], comment="初始化")

    async def exercise(client, call, tools):
        checked = await call("validate_gx3_ladder", plc_model="FX5U", rungs=[bad])
        assert checked["error_count"] == 1 and checked["diagnostics"][0]["code"] == "GX3_LD_DEVICE_RADIX"
        created = await call("create_gx3_project", plc_model="FX5U", language="ladder", output_path=str(initial),
                             initial_rungs=[bad])
        assert created["code"] == "GX3_STATIC_ERRORS" and not initial.exists()
        created = await call("create_gx3_project", plc_model="FX5U", language="ladder", output_path=str(initial),
                             initial_rungs=[start], device_comments={"X10": "启动", "Y10": "运行输出",
                                            "X1": "停止按钮", "X2": "急停反馈", "M0": "运行自锁"},
                             compile_after_create=True)
        assert created["compile_state"] == "compiled" and created["ld_member"] == LD_MEMBER
        assert created["ladder_static_check"]["status"] == "passed"
        assert (created["rung_comment_count"], created["device_comment_count"]) == (0, 5)
        assert "comment_warnings" not in created
        original = initial.read_bytes()
        denied = await call("edit_gx3_project", gx3_ref=created["gx3_ref"], output_path=str(edited),
                            ld_rungs=dict(rungs=[bad]), allow_static_errors=True)
        assert denied["code"] == "GX3_STATIC_ERRORS" and not edited.exists()
        changed = await call("edit_gx3_project", gx3_ref=created["gx3_ref"], output_path=str(edited),
                             ld_rungs=dict(mode="append", rungs=[extra]), device_comments={"D0": "初始值"})
        assert changed["applied_edits"] == 2 and changed["compile_state"] == "stale"
        assert changed["comment_registration"] == "existing_registered_dc"
        assert (changed["rung_comment_count"], changed["device_comment_count"]) == (1, 6)
        assert changed["next_actions"][0]["tool"] == "compile_gx3_project"
        assert changed["ladder_static_check"]["rung_summaries"][0]["comment"] == "初始化"
        checked = await call("edit_gx3_project", gx3_ref=created["gx3_ref"], output_path=str(tmp_path / "ready.gx3"),
                             ld_rungs=dict(mode="append", rungs=[extra]), device_comments={"D0": "初始值"},
                             compile_after_edit=True, verify_output=True)
        assert checked.get("compile_state") == "compiled" and checked["compile"]["cold_reopen"]["status"] == "passed", checked
        assert checked["output_check"]["comments_checked"] == 1 and not checked["output_check"]["comment_differences"]
        assert checked["output_check"]["source_count"] > 0
        lint = await call("lint_gx3_project", gx3_ref=checked["gx3_ref"])
        assert checked["output_check"]["finding_count"] == lint["finding_count"]
        assert all(action["tool"] != "compile_gx3_project" for action in checked["next_actions"])
        result = await call("compile_gx3_project", gx3_ref=changed["gx3_ref"], save_output_path=str(compiled))
        trace = await call("trace_gx3_device", gx3_ref=result["gx3_ref"], device="Y10")
        assert trace["comment"] == "运行输出" and trace["unresolved_path_count"] == 0
        paths = trace["writers"][0]["enable_paths"][0]["condition"]["paths"]
        assert [[c["device"] for c in path["contacts"]] for path in paths] == [
            ["X1", "X2", "X10"], ["X1", "X2", "M0"]]
        assert [[c["comment"] for c in path["contacts"]] for path in paths] == [
            ["停止按钮", "急停反馈", "启动"], ["停止按钮", "急停反馈", "运行自锁"]]
        parsed = read_gx3_project(compiled)
        assert [row["kind"] for row in parsed["sources"][0]["blocks"]] == ["rung", "statement", "rung", "end"]
        read = await call("read_gx3_source", gx3_ref=result["gx3_ref"], source=LD_MEMBER)
        assert read["items"][1]["comment"] == "初始化"
        assert initial.read_bytes() == original

    _run(tmp_path, exercise)


def test_comment_warning_on_gx3_source_write_without_device_comments(tmp_path, monkeypatch):
    _mock_create(monkeypatch, blank_ladder(tmp_path))
    rung = dict(outputs=[dict(op="OUT", device="Y0")], comment="设备就绪")

    async def exercise(client, call, tools):
        created = await call("create_gx3_project", plc_model="FX5U", language="ladder",
                             output_path=str(tmp_path / "created.gx3"), initial_rungs=[rung])
        edited = await call("edit_gx3_project", gx3_ref=created["gx3_ref"],
                            output_path=str(tmp_path / "edited.gx3"), ld_rungs=dict(mode="append", rungs=[rung]))
        for reply in (created, edited):
            assert reply["status"] == "passed"
            assert (reply["rung_comment_count"], reply["device_comment_count"]) == (1, 0)
            assert "device_comments" in reply["comment_warnings"][0]

    _run(tmp_path, exercise)


def test_bodymld_native_failure_details_survive_create_and_edit_mcp(tmp_path, monkeypatch):
    from gxworks3.adapter import CallReceipt, WorkerReceipt

    base = tmp_path / "base.gx3"
    base.write_bytes(blank_ladder(tmp_path))
    _mock_create(monkeypatch, base.read_bytes())
    diff = dict(index=1, comparison="expected_vs_cold", expected="EMOV E60 D28",
                actual="EMOV E60 D30", warm_equals_cold=True)
    details = dict(instruction_count=3, native_message="ImportProjectXml returned 6403",
                   sample=[dict(index=1, instruction="EMOV E60 D28")])

    def fail(self, source, saved, ladder, **options):
        assert ladder.instructions == ("LD SM400", "EMOV E60 D28")
        if len(options["expected_comments"]):
            worker = WorkerReceipt("compile_and_verify", 1, 1, 0, "declaration_import_failed", details["native_message"],
                                   (CallReceipt("ImportProjectXml", 0, 1, 6403, {"errors": 136}),))
            return CompileAndReopenReceipt("failed", "ladder_import_failed", worker=worker,
                                           ladder_import_diagnostic=details)
        return CompileAndReopenReceipt("failed", "ladder_readback_mismatch", readback_diff=diff)

    monkeypatch.setattr(GxWorks3Adapter, "import_ladder_and_reopen", fail)

    async def exercise(client, call, tools):
        extended = [rung([], output("EMOV", 60, "D28"))]
        validated = await call("validate_gx3_ladder", plc_model="FX5U", rungs=extended)
        assert {"float_compare", "fb_call", "fun_call"} <= set(validated["body_mld_capabilities"])
        created_path = tmp_path / "created.gx3"
        result = await call("create_gx3_project", plc_model="FX5U", language="ladder", output_path=str(created_path),
                            initial_rungs=extended, device_comments={"D28": "设定温度"})
        assert result["code"] == "ladder_import_failed" and not created_path.exists()
        assert result["compile"]["xml_import"] == dict(hresult=1, return_code=6403, errors=136)
        assert result["compile"]["ladder_import_diagnostic"] == details
        edited_path = tmp_path / "edited.gx3"
        result = await call("edit_gx3_project", path=str(base), output_path=str(edited_path),
                            ld_rungs={"rungs": extended})
        assert result["code"] == "ladder_readback_mismatch" and not edited_path.exists()
        assert result["compile"]["readback_diff"] == diff

    _run(tmp_path, exercise)


def test_edit_combines_changes_and_never_publishes_an_incomplete_project(tmp_path):
    raw = _raw(tmp_path)
    source = tmp_path / "original.gx3"
    source.write_bytes(raw)
    output = tmp_path / "edited.gx3"
    changes = dict(st_edits=[{"st_text": "D0 := 2;"}],
                   inline_st_edits=[{"block_id": INLINE, "st_text": "D90 := 3;"}],
                   ld_operand_edits=[{"block_id": RUNG, "position": [0, 0], "operand_index": 0, "replacement": "X1E"}],
                   device_comments={"D0": "更新值", "Y3": "输出"})

    async def exercise(client, call, tools):
        failed = await call("edit_gx3_project", path=str(source), output_path=str(output),
                            **dict(changes, device_comments={"invalid": "oops"}))
        assert failed["code"] == "GX3_EDIT_UNSUPPORTED" and not output.exists()
        read = await call("inspect_gx3_project", data_base64=base64.b64encode(raw).decode("ascii"))
        result = await call("edit_gx3_project", gx3_ref=read["gx3_ref"], output_path=str(output), **changes)
        assert result["applied_edits"] == 5 and result["compile_state"] == "stale" and result["static_check_count"] == 2
        assert source.read_bytes() == raw and result["gx3_ref"] != read["gx3_ref"]
        assert (await call("inspect_gx3_project", path=str(output)))["compile_state"] == "stale"
        project = read_gx3_project(output)
        entries = {row["language"]: row for row in project["sources"]}
        assert entries["ST"]["blocks"][0]["source"] == "D0 := 2;"
        assert entries["LD"]["inline_st"][INLINE]["source"] == "D90 := 3;"
        assert entries["LD"]["blocks"][0]["cells"][0]["operands"][0]["device"] == "X1E"
        assert (await call("trace_gx3_device", gx3_ref=result["gx3_ref"], device="D0"))["comment"] == "更新值"
        invalid = await call("edit_gx3_project", path=str(source), output_path=str(source), **changes)
        assert invalid["code"] == "GX3_OUTPUT_EXISTS"
    _run(tmp_path, exercise)


@pytest.mark.parametrize("with_orphan", [False, True])
def test_edit_without_registered_comments_uses_native_import(tmp_path, monkeypatch, with_orphan):
    source = tmp_path / "bare.gx3"
    members = dict(read_container(blank_ladder(tmp_path)).members)
    orphan = "old_orphan_DC.db"
    extra_native = "extra_DC.db"
    if with_orphan:
        members[orphan] = db(tmp_path, "orphan", COMMENT_SCHEMA.split("CREATE TABLE DEVICE_COMPINFO")[0])
    source.write_bytes(archive(members))
    original = source.read_bytes()
    output = tmp_path / "updated.gx3"
    calls = []

    def import_comments(self, source_path, output_path, *, plc_model, device_comments):
        assert source_path.read_bytes() == original
        calls.append((plc_model, device_comments))
        if len(calls) == 1:
            raise GxWorks3Error("installation_unavailable", "GX Works3 is unavailable")
        members = dict(read_container(source_path).members)
        members["_Project.txc"] = b"synthetic native registration"
        members[COMMENT_MEMBER] = db(output_path.parent, "native-import", COMMENT_SCHEMA)
        if with_orphan:
            members[extra_native] = db(output_path.parent, "native-extra", COMMENT_SCHEMA)
        output_path.write_bytes(edit_device_comments(archive(members), device_comments, member=COMMENT_MEMBER).raw)

    monkeypatch.setattr(GxWorks3Adapter, "import_device_comments", import_comments)

    async def exercise(client, call, tools):
        args = dict(path=str(source), output_path=str(output), device_comments={"x010": "远程启动"})
        unavailable = await call("edit_gx3_project", **args)
        assert unavailable["code"] == "GXWORKS3_UNAVAILABLE" and not output.exists()
        edited = await call("edit_gx3_project", **args)
        assert edited["status"] == "passed"
        assert edited["comment_registration"] == "native_registered"
        changes = {COMMENT_MEMBER, "_Project.txc"} | ({orphan, extra_native} if with_orphan else set())
        assert set(edited["changed_members"]) == changes
        assert set(read_container(output).with_suffix("_DC.db")) == changes - {"_Project.txc", orphan}
        trace = await call("trace_gx3_device", path=str(output), device="X10")
        assert trace["comment"] == "远程启动"
        assert all("非原生结构" not in item for item in trace["evidence_boundary"])
        assert calls == [("FX5U", {"X10": "远程启动"})] * 2
        assert source.read_bytes() == original

    _run(tmp_path, exercise)


def test_compile_only_publishes_verified_output_and_always_reports_static_findings(tmp_path, monkeypatch):
    source = tmp_path / "fx.gx3"
    source.write_bytes(_raw(tmp_path, fx5=True))
    edited = tmp_path / "bad.gx3"
    output = tmp_path / "compiled.gx3"
    invalid_source = [{"st_text": "M0 := M8000;"}]

    async def exercise(client, call, tools):
        refused = await call("edit_gx3_project", path=str(source), output_path=str(edited), st_edits=invalid_source)
        assert refused["code"] == "GX3_STATIC_ERRORS" and not edited.exists()
        assert refused["static_checks"][0]["diagnostics"][0]["manual_ref"]
        bad = await call("edit_gx3_project", path=str(source), output_path=str(edited),
                         st_edits=invalid_source, allow_static_errors=True)
        assert bad["status"] == "passed" and bad["static_checks"][0]["error_count"] == 1
        _mock_compile(monkeypatch, errors=1)
        failed = await call("compile_gx3_project", gx3_ref=bad["gx3_ref"], save_output_path=str(output))
        assert failed["compile"]["errors"] == 1 and failed["status"] == "failed" and failed["output_path"] is None
        finding = failed["static_diagnostics"]["diagnostics"][0]
        assert finding["block_id"] == ST and finding["source_id"] == ST_MEMBER and finding["observed_in_project"]
        assert not output.exists()
        _mock_compile(monkeypatch, cold_pass=False)
        failed = await call("compile_gx3_project", path=str(edited), save_output_path=str(output))
        assert failed["compile"]["errors"] == 0 and failed["cold_reopen"]["status"] == "failed" and not output.exists()
        _mock_compile(monkeypatch, warnings=1, check_warnings=4)
        assert tools["compile_gx3_project"].input_schema["properties"]["check_program"] == {"type": "boolean", "default": True}
        check_only = await call("compile_gx3_project", path=str(source))
        assert check_only["status"] == "passed" and check_only["output_path"] is check_only["gx3_ref"] is None
        assert check_only["compile"]["check_program_enabled"] is True and check_only["compile"]["check_warnings"] == 4
        assert any("4 条 check_warnings" in item and "static_diagnostics" in item for item in check_only["evidence_boundary"])
        disabled = await call("compile_gx3_project", path=str(source), check_program=False)
        assert disabled["status"] == "passed" and disabled["compile"]["check_program_enabled"] is False
        assert disabled["compile"]["check_warnings"] == 0
        assert all("check_warnings" not in item for item in disabled["evidence_boundary"])
        result = await call("compile_gx3_project", path=str(source), save_output_path=str(output))
        assert result["status"] == "passed" and result["compile"]["warnings"] == 1 and output.exists()
        assert result["gx3_ref"] != bad["gx3_ref"]
        assert (await call("inspect_gx3_project", path=str(output)))["gx3_ref"] == result["gx3_ref"]
        assert (await call("compile_gx3_project", path=str(source), save_output_path=str(source)))["code"] == "GX3_OUTPUT_EXISTS"

        def missing(*args, **kwargs):
            raise GxWorks3Error("installation_unavailable", "not installed")
        monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", missing)
        unavailable = await call("compile_gx3_project", gx3_ref=bad["gx3_ref"])
        assert unavailable["code"] == "GXWORKS3_UNAVAILABLE" and unavailable["static_diagnostics"]["error_count"] == 1
        assert unavailable["compile"]["check_program_enabled"] is None
    _run(tmp_path, exercise)


def test_output_published_by_another_caller_is_preserved(tmp_path, monkeypatch):
    import gxworks3.adapter as native

    source = tmp_path / "original.gx3"
    source.write_bytes(_raw(tmp_path))
    output = tmp_path / "collision.gx3"
    publish = native.publish_new_gx3

    def competing_owner(raw, path):
        path.write_bytes(b"earlier writer")
        publish(raw, path)

    monkeypatch.setattr(native, "publish_new_gx3", competing_owner)

    async def exercise(client, call, tools):
        result = await call("edit_gx3_project", path=str(source), output_path=str(output),
                            st_edits=[{"st_text": "D0 := 2;"}])
        assert result["code"] == "GX3_OUTPUT_EXISTS"
        assert output.read_bytes() == b"earlier writer"
        assert set(tmp_path.glob("*.gx3")) == {source, output}
        assert not list(tmp_path.glob("*.tmp"))
    _run(tmp_path, exercise)
def _project_xml():
    from xml.etree import ElementTree as ET

    return ET.fromstring("""<project xmlns="http://www.plcopen.org/xml/tc6_0201">
      <fileHeader productName="GX Works3"/>
      <contentHeader name="synthetic"/>
      <types><dataTypes/><pous>
        <pou name="ProgPou" pouType="program"><body><ST>
          <html xmlns="http://www.w3.org/1999/xhtml">D0 := 1;</html>
        </ST></body></pou>
      </pous></types>
      <instances><configurations><configuration name="">
        <resource name="MAIN"><pouInstance name="ProgPou" typeName=""><addData>
          <data><pouInstancePosition order="0"/></data>
          <data><pouInstanceExecuteOrder order="1"/></data>
        </addData></pouInstance><addData><data><resourceExecutionType type="scan"/></data></addData></resource>
        <globalVars name="Global"><variable name="existing" address="D0">
          <type><INT/></type><documentation>preserve me</documentation>
        </variable></globalVars>
        <globalVars name="Secondary"><variable name="other"><type><INT/></type></variable></globalVars>
      </configuration></configurations></instances>
    </project>""")


@pytest.mark.parametrize("cpu", ["FX5U", "FX5UC"])
def test_declaration_xml_preserves_existing_labels_and_body(cpu):
    from xml.etree import ElementTree as ET

    from gxworks3.project_xml import declaration_import_xml

    original = _project_xml()
    xml = ET.fromstring(declaration_import_xml(
        original, cpu,
        structs=[{"name": "ST_MotorCfg", "fields": [{"name": "DelaySec", "data_type": "INT"}]}],
        global_labels=[{"name": "gMotorCfg", "data_type": "ST_MotorCfg"},
                       {"name": "gBuffer", "data_type": "ARRAY[0..2] OF INT"},
                       {"name": "gThreshold", "data_type": "INT", "device": "D100", "initial": "5", "comment": "Delay < limit"}],
        local_labels=[{"pou": "ProgPou", "declarations": [{"name": "LocalDelay", "data_type": "INT"}]}],
        new_pous=[{"name": "ExtraScan", "pou_type": "program", "st_text": "D20 := 100;"},
                  {"name": "FN_Inc", "pou_type": "function", "return_type": "INT",
                   "st_text": "FN_Inc := InVal + 1;",
                   "local_labels": [{"name": "InVal", "class": "VAR_INPUT", "data_type": "INT"}]}],
    ))
    assert xml.find(".//{*}projectPlcType").get("name") == "FX5U"
    existing = xml.find(".//{*}variable[@name='existing']")
    assert existing.get("address") == "D0"
    assert existing.find("./{*}documentation").text == "preserve me"
    assert xml.find(".//{*}globalVars[@name='Secondary']") is None
    threshold = xml.find(".//{*}variable[@name='gThreshold']")
    assert threshold.find(".//{*}simpleValue").get("value") == "5"
    assert threshold.find(".//{*}variableComments/{*}comment/{*}html").text == "Delay < limit"
    assert threshold.get("address") == "D100"
    assert xml.find(".//{*}variable[@name='gMotorCfg']/{*}type/{*}derived").get("name") == "ST_MotorCfg"
    assert xml.find(".//{*}variable[@name='gBuffer']//{*}dimension").attrib == {"lower": "0", "upper": "2"}
    assert xml.find(".//{*}pou[@name='ProgPou']//{*}html").text == "D0 := 1;"
    function = xml.find(".//{*}pou[@name='FN_Inc']")
    assert function.find("./{*}interface/{*}returnType/{*}INT") is not None
    assert function.find(".//{*}pouProperties").attrib == {"isEnEno": "false"}
    assert [p.get("name") for p in xml.findall(".//{*}pouInstance")] == ["ProgPou", "ExtraScan"]
    assert xml.find(".//{*}pouInstance[@name='ExtraScan']//{*}pouInstanceExecuteOrder").get("order") == "2"
    assert original.find(".//{*}variable[@name='gMotorCfg']") is None


@pytest.mark.parametrize(("arguments", "message"), [
    ({"global_labels": [{"name": "D20", "data_type": "INT"}]}, "identifier"),
    ({"global_labels": [{"name": "gBad", "data_type": "ARRAY[2..1] OF INT"}]}, "bounds"),
    ({"global_labels": [{"name": "gBad", "data_type": "InventedType"}]}, "unsupported"),
    ({"global_labels": [{"name": "gBad", "data_type": "BOOL", "device": "D100"}]}, "device assignment"),
    ({"structs": [{"name": "ST_Bad", "fields": [{"name": "IF", "data_type": "BOOL"}]}]}, "identifier"),
    ({"local_labels": [{"pou": "ProgPou", "declarations":
                       [{"name": "vIn", "class": "VAR_INPUT", "data_type": "INT"}]}]}, "VAR_INPUT"),
    ({"new_pous": [{"name": "Fault", "pou_type": "program", "language": "ladder", "rungs": []}]}, "Structured Text"),
])
def test_native_declaration_xml_rejects_unsupported_shapes(arguments, message):
    from gxworks3.project_xml import declaration_import_xml

    with pytest.raises(ValueError, match=message):
        declaration_import_xml(_project_xml(), "FX5U", **arguments)


@pytest.mark.parametrize("scope", ["global", "local", "field", "pou", "pou_local"])
def test_declaration_xml_rejects_mitsubishi_mnemonic_in_each_scope(scope):
    from gxworks3.project_xml import declaration_import_xml

    label = {"name": "Delta", "data_type": "INT"}
    program = {"name": "ExtraScan", "pou_type": "program", "st_text": "D20 := 100;"}
    declarations = {
        "global": {"global_labels": [label]},
        "local": {"local_labels": [{"pou": "ProgPou", "declarations": [label]}]},
        "field": {"structs": [{"name": "ST_MotorCfg", "fields": [label]}]},
        "pou": {"new_pous": [dict(program, name="Delta")]},
        "pou_local": {"new_pous": [dict(program, local_labels=[label])]},
    }

    with pytest.raises(ValueError, match=r"'Delta'.*Mitsubishi instruction DELTA.*'iDelta'"):
        declaration_import_xml(_project_xml(), "R04CPU", **declarations[scope])


@pytest.mark.parametrize("name", "LIMIT MAX MIN MOV DIV ADD SUB MUL SET RST OUT INC DEC CMP ABS SIN COS SUM MEAN".split())
def test_declaration_xml_rejects_instruction_and_standard_function_names(name):
    from gxworks3.project_xml import declaration_import_xml

    with pytest.raises(ValueError, match=rf"'{name}' conflicts with built-in .* {name}"):
        declaration_import_xml(_project_xml(), "R04CPU", global_labels=[{"name": name, "data_type": "INT"}])


def test_fx5u_st_fb_input_rejects_the_native_stop_mnemonic():
    from gxworks3.project_xml import preflight_declarations

    fb = dict(name="MotorControl", pou_type="function_block", local_labels=[
        dict(name="Stop", data_type="BOOL", **{"class": "VAR_INPUT"}),
    ])
    with pytest.raises(ValueError, match="STOP.*bStopRequest"):
        preflight_declarations("FX5U", new_pous=[fb])
    preflight_declarations("FX5U", global_labels=[dict(name="Stop", data_type="BOOL")])
    fb["local_labels"][0]["name"] = "bStopRequest"
    preflight_declarations("FX5U", new_pous=[fb])


def test_declaration_xml_accepts_common_engineering_names():
    from xml.etree import ElementTree as ET

    from gxworks3.project_xml import declaration_import_xml

    names = "Result Flow Press Reset Run Start Stop Fault Permit iDelta".split()
    labels = [{"name": name, "data_type": "INT"} for name in names]
    xml = ET.fromstring(declaration_import_xml(
        _project_xml(), "R04CPU", global_labels=labels,
        structs=[{"name": "ST_Process", "fields": labels}],
    ))

    for path in (".//{*}globalVars/{*}variable", ".//{*}struct/{*}variable"):
        assert set(names) <= {row.get("name") for row in xml.findall(path)}


@pytest.mark.parametrize("labels", [{}, {"local_labels": []}, {
    "local_labels": [{"name": "iLocal", "data_type": "INT", "class": "VAR"}],
}])
def test_declaration_xml_requires_function_input(labels):
    from gxworks3.project_xml import declaration_import_xml

    function = dict(name="F_TestRet", pou_type="function", return_type="INT", st_text="F_TestRet := 123;", **labels)
    with pytest.raises(ValueError, match=r"'F_TestRet' requires at least one VAR_INPUT.*local_labels"):
        declaration_import_xml(_project_xml(), "R04CPU", new_pous=[function])


def test_edit_reports_invalid_declarations_before_native_ladder_import(tmp_path, monkeypatch):
    source, output_path = tmp_path / "source.gx3", tmp_path / "edited.gx3"
    source.write_bytes(blank_ladder(tmp_path, "R04CPU"))

    def fail_native():
        pytest.fail("Declaration validation must run before any native operation")

    monkeypatch.setattr("application.gx3_authoring._native_adapter", fail_native)

    async def exercise(client, call, tools):
        result = await call(
            "edit_gx3_project", path=str(source), output_path=str(output_path),
            local_labels=[{"pou": "ProgPou", "declarations": [{"name": "dElTa", "data_type": "INT"}]}],
            ld_rungs={"mode": "append", "rungs": [
                {"fun_call": {"function": "CalcFun", "inputs": {"WordIn": "D0"}, "result": "D11"}},
            ]},
        )
        assert result["code"] == "invalid_declarations"
        assert "'dElTa'" in result["message"] and "Mitsubishi instruction DELTA" in result["message"]
        assert "type prefix" in result["message"]
        assert not output_path.exists()

    _run(tmp_path, exercise)
