# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Simulator backend protocol, explicit test double, and fault wrapper."""

from __future__ import annotations

import heapq
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

from .gateway import write_failure_details


class InMemoryTestBackend:
    """Deterministic executor test double; it does not emulate PLC ladder."""

    backend_kind = "test_memory_not_plc_simulator"
    uses_wall_clock = False
    supports_scan_monitor = False
    supports_cpu_reset = False

    def __init__(
        self,
        initial: Optional[Mapping[str, Any]] = None,
        on_write: Optional[Callable[["InMemoryTestBackend", Dict[str, Any]], None]] = None,
        on_advance: Optional[Callable[["InMemoryTestBackend", int], None]] = None,
    ):
        self.values = {str(key).upper(): value for key, value in (initial or {}).items()}
        self.on_write = on_write
        self.on_advance = on_advance
        self.now_ms = 0
        self.connected = False

    def connect(self):
        self.connected = True
        return {"ok": True, "backend_kind": self.backend_kind}

    def disconnect(self):
        self.connected = False

    def read_many(self, addresses: Sequence[str]) -> Dict[str, Any]:
        if not self.connected:
            raise RuntimeError("test backend is not connected")
        return {str(address).upper(): self.values.get(str(address).upper(), 0) for address in addresses}

    def write_many(self, values: Mapping[str, Any]) -> None:
        if not self.connected:
            raise RuntimeError("test backend is not connected")
        normalized = {str(key).upper(): value for key, value in values.items()}
        self.values.update(normalized)
        if self.on_write:
            self.on_write(self, normalized)

    def advance_ms(self, milliseconds: int) -> None:
        milliseconds = max(0, int(milliseconds))
        self.now_ms += milliseconds
        if self.on_advance:
            self.on_advance(self, milliseconds)


def fault_effective(execution):
    """A read overlay alone never proves a fault reached the simulator."""
    counter = ("intercepted_writes" if execution.get("type") in {"signal_delay", "signal_bounce"}
               else "applied_writes")
    count = execution.get(counter)
    return execution.get("activated") is True and type(count) is int and count > 0


class FaultInjectingBackend:
    """Apply declared sensor faults without changing the wrapped backend API."""

    def __init__(self, backend, faults, *, record=None, clock_ms=None):
        self.backend = backend
        self.faults = list(faults or [])
        self._record = record
        self._clock_ms = clock_ms
        self._devices = sorted({item["device"] for item in self.faults})
        self._original_values = {}
        self._reset_faults()

    def _reset_faults(self):
        self.now_ms = 0
        self._queue = []
        self._counter = 0
        self._drop_restore = {}
        self._displaced = set()
        self.failed_write_targets = None
        self.restore_failed = False
        self.restore_targets = {}
        self.restore_error = ""
        self._executions = [
            dict(fault_index=index, type=fault["type"], device=fault["device"],
                 planned_at_ms=int(fault.get("at_ms", 0)), activated=False,
                 activated_at_ms=None, timing_drift_ms=None, applied_writes=0,
                 intercepted_writes=0, flushed_writes=0, pending_writes=0,
                 restored=False, restored_at_ms=None, error="")
            for index, fault in enumerate(self.faults)
        ]

    def fault_executions(self):
        return [dict(row, effective=fault_effective(row)) for row in self._executions]

    def _completion_ms(self):
        # This timestamps an acknowledgement on the runner's clock. Only
        # sync_time advances the fault schedule.
        return max(self.now_ms, self._clock_ms()) if self._clock_ms else self.now_ms

    def _event(self, event, row, at_ms):
        if self._record is not None:
            self._record(event, at_ms=at_ms, **row, effective=fault_effective(row))

    def _failed(self, row, error):
        row["error"] = str(error)
        self._event("fault_error", row, self._completion_ms())

    def _acknowledge(self, row, restoring):
        if not restoring:
            row["applied_writes"] += 1
            self._displaced.discard(row["device"])
        elif row["activated"] and not row["restored"]:
            row.update(restored=True, restored_at_ms=self._completion_ms())
            self._event("fault_restored", row, row["restored_at_ms"])

    @property
    def uses_wall_clock(self):
        return getattr(self.backend, "uses_wall_clock", False)

    @property
    def backend_kind(self):
        wrapped = str(getattr(self.backend, "backend_kind", type(self.backend).__name__))
        return f"fault_injection_wrapper:{wrapped}"

    @property
    def connected(self):
        return bool(getattr(self.backend, "connected", False))

    @property
    def supports_scan_monitor(self):
        return bool(getattr(self.backend, "supports_scan_monitor", False))

    @property
    def supports_cpu_reset(self):
        return bool(getattr(self.backend, "supports_cpu_reset", False))

    def connect(self):
        result = self.backend.connect()
        # A reset-capable runner establishes the initial state in reset_cpu.
        # Do not inject a zero-time fault into the preceding CPU state.
        if not self.supports_cpu_reset:
            self._start_faults()
        return result

    def capture_original_values(self):
        self._original_values = self.backend.read_many(self._devices) if self._devices else {}

    def _start_faults(self):
        self.capture_original_values()
        self.sync_time(0)

    def reset_cpu(self, devices=(), initial_values=None):
        if not self.supports_cpu_reset:
            raise RuntimeError("wrapped backend does not support CPU reset")
        result = self.backend.reset_cpu(devices, initial_values=initial_values)
        self._reset_faults()
        self._start_faults()
        return result

    def disconnect(self):
        # Preserve the number of writes still pending at the end of the case.
        self._queue.clear()
        restore_error = None
        try:
            if self._original_values:
                self._write(self._original_values, self._executions, restoring=True)
        except Exception as exc:
            restore_error = exc
        finally:
            try:
                result = self.backend.disconnect()
            except Exception as disconnect_error:
                if restore_error is not None:
                    raise restore_error from disconnect_error
                raise
        if restore_error is not None:
            raise restore_error
        return result

    def _schedule(self, row, due_ms, value):
        self._counter += 1
        heapq.heappush(self._queue, (due_ms, self._counter, row["fault_index"], value))
        row["pending_writes"] += 1

    def _write(self, values, affected, *, restoring=False):
        """Keep the actual request order for partial and uncertain gateway writes."""
        if restoring:
            self.restore_failed = False
        try:
            self.backend.write_many(values)
        except Exception as exc:
            self.failed_write_targets = dict(values)
            if restoring:
                self.restore_failed = True
                self.restore_targets = dict(values)
                self.restore_error = str(exc)
            confirmed = write_failure_details(values, exc).get("written_devices", ())
            for row in affected:
                if row["device"] in confirmed:
                    self._acknowledge(row, restoring)
                else:
                    self._failed(row, exc)
            raise
        for row in affected:
            self._acknowledge(row, restoring)

    def _prior_value(self, row):
        device = row["device"]
        try:
            return self.backend.read_many([device])[device]
        except Exception as exc:
            self._failed(row, exc)
            raise

    def _flush(self):
        while self._queue and self._queue[0][0] <= self.now_ms:
            _due, _order, index, value = heapq.heappop(self._queue)
            row = self._executions[index]
            row["pending_writes"] -= 1
            self._write({row["device"]: value}, [row])
            row["flushed_writes"] += 1

    def _drop_deadline(self, row):
        if row["type"] == "drop_signal" and row["activated"]:
            duration = int(self.faults[row["fault_index"]].get("duration_ms", 0))
            if duration > 0:
                return row["activated_at_ms"] + duration
        return None

    def _forced_value(self, row):
        if not row["activated"] or row["restored"]:
            return None
        if row["type"] == "stuck_on":
            return 1
        if row["type"] in {"stuck_off", "drop_signal"}:
            deadline = self._drop_deadline(row)
            if deadline is None or self.now_ms < deadline:
                return 0
        return None

    def _activate_due(self):
        due = (row for row in self._executions if not row["activated"] and row["planned_at_ms"] <= self.now_ms)
        for row in sorted(due, key=lambda item: item["planned_at_ms"]):
            device = row["device"]
            if row["type"] == "drop_signal":
                self._drop_restore[device] = self._prior_value(row)
            if row["type"] in {"stuck_on", "stuck_off", "drop_signal"}:
                self._write({device: int(row["type"] == "stuck_on")}, [row])
            activated = self._completion_ms()
            row.update(activated=True, activated_at_ms=activated, timing_drift_ms=activated - row["planned_at_ms"])
            self._event("fault_activated", row, activated)

    def _restore_expired_drops(self):
        for row in self._executions:
            deadline = self._drop_deadline(row)
            if row["restored"] or deadline is None or self.now_ms < deadline:
                continue
            device = row["device"]
            self._write({device: self._drop_restore[device]}, [row], restoring=True)

    def _enforce_active_faults(self):
        # Reassert a displaced input, not every clock tick. An unconditional
        # write here makes synchronization itself add another gateway delay.
        forced = [row for row in self._executions if row["device"] in self._displaced
                  and self._forced_value(row) is not None]
        if forced:
            self._write({row["device"]: self._forced_value(row) for row in forced}, forced)

    def sync_time(self, now_ms: int) -> None:
        # A logical advance can run a full scan that overwrites forced inputs.
        # Real gateway I/O advances time itself, so there reassert on observed
        # displacement only, without forcing another write on each clock tick.
        previous_ms = self.now_ms
        self.now_ms = max(self.now_ms, int(now_ms))
        if self.now_ms > previous_ms and not self.uses_wall_clock:
            self._displaced.update(row["device"] for row in self._executions
                                   if self._forced_value(row) is not None)
        self._activate_due()
        self._restore_expired_drops()
        self._flush()
        self._enforce_active_faults()
        # A write in this synchronization can take longer than the next
        # signal delay. Start subsequent interceptions at acknowledgement.
        self.now_ms = self._completion_ms()

    def write_many(self, values: Mapping[str, Any]) -> None:
        # The previous synchronization can finish after a drop's deadline.
        self._restore_expired_drops()
        immediate = dict(values)
        forced = []
        for row, fault in zip(self._executions, self.faults):
            device = row["device"]
            if not row["activated"] or row["restored"] or device not in immediate:
                continue
            desired = immediate[device]
            if row["type"] == "signal_delay":
                del immediate[device]
                self._schedule(row, self.now_ms + int(fault["delay_ms"]), desired)
            elif row["type"] == "signal_bounce":
                del immediate[device]
                duration = int(fault["duration_ms"])
                interval = int(fault["interval_ms"])
                prior = self._prior_value(row)
                value = desired
                for offset in range(0, duration, interval):
                    value = prior if value == desired else desired
                    self._schedule(row, self.now_ms + offset, value)
                self._schedule(row, self.now_ms + duration, desired)
            else:
                forced_value = self._forced_value(row)
                if forced_value is None:
                    continue
                if row["type"] == "drop_signal":
                    self._drop_restore[device] = desired
                immediate[device] = forced_value
                forced.append(row)
            row["intercepted_writes"] += 1
        if immediate:
            self._write(immediate, forced)
        self._flush()

    def read_many(self, addresses: Sequence[str]) -> Dict[str, Any]:
        values = self.backend.read_many(addresses)
        for row in self._executions:
            forced = self._forced_value(row)
            if forced is not None and row["device"] in values and values[row["device"]] != forced:
                self._displaced.add(row["device"])
                values[row["device"]] = forced
        return values

    def next_boundary_ms(self, target_ms=float("inf")):
        boundary = target_ms
        for row in self._executions:
            if not row["activated"]:
                boundary = min(boundary, row["planned_at_ms"])
            elif not row["restored"]:
                deadline = self._drop_deadline(row)
                if deadline is not None:
                    boundary = min(boundary, deadline)
        if self._queue:
            boundary = min(boundary, self._queue[0][0])
        return boundary

    def advance_ms(self, milliseconds: int) -> None:
        """Standalone logical-clock clients use the same boundaries as the runner."""
        target_ms = self.now_ms + max(0, int(milliseconds))
        while self.now_ms < target_ms:
            next_ms = self.next_boundary_ms(target_ms)
            self.backend.advance_ms(next_ms - self.now_ms)
            self.sync_time(next_ms)


__all__ = ["FaultInjectingBackend", "InMemoryTestBackend"]
