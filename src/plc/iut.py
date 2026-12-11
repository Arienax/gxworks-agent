# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Motion data items shared by QD77MS and RD77GF4 projects."""

from dataclasses import dataclass
from math import cos, isfinite, pi, sin
import re
from struct import pack, pack_into, unpack_from

from .cam import CamTable, MAX_COORDINATE_POINTS, Point, Segment, _validate_points

AXIS_COUNTS = {"QD77MS2": 2, "QD77MS4": 4, "QD77MS16": 16, "RD77GF4": 4}
_AXIS_NAME = re.compile(r"99999\\9000\\([1-9][0-9]*)\\1000")
_CAM_NAME = re.compile(r"99999\\7000\\([1-9][0-9]*)")
_TRAILER = bytes.fromhex("1c00000004000000000000001000000004000000000000000400000000000000")
_CAM_POINTS = 33285
_STROKE_INTERVAL_START = 169
_STROKE_INTERVAL_WIDTH = 90
_STROKE_INTERVAL_END = 32659
_STROKE_RATIO_SCALE = 10_000_000


@dataclass(frozen=True)
class Axis:
    number: int
    unit_code: int
    unit_multiplier: int
    pulses_per_revolution: int
    travel_per_revolution_raw: int
    speed_limit_raw: int


@dataclass(frozen=True)
class StrokeInterval:
    first_degrees: float
    last_degrees: float
    end_percent: float
    curve_code: int
    curve_start: float
    curve_end: float


@dataclass(frozen=True)
class MotionCam:
    number: int
    method_code: int
    resolution: int
    master_unit_code: int
    cycle_length: float
    output_unit_code: int
    stroke: float
    points: tuple[tuple[float, float], ...]
    stroke_intervals: tuple[StrokeInterval, ...] = ()

    def diagnostic_segments(self):
        if self.method_code == 3:
            if len(self.points) < 2 or self.points[-1][0] != self.cycle_length:
                raise ValueError("The coordinate cam does not span its configured cycle")
            return "linear_coordinate_table", _linear_segments(self.points)
        if self.method_code == 1:
            segments = _stroke_segments(self.stroke_intervals)
            return "standard_stroke_curve", segments
        # The stored stroke table starts one sample into a 0..360 degree cycle.
        # Its initial stroke is zero in the native stroke ratio representation.
        return "linear_stroke_table", _linear_segments(((0.0, 0.0), *self.points))

    def coordinate_table(self):
        if self.method_code != 3:
            raise ValueError("Project adjustment requires a coordinate cam (IUT method 3)")
        if any(not value.is_integer() for pair in self.points for value in pair):
            raise ValueError("The coordinate cam contains fractional project values")
        points = tuple(Point(int(x), int(y)) for x, y in self.points)
        _validate_points(points)
        return CamTable(points, (), b"")


@dataclass(frozen=True)
class Motion:
    model: str
    axes: tuple[Axis, ...]
    cams: tuple[MotionCam, ...]

    def select_cam(self, number=None):
        if number is None and len(self.cams) == 1:
            return self.cams[0]
        for item in self.cams:
            if type(number) is int and item.number == number:
                return item
        raise ValueError(f"Select a cam number from {[item.number for item in self.cams]}")


@dataclass(frozen=True)
class _Record:
    start: int
    payload: int
    end: int


def _uint(raw, offset, limit):
    if offset < 0 or offset + 4 > limit:
        raise ValueError("Truncated IUT integer")
    return unpack_from("<I", raw, offset)[0]


def _text(raw, offset, limit):
    count = _uint(raw, offset, limit)
    start = offset + 4
    end = start + 2 * count
    if not 1 <= count <= 1024 or end > limit or raw[end - 2:end] != b"\0\0":
        raise ValueError("Invalid IUT string length or terminator")
    return raw[start:end - 2].decode("utf-16le"), end


def _identity(raw):
    if not raw.startswith(b"\x01\x00\x00\x00\x00\x00"):
        raise ValueError("Unrecognized motion IUT header")
    return _text(raw, 6, len(raw))


def motion_identity(raw):
    """Return the model and instance string stored in the IUT header."""
    return _identity(raw)[0]


def _directory(raw):
    limit = len(raw)
    identity, end = _identity(raw)
    model, model_end = _text(raw, end + 78, limit)
    if model not in AXIS_COUNTS or not identity.startswith(model + "_"):
        raise ValueError("Unrecognized motion IUT module identity")
    outer_size, inner_size = end + 48, model_end + 6
    count_at = inner_size + 4
    count = _uint(raw, count_at, limit)
    if (_uint(raw, outer_size, limit) != limit - outer_size - 4
            or _uint(raw, inner_size, limit) != limit - inner_size - 36
            or not 0 < count <= 20000):
        raise ValueError("Invalid IUT envelope size or record count")
    cursor = count_at + 4
    records = {}
    for _ in range(count):
        end = cursor + 4 + _uint(raw, cursor, limit)
        if end > limit:
            raise ValueError("Truncated IUT record")
        name, name_end = _text(raw, cursor + 4, end)
        repeated, body = _text(raw, name_end + 48, end)
        length = _uint(raw, body + 8, end)
        if name in records or name != repeated or body + 12 + length != end:
            raise ValueError("Invalid IUT record identity or payload size")
        records[name] = _Record(cursor, body + 12, end)
        cursor = end
    if raw[cursor:] != _TRAILER:
        raise ValueError("Unrecognized motion IUT trailer")
    return model, (outer_size, inner_size), records


def _axis(number, data):
    if len(data) != 300:
        raise ValueError("Unrecognized IUT axis parameter record size")
    unit, multiplier, pulses, travel = unpack_from("<HHII", data)
    speed = unpack_from("<I", data, 20)[0]
    return Axis(number, unit, multiplier, pulses, travel, speed)


def _linear_segments(points):
    if any(right[0] <= left[0] for left, right in zip(points, points[1:])):
        raise ValueError("Cam master coordinates must increase strictly")
    return tuple(Segment(x0, x1, (y0, y1 - y0)) for (x0, y0), (x1, y1) in zip(points, points[1:]))


def _stroke_intervals(data, cycle):
    intervals = []
    previous = 0.0
    for offset in range(_STROKE_INTERVAL_START, _STROKE_INTERVAL_END, _STROKE_INTERVAL_WIDTH):
        end, percent, curve_code, u0, u1, start, actual_end = unpack_from("<ddHdddd", data, offset)
        if curve_code == 0:
            break
        if (not all(map(isfinite, (start, end, actual_end, percent, u0, u1)))
                or not 0 <= u0 < u1 <= 1
                or not previous == start < actual_end <= cycle
                or end != (0 if actual_end == cycle else actual_end)):
            raise ValueError("Invalid IUT standard cam interval")
        intervals.append(StrokeInterval(start, actual_end, percent, curve_code, u0, u1))
        previous = actual_end
        if previous == cycle:
            break
    if not intervals or previous != cycle:
        raise ValueError("IUT standard cam intervals do not span the configured cycle")
    return tuple(intervals)


def _easing(code, u):
    if code == 1:
        return u, 1.0, 0.0
    if code == 2:
        if u < 0.5:
            return 2 * u * u, 4 * u, 4.0
        return 1 - 2 * (1 - u) ** 2, 4 * (1 - u), -4.0
    if code == 4:
        return (1 - cos(pi * u)) / 2, pi * sin(pi * u) / 2, pi ** 2 * cos(pi * u) / 2
    raise ValueError(f"Standard cam curve code {code} has no kinematic model")


def _stroke_segments(intervals):
    segments = []
    position = 0.0
    previous = 0.0
    for item in intervals:
        u0, u1, code = item.curve_start, item.curve_end, item.curve_code
        origin, _, _ = _easing(code, u0)
        travel = item.end_percent - position
        span = _easing(code, u1)[0] - origin
        if span <= 0:
            raise ValueError("Standard cam interval has no resolvable curve span")
        gain = travel / span
        width = (item.last_degrees - item.first_degrees) / (u1 - u0)
        if code == 4:
            # Fit position and its first two derivatives at both ends of
            # each short interval to use the shared polynomial diagnostics.
            count = 16
            bounds = [u0 + (u1 - u0) * i / count for i in range(count)] + [u1]
        elif code == 2 and u0 < 0.5 < u1:
            bounds = [u0, 0.5, u1]
        else:
            bounds = [u0, u1]
        for left, right in zip(bounds, bounds[1:]):
            last = item.last_degrees if right == u1 else item.first_degrees + (right - u0) * width
            a, da, aa = _easing(code, left)
            b, db, ab = _easing(code, right)
            step = right - left
            y0 = position + gain * (a - origin)
            if code == 4:
                c1 = gain * da * step
                c2 = gain * aa * step ** 2 / 2
                gap = gain * (b - a) - c1 - c2
                slope_gap = gain * db * step - c1 - 2 * c2
                curvature_gap = gain * ab * step ** 2 - 2 * c2
                coefficients = (y0, c1, c2, 10 * gap - 4 * slope_gap + curvature_gap / 2,
                                -15 * gap + 7 * slope_gap - curvature_gap,
                                6 * gap - 3 * slope_gap + curvature_gap / 2)
            else:
                _, _, curvature = _easing(code, (left + right) / 2)
                coefficients = (y0, gain * da * step, gain * curvature * step ** 2 / 2)
            segments.append(Segment(previous, last, coefficients))
            previous = last
        position = item.end_percent
    return tuple(segments)


def _cam(number, data):
    if len(data) < _CAM_POINTS:
        raise ValueError("Truncated IUT cam header")
    stored_number, resolution, method = unpack_from("<HII", data, 35)
    master_unit, cycle, output_unit, stroke, count = unpack_from("<HdHdI", data, 33261)
    if (stored_number != number or method not in (1, 2, 3, 4) or not 1 <= resolution <= MAX_COORDINATE_POINTS
            or count > MAX_COORDINATE_POINTS or _CAM_POINTS + 16 * count > len(data)
            or not isfinite(cycle) or cycle <= 0 or not isfinite(stroke) or stroke < 0
            or (method == 1 and count != 0)
            or (method != 1 and (count != resolution or count < 2))):
        raise ValueError("Invalid IUT cam number, method, resolution or point count")
    points = tuple(unpack_from("<dd", data, _CAM_POINTS + 16 * ordinal) for ordinal in range(count))
    if any(not isfinite(value) for pair in points for value in pair):
        raise ValueError("Non-finite IUT cam point")
    intervals = _stroke_intervals(data, cycle) if method == 1 else ()
    if method in (2, 4):
        if points[0][0] <= 0 or points[-1][0] != cycle:
            raise ValueError("IUT stroke table does not span its configured cycle")
        points = tuple((master, ratio / _STROKE_RATIO_SCALE) for master, ratio in points)
    return MotionCam(number, method, resolution, master_unit, cycle, output_unit, stroke, points, intervals)


def read_motion_iut(raw):
    model, _, records = _directory(raw)
    axes, cams = [], []
    for name, record in records.items():
        if match := _AXIS_NAME.fullmatch(name):
            axis_key = int(match[1])
            if axis_key % 10000:
                raise ValueError("Invalid IUT axis index")
            axes.append(_axis(axis_key // 10000, raw[record.payload:record.end]))
        elif match := _CAM_NAME.fullmatch(name):
            cams.append(_cam(int(match[1]), raw[record.payload:record.end]))
    axes.sort(key=lambda item: item.number)
    if [item.number for item in axes] != list(range(1, AXIS_COUNTS[model] + 1)):
        raise ValueError("IUT axis records do not match the module axis count")
    return Motion(model, tuple(axes), tuple(sorted(cams, key=lambda item: item.number)))


def replace_coordinate_cam(raw, number, table):
    """Replace paired doubles in an existing coordinate cam and retain its editor settings."""
    _validate_points(table.points)
    motion = read_motion_iut(raw)
    old = motion.select_cam(number)
    original_points = old.coordinate_table().points
    _, size_offsets, records = _directory(raw)
    record = records[f"99999\\7000\\{number}"]
    if motion.model == "RD77GF4":
        editor_size = record.end - record.payload - _CAM_POINTS - 16 * len(original_points)
        if (old.master_unit_code, old.output_unit_code, editor_size) != (3, 3, 1704):
            raise ValueError("Unverified RD77GF4 coordinate cam units or editor layout")
    if table.points[-1].master != old.cycle_length or any(abs(p.position) > old.stroke for p in table.points):
        raise ValueError("Updated cam exceeds the stored cycle length or stroke")
    total = sum(item.resolution * (8 if item.method_code == 3 else 4) for item in motion.cams)
    total += 8 * (len(table.points) - len(original_points))
    if total > 262144:
        raise ValueError("Updated cam exceeds the module's 262144-byte cam storage")
    if table.points == original_points:
        return raw
    prefix = bytearray(raw[:record.payload + _CAM_POINTS])
    count = len(table.points)
    delta = 16 * (count - len(original_points))
    for offset in (*size_offsets, record.start, record.payload - 4):
        pack_into("<I", prefix, offset, _uint(raw, offset, len(raw)) + delta)
    for offset in (37, 33281):
        pack_into("<I", prefix, record.payload + offset, count)
    points = b"".join(pack("<dd", point.master, point.position) for point in table.points)
    result = bytes(prefix) + points + raw[record.payload + _CAM_POINTS + 16 * len(original_points):]
    saved = read_motion_iut(result)
    if saved.select_cam(number).coordinate_table().points != table.points:
        raise ValueError("IUT coordinate cam readback differs from the requested points")
    return result


def replace_pulse_axis(raw, number, *, pulses_per_revolution=None, travel_per_revolution=None, speed_limit=None):
    """Edit Pr.2, Pr.3 and Pr.8 in a pulse-unit QD77MS axis record."""
    motion = read_motion_iut(raw)
    if not motion.model.startswith("QD77MS") or type(number) is not int or not 1 <= number <= len(motion.axes):
        raise ValueError("Select an existing QD77MS axis")
    axis = motion.axes[number - 1]
    if axis.unit_code != 3 or axis.unit_multiplier != 1:
        raise ValueError("Axis rewriting requires pulse units and a ×1 multiplier")
    return _replace_axis(raw, axis, pulses_per_revolution, travel_per_revolution, speed_limit)


def replace_rd77_axis(raw, number, *, pulses_per_revolution=None, travel_per_revolution=None, speed_limit=None):
    """Edit raw Pr.2, Pr.3 and Pr.8 values in a millimeter-unit RD77GF4 axis."""
    motion = read_motion_iut(raw)
    if motion.model != "RD77GF4" or type(number) is not int or not 1 <= number <= len(motion.axes):
        raise ValueError("Select an existing RD77GF4 axis")
    axis = motion.axes[number - 1]
    if axis.unit_code != 0 or axis.unit_multiplier != 1:
        raise ValueError("RD77GF4 axis rewriting requires millimeter units and a ×1 multiplier")
    return _replace_axis(raw, axis, pulses_per_revolution, travel_per_revolution, speed_limit)


def _replace_axis(raw, axis, pulses_per_revolution, travel_per_revolution, speed_limit):
    edits = ((4, pulses_per_revolution), (8, travel_per_revolution), (20, speed_limit))
    if not any(value is not None for _, value in edits):
        raise ValueError("Provide an axis parameter to update")
    if any(type(value) is not int or not 1 <= value <= 2147483647 for _, value in edits if value is not None):
        raise ValueError("Axis parameters must be positive signed 32-bit integers")
    _, _, records = _directory(raw)
    record = records[f"99999\\9000\\{10000 * axis.number}\\1000"]
    result = bytearray(raw)
    for offset, value in edits:
        if value is not None:
            pack_into("<I", result, record.payload + offset, value)
    expected = (
        axis.pulses_per_revolution if pulses_per_revolution is None else pulses_per_revolution,
        axis.travel_per_revolution_raw if travel_per_revolution is None else travel_per_revolution,
        axis.speed_limit_raw if speed_limit is None else speed_limit,
    )
    saved = _axis(axis.number, result[record.payload:record.end])
    if (saved.pulses_per_revolution, saved.travel_per_revolution_raw, saved.speed_limit_raw) != expected:
        raise ValueError("IUT axis parameter readback differs from the requested values")
    return bytes(result)
