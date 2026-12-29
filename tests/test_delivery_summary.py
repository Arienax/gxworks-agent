# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Handoff artifacts use verified stored evidence and retain provenance and limits."""
import base64
from copy import deepcopy
import hashlib
import json

import pytest

from application.delivery import delivery_summary
from application.native_validation import NativeValidationService
from application.workbench import WorkbenchService
from tests.test_simulator_verification import version, _execute
from tests.test_web_fbd import service, generate, accept
from tests.test_native_validation import command


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_delivery_keeps_real_core_metadata_changes_and_typed_response(version, tmp_path):
    from integrations.web.workbench_contracts import DeliverySummary
    from plc.ir import canonical_sha256

    store, pid, base_id, program, base_folder = version
    after = deepcopy(program)
    metadata = {"token": {"password": ["C:\\PLC\\source.st", {"_state": True}]}}
    after['metadata'] = metadata
    vid, folder = store.prepare_version(pid)
    store._write_json(folder / 'program.ir.json', after)
    (folder / 'ladder.json').write_bytes((base_folder / 'ladder.json').read_bytes())
    store.complete_version(pid, vid, {
        'target_mode': 'ladder', 'plc_model': 'FX3U', 'parent_version_id': base_id,
        'revision': after['revision'], 'ir_sha256': canonical_sha256(after),
        'artifacts': {'json': 'ladder.json', 'ir': 'program.ir.json'}})
    wb = WorkbenchService(store.base_dir, tmp_path / 'read-state', read_only=True)
    before = snapshot(store.base_dir)
    result = delivery_summary(wb, pid, vid)
    assert snapshot(store.base_dir) == before
    assert result['changes']['property_changes']['metadata']['after'] == metadata
    assert DeliverySummary.model_validate(result).model_dump(mode='json', exclude_unset=True) == result


def test_handoff_keeps_memory_backend_and_execution_binding_without_any_read_migration(version, tmp_path):
    store, pid, vid, _, folder = version
    execution = _execute(version)
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    before = snapshot(store.base_dir)
    result = delivery_summary(wb, pid, vid)
    assert snapshot(store.base_dir) == before
    assert not (tmp_path / "read-state").exists()
    run, = result["simulation_runs"]
    assert run["status"] == "passed"
    assert run["backend_kinds"] == ["test_memory_not_plc_simulator"]
    assert run["binding"]["run_id"] == execution["record"]["run_id"]
    goal = result["engineering_delivery"]
    assert goal["goal_status"] == "passed" and goal["required_checks"] == ["save", "scenarios"]
    assert goal["scenarios"][0]["environment"] == ["test_memory_not_plc_simulator"]
    live = wb.operation_status(pid, version_id=vid, required_checks=["simulator2"])["engineering_delivery"]
    assert live["checks"]["simulator2"] == live["goal_status"] == "blocked"
    assert run["binding"]["result_sha256"] in result["markdown"]
    assert "test\\_memory\\_not\\_plc\\_simulator" in result["markdown"]
    assert "内存后端的观测范围为软件流程" in result["markdown"]
    assert "需求覆盖按关联测试的实际执行结果逐条核对" in result["markdown"]
    for artifact in result["artifacts"]:
        assert artifact["sha256"] == hashlib.sha256((folder / artifact["filename"]).read_bytes()).hexdigest()


def test_delivery_selects_two_runs_of_one_version_and_locates_a_failed_step(version, tmp_path):
    from simulator import InMemoryTestBackend, SimulatorRegressionService
    from simulator.models import normalize_test_suite
    from tests.test_simulator_verification import _logic
    from tests.test_web_api import _app, ORIGIN
    from fastapi.testclient import TestClient

    store, pid, vid, program, folder = version
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    offline = wb.operation_status(pid, version_id=vid)["engineering_delivery"]
    assert offline["goal_status"] == "passed" and offline["required_checks"] == ["save"]
    assert wb.operation_status(pid, version_id=vid, required_checks=["compile", "cold_reopen", "scenarios"])[
        "engineering_delivery"]["goal_status"] == "unverified"
    first = _execute(version)["record"]["run_id"]
    suite = normalize_test_suite({"name": "second", "tests": [{"name": "restart", "initial": {"X0": 0},
        "steps": [{"id": "reset", "at_ms": 0, "set": {"X0": 0}, "expect": {"Y0": 0}},
                  {"id": "restart", "at_ms": 10, "set": {"X0": 1}, "expect": {"Y0": 0}}]}]})
    second = SimulatorRegressionService(store, backend=InMemoryTestBackend(on_write=_logic)).run_version_suite(
        pid, vid, suite)["record"]["run_id"]
    args = {"run_ids": [first, second], "required_checks": ["scenarios"]}
    summary = delivery_summary(wb, pid, vid, **args)
    goal = summary["engineering_delivery"]
    assert goal == wb.operation_status(pid, version_id=vid, **args)["engineering_delivery"]
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    session = EngineeringSession(store.base_dir, project_id=pid, state_dir=tmp_path / "mcp-state")
    try:
        response = LocalMCPToolAdapter(session).call_tool(
            "get_operation_status", {"version_id": vid, **args}, "two-runs")
        assert response.structured_content["data"]["engineering_delivery"] == goal
    finally:
        session.close()
    assert goal["checks"]["save"] == "passed" and goal["goal_status"] == "failed"
    a, b = goal["scenarios"]
    assert a["status"] == "passed" and b["status"] == "failed" and a["revision"] != b["revision"]
    assert b["repair_allowed"] is False
    failure = b["failure"]
    assert failure["step_id"] == "restart" and failure["step_number"] == 2 and failure["address"] == "Y0"
    assert failure["expected"] == 0 and failure["actual"] == 1
    assert failure["writers"] == [{"network": program["networks"][0]["id"], "address": "Y0"}]
    assert "步骤 restart" in summary["markdown"] and "写入网络" in summary["markdown"]
    assert wb.operation_status(pid, version_id=vid, run_ids=[first])["engineering_delivery"]["goal_status"] == "passed"
    with TestClient(_app(store.base_dir, tmp_path / "web-state", read_only=True), base_url=ORIGIN) as client:
        response = client.get(f"/api/projects/{pid}/versions/{vid}/delivery", params=args)
        assert response.status_code == 200 and response.json()["engineering_delivery"] == goal
    child, target = store.prepare_version(pid)
    for name in ("ladder.json", "program.ir.json"):
        (target / name).write_bytes((folder / name).read_bytes())
    from plc.ir import canonical_sha256
    store.complete_version(pid, child, {"target_mode": "ladder", "plc_model": "FX3U", "parent_version_id": vid,
        "revision": program["revision"], "ir_sha256": canonical_sha256(program),
        "artifacts": {"json": "ladder.json", "ir": "program.ir.json"}})
    fresh = wb.operation_status(pid, version_id=child, required_checks=["scenarios"])["engineering_delivery"]
    assert fresh["artifact"]["parent_version_id"] == vid and fresh["goal_status"] == "unverified"
    assert not fresh["scenarios"]
    with pytest.raises(ValueError, match="belonging to this version"):
        wb.operation_status(pid, version_id=child, run_ids=[first])


@pytest.mark.parametrize("gateway", [True, False])
@pytest.mark.parametrize("expected", [1, 0])
def test_simulator2_delivery_with_fault_injection(gateway, expected):
    from application.engineering_delivery import gx2_delivery, gx2_scenarios
    from simulator import InMemoryTestBackend, PLCTestRunner, normalize_test_suite
    from simulator.verification import evaluate_suite_result
    from tests.test_simulator_verification import _logic

    backend = InMemoryTestBackend(on_write=_logic)
    if gateway:
        backend.backend_kind = "gx_simulator2_gateway"
    suite = normalize_test_suite({"tests": [dict(name="fault", initial={"X0": 0},
        fault_injections=[dict(type="stuck_on", device="X0", at_ms=15)],
        steps=[dict(at_ms=35, expect={"Y0": expected})])]})
    result = PLCTestRunner(backend).run_suite(suite)
    evidence = dict(binding={"run_id": "run"}, suite=suite, result=result,
                    verification=evaluate_suite_result(suite, result))
    scenarios = gx2_scenarios(evidence, {"networks": [dict(id="N1", writes=["Y0"])]})
    row, = scenarios
    assert row["environment"] == ["fault_injection_wrapper:" + backend.backend_kind]
    assert row["status"] == ("passed" if expected == 1 else "failed")
    if expected == 0:
        assert row["failure"]["writers"] == [dict(network="N1", address="Y0")]
        assert row["repair_allowed"] is gateway
    goal = gx2_delivery("p", {"id": "v"}, scenarios=scenarios, required_checks=["simulator2"])
    assert goal["checks"]["simulator2"] == goal["goal_status"] == (row["status"] if gateway else "blocked")


@pytest.mark.parametrize("environment", [[], ["gx_simulator2_gateway", "test_memory_not_plc_simulator"]])
def test_simulator2_delivery_blocks_empty_or_mixed_backends(environment):
    from application.engineering_delivery import gx2_delivery

    goal = gx2_delivery("p", {"id": "v"}, scenarios=[dict(status="passed", environment=environment)],
                        required_checks=["simulator2"])
    assert goal["checks"]["simulator2"] == goal["goal_status"] == "blocked"


@pytest.mark.parametrize("independent", ["assertion", "invariant", None])
def test_delivery_selects_independent_failure_before_loopback(independent):
    from application.engineering_delivery import gx2_scenarios
    from simulator import InMemoryTestBackend, PLCTestRunner, normalize_test_suite
    from simulator.verification import evaluate_suite_result

    program = {"networks": [dict(id="N1", writes=["M0"]), dict(id="N2", writes=["Y0"])]}
    expected = {"M0": 0}
    if independent == "assertion":
        expected["Y0"] = 1
    rules = [dict(type="state_constraint", device="M0", allowed=[0])]
    if independent:
        rules.append(dict(type="state_constraint", device="Y0", allowed=[1]))
    suite = normalize_test_suite({"tests": [dict(name="mixed", initial={"M0": 1},
        steps=[dict(expect=expected)], invariants=rules)]})
    backend = InMemoryTestBackend()
    backend.backend_kind = "gx_simulator2_gateway"
    result = PLCTestRunner(backend).run_suite(suite)
    verification = evaluate_suite_result(suite, result)
    if independent:
        assert verification["program_repair_allowed"] and verification["category"] == independent
    else:
        assert not verification["program_repair_allowed"]
        # Even a caller presenting an overly permissive verdict must not enable repair.
        verification = dict(status="failed", program_repair_allowed=True)
    scenario, = gx2_scenarios(dict(binding={"run_id": "run"}, result=result, suite=suite,
                                  verification=verification), program)
    failure = scenario["failure"]
    assert scenario["repair_allowed"] is bool(independent)
    assert failure["kind"] == (independent or "assertion")
    if independent:
        assert failure["writers"] == [dict(network="N2", address="Y0")]
        assert (failure["address"] if independent == "assertion" else failure["expected"]["device"]) == "Y0"
    else:
        assert failure["self_written"] is True and failure["address"] == "M0"
        result["results"][0]["assertions"].clear()
        scenario, = gx2_scenarios(dict(binding={"run_id": "run"}, result=result, suite=suite,
                                      verification=verification), program)
        assert scenario["failure"]["kind"] == "invariant" and scenario["failure"]["self_written"]
        assert not scenario["repair_allowed"]


def test_corrupted_trace_is_exported_as_unavailable_not_a_pass(version, tmp_path):
    store, pid, vid, _, folder = version
    execution = _execute(version)
    path = folder / execution["record"]["trace_artifact"]
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["result"]["results"][0]["trace"].clear()
    store._write_json(path, raw)
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    result = delivery_summary(wb, pid, vid)
    assert result["simulation_runs"] == [{"run_id": execution["record"]["run_id"], "status": "evidence_unavailable"}]
    assert result["engineering_delivery"]["goal_status"] == "blocked"
    assert "evidence\\_unavailable" in result["markdown"]


@pytest.mark.parametrize('status,label,blocked',[
    ('violated','找到违反',True),('no_violation_found_in_tested_scope','受测范围内未发现违反',False),
    ('unverified','未验证',False)])
def test_delivery_keeps_bounded_behavior_status_and_activation_distinct(version,tmp_path,status,label,blocked):
    store,pid,vid,_,_ = version
    report={'status':status,'coverage':{'traces_tested':8,'maximum_scans':6},
        'assumptions':['declared inputs only'],'violations':[],'activation_blocked':blocked}
    store.update_version_metadata(pid,vid,{'behavior_check':report,'activation_blocked':blocked})
    result=delivery_summary(WorkbenchService(store.base_dir,tmp_path/'read-state',read_only=True),pid,vid)
    assert result['behavior_check'] == report and result['activation_blocked'] is blocked
    assert label in result['markdown'] and '短轨迹执行证据' in result['markdown']


def test_delivery_redacts_private_metadata_and_treats_report_text_as_literal(version, tmp_path):
    store, pid, vid, _, _ = version
    store.update_version_metadata(pid, vid, {
        "summary": "![tracking](https://example.invalid/secret)\n# forged-heading",
        "confirmed_spec_snapshot": {"text": "保留工程说明", "_candidate_ir": {"secret": "hidden-secret"},
                                    "private_path": "C:\\" + "Users\\operator\\private-file.txt"},
        "validation": {"status": "validated", "messages": ["仅静态检查"]},
    })
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    result = delivery_summary(wb, pid, vid)
    serialized = json.dumps(result, ensure_ascii=False)
    assert "hidden-secret" not in serialized and "private-file" not in serialized
    assert result["confirmed_spec"] == {"text": "保留工程说明"}
    assert "![tracking](" not in result["markdown"] and "\n# forged-heading" not in result["markdown"]
    assert "保留工程说明" in result["markdown"] and "仅静态检查" in result["markdown"]


def test_delivery_exposes_actual_bounded_witness_and_unknown_scope(version,tmp_path):
    store,pid,vid,_,_ = version
    report = {'status':'violated','activation_blocked':True,
        'coverage':{'traces_tested':12,'maximum_scans':8},
        'violations':[{'requirement_id':'boot','construct_group':'init_group','scan':0,
            'device':'D100','expected':7,'actual':0,
            'writes':[{'location':{'rung_id':5,'instruction_index':3}}]}],
        'checks':[{'requirement_id':'event','status':'unverified','reasons':['source_edge_history_unverified']}],
        'unsupported_or_missing':[{'reason':'unknown_instruction_write_scope'}],
        'construction_violations':[{'instance_id':'source_event','reason':'missing_reference','position':2}],
        'construction_gaps':[{'id':'other_group','reason':'missing_cpu_control_facts'}]}
    store.update_version_metadata(pid,vid,{'behavior_check':report,'activation_blocked':True})
    result = delivery_summary(WorkbenchService(store.base_dir,tmp_path/'read-state',read_only=True),pid,vid)
    markdown = result['markdown']
    for expected in ('12 条轨迹','8 扫描','D100 预期 7，实际 0','扫描 0',
            'init\\_group','梯级 5，指令 3','要求 event','source\\_edge\\_history\\_unverified',
            'unknown\\_instruction\\_write\\_scope','source\\_event','missing\\_reference','输出位置 2',
            'other\\_group','missing\\_cpu\\_control\\_facts'):
        assert expected in markdown
    assert result['behavior_check'] == report


def test_fbd_handoff_contains_source_and_returned_file_fingerprints_and_operator_origin(service):
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    native = NativeValidationService(service)
    source = service.projects.artifact(project["id"], vid, "gxw").read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    evidence = native.record(project["id"], vid, command(digest, native_gxw={
        "filename": "native.gxw", "data_base64": base64.b64encode(source).decode()}))
    result = delivery_summary(service, project["id"], vid)
    assert result["native_validation"]["records"] == [evidence]
    assert digest in result["markdown"] and "原生附件" in result["markdown"]
    assert "自动原生验证：未提供通过证明" in result["markdown"] and "操作员记录" in result["markdown"]
    program = service.projects.program(project["id"], vid)
    assert "TIMER\\_A" in result["markdown"]
    assert result["fbd_declarations"] == program["labels"]
    assert any(row["name"] == "TIMER_A" for rows in result["fbd_declarations"].values() for row in rows)
    assert result["static_validation"]["gx_compile"] == "not_run"


def test_structural_generation_handoff_keeps_profile_and_parent_changes(version, tmp_path):
    from plc.ir import build_plc_ir, canonical_sha256, ir_to_ladder, validate_plc_ir

    store, pid, base_id, base, _ = version
    ladder = ir_to_ladder(base)
    duplicate = deepcopy(ladder["rungs"][0])
    duplicate["rung_id"] = 2
    ladder["rungs"].append(duplicate)
    program = build_plc_ir(ladder)
    # This is deliberately acceptable to the generation structural path only.
    with pytest.raises(ValueError):
        validate_plc_ir(program, validate_ladder=True)
    vid, folder = store.prepare_version(pid)
    store._write_json(folder / "ladder.json", ladder)
    store._write_json(folder / "program.ir.json", program)
    store.complete_version(pid, vid, {
        "target_mode": "ladder", "plc_model": "FX3U", "parent_version_id": base_id,
        "revision": program["revision"], "ir_sha256": canonical_sha256(program),
        "validation_profile": "generation_structural", "validation": {"status": "validated"},
        "artifacts": {"json": "ladder.json", "ir": "program.ir.json"},
    })
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    before = snapshot(store.base_dir)
    result = delivery_summary(wb, pid, vid)
    assert result["validation_profile"] == "generation_structural"
    assert result["changes"]["added"] == ["N0002"]
    assert "生成结构校验" in result["markdown"]
    assert snapshot(store.base_dir) == before
    assert not (tmp_path / "read-state").exists()


def test_spec_handoff_is_readable_without_dumping_generation_contracts(version, tmp_path):
    store, pid, vid, _, _ = version
    spec = {
        "summary": "启动电机，停止后保持断电。",
        "selected_approach": {"name": "独立启停", "description": "停止输入优先。",
                              "generation_contract": {"required_opcodes": ["OUT"]},
                              "planning_details": "INTERNAL_ONLY_SENTINEL"},
        "io_table": [{"address": "X0", "label": "启动", "kind": "X"},
                     {"address": "Y0", "label": "电机", "kind": "Y"}],
        "parameters": [{"id": "delay", "name": "启动延时", "value": "2 秒"},
                       {"id": "stop_contact", "name": "停止接点", "value": None}],
        "user_notes": "现场复核接线。",
        "hardware_profile": {"internal_configuration": ["MACHINE_ONLY_SENTINEL"] * 100},
    }
    store.update_version_metadata(pid, vid, {"confirmed_spec_snapshot": spec, "confirmed_spec_hash": "a" * 64})
    wb = WorkbenchService(store.base_dir, tmp_path / "read-state", read_only=True)
    result = delivery_summary(wb, pid, vid)
    markdown = result["markdown"]
    assert result["confirmed_spec"] == spec
    assert "a" * 64 in markdown
    for text in ("启动电机", "独立启停", "停止输入优先", "| X0 | 启动 | X |", "| 启动延时 | 2 秒 |",
                 "| 停止接点 | 待确认 |", "现场复核接线", "自动原生验证：未提供通过证明", "交付产物指纹"):
        assert text in markdown
    assert "INTERNAL_ONLY_SENTINEL" not in markdown and "MACHINE_ONLY_SENTINEL" not in markdown
    assert "generation_contract" not in markdown and '"summary"' not in markdown
