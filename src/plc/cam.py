# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Deterministic coordinate-cam CSV exchange and constant-master-speed analysis."""
from dataclasses import dataclass, replace
from fractions import Fraction
from heapq import heapify, heappop, heappush
from math import isfinite, ulp
import re


MAX_COORDINATE_POINTS = 16_384
RD77GF_COORDINATE_POINTS = 65_535


@dataclass(frozen=True)
class Point:
    master: int
    position: int


@dataclass(frozen=True)
class CamTable:
    points: tuple[Point, ...]
    header: tuple[bytes, ...]
    footer: bytes
    newline: bytes = b"\r\n"
    terminated: bool = True
    original_lines: tuple[bytes, ...] = ()
    preamble: bytes = b""
    point_limit: int = MAX_COORDINATE_POINTS

    @property
    def pulse_stroke(self):
        """Explicit travel in a parsed RD77 pulse export, absent in a plain table."""
        return int(self.footer.split(self.newline)[1].split(b",")[0]) if self.preamble else None

    def _validate_csv(self):
        _validate_points(self.points, self.point_limit)
        if self.preamble:
            fields = self.footer.split(self.newline)
            if (len(fields) != 3 or fields[-1] != b"EOF"
                    or any(not re.fullmatch(rb"[0-9]{1,12},0x03", row) for row in fields[:2])):
                raise ValueError("Invalid RD77 coordinate cam pulse units or trailer")
            cycle, stroke = (int(row.split(b",")[0]) for row in fields[:2])
            if self.points[-1].master != cycle or any(abs(p.position) > stroke for p in self.points):
                raise ValueError("Coordinates disagree with the stored cycle length or stroke")

    def export(self):
        self._validate_csv()
        if len(self.header) != 5:
            raise ValueError("CSV export requires a coordinate CSV header")
        lines = tuple(str(value).encode("ascii") for point in self.points for value in (point.master, point.position))
        if self.original_lines and tuple(map(int, lines)) == tuple(map(int, self.original_lines)):
            count, lines = self.header[2], self.original_lines
        else:
            count = str(len(self.points)).encode("ascii")
        prefix = (self.preamble,) if self.preamble else ()
        return self.newline.join((*prefix, *self.header[:2], count, *self.header[3:], *lines, self.footer,
                                  *((b"",) if self.terminated else ())))


def _validate_points(points, limit=MAX_COORDINATE_POINTS):
    if not 2 <= len(points) <= limit or points[0].master != 0:
        raise ValueError(f"A coordinate cam needs 2..{limit} points starting at master coordinate zero")
    if any(type(v) is not int or not -(2 ** 31) <= v < 2 ** 31
           for point in points for v in (point.master, point.position)):
        raise ValueError("Coordinate cam points must fit signed 32-bit integers")
    if any(right.master <= left.master for left, right in zip(points, points[1:])):
        raise ValueError("Cam master coordinates must increase strictly")


def parse_csv(raw):
    """Read the observed native coordinate table type 101, preserving opaque fields."""
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    parts = raw.split(newline)
    terminated = parts[-1] == b""
    if terminated:
        parts.pop()
    # Simple Motion wraps the same type 101 rows in an editor header and
    # explicit cycle/stroke lines for the RD77 pulse-coordinate export.
    preamble = b""
    if parts and parts[0].startswith(b"[HEADER]"):
        preamble = parts.pop(0)
        if not re.fullmatch(rb"\[HEADER\],0x0101,0x0000,0{804},[0-9]+,0,0", preamble):
            raise ValueError("Unrecognized RD77 coordinate cam header")
        footer = newline.join(parts[-3:])
        del parts[-3:]
    else:
        if not parts or not re.fullmatch(rb"[+-]?[0-9]{1,12}\.[0-9]{1,12}", parts[-1]):
            raise ValueError("Unrecognized native coordinate cam CSV")
        footer = parts.pop()
    if (len(parts) < 9 or parts[1] != b"101"
            or any(re.fullmatch(rb"[+-]?[0-9]{1,12}", field) is None for field in parts)):
        raise ValueError("Unrecognized native coordinate cam CSV")
    if len(parts) != 5 + 2 * int(parts[2]):
        raise ValueError("Cam point count does not match the coordinate rows")
    coords = tuple(parts[5:])
    points = tuple(Point(int(x), int(y)) for x, y in zip(coords[::2], coords[1::2]))
    limit = RD77GF_COORDINATE_POINTS if preamble else MAX_COORDINATE_POINTS
    table = CamTable(points, tuple(parts[:5]), footer, newline, terminated, coords, preamble, limit)
    table._validate_csv()
    return table


@dataclass(frozen=True)
class Segment:
    first: int
    last: int
    coefficients: tuple[float, ...]

    def evaluate(self, u, order=0):
        """Derivatives are per native master coordinate, before time conversion."""
        return _value(_derivative(self.coefficients, order), u) / (self.last - self.first) ** order


@dataclass(frozen=True)
class Sync:
    first: int
    last: int
    ratio: float


@dataclass(frozen=True)
class Motor:
    master_rpm: float
    position_units_per_load_rev: float
    motor_to_load_ratio: float
    max_rpm: float | None = None
    max_accel_rpm_s: float | None = None
    max_decel_rpm_s: float | None = None
    max_jerk_rpm_s2: float | None = None

    def __post_init__(self):
        for name, value in vars(self).items():
            if value is None and name.startswith("max_"):
                continue
            if type(value) not in {int, float} or not isfinite(value) or not 1e-12 <= value <= 1e12:
                raise ValueError(f"{name} must be a finite positive number in 1e-12..1e12")

    @property
    def limits(self):
        return {k: v for k, v in vars(self).items() if k.startswith("max_") and v is not None}


def linear_segments(table):
    _validate_points(table.points, table.point_limit)
    return tuple(Segment(a.master, b.master, (a.position, b.position - a.position))
                 for a, b in zip(table.points, table.points[1:]))


def _derivative(coefficients, order=1):
    for _ in range(order):
        coefficients = tuple(i * c for i, c in enumerate(coefficients) if i)
    return coefficients


def _value(coefficients, x):
    result = 0.0
    for c in reversed(coefficients):
        result = result * x + c
    return result


def _roots(coefficients, low, high):
    """Isolate real roots on a closed interval using derivative critical points."""
    while coefficients and coefficients[-1] == 0:
        coefficients = coefficients[:-1]
    if len(coefficients) < 2:
        return ()
    if len(coefficients) == 2:
        root = -coefficients[0] / coefficients[1]
        return (root,) if low < root < high else ()
    bounds = (low, *_roots(_derivative(coefficients), low, high), high)
    # Retain critical points too. Extra evaluation points cannot exceed the
    # actual extrema and also capture multiple roots without a zero tolerance.
    roots = list(bounds[1:-1])
    for left, right in zip(bounds, bounds[1:]):
        sign, opposite = _value(coefficients, left), _value(coefficients, right)
        if (sign < 0 < opposite) or (opposite < 0 < sign):
            for _ in range(52):
                mid = (left + right) / 2
                y = _value(coefficients, mid)
                if y == 0:
                    left = right = mid
                    break
                if (y < 0) == (sign < 0):
                    left = mid
                else:
                    right = mid
            roots.append((left + right) / 2)
    return tuple(sorted(set(roots)))


def _extrema(segment, order, low=0.0, high=1.0):
    candidates = (low, *_roots(_derivative(segment.coefficients, order + 1), low, high), high)
    return tuple((segment.evaluate(u, order), segment.first + (segment.last - segment.first) * u)
                 for u in candidates)


def _sync_windows(sync, cycle):
    windows = sorted(sync, key=lambda item: (item.first, item.last))
    for i, item in enumerate(windows):
        if (type(item.first) is not int or type(item.last) is not int or not 0 <= item.first < item.last <= cycle
                or type(item.ratio) not in {int, float} or not isfinite(item.ratio)
                or (i and windows[i - 1].last > item.first)):
            raise ValueError("Synchronization windows must be disjoint, ordered within the cam cycle")
    return windows


def _roundoff(segment, order):
    scale = sum(abs(value) for value in _derivative(segment.coefficients, order))
    return 32 * ulp(scale) / (segment.last - segment.first) ** order


def _scales(cycle, motor):
    if motor is None:
        return 1.0, 1.0
    return cycle * motor.master_rpm / 60, 60 * motor.motor_to_load_ratio / motor.position_units_per_load_rev


def analyze(segments, *, motor=None, sync=(), cycle_advance=0, tolerance=1e-8, _tick=None):
    """Report one-sided derivatives, periodic jumps and extrema on each smooth interval.

    Model coordinates are native master/position units. Motor conversion assumes
    constant master RPM, known load units/revolution and motor turns/load turn.
    """
    if not segments or segments[0].first != 0:
        raise ValueError("Expected cam segments starting at zero")
    if any(s.last <= s.first for s in segments) or any(a.last != b.first for a, b in zip(segments, segments[1:])):
        raise ValueError("Cam segment domains must be contiguous and increasing")
    if (type(tolerance) not in {float, int} or not isfinite(tolerance) or tolerance < 0
            or type(cycle_advance) not in {float, int} or not isfinite(cycle_advance)):
        raise ValueError("Invalid continuity tolerance or cycle advance")
    cycle = segments[-1].last
    master_rate, scale = _scales(cycle, motor)
    units = ("position_units", "rpm", "rpm/s", "rpm/s²") if motor else (
        "position_units", "position_units/master_unit", "position_units/master_unit²", "position_units/master_unit³")
    factors = (1.0, scale * master_rate, scale * master_rate ** 2, scale * master_rate ** 3)
    names = ("position", "velocity", "acceleration", "jerk")

    def scan():
        for segment in segments:
            if _tick:
                _tick()
            yield segment

    peaks = {}
    for order, name in enumerate(names):
        pairs = (pair for segment in scan() for pair in _extrema(segment, order))
        value, master = max(pairs, key=lambda pair: abs(pair[0]))
        peaks[name] = dict(value=value * factors[order], master=master, unit=units[order])
    joins = (*zip(segments, segments[1:]), (segments[-1], segments[0]))
    jumps, closure = [], None
    for index, (left, right) in enumerate(joins):
        if _tick:
            _tick()
        periodic = index == len(joins) - 1
        delta = [right.evaluate(0, order) - left.evaluate(1, order) for order in range(3)]
        if periodic:
            delta[0] += cycle_advance
        # Compare against numerical error in the two one-sided values, without
        # hiding a small slope discontinuity by comparing it to a large position.
        failed = [f"C{order}" for order, actual in enumerate(delta)
                  if abs(actual) > tolerance * (1.0 if order == 0 else max(abs(left.evaluate(1, order)),
                                                    abs(right.evaluate(0, order))))
                  + _roundoff(left, order) + _roundoff(right, order)]
        row = dict(master=left.last, angle_deg=360 * left.last / cycle, periodic=periodic,
                   position=delta[0], velocity=delta[1] * factors[1], acceleration=delta[2] * factors[2],
                   failed=failed)
        if periodic:
            closure = row
        if failed:
            jumps.append(row)
    sync_checks = []
    windows = iter(_sync_windows(sync, cycle))
    segment_index = 0
    for window in windows:
        while segments[segment_index].last <= window.first:
            segment_index += 1
        deviation = 0.0
        while segment_index < len(segments):
            if _tick:
                _tick()
            segment = segments[segment_index]
            width = segment.last - segment.first
            lo, hi = max(segment.first, window.first), min(segment.last, window.last)
            for value, _ in _extrema(segment, 1, (lo - segment.first) / width, (hi - segment.first) / width):
                deviation = max(deviation, abs(value - window.ratio))
            if segment.last >= window.last:
                break
            segment_index += 1
        sync_checks.append(dict(first=window.first, last=window.last, ratio=window.ratio,
                                maximum_deviation=deviation, passed=deviation <= tolerance))
    exceedances = []
    if motor and motor.limits:
        acceleration, deceleration = 0.0, 0.0
        for segment in scan():
            bounds = sorted({0.0, 1.0, *_roots(_derivative(segment.coefficients), 0.0, 1.0)})
            for lo, hi in zip(bounds, bounds[1:]):
                direction = -1 if segment.evaluate((lo + hi) / 2, 1) < 0 else 1
                for value, _ in _extrema(segment, 2, lo, hi):
                    rate = value * factors[2] * direction
                    acceleration, deceleration = max(acceleration, rate), max(deceleration, -rate)
        for name, actual, limit in (
            ("motor_speed", abs(peaks["velocity"]["value"]), motor.max_rpm),
            ("motor_acceleration", acceleration, motor.max_accel_rpm_s),
            ("motor_deceleration", deceleration, motor.max_decel_rpm_s),
            ("motor_jerk", abs(peaks["jerk"]["value"]), motor.max_jerk_rpm_s2),
        ):
            if limit is not None and actual > limit:
                exceedances.append(dict(code=name, actual=actual, limit=limit))
    continuity = {f"C{i}": not any(any(int(failure[1]) <= i for failure in row["failed"])
                                    for row in jumps) for i in range(3)}
    impulses = []
    if not continuity["C0"]:
        impulses.append("position_jump")
    if not continuity["C1"]:
        impulses.append("acceleration_impulse")
    if not continuity["C2"]:
        impulses.append("jerk_impulse")
    return dict(cycle=cycle, cycle_advance=cycle_advance, peaks=peaks, continuity=continuity,
                jumps=jumps, closure=closure, synchronization=sync_checks, impulses=impulses,
                motor_limits_checked=bool(motor and motor.limits),
                motor_limits=motor.limits if motor else {}, exceedances=exceedances)


@dataclass(frozen=True)
class _Interval:
    left: Point
    right: Point
    velocity: float
    duration: float


def _interval(left, right, rate, scale):
    width = right.master - left.master
    return _Interval(left, right, (right.position - left.position) / width * rate * scale, width / rate)


def _acceleration(left, right):
    return 2 * (right.velocity - left.velocity) / (left.duration + right.duration)


def _directional_rates(left, right):
    # A reversal includes braking to rest and speeding up in the other direction.
    rate = _acceleration(left, right)
    return (abs(rate) if rate * right.velocity > 0 else 0.0,
            abs(rate) if rate * left.velocity < 0 else 0.0)


def _jerk(first, second, third):
    # Six times the third divided difference of position, including unequal steps.
    return 3 * (_acceleration(second, third) - _acceleration(first, second)) / (
        first.duration + second.duration + third.duration)


def sampled_dynamics(table, *, motor=None):
    """Cyclic divided differences, assuming the same advance on each cycle.

    These estimates do not resolve impulses in a piecewise linear model.
    Check position closure separately with analyze and the intended advance.
    """
    _validate_points(table.points, table.point_limit)
    cycle = table.points[-1].master
    rate, scale = _scales(cycle, motor)
    spans = [_interval(a, b, rate, scale) for a, b in zip(table.points, table.points[1:])]
    return _sampled_metrics(spans, motor)


def _sampled_metrics(spans, motor):
    jumps = [right.velocity - spans[i - 1].velocity for i, right in enumerate(spans)]
    acceleration = [_acceleration(spans[i - 1], right) for i, right in enumerate(spans)]
    rates = [_directional_rates(spans[i - 1], right) for i, right in enumerate(spans)]
    jerk = [_jerk(spans[(i - 2) % len(spans)], spans[i - 1], right) for i, right in enumerate(spans)]
    return {
        "peak_velocity": max(abs(span.velocity) for span in spans),
        "max_velocity_jump": max(map(abs, jumps)),
        "peak_acceleration_estimate": max(map(abs, acceleration)),
        "peak_speedup_estimate": max(a for a, _ in rates),
        "peak_slowdown_estimate": max(d for _, d in rates),
        "peak_jerk_estimate": max(map(abs, jerk)),
        "seam_velocity_jump": jumps[0],
        "seam_acceleration_estimate": acceleration[0],
        "seam_jerk_estimate": jerk[0],
        "max_acceleration_change": max(abs(value - acceleration[i - 1])
                                       for i, value in enumerate(acceleration)),
        "velocity_unit": "rpm" if motor else "position_units/master_unit",
        "acceleration_unit": "rpm/s" if motor else "position_units/master_unit²",
        "jerk_unit": "rpm/s²" if motor else "position_units/master_unit³",
        "acceleration_method": "finite_difference_between_interval_midpoints",
        "jerk_method": "six_times_third_divided_difference_of_position",
    }


def _quintic(a, b, left_slope, right_slope):
    width = b.master - a.master
    v0, v1 = left_slope * width, right_slope * width
    dy = b.position - a.position
    return Segment(a.master, b.master, (a.position, v0, 0.0,
                   10 * dy - 6 * v0 - 4 * v1, -15 * dy + 8 * v0 + 7 * v1, 6 * dy - 3 * v0 - 3 * v1))


def _interval_counts(points, linear, subdivisions, point_count, point_limit):
    capacities = [1 if i in linear else b.master - a.master
                  for i, (a, b) in enumerate(zip(points, points[1:]))]
    if point_count is None:
        return [min(width, subdivisions) for width in capacities]
    maximum = min(point_limit, sum(capacities) + 1)
    if type(point_count) is not int or not len(points) <= point_count <= maximum:
        raise ValueError(f"point_count must be an integer in {len(points)}..{maximum} with these anchors and synchronization spans")
    counts = [1] * len(capacities)
    available = [(1, i) for i, width in enumerate(capacities) if width > 1]
    heapify(available)
    for _ in range(point_count - len(points)):
        count, i = heappop(available)
        counts[i] = count + 1
        if counts[i] < capacities[i]:
            heappush(available, (counts[i], i))
    return counts


class ClosureError(ValueError):
    """Locked synchronization windows conflict at the cycle boundary."""


def _validate_advance(cycle_advance):
    if type(cycle_advance) is not int or abs(cycle_advance) >= 2 ** 32:
        raise ValueError("cycle_advance must be an integer in native position units")


def adjust(table, *, sync=(), cycle_advance=0, subdivisions=None, point_count=None):
    """Keep input anchors and construct minimum-integrated-squared-jerk transitions.

    Every anchor has zero design acceleration. Synchronization windows use
    exact integer-coordinate linear spans and fix their boundary slopes.
    The returned polynomial design and quantized table have separate analyses.
    """
    _validate_points(table.points, table.point_limit)
    if subdivisions is not None and point_count is not None:
        raise ValueError("Specify point_count or subdivisions")
    if subdivisions is None:
        subdivisions = 16
    if type(subdivisions) is not int or not 2 <= subdivisions <= 256:
        raise ValueError("subdivisions must be an integer in 2..256")
    _validate_advance(cycle_advance)
    points = list(table.points)
    cycle = points[-1].master
    windows = _sync_windows(sync, cycle)
    indices = {point.master: i for i, point in enumerate(points)}
    slopes = {}
    locked = set()
    linear = set()
    for window in windows:
        if window.first not in indices or window.last not in indices:
            raise ValueError("Synchronization endpoints must be existing table coordinates")
        first, last = indices[window.first], indices[window.last]
        ratio = Fraction(str(window.ratio))
        for i in range(first, last + 1):
            if (points[i].position - points[first].position != ratio * (points[i].master - window.first)
                    or (i in slopes and slopes[i] != ratio)):
                raise ValueError("Synchronization slope cannot be preserved exactly on the selected anchors")
            slopes[i] = ratio
            locked.add(i)
        linear.update(range(first, last))
    end = len(points) - 1
    if points[-1].position - points[0].position != cycle_advance:
        if end not in locked:
            points[-1] = Point(cycle, points[0].position + cycle_advance)
        elif 0 not in locked:
            points[0] = Point(0, points[-1].position - cycle_advance)
        else:
            raise ClosureError("Locked synchronization endpoints prevent periodic position closure")
    _validate_points(points, table.point_limit)
    if 0 in slopes and end in slopes and slopes[0] != slopes[end]:
        raise ClosureError("Locked synchronization endpoints prevent periodic velocity closure")
    slopes[0] = slopes[end] = slopes.get(0, slopes.get(end, 0))
    counts = _interval_counts(points, linear, subdivisions, point_count, table.point_limit)
    if sum(counts) + 1 > table.point_limit:
        raise ValueError(f"Adjusted cam exceeds the {table.point_limit}-point coordinate limit")
    design, output = [], [points[0]]
    for i, (a, b) in enumerate(zip(points, points[1:])):
        segment = (Segment(a.master, b.master, (a.position, b.position - a.position)) if i in linear
                   else _quintic(a, b, float(slopes.get(i, 0)), float(slopes.get(i + 1, 0))))
        design.append(segment)
        width = b.master - a.master
        count = counts[i]
        for step in range(1, count):
            master = a.master + width * step // count
            output.append(Point(master, round(segment.evaluate((master - a.master) / width))))
        output.append(b)
    _validate_points(output, table.point_limit)
    return replace(table, points=tuple(output), original_lines=()), tuple(design)


def diagnostic_svg(segments, *, motor=None):
    """Generate a standalone plot of position, velocity and acceleration."""
    cycle = segments[-1].last
    rate, scale = _scales(cycle, motor)
    curves = (("Position", "position units", 1.0, "#075985"),
              ("Velocity", "rpm" if motor else "position units/master unit", scale * rate, "#7e22ce"),
              ("Acceleration", "rpm/s" if motor else "position units/master unit²", scale * rate ** 2, "#9a3412"))
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="800" height="660" viewBox="0 0 800 660" role="img">',
           '<title>Cam position, velocity and acceleration over one master revolution</title>',
           '<rect width="800" height="660" fill="white"/>',
           '<g font-family="sans-serif" font-size="13" fill="#172554">']
    for order, (label, unit, factor, color) in enumerate(curves):
        extrema = [(value * factor, x) for segment in segments for value, x in _extrema(segment, order)]
        low = min(value for value, _ in extrema)
        high = max(value for value, _ in extrema)
        top = 40 + 205 * order
        svg.extend((f'<text x="80" y="{top - 12}">{label} ({unit})</text>',
                    f'<rect x="80" y="{top}" width="690" height="155" fill="#f8fafc" stroke="#94a3b8"/>',
                    f'<text x="8" y="{top + 10}">{high:.5g}</text>',
                    f'<text x="8" y="{top + 155}">{low:.5g}</text>'))
        samples = max(1, min(32, 4096 // len(segments)))
        coords = []
        for segment in segments:
            for i in range(samples + 1):
                u = i / samples
                x = 80 + 690 * (segment.first + (segment.last - segment.first) * u) / cycle
                value = segment.evaluate(u, order) * factor
                y = top + 155 * (high - value) / (high - low) if high > low else top + 77.5
                coords.append(f"{x:.2f},{y:.2f}")
        svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{" ".join(coords)}"/>')
    for i in range(5):
        svg.append(f'<text x="{80 + 690 * i / 4}" y="635" text-anchor="middle">{90 * i}°</text>')
    svg.append('</g></svg>')
    return "\n".join(svg) + "\n"
