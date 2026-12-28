# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bounded, thread-safe observations shared by live views and recorded replay."""
from __future__ import annotations

import copy
import threading
import time
import uuid
from datetime import datetime, timezone

from .signals import decode_values


class SimulationObservation:
    def __init__(self, config, *, source=None, binding=None, limit=6001):
        self.config = copy.deepcopy(config)
        self.view_id = uuid.uuid4().hex
        self.source = copy.deepcopy(source or {"kind": "runtime_device_observation"})
        self.binding = copy.deepcopy(binding or {})
        self.samples, self.events = [], []
        self.status, self.error = "prepared", ""
        self.revision, self.sequence, self.dropped = 0, 0, 0
        self.limit = limit
        self._lock = threading.RLock()
        self.started = time.monotonic()
        self._case_offset, self._case_end = 0, 0
        self._case = ""
        self._verification = set()

    def elapsed(self):
        return round((time.monotonic() - self.started) * 1000)

    def _sequence(self):
        self.sequence += 1
        self.revision += 1
        return self.sequence

    def sample(self, raw, *, at_ms=None, case=""):
        values, errors = decode_values(self.config["signals"], raw, case=case or None)
        return self.sample_values(values, errors=errors, at_ms=at_ms, case=case)

    def sample_values(self, values, *, errors=None, at_ms=None, read_at=None, case=""):
        """Accept a recorded decoder's values; preserve its provenance and gaps."""
        allowed = {s["id"] for s in self.config["signals"]}
        if not isinstance(values, dict) or set(values) - allowed:
            raise ValueError("Observed values must reference declared signals")
        import math
        if any(value is not None and (not isinstance(value, (bool, int, float))
               or not math.isfinite(value)) for value in values.values()):
            raise ValueError("Observed values must be finite JSON numbers or booleans")
        with self._lock:
            row = {"seq": self._sequence(), "at_ms": self.elapsed() if at_ms is None else at_ms,
                   "read_at": read_at or datetime.now(timezone.utc).isoformat(),
                   "values": {key: values.get(key) for key in allowed},
                   "errors": dict(errors or {}), "case": case}
            self.samples.append(row)
            if len(self.samples) > self.limit:
                self.samples.pop(0)
                self.dropped += 1
        return row

    def event(self, kind, *, at_ms=None, label="", **payload):
        with self._lock:
            self.events.append({"seq": self._sequence(), "at_ms": self.elapsed() if at_ms is None else at_ms,
                                "kind": kind, "label": label, **copy.deepcopy(payload)})
            if len(self.events) > self.limit:
                self.events.pop(0)

    def finish(self, status, error=""):
        with self._lock:
            if status == "passed" and self._verification == {"self_written_only"}:
                status = "self_written_only"
            elif status == "passed" and self._verification.intersection({"self_written_only", "unverified"}):
                status = "executed"
            self.status, self.error = status, str(error)[:1000]
            self._sequence()

    def progress(self, update):
        """Consume the existing runner's real trace; planned events stay separate."""
        kind = update.get("event")
        if kind == "test_started":
            self._case_offset = self._case_end
            self._case = update.get("test_name", "")
            self.status = "recording"
            self.event("case", at_ms=self._case_offset, label=update.get("test_display_name") or self._case)
        elif kind == "test_completed":
            with self._lock:
                self._verification.add(update.get("verification_status", update.get("status")))
        elif kind == "trace":
            trace = update.get("trace", {})
            at = self._case_offset + int(trace.get("at_ms", 0))
            self._case_end = max(self._case_end, at)
            event = trace.get("event", "")
            # Assertion reads include invariant devices but can still omit
            # other trace signals. Only complete samples belong on the waveform.
            if "values" in trace and event in {"sample", "initial_sample", "post_write_sample", "final_sample"}:
                self.sample(trace["values"], at_ms=at, case=self._case)
            if event in {"write", "initial_write", "initial_state", "cpu_reset", "runner_error", "disconnect_error",
                         "fault_activated", "fault_restored", "fault_error", "timing_overrun"}:
                raw = trace.get("values", trace.get("writes"))
                requested, _errors = decode_values(self.config["signals"], raw or {}, case=self._case)
                self.event(event, at_ms=at, label=self._case, raw=raw,
                           values={key: value for key, value in requested.items() if value is not None},
                           error=trace.get("error", ""),
                           **{k: trace[k] for k in ("step_id", "planned_at_ms", "elapsed_ms", "timing_drift_ms",
                                                     "timing_overrun_ms", "write_ms", "partial_write", "written_devices",
                                                     "failed_device", "remaining_devices", "write_outcome",
                                                     "outcome_unknown", "requested_devices", "retry_safe", "cleanup_stage",
                                                     "fault_index", "type", "device", "effective") if k in trace})
        elif kind == "assertion":
            at = self._case_offset + int(update.get("at_ms", 0))
            self._case_end = max(self._case_end, at)
            matches = [s for s in self.config["signals"] if s["address"] == update.get("address")
                       and (not update.get("data_type") or s["data_type"] == update["data_type"])]
            for signal in matches:
                self.event("assertion", at_ms=at,
                           label=signal["label"], signal=signal["id"], actual=update.get("actual"),
                           expected=update.get("expected"), passed=bool(update.get("passed")),
                           **{k: update[k] for k in ("planned_at_ms", "elapsed_ms", "timing_drift_ms", "read_ms",
                                                      "self_written", "written_devices") if k in update})
        elif kind == "test_error":
            self.event("error", at_ms=self._case_end, label=update.get("error", ""))

    def snapshot(self, *, after=0, include_samples=True):
        with self._lock:
            last = self.samples[-1] if self.samples else None
            return copy.deepcopy({"schema_version": 1, "view_id": self.view_id, "config": self.config, "source": self.source,
                "binding": self.binding, "status": self.status, "error": self.error,
                "revision": self.revision, "sequence": self.sequence,
                "sample_count": len(self.samples) + self.dropped, "dropped_samples": self.dropped,
                "latest": last, "samples": [s for s in self.samples if s["seq"] > after] if include_samples else [],
                "events": [e for e in self.events if e["seq"] > after],
                "elapsed_ms": self.samples[-1]["at_ms"] if self.samples else 0})


def recorded_observation(suite, result, *, binding=None):
    """Project saved runner output into the same protocol without running it."""
    from .signals import decode_signal, signal_addresses, suite_view_config
    view = SimulationObservation(suite_view_config(suite), binding=binding,
        source={"kind": "recorded_test_execution", "backend_kind": ", ".join(result.get("backend_kinds", [])),
                "program_correspondence": "see_version_verification", "physical_plc": False})
    tests = {test["name"]: test for test in suite["tests"]}
    for row in result.get("results", []):
        test = tests.get(row.get("name"), {})
        view.progress({"event": "test_started", "test_name": row.get("name", "")})
        updates = [(trace.get("at_ms", 0), 0, {"event": "trace", "trace": trace}) for trace in row.get("trace", [])]
        for assertion in row.get("assertions", []):
            step = next((s for s in test.get("steps", []) if s["id"] == assertion.get("step_id")), {})
            mode = "wait_for" if assertion.get("wait_for") else "expect"
            expected = next((item for item in step.get(mode, []) if item["address"] == assertion.get("address")
                             and (not assertion.get("data_type") or item.get("data_type") == assertion["data_type"])), {})
            actual = assertion.get("actual")
            if "actual" not in assertion:
                observed = next((trace.get("values", {}) for trace in row.get("trace", [])
                                 if trace.get("event") == mode and trace.get("step_id") == assertion.get("step_id")
                                 and trace.get("at_ms") == assertion.get("at_ms")), {})
                try:
                    actual = decode_signal([observed.get(a) for a in signal_addresses(expected["address"], expected["data_type"], suite["plc_model"])], expected["data_type"]) if "data_type" in expected else observed.get(assertion.get("address"))
                except ValueError:
                    actual = None
            updates.append((assertion.get("at_ms", 0), 1, {"event": "assertion", **assertion,
                "actual": actual, "expected": expected.get("value"), "data_type": expected.get("data_type")}))
        for _at, _order, update in sorted(updates, key=lambda entry: entry[:2]):
            view.progress(update)
        view.progress({"event": "test_completed", "status": row.get("status"),
                       "verification_status": row.get("verification_status", row.get("status"))})
    view.finish(result.get("status", "error"), result.get("error", ""))
    return view.snapshot()
