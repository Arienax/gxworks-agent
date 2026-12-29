# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Evaluate a delivery goal for one artifact, independently of job and acceptance-layer status."""
from __future__ import annotations

from hashlib import sha256
import os

from application.workspace import canonical_hash
from plc.scenario_evidence import failure_evidence

_SIMULATOR2_BACKENDS = frozenset({"gx_simulator2_gateway", "fault_injection_wrapper:gx_simulator2_gateway"})


def native_compile_summary(*, errors=None, warnings=None, check_warnings=None, check_program_enabled=None):
    """Keep native counters independent of delivery status and truncated diagnostic rows."""
    def count(value):
        return value if type(value) is int and value >= 0 else None

    errors, warnings = count(errors), count(warnings)
    checked = count(check_warnings) if check_program_enabled is True else None
    total = warnings + checked if warnings is not None and checked is not None else None

    def display(value):
        return str(value) if value is not None else "未知"

    check_text = "未启用" if check_program_enabled is False else display(checked)
    return dict(errors=errors, warnings=warnings, check_warnings=checked,
                check_program_enabled=check_program_enabled, warning_total=total,
                message=f"原生编译错误 {display(errors)}，编译警告 {display(warnings)}，"
                        f"程序检查警告 {check_text}，警告合计 {display(total)}。")


def _verdict(states):
    states = set(states)
    for status in ("failed", "blocked", "running", "pending"):
        if status in states:
            return status
    return "passed" if states == {"passed"} else "unverified"


def engineering_delivery(artifact, required_checks, checks, scenarios=(), *, activation_blocked=False):
    """Missing checks, coverage counts and successful tool calls cannot satisfy a goal."""
    required = list(dict.fromkeys(required_checks))
    if not required:
        raise ValueError("A delivery goal needs at least one check")
    checks = dict(checks)
    checks["scenarios"] = _verdict(s["status"] for s in scenarios) if scenarios else "not_run"
    if set(required) - checks.keys():
        raise ValueError("Unknown delivery check")
    status = _verdict(checks[name] for name in required)
    if activation_blocked and status != "failed":
        status = "blocked"
    return {"artifact": artifact, "required_checks": required, "checks": checks,
            "goal_status": status, "activation_blocked": activation_blocked, "scenarios": list(scenarios)}


def gx3_file_id(path, raw):
    # Different publications of identical bytes must not inherit each other's scenario runs.
    return "gx3_" + canonical_hash([os.path.normcase(str(path)) if path else None, sha256(raw).hexdigest()])


def gx3_delivery(cpu, *, source_id=None, output_id=None, compilation=None, publish=True, program=None):
    subject = {"platform": "gx3", "cpu": cpu, "artifact_id": output_id, "source_id": source_id,
               "format": "gx3"}
    if program:
        subject["program"] = program
    checks = {"save": ("passed" if output_id else "not_run") if publish else "not_requested",
              "compile": "not_run", "cold_reopen": "not_run"}
    required = ["save"] if publish else []
    if compilation is not None:
        required.extend(("compile", "cold_reopen"))
        compile_row = compilation["compile"]
        cold = compilation["cold_reopen"]
        checks["compile"] = compile_row["status"]
        if checks["compile"] == "passed" and compile_row.get("errors") != 0:
            checks["compile"] = "unverified"
        checks["cold_reopen"] = cold["status"]
        if checks["cold_reopen"] == "passed" and cold.get("compiled") is not True:
            checks["cold_reopen"] = "unverified"
        if compilation["status"] != "passed":
            # Failure outside either individual stage (e.g. the worker or final verification).
            required.append("native_result")
            code = compilation.get("code")
            checks["native_result"] = ("failed" if code in {"compile_failed", "cold_verification_failed"}
                                       else "blocked")
            subject["native_code"] = code
    return engineering_delivery(subject, required, checks)


def _gx2_failure(case, test, program):
    failure = next(failure_evidence(case, allow_self_written_fallback=True), None)
    if failure is None:
        return None
    item = failure.item
    if failure.kind == "assertion":
        row = {k: item.get(k) for k in ("step_id", "at_ms", "address", "expected", "actual")}
        row["kind"] = "wait_for" if item.get("wait_for") else "assertion"
        row["step_number"] = next((i for i, step in enumerate(test["steps"], 1)
                                   if step["id"] == item["step_id"]), None)
        devices = {item["address"]}
    else:
        invariant = test["invariants"][item["invariant_index"]]
        devices = set(invariant.get("devices") or [])
        if invariant.get("device"):
            devices.add(invariant["device"])
        row = {"kind": "invariant", "at_ms": item.get("at_ms"), "expected": invariant,
               "actual": item.get("values")}
    if failure.self_written:
        row["self_written"] = True
    row["writers"] = [{"network": n["id"], "address": addr} for n in (program or {}).get("networks", ())
                      for addr in n.get("writes", ()) if addr in devices][:8]
    return row


def gx2_scenarios(evidence, program):
    """Consume a run already checked against the exact saved IR by load_simulator_run."""
    binding = evidence["binding"]
    verification = evidence["verification"]
    result = evidence["result"]
    base = {"run_id": binding["run_id"], "revision": binding.get("suite_sha256"),
            "environment": result.get("backend_kinds", [])}
    if verification["status"] not in {"passed", "failed"}:
        return [dict(base, scenario_id=evidence["suite"]["name"], status="blocked",
                     reason=verification.get("category") or "incomplete")]
    tests = {test["name"]: test for test in evidence["suite"]["tests"]}
    rows = []
    for case in result["results"]:
        row = dict(base, scenario_id=case["name"], status=case["status"], environment=[case["backend_kind"]])
        if case["status"] == "failed":
            failure = _gx2_failure(case, tests[case["name"]], program)
            if failure:
                row["failure"] = failure
                row["repair_allowed"] = bool(not failure.get("self_written")
                                             and case["backend_kind"] in _SIMULATOR2_BACKENDS
                                             and verification["program_repair_allowed"] and failure["writers"])
        rows.append(row)
    return rows


def gx2_delivery(project_id, version, *, scenarios=(), required_checks=None, held_out=None):
    validation = version.get("validation") or {}
    artifact = {"platform": "gx2", "artifact_id": f"{project_id}/{version['id']}",
                "project_id": project_id, "version_id": version["id"], "parent_version_id": version.get("parent_version_id"),
                "cpu": version.get("plc_model"), "program": version.get("program_name"),
                "format": "gxw" if "gxw" in (version.get("artifacts") or {}) else "source",
                "language": version.get("target_mode"), "spec_revision": version.get("confirmed_spec_hash")}
    checks = {"save": "passed"}
    for name, key in (("compile", "gx_compile"), ("native_save", "native_save"), ("cold_reopen", "cold_reopen")):
        value = validation.get(key) or "not_run"
        checks[name] = value if isinstance(value, str) else "unverified"
    required = ["save", *(required_checks or ())]
    if scenarios and (required_checks is None or "scenarios" in required_checks):
        required.append("scenarios")
    if "simulator2" in required:
        checks["simulator2"] = _verdict(
            row["status"] if bool(row.get("environment")) and set(row["environment"]) <= _SIMULATOR2_BACKENDS
            else "blocked"
            for row in scenarios) if scenarios else "not_run"
    if held_out is not None:
        required.append("held_out")
        checks["held_out"] = {"passed_in_cases": "passed", "mismatch": "failed"}.get(held_out.get("status"), "unverified")
    return engineering_delivery(artifact, required, checks, scenarios,
                                activation_blocked=bool(version.get("activation_blocked")))


def evaluate_gx2_version(projects, project_id, version, *, run_ids=None, required_checks=None, history=None):
    """Read each requested run once. Keep history separate from the selected checks."""
    from application.projects import public

    vid = version["id"]
    entries = version.get("simulator_runs") or []
    if run_ids is not None:
        indexed = {r.get("run_id") for r in entries if isinstance(r, dict)}
        if not run_ids or len(set(run_ids)) != len(run_ids) or any(r not in indexed for r in run_ids):
            raise ValueError("Select distinct simulator runs belonging to this version")
        if required_checks is not None and not {"scenarios", "simulator2"}.intersection(required_checks):
            raise ValueError("Include scenarios or simulator2 when selecting simulator runs")
        entries = [{"run_id": run_id} for run_id in run_ids]
    program = projects.verified_program(project_id, vid) if entries else None
    suites = {}
    for index, entry in enumerate(entries):
        run_id = entry.get("run_id") if isinstance(entry, dict) else None
        try:
            if not run_id:
                raise ValueError("Missing run identity")
            evidence = projects.simulator_run(project_id, vid, run_id)
            binding = evidence["binding"]
            summary = dict(run_id=run_id, status=evidence["verification"]["status"],
                           verification=evidence["verification"], binding=binding,
                           backend_kinds=evidence["result"].get("backend_kinds", []),
                           counts=evidence["result"].get("counts", {}), suite_name=evidence["suite"].get("name"))
            # A repeat of an unchanged suite replaces its verdict, never its history.
            key = run_id if run_ids else binding.get("suite_sha256") or run_id
            suites[key] = gx2_scenarios(evidence, program)
        except (KeyError, ValueError, OSError):
            summary = {"run_id": run_id, "status": "evidence_unavailable"}
            suites[index] = [dict(run_id=run_id, scenario_id=None, status="blocked", reason="evidence_unavailable")]
        if history is not None:
            history.append(summary)
    return public(gx2_delivery(project_id, version, required_checks=required_checks,
                              scenarios=[row for suite in suites.values() for row in suite]))
