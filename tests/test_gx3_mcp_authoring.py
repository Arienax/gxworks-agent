# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX3 authoring through the MCP SDK with clean-room projects and native receipts."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

pytest.importorskip("mcp")
import anyio
from jsonschema import Draft202012Validator
from mcp import Client

from agent_runtime.gx3_output_schema import gx3_output_schema
from agent_runtime.messages import ToolCall
from agent_runtime.plc_tools import DISCOVERY_TOOL_NAMES, READ_ONLY_TOOL_NAMES, SAFE_TOOL_NAMES, build_tool_context
from agent_runtime.runtime import build_default_tool_runtime
from agent_runtime.tool_context import ToolContext
from agent_runtime.tool_policy import GX3_AUTHORING_TOOL_NAMES, GX3_LOCAL_TOOL_NAMES, GX3_SCENARIO_TOOL
from application.engineering_session import EngineeringSession
from application.program_inspection import ProgramInspectionService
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
from integrations.mcp.tool_adapter import to_mcp_result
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
        assert reply["engineering_delivery"]["required_checks"] == ["save"]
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
        read_tools = {"get_gx3_st_context", "validate_gx3_st", "validate_gx3_ladder", "get_gx3_fbd_context"}
        assert names & READ_ONLY_TOOL_NAMES == read_tools
        missing = await call("validate_gx3_st", plc_model="FX5U", new_pous=[])
        assert missing["code"] == "INVALID_ARGUMENTS" and "st_text" in missing["message"]
        invalid_timeout = await call("compile_gx3_project", path=str(tmp_path / "missing.gx3"), timeout=240)
        assert "timeout" in invalid_timeout["message"] and "180" in invalid_timeout["message"]
        escaped = await call("validate_gx3_st", plc_model="R04CPU", st_text="IF (D0 &gt;= D1) THEN Y0 := TRUE; END_IF;")
        assert "&gt;" in escaped["diagnostics"][0]["suggestion"]
        review = await call("validate_gx3_st", plc_model="FX5U", st_text="Y0 := FALSE;\nIF X0 THEN Y0 := TRUE; END_IF;")
        assert review["bit_write_review"]["targets"] == [dict(target="Y0", count=2, lines=[1, 2])]
        assert review["warning_count"] == 0 and not review["bit_write_review"]["truncated"]
        repeated = "\n".join(f"M{i} := FALSE; M{i} := X0;" for i in range(60))
        large = await call("validate_gx3_st", plc_model="FX5U", st_text=repeated)
        assert large["bit_write_review"]["target_count"] == 60 and large["bit_write_review"]["truncated"]
        labels = [{"pou": "Other", "declarations": [{"name": "timerWait", "data_type": "TON"}]}]
        incorrect = await call("validate_gx3_st", plc_model="R04CPU", st_text="Y0 := X0;", local_labels=labels)
        assert "local_labels[0].pou" in incorrect["message"] and "ProgPou" in incorrect["message"]
        address = await call("validate_gx3_st", plc_model="FX5U", st_text="Y0 := X0;",
                             global_labels=[{"name": "inputSignal", "data_type": "BOOL", "device": "X0"}])
        assert "device" in address["message"] and "X/Y" in address["message"]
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
        assert converted["error_count"] == 2 and converted["warning_count"] == 1, converted
        assert [row["code"] for row in converted["diagnostics"]] == [
            "GX3_POU_BODY", "GX3_MIXED_WORD_INT", "GX3_FB_OUTPUT_ASSOCIATION"]
        assert "=>" in converted["diagnostics"][-1]["suggestion"]
        assert (await call("validate_gx3_st", plc_model="FX3U", st_text="M0 := X0;"))["code"] == "GX3_CPU_REQUIRED"
        assert (await call("validate_gx3_st", plc_model="R04CPU", st_text="M0 := LST0;",
                           device_points={"LST": 100}))["unverified_count"] == 1
        project = tmp_path / "labeled.gx3"
        project.write_bytes(_raw(tmp_path))
        bound = await call("validate_gx3_st", plc_model="R04CPU", st_text="outputWord := WORD#1;", path=str(project))
        assert bound["status"] == "passed", bound
        selected = await call("validate_gx3_st", plc_model="R04CPU", st_text="missing := 1;",
                              source=bound["source_id"], path=str(project))
        assert selected["status"] == "unverified" and selected["source_id"] == bound["source_id"]
        finding = selected["diagnostics"][0]
        assert finding["binding"]["status"] == "unverified" and finding["end_offset"] == 7
        assert finding["repair_scope"] == "declaration"
        assert (await call("validate_gx3_st", plc_model="R04CPU", st_text="D0 := 1;",
                           source="other", path=str(project)))["code"] == "GX3_SOURCE_NOT_FOUND"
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


def _fbd_static_repair(tmp_path, monkeypatch, length, reuse):
    monkeypatch.setattr("gxworks3.finder.find_gxworks3", lambda: SimpleNamespace(executable_version="1.128.0.1"))
    monkeypatch.setattr("application.gx3_authoring._native_adapter", lambda: pytest.fail("unexpected native call"))
    output = tmp_path / "failed.gx3"
    nodes = [dict(key=k, kind="block", type_name="TON", instance_name="Timer" + k) for k in ("a", "b")]
    wire = dict(source=dict(node="a", port="Q"), target=dict(node="b", port="IN"))
    candidate = dict(networks=[dict(nodes=nodes, connections=[wire])], reuse_requirements=reuse)
    context = ToolContext(project={}, inspection=ProgramInspectionService(), allow_gx3_file_output=True)
    call = ToolCall("fbd", "author_gx3_fbd", dict(plc_model="FX5U", requirement="中" * length,
                                                  candidate=candidate, output_path=str(output)))
    reply = to_mcp_result(build_default_tool_runtime().invoke(call, context))
    text = reply.content[0].text
    assert len(text.encode("utf-8")) < 8000
    envelope = json.loads(text)
    assert envelope == reply.structured_content
    Draft202012Validator(gx3_output_schema("author_gx3_fbd")).validate(envelope)
    assert envelope["ok"] and not reply.is_error and not output.exists()
    data = envelope["data"]
    assert len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 7400
    assert data["status"] == "needs_repair" and data["code"] == "GX3_FBD_STATIC_ERRORS"
    return data


@pytest.mark.parametrize("length, warnings, keep_action", [(16, 1, True), (2150, 1, False),
                                                         (2600, 1, False), (16, 20, True)])
def test_fbd_static_repair_keeps_the_error_after_warnings(tmp_path, monkeypatch, length, warnings, keep_action):
    reuse = [dict(type_name="TON", min_instances=2) for _ in range(warnings)]
    reuse[-1]["output_symbols"] = ["Y0"]
    data = _fbd_static_repair(tmp_path, monkeypatch, length, reuse)
    assert data["diagnostic_count"] == warnings + 1
    errors = [row for row in data["diagnostics"] if row["severity"] == "error"]
    assert [row["code"] for row in errors] == ["FBD_REUSE_VISIBLE_OUTPUT"]
    assert errors[0]["path"] == f"reuse_requirements[{warnings - 1}].output_symbols"
    assert errors[0]["repair"] and errors[0]["evidence"]["missing"] == ["Y0"]
    if warnings == 1:
        assert len(data["diagnostics"]) == 2 and not data["truncated"]
        assert any(row["code"] == "FBD_REUSE_PRIVATE_STATE" for row in data["diagnostics"])
    else:
        assert data["truncated"] and len(data["diagnostics"]) < data["diagnostic_count"]
    if keep_action:
        assert data["next_actions"][0]["tool"] == "get_gx3_fbd_context"
    else:
        assert not data["next_actions"]


@pytest.mark.parametrize("count", [3, 10])
def test_fbd_static_repair_retains_location_when_one_error_exceeds_the_detail_budget(tmp_path, monkeypatch, count):
    missing = ["未接线" * 100 + str(i) for i in range(count)]
    data = _fbd_static_repair(tmp_path, monkeypatch, 2600, [dict(output_symbols=missing)])
    assert data["diagnostic_count"] == 1 and data["truncated"]
    error, = data["diagnostics"]
    assert error["severity"] == "error" and error["code"] == "FBD_REUSE_VISIBLE_OUTPUT"
    assert error["path"] == "reuse_requirements[0].output_symbols" and error["repair"]
    if count == 3:
        # The full repair fits once the duplicate evidence is removed.
        assert all(symbol in error["repair"] for symbol in missing)


@pytest.mark.parametrize("version", ["1.128.0.1", "1.130.0.1", "1.135.0.1"])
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
        assert context["context"]["cpu_capability"]["previously_verified"] is (version != "1.135.0.1")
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
        assert result["previously_verified"] == context["context"]["cpu_capability"]["previously_verified"]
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
        if len(inputs) == 1:
            wrote = bool(inputs[0].get("writes"))
            return SimulatorScenarioReceipt("passed", None,
                SimulationReceipt("passed", None, active=True, stopped=True, diagnostics=diagnostics),
                steps=(SimulatorScenarioStepReceipt(0, None, True, {"Y0": 1} if wrote else {}, {}, diagnostics, 17.25),),
                completed_writes=({"Y0": 1} if wrote else {},))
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
        assert coverage["independent_assertions"] == ["Y9"] and not coverage["self_written_assertions"]
        assert {key: coverage[key] for key in ("exercised_inputs", "constant_inputs", "unexercised_inputs",
                                              "unexercised_outputs")} == {
            "exercised_inputs": ["XB"], "constant_inputs": ["X1"],
            "unexercised_inputs": ["X2"], "unexercised_outputs": ["YA"],
        }
        assert any("X1" in warning for warning in coverage["coverage_warnings"])
        assert any("X2" in warning for warning in coverage["coverage_warnings"])
        observed = await call(GX3_SCENARIO_TOOL, path=str(path), steps=[{"wait_ms": 1}])
        assert observed["status"] == "executed" and observed["code"] == "no_behavioral_assertions"
        assert not observed["passed"] and observed["verification_status"] == "unverified"
        row, = observed["steps"]
        assert row["actual_elapsed_ms"] == row["milliseconds"] == 17.25 and row["requested_wait_ms"] == 1
        self_check = await call(GX3_SCENARIO_TOOL, path=str(path), steps=[
            dict(writes={"Y00": 1}, wait_ms=0, reads=["Y0"], expect={"y00": 1})])
        assert self_check["verification_status"] == "self_written_only" and not self_check["verified"]
        assert self_check["steps"][0]["assertions"][0]["self_written"]
        assert self_check["coverage"]["self_written_assertions"] == ["Y0"]
        assert self_check["coverage"]["written_outputs"] == ["Y0"]
        assert any("Y0" in item for item in self_check["coverage"]["coverage_warnings"])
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


@pytest.mark.parametrize("field", ["initial_st_text", "st_text"])
def test_create_st_with_initial_body_comments_and_compile(tmp_path, monkeypatch, field):
    _mock_create(monkeypatch, _raw(tmp_path, empty=True, fx5=True))
    _mock_compile(monkeypatch, check_warnings=1)
    output = tmp_path / "created.gx3"
    source = "M0 := SM400;"

    async def exercise(client, call, tools):
        sfc = await call("create_gx3_project", plc_model="FX5U", language="sfc", output_path=str(output))
        assert sfc["code"] == "unsupported_headless_sfc" and not output.exists()
        rejected = await call("create_gx3_project", plc_model="FX5U", output_path=str(output), initial_st_text="M0 := M8000;")
        assert rejected["code"] == "GX3_STATIC_ERRORS" and rejected["static_check"]["error_count"] == 1 and not output.exists()
        both = await call("create_gx3_project", plc_model="FX5U", output_path=str(output), st_text=source, initial_st_text="")
        assert both["code"] == "INVALID_ARGUMENTS" and "initial_st_text" in both["message"] and not output.exists()
        created = await call("create_gx3_project", plc_model="FX5U", output_path=str(output), **{field: source},
                             device_comments={"M0": "启动"}, compile_after_create=True)
        assert created["status"] == "passed" and created["compile_state"] == "compiled"
        assert created["comment_registration"] == "native_registered"
        assert (created["rung_comment_count"], created["device_comment_count"]) == (0, 1)
        assert created["compile"]["compile"]["check_program_enabled"] is True
        assert created["native_summary"]["warning_total"] == created["native_summary"]["check_warnings"] == 1
        assert any("1 条 check_warnings" in item for item in created["evidence_boundary"])
        assert created["compile"]["cold_reopen"]["comment_visibility"] == dict(status="verified", requested=1, read=1, matched=1)
        assert created["compile"]["cold_reopen"]["status"] == "passed" and created["static_check"]["status"] == "passed"
        assert UUID(created["st_block_id"]).version == 4 and created["st_member"] == ST_MEMBER
        read = await call("read_gx3_source", gx3_ref=created["gx3_ref"], source=ST_MEMBER)
        assert read["project_compile_state"] == "compiled"
        assert read["compile_state"] == "unconfirmed_offline"
        assert read["items"][0]["source"] == source
        assert (await call("trace_gx3_device", gx3_ref=created["gx3_ref"], device="M0"))["comment"] == "启动"
        original = output.read_bytes()
        assert (await call("create_gx3_project", plc_model="FX5U", output_path=str(output)))["code"] == "GX3_OUTPUT_EXISTS"
        assert output.read_bytes() == original
    _run(tmp_path, exercise)


@pytest.mark.parametrize("language", ["ladder", "st"])
@pytest.mark.parametrize("failure", ["compile_failed", "cold_verification_failed", "GXWORKS3_UNAVAILABLE"])
def test_create_compile_failure_keeps_output_free_for_retry(tmp_path, monkeypatch, language, failure):
    destination = tmp_path / "ready.gx3"
    if language == "ladder":
        _mock_create(monkeypatch, blank_ladder(tmp_path))
        body = dict(initial_rungs=[rung(contact("X0"), output("OUT", "Y0"))])
    else:
        _mock_create(monkeypatch, _raw(tmp_path, empty=True, fx5=True))
        body = dict(st_text="Y0 := X0;")
    if failure == "GXWORKS3_UNAVAILABLE":
        def unavailable(self, source, **options):
            options["save_output_path"].write_bytes(source.read_bytes())
            raise GxWorks3Error("adapter_unavailable", "adapter stopped")

        monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", unavailable)
    else:
        _mock_compile(monkeypatch, errors=int(failure == "compile_failed"), check_warnings=1,
                      cold_pass=failure != "cold_verification_failed")

    async def exercise(client, call, tools):
        args = dict(plc_model="FX5U", language=language, output_path=str(destination), compile_after_create=True, **body)
        failed = await call("create_gx3_project", **args)
        assert failed["status"] == "failed" and failed["code"] == failed["compile"]["code"] == failure
        assert failed["output_path"] is None and failed["gx3_ref"] is None and not destination.exists()
        delivery = failed["engineering_delivery"]
        assert delivery["checks"]["save"] == "not_run" and delivery["artifact"]["artifact_id"] is None
        if failure == "GXWORKS3_UNAVAILABLE":
            assert delivery["goal_status"] == "blocked"
        else:
            assert delivery["goal_status"] == "failed"
            assert any("1 条 check_warnings" in text for text in failed["evidence_boundary"])
        _mock_compile(monkeypatch)
        retried = await call("create_gx3_project", **args)
        assert retried["status"] == "passed" and retried["compile_state"] == "compiled"
        assert retried["engineering_delivery"]["goal_status"] == "passed"
        assert retried["gx3_ref"] and Path(retried["output_path"]) == destination and destination.is_file()

    _run(tmp_path, exercise)


def test_gx3_st_context_returns_local_examples_without_creating_an_engineering_project(tmp_path):
    async def exercise(client, call, tools):
        request = dict(plc_model="R04CPU", requirement="多台设备独立控制，按规定限幅")
        result = await call("get_gx3_st_context", **request)
        assert result["declaration_import"] and result["cpu"] == "R04CPU"
        assert result["next_actions"][0]["tool"] == "validate_gx3_st"
        assert [x["id"] for x in result["st_examples"]] == ["independent_fb", "pure_function"]
        for row in result["st_examples"]:
            check = await call("validate_gx3_st", plc_model="R04CPU", **row["example"])
            assert check["status"] == "passed" and not check["diagnostics"]
        combined = await call("get_gx3_st_context", plc_model="FX5U", requirement="配方含多段保温曲线，跳过禁用段")
        assert [item["id"] for item in combined["st_examples"]] == ["profile", "recipe"]
        assert combined["next_actions"][0]["tool"] == "validate_gx3_st"
        for item in combined["st_examples"]:
            check = await call("validate_gx3_st", plc_model="FX5U", **item["example"])
            assert check["status"] == "passed" and not check["diagnostics"]
        modules = await call("get_gx3_st_context", plc_model="R04CPU", requirement="嵌套结构体传参，多层 FB 调用")
        assert [item["id"] for item in modules["st_examples"]] == ["device_struct", "shared_fb"]
        assert modules["next_actions"][0]["tool"] == "validate_gx3_st"
        for item in modules["st_examples"]:
            check = await call("validate_gx3_st", plc_model="R04CPU", **item["example"])
            assert check["status"] == "passed", check
        ports = await call("get_gx3_st_context", plc_model="FX5U",
                           requirement="多个工位轮流申请同一辆搬运车，未获准则保持请求，可随时撤销")
        assert [item["id"] for item in ports["st_examples"]] == ["port_requests", "port_grant"]
        guide = ports["example_guidance"]
        first = ports["st_examples"][0]["example"]
        instance = first["local_labels"][0]["declarations"][1]
        block = first["new_pous"][0]
        assert instance["data_type"] == block["name"]
        assert json.dumps([{"pou": "ProgPou", "declarations": [instance]}], separators=(",", ":")) in guide
        assert json.dumps([block["local_labels"][0]], separators=(",", ":")) in guide
        for item in ports["st_examples"]:
            check = await call("validate_gx3_st", plc_model="FX5U", **item["example"])
            assert check["status"] == "passed", check
        plan = await call("get_gx3_st_context", plc_model="R04CPU",
                          requirement="多套配方各有多段目标温度和时长，跳过停用段，运行中隔离参数修改")
        assert [item["id"] for item in plan["st_examples"]] == ["phase_snapshot", "phase_run"]
        assert "原段号" in plan["example_guidance"] and "structs" in plan["example_guidance"]
        simple = await call("get_gx3_st_context", plc_model="FX5U", requirement="按钮按住时亮灯")
        assert simple["st_examples"] == []
        for cpu, reason in [("RJ72GF15-T2", "参数专用"), ("R08SFCPU", "受保护")]:
            restricted = await call("get_gx3_st_context", plc_model=cpu, requirement="多路计数")
            assert not restricted["declaration_import"] and reason in restricted["example_guidance"]
            assert not restricted["st_examples"] and not restricted["next_actions"]
        wrong = await call("get_gx3_st_context", plc_model="FX1N", requirement="多路计数")
        assert wrong["code"] == "GX3_CPU_REQUIRED"
        empty = await call("get_gx3_st_context", plc_model="FX5U", requirement="  ")
        assert empty["code"] == "INVALID_ARGUMENTS"
    _run(tmp_path, exercise)


def test_st_draft_declarations_bind_before_creation_and_import_before_publish(tmp_path, monkeypatch):
    from application.st_guidance import ST_GUIDANCE
    _mock_create(monkeypatch, _raw(tmp_path, empty=True, fx5=True))
    output = tmp_path / "channels.gx3"
    body = ("FOR iChannel := 0 TO 3 DO aSamples[1,iChannel] := F_Adjust(aSamples[0,iChannel]); END_FOR; "
            "fbMonitor(EN := TRUE, iSignal := aSamples[1,3], bActive => gStatus.bReady);")
    declarations = dict(
        structs=[dict(name="ST_Status", fields=[dict(name="bReady", data_type="BOOL")])],
        global_labels=[dict(name="gStatus", data_type="ST_Status")],
        local_labels=[dict(pou="ProgPou", declarations=[
            dict(name="aSamples", data_type="ARRAY[0..1, 0..3] OF INT"), dict(name="iChannel", data_type="INT"),
            dict(name="fbMonitor", data_type="FB_Monitor")])],
        new_pous=[dict(name="F_Adjust", pou_type="function", return_type="INT",
                       local_labels=[{"name": "iRaw", "data_type": "INT", "class": "VAR_INPUT"}],
                       st_text="F_Adjust := LIMIT(INT#0, iRaw, INT#100);"),
                  dict(name="FB_Monitor", pou_type="function_block",
                       local_labels=[{"name": "iSignal", "data_type": "INT", "class": "VAR_INPUT"},
                                     {"name": "bActive", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
                       st_text="bActive := iSignal > 50;")])
    imports = []

    def capture(self, source, saved, *, plc_model, **arguments):
        assert not output.exists() and arguments == declarations
        assert read_gx3_project(source)["sources"][0]["blocks"][0]["source"] == body
        imports.append(plc_model)
        saved.write_bytes(source.read_bytes())
        return SimpleNamespace(import_version=None)
    monkeypatch.setattr(GxWorks3Adapter, "import_project_declarations", capture)

    async def exercise(client, call, tools):
        assert ST_GUIDANCE in tools["validate_gx3_st"].description
        result = await call("validate_gx3_st", plc_model="FX5U", st_text=body, **declarations)
        assert result["status"] == "passed" and not result["diagnostics"], result
        assert set(declarations) <= set(result["next_actions"][0]["required_arguments"])
        rejected = await call("create_gx3_project", plc_model="FX5U", output_path=str(output),
                              initial_st_text=body.replace("[1,3]", "[1,4]"), **declarations)
        assert rejected["static_check"]["diagnostics"][0]["code"] == "GX3_ARRAY_BOUNDS"
        invalid = dict(declarations, new_pous=[dict(declarations["new_pous"][0], st_text="F_Adjust := WORD#1;"),
                                              declarations["new_pous"][1]])
        rejected = await call("validate_gx3_st", plc_model="FX5U", st_text=body, **invalid)
        assert rejected["error_count"] == 1 and rejected["diagnostics"][0]["pou"] == "F_Adjust"
        for text in ("(* to implement *)", "VAR iVar : INT; END_VAR F_Adjust := iRaw;"):
            invalid["new_pous"][0]["st_text"] = text
            rejected = await call("validate_gx3_st", plc_model="FX5U", st_text=body, **invalid)
            problem = rejected["diagnostics"][0]
            assert rejected["status"] == "failed" and problem["code"] == "GX3_POU_BODY"
            assert problem["pou"] == "F_Adjust" and "local_labels" in problem["suggestion"]
        assert not imports and not output.exists()
        created = await call("create_gx3_project", plc_model="FX5U", output_path=str(output),
                             initial_st_text=body, **declarations)
        assert created["static_check"]["status"] == "passed" and created["compile_state"] == "stale"
        assert imports == ["FX5U"] and output.exists()
    _run(tmp_path, exercise)


def test_gx3_main_var_and_native_names_match_create_and_validate(tmp_path, monkeypatch):
    _mock_create(monkeypatch, _raw(tmp_path, empty=True, fx5=True))
    body = """(* k and i *)
VAR
    i, k, iIndex : INT;
    bActive : BOOL := FALSE; (* retain this comment *)
END_VAR
FOR I := 1 TO 3 DO
    k := (i) + iIndex;
END_FOR;
bActive := FALSE;
IF K > 2 THEN bActive := TRUE; END_IF;
Y1 := bActive;"""
    imports = []

    def capture(self, source, saved, *, plc_model, local_labels):
        code = read_gx3_project(source)["sources"][0]["blocks"][0]["source"]
        assert "END_VAR" not in code and "(* k and i *)" in code and "(* retain this comment *)" in code
        assert "FOR iIndex2 := 1 TO 3" in code and "iOffset := (iIndex2) + iIndex" in code
        assert "IF iOffset > 2" in code and code.count("bActive :=") == 1
        assert code.index("bActive := (iActiveNext <> 0);") < code.index("Y1 := bActive;")
        assert local_labels[0]["pou"] == "ProgPou"
        labels = {r["name"]: r for r in local_labels[0]["declarations"]}
        assert set(labels) == {"iIndex2", "iOffset", "iIndex", "bActive", "iActiveNext"}
        assert labels["bActive"]["initial"] == "FALSE"
        imports.append(plc_model)
        saved.write_bytes(source.read_bytes())
        return SimpleNamespace(import_version=None)
    monkeypatch.setattr(GxWorks3Adapter, "import_project_declarations", capture)

    async def exercise(client, call, tools):
        args = dict(plc_model="FX5U", st_text=body)
        checked = await call("validate_gx3_st", **args)
        assert checked["status"] == "passed", checked
        assert "local_labels" not in checked["next_actions"][0]["required_arguments"]
        assert checked["source_corrections"][0]["renamed"] == {"I": "iIndex2", "K": "iOffset"}
        created = await call("create_gx3_project", output_path=str(tmp_path / "ok.gx3"), **args)
        assert created["static_check"]["source_corrections"] == checked["source_corrections"]
        for dtype, initial in (("BOOL", "42"), ("INT", "TRUE"), ("INT", "-32769"), ("DINT", "2147483648")):
            bad = await call("validate_gx3_st", plc_model="FX5U",
                             st_text=f"VAR vState : {dtype} := {initial}; END_VAR Y1 := X1;")
            assert bad["code"] == "invalid_declarations" and "vState" in bad["message"] and initial in bad["message"]
        ok = await call("validate_gx3_st", plc_model="FX5U", st_text="VAR bReady : BOOL := 0; END_VAR Y1 := bReady;")
        assert ok["status"] == "passed"
        for token in ("i", "K"):
            labels = [dict(pou="ProgPou", declarations=[dict(name=token, data_type="INT")])]
            result = await call("validate_gx3_st", plc_model="R04CPU", st_text=f"{token} := 0;", local_labels=labels)
            assert result["code"] == "invalid_declarations" and token in result["message"]
        for source in ("VAR_INPUT bOk : BOOL; END_VAR Y1 := bOk;", "PROGRAM Main Y1 := X0; END_PROGRAM"):
            result = await call("create_gx3_project", plc_model="FX5U", st_text=source,
                                output_path=str(tmp_path / "bad.gx3"))
            assert result["code"] == "GX3_STATIC_ERRORS"
            assert result["static_check"]["diagnostics"][0]["code"] == "GX3_POU_BODY"
        assert imports == ["FX5U"] and not (tmp_path / "bad.gx3").exists()
    _run(tmp_path, exercise)


def _fx5u_edit_envelope(tmp_path, **edits):
    source = synthetic(tmp_path, unit="FX5U", unit_id=528)
    output = tmp_path / "edited.gx3"
    context = ToolContext(project={}, inspection=ProgramInspectionService(), allow_gx3_file_output=True)
    call = ToolCall("edit", "edit_gx3_project", dict(path=str(source), output_path=str(output), **edits))
    reply = to_mcp_result(build_default_tool_runtime().invoke(call, context))
    text = reply.content[0].text
    size = len(text.encode("utf-8"))
    assert size < 8000
    envelope = json.loads(text)
    assert envelope == reply.structured_content
    Draft202012Validator(gx3_output_schema("edit_gx3_project")).validate(envelope)
    assert reply.is_error == (not envelope["ok"])
    if reply.is_error:
        assert size <= 7400
    return envelope, output


def _fx5u_edit(tmp_path, **edits):
    envelope, output = _fx5u_edit_envelope(tmp_path, **edits)
    assert envelope["ok"], envelope
    data = envelope["data"]
    assert len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) < 7400
    return data, output


def _repeated_st(n, errors=20):
    return "\n".join([f"M{i} := FALSE; M{i} := X0;" for i in range(1, n + 1)] + ["M0 := M8000;"] * errors)


@pytest.mark.parametrize("n", [15, 32])
@pytest.mark.parametrize("allow_static_errors", [False, True])
def test_edit_retains_oversized_static_errors(tmp_path, n, allow_static_errors):
    st = _repeated_st(n)
    data, output = _fx5u_edit(tmp_path, st_edits=[dict(st_text=st)], allow_static_errors=allow_static_errors)
    if allow_static_errors:
        assert data["status"] == "passed" and data["code"] is None and output.is_file()
        saved = next(row for row in read_gx3_project(output)["sources"] if row["language"] == "ST")
        assert saved["blocks"][0]["source"] == st
    else:
        assert data["status"] == "failed" and data["code"] == "GX3_STATIC_ERRORS"
        assert data["applied_edits"] == 0 and not output.exists()
        assert data["next_actions"][0]["arguments"]["language"] == "st"
    assert data["static_summary"] == dict(status="failed", errors=20, warnings=0, unverified=0,
                                          checked_blocks=1, details_truncated=True)
    assert not data["static_checks_truncated"]
    check, = data["static_checks"]
    assert check["error_count"] == 20 and check["truncated"]
    assert check["diagnostics"][0]["code"] == "GX3_DEVICE_UNAVAILABLE"
    review = check["bit_write_review"]
    assert review["truncated"] and len(review["targets"]) < review["target_count"] == n + 1


@pytest.mark.parametrize("visible_count", [1, 0])
def test_edit_counts_omitted_checks_and_routes_to_the_most_errors(tmp_path, monkeypatch, visible_count):
    if not visible_count:
        # Even a check stripped of optional details may not fit.
        monkeypatch.setattr("application.gx3_authoring._EDIT_CHECK_BYTES", 1)
    data, output = _fx5u_edit(tmp_path, st_edits=[dict(st_text=_repeated_st(32, 5))],
                              inline_st_edits=[dict(block_id=INLINE, st_text=_repeated_st(32))])
    assert data["code"] == "GX3_STATIC_ERRORS" and not output.exists()
    assert data["static_checks_truncated"] and data["static_check_count"] == 2
    assert len(data["static_checks"]) == visible_count
    assert data["next_actions"][0]["arguments"]["language"] == "inline_st"
    if visible_count:
        assert data["static_checks"][0]["error_count"] == 20
    assert data["static_summary"] == dict(status="failed", errors=25, warnings=0, unverified=0,
                                          checked_blocks=2, details_truncated=True)


def _commented_ladder_edit(length):
    rungs = [dict(rung(contact("X0"), output("OUT", f"M{100 + i}")), comment="中" * length) for i in range(12)]
    return dict(mode="append", rungs=rungs)


def test_edit_marks_static_details_trimmed_by_the_outer_receipt_budget(tmp_path):
    data, _ = _fx5u_edit(tmp_path, st_edits=[dict(st_text=_repeated_st(30, 1))],
                         ld_rungs=_commented_ladder_edit(80))
    check, = data["static_checks"]
    assert not check["truncated"] and check["bit_write_review"]["truncated"]
    assert data["static_summary"] == dict(status="failed", errors=1, warnings=0, unverified=0,
                                          checked_blocks=2, details_truncated=True)


def test_edit_preserves_error_and_static_summary_on_oversized_mixed_edit(tmp_path):
    envelope, output = _fx5u_edit_envelope(
        tmp_path, st_edits=[dict(st_text=_repeated_st(32, 20))], ld_rungs=_commented_ladder_edit(80),
        allow_static_errors=True, device_comments={"invalid": "oops"})
    assert envelope["ok"] is False and not output.exists()
    error = envelope["error"]
    assert error["code"] == "GX3_EDIT_UNSUPPORTED"
    assert error["message"] == "Unsupported comment address 'invalid'"
    assert error["static_summary"] == error["details"]["static_summary"]
    assert error["details"]["static_summary"] == dict(status="failed", errors=20, warnings=0, unverified=0,
                                                      checked_blocks=2, details_truncated=True)


def test_edit_static_rejection_keeps_validation_action_before_rung_summaries(tmp_path):
    st = "\n".join(f"M{i} := M8000;" for i in range(1, 21))
    data, output = _fx5u_edit(tmp_path, st_edits=[dict(st_text=st)], ld_rungs=_commented_ladder_edit(51),
                              allow_static_errors=False)
    assert data["code"] == "GX3_STATIC_ERRORS" and not output.exists()
    assert data["static_summary"]["errors"] == 20
    assert data["static_checks"][0]["diagnostics"][0]["code"] == "GX3_DEVICE_UNAVAILABLE"
    assert any(action["tool"] == "validate_gx3_st" for action in data["next_actions"])
    ladder = data["ladder_static_check"]
    assert ladder["truncated"] and len(ladder["rung_summaries"]) < ladder["rung_count"] == 12


def test_st_edit_checks_new_label_type_without_mutating_saved_snapshot(tmp_path):
    path, output = tmp_path / "old.gx3", tmp_path / "new.gx3"
    path.write_bytes(_raw(tmp_path))

    async def exercise(client, call, tools):
        text = "outputWord := WORD#1;"
        before = await call("validate_gx3_st", path=str(path), plc_model="R04CPU", st_text=text)
        assert before["status"] == "passed"
        new = [dict(name="outputWord", data_type="INT")]
        result = await call("edit_gx3_project", path=str(path), output_path=str(output),
                            st_edits=[dict(st_text=text)], inline_st_edits=[dict(block_id=INLINE, st_text=text)],
                            global_labels=new)
        assert result["code"] == "GX3_STATIC_ERRORS" and not output.exists()
        assert result["static_check_count"] == 2
        assert all(check["diagnostics"][0]["code"] == "GX3_ASSIGNMENT_TYPE" for check in result["static_checks"])
        after = await call("validate_gx3_st", path=str(path), plc_model="R04CPU", st_text=text)
        assert after["status"] == "passed"
    _run(tmp_path, exercise)


@pytest.mark.parametrize("mode", ["direct", "compact"])
def test_mcp_ld_create_keeps_language_and_returns_two_steps(tmp_path, mode):
    from tests.test_gx3_ladder_fb import _spec

    path = tmp_path / "empty.gx3"
    name = "create_gx3_project"
    args = dict(plc_model="FX5U", language="ladder", output_path=str(path),
                structs=[dict(name="ST_Status", fields=[dict(name="bReady", data_type="BOOL")])],
                local_labels=[dict(pou="ProgPou", declarations=[dict(name="fbRun", data_type="KeepRun")])],
                new_pous=[_spec()], initial_rungs=[dict(fb_call=dict(instance="fbRun"))])

    async def exercise():
        with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
            async with Client(create_local_server(session, tool_mode=mode)) as client:
                assert 'create_gx3_project(language="ladder")' in client.instructions
                assert "edit_gx3_project" in client.instructions and "sources[].pou" in client.instructions
                if mode == "compact":
                    advertised = (await client.call_tool("gxworks_discover", {"name": name})).structured_content["data"]
                    schema, description = advertised["inputSchema"], advertised["description"]
                else:
                    tool = next(t for t in (await client.list_tools()).tools if t.name == name)
                    schema, description = tool.input_schema, tool.description
                assert "edit_gx3_project" in description and "ld_rungs" in description
                Draft202012Validator(schema).validate(args)
                # Malformed definitions must also get a usable answer from the registry.
                declarations = {k: v for k, v in args.items() if k not in {"local_labels", "initial_rungs"}}
                for request in (declarations, args, dict(args, new_pous=[dict(language="ladder", name="KeepRun")])):
                    reply = (await client.call_tool("gxworks_apply", dict(name=name, arguments=request))
                             if mode == "compact" else await client.call_tool(name, request))
                    envelope = json.loads(reply.content[0].text)
                    assert reply.is_error and envelope == reply.structured_content and not envelope["ok"]
                    Draft202012Validator(gx3_output_schema(name)).validate(envelope)
                    error = envelope["error"]
                    assert error["code"] == "INVALID_ARGUMENTS" and not path.exists()
                    assert 'language="ladder"' in error["message"] and "ld_rungs.rungs" in error["message"]
                    assert "language=st" not in error["message"] and "st_text" not in error["message"]
                    create, edit = error["next_actions"]
                    assert create == dict(tool=name, arguments=dict(plc_model="FX5U", language="ladder"),
                                          required_arguments=["output_path"])
                    assert edit["tool"] == "edit_gx3_project" and edit["arguments"] == {}
                    expected = {"gx3_ref", "output_path", "structs", "new_pous"}
                    if "initial_rungs" in request:
                        expected.update({"local_labels", "ld_rungs"})
                    assert set(edit["required_arguments"]) == expected

    anyio.run(exercise)


def test_mcp_ld_creation_reports_the_actual_language_limit(tmp_path, monkeypatch):
    def unavailable(self, plc_model, language, destination):
        assert language == "ladder"
        return CreateReceipt("unsupported", "language_unavailable_for_cpu", plc_model, language)

    monkeypatch.setattr(GxWorks3Adapter, "create_gx3_project", unavailable)

    async def exercise(client, call, tools):
        args = dict(plc_model="FX5U", language="ladder", output_path=str(tmp_path / "empty.gx3"))
        bad = await call("create_gx3_project", **args, st_text="M0 := TRUE;")
        assert bad["code"] == "INVALID_ARGUMENTS" and "initial_rungs" in bad["message"]
        assert bad["next_actions"][0]["arguments"]["language"] == "ladder"
        denied = await call("create_gx3_project", **args)
        assert denied["status"] == "failed" and denied["code"] == "language_unavailable_for_cpu"
        message = "".join(denied["evidence_boundary"])
        assert "FX5U" in message and "未提供 LD" in message and "用户确认" in message
        assert all(a["arguments"].get("language") != "st" for a in denied["next_actions"])
        assert not Path(args["output_path"]).exists()

    _run(tmp_path, exercise)


def test_mcp_ld_fb_restrictions_stay_in_ladder(tmp_path, monkeypatch):
    from tests.test_gx3_ladder_fb import _spec

    source, output_path = tmp_path / "source.gx3", tmp_path / "edit.gx3"
    source.write_bytes(blank_ladder(tmp_path))
    monkeypatch.setattr("application.gx3_authoring._native_adapter", lambda: pytest.fail("unexpected native write"))

    async def exercise(client, call, tools):
        ref = (await call("inspect_gx3_project", path=str(source)))["gx3_ref"]
        for data_type, category in [("ST_Status", "VAR_INPUT"), ("ST_Missing", "VAR_INPUT"), ("ARRAY[0..3] OF WORD", "VAR"),
                                    ("ARRAY[0..2] OF ST_RobotIn", "VAR_OUTPUT"), ("WORD", "VAR_INPUT"),
                                    ("TIME", "VAR"), ("STRING[16]", "VAR_OUTPUT"), ("DWORD", "VAR_IN_OUT"),
                                    ("ST_RobotIn", "VAR_IN_OUT")]:
            fb = _spec()
            fb["local_labels"][0].update({"data_type": data_type, "class": category})
            args = dict(gx3_ref=ref, output_path=str(output_path), new_pous=[fb])
            Draft202012Validator(tools["edit_gx3_project"].input_schema).validate(args)
            error = await call("edit_gx3_project", **args)
            assert error["code"] == "invalid_declarations" and not output_path.exists()
            assert "KeepRun.RequestBit" in error["message"] and f"{category} {data_type}" in error["message"]
            assert "用户确认" in error["message"] and "Structured Text" not in error["message"]
            retry, = error["next_actions"]
            assert retry == dict(tool="edit_gx3_project", arguments=dict(gx3_ref=ref),
                                 required_arguments=["output_path", "new_pous"])
        wrong = await call("edit_gx3_project", gx3_ref=ref, output_path=str(output_path),
                           new_pous=[dict(_spec(), pou_type="program")])
        assert wrong["code"] == "INVALID_ARGUMENTS" and "function_block" in wrong["message"]
        assert "用户确认" in wrong["message"] and wrong["next_actions"][0]["tool"] == "edit_gx3_project"
        assert not output_path.exists()

    _run(tmp_path, exercise)


def test_mcp_ld_inout_draft_reports_missing_pin_before_native_import(tmp_path, monkeypatch):
    from tests.test_gx3_ladder_fb import _spec

    monkeypatch.setattr("gx3.lddb.pou_names", lambda metadata, guids: ["ProgPou"])
    source, dest = tmp_path / "source.gx3", tmp_path / "result.gx3"
    source.write_bytes(blank_ladder(tmp_path))
    monkeypatch.setattr("application.gx3_authoring._native_adapter", lambda: pytest.fail("unexpected native write"))

    async def exercise(client, call, tools):
        fb = _spec()
        fb["local_labels"][0]["class"] = "VAR_IN_OUT"
        ref = (await call("inspect_gx3_project", path=str(source)))["gx3_ref"]
        args = dict(gx3_ref=ref, output_path=str(dest), new_pous=[fb],
                    local_labels=[dict(pou="ProgPou", declarations=[dict(name="RunA", data_type="KeepRun")])],
                    ld_rungs=dict(source="ProgPou", rungs=[dict(fb_call=dict(instance="RunA"))]))
        validator = Draft202012Validator(tools["edit_gx3_project"].input_schema)
        for fields in ({}, {"inputs": {"RequestBit": "M10"}}, {"outputs": {"RequestBit": "M10"}}):
            args["ld_rungs"]["rungs"][0]["fb_call"] = dict(instance="RunA", **fields)
            validator.validate(args)
            error = await call("edit_gx3_project", **args)
            assert error["code"] == "invalid_ladder_import" and not dest.exists()
            assert all(text in error["message"] for text in ("in_outs", "RequestBit", "用户确认"))
        node = args["ld_rungs"]["rungs"][0]["fb_call"] = dict(instance="RunA", in_outs={"RequestBit": "M10"})
        validator.validate(args)
        node["in_outs"]["RequestBit"] = 1
        assert not validator.is_valid(args)

    _run(tmp_path, exercise)


def _structure_label_db(tmp_path, packet):
    """Give the mock native save the derived globals and pins emitted by the XML writer."""
    rows, cells, dimensions = [], [], []
    fb = packet.find(".//{*}pou[@pouType='functionBlock']")
    rows.append(("fb", -1, -1))
    cells.append(("fb", -1, 2, fb.get("name"), 0))
    for group, parent, category in (("g", packet.find(".//{*}globalVars"), "VAR_GLOBAL"),
                                    ("fb", fb.find("./{*}interface/{*}inputVars"), "VAR_INPUT"),
                                    ("fb", fb.find("./{*}interface/{*}outputVars"), "VAR_OUTPUT")):
        for variable in parent.findall("./{*}variable"):
            derived = variable.find("./{*}type//{*}derived")
            if derived is None:
                continue
            index = len(rows)
            rows.append((group, index, index))
            cells.extend([(group, index, 1, category, 0), (group, index, 2, variable.get("name"), 0),
                          (group, index, 3, derived.get("name"), 99)])
            for axis, dim in enumerate(variable.findall("./{*}type/{*}array/{*}dimension"), 1):
                start = int(dim.get("lower"))
                dimensions.append((group, index, axis, start, int(dim.get("upper")) - start + 1))
    return db(tmp_path, "structure-labels", """
        CREATE TABLE ColumnDefineMst (ColumnID INTEGER);
        CREATE TABLE ColumnMappingMst (LabelTypeID INTEGER);
        CREATE TABLE LabelTbl (LabelID TEXT, LabelTypeID INTEGER);
        CREATE TABLE RowTbl (LabelID TEXT, RowID INTEGER, RowNo INTEGER);
        CREATE TABLE ColumnDataTbl (LabelID TEXT, RowID INTEGER, ColumnID INTEGER, ColumnStrValue TEXT, ColumnIntValue INTEGER);
        CREATE TABLE ArrayInfoTbl (LabelID TEXT, RowID INTEGER, ArrayNo INTEGER, StartNo INTEGER, ArrayCount INTEGER);
        CREATE TABLE RowRelationTbl (LabelID TEXT, RowID INTEGER, RelatedLabelID TEXT);
        CREATE TABLE DeviceAssignTbl (LabelID TEXT);
        CREATE TABLE StructureLayerTbl (LabelID TEXT);
        CREATE TABLE InstanceLayerTbl (LabelID TEXT);
        INSERT INTO LabelTbl VALUES ('g',5122), ('fb',5126);
    """, [("INSERT INTO RowTbl VALUES (?,?,?)", rows), ("INSERT INTO ColumnDataTbl VALUES (?,?,?,?,?)", cells),
          ("INSERT INTO ArrayInfoTbl VALUES (?,?,?,?,?)", dimensions)])


@pytest.mark.parametrize("input_type", ["ST_RobotIn", "ST_Status"])
def test_mcp_ld_struct_fb_one_edit_stages_definition_then_binds_program(tmp_path, monkeypatch, input_type):
    from xml.etree import ElementTree as ET
    from gxworks3.project_xml import declaration_import_xml, ladder_mld_import_xml
    from tests.test_gx3_ladder_fb import _robot_call, _robot_declarations, project

    monkeypatch.setattr("gx3.lddb.pou_names", lambda metadata, guids: ["ProgPou"])
    _mock_create(monkeypatch, blank_ladder(tmp_path))
    args = _robot_declarations()
    if input_type == "ST_Status":
        args["structs"].append(dict(name="ST_Status", fields=[dict(name="bEnable", data_type="BOOL")]))
        args["global_labels"][0]["data_type"] = "ARRAY[0..2] OF ST_Status"
        fb = args["new_pous"][0]
        fb["local_labels"][0]["data_type"] = "ST_Status"
        fb["rungs"] = [rung(contact("stIn.bEnable"), output("OUT", "stOut.bReady"))]
    local = [dict(name="RobotA", data_type="FB_RobotCtrl")]
    original = project()
    original.find(".//{*}pou[@name='MainPou']").set("name", "ProgPou")
    stages = []

    def declare(self, before, saved, *, plc_model, stage_ladder_calls, **declarations):
        assert stage_ladder_calls and declarations == args
        packet = ET.fromstring(declaration_import_xml(original, plc_model, **declarations))
        assert packet.find(".//{*}bodyMLD/{*}instruction").get("content") == "LD stIn.bEnable"
        original.find(".//{*}dataTypes").extend(packet.findall(".//{*}dataType"))
        original.find(".//{*}pous").append(packet.find(".//{*}pou"))
        original.find(".//{*}configuration").append(packet.find(".//{*}globalVars"))
        saved.write_bytes(archive({**read_container(before).members, "LabelData.db": _structure_label_db(tmp_path, packet)}))
        stages.append("declarations")
        return SimpleNamespace(import_version=None)

    def wire(self, before, saved, ladder, *, plc_model, pou_name, local_labels, verify_fbs, **options):
        assert stages == ["declarations"] and pou_name == "ProgPou" and local_labels == local
        assert list(verify_fbs) == args["new_pous"] and options["target"].name == pou_name
        _, _, lines, _ = ladder_mld_import_xml(original, ladder, cpu=plc_model, pou_name=pou_name,
                                               local_labels=local_labels)
        assert "MOVE g_stRB_In[1] RobotA.stIn" in lines and "MOVE RobotA.stOut g_stRB_Out[1]" in lines
        assert f"stIn IN:{input_type}" in lines and "stOut OUT:ST_RobotOut" in lines
        saved.write_bytes(archive({**read_container(before).members, "wired.txt": b"compiled"}))
        stages.append("ladder")
        return CompileAndReopenReceipt("passed", None,
            CompileReceipt("passed", compiled_after=True, errors=0, warnings=0, check_program=True, check_warnings=0),
            cold_reopen=ColdReopenReceipt("passed", compiled=True, cpu=plc_model, pous=(pou_name, "FB_RobotCtrl")))

    monkeypatch.setattr(GxWorks3Adapter, "import_project_declarations", declare)
    monkeypatch.setattr(GxWorks3Adapter, "import_ladder_and_reopen", wire)

    async def exercise(client, call, tools):
        created = await call("create_gx3_project", plc_model="FX5U", language="ladder",
                             output_path=str(tmp_path / "empty.gx3"))
        payload = dict(gx3_ref=created["gx3_ref"], output_path=str(tmp_path / "wired.gx3"), **args,
                       local_labels=[dict(pou="ProgPou", declarations=local)],
                       ld_rungs=dict(source="ProgPou", rungs=[_robot_call()]))
        Draft202012Validator(tools["edit_gx3_project"].input_schema).validate(payload)
        result = await call("edit_gx3_project", **payload)
        assert result["status"] == "passed" and result["compile_state"] == "compiled"
        assert stages == ["declarations", "ladder"]
        assert result["ladder_fb_readback"] == dict(compile="matched", cold_reopen="matched")
        offset, rows = 0, []
        while offset is not None:
            page = await call("inspect_gx3_project", path=result["output_path"], include_declarations=True,
                              offset=offset, limit=1)
            rows.extend(page["declarations"])
            assert page["next_offset"] in (None, offset + 1)
            offset = page["next_offset"]
        assert len(rows) == page["total_declarations"] == 4
        shape = [dict(index=1, start=0, count=3)]
        assert {r["name"]: (r["owner"], r["class_name"], r["data_type"], r["dimensions"]) for r in rows} == {
            "g_stRB_In": (None, "VAR_GLOBAL", input_type, shape),
            "g_stRB_Out": (None, "VAR_GLOBAL", "ST_RobotOut", shape),
            "stIn": ("FB_RobotCtrl", "VAR_INPUT", input_type, []),
            "stOut": ("FB_RobotCtrl", "VAR_OUTPUT", "ST_RobotOut", []),
        }

    _run(tmp_path, exercise)


def test_mcp_ld_program_and_requested_st_fb_read_back_by_pou(tmp_path, monkeypatch):
    from xml.etree import ElementTree as ET
    from gxworks3.project_xml import declaration_import_xml
    from tests.test_gx3_ladder_fb import project as ladder_project
    from tests.test_gx3_ld_builder import END

    members = dict(read_container(blank_ladder(tmp_path)).members)
    members["31_StepInfo.db"] = db(tmp_path, "steps",
        "CREATE TABLE T_Block (Pos REAL, BlockID TEXT, StepSize INTEGER, BodyID INTEGER)",
        [("INSERT INTO T_Block VALUES (1, ?, 1, 42)", [(END[0],)])])
    members["ConvertData/3/PouLinkOrder.info"] = "31\n"
    members["ConvertData/3/Program.qpg"] = b"\x10\0" + "ProgPou\0".encode("utf-16le")
    _mock_create(monkeypatch, archive(members))
    fb = dict(name="FB_Monitor", pou_type="function_block", language="st", st_text="M10 := X0;")

    def save_declarations(self, source, saved, *, plc_model, new_pous):
        assert new_pous == [fb]
        xml = ET.fromstring(declaration_import_xml(ladder_project(), plc_model, new_pous=new_pous))
        definition = xml.find(".//{*}pou[@name='FB_Monitor']")
        assert definition.get("pouType") == "functionBlock"
        body = definition.find("./{*}body/{*}ST/{*}html").text
        assert body == fb["st_text"]
        contents = f"FUNCTION_BLOCK {definition.get('name')}\n{body}\nEND_FUNCTION_BLOCK"
        stdb = db(tmp_path, "monitor", "CREATE TABLE StBlocks (id TEXT PRIMARY KEY, pos REAL, data TEXT)",
                  [("INSERT INTO StBlocks VALUES (?, 1, ?)", [(ST, contents)])])
        saved.write_bytes(archive({**read_container(source).members, ST_MEMBER: stdb}))
        return SimpleNamespace(import_version=None)

    monkeypatch.setattr(GxWorks3Adapter, "import_project_declarations", save_declarations)

    async def exercise(client, call, tools):
        created = await call("create_gx3_project", plc_model="FX5U", language="ladder",
                             output_path=str(tmp_path / "empty.gx3"))
        edit = created["next_actions"][0]
        assert edit["tool"] == "edit_gx3_project" and edit["arguments"]["gx3_ref"] == created["gx3_ref"]
        result = await call(edit["tool"], **edit["arguments"], output_path=str(tmp_path / "mixed.gx3"),
                            new_pous=[fb], ld_rungs=dict(rungs=[rung(contact("X1"), output("OUT", "Y1"))]))
        assert result["status"] == "passed" and result["applied_edits"] == 2
        rows = []
        offset = 0
        while offset is not None:
            page = await call("inspect_gx3_project", path=result["output_path"], limit=1, offset=offset)
            rows.extend((s["pou"], s["kind"], s["language"]) for s in page["sources"])
            offset = page["next_offset"]
        assert sorted(rows) == [("FB_Monitor", "FUNCTION_BLOCK", "ST"), ("ProgPou", "PROGRAM", "LD")]

    _run(tmp_path, exercise)


def test_mcp_and_workbench_keep_each_requested_pou_language():
    from application.dsh_jobs import SYSTEM_PROMPT
    from application.prompts import ANALYSIS_SYSTEM_PROMPT
    from integrations.mcp.server import LOCAL_SERVER_INSTRUCTIONS, WORKFLOW_INSTRUCTIONS

    for prompt in (WORKFLOW_INSTRUCTIONS, LOCAL_SERVER_INSTRUCTIONS):
        assert "per POU (Program/FB/Function)" in prompt and "LD Program + ST FB" in prompt
        assert "user confirmation before any language change" in prompt and "LD FB to ST FB" in prompt
    for prompt in (SYSTEM_PROMPT, ANALYSIS_SYSTEM_PROMPT):
        assert "每个 POU" in prompt and "LD 主程序 + ST FB" in prompt
        assert "等待用户明确确认" in prompt and "LD FB 改为 ST FB" in prompt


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
        assert checked["next_actions"][0]["tool"] == "validate_gx3_ladder"
        assert "用户确认" in "".join(checked["evidence_boundary"])
        checked = await call("validate_gx3_ladder", plc_model="FX5U", rungs=[dict(fb_call=dict(instance="fbRun"))])
        create, edit = checked["next_actions"]
        assert create["arguments"]["language"] == "ladder" and "initial_rungs" not in create["required_arguments"]
        assert edit["tool"] == "edit_gx3_project" and "ld_rungs" in edit["required_arguments"]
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
        assert denied["static_summary"]["errors"] == 1 and denied["static_summary"]["status"] == "failed"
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
        assert checked["native_summary"]["warning_total"] == 0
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


def test_decoded_step_warning_with_rung_or_device_comments(tmp_path, monkeypatch):
    from plc.scan_diagnostics import STEP
    _mock_create(monkeypatch, blank_ladder(tmp_path))
    button = rung(contact('X4', 'rising'), output('SET', 'M30'))
    rungs = [
        button, rung(group('parallel', contact('X0'), contact('M30')), output('OUT', 'M40')),
        *(rung(dict(kind='compare', op='=', left='D53', right=k), output('OUT', f'M{60+k}'))
          for k in (0, 1)),
        *(rung(group('series', contact(f'M{60+k}'), contact('M40')), output('MOV', k + 1, 'D53'))
          for k in (0, 1)),
    ]

    async def exercise(client, call, tools):
        no_intent = await call('validate_gx3_ladder', plc_model='FX5U', rungs=rungs)
        assert no_intent['warning_count'] == 0
        checked = await call('validate_gx3_ladder', plc_model='FX5U',
                             rungs=[dict(button, comment='单步按钮'), *rungs[1:]])
        created = await call('create_gx3_project', plc_model='FX5U', language='ladder',
                             initial_rungs=rungs, device_comments={'X4': '单步按钮'},
                             output_path=str(tmp_path / 'step.gx3'))
        assert created['status'] == 'passed'
        for check in (checked, created['ladder_static_check']):
            assert check['warning_count'] == 1 and check['error_count'] == 0
            warning, = check['diagnostics']
            assert warning['code'] == STEP and 'permit=X4->M30->M40' in warning['evidence']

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

    # The synthetic END-only database has no project metadata. Model an identified
    # Program here so the edit actually reaches the adapter under test.
    monkeypatch.setattr("gx3.lddb.pou_names", lambda metadata, guids: ["ProgPou"])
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
        assert result["next_actions"][0]["tool"] == "validate_gx3_ladder"
        assert "用户确认" in "".join(result["evidence_boundary"])
        assert result["compile"]["xml_import"] == dict(hresult=1, return_code=6403, errors=136)
        assert result["compile"]["ladder_import_diagnostic"] == details
        edited_path = tmp_path / "edited.gx3"
        result = await call("edit_gx3_project", path=str(base), output_path=str(edited_path),
                            ld_rungs={"rungs": extended})
        assert result["code"] == "ladder_readback_mismatch" and not edited_path.exists()
        assert result["compile"]["readback_diff"] == diff
        read, = result["next_actions"]
        assert read["tool"] == "read_gx3_source" and read["arguments"]["kind"] == "ld"
        assert "用户确认" in "".join(result["evidence_boundary"])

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
        impacts = {check["language"]: check["reference_impact"] for check in result["static_checks"]}
        assert any(row["symbol"] == "D0" and row["access"] == "write" for row in impacts["st"]["added"])
        assert impacts["inline_st"]["added_count"] == 0  # D90 was already written.
        assert {row["symbol"] for row in impacts["inline_st"]["removed"]} == {"M19", "D10"}
        offline = result["engineering_delivery"]
        assert offline["required_checks"] == ["save"] and offline["goal_status"] == "passed"
        assert offline["checks"]["compile"] == offline["checks"]["scenarios"] == "not_run"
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
        assert edited["static_summary"]["checked_blocks"] == 0 and edited["static_summary"]["status"] == "unverified"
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


@pytest.mark.parametrize("code,diff", [
    ("fb_conversion_failed", dict(phase="referenced", reason="Native OUT transfer differs for TempConvert0.refA.")),
    ("declaration_readback_mismatch", dict(reason="Temporary FB label remains: TempArg0.")),
])
def test_bound_ld_fb_contact_preserves_static_and_readback_evidence(tmp_path, monkeypatch, code, diff):
    from gx3.lddb import LadderTarget

    source = tmp_path / "contact.gx3"
    source.write_bytes(blank_ladder(tmp_path))
    destination = tmp_path / "edited.gx3"
    cell = dict(kind="contact", pos=(0, 0), polarity="normally_open",
                operands=[dict(label_id="42", symbol="Gate", label_type="BOOL")])
    fb = dict(member=LD_MEMBER, name="Latch", kind="FUNCTION_BLOCK", label_id="42",
              blocks=[dict(id="r1", cells=[cell])])
    monkeypatch.setattr("application.gx3_authoring._select_edit_source",
                        lambda entry, kind, selector: (fb, dict(source_id=LD_MEMBER)))
    monkeypatch.setattr("gx3.lddb.bind_ladder_target", lambda project, selected, snapshot:
                        LadderTarget(LD_MEMBER, "Latch", "functionBlock", "42", (("VAR", "Gate", "BOOL"),), snapshot))

    conversion = dict(caller="ProgPou", final_method="BuildProject", temporary_files=[],
                      existing_instance=False, temporary_symbol_count=2)

    def fail(self, before, after, ladder, **options):
        assert ladder.contact == ("LD Gate", "LDI Gate")
        return CompileAndReopenReceipt("failed", code, readback_diff=diff, fb_conversion=conversion)

    monkeypatch.setattr(GxWorks3Adapter, "import_ladder_and_reopen", fail)

    async def exercise(client, call, tools):
        reply = await call("edit_gx3_project", path=str(source), output_path=str(destination),
                           ld_rungs=dict(source=LD_MEMBER, contact=dict(block_id="r1", symbol="Gate", expected="no")))
        assert reply["code"] == code and not destination.exists()
        assert reply["compile"]["readback_diff"] == diff and reply["compile"]["fb_conversion"] == conversion
        check = reply["ladder_static_check"]
        assert check["status"] == "passed" and check["write_path"] == "bodyMLD"
        assert check["plc_model"] == "FX5U" and check["source_id"] == LD_MEMBER
        assert check["rung_count"] == 1 and not check["diagnostics"] and not check["truncated"]
        assert check["supported_ops"] == dict(conditions=["no", "nc"], outputs=[])

    _run(tmp_path, exercise)


def test_extended_ladder_edit_with_first_native_comment_import_keeps_source_binding(tmp_path, monkeypatch):
    monkeypatch.setattr("gx3.lddb.pou_names", lambda metadata, guids: ["ProgPou"])
    original = blank_ladder(tmp_path)
    source = tmp_path / "original.gx3"
    source.write_bytes(original)
    destination = tmp_path / "with-comments.gx3"
    comments = {"D28": "设定温度"}
    assert not read_container(original).with_suffix("_DC.db")
    calls = []

    def import_comments(self, before, after, *, plc_model, device_comments):
        assert before.read_bytes() == original and plc_model == "FX5U" and device_comments == comments
        members = dict(read_container(before).members)
        members["_Project.txc"] = b"synthetic native registration"
        members[COMMENT_MEMBER] = db(after.parent, "native-comments", COMMENT_SCHEMA)
        after.write_bytes(edit_device_comments(archive(members), device_comments, member=COMMENT_MEMBER).raw)
        calls.append("comments")

    def import_ladder(self, before, after, ladder, **options):
        staged = read_container(before)
        assert staged.fingerprint != read_container(original).fingerprint
        target = options["target"]
        assert target.snapshot == staged.fingerprint and target.member == LD_MEMBER and target.name == "ProgPou"
        assert options["expected_comments"] == comments and options["plc_model"] == "FX5U"
        assert ladder.instructions == ("LD SM400", "EMOV E60 D28")
        after.write_bytes(archive({**staged.members, "compiled-metadata.txt": b"compiled"}))
        calls.append("ladder")
        return CompileAndReopenReceipt("passed", None,
            CompileReceipt("passed", compiled_after=True, errors=0, warnings=0, check_program=True, check_warnings=0),
            cold_reopen=ColdReopenReceipt("passed", compiled=True, cpu="FX5U", pous=("ProgPou",),
                                          comment_visibility=CommentVisibilityReceipt("verified", 1, 1, 1)))

    monkeypatch.setattr(GxWorks3Adapter, "import_device_comments", import_comments)
    monkeypatch.setattr(GxWorks3Adapter, "import_ladder_and_reopen", import_ladder)

    async def exercise(client, call, tools):
        reply = await call("edit_gx3_project", path=str(source), output_path=str(destination),
                           ld_rungs=dict(rungs=[rung([], output("EMOV", 60, "D28"))]),
                           device_comments=comments, verify_output=True)
        assert reply["status"] == "passed" and reply["compile_state"] == "compiled"
        assert reply["ladder_static_check"]["write_path"] == "bodyMLD"
        assert reply["engineering_delivery"]["goal_status"] == "passed"
        assert reply["comment_registration"] == "native_registered" and reply["device_comment_count"] == 1
        assert reply["output_check"]["comment_differences"] == 0 and reply["applied_edits"] == 2
        assert calls == ["comments", "ladder"] and source.read_bytes() == original
        assert read_container(destination).members["compiled-metadata.txt"] == b"compiled"
        assert (await call("trace_gx3_device", gx3_ref=reply["gx3_ref"], device="D28"))["comment"] == comments["D28"]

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
        assert failed["native_summary"]["errors"] == 1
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
        isolated = check_only["engineering_delivery"]
        assert isolated["goal_status"] == "passed" and isolated["required_checks"] == ["compile", "cold_reopen"]
        assert isolated["checks"]["save"] == "not_requested" and isolated["artifact"]["artifact_id"] is None
        assert check_only["compile"]["check_program_enabled"] is True and check_only["compile"]["check_warnings"] == 4
        summary = check_only["native_summary"]
        assert (summary["warnings"], summary["check_warnings"], summary["warning_total"]) == (1, 4, 5)
        assert "程序检查警告 4" in summary["message"]
        assert any("4 条 check_warnings" in item and "static_diagnostics" in item for item in check_only["evidence_boundary"])
        disabled = await call("compile_gx3_project", path=str(source), check_program=False)
        assert disabled["status"] == "passed" and disabled["compile"]["check_program_enabled"] is False
        assert disabled["compile"]["check_warnings"] == 0
        assert disabled["native_summary"]["check_warnings"] is disabled["native_summary"]["warning_total"] is None
        assert "未启用" in disabled["native_summary"]["message"]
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
        assert unavailable["native_summary"]["warning_total"] is None
        assert unavailable["engineering_delivery"]["goal_status"] == "blocked"
    _run(tmp_path, exercise)


def test_delivery_compares_two_scenarios_against_compiled_bytes_and_keeps_prior_edit(tmp_path, monkeypatch):
    from gxworks3.adapter import SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    source = tmp_path / "original.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch)
    compile_native = GxWorks3Adapter.compile_and_reopen_gx3
    observed = []
    compiled = []

    def compile_copy(self, input_path, **options):
        reply = compile_native(self, input_path, **options)
        members = dict(read_container(input_path).members)
        members["compiled-metadata.txt"] = b"separate output"
        compiled.append(archive(members))
        options["save_output_path"].write_bytes(compiled[-1])
        return reply

    def run(self, raw, steps, *, plc_model, timeout):
        observed.append(raw)
        assert raw == compiled[-1]
        mismatch = len(observed) == 2
        if mismatch:
            from application.gx3_compile_requests import GX3CompileRequests
            reader = GX3CompileRequests(tmp_path / "workspace", tmp_path / "state")
            progress = reader.status("sequence1", scenario_id="start")
            assert progress["request"]["state"] == "verifying"
            assert progress["scenario"]["observation"]["steps"][0]["values"] == {"Y3": 1}
            assert progress["result"]["engineering_delivery"]["goal_status"] == "running"
        status, code = ("failed", "assertion_mismatch") if mismatch else ("passed", None)
        rows = []
        for i, step in enumerate(steps):
            failed = mismatch and i == 3
            rows.append(SimulatorScenarioStepReceipt(
                i, step["label"], not failed, {"Y3": int(not failed)},
                {"Y3": {"expected": 1, "actual": 0}} if failed else {}, None))
        return SimulatorScenarioReceipt(status, code, SimulationReceipt(status, code, active=True, stopped=True),
                                        steps=tuple(rows), completed_writes=tuple(s["writes"] for s in steps))

    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", compile_copy)
    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", run)
    steps = [{"label": f"observe-{i}", "writes": {"X0": 1}, "reads": ["Y3"], "expect": {"Y3": 1}}
             for i in range(1, 5)]
    plans = [{"id": "start", "steps": steps[:1]}, {"id": "restart", "steps": steps}]
    command = dict(path=str(source), save_output_path=str(tmp_path / "published.gx3"),
                   request_key="sequence1", scenarios=plans)
    previous = {}

    async def submit(client, call, tools):
        reply = await call("compile_gx3_project", **command)
        assert "request" in reply, reply
        assert reply["request"]["state"] == "completed" and reply["status"] == "passed"
        goal = reply["engineering_delivery"]
        previous.update(goal)
        assert goal["artifact"]["task_id"] == reply["request"]["task_id"]
        assert goal["goal_status"] == "failed"
        assert reply["next_actions"][0] == {"tool": "get_gx3_compile_status",
                                            "arguments": {"request_key": "sequence1", "scenario_id": "restart"}}
        assert "recheck_of" in reply["evidence_boundary"][-1]
        assert goal["checks"] == dict(save="passed", compile="passed", cold_reopen="passed", scenarios="failed")
        first, second = goal["scenarios"]
        assert first["status"] == "passed" and second["repair_allowed"]
        failure = second["failure"]
        assert failure["step_number"] == 4 and failure["step_index"] == 3 and failure["label"] == "observe-4"
        assert failure["address"] == "Y3" and (failure["expected"], failure["actual"]) == (1, 0)
        assert any(row["member"] == ST_MEMBER for row in failure["writers"])
        assert observed == [compiled[0]] * 2 and compiled[0] != source.read_bytes()

    async def reconnect(client, call, tools):
        replay = await call("compile_gx3_project", **command)
        assert replay["request"]["replayed"] and replay["engineering_delivery"] == previous
        query = await call("get_gx3_compile_status", request_key="sequence1", scenario_id="start")
        assert query["scenario"]["plan"] == plans[0]
        assert query["scenario"]["observation"]["steps"][0]["values"] == {"Y3": 1}
        changed = await call("compile_gx3_project", **dict(command, scenarios=plans[:1]))
        assert changed["code"] == "GX3_REQUEST_CONFLICT"
        assert changed["next_actions"][0]["arguments"] == {"request_key": "sequence1"}
        invalid = await call("compile_gx3_project", **dict(command, request_key="mixed", recheck_of="sequence1"))
        assert invalid["code"] == "INVALID_ARGUMENTS" and "scenarios" in invalid["message"]
        conflict = await call("compile_gx3_project", **dict(command, request_key="collision"))
        assert conflict["code"] == "GX3_OUTPUT_EXISTS" and not Path(conflict["suggested_output_path"]).exists()
        assert len(observed) == 2 and len(compiled) == 1
        edit = await call("edit_gx3_project", path=command["save_output_path"], output_path=str(tmp_path / "edited.gx3"),
                          st_edits=[{"st_text": "Y3 := X0;"}])
        fresh = edit["engineering_delivery"]
        assert fresh["artifact"]["source_id"] == previous["artifact"]["artifact_id"]
        assert not fresh["scenarios"] and fresh["checks"]["compile"] == "not_run"
        fixed = await call("compile_gx3_project", path=edit["output_path"], recheck_of="sequence1",
                           save_output_path=str(tmp_path / "fixed.gx3"), request_key="sequence2")
        goal = fixed["engineering_delivery"]
        assert goal["artifact"]["source_id"] == fresh["artifact"]["artifact_id"]
        assert goal["artifact"]["recheck_of"] == previous["artifact"]["artifact_id"]
        assert [s["revision"] for s in goal["scenarios"]] == [s["revision"] for s in previous["scenarios"]]
        rerun = await call("get_gx3_compile_status", request_key="sequence2", scenario_id="restart")
        assert rerun["scenario"]["plan"] == plans[1] and rerun["scenario"]["observation"]["passed"]
        assert goal["goal_status"] == "passed" and goal["artifact"]["artifact_id"] != previous["artifact"]["artifact_id"]
        assert len(compiled) == 2 and observed == [compiled[0]] * 2 + [compiled[1]] * 2
        old = await call("get_gx3_compile_status", request_key="sequence1", scenario_id="restart")
        assert old["result"]["engineering_delivery"] == previous
        assert old["scenario"]["observation"]["steps"][3]["values"] == {"Y3": 0}

    _run(tmp_path, submit)
    _run(tmp_path, reconnect)


@pytest.mark.parametrize("matches", [True, False])
def test_delivery_self_written_output_never_proves_behavior_or_justifies_repair(tmp_path, monkeypatch, matches):
    from gxworks3.adapter import SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    source = tmp_path / "input.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch)

    def run(self, raw, steps, **options):
        writes = steps[0]["writes"]
        passed = matches or "Y3" not in writes
        status, code = ("passed", None) if passed else ("failed", "assertion_mismatch")
        mismatch = {} if passed else {"Y3": {"expected": 1, "actual": 0}}
        return SimulatorScenarioReceipt(status, code, SimulationReceipt(status, code, active=True, stopped=True),
            steps=(SimulatorScenarioStepReceipt(0, None, passed, {"Y3": int(passed)}, mismatch, None,
                                               milliseconds=12),), completed_writes=(writes,))

    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", run)
    plans = [{"id": key, "steps": [{"writes": {address: 1}, "wait_ms": 0, "reads": ["Y3"], "expect": {"Y3": 1}}]}
             for key, address in (("loopback", "Y3"), ("independent", "X0"))]

    async def exercise(client, call, tools):
        reply = await call("compile_gx3_project", path=str(source), save_output_path=str(tmp_path / "out.gx3"),
                           request_key="evidence", scenarios=plans)
        assert reply["status"] == "passed"
        goal = reply["engineering_delivery"]
        assert goal["goal_status"] == ("blocked" if matches else "failed")
        first, second = goal["scenarios"]
        assert not first["repair_allowed"] and first["self_written_assertions"] == ["Y3"]
        assert second["status"] == "passed"
        if matches:
            assert first["reason"] == "self_written_only"
        else:
            assert first["failure"]["self_written"] and first["failure"]["writers"]
        detail = await call("get_gx3_compile_status", request_key="evidence", scenario_id="loopback")
        observation = detail["scenario"]["observation"]
        assert not observation["verified"] and observation["steps"][0]["actual_elapsed_ms"] == 12

    _run(tmp_path, exercise)


@pytest.mark.parametrize("same_step", [True, False])
@pytest.mark.parametrize("independent", ["Y3", "Y40"])
def test_delivery_prefers_independent_mismatch_across_all_steps(tmp_path, monkeypatch, same_step, independent):
    from gxworks3.adapter import SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    source = tmp_path / "mixed.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch)
    steps = [dict(label="first", writes={"M0": 1}, reads=["M0"], expect={"M0": 1})]
    if not same_step:
        steps.append(dict(label="second", reads=[], expect={}))
    steps[-1]["reads"].append(independent)
    steps[-1]["expect"][independent] = 1

    def run(self, raw, steps, **options):
        rows = tuple(SimulatorScenarioStepReceipt(index, step["label"], False,
            {key: 0 for key in step["reads"]}, {key: dict(expected=1, actual=0) for key in step["reads"]}, None)
            for index, step in enumerate(steps))
        return SimulatorScenarioReceipt("failed", "assertion_mismatch",
            SimulationReceipt("failed", "assertion_mismatch", active=True, stopped=True),
            steps=rows, completed_writes=tuple(step.get("writes", {}) for step in steps))

    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", run)

    async def exercise(client, call, tools):
        reply = await call("compile_gx3_project", path=str(source), save_output_path=str(tmp_path / "out.gx3"),
                           request_key="mixed", scenarios=[dict(id="mixed", steps=steps)])
        goal = reply["engineering_delivery"]
        scenario, = goal["scenarios"]
        assert goal["goal_status"] == scenario["status"] == "failed"
        assert scenario["self_written_assertions"] == ["M0"]
        failure = scenario["failure"]
        assert failure["address"] == independent and failure["step_number"] == len(steps)
        assert failure["label"] == steps[-1]["label"] and not failure.get("self_written")
        assert scenario["repair_allowed"] is (independent == "Y3")
        if independent == "Y3":
            assert any(row["member"] == ST_MEMBER for row in failure["writers"])
        else:
            assert failure["writers"] == []

    _run(tmp_path, exercise)


@pytest.mark.parametrize("failure", ["timeout", "not_started", "stop_unconfirmed", "cold_reopen", "interrupted"])
def test_delivery_does_not_repair_or_repeat_environment_failures(tmp_path, monkeypatch, failure):
    from gxworks3.adapter import SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    source = tmp_path / "input.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch, cold_pass=failure != "cold_reopen")
    calls = []

    def run(self, source, steps, **options):
        calls.append(steps)
        if len(calls) == 1:
            return SimulatorScenarioReceipt("passed", None, SimulationReceipt("passed", None, active=True, stopped=True),
                steps=(SimulatorScenarioStepReceipt(0, None, True, {"Y3": 1}, {}, None),), completed_writes=({},))
        if failure == "interrupted":
            raise OSError("connection lost")
        if failure == "stop_unconfirmed":
            return SimulatorScenarioReceipt("failed", "assertion_mismatch",
                SimulationReceipt("failed", "assertion_mismatch", active=True, stopped=False),
                steps=(SimulatorScenarioStepReceipt(0, None, False, {"Y3": 0},
                       {"Y3": {"expected": 1, "actual": 0}}, None),), completed_writes=({},))
        raise GxWorks3Error(failure, "environment")

    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", run)
    plans = [{"id": name, "steps": [{"reads": ["Y3"], "expect": {"Y3": 1}}]} for name in ("a", "b", "c")]
    command = dict(path=str(source), save_output_path=str(tmp_path / "out.gx3"), request_key="verify", scenarios=plans)

    async def exercise(client, call, tools):
        bad = await call("compile_gx3_project", **dict(command, scenarios=[plans[0], plans[0]]))
        assert bad["code"] == "INVALID_ARGUMENTS"
        bad = await call("compile_gx3_project", **command, recheck_of="other")
        assert bad["code"] == "INVALID_ARGUMENTS"
        invalid = dict(plans[1], steps=[{"reads": ["Y3"], "expect": {"Y4": 1}}])
        bad = await call("compile_gx3_project", **dict(command, scenarios=[plans[0], invalid]))
        assert bad["code"] == "invalid_scenario" and not calls
        await call("compile_gx3_project", **command)
        status = await call("get_gx3_compile_status", request_key="verify", scenario_id="a")
        goal = status["result"]["engineering_delivery"]
        first, second, third = goal["scenarios"]
        assert third["status"] == "not_run"
        if failure == "cold_reopen":
            assert not calls and goal["goal_status"] == "failed" and first["status"] == "not_run"
            assert goal["artifact"]["artifact_id"] is None and status["scenario"]["observation"] is None
            return
        assert goal["goal_status"] == "blocked" and first["status"] == "passed"
        assert status["scenario"]["observation"]["steps"][0]["values"]["Y3"] == 1
        assert second["status"] == "blocked" and not second["repair_allowed"]
        replay = await call("compile_gx3_project", **command)
        if failure == "interrupted":
            assert second["reason"] == status["request"]["state"] == "outcome_unknown"
            assert replay["code"] == "GX3_COMPILE_OUTCOME_UNKNOWN"
        else:
            assert second["reason"] == failure and replay["request"]["replayed"]
        assert len(calls) == 2

    _run(tmp_path, exercise)


def test_large_delivery_keeps_full_failure_details_in_the_keyed_receipt(tmp_path, monkeypatch):
    from gxworks3.adapter import SimulationReceipt, SimulatorScenarioReceipt, SimulatorScenarioStepReceipt

    source = tmp_path / "source.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch)
    label = "停机后确认" * 24
    plans = [{"id": f"test-{i}", "steps": [{"label": label, "reads": ["Y3"], "expect": {"Y3": 1}}]}
             for i in range(8)]

    def fail(self, source, steps, **options):
        return SimulatorScenarioReceipt("failed", "assertion_mismatch",
            SimulationReceipt("failed", "assertion_mismatch", active=True, stopped=True),
            steps=(SimulatorScenarioStepReceipt(0, label, False, {"Y3": 0},
                   {"Y3": {"expected": 1, "actual": 0}}, None),), completed_writes=({},))

    monkeypatch.setattr(GxWorks3Adapter, "simulate_scenario", fail)

    async def exercise(client, call, tools):
        reply = await call("compile_gx3_project", request_key="many", path=str(source),
                           save_output_path=str(tmp_path / "out.gx3"), scenarios=plans)
        goal = reply["engineering_delivery"]
        assert goal["scenario_details_truncated"] and goal["goal_status"] == "failed"
        assert len(goal["scenarios"]) == 8 and all(s["status"] == "failed" for s in goal["scenarios"])
        raw = await client.call_tool("get_gx3_compile_status", {"request_key": "many", "scenario_id": "test-7"})
        data = raw.structured_content["data"]
        assert data["scenario"]["observation"]["steps"][0]["label"] == label
        assert data["result"]["engineering_delivery"]["scenarios"][7]["failure"]["writers"]

    _run(tmp_path, exercise)


def test_keyed_compile_reconnects_without_project_or_live_ref(tmp_path, monkeypatch):
    raw = _raw(tmp_path)
    source, output = tmp_path / "input.gx3", tmp_path / "compiled.gx3"
    source.write_bytes(raw)
    _mock_compile(monkeypatch, warnings=1)
    compile_once = GxWorks3Adapter.compile_and_reopen_gx3
    invocations = []

    def count(self, input_path, **options):
        invocations.append(input_path.read_bytes())
        return compile_once(self, input_path, **options)

    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", count)
    command = {"request_key": "release-01", "save_output_path": str(output)}
    original = {}

    async def submit(client, call, tools):
        query = tools["get_gx3_compile_status"]
        assert query.annotations.read_only_hint
        Draft202012Validator.check_schema(query.input_schema)
        Draft202012Validator.check_schema(query.output_schema)
        command["gx3_ref"] = (await call("inspect_gx3_project", path=str(source)))["gx3_ref"]
        result = await call("compile_gx3_project", **command)
        assert result["request"]["state"] == "completed" and not result["request"]["replayed"]
        assert result["gx3_ref"] and result["output_path"] == str(output)
        original.update(result)

    _run(tmp_path, submit)
    source.write_bytes(b"the original file changed")

    async def reconnect(client, call, tools):
        status = await call("get_gx3_compile_status", request_key="release-01")
        assert status["request"]["task_id"] == original["request"]["task_id"]
        assert status["request"]["state"] == "completed"
        assert status["result"]["output_path"] == str(output)
        assert status["result"]["gx3_ref"] is None
        assert status["result"]["compile"] == original["compile"]
        assert status["result"]["native_summary"] == original["native_summary"]
        assert status["result"]["cold_reopen"] == original["cold_reopen"]
        retry = await call("compile_gx3_project", **command, check_program=True, timeout=90)
        assert retry["request"] == status["request"] and retry["request"]["replayed"]
        assert retry["output_path"] == str(output) and retry["gx3_ref"] is None
        for changed in ({"save_output_path": str(tmp_path / "other.gx3")}, {"timeout": 30},
                        {"gx3_ref": "different"}, {"check_program": False}, {"verify_output": True},
                        {"export_xml": True}):
            conflict = await call("compile_gx3_project", **{**command, **changed})
            assert conflict["code"] == "GX3_REQUEST_CONFLICT" and conflict["changed_fields"] == list(changed)
        another = await call("compile_gx3_project", **{**command, "request_key": "release-02"})
        assert another["code"] == "GX3_OUTPUT_EXISTS"
        assert (await call("get_gx3_compile_status", request_key="release-02"))["code"] == "GX3_REQUEST_NOT_FOUND"

    _run(tmp_path, reconnect)
    assert invocations == [raw] and output.read_bytes() == raw
    assert next((tmp_path / "state" / "gx3_compile_requests").rglob("input.gx3")).read_bytes() == raw


def test_keyed_compile_validates_scope_and_preserves_failure(tmp_path, monkeypatch):
    source, output = tmp_path / "input.gx3", tmp_path / "bad.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch, cold_pass=False)
    command = dict(request_key="bad", path=str(source), save_output_path=str(output))

    async def submit(client, call, tools):
        assert (await call("compile_gx3_project", path=str(source), request_key="bad"))["code"] == "INVALID_ARGUMENTS"
        assert (await call("compile_gx3_project", **{**command, "request_key": " "}))["code"] == "INVALID_ARGUMENTS"
        result = await call("compile_gx3_project", **command)
        assert result["request"]["state"] == "failed" and not output.exists()
        assert result["compile"]["status"] == "passed" and result["cold_reopen"]["status"] == "failed"
        source.write_bytes(b"replaced")
        retry = await call("compile_gx3_project", **command)
        assert retry["request"]["replayed"] and retry["cold_reopen"] == result["cold_reopen"]

    _run(tmp_path, submit)

    async def missing(client, call, tools):
        result = await call("get_gx3_compile_status", request_key="bad")
        assert result["code"] == "GX3_REQUEST_NOT_FOUND"

    monkeypatch.setenv("GXWORKS_MCP_CALLER_SCOPE", "another-client")
    _run(tmp_path, missing)
    runtime = build_default_tool_runtime()
    denied = runtime.invoke(ToolCall("x", "get_gx3_compile_status", {"request_key": "bad"}), build_tool_context({}))
    assert denied.data["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("failure", ["dispatch", "published", "timeout"])
def test_keyed_compile_never_reissues_an_uncertain_request(tmp_path, monkeypatch, failure):
    import application.gx3_compile_requests as requests

    source, output = tmp_path / "input.gx3", tmp_path / "target.gx3"
    source.write_bytes(_raw(tmp_path))
    _mock_compile(monkeypatch)
    original = GxWorks3Adapter.compile_and_reopen_gx3
    calls = []

    def unreliable(self, *args, **kwargs):
        calls.append(1)
        if failure == "dispatch":
            raise ConnectionError("worker connection lost")
        if failure == "timeout":
            raise GxWorks3Error("timeout", "no terminal receipt")
        return original(self, *args, **kwargs)

    write = requests.atomic_json

    def interrupted(path, row):
        if failure == "published" and row["state"] == "completed":
            assert output.exists()
            raise OSError("final receipt write failed")
        write(path, row)

    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", unreliable)
    monkeypatch.setattr(requests, "atomic_json", interrupted)
    command = dict(request_key="incomplete", path=str(source), save_output_path=str(output))

    async def submit(client, call, tools):
        result = await call("compile_gx3_project", **command)
        assert result["request"]["state"] == "outcome_unknown"
        assert result.get("status") != "passed"

    async def reconnect(client, call, tools):
        status = await call("get_gx3_compile_status", request_key="incomplete")
        assert status["request"]["state"] == "outcome_unknown"
        assert not (status["result"] or {}).get("output_path")
        retry = await call("compile_gx3_project", **command)
        assert retry["request"]["state"] == "outcome_unknown" and retry.get("status") != "passed"

    _run(tmp_path, submit)
    _run(tmp_path, reconnect)
    assert calls == [1]
    assert output.exists() == (failure == "published")


def test_keyed_compile_live_query_and_parallel_retry_use_one_worker(tmp_path, monkeypatch):
    from threading import Event

    source, output = tmp_path / "source.gx3", tmp_path / "result.gx3"
    source.write_bytes(_raw(tmp_path))
    command = dict(request_key="live", path=str(source), save_output_path=str(output))
    entered, release = Event(), Event()
    _mock_compile(monkeypatch)
    compile_once = GxWorks3Adapter.compile_and_reopen_gx3

    def hold(self, *args, **kwargs):
        assert not entered.is_set()
        entered.set()
        assert release.wait(8)
        return compile_once(self, *args, **kwargs)

    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", hold)

    async def exercise(client, call, tools):
        completed = {}

        async def submit():
            completed.update(await call("compile_gx3_project", **command))

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(submit)
            try:
                with anyio.fail_after(5):
                    while not entered.is_set():
                        await anyio.sleep(0.01)
                    status = await call("get_gx3_compile_status", request_key="live")
                    assert status["request"]["state"] == "dispatched" and status["result"] is None
                    with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as other:
                        retry = other.invoke(ToolCall("other", "compile_gx3_project", command))
                        assert retry.data["error"]["code"] == "GX3_COMPILE_IN_PROGRESS"
                        assert retry.data["error"]["request"]["task_id"] == status["request"]["task_id"]
            finally:
                release.set()
        assert completed["request"]["task_id"] == status["request"]["task_id"]
        assert completed["request"]["state"] == "completed"

    _run(tmp_path, exercise)


def test_keyed_compile_interruption_before_dispatch_and_workspace_isolation(tmp_path, monkeypatch):
    import application.gx3_compile_requests as requests

    source, output = tmp_path / "source.gx3", tmp_path / "output.gx3"
    source.write_bytes(_raw(tmp_path))
    command = dict(request_key="before", path=str(source), save_output_path=str(output))
    write = requests.atomic_json

    def fail_dispatch(path, row):
        if row["state"] == "dispatched":
            raise OSError("could not record dispatch")
        write(path, row)

    monkeypatch.setattr(requests, "atomic_json", fail_dispatch)
    monkeypatch.setattr(GxWorks3Adapter, "compile_and_reopen_gx3", lambda *_a, **_kw: pytest.fail("not dispatched"))

    async def exercise(client, call, tools):
        interrupted = await call("compile_gx3_project", **command)
        assert interrupted["code"] == "GX3_COMPILE_INTERRUPTED"
        assert interrupted["request"]["state"] == "interrupted"
        assert not interrupted["request"]["replayed"]
        monkeypatch.setattr(requests, "atomic_json", write)
        retry = await call("compile_gx3_project", **command)
        assert retry["code"] == "GX3_COMPILE_INTERRUPTED" and retry["request"]["replayed"]
        assert (await call("get_gx3_compile_status", request_key="before"))["request"]["state"] == "interrupted"
        with EngineeringSession(tmp_path / "different", state_dir=tmp_path / "state") as other:
            result = other.invoke(ToolCall("lookup", "get_gx3_compile_status", {"request_key": "before"}))
            assert result.data["error"]["code"] == "GX3_REQUEST_NOT_FOUND"

    _run(tmp_path, exercise)
    assert not output.exists()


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


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_st_ton_in_program_and_fb_is_a_derived_instance(cpu):
    from xml.etree import ElementTree as ET
    from application.gx3_authoring import GX3Authoring
    from gxworks3.project_xml import declaration_import_xml, preflight_st_declarations

    args = dict(
        local_labels=[dict(pou="ProgPou", declarations=[dict(name="tonWait", data_type="ton"),
                                                        dict(name="fbDelay", data_type="FB_Delay")])],
        new_pous=[dict(name="FB_Delay", pou_type="function_block",
                       local_labels=[dict(name="tonInside", data_type="TON"),
                                     {"name": "bEnabled", "class": "VAR_INPUT", "data_type": "BOOL"},
                                     {"name": "bReady", "class": "VAR_OUTPUT", "data_type": "BOOL"}],
                       st_text="tonInside(IN := bEnabled, PT := T#500ms); bReady := tonInside.Q;")])
    body = ("tonWait(IN := M0, PT := T#1s); "
            "fbDelay(EN := TRUE, bEnabled := tonWait.Q, bReady => M1);")
    report = GX3Authoring(None).validate_gx3_st(plc_model=cpu, st_text=body, **args)
    assert report["status"] == "passed" and not report["diagnostics"], report
    tree = ET.fromstring(declaration_import_xml(_project_xml(), cpu, **args))
    assert {node.get('name') for node in tree.findall('.//{*}variable')
            if node.find("./{*}type/{*}derived[@name='TON']") is not None} == {"tonWait", "tonInside"}
    assert not tree.findall(".//{*}pou[@name='TON']")
    for bad in [dict(initial=1), dict(device="D0")]:
        labels = [dict(name="gTimer", data_type="TON", **bad)]
        with pytest.raises(ValueError, match="scalar|device assignment"):
            preflight_st_declarations(cpu, {}, global_labels=labels)
        with pytest.raises(ValueError, match="scalar|device assignment"):
            declaration_import_xml(_project_xml(), cpu, global_labels=labels)


def test_xml_arrays_strings_and_existing_callable_interfaces():
    from xml.etree import ElementTree as ET
    from gxworks3.project_xml import declaration_import_xml

    root = _project_xml()
    pins = [{"name": "iRaw", "data_type": "INT", "class": "VAR_INPUT"}]
    original = ET.fromstring(declaration_import_xml(root, "FX5U", new_pous=[
        dict(name="F_Adjust", pou_type="function", return_type="INT", local_labels=pins, st_text="F_Adjust := iRaw;"),
        dict(name="FB_Monitor", pou_type="function_block", local_labels=pins, st_text="D10 := iRaw;")]))
    changes = [dict(pou="F_Adjust", declarations=[{"name": "iOffset", "data_type": "INT", "class": "VAR_INPUT"}]),
               dict(pou="FB_Monitor", declarations=[{"name": "bReady", "data_type": "BOOL", "class": "VAR_OUTPUT"},
                                                     {"name": "sMessage", "data_type": "STRING[16]"}])]
    xml = ET.fromstring(declaration_import_xml(original, "FX5U", local_labels=changes,
        global_labels=[dict(name="aTable", data_type="ARRAY [-1..2, 3..5, 1..4] OF INT")]))
    assert [(d.get("lower"), d.get("upper")) for d in xml.findall(".//{*}dimension")] == [
        ("-1", "2"), ("3", "5"), ("1", "4")]
    assert xml.find(".//{*}string").get("length") == "16"
    assert xml.find(".//{*}returnType/{*}INT") is not None
    assert xml.find(".//{*}outputVars/{*}variable").get("name") == "bReady"
    assert len(xml.findall(".//{*}variable[@name='iRaw']")) == 2
    assert xml.find(".//{*}pou[@name='F_Adjust']/{*}body/{*}ST/{*}html").text == "F_Adjust := iRaw;"
    for owner, name, error in [("F_Adjust", "other", "VAR_OUTPUT"), ("FB_Monitor", "iRaw", "change")]:
        with pytest.raises(ValueError, match=error):
            declaration_import_xml(original, "FX5U", local_labels=[dict(pou=owner, declarations=[
                {"name": name, "data_type": "INT", "class": "VAR_OUTPUT"}])])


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
    ({"global_labels": [{"name": "gBad", "data_type": "ARRAY[0..1,1..32768] OF INT"}]}, "bounds"),
    ({"global_labels": [{"name": "gBad", "data_type": "ARRAY[1..2,1..2,1..2,1..2] OF INT"}]}, "dimensions"),
    ({"global_labels": [{"name": "gBad", "data_type": "STRING[256]"}]}, "255"),
    ({"global_labels": [{"name": "gBad", "data_type": "ARRAY[1..2,1..2] OF INT", "initial": 1}]}, "scalar"),
    ({"global_labels": [{"name": "gBad", "data_type": "InventedType"}]}, "unsupported"),
    ({"global_labels": [{"name": "gBad", "data_type": "BOOL", "device": "D100"}]}, "device assignment"),
    ({"structs": [{"name": "ST_Bad", "fields": [{"name": "IF", "data_type": "BOOL"}]}]}, "identifier"),
    ({"local_labels": [{"pou": "ProgPou", "declarations":
                       [{"name": "vIn", "class": "VAR_INPUT", "data_type": "INT"}]}]}, "VAR_INPUT"),
    ({"new_pous": [{"name": "Fault", "pou_type": "program", "language": "ladder", "rungs": []}]},
     "LD new_pous requires function_block.*Confirm any language change"),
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

    fb = dict(name="MotorControl", pou_type="function_block", st_text="M0 := TRUE;", local_labels=[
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
