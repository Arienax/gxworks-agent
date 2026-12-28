# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Interactive GX Simulator2 tests on an existing connection, without CPU lifecycle operations."""
from __future__ import annotations

from collections.abc import Mapping
import time

from plc.device_policy import (
    native_simulator_profile, native_simulator_read_plan, native_simulator_write_plan,
    native_write_plan, simulator_address, simulator_cpu_is_running, simulator_values,
)
from plc.validation import parse_device_address
from plc.scenario_evidence import assertion_coverage, scenario_outcome, step_assertions

from .gateway import GatewayError, GatewayOperationError, write_failure_details
from .models import MAX_TRACE_DEVICES, normalize_test_suite
from .runner import PLCTestRunner, suite_status_and_code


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
        self.uses_wall_clock = getattr(gateway, "uses_wall_clock", False)
        self.cancelled = cancelled
        self.monitor = native_simulator_profile(model)["device"]
        self.observed = set()
        self.written = {}
        self.error_code = None
        self.write_failure = {}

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
        self.write_failure = {}
        writes = {item["key"]: item["value"] for item in plan}
        try:
            self.gateway.write_bound(plan, self.binding, self.model)
        except GatewayError as error:
            self.error_code = getattr(error, "code", "") or "SIMULATOR_WRITE_FAILED"
            self.write_failure = write_failure_details(writes, error)
            for key, value in self.write_failure.get("writes", {}).items():
                self.written.setdefault(key, set()).add(value)
            raise
        for key, value in writes.items():
            self.written.setdefault(key, set()).add(value)
        return writes

    def write_many(self, values):
        # Web/typed suites retain their existing X/M/D stimulus semantics.
        self.read_many([])
        self._write(native_write_plan(values, self.model, simulator=True))

    def write_devices(self, values):
        plan = native_simulator_write_plan(values, self.model)
        writes = self._write(plan)
        try:
            actual = self._read(list(writes))
        except GatewayError as error:
            self.write_failure = dict(completed_count=len(writes), written_devices=list(writes), writes=writes,
                                      failed_device=None, remaining_devices=[], partial_write=False, readback_failed=True)
            raise GatewayOperationError(f"Write acknowledged, readback failed: {error}",
                                        code="SIMULATOR_READBACK_FAILED", details=self.write_failure) from error
        return dict(written=len(plan), writes=writes, values=actual)

    def coverage(self, assertions, invariants=()):
        # No GXW source has been matched to the open simulation.
        return dict(written=sorted(self.written), observed=sorted(self.observed),
                    **assertion_coverage(self.written, assertions, invariants),
                    inputs_both_states=sorted(k for k, v in self.written.items() if k.startswith("X") and v == {0, 1}))

    def run_steps(self, steps):
        plan = _steps(steps, self.model)
        rows, failed, code, message = [], None, None, ""
        started, planned = time.monotonic(), 0

        def elapsed():
            return round((time.monotonic() - started) * 1000)

        for step in plan:
            start = elapsed()
            planned += step["wait_ms"]
            row = dict(index=step["index"], label=step["label"], writes={}, values={}, mismatches={}, passed=False,
                       assertions=[], started_at_ms=start, requested_wait_ms=step["wait_ms"], planned_at_ms=planned,
                       write_ms=0, read_ms=0)
            rows.append(row)
            try:
                if step["writes"]:
                    try:
                        self.read_many([])
                        row["writes"] = self._write(step["writes"])
                    finally:
                        row["write_ms"] = elapsed() - start
                    row["write_completed_at_ms"] = elapsed()
                self.advance_ms(step["wait_ms"])
                read_start = elapsed()
                try:
                    values = simulator_values(self.read_many(step["reads"]), self.model)
                finally:
                    row["read_ms"] = elapsed() - read_start
            except (GatewayError, ValueError) as error:
                failed, code, message = step["index"], self.error_code or "SIMULATOR_READ_FAILED", str(error)
                row.update(code=code, **self.write_failure)
                break
            finally:
                end = elapsed()
                row.update(at_ms=end, completed_at_ms=end, elapsed_ms=end, actual_elapsed_ms=end - start,
                           timing_drift_ms=end - planned)
            row["assertions"] = step_assertions(self.written, step["expect"], values)
            mismatches = {key: dict(expected=value, actual=values[key])
                          for key, value in step["expect"].items() if values[key] != value}
            row.update(values=values, mismatches=mismatches, passed=not mismatches)
            if mismatches and failed is None:
                failed, code = step["index"], "assertion_mismatch"
        status = "error" if message else "failed" if code else "passed"
        coverage = self.coverage(item for row in rows for item in row["assertions"])
        return dict(**scenario_outcome(status, code, coverage), error=message,
                    failed_step=failed, steps=rows, results=[], coverage=coverage, **self.write_failure)

    def run_suite(self, suite, view):
        """Run a normalized test plan, streaming complete samples only to the timeline."""
        rows, results = [], []

        runner = PLCTestRunner(self, progress=view.progress)
        for case in suite["tests"]:
            result = runner.run(case, plc_model=self.model)
            for step in result["steps"]:
                rows.append(dict(index=len(rows), test=result["name"], **step))
            results.append({key: result[key] for key in ("name", "status", "passed", "error", "duration_ms",
                                                        "code", "verification_status", "verified", "coverage",
                                                        "clock_kind", "elapsed_ms", "setup_elapsed_ms",
                                                        "planned_at_ms", "timing_drift_ms",
                                                        "fault_injections", "fault_executions",
                                                        "assertions", "invariant_violations", "execution_started")})
            if result["status"] in ("error", "unavailable"):
                # Restoring fault inputs can replace the gateway's most recent
                # write receipt. Keep the failed operation's original evidence.
                failure = {key: result[key] for key in (
                    "write_outcome", "outcome_unknown", "requested_devices", "retry_safe", "partial_write",
                    "written_devices", "writes", "completed_count", "failed_device", "remaining_devices",
                    "mx_return_code") if key in result}
                if failure:
                    self.write_failure = failure
                results[-1].update(self.write_failure)
                results[-1].update({key: result[key] for key in (
                    "setup_stage", "environment_failure", "cleanup_stage", "cleanup_error", "cleanup_code",
                    "cleanup_write_failure") if key in result})
                break
        failed = next((row["index"] for row in rows if not row["passed"]), None)
        last = results[-1]
        status, code = suite_status_and_code(results)
        if status in ("error", "unavailable"):
            code = code or self.error_code or "SIMULATOR_TEST_ERROR"
        elif status == "failed":
            code = "invariant_violation" if any(r["invariant_violations"] for r in results) else "assertion_mismatch"
        coverage = self.coverage(
            (item for result in results for item in result["assertions"]),
            (check for result in results for check in result["coverage"].get("invariant_checks", ())),
        )
        outcome = scenario_outcome(status, code, coverage)
        view.finish(outcome["status"], last["error"])
        return dict(**outcome, error=last["error"],
                    failed_step=failed, steps=rows, results=results, coverage=coverage,
                    view_ref=view.ref, url=view.url, **self.write_failure)
