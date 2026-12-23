# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline sampling of a fixed flying-shear design at constant master speed."""

from collections import defaultdict
from dataclasses import dataclass, fields, replace
from functools import cache
from heapq import heappop, heappush
from itertools import count
from math import inf, isfinite
from time import monotonic

from . import cam


def metric_limits(motor, **limits):
    """Apply the tighter of the requested table and motor bounds in motor units."""
    names = {"max_acceleration": "peak_acceleration_estimate", "max_jerk": "peak_jerk_estimate",
             "max_rpm": "peak_velocity", "max_accel_rpm_s": "peak_speedup_estimate",
             "max_decel_rpm_s": "peak_slowdown_estimate", "max_jerk_rpm_s2": "peak_jerk_estimate"}
    bounds = {}
    for key, value in (limits | (motor.limits if motor else {})).items():
        name = names.get(key, key)
        bounds[name] = min(bounds.get(name, inf), value)
    return bounds


def validate_limits(limits):
    for name, value in limits.items():
        if type(value) not in (int, float) or not isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and nonnegative")


@dataclass(frozen=True)
class Limits:
    """Table limits in position counts, rpm, rpm, rpm/s and rpm/s² respectively."""

    max_position_error: float
    max_velocity_error: float
    max_velocity_jump: float
    max_acceleration: float
    max_jerk: float

    def __post_init__(self):
        validate_limits(vars(self))

    def violations(self, metrics, motor):
        bounds = metric_limits(motor, **vars(self))
        return tuple(name for name, bound in bounds.items() if metrics[name] > bound)


@dataclass(frozen=True)
class SearchBudget:
    """Per-request ceilings. A caller may reduce each server limit."""

    max_candidates: int = 16384
    max_edges: int = 300000
    max_states: int = 250000
    timeout_ms: int = 15000

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if type(value) is not int or not 1 <= value <= field.default:
                raise ValueError(f"{field.name} must be an integer in 1..{field.default}")


class _Stopped(Exception):
    pass


class _Search:
    def __init__(self, budget, cancelled):
        self.budget = budget
        self.cancelled = cancelled
        self.deadline = monotonic() + budget.timeout_ms / 1000
        self.candidates = self.edges = self.states = self.steps = 0

    def check(self):
        if self.cancelled and self.cancelled():
            raise _Stopped("cancelled")
        if monotonic() >= self.deadline:
            raise _Stopped("timeout_ms")

    def tick(self):
        self.steps += 1
        if self.steps % 128 == 0:
            self.check()

    def add_state(self):
        if self.states >= self.budget.max_states:
            raise _Stopped("max_states")
        self.states += 1


@dataclass(frozen=True)
class Result:
    status: str
    reason: str
    table: cam.CamTable | None = None
    candidate_points: int = 0
    full_grid: bool = False
    interval_lower_bounds: tuple[int, ...] = ()
    edges: int = 0
    states: int = 0
    design: tuple = ()
    objective: str = "min_points"
    divisions: int = 32


def _errors(segment, edge, velocity_scale):
    """Extrema of design minus the rounded chord on its actual subinterval."""
    a, b = edge.left, edge.right
    width = segment.last - segment.first
    lo, hi = (a.master - segment.first) / width, (b.master - segment.first) / width
    dx, dy = b.master - a.master, b.position - a.position
    coefficients = list(segment.coefficients)
    coefficients[0] = coefficients[0] - a.position + dy * (a.master - segment.first) / dx
    coefficients[1] -= dy * width / dx
    residual = replace(segment, coefficients=tuple(coefficients))
    position = max(abs(y) for y, _ in cam._extrema(residual, 0, lo, hi))
    velocity = max(abs(v) for v, _ in cam._extrema(residual, 1, lo, hi))
    return position, velocity * velocity_scale


def measure(table, design, *, motor, compare_rounding=False, _tick=None):
    """Measure both sides of knots. Optionally hold masters fixed and remove output rounding."""
    metrics = cam.sampled_dynamics(table, motor=motor)
    rate, scale = cam._scales(design[-1].last, motor)
    if table.points[-1].master != design[-1].last:
        raise ValueError("Table and design cycles differ")
    index = 0
    position = velocity = 0.0
    unrounded = []
    for a, b in zip(table.points, table.points[1:]):
        if _tick:
            _tick()
        if a.master == design[index].last:
            index += 1
        segment = design[index]
        if b.master > segment.last:
            raise ValueError("A table chord crosses a design anchor")
        edge = cam._interval(a, b, rate, scale)
        dy, dv = _errors(segment, edge, rate * scale)
        position, velocity = max(position, dy), max(velocity, dv)
        if compare_rounding:
            width = segment.last - segment.first
            left = segment.evaluate((a.master - segment.first) / width)
            right = segment.evaluate((b.master - segment.first) / width)
            speed = (right - left) / (b.master - a.master) * rate * scale
            unrounded.append(replace(edge, velocity=speed))
    if compare_rounding:
        metrics["unrounded_at_same_masters"] = cam._sampled_metrics(unrounded, motor)
    return dict(metrics, max_position_error=position, max_velocity_error=velocity)


def _candidates(segment, a, b, divisions, search):
    """Bisect cells by a bound on chord error, including endpoint rounding."""
    if len(segment.coefficients) == 2:
        return (a, b)
    width = segment.last - segment.first
    nodes = {a.master: a, b.master: b}
    queue = []

    def enqueue(left, right):
        if right - left < 2:
            return
        lo, hi = (left - a.master) / width, (right - a.master) / width
        curvature = max(abs(y) for y, _ in cam._extrema(segment, 2, lo, hi))
        rounding = max(abs(segment.evaluate(u) - nodes[x].position) for x, u in ((left, lo), (right, hi)))
        bound = curvature * (right - left) ** 2 / 8 + rounding
        heappush(queue, (-bound, left, right))

    enqueue(a.master, b.master)
    while queue and len(nodes) <= divisions:
        search.tick()
        _, left, right = heappop(queue)
        mid = (left + right) // 2
        nodes[mid] = cam.Point(mid, round(segment.evaluate((mid - a.master) / width)))
        enqueue(left, mid)
        enqueue(mid, right)
    return tuple(nodes[x] for x in sorted(nodes) if -(2 ** 31) <= nodes[x].position < 2 ** 31)


def _chords(segment, points, rate, scale, tolerance, search):
    """Relax the continuous position constraint at candidate masters only."""
    values = {p.master: segment.evaluate((p.master - segment.first) / (segment.last - segment.first))
              for p in points}
    # Widen the screening band for floating-point evaluation. The final
    # polynomial and dynamics checks below use the requested bounds.
    band = tolerance + cam._roundoff(segment, 0)
    for i, left in enumerate(points):
        low, high = -inf, inf
        for j in range(i + 1, len(points)):
            search.tick()
            right = points[j]
            dx = right.master - left.master
            dy = values[right.master] - left.position
            low = max(low, (dy - band) / dx)
            high = min(high, (dy + band) / dx)
            if low > high:
                break  # No later chord from this left endpoint can fit.
            if low <= (right.position - left.position) / dx <= high:
                yield cam._interval(left, right, rate, scale)


def _lower_bounds(outgoing, anchors, start, search):
    """Cut at a locked edge. Relax joins and extrema to bound the intervals per span."""
    cycle = anchors[-1].master
    remaining = {start: 0}
    for x in sorted(outgoing, key=lambda x: (x - start) % cycle, reverse=True):
        search.tick()
        if x != start:
            remaining[x] = 1 + min(remaining.get(edge.right.master % cycle, inf) for edge in outgoing[x])
    if any(remaining.get(p.master % cycle, inf) == inf for p in anchors) or start not in outgoing:
        return remaining, ()
    # Every path visits every anchor. The cut starts with one locked edge.
    bounds = tuple(1 if a.master == start else remaining[a.master] - remaining[b.master % cycle]
                   for a, b in zip(anchors, anchors[1:]))
    return remaining, bounds


def _best_cycle(outgoing, start, cycle, limits, max_points, valid, remaining, motor, search, smooth):
    """Minimize (peak speed step, length), ignoring the first cost in point-count mode."""
    bounds = metric_limits(motor, **vars(limits))
    speedup = min(limits.max_acceleration, bounds.get("peak_speedup_estimate", inf))
    slowdown = min(limits.max_acceleration, bounds.get("peak_slowdown_estimate", inf))

    def follows(a, b):
        if abs(b.velocity - a.velocity) > limits.max_velocity_jump:
            return False
        accel, decel = cam._directional_rates(a, b)
        return accel <= speedup and decel <= slowdown

    def triple(a, b, c):
        return abs(cam._jerk(a, b, c)) <= bounds["peak_jerk_estimate"]

    def peak_after(peak, previous, edge, opening):
        if not smooth:
            return 0
        peak = max(peak, abs(edge.velocity - previous.velocity))
        if edge.right.master % cycle == start:
            peak = max(peak, abs(opening.velocity - edge.velocity))
        return peak

    # A* on pairs of successive intervals. Fix the opening pair so the
    # two jerk stencils across the cut can be checked when the cycle closes.
    best = None
    best_cost = (inf, max_points)
    order = count()
    for first in outgoing[start]:
        if not valid(first):
            continue
        for second in outgoing[first.right.master % cycle]:
            search.tick()
            if not follows(first, second):
                continue
            search.add_state()
            shortest = {}
            peak = peak_after(0, first, second, first)
            estimate = 2 + remaining.get(second.right.master % cycle, inf)
            queue = [(peak, estimate, 2, next(order), (first, second, None))]
            while queue:
                search.tick()
                peak, bound, length, _, state = heappop(queue)
                if (peak, bound) >= best_cost:
                    break
                previous, current, _ = state
                if bound >= max_points or not valid(current):
                    continue
                x = current.right.master % cycle
                if x == start:
                    if (follows(current, first) and triple(previous, current, first)
                            and triple(current, first, second)):
                        points = [first.left]
                        while state is not None:
                            points.append(state[1].left)
                            state = state[2]
                        best = sorted(points, key=lambda p: p.master)
                        best_cost = (peak, length)
                        break
                    continue
                for edge in outgoing[x]:
                    search.tick()
                    nxt = (current, edge)
                    estimate = length + 1 + remaining.get(edge.right.master % cycle, inf)
                    # Parents are popped in nondecreasing peak order. The added
                    # jump for a given pair is fixed, so a later arrival can help
                    # only if shorter. Keep earlier paths intact in the queue.
                    if estimate >= max_points or length + 1 >= shortest.get(nxt, max_points):
                        continue
                    next_peak = peak_after(peak, current, edge, first)
                    if (next_peak, estimate) >= best_cost:
                        continue
                    if follows(current, edge) and triple(previous, current, edge):
                        search.add_state()
                        shortest[nxt] = length + 1
                        heappush(queue, (next_peak, estimate, length + 1, next(order), (current, edge, state)))
    return best


def optimize(table, *, motor: cam.Motor, sync, limits: Limits, max_points, cycle_advance=0, divisions=None,
             objective="min_points", budget=SearchBudget(), cancelled=None):
    """Minimize point count or peak velocity jump on a finite integer grid.

    All input points are mandatory. Motor limits screen both the smooth design
    and the sampled estimates. A stopped search never returns a partial path.
    """
    if not isinstance(budget, SearchBudget) or not isinstance(limits, Limits):
        raise ValueError("Expected SearchBudget and Limits")
    if type(max_points) is not int or not 2 <= max_points <= table.point_limit:
        raise ValueError(f"max_points must be in 2..{table.point_limit}")
    if objective not in ("min_points", "min_velocity_jump"):
        raise ValueError("objective must be min_points or min_velocity_jump")
    smooth = objective == "min_velocity_jump"
    if divisions is None:
        divisions = min(256, max(32, max_points)) if smooth else 32
    if type(divisions) is not int or divisions < 1:
        raise ValueError("divisions must be a positive integer")
    search = _Search(budget, cancelled)
    try:
        search.check()
        result = _optimize(table, motor, tuple(sync), limits, max_points, cycle_advance, divisions, search, smooth)
        search.check()
    except _Stopped as exc:
        status = "cancelled" if str(exc) == "cancelled" else "budget_exhausted"
        result = Result(status, str(exc), candidate_points=search.candidates)
    return replace(result, edges=search.edges, states=search.states, objective=objective, divisions=divisions)


def _optimize(table, motor, sync, limits, max_points, cycle_advance, divisions, search, smooth):
    if not isinstance(motor, cam.Motor):
        raise ValueError("A constant-speed Motor model is required")
    if not sync:
        raise ValueError("Flying-shear sampling requires a synchronization window")
    cam._validate_points(table.points, table.point_limit)
    cam._validate_advance(cycle_advance)
    # The ordinary adjustment may move an unlocked endpoint, even outside
    # the integer range. Sampling must keep both endpoints fixed.
    if table.points[-1].position - table.points[0].position != cycle_advance:
        return Result("infeasible", "Position closure would move a process anchor")
    if len(table.points) > max_points:
        return Result("infeasible", "The point budget cannot hold the process anchors")
    if len(table.points) > search.budget.max_candidates:
        raise _Stopped("max_candidates")
    search.candidates = len(table.points)
    search.check()
    try:
        anchors, design = cam.adjust(table, sync=sync, cycle_advance=cycle_advance, point_count=len(table.points))
    except cam.ClosureError as error:
        return Result("infeasible", str(error))
    search.check()
    report = cam.analyze(design, motor=motor, sync=sync, cycle_advance=cycle_advance, _tick=search.tick)
    if report["exceedances"]:
        return Result("infeasible", "Fixed design exceeds " + ", ".join(e["code"] for e in report["exceedances"]),
                      design=design)
    search.check()
    metrics = measure(anchors, design, motor=motor, _tick=search.tick)
    if not limits.violations(metrics, motor):
        if not smooth or metrics["max_velocity_jump"] == 0 or len(anchors.points) == max_points:
            return Result("feasible", "Anchors suffice", anchors, len(anchors.points),
                          interval_lower_bounds=(1,) * len(design), design=design)
    elif len(anchors.points) == max_points:
        return Result("infeasible", "Anchors violate table limits and no additional points fit")

    cycle = anchors.points[-1].master
    # Count the proposed grid before allocating nodes or the graph. Locked
    # linear spans always contribute exactly one interval.
    size = 1 + sum(1 if len(s.coefficients) == 2 else min(divisions, s.last - s.first) for s in design)
    if size > search.budget.max_candidates:
        raise _Stopped("max_candidates")
    rate, scale = cam._scales(cycle, motor)
    outgoing = defaultdict(list)
    segments = {}
    full_grid = True
    for segment, a, b in zip(design, anchors.points, anchors.points[1:]):
        search.check()
        points = _candidates(segment, a, b, divisions, search)
        search.candidates += len(points) - 2
        if len(segment.coefficients) > 2 and divisions < b.master - a.master:
            full_grid = False
        for edge in _chords(segment, points, rate, scale, limits.max_position_error, search):
            if motor.max_rpm is None or abs(edge.velocity) <= motor.max_rpm:
                if search.edges >= search.budget.max_edges:
                    raise _Stopped("max_edges")
                search.edges += 1
                outgoing[edge.left.master].append(edge)
                segments[edge.left.master] = segment

    search.check()

    @cache
    def valid(edge):
        dy, dv = _errors(segments[edge.left.master], edge, rate * scale)
        return dy <= limits.max_position_error and dv <= limits.max_velocity_error

    start = sync[0].first
    if smooth:
        # Two consecutive locked intervals give a single opening pair.
        locked = {s.first for s in design if len(s.coefficients) == 2}
        start = next((s.first for s in design if s.first in locked and s.last % cycle in locked), start)
    remaining, bounds = _lower_bounds(outgoing, anchors.points, start, search)
    search.check()
    path = None
    try:
        if bounds and sum(bounds) < max_points:
            path = _best_cycle(outgoing, start, cycle, limits, max_points, valid, remaining, motor, search, smooth)
    finally:
        valid.cache_clear()
    if path is None:
        return Result("infeasible" if full_grid else "grid_exhausted",
                      "No admissible cycle on this grid within max_points", None, search.candidates, full_grid, bounds)
    result = replace(anchors, points=(*path, anchors.points[-1]))
    if limits.violations(measure(result, design, motor=motor, _tick=search.tick), motor):
        raise ArithmeticError("Reconstructed path disagrees with the cyclic diagnostics")
    reason = "Minimum peak velocity jump on candidate grid" if smooth else "Minimum on candidate grid"
    return Result("feasible", reason, result, search.candidates, full_grid, bounds,
                  design=design)
