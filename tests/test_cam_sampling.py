# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Constrained sampling of synthetic flying-shear cams."""

from dataclasses import replace
from itertools import combinations
from math import nextafter

import pytest
from hypothesis import given, settings, strategies as st

from plc.cam import CamTable, Motor, Point, Sync, adjust, analyze, linear_segments, parse_csv, sampled_dynamics
from plc.cam_sampling import Limits, SearchBudget, measure, optimize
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


def test_jump_objective_uses_more_of_the_point_budget_with_the_same_limits():
    table = CamTable((Point(0, 0), Point(5000, 25000), Point(95000, 295000),
                      Point(105000, 305000), Point(195000, 575000), Point(200000, 600000)), (), b"")
    sync = (Sync(0, 5000, 5), Sync(95000, 105000, 1), Sync(195000, 200000, 5))
    motor = Motor(100, 600000, 4, max_rpm=750, max_accel_rpm_s=3500, max_decel_rpm_s=3500, max_jerk_rpm_s2=65000)
    limits = Limits(80, 15, 7.4, 3000, 37000)
    params = dict(sync=sync, motor=motor, limits=limits, max_points=256, cycle_advance=600000)
    sparse = optimize(table, **params, divisions=256)
    smooth = optimize(table, **params, objective="min_velocity_jump")
    assert smooth.divisions == sparse.divisions == 256
    assert smooth.candidate_points == sparse.candidate_points == 516
    for result, count, jump in ((sparse, 176, 7.397894), (smooth, 180, 7.344060)):
        assert len(result.table.points) == count
        assert set(table.points) <= set(result.table.points)
        metrics = measure(result.table, result.design, motor=motor)
        assert metrics["max_velocity_jump"] == pytest.approx(jump)
        assert not limits.violations(metrics, motor)


def test_jump_objective_can_improve_feasible_anchors_and_respects_point_cap():
    table, sync, motor, _ = flying_shear()
    params = dict(sync=sync, motor=Motor(60, 1500, 1), limits=Limits(500, 100, 100, 2000, 1e6), divisions=16)
    original = optimize(table, **params, max_points=24)
    assert original.table.points == table.points
    params.update(objective="min_velocity_jump")
    assert optimize(table, **params, max_points=6).table.points == table.points
    result = optimize(table, **params, max_points=24)
    assert 6 < len(result.table.points) <= 24
    assert (sampled_dynamics(result.table, motor=motor)["max_velocity_jump"]
            < sampled_dynamics(table, motor=motor)["max_velocity_jump"])


@pytest.mark.parametrize("resource", ["max_candidates", "max_edges", "max_states"])
def test_early_stop_is_not_infeasibility(resource):
    table, sync, motor, limits = flying_shear()
    result = optimize(table, sync=sync, motor=motor, limits=limits, max_points=64,
                      budget=SearchBudget(**{resource: 7}))
    assert result.status == "budget_exhausted" and result.reason == resource and result.table is None
    assert dict(max_candidates=result.candidate_points, max_edges=result.edges, max_states=result.states)[resource] <= 7
    if resource == "max_candidates":
        assert result.edges == result.states == 0
    with pytest.raises(ValueError, match=resource):
        SearchBudget(**{resource: True})


def test_timeout_and_cancellation_during_search(monkeypatch):
    table, sync, motor, limits = flying_shear()
    params = dict(sync=sync, motor=motor, limits=limits, max_points=64)
    checks = iter([False] * 8)
    result = optimize(table, **params, cancelled=lambda: next(checks, True))
    assert result.status == "cancelled" and result.edges > 0 and result.table is None
    clock = iter([0.0] * 9)
    monkeypatch.setattr("plc.cam_sampling.monotonic", lambda: next(clock, 1.0))
    result = optimize(table, **params, budget=SearchBudget(timeout_ms=10))
    assert result.status == "budget_exhausted" and result.reason == "timeout_ms"
    assert result.edges > 0 and result.table is None


def test_large_design_honors_deadline_while_measuring_extrema(monkeypatch):
    from plc import cam

    points = tuple(Point(i * 4, 0 if i in (0, 1, 16383) else i % 17) for i in range(16384))
    extrema, calls = cam._extrema, 0

    def count_extrema(*args):
        nonlocal calls
        calls += 1
        return extrema(*args)

    monkeypatch.setattr(cam, "_extrema", count_extrema)
    monkeypatch.setattr("plc.cam_sampling.monotonic", lambda: 1.0 if calls >= 128 else 0.0)
    result = optimize(CamTable(points, (), b""), sync=[Sync(0, 4, 0)], motor=Motor(60, 10000, 1),
                      limits=Limits(1, 2, 2, 500, 15000), max_points=len(points), budget=SearchBudget(timeout_ms=100))
    assert result.status == "budget_exhausted" and result.reason == "timeout_ms"
    assert 128 <= calls < 512 and result.table is None


@given(steps=st.lists(st.tuples(st.integers(1, 500), st.integers(-500, 500)), min_size=2, max_size=20))
@settings(max_examples=48, deadline=None)
def test_signed_motion_and_reversal_include_the_periodic_seam(steps):
    points = [Point(0, 0)]
    for width, delta in steps:
        points.append(Point(points[-1].master + width, points[-1].position + delta))
    table = CamTable(tuple(points), (), b"")
    reverse = replace(table, points=tuple(Point(p.master, -p.position) for p in points))
    mirrored = replace(table, points=tuple(Point(points[-1].master - p.master, p.position) for p in reversed(points)))
    a, b, c = map(sampled_dynamics, (table, reverse, mirrored))
    assert max(a["peak_speedup_estimate"], a["peak_slowdown_estimate"]) == a["peak_acceleration_estimate"]
    assert a["peak_speedup_estimate"] == b["peak_speedup_estimate"] == c["peak_slowdown_estimate"]
    assert a["peak_slowdown_estimate"] == b["peak_slowdown_estimate"] == c["peak_speedup_estimate"]
    assert a["peak_jerk_estimate"] == b["peak_jerk_estimate"] == c["peak_jerk_estimate"]


def test_motor_and_table_limits_use_tighter_bound_in_solver_and_readback():
    table, sync, motor, limits = flying_shear()
    sampled, design = adjust(table, sync=sync, point_count=36)
    metrics = measure(sampled, design, motor=motor)
    peak = metrics["peak_jerk_estimate"]
    assert not limits.violations(metrics, replace(motor, max_jerk_rpm_s2=peak))
    assert limits.violations(metrics, replace(motor, max_jerk_rpm_s2=nextafter(peak, 0))) == ("peak_jerk_estimate",)
    strict = replace(motor, max_accel_rpm_s=440, max_jerk_rpm_s2=12000)
    loose = replace(limits, max_acceleration=1e6, max_jerk=1e8)
    result = optimize(table, sync=sync, motor=strict, limits=loose, max_points=64)
    assert result.status == "feasible"
    assert not loose.violations(measure(result.table, design, motor=strict), strict)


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
            metrics = measure(trial, design, motor=motor)
            if not limits.violations(metrics, motor):
                feasible.append((metrics["max_velocity_jump"], len(points)))
    result = optimize(table, motor=motor, sync=sync, limits=limits, max_points=10, cycle_advance=1)
    if feasible:
        assert len(result.table.points) == min(count for _, count in feasible)
        assert analyze(linear_segments(result.table), cycle_advance=1)["continuity"]["C0"]
    else:
        assert result.status == "infeasible" and result.table is None
    for cap in (4, 6, 8, 10):
        best = min((pair for pair in feasible if pair[1] <= cap), default=None)
        smooth = optimize(table, motor=motor, sync=sync, limits=limits, max_points=cap,
                          cycle_advance=1, objective="min_velocity_jump")
        if best is None:
            assert smooth.status == "infeasible" and smooth.table is None
        else:
            jump = sampled_dynamics(smooth.table, motor=motor)["max_velocity_jump"]
            assert (jump, len(smooth.table.points)) == best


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
