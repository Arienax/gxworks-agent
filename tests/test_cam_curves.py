# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native coordinate CSV and deterministic motion diagnostics."""
from os import environ
from pathlib import Path
from xml.etree import ElementTree

import pytest

from plc.cam import (Motor, Point, Segment, Sync, adjust, analyze, diagnostic_svg, linear_segments,
                     parse_csv, sampled_dynamics)


def coordinate_csv(points):
    head = ["7", "101", str(len(points)), "0", "0"]
    fields = [str(value) for point in points for value in point]
    return ("\r\n".join([*head, *fields, "0.000000", ""])).encode("ascii")


def test_native_source_csv_round_trips():
    directory = environ.get("GXWORKS_COMMUNICATION_SAMPLE_DIR")
    if not directory:
        pytest.skip("Set GXWORKS_COMMUNICATION_SAMPLE_DIR to the unprotected native sample directory")
    raw = (Path(directory) / "G2-cam.csv").read_bytes()
    table = parse_csv(raw)
    assert table.points == (Point(0, 0), Point(500000, 250000), Point(4194304, 0))
    assert table.export() == raw
    new, design = adjust(table, subdivisions=8)
    assert len(new.points) == 17
    assert all(analyze(design)["continuity"].values())
    coarse, _ = adjust(table, point_count=17)
    fine, fine_design = adjust(table, point_count=256)
    assert coarse == new and fine_design == design
    assert (len(fine.points), len(set(fine.points))) == (256, 256)
    assert set(table.points).issubset(fine.points)
    assert parse_csv(fine.export()).points == fine.points
    motor = Motor(10, 1_000_000, 2)
    before, after = (sampled_dynamics(t, motor=motor) for t in (coarse, fine))
    assert 0 < after["max_velocity_jump"] < before["max_velocity_jump"]
    assert 0 < after["max_acceleration_change"] < before["max_acceleration_change"]


@pytest.mark.parametrize("change", [
    lambda data: data.replace(b"101", b"100"), lambda data: data.replace(b"\r\n3\r\n", b"\r\n8\r\n"),
    lambda data: data.replace(b"\r\n500\r\n", b"\r\n0\r\n"),
    lambda data: data.replace(b"\r\n1000\r\n", b"\r\n2147483648\r\n"),
    lambda data: data.replace(b"0.000000", b"nan"),
])
def test_cam_rejects_unrecognized_or_invalid_table(change):
    raw = coordinate_csv([(0, 0), (500, 250), (1000, 0)])
    with pytest.raises(ValueError):
        parse_csv(change(raw))


def test_original_field_format_and_line_endings_are_preserved():
    raw = b"+7\n101\n0003\n0\n0\n0\n0\n00500\n+250\n1000\n0\n0.000000"
    assert parse_csv(raw).export() == raw


def test_linear_table_reports_position_and_derivative_impulses():
    raw = coordinate_csv([(0, 0), (500, 250), (1000, 15)])
    report = analyze(linear_segments(parse_csv(raw)), sync=[Sync(0, 500, 0.4)])
    assert report["continuity"] == dict(C0=False, C1=False, C2=False)
    assert report["closure"]["angle_deg"] == 360
    assert report["closure"]["position"] == -15
    assert report["impulses"] == ["position_jump", "acceleration_impulse", "jerk_impulse"]
    assert report["synchronization"][0]["maximum_deviation"] == pytest.approx(0.1)


def test_sync_anchors_hold_exactly_and_quantized_table_has_own_continuity():
    raw = coordinate_csv([(0, 0), (200, 0), (400, 100), (600, 200), (1000, 1)])
    table = parse_csv(raw)
    windows = [Sync(200, 600, 0.5)]
    new, design = adjust(table, sync=windows)
    assert new.points[0].position == new.points[-1].position == 0
    span = [p for p in new.points if 200 <= p.master <= 600]
    assert span == list(table.points[1:-1])
    report = analyze(design, sync=windows)
    assert report["continuity"] == {f"C{i}": True for i in range(3)}
    assert report["synchronization"][0]["maximum_deviation"] == 0
    assert not analyze(linear_segments(parse_csv(new.export())))["continuity"]["C1"]
    assert new.export() == adjust(table, sync=windows)[0].export()
    xml = ElementTree.fromstring(diagnostic_svg(design))
    assert len(xml.findall(".//{http://www.w3.org/2000/svg}polyline")) == 3


def test_infeasible_locked_sync_refuses_to_drift_or_shorten_windows():
    table = parse_csv(coordinate_csv([(0, 0), (500, 250), (1000, 500)]))
    for window in (Sync(0, 1000, 0.5), Sync(0, 1000, 1), Sync(5, 500, 0.5)):
        with pytest.raises(ValueError, match="Synchronization|Locked"):
            adjust(table, sync=[window])
    adjusted, design = adjust(table, sync=[Sync(0, 1000, 0.5)], cycle_advance=500)
    assert adjusted.points == table.points
    assert analyze(design, cycle_advance=500)["continuity"]["C2"]


def test_motor_extrema_and_units_use_gear_ratio_and_master_speed():
    segment = Segment(0, 100, (0, 0, 0, 1000, -1500, 600))
    motor = Motor(60, 100, 2, max_rpm=220, max_accel_rpm_s=500, max_decel_rpm_s=500, max_jerk_rpm_s2=5000)
    report = analyze([segment], cycle_advance=100, motor=motor)
    assert report["peaks"]["velocity"] == {"master": pytest.approx(50), "value": pytest.approx(225), "unit": "rpm"}
    assert abs(report["peaks"]["acceleration"]["value"]) == pytest.approx(1200 / 3 ** 0.5)
    assert abs(report["peaks"]["jerk"]["value"]) == pytest.approx(7200)
    assert {limit["code"] for limit in report["exceedances"]} == {
        "motor_speed", "motor_acceleration", "motor_deceleration", "motor_jerk"}
    assert report["continuity"] == {f"C{i}": True for i in range(3)}

def test_requested_density_preserves_anchors_and_sync_and_enforces_coordinate_capacity():
    table = parse_csv(coordinate_csv([(0, 0), (2, 0), (6, 4), (10, 0)]))
    sync = [Sync(2, 6, 1)]
    result, _ = adjust(table, sync=sync, point_count=8)
    assert len(result.points) == 8
    assert [p for p in result.points if 2 <= p.master <= 6] == [Point(2, 0), Point(6, 4)]
    with pytest.raises(ValueError, match=r"4\.\.8"):
        adjust(table, sync=sync, point_count=9)
    with pytest.raises(ValueError, match="point_count or subdivisions"):
        adjust(table, point_count=8, subdivisions=3)


def test_sampled_acceleration_uses_midpoint_spacing_and_cycle_seam():
    table = parse_csv(coordinate_csv([(0, 0), (2, 4), (6, 0)]))
    metrics = sampled_dynamics(table)
    assert metrics["max_velocity_jump"] == 3
    assert metrics["peak_acceleration_estimate"] == 1
    assert metrics["max_acceleration_change"] == 2
    # Durations (2, 4), velocities (2, -1), accelerations (1, -1).
    # The two cyclic third differences are 6/8 and -6/10.
    assert metrics["seam_velocity_jump"] == 3
    assert metrics["seam_acceleration_estimate"] == 1
    assert metrics["seam_jerk_estimate"] == metrics["peak_jerk_estimate"] == 0.75
    faster = sampled_dynamics(table, motor=Motor(20, 60, 1))
    assert faster["max_velocity_jump"] == 6
    assert faster["peak_acceleration_estimate"] == 4
    assert faster["peak_jerk_estimate"] == 6
    assert faster["jerk_unit"] == "rpm/s²"


def test_single_interval_has_zero_cyclic_differences():
    table = parse_csv(coordinate_csv([(0, 0), (10, 5)]))
    metrics = sampled_dynamics(table)
    assert metrics["peak_velocity"] == 0.5
    assert metrics["max_velocity_jump"] == metrics["peak_acceleration_estimate"] == metrics["peak_jerk_estimate"] == 0


def test_qd77ms_coordinate_csv_applies_native_point_limit():
    largest = coordinate_csv([(i, 0) for i in range(16384)])
    assert len(parse_csv(largest).points) == 16384
    above_limit = coordinate_csv([(i, 0) for i in range(16385)])
    with pytest.raises(ValueError, match=r"2\.\.16384"):
        parse_csv(above_limit)
    base = parse_csv(coordinate_csv([(0, 0), (100000, 0)]))
    with pytest.raises(ValueError, match=r"2\.\.16384"):
        adjust(base, point_count=16385)


def test_rd77_type_101_csv_preserves_envelope_and_enforces_pulse_bounds():
    prefix = b"[HEADER],0x0101,0x0000," + b"0" * 804 + b",1041,0,0\r\n"
    footer = b"1500,0x03\r\n400,0x03\r\nEOF\r\n"
    raw = prefix + b"2\r\n101\r\n3\r\n0\r\n0\r\n0\r\n0\r\n450\r\n320\r\n1500\r\n0\r\n" + footer
    table = parse_csv(raw)
    assert table.export() == raw
    resized, _ = adjust(table, point_count=17)
    saved = resized.export()
    assert saved.startswith(prefix + b"2\r\n101\r\n17\r\n") and saved.endswith(footer)
    assert parse_csv(saved).points == resized.points
    for old, new in ((b"0x0101", b"0x0102"), (b"0x03", b"0x00"), (b"EOF", b""),
                     (b"1500,", b"1499,"), (b"400,", b"319,")):
        with pytest.raises(ValueError):
            parse_csv(raw.replace(old, new))
    with pytest.raises(ValueError, match="stroke"):
        adjust(table, cycle_advance=401, point_count=3)[0].export()
