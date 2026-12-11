# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Offline sampling of a fixed flying-shear design at constant master speed."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache
from heapq import heappop, heappush
from itertools import count
from math import inf, isfinite

from . import cam


@dataclass(frozen=True)
class Limits:
    """Table limits in position counts, rpm, rpm, rpm/s and rpm/s² respectively."""

    max_position_error: float
    max_velocity_error: float
    max_velocity_jump: float
    max_acceleration: float
    max_jerk: float

    def __post_init__(self):
        for name, value in vars(self).items():
            if type(value) not in (int, float) or not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")

    def violations(self, metrics, motor):
        checks = (("max_position_error", self.max_position_error),
                  ("max_velocity_error", self.max_velocity_error),
                  ("max_velocity_jump", self.max_velocity_jump),
                  ("peak_acceleration_estimate", self.max_acceleration),
                  ("peak_jerk_estimate", self.max_jerk),
                  ("peak_velocity", motor.max_rpm))
        return tuple(name for name, bound in checks if bound is not None and metrics[name] > bound)


@dataclass(frozen=True)
class Result:
    status: str
    reason: str
    table: cam.CamTable | None = None
    candidate_points: int = 0
    full_grid: bool = False
    interval_lower_bounds: tuple[int, ...] = ()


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


def measure(table, design, *, motor, compare_rounding=False):
    """Measure both sides of knots. Optionally hold masters fixed and remove output rounding."""
    metrics = cam.sampled_dynamics(table, motor=motor)
    rate, scale = cam._scales(design[-1].last, motor)
    if table.points[-1].master != design[-1].last:
        raise ValueError("Table and design cycles differ")
    index = 0
    position = velocity = 0.0
    unrounded = []
    for a, b in zip(table.points, table.points[1:]):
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


def _candidates(segment, a, b, divisions):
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
        _, left, right = heappop(queue)
        mid = (left + right) // 2
        nodes[mid] = cam.Point(mid, round(segment.evaluate((mid - a.master) / width)))
        enqueue(left, mid)
        enqueue(mid, right)
    return tuple(nodes[x] for x in sorted(nodes) if -(2 ** 31) <= nodes[x].position < 2 ** 31)


def _chords(segment, points, rate, scale, tolerance):
    """Relax the continuous position constraint at candidate masters only."""
    values = {p.master: segment.evaluate((p.master - segment.first) / (segment.last - segment.first))
              for p in points}
    # Widen the screening band for floating-point evaluation. The final
    # polynomial and dynamics checks below use the requested bounds.
    band = tolerance + cam._roundoff(segment, 0)
    for i, left in enumerate(points):
        low, high = -inf, inf
        for j in range(i + 1, len(points)):
            right = points[j]
            dx = right.master - left.master
            dy = values[right.master] - left.position
            low = max(low, (dy - band) / dx)
            high = min(high, (dy + band) / dx)
            if low > high:
                break  # No later chord from this left endpoint can fit.
            if low <= (right.position - left.position) / dx <= high:
                yield cam._interval(left, right, rate, scale)


def _lower_bounds(outgoing, anchors, start):
    """Cut at a locked edge. Relax joins and extrema to bound the intervals per span."""
    cycle = anchors[-1].master
    remaining = {start: 0}
    for x in sorted(outgoing, key=lambda x: (x - start) % cycle, reverse=True):
        if x != start:
            remaining[x] = 1 + min(remaining.get(edge.right.master % cycle, inf) for edge in outgoing[x])
    if any(remaining.get(p.master % cycle, inf) == inf for p in anchors) or start not in outgoing:
        return remaining, ()
    # Every path visits every anchor. The cut starts with one locked edge.
    bounds = tuple(1 if a.master == start else remaining[a.master] - remaining[b.master % cycle]
                   for a, b in zip(anchors, anchors[1:]))
    return remaining, bounds


def _shortest_cycle(outgoing, start, cycle, limits, max_points, valid, remaining):
    """Find the shortest cycle that includes the mandatory sync edge."""
    def follows(a, b):
        return (abs(b.velocity - a.velocity) <= limits.max_velocity_jump
                and abs(cam._acceleration(a, b)) <= limits.max_acceleration)

    def triple(a, b, c):
        return abs(cam._jerk(a, b, c)) <= limits.max_jerk

    # A* on pairs of successive intervals. Fix the opening pair so the
    # two jerk stencils across the cut can be checked when the cycle closes.
    best = None
    best_length = max_points  # A table with N points has N - 1 intervals.
    order = count()
    for first in outgoing[start]:
        if not valid(first):
            continue
        for second in outgoing[first.right.master % cycle]:
            if not follows(first, second):
                continue
            seed = (first, second)
            parents = {seed: None}
            queue = [(2 + remaining.get(second.right.master % cycle, inf), 2, next(order), seed)]
            while queue:
                bound, length, _, state = heappop(queue)
                if bound >= best_length:
                    break
                previous, current = state
                if not valid(current):
                    continue
                x = current.right.master % cycle
                if x == start:
                    if (follows(current, first) and triple(previous, current, first)
                            and triple(current, first, second)):
                        points = [first.left]
                        while state is not None:
                            points.append(state[1].left)
                            state = parents[state]
                        best = sorted(points, key=lambda p: p.master)
                        best_length = length
                        break
                    continue
                for edge in outgoing[x]:
                    nxt = (current, edge)
                    estimate = length + 1 + remaining.get(edge.right.master % cycle, inf)
                    # All parents of nxt end at x and thus have the same
                    # heuristic. The first to expand has minimum prefix length.
                    if estimate >= best_length or nxt in parents:
                        continue
                    if follows(current, edge) and triple(previous, current, edge):
                        parents[nxt] = state
                        heappush(queue, (estimate, length + 1, next(order), nxt))
    return best


def optimize(table, *, motor: cam.Motor, sync, limits: Limits, max_points, cycle_advance=0, divisions=32):
    """Minimize point count on a finite grid of integer masters with nearest-integer output.

    All input points are mandatory. Motor limits apply to the smooth design,
    and max_rpm also applies to table slopes. Limits governs the discrete model.
    """
    if type(max_points) is not int or not 2 <= max_points <= cam.MAX_COORDINATE_POINTS:
        raise ValueError(f"max_points must be in 2..{cam.MAX_COORDINATE_POINTS}")
    if type(divisions) is not int or divisions < 1:
        raise ValueError("divisions must be a positive integer")
    if not isinstance(motor, cam.Motor):
        raise ValueError("A constant-speed Motor model is required")
    sync = tuple(sync)
    if not sync:
        raise ValueError("Flying-shear sampling requires a synchronization window")
    cam._validate_points(table.points)
    cam._validate_advance(cycle_advance)
    # The ordinary adjustment may move an unlocked endpoint, even outside
    # the integer range. Sampling must keep both endpoints fixed.
    if table.points[-1].position - table.points[0].position != cycle_advance:
        return Result("infeasible", "Position closure would move a process anchor")
    try:
        anchors, design = cam.adjust(table, sync=sync, cycle_advance=cycle_advance, point_count=len(table.points))
    except cam.ClosureError as error:
        return Result("infeasible", str(error))
    if len(anchors.points) > max_points:
        return Result("infeasible", "The point budget cannot hold the process anchors")
    report = cam.analyze(design, motor=motor, sync=sync, cycle_advance=cycle_advance)
    if report["exceedances"]:
        return Result("infeasible", "Fixed design exceeds " + ", ".join(e["code"] for e in report["exceedances"]))
    if not limits.violations(measure(anchors, design, motor=motor), motor):
        return Result("feasible", "Anchors suffice", anchors, len(anchors.points),
                      interval_lower_bounds=(1,) * len(design))
    if len(anchors.points) == max_points:
        return Result("infeasible", "Anchors violate table limits and no additional points fit")

    cycle = anchors.points[-1].master
    rate, scale = cam._scales(cycle, motor)
    outgoing = defaultdict(list)
    segments = {}
    candidates, full_grid = 1, True
    for segment, a, b in zip(design, anchors.points, anchors.points[1:]):
        points = _candidates(segment, a, b, divisions)
        candidates += len(points) - 1
        if len(segment.coefficients) > 2 and divisions < b.master - a.master:
            full_grid = False
        for edge in _chords(segment, points, rate, scale, limits.max_position_error):
            if motor.max_rpm is None or abs(edge.velocity) <= motor.max_rpm:
                outgoing[edge.left.master].append(edge)
                segments[edge.left.master] = segment

    @cache
    def valid(edge):
        dy, dv = _errors(segments[edge.left.master], edge, rate * scale)
        return dy <= limits.max_position_error and dv <= limits.max_velocity_error

    start = sync[0].first
    remaining, bounds = _lower_bounds(outgoing, anchors.points, start)
    path = None
    if bounds and sum(bounds) < max_points:
        path = _shortest_cycle(outgoing, start, cycle, limits, max_points, valid, remaining)
    if path is None:
        return Result("infeasible" if full_grid else "grid_exhausted",
                      "No admissible cycle on this grid within budget", None, candidates, full_grid, bounds)
    result = replace(anchors, points=(*path, anchors.points[-1]))
    if limits.violations(measure(result, design, motor=motor), motor):
        raise ArithmeticError("Reconstructed path disagrees with the cyclic diagnostics")
    return Result("feasible", "Minimum on candidate grid", result, candidates, full_grid, bounds)
