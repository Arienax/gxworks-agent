# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Use the real Workbench dispatcher and saved IR, with offline model transports."""
import json
from itertools import count

import pytest

from gxw.project_templates import blank_ladder_baseline
from model_profile_fixtures import offline_runtime_profile
from model_runtime.provider import OpenAICompatibleProvider, TextDelta
from scripts.benchmark_runtime import DEFAULT_CASES, evaluate, load_suite, main, run_suite, summarize
from tests.offline_dsh import FakeDshRuntime


def program(contact):
    return {"r": [{"c": [], "b": [{"i": [contact], "o": ["COIL Y0"]}]}], "device_comments": []}


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr("application.gxw_delivery.installation", lambda: None)
    monkeypatch.setattr("application.gxw_delivery.create_blank",
                        lambda _out, _lang, cpu, **kwargs: blank_ladder_baseline(cpu))
    profile = {**offline_runtime_profile(), "id": "offline"}
    instance = OpenAICompatibleProvider(profile, "unused", client=object())

    def stream(request):
        assert "hidden_pulse" not in str(request.messages)
        yield TextDelta(json.dumps({"result": {"program": program("NO X0"), "open_items": [],
            "decisions": {"candidates": [{"method": "触点", "tradeoff": "无保持",
                "instruction_choices": [], "decision_basis": []}], "selected": 0, "rationale": "输入直接控制"}}}))

    monkeypatch.setattr(instance, "stream", stream)
    return instance


def offline_dsh(handler):
    def factory(config, url, token, _home, _workspace):
        assert config["model"] == "offline"
        return FakeDshRuntime(url, token, handler, [], count())
    return factory


def contact_case():
    case = load_suite(DEFAULT_CASES)[0]
    case["held_out_cases"][0]["case_id"] = "hidden_pulse"
    return case


def test_paired_jobs_evaluate_saved_versions_without_revealing_hidden_checks(tmp_path, provider):
    def respond(runtime):
        assert "hidden_pulse" not in str(runtime.prompt)
        runtime.events({"type": "request", "tools": True}, {"type": "start"},
            {"type": "chunk", "attemptId": "one", "chunk": {"type": "usage",
                "usage": {"inputTokens": 23, "outputTokens": 8}}}, {"type": "end"})
        runtime.tool("create_program_candidate", ladder=program("NO X0"))

    report = run_suite(tmp_path, [contact_case()], ("dsh", "python_workflow"), 1, provider,
                       dsh_runtime_factory=offline_dsh(respond))
    assert [row["runtime"] for row in report["results"]] == ["dsh", "python_workflow"]
    for row in report["results"]:
        assert row["outcome"] == "passed_first", row
        assert row["first_candidate"] == row["held_out_behavior"] == "passed_in_cases"
        assert row["knowledge_mode"] and row["version_id"]
        assert row["model_calls"] == 1 and row["repair_attempts"] == 0
        assert row["native_compile"] == "not_run"
    assert report["results"][0]["tokens"]["input_tokens"] == 23
    assert len({row["project_id"] for row in report["results"]}) == 2
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == report
    assert provider.observation_sink is None


def test_dsh_counterexample_and_resubmission_are_not_a_first_pass(tmp_path, provider):
    case = contact_case()
    case["acceptance_cases"] = [{"case_id": "visible", "scan_ms": 10, "steps": [
        {"at_ms": 0, "set": {"X0": 1}}, {"at_ms": 10, "expect": {"Y0": 1}}]}]

    def respond(runtime):
        assert "hidden_pulse" not in str(runtime.prompt)
        rejected = runtime.invoke("create_program_candidate", ladder=program("NC X0"))
        assert rejected["error"]["code"] == "CANDIDATE_BEHAVIOR_MISMATCH"
        runtime.tool("create_program_candidate", ladder=program("NO X0"))

    report = run_suite(tmp_path, [case], ("dsh",), 1, provider, dsh_runtime_factory=offline_dsh(respond))
    row = report["results"][0]
    assert row["outcome"] == "passed_after_repair", row
    assert row["first_candidate"] == "rejected" and row["repair_attempts"] == 1
    assert report["groups"][0]["first_pass_rate"] == 0
    assert report["groups"][0]["final_pass_rate"] == 1


def test_successful_save_can_fail_hidden_behavior(tmp_path, provider):
    def respond(runtime):
        runtime.tool("create_program_candidate", ladder=program("NC X0"))

    report = run_suite(tmp_path, [contact_case()], ("dsh",), 1, provider, dsh_runtime_factory=offline_dsh(respond))
    row = report["results"][0]
    assert row["delivery"] == "delivered"
    assert row["first_candidate"] == row["outcome"] == "mismatch"
    goal = row["engineering_delivery"]
    assert goal["checks"]["save"] == "passed" and goal["checks"]["held_out"] == goal["goal_status"] == "failed"
    assert goal["artifact"]["version_id"] == row["version_id"]
    assert row["behavior_detail"]["case_id"] == "hidden_pulse"
    assert row["behavior_detail"]["address"] == "Y0"
    assert report["groups"][0]["final_pass_rate"] == 0


def test_python_workflow_repair_keeps_rejected_first_attempt(tmp_path, provider, monkeypatch):
    case = contact_case()
    case["acceptance_cases"] = [{"case_id": "visible", "scan_ms": 10, "steps": [
        {"at_ms": 0, "set": {"X0": 1}}, {"at_ms": 10, "expect": {"Y0": 1}}]}]
    fixed = program("NO X0")
    fixed["r"][0]["rung_id"] = 1
    answers = iter([{"result": {"program": program("NC X0")}},
                    {**fixed, "mode": "partial", "delete_rung_ids": []}])

    def stream(request):
        assert "hidden_pulse" not in str(request.messages)
        yield TextDelta(json.dumps(next(answers)))

    monkeypatch.setattr(provider, "stream", stream)
    # Older callers can keep their input spelling. All new artifacts use the canonical name.
    row = run_suite(tmp_path, [case], ("legacy",), 1, provider)["results"][0]
    assert row["runtime"] == row["requested_runtime"] == "python_workflow"
    assert json.loads((tmp_path / "suite.json").read_text(encoding="utf-8"))["runtimes"] == ["python_workflow"]
    assert (tmp_path / "0001-python_workflow" / "assessment.json").is_file()
    assert row["first_candidate"] == "rejected", row
    assert row["outcome"] == "passed_after_repair", row
    assert row["repair_attempts"] == 1 and row["model_calls"] == 2


def test_dsh_rescores_earlier_version_instead_of_reusing_final_verdict(tmp_path, provider):
    def respond(runtime):
        runtime.tool("create_program_candidate", ladder=program("NC X0"))
        source = runtime.tool("read_gxw_source")
        contact = next(row for row in source["source_records"] if row.get("op") == "LDI")
        runtime.tool("patch_program", patch={"instruction_edits": [{
            "operation": "replace", "record_index": contact["record_index"],
            "instructions": [{"op": "LD", "args": ["X0"]}],
        }]})

    report = run_suite(tmp_path, [contact_case()], ("dsh",), 1, provider, dsh_runtime_factory=offline_dsh(respond))
    row = report["results"][0]
    assert row["first_candidate"] == "mismatch", row
    assert row["held_out_behavior"] == "passed_in_cases"
    assert row["outcome"] == "passed_other" and row["repair_attempts"] == 0


def test_workbench_runtime_defaults_and_compatible_configuration(tmp_path, monkeypatch):
    from application.workbench import WorkbenchService

    def runtime(**options):
        service = WorkbenchService(tmp_path / "workspace", tmp_path / "state", **options)
        assert service.job_submission.generation_runtime == service.generation_runtime
        return service.generation_runtime

    monkeypatch.delenv("GXWORKS_GENERATION_RUNTIME", raising=False)
    assert runtime() == "dsh"
    assert runtime(model_factory=lambda: None) == "python_workflow"
    assert runtime(generation_runtime="legacy") == "python_workflow"
    for value in ("legacy", "python_workflow"):
        monkeypatch.setenv("GXWORKS_GENERATION_RUNTIME", value)
        assert runtime() == "python_workflow"
        assert runtime(generation_runtime="dsh") == "dsh"
    monkeypatch.setenv("GXWORKS_GENERATION_RUNTIME", "invalid")
    with pytest.raises(ValueError, match="dsh or python_workflow"):
        runtime()


def test_runtime_plan_uses_canonical_names(capsys):
    for args, expected in (([], ["dsh"]), (["--runtime", "both"], ["dsh", "python_workflow"]),
                           (["--runtime", "legacy"], ["python_workflow"]),
                           (["--runtime", "python_workflow"], ["python_workflow"])):
        assert main(args) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["runtimes"] == expected
        assert plan["network_calls"] == 0 and plan["tasks"] == 4 * len(expected)


def test_invalid_cases(tmp_path):
    case = contact_case()
    case["held_out_cases"][0]["steps"][1]["at_ms"] = 11
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    with pytest.raises(ValueError, match="scan_aligned"):
        load_suite(path)


def test_bundled_expectations_are_executable_on_the_declared_cpu():
    from application.generation_agent import prepare_model_candidate
    from simulator.io_example import check_independent_acceptance

    def rung(inputs, output):
        return {"c": [], "b": [{"i": inputs, "o": ["COIL " + output]}]}

    solutions = {
        "contact": [rung(["NO X0"], "Y0")],
        "stop_priority": [rung([{"or": [["NO X0"], ["NO Y0"]]}, "NC X1"], "Y0")],
        "mutual_exclusion": [rung(["NO X0", "NC X1"], "Y0"), rung(["NO X1", "NC X0"], "Y1")],
        "threshold": [rung(["NO X0", ">= D0 K50"], "Y0")],
    }
    for case in load_suite(DEFAULT_CASES):
        cpu = case["plc_model"]
        candidate = {"r": solutions[case["case_id"]], "device_comments": []}
        ladder = prepare_model_candidate(candidate, {}, cpu)["ladder"]
        examples = case.get("acceptance_cases", []) + case["held_out_cases"]
        result = check_independent_acceptance(ladder, cpu, project_id=None, loaded_cases=(examples, None))
        assert result["status"] == "passed_in_cases", (case["case_id"], result)


def test_missing_or_mismatched_results_stay_in_denominator():
    record = {"case_id": "c", "repeat": 1, "requested_runtime": "dsh", "runtime": "dsh",
              "job": {"id": "job", "status": "completed"}, "model": "offline",
              "knowledge_mode": "references_only", "model_calls": 1, "job_ms": 1, "repair_attempts": 0,
              "ladder": {"rungs": [{}]}, "output": {"status": "saved"},
              "candidate_attempts": [{"status": "accepted"}], "held_out_behavior": {"status": "unverified"}}
    rows = [evaluate({**record, **change}, None, {}) for change in (
        {}, {"runtime": "python_workflow"}, {"activation_blocked": True}, {"job": {"id": "failed", "status": "failed"}},
        {"held_out_behavior": {"status": "passed_in_cases"}})]
    assert [row["outcome"] for row in rows] == [
        "unverified", "runtime_mismatch", "diagnostic_only", "failed", "passed_first"]
    assert summarize(rows)["groups"][0]["final_pass_rate"] == 1 / 5
    older = evaluate({**record, "runtime": "legacy", "requested_runtime": "python_workflow"}, None, {})
    assert older["runtime"] == older["requested_runtime"] == "python_workflow"
    assert older["outcome"] == "unverified"
