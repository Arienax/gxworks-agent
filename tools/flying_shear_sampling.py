# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Reproduce the synthetic constant-speed flying-shear comparison as JSON."""

from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from plc import cam
from plc.cam_sampling import Limits, measure, optimize


def flying_shear():
    anchors = (cam.Point(0, 0), cam.Point(300, 75), cam.Point(450, 150),
               cam.Point(600, 225), cam.Point(900, 300), cam.Point(1500, 0))
    table = cam.CamTable(anchors, (b"7", b"101", b"6", b"0", b"0"), b"0.000000")
    motor = cam.Motor(60, 1500, 1, max_rpm=60, max_accel_rpm_s=500,
                      max_decel_rpm_s=500, max_jerk_rpm_s2=15000)
    limits = Limits(max_position_error=2, max_velocity_error=12, max_velocity_jump=20,
                    max_acceleration=500, max_jerk=15000)
    return table, (cam.Sync(300, 600, 0.5),), motor, limits


def run():
    table, sync, motor, limits = flying_shear()
    budget = 64
    _, design = cam.adjust(table, sync=sync, point_count=len(table.points))

    def evaluate(candidate, model=motor, constraints=limits):
        saved = cam.parse_csv(candidate.export())
        if saved.points != candidate.points:
            raise ValueError("Coordinate CSV readback changed the sampled curve")
        metrics = measure(saved, design, motor=model, compare_rounding=True)
        return dict(point_count=len(saved.points), violations=constraints.violations(metrics, model), **metrics)

    # Scan every count. Meeting a limit need not persist when another point is added.
    current = []
    for count in (*range(len(table.points), budget + 1), 256):
        candidate, _ = cam.adjust(table, sync=sync, point_count=count)
        current.append(evaluate(candidate))

    def search(divisions, max_points=budget, model=motor, constraints=limits):
        result = optimize(table, motor=model, sync=sync, limits=constraints,
                          max_points=max_points, divisions=divisions)
        row = dict(divisions=divisions, max_points=max_points, status=result.status, reason=result.reason,
                   max_rpm=model.max_rpm, max_velocity_jump_limit=constraints.max_velocity_jump,
                   candidates=result.candidate_points, full_grid=result.full_grid,
                   interval_lower_bounds=result.interval_lower_bounds)
        if result.table is not None:
            row.update(evaluate(result.table, model, constraints), points=[asdict(p) for p in result.table.points],
                       exported_linear_table=cam.analyze(cam.linear_segments(result.table), motor=model, sync=sync))
        return row

    return dict(model="offline_constant_master_speed", motor=asdict(motor), limits=asdict(limits),
                anchors=[asdict(p) for p in table.points], sync=[asdict(w) for w in sync],
                design=cam.analyze(design, motor=motor, sync=sync), current=current,
                current_feasible_counts=[row["point_count"] for row in current
                                         if row["point_count"] <= budget and not row["violations"]],
                adaptive=[search(n) for n in (8, 16, 32, 600)],
                tighter_jumps=[search(32, constraints=replace(limits, max_velocity_jump=v)) for v in (12, 10)],
                counterexamples=dict(point_budget=search(600, max_points=15),
                                     speed_limit=search(600, model=replace(motor, max_rpm=25))))


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False))
