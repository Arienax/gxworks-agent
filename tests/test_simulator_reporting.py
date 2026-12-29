# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import os

import pytest

from simulator import InMemoryTestBackend, PLCTestRunner
from simulator.reporting import build_simulator_report, render_simulator_report_text


def _workflow(result, *, message="仿真测试已结束。", run_id="sim_fixture"):
    return {
        "status": result["status"],
        "message": message,
        "execution": {
            "result": result,
            "record": {"run_id": run_id, "suite_name": result.get("name", "")},
        },
    }


@pytest.mark.parametrize("expect, status", [({}, "executed"), ({"M0": 1}, "self_written_only")])
def test_completed_debug_runs_do_not_claim_behavioral_success(expect, status):
    from simulator.models import normalize_test_suite
    from simulator.observation import recorded_observation
    suite = {"tests": [{"name": "debug", "initial": {"M0": 0},
                        "steps": [{"id": "send", "after_ms": 100, "set": {"M0": 1}, "expect": expect}]}]}
    result = PLCTestRunner(InMemoryTestBackend()).run_suite(suite)
    report = build_simulator_report(_workflow(result), suite=suite)
    text = render_simulator_report_text(report)
    assert report["status"] == report["cases"][0]["status"] == status
    assert report["counts"]["passed"] == 0 and report["counts"]["unverified"] == 1
    assert "测试未完成" not in text and "全部通过" not in text and "未验证程序响应" in text
    assert report["cases"][0]["timeline"][0]["at_ms"] == 100
    replay = recorded_observation(normalize_test_suite(suite), result)
    assert replay["status"] == status
    if expect:
        check = next(event for event in replay["events"] if event["kind"] == "assertion")
        assert check["self_written"] and check["written_devices"] == ["M0"]


def test_cleanup_error_is_reported_alongside_the_primary_failure():
    suite = {"tests": [dict(name="cleanup", steps=[dict(expect={"Y0": 0})])]}

    class Broken(InMemoryTestBackend):
        def disconnect(self):
            super().disconnect()
            raise RuntimeError("disconnect rejected")

    result = PLCTestRunner(Broken()).run_suite(suite)
    case, = build_simulator_report(_workflow(result), suite=suite)["cases"]
    assert case["stage_label"] == "清理仿真环境" and case["issues"] == ["disconnect rejected"]
    result["results"][0].update(setup_stage="initial_sample", error="observation failed")
    case, = build_simulator_report(_workflow(result), suite=suite)["cases"]
    assert case["stage_label"] == "读取初始状态" and case["issues"] == ["observation failed", "disconnect rejected"]


def test_report_uses_confirmed_writes_and_omits_skipped_stimuli():
    suite = {"tests": [{"name": "pulse", "steps": [
        {"id": "first", "at_ms": 5, "set": {"M0": 1, "M1": 1, "M2": 1}},
        {"id": "late", "at_ms": 10, "set": {"M3": 1}}]}]}
    case = {"name": "pulse", "status": "error", "duration_ms": 12, "error": "MX_WRITE_FAILED",
            "steps": [{"step_id": "first", "at_ms": 7, "writes": {"M0": 1}},
                      {"step_id": "late", "at_ms": 12, "skipped": True}]}
    report = build_simulator_report(_workflow({"status": "error", "results": [case]}), suite=suite)
    timeline = report["cases"][0]["timeline"]
    assert len(timeline) == 1 and timeline[0]["at_ms"] == 7
    assert "M0" in timeline[0]["text"] and "M1" not in timeline[0]["text"] and "M2" not in timeline[0]["text"]
    case["steps"] = []
    assert not build_simulator_report(_workflow({"status": "error", "results": [case]}), suite=suite)["cases"][0]["timeline"]


def test_report_exposes_failed_assertion_instead_of_only_summary_counts(tmp_path):
    evidence = tmp_path / "result.json"
    evidence.write_text("{}", encoding="utf-8")
    result = {
        "name": "three pump regression",
        "status": "failed",
        "counts": {"passed": 5, "failed": 1, "error": 0, "unavailable": 0},
        "test_count": 6,
        "attempted_count": 6,
        "executed_count": 6,
        "not_executed_count": 0,
        "results": [
            {
                "name": "backup and reset",
                "status": "failed",
                "setup_stage": "complete",
                "execution_started": True,
                "error": "",
                "assertions": [
                    {
                        "step_id": "restored",
                        "at_ms": 700,
                        "address": "Y1",
                        "passed": False,
                        "detail": "actual=1, eq 0, tolerance=0.0",
                    }
                ],
                "invariant_violations": [],
            }
        ],
    }

    suite = {
        "tests": [
            {
                "name": "backup and reset",
                "description": "主泵故障后切换备用泵，复位后恢复主泵运行",
                "steps": [
                    {"id": "reset_pulse", "at_ms": 600, "set": {"X11": 1}},
                    {
                        "id": "restored",
                        "at_ms": 700,
                        "set": {},
                        "expect": [{"address": "Y1", "operator": "eq", "value": 0}],
                    },
                ],
            }
        ]
    }
    program = {
        "devices": {
            "X11": {"comment": "故障复位按钮"},
            "Y1": {"comment": "2号泵接触器"},
        }
    }
    report = build_simulator_report(
        _workflow(result),
        evidence_path=evidence,
        suite=suite,
        program=program,
    )
    text = render_simulator_report_text(report)

    assert report["primary_reason"] == "2号泵接触器（Y1）实际仍处于接通状态，预期应断开"
    assert report["cases"][0]["display_name"] == "主泵故障后切换备用泵，复位后恢复主泵运行"
    assert report["cases"][0]["timeline"][0]["text"] == "按下故障复位按钮（X11）"
    assert report["cases"][0]["failed_expectations"][0]["expected_text"] == "断开"
    assert report["cases"][0]["failed_expectations"][0]["actual_text"] == "接通"
    assert report["counts"]["passed"] == 5
    assert "2号泵接触器（Y1）实际仍处于接通状态，预期应断开" in text
    assert "700 ms：状态检查失败" in text
    assert "restored" not in text
    assert "backup and reset" not in text
    assert str(evidence.resolve()) not in text
    assert "运行证据：已保存" in text


def test_report_exposes_environment_stage_and_exact_gateway_error():
    error = "Unknown gateway endpoint. [NOT_FOUND]"
    result = {
        "name": "fixture",
        "status": "unavailable",
        "counts": {"passed": 0, "failed": 0, "error": 0, "unavailable": 1},
        "test_count": 6,
        "attempted_count": 1,
        "executed_count": 0,
        "not_executed_count": 6,
        "error": error,
        "results": [
            {
                "name": "first",
                "status": "unavailable",
                "setup_stage": "cpu_reset",
                "execution_started": False,
                "environment_failure": True,
                "error": error,
                "assertions": [],
                "invariant_violations": [],
            }
        ],
    }

    report = build_simulator_report(_workflow(result, message="仿真环境尚未就绪。"))
    text = render_simulator_report_text(report)

    assert report["primary_reason"] == "Unknown gateway endpoint. [未找到]"
    assert report["cases"][0]["stage_label"] == "复位仿真 CPU"
    assert report["not_executed_count"] == 6
    assert "版本" in report["recommendations"][0] or "修复版" in report["recommendations"][0]
    assert "复位仿真 CPU" in text


def test_recorded_generic_timeline_keeps_typed_values_write_events_and_failed_checks():
    from simulator.signals import normalize_scenario
    from simulator.runner import PLCTestRunner
    from simulator.backends import InMemoryTestBackend
    from simulator.observation import recorded_observation
    _config, suite = normalize_scenario({"title": "Typed replay", "duration_ms": 300, "sample_ms": 50,
        "signals": [{"id": "value", "address": "D0", "data_type": "REAL", "role": "input"}],
        "initial": {"value": 0}, "steps": [{"at_ms": 100, "set": {"value": -2.5}},
            {"at_ms": 200, "expect": {"value": 10}}]})
    result = PLCTestRunner(InMemoryTestBackend()).run_suite(suite)
    assert not result["passed"]
    replay = recorded_observation(suite, result, binding={"version_id": "v1"})
    assert replay["status"] == "failed" and replay["binding"]["version_id"] == "v1"
    assert any(row["values"].get("value") == -2.5 for row in replay["samples"])
    writes = [event for event in replay["events"] if event["kind"] == "write"]
    assert writes[0]["values"]["value"] == -2.5
    check = next(event for event in replay["events"] if event["kind"] == "assertion")
    assert check["passed"] is False and check["actual"] == -2.5 and check["expected"] == 10


def test_observation_snapshot_does_not_fill_missing_data_and_preserves_sample_limits():
    from simulator.signals import normalize_scenario
    from simulator.observation import SimulationObservation
    config, _suite = normalize_scenario({"signals": [{"id": "real", "address": "D0", "data_type": "REAL"}]})
    view = SimulationObservation(config, limit=2)
    view.sample({"D0": 0, "D1": 0x3f80}, at_ms=0)
    view.sample({"D0": 0}, at_ms=50)
    assert view.snapshot()["latest"]["values"]["real"] is None
    assert view.snapshot()["latest"]["errors"]["real"]
    view.sample({"D0": 0, "D1": 0x4000}, at_ms=100)
    snapshot = view.snapshot(after=1)
    assert snapshot["sample_count"] == 3 and snapshot["dropped_samples"] == 1
    assert [row["values"]["real"] for row in snapshot["samples"]] == [None, 2.0]


def test_partial_assertion_read_does_not_replace_a_complete_sample_or_invent_missing_inputs():
    from simulator.signals import normalize_scenario
    from simulator.observation import SimulationObservation
    config, _suite = normalize_scenario({"signals": [
        {"id": "input", "address": "D0", "data_type": "INT"},
        {"id": "output", "address": "D1", "data_type": "INT"}]})
    view = SimulationObservation(config)
    view.progress({"event": "test_started", "test_name": "case"})
    view.progress({"event": "trace", "trace": {"event": "sample", "at_ms": 100, "values": {"D0": 2, "D1": 3}}})
    view.progress({"event": "trace", "trace": {"event": "expect", "at_ms": 100, "values": {"D1": 3}}})
    latest = view.snapshot()["latest"]
    assert latest["values"] == {"input": 2, "output": 3} and not latest["errors"]
