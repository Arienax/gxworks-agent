# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Prepare pulse coordinate tables for offline PCW and GX3 creation."""
from dataclasses import replace

from plc import cam
from plc.iut import CoordinateCam

from .cam_adjustment import evaluate_table, motion_check, sample, sampling_options


def _input_table(number, points, csv, point_limit):
    if (points is None) == (csv is None):
        raise ValueError("Supply exactly one of points or csv_path")
    if csv is not None:
        table = cam.parse_csv(csv)
        if table.header[3:] != (b"0", b"0") or (not table.preamble and float(table.footer) != 0):
            raise ValueError("Expected a type 101 pulse CSV with zero option fields")
        if int(table.header[0]) != number:
            raise ValueError("CSV cam number differs from cam_number")
        return replace(table, point_limit=point_limit)
    if not isinstance(points, (list, tuple)) or not all(
            isinstance(p, dict) and set(p) == {"master", "position"} for p in points):
        raise ValueError("Each point must contain master and position pulse counts")
    return cam.CamTable(tuple(cam.Point(**p) for p in points), (), b"", point_limit=point_limit)


def prepare_cam(request, *, csv, point_limit, cancelled):
    """Preserve raw coordinates unless the caller explicitly requests sampling."""
    number = request["cam_number"]
    if set(request) - {"cam_number", "csv_path", "points", "stroke", "cycle_length", "motor", "sync",
                       "cycle_advance", "point_count", "subdivisions", "sampling"}:
        raise ValueError("Unknown cam creation parameter")
    table = _input_table(number, request.get("points"), csv, point_limit)
    cam._validate_points(table.points, point_limit)
    csv_stroke = table.pulse_stroke
    if csv_stroke is not None and request.get("stroke", csv_stroke) != csv_stroke:
        raise ValueError("stroke differs from the native CSV stroke")
    cycle = request.get("cycle_length", table.points[-1].master)
    if type(cycle) is not int or cycle != table.points[-1].master:
        raise ValueError("cycle_length must equal the final master coordinate")
    advance = request.get("cycle_advance", 0)
    cam._validate_advance(advance)
    if table.points[-1].position - table.points[0].position != advance:
        raise ValueError("Endpoint displacement must equal cycle_advance")
    try:
        model = cam.Motor(**request["motor"]) if "motor" in request else None
        windows = tuple(cam.Sync(**item) for item in request.get("sync", ()))
    except TypeError as exc:
        raise ValueError("Invalid motor or sync parameters") from exc
    count, subdivisions = request.get("point_count"), request.get("subdivisions")
    limits, search = sampling_options(request.get("sampling"), model, count, subdivisions)
    info = dict(strategy="coordinates", status="preserved")
    design = design_report = None
    if any(key in request for key in ("point_count", "subdivisions", "sampling")):
        table, design, info = sample(table, motor=model, windows=windows, advance=advance,
                                     point_count=count, subdivisions=subdivisions,
                                     search=search, cancelled=cancelled)
        if design:
            design_report = cam.analyze(design, motor=model, sync=windows, cycle_advance=advance)
    report = dict(cam_number=number, cycle_length=cycle, sampling=info, point_count=0)
    if table is None:
        report["motion_check"] = motion_check(motor=model, limits=limits, design=design_report, stopped=info["status"])
        return None, report
    stroke = csv_stroke if csv_stroke is not None else max(abs(p.position) for p in table.points)
    spec = CoordinateCam(number, table, request.get("stroke", stroke))
    _, metrics, check = evaluate_table(table, design, motor=model, windows=windows, advance=advance,
                                       limits=limits, design_report=design_report)
    report.update(stroke=spec.stroke, point_count=len(table.points), sampled_dynamics=metrics, motion_check=check)
    return spec, report


def project_check(reports):
    """A failed search or an unchecked table cannot pass a project-wide checked export."""
    checks = [(r["cam_number"], r["motion_check"]) for r in reports]
    statuses = [check["status"] for _, check in checks]
    status = next((s for s in statuses if s not in ("failed", "not_checked", "passed")), None)
    if not status:
        status = "failed" if "failed" in statuses else "not_checked" if "not_checked" in statuses else "passed"
    return dict(status=status, unchecked_cams=[n for n, c in checks if c["status"] == "not_checked"],
                violations=[dict(cam_number=n, **v) for n, c in checks for v in c["violations"]])
