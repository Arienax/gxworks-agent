# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Simulator2 MCP writes use the selected CPU, never the physical reader or CPU lifecycle."""
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

pytest.importorskip("mcp")

from agent_runtime.plc_tools import build_default_tool_registry, build_tool_context
from agent_runtime.tool_policy import SIMULATOR2_WRITE_TOOLS
from application import simulator_view
from application.engineering_session import EngineeringSession
from application.program_inspection import ProgramInspectionService
from integrations.mcp.discovery import APPLY, READ, DiscoveryAdapter
from integrations.mcp.local_adapter import LocalMCPToolAdapter
from plc.device_policy import native_simulator_profile
from simulator.gateway import GatewayOperationError, GXSimulatorGatewayClient, confirmed_write_details


class Gateway(GXSimulatorGatewayClient):
    """Exercise the actual HTTP client's route, request and acknowledgement checks."""

    uses_wall_clock = False

    def __init__(self, model="FX3U"):
        super().__init__()
        profile = native_simulator_profile(model)
        self.details = dict(connected=True, simulator_only=True, route="GX Simulator2", unit_type=48,
                            target_binding="first", capabilities=dict(target_cpu_binding=True, bound_device_write=True),
                            cpu_type=profile["cpu_type"], observed_cpu_type=profile["model_code"],
                            observed_cpu_name=model + "CPU")
        self.values = {profile["device"]: profile["value"]}
        self.writes, self.delays, self.calls = [], [], []
        self.ack = {}
        self.after_wait = None

    def _request(self, method, path, payload=None):
        self.calls.append(path)
        if path == "/health":
            return dict(self.details)
        assert path in {"/devices/write", "/observations/read"}
        assert payload["protocol_version"] == 3 and payload["target_binding"] == self.details["target_binding"]
        reply = dict(simulator_only=True, route="GX Simulator2", target_binding=payload["target_binding"])
        devices = payload["devices"]
        if path == "/devices/write":
            self.writes.append({d["device"]: d["value"] for d in devices})
            self.values.update(self.writes[-1])
            return {**reply, "written": len(devices), **self.ack}
        assert 1 <= len(devices) <= 64
        return dict(reply, values={d["key"]: self.values.get(d["device"], 0) for d in devices})

    def advance_ms(self, milliseconds):
        self.delays.append(milliseconds)
        self.values["Y0"] = self.values.get("X0", 0)
        if self.after_wait:
            self.after_wait()


@pytest.fixture
def local(tmp_path, monkeypatch):
    gateway = Gateway()
    views = simulator_view.SimulationViewService(static_dir=tmp_path)
    monkeypatch.setattr(simulator_view, "_views", views)
    monkeypatch.setattr("simulator.runtime.get_simulator_gateway_runtime", lambda: SimpleNamespace(
        ensure_gateway=lambda: None, client=lambda **kw: gateway))
    with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        tools = {tool.name: tool for tool in adapter.list_tools()}

        def call(name, **args):
            response = adapter.call_tool(name, args, str(len(gateway.calls)))
            body = json.loads(response.content[0].text)
            Draft202012Validator(tools[name].output_schema).validate(body)
            assert not response.is_error, body
            return body["data"]

        ref = call("connect_simulator")["targets"][0]["target_ref"]
        yield gateway, ref, call, adapter, tools
        assert not session.workspace.exists()
    views.close()


def test_direct_io_uses_simulator_only_and_preserves_counts(local):
    gateway, ref, call, adapter, tools = local
    for name in SIMULATOR2_WRITE_TOOLS:
        assert not tools[name].annotations.read_only_hint and tools[name].annotations.destructive_hint
    writes = dict(X7=True, Y0=1, S1=False, M4=0, D0=-1, T1=20, C200=-100000)
    data = call("write_simulator_devices", target_ref=ref, values=writes)
    assert data["written"] == 7 and data["values"] == data["writes"] == {**writes, "D0": 65535}
    assert gateway.writes == [dict(X7=1, Y0=1, S1=0, M4=0, D0=65535, TN1=20, CN200=-100000)]
    assert data["physical_plc"] is False and data["program_correspondence"] == "unverified"
    assert call("read_simulator_devices", target_ref=ref, addresses=["T1", "C200"])["values"] == {"T1": 20, "C200": -100000}
    assert not gateway.connected  # reused the server connection, no local ownership


@pytest.mark.parametrize("source", [
    dict(steps=[{"wait_ms": 1}]),
    dict(suite={"tests": [dict(name="observe", initial={"X0": 0}, steps=[{"set": {"X0": 1}}])]}),
    dict(config={"duration_ms": 100, "signals": [dict(id="lamp", address="Y0", data_type="BOOL")]}),
])
def test_completed_operations_without_assertions_are_unverified(local, source):
    _, ref, call, _, _ = local
    result = call("run_simulator_scenario", target_ref=ref, **source)
    assert result["status"] == "executed" and result["verification_status"] == "unverified"
    assert not result["passed"] and not result["verified"] and result["code"] == "no_behavioral_assertions"
    assert result["failed_step"] is None and result["coverage"]["assertion_count"] == 0


def test_direct_writes_mark_overlapping_and_independent_assertions_in_order(local):
    _, ref, call, _, _ = local
    result = call("run_simulator_scenario", target_ref=ref, steps=[
        dict(writes={"Y00": 1}, wait_ms=0, reads=["Y0"], expect={"Y0": 1}),
        dict(wait_ms=0, reads=["Y0", "Y1"], expect={"Y0": 1, "Y1": 0})])
    assert result["steps"][0]["assertions"][0]["self_written"]
    assert result["coverage"]["written_outputs"] == result["coverage"]["self_written_assertions"] == ["Y0"]
    assert result["coverage"]["independent_assertions"] == ["Y1"]
    assert result["coverage"]["coverage_warnings"] and result["coverage"]["self_written_assertion_count"] == 2
    assert result["verified"]
    own = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="loop", initial={"D00": 0}, steps=[dict(set={"D00": 1}, wait_for={"D00": 1})])]})
    assert own["verification_status"] == "self_written_only" and not own["verified"]
    assert own["results"][0]["assertions"][0]["self_written"] and own["coverage"]["assertion_count"] == 1
    trace = call("get_simulator_trace", view_ref=own["view_ref"])
    assert trace["status"] == "self_written_only"
    from application.simulator_view import get_simulation_views
    timeline = get_simulation_views().get(own["view_ref"]).snapshot()
    event = next(event for event in timeline["events"] if event["kind"] == "assertion")
    assert event["self_written"] and event["written_devices"] == ["D0"]


def test_only_invariants_still_provide_behavioral_evidence(local):
    _, ref, call, _, _ = local
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="safe", steps=[dict(sample=True)],
             invariants=[dict(type="mutual_exclusion", devices=["Y0", "Y1"])])]})
    assert result["passed"] and result["verified"] and result["coverage"]["invariant_count"] == 1
    for addresses, independent in ((["M0", "M1"], False), (["M0", "Y0"], True)):
        result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
            dict(name="control", initial={"M0": 0, "M1": 0}, steps=[dict(sample=True)],
                 invariants=[dict(type="mutual_exclusion", devices=addresses)])]})
        check, = result["coverage"]["invariant_checks"]
        assert check["self_written"] is not independent and "M0" in check["written_devices"]
        assert result["coverage"]["coverage_warnings"] and result["verified"] is independent


@pytest.mark.parametrize("phase", ["expect", "wait_for"])
def test_connected_transient_mutex_is_not_lost_between_complete_samples(local, monkeypatch, phase):
    gateway, ref, call, _, _ = local
    request = gateway._request
    polls = []

    def transient(method, path, payload=None):
        response = request(method, path, payload)
        values = response.get("values", {})
        if "Y0" in values and "D20" not in values:
            polls.append(values)
            for key in ("Y0", "Y1"):
                if key in values:
                    values[key] = int(len(polls) == 1)
        return response

    monkeypatch.setattr(gateway, "_request", transient)
    step = {"expect": {"Y0": 1}} if phase == "expect" else {"wait_for": {"Y0": 0, "Y1": 0}}
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="mutex", trace_devices=["D20"], steps=[step],
             invariants=[dict(type="mutual_exclusion", devices=["Y0", "Y1"])])]})
    case, = result["results"]
    assert all(item["passed"] for item in case["assertions"])
    assert result["status"] == case["status"] == "failed" and result["code"] == "invariant_violation"
    assert not result["verified"] and not case["verified"]
    assert case["invariant_violations"][0]["values"] == {"Y0": 1, "Y1": 1}
    timeline = simulator_view.get_simulation_views().get(result["view_ref"]).snapshot()
    assert timeline["status"] == "failed"
    assert timeline["sample_count"] == 2 + int(phase == "wait_for")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("expected", [0, 1])
def test_mixed_suite_requires_evidence_in_each_case(local, reverse, expected):
    from simulator import InMemoryTestBackend, PLCTestRunner
    _, ref, call, _, _ = local
    tests = [dict(name="write", initial={"X0": 0}, steps=[dict(set={"X0": 1})]),
             dict(name="check", steps=[dict(expect={"Y0": expected})])]
    if reverse:
        tests.reverse()
    suite = dict(plc_model="FX3U", tests=tests)
    direct = PLCTestRunner(InMemoryTestBackend()).run_suite(suite)
    result = call("run_simulator_scenario", target_ref=ref, suite=suite)
    for key in ("status", "passed", "verified", "verification_status"):
        assert result[key] == direct[key]
    assert not result["passed"] and not result["verified"]
    assert result["coverage"]["independent_assertion_count"] == 1
    if expected:
        assert result["status"] == "failed" and result["code"] == "assertion_mismatch"
    else:
        assert result["status"] == "executed" and result["code"] == "no_behavioral_assertions"
        assert result["verification_status"] == "unverified" and result["failed_step"] is None
        assert {item["name"]: item["verified"] for item in result["results"]} == {"write": False, "check": True}
        assert call("get_simulator_trace", view_ref=result["view_ref"])["status"] == "executed"


@pytest.mark.parametrize("reverse", [False, True])
def test_independent_case_cannot_verify_a_loopback_case(local, reverse):
    from simulator import InMemoryTestBackend, PLCTestRunner
    from simulator.models import normalize_test_suite
    from simulator.verification import evaluate_suite_result
    _, ref, call, _, _ = local
    tests = [dict(name="loop", initial={"M0": 1}, steps=[dict(expect={"M0": 1})]),
             dict(name="independent", steps=[dict(expect={"Y0": 0})])]
    suite = dict(plc_model="FX3U", tests=tests[::-1] if reverse else tests)
    direct = PLCTestRunner(InMemoryTestBackend()).run_suite(suite)
    result = call("run_simulator_scenario", target_ref=ref, suite=suite)
    for outcome in (direct, result):
        assert outcome["status"] == "executed" and outcome["code"] == "self_written_only"
        assert outcome["verification_status"] == "unverified" and not outcome["verified"]
        assert {row["name"]: row["verified"] for row in outcome["results"]} == {
            "loop": False, "independent": True}
    verdict = evaluate_suite_result(normalize_test_suite(suite), direct)
    assert verdict["category"] == "incomplete" and verdict["detail"] == "self_written_only"
    assert call("get_simulator_trace", view_ref=result["view_ref"])["status"] == "executed"


def _delay_gateway(gateway, monkeypatch, *, write_ms, read_ms):
    from simulator import connected, runner
    tick = [0]
    clock = SimpleNamespace(monotonic=lambda: tick[0] / 1000)
    monkeypatch.setattr(connected, "time", clock)
    monkeypatch.setattr(runner, "time", clock)
    gateway.uses_wall_clock = True
    request = gateway._request

    def delayed(method, path, payload=None):
        tick[0] += {"/devices/write": write_ms, "/observations/read": read_ms}.get(path, 0)
        gateway.values["Y0"] = gateway.values.get("X0", 0)
        return request(method, path, payload)

    gateway._request = delayed
    gateway.after_wait = lambda: tick.__setitem__(0, tick[0] + gateway.delays[-1])


@pytest.mark.parametrize("latency", [7, 40, 70])
def test_short_absolute_steps_report_io_lateness_without_aborting(local, monkeypatch, latency):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=latency, read_ms=latency)
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="short", initial={"X0": 0}, steps=[
            dict(at_ms=0, set={"X0": 1}), dict(at_ms=20, expect={"Y0": 1})])]})
    assert result["passed"] and result["verified"] and not gateway.delays
    row = result["steps"][1]
    assert row["at_ms"] == 3 * latency and row["planned_at_ms"] == 20
    assert row["timing_overrun_ms"] == row["timing_drift_ms"] == 3 * latency - 20
    assertion, = result["results"][0]["assertions"]
    assert assertion["timing_drift_ms"] == 4 * latency - 20


@pytest.mark.parametrize("timeout_ms", [60, 5000])
def test_gateway_read_latency_cannot_skip_fault_or_its_scan_window(local, monkeypatch, timeout_ms):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=0, read_ms=55)
    fault = dict(type="stuck_on", device="X0", at_ms=15)
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="late", initial={"X0": 0}, timeout_ms=timeout_ms, fault_injections=[fault],
             steps=[dict(expect={"Y0": 0}), dict(at_ms=35, expect={"Y0": 0})])]})
    case, = result["results"]
    assert not case["verified"] and not result["verified"] and not result["passed"]
    assert {"X0": 1} in gateway.writes and gateway.writes[-1] == {"X0": 0}
    assert case["fault_injections"] == [fault]
    execution, = case["fault_executions"]
    assert execution["activated"] and execution["effective"] and execution["applied_writes"] >= 1
    assert execution["activated_at_ms"] >= 55 and execution["timing_drift_ms"] == execution["activated_at_ms"] - 15
    if timeout_ms == 60:
        assert result["status"] == "error" and result["code"] == "test_timeout"
        assert len(case["assertions"]) == 1
    else:
        assert result["status"] == "failed" and result["code"] == "assertion_mismatch"
        assert case["assertions"][-1]["actual"] == 1
        assert case["assertions"][-1]["at_ms"] >= execution["activated_at_ms"] + 20


@pytest.mark.parametrize("failure", ["partial", "unknown"])
def test_connected_fault_restore_reports_incomplete_writes_and_stops(local, monkeypatch, failure):
    gateway, ref, call, _, _ = local
    request = gateway._request
    restores = []

    def fail_restore(method, path, payload=None):
        if path == "/devices/write" and all(point["value"] == 0 for point in payload["devices"]):
            restores.append([point["key"] for point in payload["devices"]])
            if failure == "unknown":
                raise ConnectionResetError("restore reply lost")
            gateway.values["X0"] = 0
            raise GatewayOperationError("partial restore", code="SIMULATOR_WRITE_FAILED",
                                        details={"completed_count": 1})
        return request(method, path, payload)

    monkeypatch.setattr(gateway, "_request", fail_restore)
    case = dict(name="restore", initial={"X0": 1, "X1": 1}, steps=[dict(expect={"Y0": 0})],
                fault_injections=[dict(type="stuck_on", device=key) for key in ("X0", "X1")])
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        case, dict(name="next", initial={"X2": 1}, steps=[dict(expect={"Y2": 0})])]})
    row, = result["results"]
    assert result["status"] == row["status"] == "unavailable" and not result["verified"]
    assert row["setup_stage"] == "cleanup" and row["cleanup_stage"] == "fault_restore" and row["cleanup_error"]
    assert restores == [["X0", "X1"]] and "X2" not in gateway.values
    if failure == "unknown":
        assert result["code"] == "SIMULATOR_WRITE_OUTCOME_UNKNOWN"
        assert result["outcome_unknown"] and not result["retry_safe"]
        assert result["next_actions"][-1]["arguments"]["addresses"] == ["X0", "X1"]
        assert all(not entry["restored"] for entry in row["fault_executions"])
    else:
        assert result["code"] == "SIMULATOR_WRITE_FAILED" and result["partial_write"]
        assert result["writes"] == row["writes"] == {"X0": 0} and row["failed_device"] == "X1"
        assert [entry["restored"] for entry in row["fault_executions"]] == [True, False]


def test_failed_stimulus_receipt_survives_successful_fault_cleanup(local, monkeypatch):
    gateway, ref, call, _, _ = local
    request = gateway._request

    def lose_stimulus(method, path, payload=None):
        reply = request(method, path, payload)
        if path == "/devices/write" and gateway.writes[-1] == {"M1": 1}:
            raise ConnectionResetError("stimulus reply lost")
        return reply

    monkeypatch.setattr(gateway, "_request", lose_stimulus)
    case = dict(name="uncertain", initial={"X0": 0, "M1": 0}, steps=[dict(set={"M1": 1})],
                fault_injections=[dict(type="stuck_on", device="X0")])
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [case]})
    assert gateway.writes[-1] == {"X0": 0} and gateway.writes.count({"M1": 1}) == 1
    assert result["code"] == "SIMULATOR_WRITE_OUTCOME_UNKNOWN"
    assert not result["retry_safe"] and result["requested_devices"] == ["M1"]
    assert result["results"][0]["outcome_unknown"] and result["results"][0]["setup_stage"] == "stimulus_write"
    assert result["next_actions"][-1]["arguments"]["addresses"] == ["M1"]


@pytest.mark.parametrize("wait_target", [20, 40, 60])
def test_only_wait_crossing_the_absolute_target_invalidates_it(local, monkeypatch, wait_target):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=40, read_ms=40)
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="wait", initial={"X0": 0}, steps=[
            dict(wait_for={"Y0": 0}), dict(after_ms=0, expect={"Y0": 0}),
            dict(at_ms=wait_target, set={"X0": 1})])]})
    assert result["steps"][0]["completed_at_ms"] == 40
    if wait_target < 40:
        assert result["code"] == "timing_overrun" and result["steps"][-1]["skipped"]
        assert gateway.writes == [{"X0": 0}]
    else:
        assert result["passed"] and result["steps"][-1]["timing_overrun_ms"] == 80 - wait_target
        assert gateway.writes == [{"X0": 0}, {"X0": 1}]


def test_prepared_scenario_can_finish_sampling_at_the_duration_boundary(local, monkeypatch):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=40, read_ms=40)
    config = dict(duration_ms=200, sample_ms=50, signals=[
        dict(id="start", address="X0", data_type="BOOL", role="input"),
        dict(id="lamp", address="Y0", data_type="BOOL", role="output")],
        initial=dict(start=False), steps=[
            dict(at_ms=0, set={"start": True}), dict(at_ms=50, expect={"lamp": True})])
    prepared = call("prepare_simulator_scenario", config=config)
    result = call("run_simulator_scenario", target_ref=ref, suite=prepared["suite"])
    assert result["verified"] and result["steps"][1]["timing_overrun_ms"] == 70
    end = result["steps"][-1]
    assert end["planned_at_ms"] == 200 and end["completed_at_ms"] == 240


def test_late_io_cannot_start_a_write_past_the_case_timeout(local, monkeypatch):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=40, read_ms=40)
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="budget", initial={"X0": 0}, timeout_ms=30, steps=[
            dict(expect={"Y0": 0}), dict(at_ms=20, set={"X0": 1})])]})
    assert result["code"] == "test_timeout" and gateway.writes == [{"X0": 0}]


def test_io_time_is_measured_and_deducted_from_absolute_waits(local, monkeypatch):
    gateway, ref, call, _, _ = local
    _delay_gateway(gateway, monkeypatch, write_ms=7, read_ms=3)
    quick = call("run_simulator_scenario", target_ref=ref, steps=[
        dict(writes={"X0": 1}, wait_ms=100, reads=["Y0"], expect={"Y0": 1})])
    row, = quick["steps"]
    assert row["write_ms"] == 10 and row["read_ms"] == 3
    assert row["requested_wait_ms"] == row["planned_at_ms"] == 100
    assert row["at_ms"] == row["actual_elapsed_ms"] == 113 and row["timing_drift_ms"] == 13
    suite = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="delayed", initial={"X0": 0}, steps=[
            dict(at_ms=0, set={"X0": 1}), dict(at_ms=100, expect={"Y0": 1})])]})
    assert suite["passed"] and gateway.delays[-1] == 87
    assert suite["steps"][0]["write_completed_at_ms"] == 10
    assert suite["steps"][1]["at_ms"] == 100 and suite["steps"][1]["completed_at_ms"] == 103
    case, = suite["results"]
    assert case["setup_elapsed_ms"] == 16 and case["elapsed_ms"] == 122
    assert case["timing_drift_ms"] == 6 and suite["steps"][1]["timing_drift_ms"] == 0
    assert case["assertions"][0]["timing_drift_ms"] == 3


def test_quick_steps_continue_after_mismatch_and_compare_word_patterns(local):
    gateway, ref, call, adapter, tools = local
    result = call("run_simulator_scenario", target_ref=ref, steps=[
        dict(label="press", writes={"X00": True, "D4": -1}, reads=["Y0", "D4"], expect={"Y0": 0, "D4": 65535}),
        dict(label="release", writes={"X0": False}, wait_ms=10, reads=["Y0"], expect={"Y0": False})])
    assert not result["passed"] and result["failed_step"] == 0 and result["code"] == "assertion_mismatch"
    assert result["steps"][0]["mismatches"] == {"Y0": {"expected": 0, "actual": 1}}
    assert result["steps"][1]["passed"] and result["coverage"]["inputs_both_states"] == ["X0"]
    assert gateway.delays == [150, 10] and gateway.values["X0"] == 0


@pytest.mark.parametrize("source", ["view_ref", "suite", "config"])
def test_prepared_and_inline_typed_scenarios_run_without_web_assets(local, source):
    gateway, ref, call, adapter, tools = local
    config = dict(duration_ms=150, sample_ms=50, signals=[
        dict(id="start", address="X0", data_type="BOOL", role="input"),
        dict(id="lamp", address="Y0", data_type="BOOL", role="output"),
        dict(id="speed", address="D10", data_type="REAL", role="input")],
        initial=dict(start=False, speed=1.5), steps=[
            dict(at_ms=50, set={"start": True}),
            dict(at_ms=100, expect=dict(lamp=True, speed=dict(value=1.49, tolerance=0.02)))])
    prepared = call("prepare_simulator_scenario", config=config)
    assert not prepared["execution_started"] and not gateway.writes
    data = call("run_simulator_scenario", target_ref=ref, **{source: config if source == "config" else prepared[source]})
    assert data["passed"] and data["failed_step"] is None
    assert [a["actual"] for a in data["results"][0]["assertions"]] == [True, 1.5]
    assert gateway.writes == [dict(X0=0, D10=0, D11=16320), {"X0": 1}]
    trace = call("get_simulator_trace", view_ref=data["view_ref"])
    assert trace["latest"]["values"]["lamp"] and trace["status"] == "passed"
    assert data["view_ref"] != prepared["view_ref"] and not data["url"]


@pytest.mark.parametrize("step", [
    {"writes": {"X8": 1}}, {"writes": {"Y0": 2}}, {"writes": {"D1": False}},
    {"writes": {"M8000": 1}}, {"writes": {"D8000": 1}}, {"writes": {"SM0": 1}},
    {"writes": {"C0": 100000}}, {"writes": {"D0": 2, "d00": 3}},
    {"reads": ["X0", "X00"]}, {"reads": ["D1"], "expect": {"D2": 1}}, {"wait_ms": 15001},
])
def test_invalid_later_step_cannot_apply_earlier_writes(local, step):
    gateway, ref, _, adapter, _ = local
    reply = adapter.call_tool("run_simulator_scenario", dict(target_ref=ref, steps=[{"writes": {"X0": 1}}, step]), "bad")
    assert reply.is_error and json.loads(reply.content[0].text)["error"]["code"] == "INVALID_ARGUMENTS"
    assert not gateway.writes


@pytest.mark.parametrize("mutate,code", [
    ({"simulator_only": False}, "PERMISSION_DENIED"), ({"unit_type": 1}, "PERMISSION_DENIED"),
    ({"target_binding": "second"}, "STALE_SIMULATOR_TARGET"),
    ({"capabilities": {}}, "SIMULATOR_GATEWAY_UPDATE_REQUIRED"),
    ({"observed_cpu_type": 12345}, "SIMULATOR_TARGET_MISMATCH"),
])
def test_no_fallback_to_unbound_or_wrong_target(local, mutate, code):
    gateway, ref, _, adapter, _ = local
    gateway.details.update(mutate)
    reply = adapter.call_tool("write_simulator_devices", dict(target_ref=ref, values={"X0": 1}), "bad")
    assert reply.is_error and json.loads(reply.content[0].text)["error"]["code"] == code
    assert not gateway.writes


def test_stale_connection_mid_run_aborts_later_writes(local):
    gateway, ref, call, _, _ = local
    gateway.after_wait = lambda: gateway.details.update(target_binding="second")
    data = call("run_simulator_scenario", target_ref=ref, steps=[{"writes": {"X0": 1}}, {"writes": {"X1": 1}}])
    assert data["code"] == "STALE_SIMULATOR_TARGET" and data["failed_step"] == 0
    assert gateway.writes == [{"X0": 1}] and data["coverage"]["written"] == ["X0"]


@pytest.mark.parametrize("operation", ["direct", "steps", "initial", "stimulus"])
def test_partial_write_reports_only_confirmed_points_and_never_retries(local, monkeypatch, operation):
    gateway, ref, call, adapter, tools = local
    original = gateway._request
    values = dict(M0=1, M1=1, M2=1, M3=1)
    confirmed = dict(M0=1, M1=1)
    initial = dict.fromkeys(values, 0)

    def fail_third(method, path, payload=None):
        if path != "/devices/write" or payload["devices"][0]["value"] == 0:
            return original(method, path, payload)
        keys = [item["key"] for item in payload["devices"]]
        assert keys == list(values)
        gateway.writes.append(confirmed)
        gateway.values.update(confirmed)
        raise GatewayOperationError("third point", status=502, code="MX_WRITE_FAILED", details=dict(
            completed_count=2, written_devices=keys[:2], failed_device=keys[2], remaining_devices=keys[3:],
            mx_return_code=1234))

    monkeypatch.setattr(gateway, "_request", fail_third)
    if operation == "direct":
        name = "write_simulator_devices"
        reply = adapter.call_tool(name, dict(target_ref=ref, values=values), "partial")
        assert reply.is_error
        body = json.loads(reply.content[0].text)
        Draft202012Validator(tools[name].output_schema).validate(body)
        result = body["error"]
    else:
        if operation == "steps":
            args = dict(steps=[dict(writes=values), dict(writes={"X0": 1})])
        else:
            case = dict(name="partial", initial=initial if operation == "stimulus" else values,
                        steps=[{"set": values}, {"expect": {"Y0": 1}}])
            args = dict(suite={"tests": [case]})
        result = call("run_simulator_scenario", target_ref=ref, **args)
        assert not result["passed"] and not result["verified"]
        if operation == "initial":
            assert result["steps"] == [] and result["results"][0]["writes"] == confirmed
        else:
            row, = result["steps"]
            assert row["writes"] == confirmed and row["partial_write"] and row["failed_device"] == "M2"
    assert result["code"] == "MX_WRITE_FAILED" and "SetDevice" in result["evidence_boundary"]
    assert result["partial_write"] and result["completed_count"] == 2 and result["mx_return_code"] == 1234
    assert result["writes"] == confirmed and result["written_devices"] == list(confirmed)
    assert result["failed_device"] == "M2" and result["remaining_devices"] == ["M3"]
    assert result["coverage"]["written"] == list(initial if operation == "stimulus" else confirmed)
    assert gateway.writes == ([initial, confirmed] if operation == "stimulus" else [confirmed])
    assert {key for key in values if gateway.values.get(key)} == set(confirmed)


@pytest.mark.parametrize("http_error", [True, False])
def test_gateway_preserves_structured_write_errors(monkeypatch, http_error):
    import io
    import urllib.error

    details = dict(completed_count=1, written_devices=["X0"], failed_device="X1", remaining_devices=[])
    reply = json.dumps(dict(ok=False, error_code="MX_WRITE_FAILED", error="write failed", details=details))

    def request(*args, **kwargs):
        stream = io.BytesIO(reply.encode())
        if http_error:
            raise urllib.error.HTTPError("http://localhost", 502, "write", {}, stream)
        return stream

    monkeypatch.setattr("urllib.request.urlopen", request)
    with pytest.raises(GatewayOperationError) as caught:
        GXSimulatorGatewayClient()._request("POST", "/devices/write", {})
    assert caught.value.details == details and caught.value.code == "MX_WRITE_FAILED"
    assert confirmed_write_details(dict(X0=1, X1=0), caught.value)["writes"] == {"X0": 1}
    for invalid in ({}, {"completed_count": True}, {"completed_count": 2},
                    {"completed_count": 1, "written_devices": ["X1"]}):
        assert not confirmed_write_details(dict(X0=1, X1=0), GatewayOperationError("legacy", details=invalid))


def test_ack_mismatch_does_not_repeat_a_write(local):
    gateway, ref, call, _, _ = local
    gateway.ack["written"] = 0
    result = call("run_simulator_scenario", target_ref=ref, steps=[{"writes": {"M0": 1}}])
    assert not result["passed"] and result["code"] == "SIMULATOR_WRITE_OUTCOME_UNKNOWN"
    assert result["outcome_unknown"] and not result["retry_safe"]
    assert len(gateway.writes) == 1 and result["coverage"]["written"] == []


@pytest.mark.parametrize("operation", ["direct", "compact", "steps", "initial", "stimulus"])
def test_lost_receipt_never_replays_a_write_or_claims_zero_effects(local, monkeypatch, operation):
    gateway, ref, call, adapter, tools = local
    original = gateway._request
    values = {"M8": 1, "M3": 1}
    # The suite DSL sorts address maps before constructing its native plan.
    requested = sorted(values) if operation in ("initial", "stimulus") else list(values)

    def lose_reply(method, path, payload=None):
        reply = original(method, path, payload)
        if path == "/devices/write" and payload["devices"][0]["value"]:
            if operation == "direct":
                raise TimeoutError("reply timeout")
            raise ConnectionResetError("reply lost after SetDevice")
        return reply

    monkeypatch.setattr(gateway, "_request", lose_reply)
    if operation in {"direct", "compact"}:
        name = "write_simulator_devices"
        args = dict(target_ref=ref, values=values)
        if operation == "compact":
            reply = DiscoveryAdapter(adapter, mode="local").call_tool(APPLY, dict(name=name, arguments=args), "lost")
        else:
            reply = adapter.call_tool(name, args, "lost")
        assert reply.is_error
        body = json.loads(reply.content[0].text)
        Draft202012Validator(tools[name].output_schema).validate(body)
        result = body["error"]
    else:
        if operation == "steps":
            args = dict(steps=[dict(writes=values), dict(writes={"M9": 1})])
        else:
            initial = values if operation == "initial" else dict.fromkeys(values, 0)
            args = dict(suite={"tests": [
                dict(name="lost", initial=initial, steps=[{"set": values}, {"expect": {"Y0": 1}}]),
                dict(name="forbidden", initial={"M9": 0}, steps=[{"set": {"M9": 1}}])]})
        result = call("run_simulator_scenario", target_ref=ref, **args)
        assert not result["passed"] and not result["verified"]
        assert len(result["steps"]) == (0 if operation == "initial" else 1)
        assert len(result["results"]) == (0 if operation == "steps" else 1)
        for row in result["steps"] + result["results"]:
            assert row["outcome_unknown"] and not row["retry_safe"] and row["requested_devices"] == requested
    assert result["code"] == "SIMULATOR_WRITE_OUTCOME_UNKNOWN"
    assert result["outcome_unknown"] and not result["retry_safe"] and result["write_outcome"] == "unknown"
    assert result["requested_devices"] == requested == list(gateway.writes[-1])
    assert not {"completed_count", "failed_device", "remaining_devices", "partial_write"}.intersection(result)
    assert result["coverage"]["written"] == (sorted(values) if operation == "stimulus" else [])
    assert [a["tool"] for a in result["next_actions"]] == ["list_simulator_targets", "read_simulator_devices"]
    rediscovered = call("list_simulator_targets")["targets"][0]
    assert rediscovered["connected"] and rediscovered["route"] == "GX Simulator2"
    read = result["next_actions"][1]["arguments"]
    assert read == {"target_ref": ref, "addresses": requested}
    assert call("read_simulator_devices", target_ref=rediscovered["target_ref"], addresses=read["addresses"])["values"] == values
    assert gateway.writes == ([dict.fromkeys(values, 0), values] if operation == "stimulus" else [values])


@pytest.mark.parametrize("stage", ["preflight", "readback"])
def test_disconnected_before_or_after_a_confirmed_write_has_distinct_evidence(local, monkeypatch, stage):
    from simulator.gateway import GatewayUnavailableError
    gateway, ref, _, adapter, _ = local
    original = gateway._request

    def interrupt(method, path, payload=None):
        if (stage == "preflight" and path == "/health") or (stage == "readback" and path == "/observations/read"):
            raise GatewayUnavailableError("connection reset")
        return original(method, path, payload)

    monkeypatch.setattr(gateway, "_request", interrupt)
    reply = adapter.call_tool("write_simulator_devices", dict(target_ref=ref, values={"M8": 1}), "dropped")
    error = json.loads(reply.content[0].text)["error"]
    assert reply.is_error and not error.get("outcome_unknown")
    if stage == "preflight":
        assert not gateway.writes
    else:
        assert error["code"] == "SIMULATOR_READBACK_FAILED" and error["readback_failed"]
        assert error["written_devices"] == ["M8"] and gateway.writes == [{"M8": 1}]


def test_gateway_scales_timeouts_for_reads_writes_and_reset_but_not_health(monkeypatch):
    import io
    from simulator.runtime import SimulatorGatewayRuntime
    from simulator.connected import ConnectedSimulator
    from plc.device_policy import native_simulator_write_plan

    calls = []
    client = SimulatorGatewayRuntime().client(timeout=2)
    client.connected = True
    gateway = Gateway()

    def send(request, timeout):
        path = request.selector
        payload = json.loads(request.data) if request.data else {}
        devices = payload.get("devices", [])
        calls.append((path, len(devices), timeout))
        if path == "/cpu/reset":
            reply = dict(reset=True)
        elif path == "/devices/read":
            reply = dict(values={item["key"]: 1 for item in devices})
        elif path == "/devices/write" and "target_binding" not in payload:
            reply = dict(written=len(devices))
        else:
            reply = gateway._request(request.method, path, payload)
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr("urllib.request.urlopen", send)
    words = {f"D{i}": i for i in range(256)}
    first = dict(list(words.items())[:64])
    client.write_bound(native_simulator_write_plan(first, "FX3U"), "first", "FX3U")
    client.write_many(words)
    client.read_many(list(words))
    ConnectedSimulator(client, "first", "FX3U").read_many(list(first))
    client.reset_cpu(list(words), initial_values=words)
    assert ("/devices/write", 64, 21.0) in calls and ("/devices/write", 256, 69.0) in calls
    assert ("/devices/read", 256, 69.0) in calls and ("/cpu/reset", 0, 143.0) in calls
    assert [row[1:] for row in calls if row[0] == "/observations/read"] == [(64, 21.0), (1, 5.25)]
    assert ("/health", 0, 2.0) in calls
    assert calls[-1] == ("/devices/read", 1, 2.0)


@pytest.mark.parametrize("fault", ["timeout", "truncated", "invalid_json"])
def test_managed_suite_stops_on_uncertain_http_write(monkeypatch, fault):
    import io
    import http.client
    from simulator import PLCTestRunner

    client = GXSimulatorGatewayClient()
    calls = []

    def send(request, timeout):
        calls.append(request.selector)
        if request.selector == "/devices/write":
            if fault == "timeout":
                raise TimeoutError("no reply")
            if fault == "truncated":
                raise http.client.IncompleteRead(b"{")
            return io.BytesIO(b"{")
        pytest.fail("Unexpected HTTP request")

    monkeypatch.setattr("urllib.request.urlopen", send)
    monkeypatch.setattr(client, "connect", lambda: setattr(client, "connected", True))
    monkeypatch.setattr(client, "disconnect", lambda: setattr(client, "connected", False))
    suite = {"tests": [dict(name=name, initial={"M7": 0}, steps=[dict(set={"M7": 1})])
                       for name in ("first", "second")]}
    result = PLCTestRunner(client).run_suite(suite)
    assert result["code"] == "SIMULATOR_WRITE_OUTCOME_UNKNOWN"
    assert result["outcome_unknown"] and not result["retry_safe"] and result["requested_devices"] == ["M7"]
    assert result["attempted_count"] == 1 and result["executed_count"] == 0
    assert result["results"][0]["outcome_unknown"] and result["results"][0]["setup_stage"] == "initial_write"
    assert calls == ["/devices/write"]


def test_busy_owned_gateway_is_not_replaced_on_health_timeout(monkeypatch):
    from simulator.runtime import SimulatorGatewayRuntime, SimulatorRuntimeError
    runtime = SimulatorGatewayRuntime()
    process = SimpleNamespace(poll=lambda: None)
    runtime._process = process
    monkeypatch.setattr(runtime, "health", lambda: None)
    monkeypatch.setattr("subprocess.Popen", lambda *a, **kw: pytest.fail("must not relaunch"))
    with pytest.raises(SimulatorRuntimeError, match="勿重放"):
        runtime.ensure_gateway()
    assert runtime._process is process


def test_x86_gateway_serves_next_client_after_connection_reset(tmp_path, monkeypatch):
    """Exercise the shipping TCP listener without opening an MX connection."""
    import os
    import socket
    import struct
    import subprocess
    from pathlib import Path
    from urllib.parse import urlsplit
    from simulator.runtime import SimulatorGatewayRuntime

    if os.name != "nt" or not any((Path(os.environ["WINDIR"]) / "Microsoft.NET").glob("Framework*/v4.*/csc.exe")):
        pytest.skip("requires the Windows .NET Framework compiler")
    build = Path(__file__).resolve().parents[1] / "tools" / "build_simulator_gateway.ps1"
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(build),
                    "-OutputDirectory", str(tmp_path)], check=True, timeout=60)
    monkeypatch.setenv("GX_SIMULATOR_GATEWAY_TOKEN", "")
    monkeypatch.setenv("GX_SIMULATOR_GATEWAY_URL", "")
    monkeypatch.delenv("GX_MX_COMPONENT_PROGID", raising=False)
    runtime = SimulatorGatewayRuntime(base_url=SimulatorGatewayRuntime._free_loopback_url(),
                                      executable=tmp_path / "PlcAi.GxSimulator2Gateway.exe")
    try:
        assert runtime.ensure_gateway()["connected"] is False
        process = runtime._process
        endpoint = urlsplit(runtime.base_url)
        with socket.create_connection((endpoint.hostname, endpoint.port), timeout=3) as connection:
            # Abort in the middle of the headers, before the server can reply.
            connection.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n")
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
        assert runtime.client().health()["route"] == "GX Simulator2"
        assert process.poll() is None
    finally:
        runtime.close()
    assert process.returncode == 0


def test_compact_tools_and_local_only_context(local):
    gateway, ref, _, adapter, _ = local
    compact = DiscoveryAdapter(adapter, mode="local")
    registry = build_default_tool_registry()
    for name, args in zip(SIMULATOR2_WRITE_TOOLS, [dict(values={"X0": 1}), dict(steps=[{"reads": ["X0"]}])]):
        args["target_ref"] = ref
        assert registry.call(name, args, build_tool_context({}))["error"]["code"] == "PERMISSION_DENIED"
        request = {"name": name, "arguments": args}
        assert compact.call_tool(READ, request, "read").is_error
        assert not compact.call_tool(APPLY, request, "apply").is_error
    assert gateway.writes == [{"X0": 1}]


@pytest.mark.parametrize("model", ["Q06UDEH", "L06"])
def test_hex_addresses_and_cpu_identity(model):
    gateway = Gateway(model)
    service = ProgramInspectionService(gateway=gateway)
    ref = service.list_simulator_targets()["targets"][0]["target_ref"]
    result = service.run_simulator_scenario(ref, steps=[dict(writes={"x01f": 1}, reads=["X1F"], expect={"X1F": 1})])
    assert result["passed"] and gateway.writes == [{"X1F": 1}]
    gateway.values["SD203"] = 0x102
    result = service.run_simulator_scenario(ref, steps=[dict(writes={"X1F": 0})])
    assert not result["passed"] and result["code"] == "SIMULATOR_PLC_STOPPED"
    assert len(gateway.writes) == 1


def test_full_suite_is_validated_before_any_io_and_ref_belongs_to_session(local):
    gateway, ref, call, adapter, _ = local
    valid = dict(name="one", initial={"D1": 0}, steps=[{"set": {"D1": 1}}])
    invalid = dict(name="two", initial={"M8000": 1}, steps=[{"expect": {"Y0": 0}}])
    for args in (dict(suite={"tests": [valid, invalid]}),
                 dict(suite={"tests": [valid], "plc_model": "Q06UDEH"}),
                 dict(steps=[{"writes": {"M0": 1}}], suite={"tests": [valid]}),
                 dict(steps=[{"wait_ms": 15000}] * 4),
                 dict(view_ref="unknown")):
        reply = adapter.call_tool("run_simulator_scenario", dict(target_ref=ref, **args), "reject")
        assert reply.is_error
    assert not gateway.writes
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        valid, dict(name="two", steps=[{"expect": {"D1": 1}}], trace_devices=[f"D{i}" for i in range(256)])]})
    assert result["status"] == "executed" and len(result["results"]) == 2
    assert result["results"][1]["verification_status"] == "self_written_only"
    assert len(result["coverage"]["observed"]) == 256
    assert gateway.writes == [{"D1": 0}, {"D1": 1}]


@pytest.mark.parametrize("relative", [False, True])
def test_suite_returns_actual_times_and_stops_before_expired_stimuli(local, relative):
    gateway, ref, call, _, _ = local
    gateway.after_wait = lambda: gateway.values.update(Y0=int(sum(gateway.delays) >= 300))
    steps = [dict(wait_for={"Y0": 1}, poll_ms=50),
             dict(set={"X0": 1}, **({"after_ms": 100} if relative else {"at_ms": 100})),
             dict(set={"X0": 0}, **({"after_ms": 100} if relative else {"at_ms": 200}))]
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="pulse", initial={"X0": 0}, steps=steps)]})
    assert result["steps"][0]["completed_at_ms"] == 300
    if relative:
        assert result["passed"] and [step["at_ms"] for step in result["steps"]] == [0, 400, 500]
        assert gateway.writes == [{"X0": 0}, {"X0": 1}, {"X0": 0}]
    else:
        assert not result["passed"] and result["code"] == "timing_overrun" and result["failed_step"] == 1
        assert result["steps"][1]["at_ms"] == 300 and result["steps"][1]["planned_at_ms"] == 100
        assert result["steps"][1]["timing_overrun_ms"] == 200 and gateway.writes == [{"X0": 0}]


def test_plan_assertion_records_actual_value_and_replays_timeline(local, tmp_path):
    gateway, ref, call, adapter, _ = local
    (tmp_path / "simulator.html").write_text("<html></html>")
    result = call("run_simulator_scenario", target_ref=ref, suite={"tests": [
        dict(name="pulse", initial={"X0": 0}, steps=[{"set": {"X0": 1}}, {"at_ms": 10, "expect": {"Y0": 0}},
                                                    {"at_ms": 20, "set": {"X0": 0}}])]})
    assert result["failed_step"] == 1 and result["code"] == "assertion_mismatch"
    assert result["results"][0]["assertions"][0]["actual"] == 1
    assert result["url"].startswith("http://127.0.0.1:") and gateway.writes[-1] == {"X0": 0}
    assert call("get_simulator_trace", view_ref=result["view_ref"])["status"] == "failed"


def test_cancelled_test_cannot_issue_later_steps(local):
    import anyio
    from mcp import Client
    from integrations.mcp.server import create_local_server

    gateway, ref, _, adapter, _ = local
    session = adapter.session

    async def exercise():
        waiting, stopped = anyio.Event(), anyio.Event()

        def wait():
            anyio.from_thread.run_sync(waiting.set)
            if session.cam_cancelled.wait(3):
                anyio.from_thread.run_sync(stopped.set)

        gateway.after_wait = wait
        async with Client(create_local_server(session)) as client:
            with anyio.fail_after(6):
                async with anyio.create_task_group() as group:
                    group.start_soon(client.call_tool, "run_simulator_scenario", dict(
                        target_ref=ref, steps=[dict(writes={"M0": 1}, wait_ms=2000), dict(writes={"M0": 0})]))
                    await waiting.wait()
                    group.cancel_scope.cancel()
                await stopped.wait()
                gateway.after_wait = None
                retry = await client.call_tool("run_simulator_scenario", dict(
                    target_ref=ref, steps=[dict(reads=["M0"], expect={"M0": 1})]))
                assert not retry.is_error and retry.structured_content["data"]["passed"]
                assert gateway.writes == [{"M0": 1}]
    anyio.run(exercise)
