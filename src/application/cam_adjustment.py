# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Sampling requests and offline checks shared by all coordinate cam formats."""

from dataclasses import asdict, fields

from plc import cam, cam_sampling

LIMIT_NAMES = tuple(f.name for f in fields(cam_sampling.Limits))


def sampling_options(sampling, motor, point_count, subdivisions):
    if sampling is not None and not isinstance(sampling, dict):
        raise ValueError("sampling must be an object")
    options = dict(sampling or {})
    strategy = options.pop("strategy", "fixed")
    limits = {k: options.pop(k) for k in LIMIT_NAMES if k in options}
    cam_sampling.validate_limits(limits)
    if limits and motor is None and set(limits) != {"max_position_error"}:
        raise ValueError("Sampling speed and derivative limits require motor conversion parameters")
    if strategy == "fixed":
        if options:
            raise ValueError(f"Unexpected fixed sampling options: {sorted(options)}")
        return limits, None
    if strategy != "constrained":
        raise ValueError("sampling.strategy must be fixed or constrained")
    if point_count is not None or subdivisions is not None:
        raise ValueError("Constrained sampling uses max_points instead of point_count or subdivisions")
    if set(options) - {"max_points", "objective", "divisions", "budget"} or "max_points" not in options:
        raise ValueError("Constrained sampling requires max_points and accepts objective, divisions and budget")
    if "divisions" in options and options["divisions"] is None:
        raise ValueError("divisions must be a positive integer")
    if len(limits) != len(LIMIT_NAMES):
        raise ValueError("Missing sampling limits: " + ", ".join(k for k in LIMIT_NAMES if k not in limits))
    try:
        budget = cam_sampling.SearchBudget(**options.pop("budget", {}))
    except TypeError as error:
        raise ValueError("Invalid sampling budget") from error
    return limits, dict(options, limits=cam_sampling.Limits(**limits), budget=budget)


def sample(table, *, motor, windows, advance, point_count, subdivisions, search, cancelled):
    if search is None:
        adjusted, design = cam.adjust(table, sync=windows, cycle_advance=advance,
                                      subdivisions=subdivisions, point_count=point_count)
        return adjusted, design, dict(strategy="fixed", status="sampled")
    result = cam_sampling.optimize(table, motor=motor, sync=windows, cycle_advance=advance,
                                   cancelled=cancelled, **search)
    info = dict(strategy="constrained", status=result.status, reason=result.reason,
                candidate_points=result.candidate_points, full_grid=result.full_grid,
                interval_lower_bounds=result.interval_lower_bounds, edges=result.edges, states=result.states,
                budget=asdict(search["budget"]), max_points=search["max_points"], divisions=result.divisions,
                objective=result.objective)
    return result.table, result.design, info


def evaluate_table(table, design, *, motor, windows, advance, limits, design_report):
    linear = cam.analyze(cam.linear_segments(table), motor=motor, sync=windows, cycle_advance=advance)
    metrics = (cam_sampling.measure(table, design, motor=motor) if limits
               else cam.sampled_dynamics(table, motor=motor))
    check = motion_check(motor=motor, limits=limits, design=design_report, linear=linear, metrics=metrics)
    return linear, metrics, check


def motion_check(*, motor, limits, design=None, linear=None, metrics=None, stopped=None):
    """C2 describes the design. Quantized chords must close in position and meet discrete bounds."""
    violations = []
    for source, report, continuity in (("design", design, "C2"), ("exported_linear_table", linear, "C0")):
        if report is None:
            continue
        violations.extend(dict(source=source, **item) for item in report["exceedances"])
        if not report["continuity"][continuity]:
            violations.append(dict(source=source, code=continuity))
        for window in report["synchronization"]:
            if not window["passed"]:
                violations.append(dict(source=source, code="synchronization", **window))
    bounds = cam_sampling.metric_limits(motor, **limits)
    if metrics is not None:
        for name, bound in bounds.items():
            if metrics[name] > bound:
                violations.append(dict(source="sampled_dynamics", code=name, actual=metrics[name], limit=bound))
    status = "failed" if violations else "passed" if bounds else "not_checked"
    return dict(status=stopped or status, violations=violations,
                motor_limits=motor.limits if motor else {}, sampling_limits=limits,
                sampled_bounds=bounds if metrics is not None else {})
