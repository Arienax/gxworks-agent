# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import copy

import pytest

from plc.ir import build_plc_ir, canonical_sha256
from agent_runtime.specialists import (
    DEBUG_AGENT,
    PATCH_AGENT,
    REVIEWER,
    TIMING_PLANNER,
    DeterministicMultiAgentSupervisor,
    MultiAgentError,
    build_review_context,
)
from application.session import ProjectSession as SessionStore


def _contact(kind, address):
    return {"type": kind, "address": address, "label": ""}


def _coil(address):
    return {"type": "COIL", "address": address, "label": ""}


def _ladder():
    return {
        "device_comments": {"X0": "启动", "X1": "停止", "Y0": "电机"},
        "rungs": [
            {
                "rung_id": 1,
                "debug_note": "启动电机",
                "header_element": None,
                "shared_inputs": [],
                "branches": [
                    {
                        "branch_id": 1,
                        "y_offset_level": 0,
                        "inputs": [_contact("NO", "X0"), _contact("NC", "X1")],
                        "outputs": [_coil("Y0")],
                    }
                ],
            }
        ],
    }


def _program():
    return build_plc_ir(_ladder(), plc_model="FX3U", revision=4)


def _local_report(program):
    from inspection.engine import run_local_inspection

    return run_local_inspection(
        _ladder(),
        report_type="program_review",
        request={"review_focus": "启动停止"},
        plc_model="FX3U",
        base_version_id="v0004",
        depth="basic",
    )


def _specialist_output(payload, *, title):
    binding = copy.deepcopy(payload["context"]["binding"])
    return {
        "binding": binding,
        "summary": title,
        "findings": [
            {
                "severity": "warning",
                "category": "specialist_note",
                "title": title,
                "message": "请结合已确认需求核对此网络。",
                "evidence": [
                    {"rung_id": 1, "json_path": "$.rungs[0]", "address": "Y0"}
                ],
                "recommendation": "保留当前行为并由工程师复核。",
                "fixable": False,
                "confidence": "medium",
            }
        ],
    }


def test_program_review_has_fixed_route_and_version_bound_audit():
    program = _program()
    calls = []

    def runner(role, payload):
        calls.append((role, copy.deepcopy(payload)))
        return _specialist_output(payload, title=role)

    result = DeterministicMultiAgentSupervisor(runner).review_program(
        program,
        project_id="project-a",
        version_id="v0004",
        request={"review_focus": "全部"},
        local_report=_local_report(program),
    )

    assert [role for role, _ in calls] == [REVIEWER, TIMING_PLANNER]
    assert result["audit"]["route"] == [REVIEWER, TIMING_PLANNER]
    assert result["audit"]["binding"] == {
        "project_id": "project-a",
        "version_id": "v0004",
        "revision": 4,
        "ir_sha256": canonical_sha256(program),
    }
    assert result["audit"]["authority"]["may_import"] is False
    assert result["audit"]["authority"]["may_run_simulator"] is False
    assert len(result["reports"]) == 2
    assert calls[1][1]["upstream"]["role"] == REVIEWER
    assert calls[1][1]["upstream"]["findings"][0]["finding_id"] == result["reports"][0]["findings"][0]["finding_id"]
    assert calls[1][1]["upstream"]["findings_truncated"] is False


def test_timing_review_can_enrich_prior_finding_without_duplicating_it():
    from inspection.models import merge_inspection_reports
    program = _program()
    def runner(role, payload):
        result = _specialist_output(payload, title=role)
        if role == TIMING_PLANNER:
            result["findings"][0]["finding_id"] = payload["upstream"]["findings"][0]["finding_id"]
            result["findings"][0]["message"] = "补充同一扫描的具体条件。"
        return result
    local = _local_report(program)
    result = DeterministicMultiAgentSupervisor(runner).review_program(program,
        project_id="p1", version_id="v0004", request={}, local_report=local)
    merged = local
    for report in result["reports"]:
        merged = merge_inspection_reports(merged, report)
    advice = [item for item in merged["findings"] if item["source"] == "ai"]
    assert len(advice) == 1
    assert "补充同一扫描" in advice[0]["message"]


def test_program_review_rejects_cross_version_specialist_output():
    program = _program()

    def runner(_role, payload):
        result = _specialist_output(payload, title="wrong")
        result["binding"]["version_id"] = "v9999"
        return result

    with pytest.raises(MultiAgentError, match="其他程序版本"):
        DeterministicMultiAgentSupervisor(runner).review_program(
            program,
            project_id="project-a",
            version_id="v0004",
            request={},
            local_report=_local_report(program),
        )


def test_program_review_rejects_invented_device_or_rung_evidence():
    program = _program()

    def runner(_role, payload):
        result = _specialist_output(payload, title="invented")
        result["findings"][0]["evidence"] = [
            {"rung_id": 999, "json_path": "$.rungs[999]", "address": "Y999"}
        ]
        return result

    with pytest.raises(MultiAgentError, match="当前程序之外"):
        DeterministicMultiAgentSupervisor(runner).review_program(
            program,
            project_id="project-a",
            version_id="v0004",
            request={},
            local_report=_local_report(program),
        )


def test_review_context_is_read_only_bounded_and_has_no_operational_authority():
    program = _program()
    local = _local_report(program)
    local["findings"].append({"finding_id": "known-1", "code": "LOCAL", "rung_ids": [1],
                              "message": "local report" * 20000})
    context = build_review_context(
        program,
        project_id="project-a",
        version_id="v0004",
        request={},
        local_report=local,
    )
    assert context["finding_refs"][-1] == {"finding_id": "known-1", "code": "LOCAL", "rung_ids": [1]}
    context["networks"][0]["comment"] = "changed"

    assert program["networks"][0]["comment"] != "changed"
    assert context["authority"] == {
        "advisory_only": True,
        "may_execute_tools": False,
        "may_modify_program": False,
        "may_import": False,
        "may_run_simulator": False,
        "deterministic_validator_is_authoritative": True,
    }


def test_review_context_preserves_parallel_shared_guards_and_recovers_confirmed_levels():
    ladder = _ladder()
    rung = ladder["rungs"][0]
    rung["shared_inputs"] = [_contact("NC", "X1")]
    rung["branches"][0]["inputs"] = [{"type": "parallel_block", "branches": [
        [_contact("NC", "X0")], [_contact("NO", "Y0")]]}]
    spec = {"io_table": [{"kind": "X", "address": "X0", "label": "启动"},
                         {"kind": "X", "address": "X1", "label": "停止"}],
            "intent_context": {"requests": [{"text":
                "X0：启动按钮，未按下为1，按下为0；X1：停止按钮，未按下为0，按下为1。"}]}}
    before = copy.deepcopy(spec)
    program = build_plc_ir(ladder, plc_model="FX3U")
    context = build_review_context(program, project_id="p", version_id="v", request={},
                                   local_report={}, confirmed_spec=spec)
    assert context["networks"][0]["ladder"] == rung
    levels = {row["address"]: row for row in context["input_conditions"]["level_predicates"]}
    assert levels["X0"]["active_when"] == "NC X0"
    assert levels["X1"]["run_permit_when"] == "NC X1"
    assert spec == before
    context["networks"][0]["ladder"]["shared_inputs"].clear()
    assert program["networks"][0]["ladder"]["shared_inputs"] == [_contact("NC", "X1")]


def test_single_debug_edit_uses_host_version_and_the_normal_plan_builder():
    evidence = {"binding": {"revision": 4, "ir_sha256": "a" * 64}, "related_networks": ["N0001"],
                "allowed_evidence_refs": ["network:N0001"]}
    def runner(role, payload):
        assert role == DEBUG_AGENT
        return {"root_cause": "missing condition", "recommended_change": "restore condition",
                "affected_networks": ["N0001"], "evidence_refs": ["network:N0001"],
                "operations": [{"operation": "modify_network", "network": "N0001", "ladder": {"rung_id": 1}}]}

    plan = DeterministicMultiAgentSupervisor(runner).prepare_debug_plan(
        evidence=evidence, plan_builder=lambda diagnosis, patch: {"patch": patch})
    assert plan["patch"]["base_revision"] == 4 and plan["patch"]["target_revision"] == 5
    assert plan["patch"]["base_ir_sha256"] == "a" * 64
    assert plan["multi_agent"]["route"] == [DEBUG_AGENT]
    assert not plan["multi_agent"]["authority"]["may_modify_program"]


def test_debug_route_normalizes_diagnosis_before_patch_and_uses_plan_builder():
    evidence = {
        "binding": {
            "project_id": "project-a",
            "version_id": "v0004",
            "revision": 4,
            "ir_sha256": "a" * 64,
        },
        "related_networks": ["N0001"],
        "allowed_evidence_refs": ["network:N0001", "assertion:t:s:Y0"],
    }
    calls = []
    seen = {}

    def runner(role, payload):
        calls.append(role)
        if role == DEBUG_AGENT:
            return {
                "schema_version": 1,
                "root_cause": "停止条件未生效",
                "confidence": "high",
                "affected_networks": ["N0001"],
                "evidence_refs": ["network:N0001"],
                "recommended_change": "修正停止触点条件",
            }
        assert role == PATCH_AGENT
        assert payload["diagnosis"]["confidence"] == 0.9
        return {"schema_version": 1, "operations": [{"operation": "modify_network"}]}

    def builder(diagnosis, patch):
        seen["diagnosis"] = diagnosis
        seen["patch"] = patch
        return {"plan_id": "plan-one", "diagnosis": diagnosis, "patch": patch}

    plan = DeterministicMultiAgentSupervisor(runner).prepare_debug_plan(
        evidence=evidence,
        plan_builder=builder,
    )

    assert calls == [DEBUG_AGENT, PATCH_AGENT]
    assert seen["diagnosis"]["confidence"] == 0.9
    assert plan["multi_agent"]["route"] == [DEBUG_AGENT, PATCH_AGENT]
    assert plan["multi_agent"]["authority"]["may_modify_program"] is False


def _saved_project(tmp_path):
    store = SessionStore(base_dir=tmp_path / "workspace", legacy_dir=tmp_path)
    project = store.create_project(name="multi-agent", plc_model="FX3U")
    version_id, version_dir = store.prepare_version(project["id"])
    program = _program()
    from application.debug_loop import render_candidate_artifacts

    artifacts = render_candidate_artifacts(program, version_dir)
    store.complete_version(
        project["id"],
        version_id,
        {
            "target_mode": "ladder",
            "plc_model": "FX3U",
            "program_name": "MAIN",
            "revision": program["revision"],
            "ir_sha256": canonical_sha256(program),
            "ladder_sha256": program["source"]["ladder_sha256"],
            "artifacts": artifacts,
        },
    )
    return store, project["id"], version_id, program


def test_session_store_persists_append_only_multi_agent_audit(tmp_path):
    store, project_id, version_id, program = _saved_project(tmp_path)
    local = _local_report(program)
    result = DeterministicMultiAgentSupervisor(
        lambda role, payload: _specialist_output(payload, title=role)
    ).review_program(
        program,
        project_id=project_id,
        version_id=version_id,
        request={},
        local_report=local,
    )

    saved = store.save_multi_agent_run(project_id, version_id, result["audit"])
    loaded = store.load_multi_agent_run(project_id, version_id, saved["run_id"])

    assert loaded == saved
    assert store.get_version(project_id, version_id)["multi_agent_runs"][0][
        "route"
    ] == [REVIEWER, TIMING_PLANNER]
    with pytest.raises(ValueError, match="already exists"):
        store.save_multi_agent_run(project_id, version_id, result["audit"])


def test_session_store_rejects_cross_version_multi_agent_audit(tmp_path):
    store, project_id, version_id, program = _saved_project(tmp_path)
    run = {
        "run_id": "agents_wrong",
        "workflow": "program_review",
        "status": "accepted",
        "binding": {
            "project_id": project_id,
            "version_id": "v9999",
            "revision": program["revision"],
            "ir_sha256": canonical_sha256(program),
        },
        "route": [REVIEWER],
        "stages": [{"role": REVIEWER}],
    }
    with pytest.raises(ValueError, match="stale or cross-version"):
        store.save_multi_agent_run(project_id, version_id, run)


def test_api_specialist_prompts_expose_no_operational_or_delegation_authority():
    import application.model_api as api

    assert set(api.MULTI_AGENT_SPECIALIST_PROMPTS) == {REVIEWER, TIMING_PLANNER}
    for prompt in api.MULTI_AGENT_SPECIALIST_PROMPTS.values():
        lowered = prompt.lower()
        assert "cannot call tools" in lowered
        assert "delegate" in lowered
        assert "never output" in lowered


def test_review_specialists_receive_p8_knowledge_context(monkeypatch):
    import application.model_api as api

    captured = {}

    def fake_knowledge(primary_query, **kwargs):
        captured["query"] = primary_query
        captured["knowledge_kwargs"] = kwargs
        return "\n# Retrieved FX3U evidence\nPLSY operands are documented here.\n"

    def fake_call(prompt, payload, **kwargs):
        captured["prompt"] = prompt
        captured["payload"] = payload
        captured["call_kwargs"] = kwargs
        return {"binding": payload["context"]["binding"], "findings": []}

    monkeypatch.setattr(api, "_build_knowledge_context", fake_knowledge)
    monkeypatch.setattr(api, "_call_debug_evidence_json", fake_call)
    payload = {
        "context": {
            "binding": {
                "project_id": "project-a",
                "version_id": "v0004",
                "revision": 4,
                "ir_sha256": "a" * 64,
            },
            "plc": {"cpu": "FX3U"},
            "request": {"review_focus": "PLSY 定位时序"},
            "confirmed_spec": {"plc_model": "FX3U"},
            "networks": [{"instructions": [{"op": "PLSY", "args": ["K1000"]}]}],
            "logic": {},
            "timing": {},
            "deterministic_analysis": {},
            "local_report": {},
        }
    }

    result = api.run_multi_agent_specialist(REVIEWER, payload)

    assert result["findings"] == []
    assert "PLSY" in captured["query"]
    assert captured["knowledge_kwargs"]["plc_model"] == "FX3U"
    assert captured["knowledge_kwargs"]["task_type"] == "program_review"
    assert "# Retrieved FX3U evidence" in captured["prompt"]
    assert captured["call_kwargs"]["prefer_stream"] is True
    assert captured["call_kwargs"]["request_timeout"] is None
    payload['context']['local_report'] = {'findings': ['PRIVATE_CHECK_SENTINEL']}
    payload['context']['deterministic_analysis'] = {'findings': ['PRIVATE_STATIC_SENTINEL']}
    api.run_multi_agent_specialist(REVIEWER, payload)
    import json
    assert 'SENTINEL' not in json.dumps(captured['payload'])
    assert payload['context']['local_report']['findings'] == ['PRIVATE_CHECK_SENTINEL']


@pytest.mark.parametrize("streaming_supported", [True, False])
@pytest.mark.parametrize("request_timeout", [None, 37])
def test_review_transport_uses_model_streaming_capability_without_changing_tuning(monkeypatch, streaming_supported, request_timeout):
    from types import SimpleNamespace
    import application.model_api as api
    from model_runtime.runtime_profile import materialize_runtime_profile
    from model_profile_fixtures import offline_runtime_profile
    import model_runtime.runtime_profile as profiles
    profile = offline_runtime_profile()
    provider = SimpleNamespace(profile=profile, api_key="fixture-key")
    runtime = materialize_runtime_profile(profile, api_key="fixture-key")
    descriptor = SimpleNamespace(status="supported" if streaming_supported else "unsupported")
    monkeypatch.setattr(profiles, "materialize_runtime_profile", lambda *a, **k: SimpleNamespace(
        contract=SimpleNamespace(capabilities={**runtime.contract.capabilities, "streaming": descriptor})))
    monkeypatch.setattr(api, "current_provider", lambda: provider)
    monkeypatch.setattr(api, "load_full_config", lambda: {})
    calls = []
    def request(*args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(message=SimpleNamespace(content='{"findings":[]}'))
    monkeypatch.setattr(api, "_request_model", request)
    assert api._call_debug_evidence_json("Review program", {}, model_name="offline", prefer_stream=True,
                                         request_timeout=request_timeout) == {"findings": []}
    assert len(calls) == 1 and calls[0]["stream"] is streaming_supported
    assert calls[0]["request_timeout"] == request_timeout and calls[0]["max_retries"] == 0
    assert calls[0]["effort"] is None and "options" not in calls[0]
    assert profile == offline_runtime_profile()


def test_p9_exports_only_routes_with_real_supervisor_entrypoints():
    import agent_runtime.specialists as plc_multi_agent

    assert not hasattr(plc_multi_agent, "REQUIREMENT_AGENT")
