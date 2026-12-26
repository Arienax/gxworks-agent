# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Interactive GX Simulator2 tests on an existing connection, without CPU lifecycle operations."""
from __future__ import annotations

from collections.abc import Mapping

from plc.device_policy import (
    native_simulator_profile, native_simulator_read_plan, native_simulator_write_plan,
    native_write_plan, simulator_address, simulator_cpu_is_running, simulator_values,
)
from plc.validation import parse_device_address

from .gateway import GatewayError, GatewayOperationError
from .models import MAX_TRACE_DEVICES, normalize_test_suite
from .runner import PLCTestRunner


def _steps(steps, model):
    """Resolve every address and value before the first write."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise ValueError("Provide 1 to 32 Simulator2 steps")
    plan, total = [], 0
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping) or set(step) - {"label", "wait_ms", "writes", "reads", "expect"}:
            raise ValueError(f"Invalid Simulator2 step {index}")
        wait = step.get("wait_ms", 150)
        if type(wait) is not int or not 0 <= wait <= 15000 or total + wait > 45000:
            raise ValueError(f"Step {index}: wait_ms must be 0..15000, at most 45000 in total")
        total += wait
        raw = step.get("reads", [])
        if not isinstance(raw, list) or len(raw) > 64:
            raise ValueError(f"Step {index}: reads must contain at most 64 addresses")
        reads = [simulator_address(address, model)[0] for address in raw]
        if len(set(reads)) != len(reads):
            raise ValueError(f"Step {index}: duplicate read address")
        writes = native_simulator_write_plan(step["writes"], model) if step.get("writes") else []
        expect = simulator_values(step.get("expect", {}), model)
        if expect.keys() - set(reads):
            raise ValueError(f"Step {index}: every expected address must be in reads")
        if not writes and not reads and "wait_ms" not in step:
            raise ValueError(f"Step {index}: provide writes, reads or a wait")
        plan.append(dict(index=index, label=step.get("label"), wait_ms=wait,
                         writes=writes, reads=reads, expect=expect))
    return plan


def connected_suite(suite, model):
    normalized = normalize_test_suite(suite, plc_model=model)
    if native_simulator_profile(normalized["plc_model"])["cpu_menu"] != native_simulator_profile(model)["cpu_menu"]:
        raise ValueError("Test plan CPU does not match the connected Simulator2 target")
    for test in normalized["tests"]:
        native_simulator_read_plan(test["trace_devices"], model)
        for values in [test["initial"], *(step["set"] for step in test["steps"])]:
            native_write_plan(values, model, allow_empty=True, simulator=True)
            if len({parse_device_address(key, model) for key in values}) != len(values):
                raise ValueError("Duplicate physical device in test plan")
    return normalized


class ConnectedSimulator:
    """PLCTestRunner backend for a borrowed target. Never reconnect, reset or disconnect it."""

    backend_kind = "gx_simulator2_gateway"
    supports_cpu_reset = False
    supports_scan_monitor = False

    def __init__(self, gateway, binding, model, *, cancelled=None):
        self.gateway, self.binding, self.model = gateway, binding, model
        self.cancelled = cancelled
        self.monitor = native_simulator_profile(model)["device"]
        self.observed = set()
        self.written = {}
        self.error_code = None

    def connect(self):
        self.read_many([])
        return {"route": "GX Simulator2", "plc_model": self.model}

    def disconnect(self):
        pass

    def _check_cancelled(self):
        if self.cancelled and self.cancelled():
            self.error_code = "SIMULATOR_CANCELLED"
            raise GatewayOperationError("Simulator2 test cancelled", code=self.error_code)

    def advance_ms(self, milliseconds):
        while milliseconds > 0:
            self._check_cancelled()
            delta = min(milliseconds, 200)
            self.gateway.advance_ms(delta)
            milliseconds -= delta

    def _read(self, addresses):
        plan = native_simulator_read_plan(addresses, self.model, maximum=MAX_TRACE_DEVICES + 1)
        values = {}
        for start in range(0, len(plan), 64):
            self._check_cancelled()
            values.update(self.gateway.read_bound(plan[start:start + 64], self.binding))
        return values

    def read_many(self, addresses):
        requested = list(addresses)
        if self.monitor not in requested:
            requested.append(self.monitor)
        try:
            # An observation request accepts 64 addresses. A full DSL trace
            # may contain 256, plus the CPU monitor.
            values = self._read(requested)
            if not simulator_cpu_is_running(values[self.monitor], self.model):
                raise GatewayOperationError("Simulator2 CPU is not in RUN", code="SIMULATOR_PLC_STOPPED")
        except GatewayError as error:
            self.error_code = getattr(error, "code", "") or "SIMULATOR_READ_FAILED"
            raise
        self.observed.update(addresses)
        return {key: values[key] for key in addresses}

    def _write(self, plan):
        self._check_cancelled()
        try:
            self.gateway.write_bound(plan, self.binding, self.model)
        except GatewayError as error:
            self.error_code = getattr(error, "code", "") or "SIMULATOR_WRITE_FAILED"
            raise
        for item in plan:
            self.written.setdefault(item["key"], set()).add(item["value"])

    def write_many(self, values):
        # Web/typed suites retain their existing X/M/D stimulus semantics.
        self.read_many([])
        self._write(native_write_plan(values, self.model, simulator=True))

    def write_devices(self, values):
        plan = native_simulator_write_plan(values, self.model)
        writes = {item["key"]: item["value"] for item in plan}
        self._write(plan)
        try:
            actual = self._read(list(writes))
        except GatewayError as error:
            raise GatewayOperationError(f"Write acknowledged, readback failed: {error}",
                                        code="SIMULATOR_READBACK_FAILED") from error
        return dict(written=len(plan), writes=writes, values=actual)

    def coverage(self):
        # No GXW source has been matched to the open simulation.
        return dict(written=sorted(self.written), observed=sorted(self.observed),
                    inputs_both_states=sorted(k for k, v in self.written.items() if k.startswith("X") and v == {0, 1}))

    def run_steps(self, steps):
        plan = _steps(steps, self.model)
        rows, failed, code, message = [], None, None, ""
        for step in plan:
            row = dict(index=step["index"], label=step["label"], writes={}, values={}, mismatches={}, passed=False)
            rows.append(row)
            try:
                if step["writes"]:
                    self.read_many([])
                    self._write(step["writes"])
                    row["writes"] = {item["key"]: item["value"] for item in step["writes"]}
                self.advance_ms(step["wait_ms"])
                values = simulator_values(self.read_many(step["reads"]), self.model)
            except (GatewayError, ValueError) as error:
                failed, code, message = step["index"], self.error_code or "SIMULATOR_READ_FAILED", str(error)
                break
            mismatches = {key: dict(expected=value, actual=values[key])
                          for key, value in step["expect"].items() if values[key] != value}
            row.update(values=values, mismatches=mismatches, passed=not mismatches)
            if mismatches and failed is None:
                failed, code = step["index"], "assertion_mismatch"
        status = "error" if message else "failed" if code else "passed"
        return dict(status=status, passed=status == "passed", code=code, error=message,
                    failed_step=failed, steps=rows, results=[], coverage=self.coverage())

    def run_suite(self, suite, view):
        """Run a normalized test plan, streaming complete samples only to the timeline."""
        rows, results = [], []

        def progress(event):
            view.progress(event)
            if event["event"] == "step_started":
                rows.append(dict(index=len(rows), test=event["test_name"], step_id=event["step_id"],
                                 at_ms=event["at_ms"], passed=False))
            elif event["event"] == "step_completed":
                rows[-1]["passed"] = event["passed"]

        runner = PLCTestRunner(self, progress=progress)
        for case in suite["tests"]:
            result = runner.run(case, plc_model=self.model)
            results.append({key: result[key] for key in ("name", "status", "passed", "error", "duration_ms",
                                                        "assertions", "invariant_violations", "execution_started")})
            if result["status"] in ("error", "unavailable"):
                break
        failed = next((row["index"] for row in rows if not row["passed"]), None)
        last = results[-1]
        status = last["status"]
        code = None
        if status in ("error", "unavailable"):
            code = self.error_code or "SIMULATOR_TEST_ERROR"
        elif any(not result["passed"] for result in results):
            status = "failed"
            code = "invariant_violation" if any(r["invariant_violations"] for r in results) else "assertion_mismatch"
        view.finish(status, last["error"])
        return dict(status=status, passed=status == "passed", code=code, error=last["error"],
                    failed_step=failed, steps=rows, results=results, coverage=self.coverage(),
                    view_ref=view.ref, url=view.url)
