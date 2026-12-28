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
    assert len(gateway.writes) == 1 and result["coverage"]["written"] == []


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
    assert result["passed"] and len(result["results"]) == 2
    assert len(result["coverage"]["observed"]) == 256
    assert gateway.writes == [{"D1": 0}, {"D1": 1}]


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
