# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Constrained sampling of synthetic flying-shear cams."""

from dataclasses import replace
from itertools import combinations

import pytest

from plc.cam import CamTable, Motor, Point, Sync, adjust, analyze, linear_segments, parse_csv
from plc.cam_sampling import Limits, measure, optimize
from tools.flying_shear_sampling import flying_shear, run


def test_flying_shear_count_sweep_and_counterexamples():
    report = run()
    assert report["design"]["continuity"]["C2"] and not report["design"]["exceedances"]
    assert report["current_feasible_counts"] == [36]
    rows = {row["point_count"]: row for row in report["current"]}
    assert rows[37]["violations"] == ("peak_jerk_estimate",)
    fine = rows[256]
    assert fine["unrounded_at_same_masters"]["peak_jerk_estimate"] < 15000 < fine["peak_jerk_estimate"]
    assert rows[16]["max_position_error"] > 10
    sparse, coarse, adaptive, full = report["adaptive"]
    assert sparse["status"] == "grid_exhausted"
    assert (coarse["point_count"], adaptive["point_count"], full["point_count"]) == (22, 20, 16)
    assert full["full_grid"] and full["candidates"] == 1203
    assert full["interval_lower_bounds"] == (3, 1, 1, 3, 7)
    assert not full["violations"] and full["point_count"] == 1 + sum(full["interval_lower_bounds"])
    assert full["max_position_error"] == pytest.approx(1.968661, abs=1e-6)
    assert full["peak_jerk_estimate"] == pytest.approx(5019.549112)
    linear = full["exported_linear_table"]
    assert linear["continuity"]["C0"] and not linear["continuity"]["C1"]
    assert linear["closure"]["velocity"] == pytest.approx(full["seam_velocity_jump"])
    assert linear["synchronization"][0]["maximum_deviation"] == 0
    assert [row["point_count"] for row in report["tighter_jumps"]] == [22, 24]
    assert all(not row["violations"] for row in report["tighter_jumps"])
    for failure in report["counterexamples"].values():
        assert failure["status"] == "infeasible" and "points" not in failure


def test_anchors_csv_and_budget():
    table, sync, motor, limits = flying_shear()
    params = dict(sync=sync, motor=motor, limits=limits)
    result = optimize(table, **params, max_points=20)
    assert result == optimize(table, **params, max_points=20)
    points = parse_csv(result.table.export()).points
    assert set(table.points) <= set(points)
    assert tuple(p for p in points if 300 <= p.master <= 600) == table.points[1:4]
    assert all(a.master < b.master for a, b in zip(points, points[1:]))
    assert optimize(table, **params, max_points=19).status == "grid_exhausted"
    assert optimize(table, **params, max_points=5).status == "infeasible"
    assert optimize(table, **params, max_points=64, cycle_advance=1).status == "infeasible"
    with pytest.raises(ValueError, match="16384"):
        optimize(table, **params, max_points=16385)
    with pytest.raises(ValueError, match="Synchronization"):
        optimize(table, motor=motor, sync=[Sync(300, 600, 0.6)], limits=limits, max_points=64)
    with pytest.raises(ValueError):
        replace(limits, max_jerk=float("nan"))


def test_nonzero_advance_exact_fractional_sync():
    table = CamTable((Point(0, 0), Point(100, 29)), (), b"")
    result = optimize(table, sync=(Sync(0, 100, 0.29),), motor=Motor(60, 100, 1),
                      cycle_advance=29, limits=Limits(0, 0, 0, 0, 0), max_points=2)
    assert result.table.points == table.points


def test_integer_rounding_cannot_fit_a_sub_count_tolerance():
    # Last span drops one count with zero endpoint slopes. Its midpoint is
    # exactly on the chord. Interior extrema and any rounded midpoint exceed 0.1.
    table = CamTable((Point(0, 0), Point(2, 1), Point(4, 2), Point(6, 1), Point(8, 0)), (), b"")
    result = optimize(table, sync=(Sync(2, 4, 0.5),), motor=Motor(60, 480, 1),
                      limits=Limits(0.1, 100, 100, 1000, 10000), max_points=9)
    assert result.full_grid and result.status == "infeasible" and result.table is None


@pytest.mark.parametrize("limits", [Limits(0.35, 1.1, 2, 10, 35), Limits(0.6, 2, 1, 9, 30),
                                    Limits(0.6, 2, 2, 9, 8), Limits(0.6, 2, 2, 9, 1)])
def test_minimum_matches_all_subsets_with_one_locked_interval_and_advance(limits):
    table = CamTable((Point(0, 0), Point(3, 2), Point(5, 3), Point(9, 1)), (), b"")
    sync, motor = (Sync(3, 5, 0.5),), Motor(20, 180, 1)
    dense, design = adjust(table, sync=sync, cycle_advance=1, point_count=9)
    optional = [p for p in dense.points if p not in table.points]
    feasible = []
    for n in range(len(optional) + 1):
        for subset in combinations(optional, n):
            points = tuple(sorted(table.points + subset, key=lambda p: p.master))
            trial = replace(table, points=points)
            if not limits.violations(measure(trial, design, motor=motor), motor):
                feasible.append(len(points))
    result = optimize(table, motor=motor, sync=sync, limits=limits, max_points=10, cycle_advance=1)
    if feasible:
        assert len(result.table.points) == min(feasible)
        assert analyze(linear_segments(result.table), cycle_advance=1)["continuity"]["C0"]
    else:
        assert result.status == "infeasible" and result.table is None


@pytest.mark.parametrize(("points", "sync", "advance"), [
    ([(0, 0), (10, 5)], [Sync(0, 10, 0.5)], 0),
    ([(0, 0), (10, 5), (20, 10), (30, 0)], [Sync(0, 10, 0.5), Sync(20, 30, -1)], 0),
    ([(0, 2147483647), (1, 1), (2, 1), (3, 0)], [Sync(1, 2, 0)], 1),
])
def test_fixed_anchor_closure_conflicts_return_no_table(points, sync, advance):
    table = CamTable(tuple(Point(*p) for p in points), (), b"")
    result = optimize(table, sync=sync, cycle_advance=advance, motor=Motor(60, 100, 1),
                      limits=Limits(1, 1, 1, 1, 1), max_points=32)
    assert result.status == "infeasible" and result.table is None
    assert "closure" in result.reason
