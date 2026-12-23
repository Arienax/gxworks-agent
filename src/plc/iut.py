# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Motion data items shared by QD77MS and RD77GF4 projects."""

from dataclasses import dataclass, field
from datetime import datetime
from math import cos, isfinite, pi, sin
import re
from struct import pack, pack_into, unpack_from

from .cam import CamTable, MAX_COORDINATE_POINTS, RD77GF_COORDINATE_POINTS, Point, Segment, _validate_points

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
class CamLayout:
    number_limit: int
    point_limit: int
    storage_bytes: int
    editor: bytes

    def coordinate_bytes(self, number, table, stroke):
        _validate_points(table.points, self.point_limit)
        return 8 * len(table.points)

    def stored_bytes(self, item):
        return item.resolution * (8 if item.method_code == 3 else 4)

    def check_storage(self, used):
        if used > self.storage_bytes:
            raise ValueError(f"Combined tables exceed the module's {self.storage_bytes}-byte cam storage")


class RD77CamLayout(CamLayout):
    """RD77GF stores each cam as a separate CSV in 2 KiB blocks."""

    @staticmethod
    def _blocks(size):
        return ((size + 2047) // 2048) * 2048

    def coordinate_bytes(self, number, table, stroke):
        # Recreate the destination export, independent of source CSV formatting.
        # The native size changes blocks between 2038 and 2039 exported bytes.
        fields = (str(number).encode(), b"101", b"", b"0", b"0")
        footer = f"{table.points[-1].master},0x03\r\n{int(stroke)},0x03\r\nEOF".encode()
        preamble = b"[HEADER],0x0101,0x0000," + b"0" * 804 + b",1041,0,0"
        data = CamTable(table.points, fields, footer, preamble=preamble, point_limit=self.point_limit).export()
        return self._blocks(len(data) + 10)

    def stored_bytes(self, item):
        if item.method_code == 3 and (item.master_unit_code, item.output_unit_code) == (3, 3):
            return self.coordinate_bytes(item.number, item.coordinate_table(), item.stroke)
        # Retained stroke curves and other units have different CSV encodings.
        # Reserve space for their editor fields and numeric rows.
        rows = len(item.stroke_intervals) * 256 if item.method_code == 1 else item.resolution * 32
        return self._blocks(1024 + rows)


# The native editors store one common comment block. RD77 also initializes
# its extended type-101 metadata (804 UTF-16 zeroes and a locale field).
QD77_LAYOUT = CamLayout(256, MAX_COORDINATE_POINTS, 262144, pack("<II", 1, 66) + bytes(66))
RD77_LAYOUT = RD77CamLayout(1024, RD77GF_COORDINATE_POINTS, 3145728,
                            pack("<II", 2, 66) + bytes(66) + pack("<HHI", 0x0101, 1, 0)
                            + b"0\0" * 804 + pack("<HHIIH", 0, 1041, 1, 1, 1))


def cam_layout(model):
    if model == "RD77GF4":
        return RD77_LAYOUT
    if model in AXIS_COUNTS and model.startswith("QD77MS"):
        return QD77_LAYOUT
    raise ValueError(f"Unknown cam layout for {model}")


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
    point_limit: int = field(default=MAX_COORDINATE_POINTS, compare=False)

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
        _validate_points(points, self.point_limit)
        return CamTable(points, (), b"", point_limit=self.point_limit)


@dataclass(frozen=True)
class Motion:
    model: str
    axes: tuple[Axis, ...]
    cams: tuple[MotionCam, ...]

    @property
    def cam_storage_bytes(self):
        layout = cam_layout(self.model)
        return sum(layout.stored_bytes(item) for item in self.cams)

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


def _cam(number, data, layout):
    if len(data) < _CAM_POINTS:
        raise ValueError("Truncated IUT cam header")
    stored_number, resolution, method = unpack_from("<HII", data, 35)
    master_unit, cycle, output_unit, stroke, count = unpack_from("<HdHdI", data, 33261)
    limit = layout.point_limit if method == 3 else 32768
    if (stored_number != number or method not in (1, 2, 3, 4) or not 1 <= resolution <= limit
            or count > limit or _CAM_POINTS + 16 * count > len(data)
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
    return MotionCam(number, method, resolution, master_unit, cycle, output_unit, stroke, points, intervals,
                     layout.point_limit)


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
            cams.append(_cam(int(match[1]), raw[record.payload:record.end], cam_layout(model)))
    axes.sort(key=lambda item: item.number)
    if [item.number for item in axes] != list(range(1, AXIS_COUNTS[model] + 1)):
        raise ValueError("IUT axis records do not match the module axis count")
    return Motion(model, tuple(axes), tuple(sorted(cams, key=lambda item: item.number)))


@dataclass(frozen=True)
class CoordinateCam:
    """A pulse/pulse coordinate table. The destination module further restricts the number."""
    number: int
    table: CamTable
    stroke: int

    def __post_init__(self):
        if type(self.number) is not int or not 1 <= self.number <= RD77_LAYOUT.number_limit:
            raise ValueError("cam_number must be an integer in 1..1024")
        _validate_points(self.table.points, self.table.point_limit)
        if type(self.stroke) is not int or not 1 <= self.stroke <= 2147483647:
            raise ValueError("stroke must be a positive signed 32-bit pulse count")
        if any(abs(p.position) > self.stroke for p in self.table.points):
            raise ValueError(f"Cam {self.number} exceeds the requested stroke")

    @property
    def cycle(self):
        return self.table.points[-1].master


def _cam_record(name, kind, payload):
    label = pack("<I", len(name) + 1) + (name + "\0").encode("utf-16le")
    flags = bytearray(48)
    flags[0], flags[6], flags[8], flags[26] = 1, 1, 10, 1
    body = label + flags + label + pack("<III", kind, 0, len(payload)) + payload
    return pack("<I", len(body)) + body


def _coordinate_data(spec, layout):
    """Initialize the editor fields present even in a fresh type 101 import."""
    points = spec.table.points
    data = bytearray(_CAM_POINTS)
    pack_into("<HII", data, 35, spec.number, len(points), 3)
    limit = 214.7483647
    pack_into("<4dI", data, 45, limit, limit, -limit, -limit, 4)
    # Simple Motion also initializes the inactive standard-curve editor.
    tiny = 1e-11
    pack_into("<9d", data, 97, *([tiny] * 9))
    pack_into("<ddH9d", data, _STROKE_INTERVAL_START, 0, 0, 1, 0, 1, 0, 360, *([tiny] * 5))
    unused = pack("<ddH9d", tiny, tiny, 0, *([tiny] * 9))
    data[_STROKE_INTERVAL_START + _STROKE_INTERVAL_WIDTH:_STROKE_INTERVAL_END] = unused * 360
    pack_into("<H4d", data, 32667, 1, 256, 1, 1, 1)
    pack_into("<HdHdI", data, 33261, 3, spec.cycle, 3, spec.stroke, len(points))
    for point in points:
        data.extend(pack("<dd", point.master, point.position))
    data.extend(layout.editor)
    return bytes(data)


def validate_new_numbers(motion, numbers, *, append):
    layout = cam_layout(motion.model)
    if type(append) is not bool:
        raise ValueError("append must be a boolean")
    if motion.cams and not append:
        raise ValueError("Expected a zero-cam template. Set append=true to add new numbers or use adjust_cam_curve")
    if not 1 <= len(numbers) <= layout.number_limit:
        raise ValueError(f"Provide between 1 and {layout.number_limit} cams")
    if (any(type(n) is not int or not 1 <= n <= layout.number_limit for n in numbers)
            or len(set(numbers)) != len(numbers)):
        raise ValueError(f"Provide distinct integer cam_number values in 1..{layout.number_limit}")
    collisions = set(numbers).intersection(item.number for item in motion.cams)
    if collisions:
        raise ValueError(f"Cam numbers already exist: {sorted(collisions)}")
    return layout


def _apply_axis_edits(raw, model, axes):
    edit_axis = replace_rd77_axis if model == "RD77GF4" else replace_pulse_axis
    seen = set()
    for edit in axes:
        if not isinstance(edit, dict) or type(edit.get("axis")) is not int:
            raise ValueError("Each axis edit requires an integer axis number")
        if set(edit) - {"axis", "pulses_per_revolution", "travel_per_revolution", "speed_limit"}:
            raise ValueError("Unknown motion axis parameter")
        if edit["axis"] in seen:
            raise ValueError("Provide each axis once")
        seen.add(edit["axis"])
        raw = edit_axis(raw, edit["axis"], **{k: v for k, v in edit.items() if k != "axis"})
    return raw


def create_coordinate_cams(raw, cams, *, axes=(), append=False):
    """Build both parts of each new table, preserving existing motion records."""
    original = read_motion_iut(raw)
    layout = validate_new_numbers(original, [spec.number for spec in cams], append=append)
    layout.check_storage(original.cam_storage_bytes + sum(
        layout.coordinate_bytes(spec.number, spec.table, spec.stroke) for spec in cams))
    raw = _apply_axis_edits(raw, original.model, axes)
    expected_axes = read_motion_iut(raw).axes if axes else original.axes
    _, (outer_size, inner_size), records = _directory(raw)
    existing = {item.number for item in original.cams}
    for key in records:
        if "\\1903" in key:
            match = re.search(r"\\1903([0-9A-Fa-f]{4})_", key)
            if not match or int(match[1], 16) not in existing:
                raise ValueError("Orphan cam directory entry in template")
        if key.startswith("99999\\7000\\") and not _CAM_NAME.fullmatch(key):
            raise ValueError("Unrecognized cam data entry in template")
    now = datetime.now()
    ms = ((now.hour * 60 + now.minute) * 60 + now.second) * 1000 + now.microsecond // 1000
    stamp = f"{now:%Y%j}{ms:08X}"
    result = bytearray(raw[:-len(_TRAILER)])
    digits = len(str(layout.number_limit))
    for spec in sorted(cams, key=lambda item: item.number):
        # The same number appears in decimal and hexadecimal in the tree key.
        key = f"No.{spec.number:0{digits}d}_\\1903{spec.number:04X}_{stamp}"
        result.extend(_cam_record(key, 0x80001000, pack("<H", 0x1903)))
        result.extend(_cam_record(f"99999\\7000\\{spec.number}", 0x500, _coordinate_data(spec, layout)))
    result.extend(_TRAILER)
    pack_into("<I", result, outer_size, len(result) - outer_size - 4)
    pack_into("<II", result, inner_size, len(result) - inner_size - 36, len(records) + 2 * len(cams))
    saved = read_motion_iut(result)
    if (saved.axes != expected_axes or len(saved.cams) != len(cams) + len(existing)
            or tuple(item for item in saved.cams if item.number in existing) != original.cams):
        raise ValueError("New IUT differs from the requested axis or cam inventory")
    for spec in cams:
        item = saved.select_cam(spec.number)
        if ((item.master_unit_code, item.output_unit_code, item.cycle_length, item.stroke)
                != (3, 3, spec.cycle, spec.stroke) or item.coordinate_table().points != spec.table.points):
            raise ValueError(f"Cam {spec.number} differs from the requested pulse table")
    return bytes(result)


def replace_coordinate_cam(raw, number, table):
    """Replace paired doubles in an existing coordinate cam and retain its editor settings."""
    motion = read_motion_iut(raw)
    _validate_points(table.points, cam_layout(motion.model).point_limit)
    old = motion.select_cam(number)
    original_points = old.coordinate_table().points
    _, size_offsets, records = _directory(raw)
    record = records[f"99999\\7000\\{number}"]
    if motion.model == "RD77GF4":
        editor_size = record.end - record.payload - _CAM_POINTS - 16 * len(original_points)
        if (old.master_unit_code, old.output_unit_code, editor_size) != (3, 3, len(RD77_LAYOUT.editor)):
            raise ValueError("Unverified RD77GF4 coordinate cam units or editor layout")
    if table.points[-1].master != old.cycle_length or any(abs(p.position) > old.stroke for p in table.points):
        raise ValueError("Updated cam exceeds the stored cycle length or stroke")
    layout = cam_layout(motion.model)
    retained = sum(layout.stored_bytes(item) for item in motion.cams if item.number != number)
    layout.check_storage(retained + layout.coordinate_bytes(number, table, old.stroke))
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
    """Edit raw Pr.2, Pr.3 and Pr.8 values in a pulse or millimeter RD77GF4 axis."""
    motion = read_motion_iut(raw)
    if motion.model != "RD77GF4" or type(number) is not int or not 1 <= number <= len(motion.axes):
        raise ValueError("Select an existing RD77GF4 axis")
    axis = motion.axes[number - 1]
    if axis.unit_code not in (0, 3) or axis.unit_multiplier != 1:
        raise ValueError("RD77GF4 axis rewriting requires pulse or millimeter units and a ×1 multiplier")
    if axis.unit_code == 3 and type(speed_limit) is int and speed_limit > 1_000_000_000:
        raise ValueError("RD77GF4 Pr.8 exceeds 1000000000 pulse/s")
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
