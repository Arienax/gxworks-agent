# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Strict PLC Test DSL runner with trace and invariant evaluation."""

from __future__ import annotations

import copy
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from shared.display_names import naturalize_display_text, naturalize_identifier, preferred_display_name
from plc.ir import canonical_sha256
from plc.device_identity import canonical_device
from plc.scenario_evidence import assertion_coverage, assertion_origin, scenario_outcome
from plc.timing import decode_scan_monitor_values, scan_monitor_profile

from .backends import FaultInjectingBackend
from .gateway import is_gateway_environment_error, write_failure_details
from .models import normalize_test_case, normalize_test_suite


TEST_RESULT_SCHEMA_VERSION = 1


def suite_status_and_code(results):
    """Use the same case precedence for managed and already-connected suites."""
    for status in ("unavailable", "error", "failed", "executed"):
        matches = [item for item in results if item["status"] == status]
        if matches:
            return status, next((item["code"] for item in matches if item["code"]), None)
    # Each case needs independent evidence. Keep the all-loopback result
    # distinct from a suite where only some cases verified program behavior.
    if {item["verification_status"] for item in results} == {"self_written_only", "passed"}:
        return "executed", "self_written_only"
    return "passed", None


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _truthy(value: Any) -> bool:
    try:
        return float(value) != 0.0
    except (TypeError, ValueError):
        return bool(value)


def _compare(actual: Any, expectation: Mapping[str, Any]) -> Tuple[bool, str]:
    operator = expectation["operator"]
    expected = expectation["value"]
    tolerance = float(expectation.get("tolerance") or 0.0)
    try:
        numeric_actual = float(actual)
        if operator == "between":
            low, high = map(float, expected)
            passed = low - tolerance <= numeric_actual <= high + tolerance
        else:
            numeric_expected = float(expected)
            if operator == "eq":
                passed = abs(numeric_actual - numeric_expected) <= tolerance
            elif operator == "ne":
                passed = abs(numeric_actual - numeric_expected) > tolerance
            elif operator == "gt":
                passed = numeric_actual > numeric_expected
            elif operator == "ge":
                passed = numeric_actual >= numeric_expected
            elif operator == "lt":
                passed = numeric_actual < numeric_expected
            else:
                passed = numeric_actual <= numeric_expected
    except (TypeError, ValueError):
        if operator == "eq":
            passed = actual == expected
        elif operator == "ne":
            passed = actual != expected
        else:
            passed = False
    return passed, f"actual={actual!r}, {operator} {expected!r}, tolerance={tolerance}"


class InvariantMonitor:
    def __init__(self, invariants: Sequence[Mapping[str, Any]]):
        self.invariants = list(invariants or [])
        self.violations: List[Dict[str, Any]] = []
        self.on_since: Dict[Tuple[int, str], int] = {}
        self.off_since: Dict[Tuple[int, str], int] = {}
        self.last_values: Dict[Tuple[int, str], Any] = {}
        self.sequence_positions: Dict[int, int] = {}
        self.initialized: set = set()

    def addresses(self):
        result = set()
        for item in self.invariants:
            result.update(item.get("devices") or [])
            if item.get("device"):
                result.add(item["device"])
        return sorted(result)

    def _violate(self, index: int, now_ms: int, item: Mapping[str, Any], message: str, values):
        if any(row.get("invariant_index") == index for row in self.violations):
            return
        self.violations.append(
            {
                "invariant_index": index,
                "type": item["type"],
                "name": item.get("name") or "",
                "at_ms": now_ms,
                "message": message,
                "values": copy.deepcopy(dict(values)),
            }
        )

    def sample(self, now_ms: int, values: Mapping[str, Any]) -> None:
        for index, item in enumerate(self.invariants):
            kind = item["type"]
            if kind == "mutual_exclusion":
                active = [address for address in item["devices"] if _truthy(values.get(address, 0))]
                if len(active) > 1:
                    self._violate(index, now_ms, item, "互斥设备同时为 ON：" + ", ".join(active), values)
            elif kind == "state_constraint":
                address = item["device"]
                if values.get(address, 0) not in item["allowed"]:
                    self._violate(
                        index,
                        now_ms,
                        item,
                        f"{address}={values.get(address)!r} 不在允许状态 {item['allowed']}",
                        values,
                    )
            elif kind == "maximum_on_time":
                address = item["device"]
                key = (index, address)
                if _truthy(values.get(address, 0)):
                    self.on_since.setdefault(key, now_ms)
                    elapsed = now_ms - self.on_since[key]
                    if elapsed > item["duration_ms"]:
                        self._violate(
                            index,
                            now_ms,
                            item,
                            f"{address} 连续 ON {elapsed} ms，超过 {item['duration_ms']} ms",
                            values,
                        )
                else:
                    self.on_since.pop(key, None)
            elif kind == "minimum_off_time":
                address = item["device"]
                key = (index, address)
                current = values.get(address, 0)
                if key not in self.initialized:
                    self.initialized.add(key)
                    if not _truthy(current):
                        self.off_since[key] = now_ms
                    self.last_values[key] = current
                    continue
                previous = self.last_values.get(key, 0)
                if not _truthy(current):
                    self.off_since.setdefault(key, now_ms)
                elif not _truthy(previous):
                    elapsed = now_ms - self.off_since.get(key, now_ms)
                    if elapsed < item["duration_ms"]:
                        self._violate(
                            index,
                            now_ms,
                            item,
                            f"{address} 仅 OFF {elapsed} ms，短于 {item['duration_ms']} ms",
                            values,
                        )
                    self.off_since.pop(key, None)
                self.last_values[key] = current
            elif kind == "sequence_constraint":
                devices = item["devices"]
                position = self.sequence_positions.get(index, 0)
                for device_index, address in enumerate(devices):
                    key = (index, address)
                    current = values.get(address, 0)
                    previous = self.last_values.get(key, 0)
                    if position >= len(devices) and not item.get("allow_repeat"):
                        self.last_values[key] = current
                        continue
                    if _truthy(current) and not _truthy(previous):
                        if device_index == position:
                            position += 1
                            if item.get("allow_repeat") and position == len(devices):
                                position = 0
                        elif device_index > position or not item.get("allow_repeat"):
                            self._violate(
                                index,
                                now_ms,
                                item,
                                f"{address} 在顺序位置 {device_index + 1} 提前出现，当前期望 {position + 1}",
                                values,
                            )
                    self.last_values[key] = current
                self.sequence_positions[index] = position

    def public_violations(self):
        return copy.deepcopy(self.violations)


class PLCTestRunner:
    def __init__(
        self,
        backend,
        progress: Optional[Callable[[Mapping[str, Any]], None]] = None,
        reset_devices: Sequence[str] = (),
    ):
        self.backend = backend
        self.progress = progress
        self.reset_devices = sorted(
            {str(address).upper() for address in (reset_devices or [])}
        )

    def _emit_progress(self, event: str, message: str, **payload) -> None:
        if self.progress is None:
            return
        update = {
            "event": str(event),
            "message": str(message),
            **copy.deepcopy(payload),
        }
        try:
            self.progress(update)
        except Exception:
            # Progress rendering is observational and must never change the
            # simulator result or terminate a test worker.
            pass

    @staticmethod
    def _progress_percent(context) -> int:
        total = max(1, int(context.get("total_steps") or 1))
        completed = max(0, int(context.get("completed_steps") or 0))
        return max(0, min(100, round(completed * 100 / total)))

    def run(
        self,
        test_case: Mapping[str, Any],
        *,
        plc_model: str = "FX3U",
        _progress_context=None,
    ) -> Dict[str, Any]:
        case = normalize_test_case(test_case, plc_model=plc_model)
        progress_context = _progress_context or {
            "test_index": 1,
            "test_count": 1,
            "total_steps": max(1, len(case["steps"])),
            "completed_steps": 0,
        }
        test_index = int(progress_context.get("test_index") or 1)
        test_count = int(progress_context.get("test_count") or 1)
        case_display_name = preferred_display_name(
            case,
            kind="测试项目",
            index=test_index,
        )
        trace: List[Dict[str, Any]] = []
        assertions: List[Dict[str, Any]] = []
        previous_writes = getattr(self.backend, "written", None)
        written = {canonical_device(key) for key in previous_writes} if isinstance(previous_writes, Mapping) else set()
        monitor = InvariantMonitor(case["invariants"])
        invariant_addresses = set(monitor.addresses())
        scan_profile = scan_monitor_profile(case["plc_model"])
        scan_enabled = bool(
            scan_profile.get("available")
            and getattr(self.backend, "supports_scan_monitor", False)
        )
        scan_addresses = sorted((scan_profile.get("devices") or {}).values())
        scan_samples: List[Dict[str, Any]] = []
        scan_error = ""
        now_ms = 0
        planned_ms = 0
        started = time.monotonic()
        wall_clock = bool(getattr(self.backend, "uses_wall_clock", False))
        setup_ms = None
        step_timings = []
        write_failure = {}
        cleanup = {}
        code = None
        started_at = _utc_now()
        continuous_sampling = bool(case["invariants"] or case["metadata"].get("visualization")
                                   or getattr(self.progress, "capture_samples", False))
        execution_started = False
        environment_failure = False
        setup_stage = "connect"

        self._emit_progress(
            "test_started",
            f"测试 {test_index}/{test_count}：{case_display_name}",
            percent=self._progress_percent(progress_context),
            test_index=test_index,
            test_count=test_count,
            test_name=case["name"],
            test_display_name=case_display_name,
            step_count=len(case["steps"]),
        )

        def elapsed():
            return round((time.monotonic() - started) * 1000)

        def clock_ms():
            # The stimulus schedule starts when the target is ready. Include
            # all I/O and scheduling time thereafter on a real connection.
            if wall_clock and setup_ms is not None:
                return max(now_ms, elapsed() - setup_ms)
            return now_ms

        def sync():
            nonlocal now_ms
            if setup_ms is None and not faults:
                return
            now_ms = clock_ms()
            while sync_time is not None:
                sync_time(now_ms)
                # Fault I/O can cross another deadline. Drain only due work,
                # never advance a real target a second time for elapsed I/O.
                if not (faults and wall_clock):
                    break
                now_ms = clock_ms()
                if backend.next_boundary_ms() > now_ms:
                    break

        def timing(target_ms=None):
            actual = elapsed()
            target = planned_ms if target_ms is None else target_ms
            schedule_ms = now_ms
            if wall_clock:
                schedule_ms = actual - setup_ms if setup_ms is not None else 0
            return dict(at_ms=now_ms, planned_at_ms=target, elapsed_ms=actual,
                        timing_drift_ms=schedule_ms - target)

        def record(event, **payload):
            row = {**timing(), "event": event, **copy.deepcopy(payload)}
            trace.append(row)
            self._emit_progress("trace", "", test_name=case["name"], trace=row)

        faults = case["fault_injections"]
        backend = FaultInjectingBackend(self.backend, faults, record=record, clock_ms=clock_ms) if faults else self.backend
        sync_time = getattr(backend, "sync_time", None)

        def observe(addresses, *, include_scan=False):
            """Check every functional read, including each individual wait poll."""
            nonlocal scan_enabled, scan_error
            addresses = sorted(set(addresses) | invariant_addresses)
            requested = sorted(set(addresses) | set(scan_addresses)) if include_scan else addresses
            sync()
            try:
                sampled_values = backend.read_many(requested) if requested else {}
            except Exception as exc:
                if not include_scan:
                    raise
                # Some FX3-compatible targets/Simulator2 editions may reject
                # one or more diagnostic registers. Retry only the functional
                # trace addresses so a diagnostic capability gap does not
                # become a false program regression failure.
                scan_error = str(exc)[:1000]
                scan_enabled = False
                sync()
                sampled_values = backend.read_many(addresses) if addresses else {}
            sync()
            values = {address: sampled_values.get(address) for address in addresses}
            monitor.sample(now_ms, values)
            return values, sampled_values

        def sample(reason="sample"):
            nonlocal scan_enabled, scan_error
            read_start = elapsed()
            values, sampled_values = observe(case["trace_devices"], include_scan=scan_enabled)
            payload: Dict[str, Any] = {"values": values, "read_ms": elapsed() - read_start}
            if scan_enabled:
                try:
                    raw_scan = {
                        address: sampled_values.get(address)
                        for address in scan_addresses
                    }
                    decoded_scan = decode_scan_monitor_values(
                        raw_scan, case["plc_model"]
                    )
                    sample_row = {
                        **timing(),
                        "raw": {
                            address: raw_scan.get(address)
                            for address in scan_addresses
                        },
                        **decoded_scan,
                    }
                    scan_samples.append(sample_row)
                    payload["scan_monitor"] = copy.deepcopy(sample_row)
                except Exception as exc:
                    # Scan monitoring is diagnostic-only.  A CPU/edition that
                    # cannot expose D8010-D8012 must not turn a valid control
                    # regression into a logic failure.
                    scan_error = str(exc)[:1000]
                    scan_enabled = False
                    payload["scan_monitor_error"] = scan_error
            elif scan_error:
                payload["scan_monitor_error"] = scan_error
            record(reason, **payload)

        def advance_to(target_ms, *, defer_final_sample=False):
            nonlocal now_ms, planned_ms
            sampled = False
            sync()
            while now_ms < target_ms:
                planned_ms = min(now_ms + case["sample_ms"], target_ms) if continuous_sampling else target_ms
                # Resume at each fault boundary with the actual clock, even
                # when the simulator oversleeps or a gateway call was slow.
                while now_ms < planned_ms:
                    boundary = backend.next_boundary_ms(planned_ms) if faults else planned_ms
                    self.backend.advance_ms(boundary - now_ms)
                    now_ms = boundary
                    sync()
                if continuous_sampling and (not defer_final_sample or now_ms < target_ms):
                    sample()
                    sampled = True
                    sync()
            planned_ms = target_ms
            return sampled

        def preserve_fault_dwell(target_ms, *, defer_final_sample=False):
            nonlocal planned_ms, code
            sync()
            ready = max((row["activated_at_ms"] + (target_ms - row["planned_at_ms"])
                         for row in backend.fault_executions()
                         if row["activated"] and row["planned_at_ms"] < target_ms
                         and row["timing_drift_ms"] > 0), default=target_ms)
            if ready > case["timeout_ms"]:
                code = "test_timeout"
                raise TimeoutError(f"Late fault requires a scan window until {ready} ms, beyond test timeout")
            if now_ms < ready:
                advance_to(ready, defer_final_sample=defer_final_sample)
                planned_ms = target_ms

        def read_expectations(expectations):
            from .signals import decode_signal, signal_addresses
            addresses = {a for item in expectations for a in
                         (signal_addresses(item["address"], item["data_type"], case["plc_model"])
                          if "data_type" in item else [item["address"]])}
            raw, _ = observe(addresses)
            return [decode_signal([raw.get(a) for a in signal_addresses(item["address"], item["data_type"], case["plc_model"])], item["data_type"])
                    if "data_type" in item else raw.get(item["address"]) for item in expectations], raw

        def origin(expectation):
            from .signals import signal_addresses
            key = expectation["address"]
            keys = (signal_addresses(key, expectation["data_type"], case["plc_model"])
                    if "data_type" in expectation else [key])
            return assertion_origin(written, keys)

        try:
            connection = self.backend.connect()
            record(
                "connected",
                backend_kind=str(getattr(backend, "backend_kind", type(backend).__name__)),
                details=connection if isinstance(connection, Mapping) else {},
            )
            self._emit_progress(
                "test_connected",
                f"测试 {test_index}/{test_count} 已连接 GX Simulator2",
                percent=self._progress_percent(progress_context),
                test_index=test_index,
                test_count=test_count,
                test_name=case["name"],
                test_display_name=case_display_name,
            )
            if bool(getattr(backend, "supports_cpu_reset", False)):
                setup_stage = "cpu_reset"
                reset_details = self.backend.reset_cpu(
                    self.reset_devices,
                    initial_values=case["initial"],
                )
                record(
                    "cpu_reset",
                    details=(
                        reset_details
                        if isinstance(reset_details, Mapping)
                        else {}
                    ),
                )
                self._emit_progress(
                    "cpu_reset",
                    f"测试 {test_index}/{test_count} 已复位 CPU 并重新进入 RUN",
                    percent=self._progress_percent(progress_context),
                    test_index=test_index,
                    test_count=test_count,
                    test_name=case["name"],
                    test_display_name=case_display_name,
                )
            # Initialize the underlying target before the first observation's
            # sync activates time-zero faults. Setup writes are not stimuli.
            if faults:
                backend.capture_original_values()
            if case["initial"]:
                setup_stage = "initial_write"
                write_start = elapsed()
                self.backend.write_many(case["initial"])
                written.update(map(canonical_device, case["initial"]))
                record("initial_write", values=case["initial"], write_ms=elapsed() - write_start)
                self._emit_progress(
                    "initial_write",
                    "初始化输入："
                    + "，".join(
                        f"{address}={value}"
                        for address, value in sorted(case["initial"].items())
                    ),
                    percent=self._progress_percent(progress_context),
                    test_index=test_index,
                    test_count=test_count,
                    test_name=case["name"],
                    test_display_name=case_display_name,
                    values=case["initial"],
                )
            setup_stage = "initial_sample"
            sample("initial_sample")
            setup_ms = elapsed()
            execution_started = True
            setup_stage = "steps"
            wait_completed_ms = 0

            for step_index, step in enumerate(case["steps"], start=1):
                assertion_start = len(assertions)
                step_display_name = naturalize_identifier(
                    step["id"],
                    kind="步骤",
                    index=step_index,
                )
                sync()
                target = step["at_ms"] if "at_ms" in step else now_ms + step["after_ms"]
                if target > case["timeout_ms"]:
                    code = "test_timeout"
                    raise TimeoutError("test exceeded overall timeout")
                # An explicit wait can invalidate later absolute stimuli. Ordinary
                # I/O and scheduler latency are measured, even for short slots.
                expired = "at_ms" in step and wait_completed_ms > target
                # A relative target already includes any earlier clock drift.
                absolute_fault_step = bool(faults) and "at_ms" in step
                sample_requested = step.get("sample", False)
                sampled = advance_to(target, defer_final_sample=absolute_fault_step and sample_requested)
                if sample_requested and (absolute_fault_step or not sampled):
                    if absolute_fault_step:
                        preserve_fault_dwell(target, defer_final_sample=True)
                    sample()
                step_time = dict(step_id=step["id"], **timing(), started_at_ms=now_ms,
                                 timing_overrun_ms=max(0, now_ms - target), passed=False)
                step_timings.append(step_time)
                self._emit_progress(
                    "step_started",
                    f"步骤 {step_index}/{len(case['steps'])}：{step_display_name}",
                    percent=self._progress_percent(progress_context),
                    test_index=test_index,
                    test_count=test_count,
                    test_name=case["name"],
                    test_display_name=case_display_name,
                    step_index=step_index,
                    step_count=len(case["steps"]),
                    step_display_name=step_display_name,
                    **step_time,
                )
                # A visualization can sample right at timeout_ms. Let its
                # final read finish, but never start a new stimulus past it.
                sync()
                if expired or (step["set"] and now_ms > case["timeout_ms"]):
                    code = "timing_overrun" if expired else "test_timeout"
                    step_time.update(completed_at_ms=now_ms, code=code, skipped=True)
                    message = (f"{step['id']} scheduled at {target} ms was overtaken by wait_for "
                               f"at {wait_completed_ms} ms" if expired else "test exceeded overall timeout")
                    record(code, **step_time)
                    self._emit_progress("step_completed", message, test_name=case["name"],
                                        step_index=step_index, **step_time)
                    raise TimeoutError(message)
                if step["set"]:
                    setup_stage = "stimulus_write"
                    write_start = elapsed()
                    backend.write_many(step["set"])
                    written.update(map(canonical_device, step["set"]))
                    setup_stage = "steps"
                    sync()
                    step_time.update(writes=step["set"], write_ms=elapsed() - write_start,
                                     write_completed_at_ms=now_ms)
                    record("write", step_id=step["id"], values=step["set"], write_ms=step_time["write_ms"])
                    self._emit_progress(
                        "device_write",
                        "写入："
                        + "，".join(
                            f"{address}={value}"
                            for address, value in sorted(step["set"].items())
                        ),
                        percent=self._progress_percent(progress_context),
                        test_index=test_index,
                        test_count=test_count,
                        test_name=case["name"],
                        test_display_name=case_display_name,
                        step_index=step_index,
                        step_count=len(case["steps"]),
                        step_id=step["id"],
                        step_display_name=step_display_name,
                        **timing(),
                        values=step["set"],
                    )
                    sample("post_write_sample")
                if absolute_fault_step and not sample_requested and (step["expect"] or step["wait_for"]):
                    preserve_fault_dwell(target)
                if step["expect"]:
                    read_start = elapsed()
                    typed_values, values = read_expectations(step["expect"])
                    observed = timing()
                    observed["read_ms"] = elapsed() - read_start
                    for expectation, actual in zip(step["expect"], typed_values):
                        passed, detail = _compare(actual, expectation)
                        source = origin(expectation)
                        assertions.append(
                            {
                                "step_id": step["id"],
                                **observed,
                                **source,
                                "address": expectation["address"],
                                "passed": passed,
                                "detail": detail,
                                "actual": actual,
                                "expected": expectation["value"],
                                "data_type": expectation.get("data_type"),
                            }
                        )
                        expected = expectation["value"]
                        self._emit_progress(
                            "assertion",
                            (
                                f"{expectation['address']}：实际 {actual}，"
                                f"期望 {expectation['operator']} {expected} — "
                                f"{'通过' if passed else '失败'}"
                            ),
                            percent=self._progress_percent(progress_context),
                            test_index=test_index,
                            test_count=test_count,
                            test_name=case["name"],
                            test_display_name=case_display_name,
                            step_index=step_index,
                            step_count=len(case["steps"]),
                            step_id=step["id"],
                            step_display_name=step_display_name,
                            **observed,
                            **source,
                            address=expectation["address"],
                            actual=actual,
                            operator=expectation["operator"],
                            expected=expected,
                            data_type=expectation.get("data_type"),
                            passed=passed,
                            wait_for=False,
                        )
                    record("expect", step_id=step["id"], values=values, **observed)
                if step["wait_for"]:
                    sync()
                    deadline = min(case["timeout_ms"], now_ms + step["timeout_ms"])
                    if now_ms > deadline:
                        code = "test_timeout"
                        raise TimeoutError("test exceeded overall timeout before wait_for")
                    pending = list(step["wait_for"])
                    last_values = {}
                    read_ms = 0
                    while now_ms <= deadline:
                        read_start = elapsed()
                        typed_values, last_values = read_expectations(pending)
                        observed = timing()
                        read_ms += elapsed() - read_start
                        checks = [
                            _compare(actual, item)[0]
                            for item, actual in zip(pending, typed_values)
                        ]
                        if all(checks):
                            break
                        if now_ms >= deadline:
                            break
                        advance_to(min(deadline, now_ms + step["poll_ms"]))
                    for expectation, actual in zip(pending, typed_values):
                        passed, detail = _compare(actual, expectation)
                        source = origin(expectation)
                        if observed["at_ms"] > deadline:
                            passed, detail = False, f"read completed after {deadline} ms deadline; {detail}"
                        assertions.append(
                            {
                                "step_id": step["id"],
                                **observed,
                                **source,
                                "read_ms": read_ms,
                                "address": expectation["address"],
                                "passed": passed,
                                "detail": detail,
                                "wait_for": True,
                                "deadline_ms": deadline,
                                "actual": actual,
                                "expected": expectation["value"],
                                "data_type": expectation.get("data_type"),
                            }
                        )
                        self._emit_progress(
                            "assertion",
                            (
                                f"等待 {expectation['address']}：实际 {actual}，"
                                f"期望 {expectation['operator']} {expectation['value']} — "
                                f"{'通过' if passed else '超时/失败'}"
                            ),
                            percent=self._progress_percent(progress_context),
                            test_index=test_index,
                            test_count=test_count,
                            test_name=case["name"],
                            test_display_name=case_display_name,
                            step_index=step_index,
                            step_count=len(case["steps"]),
                            step_id=step["id"],
                            step_display_name=step_display_name,
                            **observed,
                            **source,
                            read_ms=read_ms,
                            address=expectation["address"],
                            actual=actual,
                            operator=expectation["operator"],
                            expected=expectation["value"],
                            data_type=expectation.get("data_type"),
                            passed=passed,
                            wait_for=True,
                        )
                    wait_completed_ms = observed["at_ms"]
                    record("wait_for", step_id=step["id"], values=last_values, read_ms=read_ms, **observed)

                progress_context["completed_steps"] = int(
                    progress_context.get("completed_steps") or 0
                ) + 1
                step_assertions = assertions[assertion_start:]
                step_passed = all(item.get("passed") for item in step_assertions)
                sync()
                finished = timing(target)
                step_time.update(completed_at_ms=now_ms, passed=step_passed,
                                 actual_elapsed_ms=finished["elapsed_ms"] - step_time["elapsed_ms"])
                self._emit_progress(
                    "step_completed",
                    (
                        f"步骤 {step_index}/{len(case['steps'])} 完成"
                        + ("" if step_passed else "，存在失败断言")
                    ),
                    percent=self._progress_percent(progress_context),
                    test_index=test_index,
                    test_count=test_count,
                    test_name=case["name"],
                    test_display_name=case_display_name,
                    step_index=step_index,
                    step_count=len(case["steps"]),
                    step_display_name=step_display_name,
                    **{**step_time, **finished},
                )

            sample("final_sample")
            if faults:
                unapplied = [f'{row["type"]}({row["device"]})' for row in backend.fault_executions()
                             if not row["effective"]]
                if unapplied:
                    code = "fault_not_applied"
                    raise RuntimeError("Declared faults were not applied: " + ", ".join(unapplied))
            violations = monitor.public_violations()
            failed_assertions = [item for item in assertions if not item["passed"]]
            status = "passed" if not failed_assertions and not violations else "failed"
            error = ""
            setup_stage = "complete"
        except Exception as exc:
            violations = monitor.public_violations()
            environment_failure = is_gateway_environment_error(exc) or (
                "unavailable" in str(exc).lower()
            )
            status = "unavailable" if environment_failure else "error"
            error = str(exc)
            # Synchronization can itself have failed during a write. Never
            # retry a fault or queued write while handling that exception.
            now_ms = clock_ms()
            code = getattr(exc, "code", "") or code
            if faults and backend.restore_failed:
                setup_stage = "fault_restore"
                code = code or "fault_restore_failed"
                error = error or code
            values = backend.failed_write_targets if faults else None
            if values is None and setup_stage in {"initial_write", "stimulus_write"}:
                values = case["initial"] if setup_stage == "initial_write" else step["set"]
            write_failure = write_failure_details(values or {}, exc)
            if setup_stage in {"initial_write", "stimulus_write"}:
                written.update(map(canonical_device, write_failure.get("writes", {})))
                if setup_stage == "stimulus_write":
                    step_time.update(**timing(), completed_at_ms=now_ms, write_ms=elapsed() - write_start,
                                     code=code, **write_failure)
            record(
                "runner_error",
                error=error,
                code=code,
                setup_stage=setup_stage,
                environment_failure=environment_failure,
                **write_failure,
            )
            self._emit_progress(
                "test_error",
                f"测试 {test_index}/{test_count} 出错：{naturalize_display_text(error)}",
                percent=self._progress_percent(progress_context),
                test_index=test_index,
                test_count=test_count,
                test_name=case["name"],
                test_display_name=case_display_name,
                error=error,
            )
        finally:
            try:
                backend.disconnect()
            except Exception as exc:
                now_ms = clock_ms()
                restoring = faults and backend.restore_failed
                cleanup_stage = "fault_restore" if restoring else "disconnect"
                cleanup_code = getattr(exc, "code", "") or cleanup_stage + "_failed"
                cleanup_error = str(exc) or cleanup_code
                details = write_failure_details(backend.restore_targets, exc) if restoring else {}
                cleanup = dict(cleanup_stage=cleanup_stage, cleanup_error=cleanup_error, cleanup_code=cleanup_code)
                record("disconnect_error", error=cleanup_error, code=cleanup_code, cleanup_stage=cleanup_stage, **details)
                if status not in {"error", "unavailable"}:
                    environment_failure = is_gateway_environment_error(exc)
                    status = "unavailable" if environment_failure else "error"
                    setup_stage, code, error = "cleanup", cleanup_code, cleanup_error
                    write_failure.update(details)
                elif details:
                    cleanup["cleanup_write_failure"] = details
                    if details.get("outcome_unknown") and not write_failure.get("outcome_unknown"):
                        write_failure.update(details)

        latest_current = next(
            (
                item.get("current_ms")
                for item in reversed(scan_samples)
                if item.get("current_ms") is not None
            ),
            None,
        )
        minimum_values = [
            item["minimum_ms"]
            for item in scan_samples
            if item.get("minimum_ms") is not None
        ]
        maximum_values = [
            item["maximum_ms"]
            for item in scan_samples
            if item.get("maximum_ms") is not None
        ]
        observed_minimum = min(minimum_values) if minimum_values else None
        observed_maximum = max(maximum_values) if maximum_values else None
        warning_ms = scan_profile.get("warning_ms")
        warning_exceeded = bool(
            observed_maximum is not None
            and warning_ms is not None
            and observed_maximum > float(warning_ms)
        )

        checks = []
        if execution_started:
            for index, rule in enumerate(case["invariants"]):
                addresses = rule.get("devices") or [rule["device"]]
                # A rule can relate a stimulus to an independently observed output.
                devices = sorted({canonical_device(address) for address in addresses})
                direct = [device for device in devices if device in written]
                checks.append(dict(invariant_index=index, test=case["name"], devices=devices,
                                   written_devices=direct, self_written=direct == devices))
        coverage = assertion_coverage(written, assertions, checks)
        outcome = scenario_outcome(status, code, coverage)
        status = outcome["status"]
        result = {
            "schema_version": TEST_RESULT_SCHEMA_VERSION,
            **write_failure,
            **cleanup,
            "test_sha256": canonical_sha256(case),
            "name": case["name"],
            "description": case.get("description") or "",
            "display_name": case_display_name,
            "plc_model": case["plc_model"],
            **outcome,
            "coverage": coverage,
            "backend_kind": str(getattr(backend, "backend_kind", type(backend).__name__)),
            "started_at": started_at,
            "duration_ms": now_ms,
            "clock_kind": "monotonic" if wall_clock else "logical",
            "setup_elapsed_ms": setup_ms,
            **timing(),
            "steps": step_timings,
            "error": error,
            "execution_started": execution_started,
            "environment_failure": environment_failure,
            "setup_stage": setup_stage,
            "assertions": assertions,
            "invariant_violations": violations,
            "trace": trace,
            "fault_injections": copy.deepcopy(faults),
            "fault_executions": backend.fault_executions() if faults else [],
            "scan_monitor": {
                "supported": bool(scan_profile.get("available")),
                "backend_capable": bool(
                    getattr(backend, "supports_scan_monitor", False)
                ),
                "sampled": bool(scan_samples),
                "sample_count": len(scan_samples),
                "devices": copy.deepcopy(scan_profile.get("devices") or {}),
                "unit_ms": scan_profile.get("unit_ms"),
                "warning_ms": warning_ms,
                "warning_exceeded": warning_exceeded,
                "latest_current_ms": latest_current,
                "observed_minimum_ms": observed_minimum,
                "observed_maximum_ms": observed_maximum,
                "error": scan_error,
            },
        }
        self._emit_progress(
            "test_completed",
            (
                f"测试 {test_index}/{test_count} {case_display_name}："
                + {
                    "passed": "通过" if outcome["verified"] else "仅核对了测试自身的写入",
                    "executed": "已执行，未验证行为",
                    "failed": "失败",
                    "unavailable": "环境不可用",
                    "error": "执行出错",
                }.get(status, status)
            ),
            percent=self._progress_percent(progress_context),
            test_index=test_index,
            test_count=test_count,
            test_name=case["name"],
            test_display_name=case_display_name,
            status=status,
            passed=status == "passed",
            verification_status=outcome["verification_status"],
            verified=outcome["verified"],
            assertion_count=len(assertions),
            failed_assertion_count=len(
                [item for item in assertions if not item.get("passed")]
            ),
        )
        return result

    def run_suite(self, suite: Mapping[str, Any], *, plc_model: str = "FX3U") -> Dict[str, Any]:
        normalized = normalize_test_suite(suite, plc_model=plc_model)
        suite_display_name = preferred_display_name(
            normalized,
            kind="测试方案",
            descriptive_keys=("display_name", "description", "title", "label"),
        )
        progress_context = {
            "test_index": 0,
            "test_count": len(normalized["tests"]),
            "total_steps": sum(
                max(1, len(item.get("steps") or []))
                for item in normalized["tests"]
            ),
            "completed_steps": 0,
        }
        self._emit_progress(
            "suite_started",
            f"开始执行 {len(normalized['tests'])} 项仿真测试",
            percent=0,
            test_count=len(normalized["tests"]),
            suite_name=normalized["name"],
            suite_display_name=suite_display_name,
        )
        results = []
        for test_index, item in enumerate(normalized["tests"], start=1):
            progress_context["test_index"] = test_index
            results.append(
                self.run(
                    item,
                    plc_model=normalized["plc_model"],
                    _progress_context=progress_context,
                )
            )
            last = results[-1]
            if (last.get("environment_failure") or last["status"] == "unavailable"
                    or last.get("cleanup_error") or last.get("setup_stage") in {"cleanup", "fault_restore"}
                    or last.get("outcome_unknown")):
                break
        counts = {"passed": 0, "failed": 0, "error": 0, "unavailable": 0}
        for result in results:
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        status, code = suite_status_and_code(results)
        attempted_count = len(results)
        executed_count = sum(
            1 for item in results if bool(item.get("execution_started"))
        )
        coverage = assertion_coverage(
            {device for item in results for device in item["coverage"]["written_outputs"]},
            (assertion for item in results for assertion in item["assertions"]),
            (check for item in results for check in item["coverage"].get("invariant_checks", ())),
        )
        result = {
            "schema_version": TEST_RESULT_SCHEMA_VERSION,
            "suite_sha256": canonical_sha256(normalized),
            **scenario_outcome(status, code, coverage),
            "coverage": coverage,
            "name": normalized["name"],
            "display_name": suite_display_name,
            "plc_model": normalized["plc_model"],
            "counts": counts,
            "test_count": len(normalized["tests"]),
            "attempted_count": attempted_count,
            "executed_count": executed_count,
            "not_executed_count": len(normalized["tests"]) - executed_count,
            "backend_kinds": sorted(
                {str(item.get("backend_kind") or "") for item in results}
            ),
            "results": results,
        }
        if results and results[-1].get("outcome_unknown"):
            result.update({key: results[-1][key] for key in
                           ("write_outcome", "outcome_unknown", "requested_devices", "retry_safe")})
        self._emit_progress(
            "suite_completed",
            f"仿真测试执行结束：行为验证通过 {sum(row['verified'] for row in results)}，"
            f"未验证 {sum(row['verification_status'] in ('unverified', 'self_written_only') for row in results)}，"
            f"失败 {counts.get('failed', 0)}，错误 {counts.get('error', 0)}",
            percent=100,
            test_count=len(normalized["tests"]),
            attempted_count=attempted_count,
            executed_count=executed_count,
            status=status,
            verification_status=result["verification_status"],
            verified=result["verified"],
            counts=counts,
            suite_name=normalized["name"],
            suite_display_name=suite_display_name,
        )
        return result


__all__ = ["InvariantMonitor", "PLCTestRunner", "TEST_RESULT_SCHEMA_VERSION"]
