# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Evaluate explicit Simulator3 scenarios against one published, cold-verified project."""
from __future__ import annotations

from agent_runtime.tool_errors import ToolPreconditionError
from application.engineering_delivery import engineering_delivery, gx3_file_id
from application.workspace import canonical_hash
from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT, SIMULATOR_SCENARIO_TIMEOUT_RANGE
from plc.scenario_evidence import failure_evidence


def validate_scenarios(cpu, scenarios):
    from gxworks3.adapter import GxWorks3Error, validate_scenario_steps

    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 8:
        raise ToolPreconditionError("INVALID_ARGUMENTS", "请提供 1 到 8 组验证场景。")
    seen = set()
    low, high = SIMULATOR_SCENARIO_TIMEOUT_RANGE
    for item in scenarios:
        if not isinstance(item, dict) or item.keys() - {"id", "steps", "timeout"}:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "场景应包含 id、steps 和可选的 timeout。")
        name = item.get("id")
        if not isinstance(name, str) or not name.strip() or len(name) > 64 or name in seen:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "场景 id 必须各不相同，长度 1 到 64。")
        seen.add(name)
        timeout = item.get("timeout", SIMULATOR_SCENARIO_TIMEOUT)
        if type(timeout) is not int or not low <= timeout <= high:
            raise ToolPreconditionError("INVALID_ARGUMENTS", f"{name} 的 timeout 须为 {low} 到 {high} 秒的整数。")
        try:
            validate_scenario_steps(cpu, item.get("steps"))
        except GxWorks3Error as error:
            raise ToolPreconditionError(error.code, f"{name}: {error}") from error
        if not any(step.get("expect") for step in item["steps"]):
            raise ToolPreconditionError("INVALID_ARGUMENTS", f"{name} 至少需要一项 expect 断言。")


def _mismatches(steps):
    for step in steps:
        assertions = {item["address"]: item for item in step.get("assertions", ())}
        for address, mismatch in step["mismatches"].items():
            yield dict(step=step, address=address, mismatch=mismatch, passed=False,
                       self_written=assertions.get(address, {}).get("self_written"))


def _outcome(entry, plan, observation):
    steps = observation["steps"]
    simulation = observation["simulation"]
    code = observation.get("code")
    if code not in {None, "assertion_mismatch"}:
        return dict(status="blocked", reason=code, repair_allowed=False,
                    failed_step=observation.get("failed_step"))
    if not simulation["active"]:
        return dict(status="blocked", reason="not_started", repair_allowed=False)
    if not simulation["stopped"]:
        return dict(status="blocked", reason="stop_unconfirmed", repair_allowed=False)
    if len(steps) != len(plan["steps"]):
        return dict(status="blocked", reason="incomplete_simulation", repair_allowed=False,
                    failed_step=observation.get("failed_step"))
    evidence = next(failure_evidence({"assertions": _mismatches(steps)}, allow_self_written_fallback=True), None)
    if evidence is not None:
        step, address, mismatch = (evidence.item[key] for key in ("step", "address", "mismatch"))
        writers = [{key: ref[key] for key in ("member", "pou", "language", "block", "pos", "line", "column", "operator")
                    if key in ref} for ref in entry.xref["devices"].get(address, ())
                   if ref["access"] in {"write", "read_write"} and not ref.get("address_uncertain")]
        failure = dict(kind="assertion", step_number=step["index"] + 1, step_index=step["index"],
                       label=step["label"], address=address, expected=mismatch["expected"], actual=mismatch["actual"],
                       writers=writers[:4])
        if evidence.self_written:
            failure["self_written"] = True
        return dict(status="failed", failure=failure, repair_allowed=bool(writers) and not evidence.self_written)
    if observation.get("verification_status") == "self_written_only":
        return dict(status="blocked", reason="self_written_only", repair_allowed=False)
    if observation["passed"] and not code and all(step["passed"] for step in steps):
        return dict(status="passed")
    return dict(status="blocked", reason="incomplete_simulation", repair_allowed=False)


def _with_scenarios(delivery, rows):
    return engineering_delivery(delivery["artifact"], [*delivery["required_checks"], "scenarios"],
                                delivery["checks"], rows)


def interrupted_delivery(result):
    delivery = result.get("engineering_delivery")
    if not delivery:
        return
    for row in delivery["scenarios"]:
        if row["status"] in {"running", "pending"}:
            row.update(status="blocked" if row["status"] == "running" else "not_run",
                       reason="outcome_unknown", repair_allowed=False)
    result["engineering_delivery"] = _with_scenarios(delivery, delivery["scenarios"])


def verify_published(authoring, result, scenarios, checkpoint):
    """Checkpoint before dispatch and after every observation, including failed groups."""
    delivery = result["engineering_delivery"]
    rows = [dict(scenario_id=plan["id"], revision=canonical_hash(plan["steps"]),
                 environment=["Simulator3"], status="pending") for plan in scenarios]
    evidence = {}

    def update():
        result["engineering_delivery"] = _with_scenarios(delivery, rows)

    if delivery["goal_status"] != "passed" or not result.get("output_path"):
        for row in rows:
            row.update(status="not_run", reason="publication_not_verified")
        update()
        return evidence

    entry = None
    for index, (row, plan) in enumerate(zip(rows, scenarios)):
        row["status"] = "running"
        update()
        checkpoint(evidence)
        try:
            if entry is None:
                entry = authoring._load(result["gx3_ref"], None)
                # Freeze the published bytes once. A path change must never redirect a later run.
                raw = authoring.inspection.project_bytes(entry)
                if gx3_file_id(entry.path, raw) != delivery["artifact"]["artifact_id"]:
                    raise ToolPreconditionError("STALE_GX3_REF", "编译成品已改变。")
            observation = authoring._simulate_scenario(
                entry, raw, plan["steps"], plan.get("timeout", SIMULATOR_SCENARIO_TIMEOUT))
            evidence[plan["id"]] = observation
            row.update(_outcome(entry, plan, observation))
            coverage = observation.get("coverage", {})
            if coverage.get("self_written_assertions"):
                row.update(self_written_assertions=coverage["self_written_assertions"],
                           independent_assertions=coverage["independent_assertions"],
                           written_outputs=coverage["written_outputs"], coverage_warnings=coverage["coverage_warnings"])
        except ToolPreconditionError as error:
            row.update(status="blocked", reason=error.code, repair_allowed=False)
            evidence[plan["id"]] = {"error": error.payload()}
        if row["status"] == "blocked" and row.get("reason") != "self_written_only":
            for remaining in rows[index + 1:]:
                remaining.update(status="not_run", reason="previous_scenario_blocked")
            update()
            break
        update()
        checkpoint(evidence)
    return evidence
