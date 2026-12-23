# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Named Simple Motion parameters shared by the PCW and GX3 IUT codecs.

Offsets are words in the engineering file, not PLC buffer memory addresses.
All distances and velocities are integers in the axis's existing Pr.1 units.
"""

from dataclasses import dataclass, replace
from struct import pack_into, unpack_from

MIN, MAX = -(2**31), 2**31 - 1


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{name} must be an integer in {lower}..{upper}")
    return value


@dataclass(frozen=True)
class Field:
    pr: int
    word: int
    lower: int = 0
    upper: int = 65535
    choices: tuple = ()
    shift: int | None = None
    width: int = 4
    storage: str | None = None

    @property
    def fmt(self):
        if self.storage:
            return self.storage
        return "<i" if self.lower < 0 else "<I" if self.upper > 65535 else "<H"

    def read(self, data):
        raw = unpack_from(self.fmt, data, self.word * 2)[0]
        return raw if self.shift is None else (raw >> self.shift) & ((1 << self.width) - 1)

    def write(self, data, value):
        label = f"Pr.{self.pr}"
        integer(value, label, self.lower, self.upper)
        if self.choices and value not in self.choices:
            raise ValueError(f"{label} must be one of {self.choices}")
        if self.shift is not None:
            raw = unpack_from(self.fmt, data, self.word * 2)[0]
            mask = ((1 << self.width) - 1) << self.shift
            value = (raw & ~mask) | (value << self.shift)
        pack_into(self.fmt, data, self.word * 2, value)

    def schema(self):
        limits = {"enum": list(self.choices)} if self.choices else {"minimum": self.lower, "maximum": self.upper}
        return {"type": "integer", "description": f"Pr.{self.pr}", **limits}


AXIS = {
    "unit_code": Field(1, 0, 0, 3),
    "pulses_per_revolution": Field(2, 2, 1, 200000000),
    "travel_per_revolution": Field(3, 4, 1, 200000000),
    "unit_multiplier": Field(4, 1, choices=(1, 10, 100, 1000)),
    "bias_speed": Field(7, 6, 0, MAX),
    "speed_limit": Field(8, 10, 1, MAX),
    "acceleration_ms": Field(9, 12, 1, 8388608),
    "deceleration_ms": Field(10, 14, 1, 8388608),
    "backlash": Field(11, 16, 0, 65535, storage="<I"),
    "upper_limit": Field(12, 18, MIN, MAX),
    "lower_limit": Field(13, 20, MIN, MAX),
    "in_position_width": Field(16, 24, 1, MAX),
    "m_code_timing": Field(18, 27, 0, 1),
    "interpolation_speed": Field(20, 29, 0, 1),
    **{f"acceleration_{i}_ms": Field(24 + i, 34 + 2 * i, 1, 8388608) for i in range(1, 4)},
    **{f"deceleration_{i}_ms": Field(27 + i, 40 + 2 * i, 1, 8388608) for i in range(1, 4)},
    "jog_speed_limit": Field(31, 48, 1, MAX),
    "jog_acceleration": Field(32, 50, 0, 3),
    "jog_deceleration": Field(33, 51, 0, 3),
    "acceleration_curve": Field(34, 52, 0, 1),
    "s_curve_ratio": Field(35, 53, 1, 100),
    "rapid_stop_ms": Field(36, 54, 1, 8388608),
    "position_complete_ms": Field(40, 59),
    "arc_error_width": Field(41, 60, 0, 100000),
    "external_command": Field(42, 62, 0, 4),
    "external_signal": Field(95, 69, 0, 4),
    "home_method": Field(43, 70, choices=(0, 4, 5, 6, 7, 8)),
    "home_direction": Field(44, 71, 0, 1),
    "home_address": Field(45, 72, MIN, MAX),
    "home_speed": Field(46, 74, 1, MAX),
    "creep_speed": Field(47, 76, 1, MAX),
    "home_retry": Field(48, 78, 0, 1),
    "home_dog_distance": Field(50, 80, 0, MAX),
    "home_acceleration": Field(51, 82, 0, 3),
    "home_deceleration": Field(52, 83, 0, 3),
    "home_shift": Field(53, 84, MIN, MAX),
}
RD_AXIS = {k: v for k, v in AXIS.items() if v.pr not in (42, 47, 48, 50, 53, 95)}
RD_AXIS["home_method"] = Field(43, 70, choices=(8,))
SERVO = {
    "input_type": Field(300, 0, 0, 4),
    "smoothing_ms": Field(301, 1, 0, 5000),
    "phase_advance_us": Field(302, 2, MIN, MAX),
    "phase_filter_ms": Field(303, 4),
    "rotation_limit": Field(304, 5, 0, 2),
}

# Encoder settings follow the servo input in each 80-byte input record.
# Pr.329 is a separate table. Do not write the reserved bytes after Pr.328.
ENCODER = {
    "encoder_type": Field(320, 10, choices=(0, 1, *range(101, 117), 201, 301)),
    "unit_code": Field(321, 11, 0, 3, shift=0),
    "position_decimals": Field(321, 11, 0, 9, shift=4),
    "per_minute": Field(321, 11, 0, 1, shift=8),
    "speed_decimals": Field(321, 11, 0, 9, shift=12),
    "numerator": Field(322, 12, MIN, MAX),
    "denominator": Field(323, 14, 1, MAX),
    "cycle_length": Field(324, 16, 1, MAX),
    "smoothing_ms": Field(325, 18, 0, 5000),
    "phase_advance_us": Field(326, 19, MIN, MAX),
    "phase_filter_ms": Field(327, 21),
    "rotation_limit": Field(328, 22, 0, 2),
}
RESOLUTION = Field(329, 0, MIN, MAX)
COMMAND = {k: spec for k, spec in AXIS.items() if spec.pr in (1, 8, 9, 10)}
COMMAND.update(enabled=Field(340, 152, 0, 1), cycle_length=Field(346, 150, 0, MAX))

# The editor splits the output-axis settings across two records.
OUTPUT = {
    "main_axis": Field(400, 0, 0, 804),
    "secondary_axis": Field(401, 1, 0, 804),
    "main_composite": Field(402, 2, choices=(0, 1, 2, 16, 17, 18, 32, 33, 34)),
    "gear_numerator": Field(403, 3, MIN, MAX),
    "gear_denominator": Field(404, 5, 1, MAX),
    "speed_change_gear": Field(434, 7, 0, 3),
    "speed_change_smoothing_ms": Field(435, 8, 0, 5000),
    "speed_change_numerator": Field(436, 9, MIN, MAX),
    "speed_change_denominator": Field(437, 11, 1, MAX),
    "sync_deceleration_ms": Field(446, 13),
    "output_smoothing_ms": Field(447, 15, 0, 5000),
    "cam_phase_advance_us": Field(444, 16, MIN, MAX),
    "cam_phase_filter_ms": Field(445, 18),
    "cycle_length": Field(439, 19, 1, MAX),
    "cam_number": Field(440, 21, 0, 1024),
    "stroke": Field(441, 22, MIN, MAX),
}
CLUTCH = {
    "clutch_mode": Field(405, 0, 0, 5, shift=0),
    "clutch_off_mode": Field(405, 0, 0, 5, shift=4),
    "clutch_reference": Field(406, 1, 0, 1),
    "clutch_on_address": Field(407, 2, MIN, MAX),
    "clutch_on_lead": Field(408, 4, MIN, MAX),
    "clutch_off_address": Field(409, 6, MIN, MAX),
    "clutch_off_lead": Field(410, 8, MIN, MAX),
    "clutch_smoothing": Field(411, 10, 0, 4),
    "clutch_smoothing_ms": Field(412, 11, 0, 5000),
    "clutch_on_slip": Field(413, 12, 0, MAX),
    "clutch_off_slip": Field(414, 14, 0, MAX),
    "auxiliary_axis": Field(418, 16, 0, 804),
    "auxiliary_composite": Field(419, 17, choices=(0, 1, 2, 16, 17, 18, 32, 33, 34)),
    "auxiliary_numerator": Field(420, 18, MIN, MAX),
    "auxiliary_denominator": Field(421, 20, 1, MAX),
}
CLUTCH.update({"auxiliary_" + key: replace(field, pr=field.pr + 17, word=field.word + 22)
               for key, field in CLUTCH.items() if key.startswith("clutch_")})

QD_MARK = {
    "signal": Field(800, 0, 0, 16),
    "compensation_us": Field(801, 1, -32768, 32767, storage="<h"),
    "data_type": Field(802, 2, -1, 14, storage="<h"),
    "source_axis": Field(803, 3, 0, 804),
    "upper": Field(805, 4, MIN, MAX),
    "lower": Field(806, 6, MIN, MAX),
    "buffer_address": Field(804, 8, 0, 65534, storage="<I"),
    "mode_count": Field(807, 10, -32, 32, storage="<h"),
}
RD_MARK = {k: replace(field, word=field.word + 3) for k, field in QD_MARK.items() if k != "signal"}
RD_MARK.update(link_type=Field(808, 0, choices=(0, 0x11, 0x12, 0x13, 0x14)), link_number=Field(809, 1),
               link_bit=Field(810, 2, 0, 15), edge=Field(811, 3, 0, 1, shift=0, width=1),
               data_type=Field(802, 5, -1, 12, storage="<h"), buffer_address=Field(804, 11, 0, 4194302))


def values(data, fields):
    return {key: field.read(data) for key, field in fields.items()}


def update(data, fields, row):
    for key in row.keys() & fields.keys():
        fields[key].write(data, row[key])


def check_axis(data, changed, rd):
    p = values(data, AXIS)
    unit, multiplier = unpack_from("<HH", data)
    if unit not in range(4) or multiplier not in (1, 10, 100, 1000):
        raise ValueError("Unrecognized axis unit or multiplier")
    if {"unit_code", "speed_limit"} & changed:
        integer(p["speed_limit"], "Pr.8", 1, 1_000_000_000 if unit == 3 else 2_000_000_000)
    if unit == 2:
        for key in {"home_address", "upper_limit", "lower_limit"} & changed:
            integer(p[key], key, 0, 35999999)
    if {"backlash", "pulses_per_revolution", "travel_per_revolution", "unit_multiplier"} & changed:
        pulses = p["backlash"] * p["pulses_per_revolution"]
        distance = p["travel_per_revolution"] * multiplier
        if not distance or pulses // distance > (4194303 if rd else 65535):
            raise ValueError("Pr.11 backlash exceeds electronic gear limits")
    if {"lower_limit", "upper_limit"} & changed and p["lower_limit"] > p["upper_limit"]:
        raise ValueError("Pr.13 lower limit exceeds Pr.12 upper limit")
    if {"speed_limit", "bias_speed", "home_speed", "creep_speed"} & changed:
        creep = p["home_speed"] if rd else p["creep_speed"]
        if not p["speed_limit"] >= p["home_speed"] >= creep >= p["bias_speed"]:
            if rd:
                raise ValueError("Require speed_limit >= home_speed >= bias_speed")
            raise ValueError("Require speed_limit >= home_speed >= creep_speed >= bias_speed")
    if {"jog_speed_limit", "speed_limit"} & changed and p["jog_speed_limit"] > p["speed_limit"]:
        raise ValueError("JOG speed exceeds Pr.8 speed limit")
