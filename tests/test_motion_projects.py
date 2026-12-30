# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Synthesized motion records exercise PCW and GX3 diagnostics and persistence."""

from dataclasses import asdict, replace
from math import pi
from struct import pack, pack_into

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.bus_motion import (adjust_cam_curve, diagnose_cam_curve, rewrite_gx3_axis_parameters,
                                    rewrite_pcw_axis_parameters)
from gx3.container import read_container
from gx3.models import GX3FormatError
from gx3.motion import read_rd77_motion, rewrite_rd77_axis, rewrite_rd77_cam
from gxw.container_builder import build_compound_file
from gxw.container_writer import validate_cfb_streams
from gxw.pcw import read_pcw, rewrite_pcw_cam
from gxw.protection import GXWProtectionError
from plc.cam import adjust, parse_csv, sampled_dynamics
from plc.cam_sampling import optimize
from plc.iut import _directory, read_motion_iut
from tests.test_gx3_offline import archive
from tests.test_gxw_project_writer import ALLOW_ALL_PERMISSIONS, history_xml
from tools.flying_shear_sampling import flying_shear


def _text(value):
    return pack("<I", len(value) + 1) + (value + "\0").encode("utf-16le")


def _record(name, body):
    text = _text(name)
    record = text + bytes(48) + text + pack("<III", 0, 0, len(body)) + body
    return pack("<I", len(record)) + record


def _axis(unit=3):
    data = bytearray(300)
    pack_into("<HHII", data, 0, unit, 1, 18000, 12000)
    pack_into("<I", data, 20, 120000)
    return bytes(data)


def _coordinate(points=((0, 0), (450, 320), (1500, 0))):
    data = bytearray(33285)
    pack_into("<HII", data, 35, 1, len(points), 3)
    pack_into("<HdHdI", data, 33261, 3, 1500, 3, 400, len(points))
    return bytes(data) + b"".join(pack("<dd", *point) for point in points) + b"editor data"


def _harmonic():
    data = bytearray(33285)
    pack_into("<HII", data, 35, 1, 256, 1)
    pack_into("<HdHdI", data, 33261, 4, 360, 0, 100, 0)
    for offset, start, end, percent in ((169, 0, 180, 60), (259, 180, 360, 0)):
        pack_into("<ddHdddd", data, offset, end % 360, percent, 4, 0, 1, start, end)
    return bytes(data)


def motion_iut(model, axes, cam, *, axis_unit=3, extra_records=()):
    identity = b"\x01\0\0\0\0\0" + _text(model + "_202600000000001")
    second = _text(model)
    header = bytearray(identity + bytes(78) + second + bytes(14))
    records = [_record(f"99999\\9000\\{number * 10000}\\1000", _axis(axis_unit))
               for number in range(1, axes + 1)]
    if cam is not None:
        records.append(_record("99999\\7000\\1", cam))
    records.extend(extra_records)
    records.append(_record("unknown", b"unrelated motion data"))
    trailer = pack("<8I", 28, 4, 0, 16, 4, 0, 4, 0)
    size = len(header) + sum(map(len, records)) + len(trailer)
    outer_size, inner_size = len(identity) + 48, len(header) - 8
    pack_into("<I", header, outer_size, size - outer_size - 4)
    pack_into("<II", header, inner_size, size - inner_size - 36, len(records))
    return bytes(header) + b"".join(records) + trailer


def pcw_project(model="QD77MS2", axes=2, *, cam=None, protected=False, invalid_digest=False, extra_records=()):
    payload = motion_iut(model, axes, cam, extra_records=extra_records)
    identity = model + "_202600000000001.iut"
    project_list = ("<DSPROJECT><D_Project><bUserManage>"
                    f"{str(protected).lower()}</bUserManage></D_Project></DSPROJECT>").encode()
    return build_compound_file({
        "Project.pmc": b"",
        "projectlist.xml": project_list,
        "dataprotection.xml": ALLOW_ALL_PERMISSIONS,
        "projectdatalist.xml": (f"<DSPROJECTDATA><D_Projectdata><iID>1</iID><szName>{identity}</szName>"
                                "</D_Projectdata></DSPROJECTDATA>").encode(),
        "history.xml": history_xml(identity, "1", payload, digest="invalid" if invalid_digest else None),
        "_hdb": build_compound_file({"1": payload, "2": b"opaque nested stream"}),
        "opaque": b"opaque outer stream",
    })


@pytest.mark.parametrize(("model", "count"), (("QD77MS2", 2), ("QD77MS4", 4), ("QD77MS16", 16)))
def test_pcw_reads_axis_parameters_for_each_module(model, count):
    project = read_pcw(pcw_project(model, count))
    assert len(project.axes) == count and not project.cams
    assert project.axes[-1].number == count
    assert project.axes[-1].pulses_per_revolution == 18000
    assert project.axes[-1].travel_per_revolution_raw == 12000
    assert project.axes[-1].speed_limit_raw == 120000


def test_pcw_coordinate_growth_round_trips_through_application(tmp_path):
    raw = pcw_project(cam=_coordinate())
    source, output = tmp_path / "input.pcw", tmp_path / "output.pcw"
    source.write_bytes(raw)
    table = read_pcw(raw).select_cam().coordinate_table()
    expected, _ = adjust(table, point_count=64)
    result = adjust_cam_curve(path=source, output_path=output, point_count=64)
    assert result["validation"] == "offline_readback"
    assert diagnose_cam_curve(path=output)["cam"]["points"] == tuple(
        (point.master, point.position) for point in expected.points)
    after = validate_cfb_streams(output.read_bytes())
    before = validate_cfb_streams(raw)
    assert {name for name in before if before[name] != after[name]} == {"history.xml", "_hdb"}
    left, right = (validate_cfb_streams(item["_hdb"]) for item in (before, after))
    assert {name for name in left if left[name] != right[name]} == {"1"}
    assert b"editor data" in right["1"] and b"unrelated motion data" in right["1"]
    assert source.read_bytes() == raw


@pytest.mark.parametrize("count", [17, 256, pytest.param(None, id="adaptive")])
def test_flying_shear_pcw_round_trip_preserves_discrete_dynamics(count):
    raw = pcw_project(cam=_coordinate())
    example, sync, motor, limits = flying_shear()
    source = rewrite_pcw_cam(raw, replace(read_pcw(raw).select_cam().coordinate_table(), points=example.points))
    before = read_pcw(source)
    table = before.select_cam().coordinate_table()
    assert table.points == example.points
    if count is None:
        sampled = optimize(table, motor=motor, sync=sync, limits=limits, max_points=64, divisions=600).table
        assert sampled is not None and len(sampled.points) == 16
    else:
        sampled, _ = adjust(table, sync=sync, point_count=count)
        assert len(sampled.points) == count

    after = read_pcw(rewrite_pcw_cam(source, sampled))
    saved = after.select_cam()
    assert after.axes == before.axes
    assert (saved.cycle_length, saved.stroke, saved.resolution) == (1500, 400, len(sampled.points))
    readback = saved.coordinate_table()
    assert readback.points == sampled.points
    assert sampled_dynamics(readback, motor=motor) == sampled_dynamics(sampled, motor=motor)


def shear_request(path):
    table, sync, motor, limits = flying_shear()
    if path.suffix == ".csv":
        raw = table.export()
    else:
        data = _coordinate([(p.master, p.position) for p in table.points])
        if path.suffix == ".pcw":
            raw = pcw_project(cam=data)
        else:
            member = "123456789abcdef0_RD77GF4_202600000000001.iut"
            raw = archive({member: motion_iut("RD77GF4", 4, data + bytes(1693), axis_unit=0)})
    path.write_bytes(raw)
    return dict(path=str(path), sync=[asdict(w) for w in sync], motor=asdict(motor)), dict(
        strategy="constrained", max_points=64, **asdict(limits))


@pytest.mark.parametrize("extension", [".csv", ".pcw", ".gx3"])
def test_jump_objective_roundtrips_and_honors_budget(tmp_path, extension):
    args, sampling = shear_request(tmp_path / ("anchors" + extension))
    output = tmp_path / ("smooth" + extension)
    sampling.update(objective="min_velocity_jump", divisions=32)
    stopped = adjust_cam_curve(**args, output_path=output, sampling=dict(sampling, budget={"max_states": 5}))
    assert stopped["sampling"]["status"] == "budget_exhausted" and not output.exists()
    result = adjust_cam_curve(**args, output_path=output, sampling=sampling)
    assert result["published"] and result["validation"] == "offline_readback"
    assert result["sampling"]["divisions"] == 32 and result["point_count"] == 26
    assert result["sampled_dynamics"]["max_velocity_jump"] == pytest.approx(8.947368)


@pytest.mark.parametrize("extension", [".csv", ".pcw", ".gx3"])
def test_cam_publication_checks_actual_integer_table_in_each_format(tmp_path, extension):
    source, output = tmp_path / ("anchors" + extension), tmp_path / ("result" + extension)
    args, sampling = shear_request(source)
    original = source.read_bytes()
    result = adjust_cam_curve(**args, output_path=output, point_count=64)
    assert result["output_policy"] == "checked" and not result["published"]
    assert not output.exists() and result["output_path"] is None
    assert not result["design"]["exceedances"] and not result["exported_linear_table"]["exceedances"]
    assert result["motion_check"]["status"] == "failed"
    assert result["sampled_dynamics"]["peak_jerk_estimate"] == pytest.approx(120000)
    assert {v["source"] for v in result["motion_check"]["violations"]} == {"sampled_dynamics"}
    draft = tmp_path / ("draft" + extension)
    flagged = adjust_cam_curve(**args, output_path=draft, point_count=64, output_policy="draft")
    assert flagged["published"] and flagged["motion_check"] == result["motion_check"]
    assert diagnose_cam_curve(**dict(args, path=draft))["motion_check"] == flagged["motion_check"]
    preview = adjust_cam_curve(**args, point_count=36, output_policy="preview", output_path=output)
    assert preview["motion_check"]["status"] == "passed" and not output.exists()
    assert not preview["published"] and preview["output_path"] is None

    checked = adjust_cam_curve(**args, output_path=output, sampling=dict(sampling, divisions=600))
    assert checked["published"] and checked["motion_check"]["status"] == "passed"
    assert checked["sampling"]["full_grid"] and checked["point_count"] == 16
    assert checked["validation"] == "offline_readback"
    assert checked["sampled_dynamics"]["max_position_error"] == pytest.approx(1.968661, abs=1e-6)
    if extension == ".csv":
        saved = parse_csv(output.read_bytes())
    elif extension == ".pcw":
        saved = read_pcw(output.read_bytes()).select_cam().coordinate_table()
    else:
        saved = read_rd77_motion(output)[checked["module_member"]].select_cam().coordinate_table()
    assert set(flying_shear()[0].points) <= set(saved.points)
    assert len(saved.points) == 16 and source.read_bytes() == original


def test_conversion_only_and_partial_limits_cannot_claim_full_checks(tmp_path):
    source, output = tmp_path / "input.csv", tmp_path / "output.csv"
    args, _ = shear_request(source)
    motor = {k: v for k, v in args["motor"].items() if not k.startswith("max_")}
    args.update(motor=motor, point_count=36, output_path=output)
    blocked = adjust_cam_curve(**args, output_policy="checked")
    assert not blocked["published"] and not output.exists()
    assert not blocked["design"]["motor_limits_checked"] and blocked["motion_check"]["status"] == "not_checked"
    assert blocked["design"]["peaks"]["velocity"]["unit"] == "rpm"
    error = adjust_cam_curve(**args, sampling=dict(max_position_error=1))
    assert not error["published"] and error["motion_check"]["violations"][0]["code"] == "max_position_error"
    speed = adjust_cam_curve(**dict(args, motor=dict(motor, max_rpm=25)))
    assert {e["source"] for e in speed["motion_check"]["violations"]} == {
        "design", "exported_linear_table", "sampled_dynamics"}
    assert speed["design"]["motor_limits"] == {"max_rpm": 25} and not output.exists()
    draft = adjust_cam_curve(**args)
    assert draft["published"] and draft["output_policy"] == "draft" and draft["motion_check"]["status"] == "not_checked"


@pytest.mark.parametrize(("overrides", "status"), [
    (dict(divisions=8), "grid_exhausted"), (dict(max_points=5), "infeasible"),
    (dict(budget={"max_states": 2}), "budget_exhausted"),
])
def test_no_fallback_to_draft_on_stopped_search(tmp_path, overrides, status):
    args, sampling = shear_request(tmp_path / "input.csv")
    output = tmp_path / "out.csv"
    result = adjust_cam_curve(**args, output_policy="draft", output_path=output, sampling=dict(sampling, **overrides))
    assert result["sampling"]["status"] == result["motion_check"]["status"] == status
    assert not result["published"] and not output.exists() and result["validation"] == "not_run"


def test_invalid_sampling_and_cancelled_publication_leave_no_file(tmp_path):
    args, sampling = shear_request(tmp_path / "input.csv")
    output = tmp_path / "out.csv"
    with pytest.raises(ValueError, match="output_path"):
        adjust_cam_curve(**args)
    for bad in (dict(sampling, point_count=12), dict(sampling, strategy="typo"), dict(sampling, budget={"timeout_ms": 0}),
                dict(sampling, max_jerk=None), dict(strategy="constrained", max_points=36),
                dict(sampling, objective="typo"), dict(strategy="fixed", objective="min_velocity_jump")):
        with pytest.raises(ValueError):
            adjust_cam_curve(**args, output_path=output, sampling=bad)
    for option in (dict(point_count=36), dict(subdivisions=16)):
        with pytest.raises(ValueError, match="max_points"):
            adjust_cam_curve(**args, output_path=output, sampling=sampling, **option)
    for option in (dict(point_count=36), dict(sampling=sampling)):
        result = adjust_cam_curve(**args, output_path=output, cancelled=lambda: True, **option)
        assert result["motion_check"]["status"] == "cancelled" and not result["published"]
    assert not output.exists()


def test_pcw_axis_write_preserves_cam_and_other_axis(tmp_path):
    raw = pcw_project(cam=_coordinate())
    source, output = tmp_path / "input.pcw", tmp_path / "axis.pcw"
    source.write_bytes(raw)
    result = rewrite_pcw_axis_parameters(path=source, output_path=output, axis=1,
                                         pulses_per_revolution=22000, travel_per_revolution=11000,
                                         speed_limit=135000)
    saved = read_pcw(output.read_bytes())
    before = read_pcw(raw)
    assert saved.cams == before.cams and saved.axes[1] == before.axes[1]
    assert result["before"]["speed_limit_raw"] == 120000
    assert result["after"]["speed_limit_raw"] == 135000
    assert result["after"]["pulses_per_revolution"] == 22000
    assert result["after"]["travel_per_revolution_raw"] == 11000


def test_pcw_rejects_project_protection_and_stale_history():
    with pytest.raises(GXWProtectionError):
        read_pcw(pcw_project(protected=True))
    raw = pcw_project(cam=_coordinate(), invalid_digest=True)
    updated, _ = adjust(read_pcw(raw).select_cam().coordinate_table(), point_count=17)
    with pytest.raises(ValueError, match="active history size and digest"):
        rewrite_pcw_cam(raw, updated)
    with pytest.raises(ValueError, match="IUT envelope"):
        read_motion_iut(motion_iut("QD77MS2", 2, None)[:-1])


def test_rd77_motion_diagnoses_a_harmonic_cam_and_preserves_read_only_contract(tmp_path):
    name = "123456789abcdef0_RD77GF4_202600000000001.iut"
    source, output = tmp_path / "input.gx3", tmp_path / "output.gx3"
    source.write_bytes(archive({name: motion_iut("RD77GF4", 4, _harmonic())}))
    result = diagnose_cam_curve(path=source, motor=dict(
        master_rpm=60, position_units_per_load_rev=100, motor_to_load_ratio=1, max_rpm=50))
    assert result["model"] == "RD77GF4" and len(result["axes"]) == 4
    assert result["cam"]["stroke_intervals"][0]["end_percent"] == 60
    peaks = result["diagnostics"]["peaks"]
    assert peaks["position"]["value"] == 60
    assert peaks["velocity"]["value"] == pytest.approx(36 * pi, rel=1e-5)
    assert result["diagnostics"]["closure"]["failed"] == []
    assert result["diagnostics"]["exceedances"][0]["code"] == "motor_speed"
    with pytest.raises(ValueError, match="coordinate cam"):
        adjust_cam_curve(path=source, output_path=output)
    assert not output.exists()


def test_rd77_motion_without_cam_keeps_axis_inventory(tmp_path):
    source = tmp_path / "input.gx3"
    name = "123456789abcdef0_RD77GF4_202600000000001.iut"
    source.write_bytes(archive({name: motion_iut("RD77GF4", 4, None)}))
    assert read_rd77_motion(source.read_bytes())[name].cams == ()
    report = diagnose_cam_curve(path=source)
    assert report["diagnostics"]["status"] == "no_cam" and len(report["axes"]) == 4


def test_rd77_coordinate_and_axis_changes_preserve_unrelated_members_and_records():
    name = "123456789abcdef0_RD77GF4_202600000000001.iut"
    initial = motion_iut("RD77GF4", 4, _coordinate() + bytes(1693), axis_unit=0)
    source = archive({name: initial, "_Project.txc": b"opaque project data"})
    before = read_rd77_motion(source)[name]
    expected, _ = adjust(before.select_cam().coordinate_table(), point_count=256)
    cam_update = rewrite_rd77_cam(source, expected, module_member=name)
    output = rewrite_rd77_axis(cam_update, 1, pulses_per_revolution=18600,
                               travel_per_revolution=12800, speed_limit=125000)
    after = read_rd77_motion(output)[name]
    assert after.select_cam().coordinate_table().points == expected.points
    assert after.axes == (replace(before.axes[0], pulses_per_revolution=18600,
                                 travel_per_revolution_raw=12800, speed_limit_raw=125000), *before.axes[1:])
    original_members = dict(read_container(source).members)
    updated_members = dict(read_container(output).members)
    updated = updated_members.pop(name)
    assert original_members.pop(name) == initial
    assert original_members == updated_members
    assert len(updated) - len(initial) == (256 - 3) * 16

    def records(payload):
        return {key: payload[item.start:item.end] for key, item in _directory(payload)[2].items()}

    prior, saved = records(initial), records(updated)
    assert prior.keys() == saved.keys()
    assert {key for key in prior if prior[key] != saved[key]} == {r"99999\9000\10000\1000", r"99999\7000\1"}
    assert rewrite_rd77_cam(output, expected) == output


def test_rd77_rewrite_refuses_unknown_models_members_and_axis_units():
    name = "123456789abcdef0_RD77GF4_202600000000001.iut"
    source = archive({name: motion_iut("RD77GF4", 4, _coordinate())})
    with pytest.raises(GX3FormatError, match="editor layout"):
        rewrite_rd77_cam(source, read_rd77_motion(source)[name].select_cam().coordinate_table())
    for model in ("FX5-40SSC-S", "FX5-80SSC-S", "RD77MS4"):
        with pytest.raises(GX3FormatError, match="No recognized RD77GF4"):
            rewrite_rd77_axis(archive({name.replace("RD77GF4", model): b"unknown"}), 1, speed_limit=100)
    saved = rewrite_rd77_axis(source, 1, speed_limit=100000)
    assert read_rd77_motion(saved)[name].axes[0].speed_limit_raw == 100000
    invalid = archive({name: motion_iut("RD77GF4", 4, _coordinate(), axis_unit=1)})
    with pytest.raises(GX3FormatError, match="millimeter units"):
        rewrite_rd77_axis(invalid, 1, speed_limit=100000)
    with pytest.raises(GX3FormatError, match="Select an RD77GF4 module member"):
        rewrite_rd77_axis(source, 1, module_member="other.iut", speed_limit=100000)
    wrong_model = archive({name: motion_iut("QD77MS4", 4, _coordinate())})
    with pytest.raises(GX3FormatError, match="identity differs"):
        rewrite_rd77_axis(wrong_model, 1, speed_limit=100000)


def test_rd77_selects_one_matching_instance_and_refuses_mislabeled_members(tmp_path):
    first = "123456789abcdef0_RD77GF4_202600000000001.iut"
    second = "123456789abcdef1_RD77GF4_202600000000002.iut"
    data = motion_iut("RD77GF4", 4, _coordinate() + bytes(1693), axis_unit=0)
    source, output = tmp_path / "input.gx3", tmp_path / "output.gx3"
    source.write_bytes(archive({first: data, second: data}))
    paths = dict(path=source, output_path=output)
    with pytest.raises(ValueError, match="Select module_member"):
        adjust_cam_curve(**paths, point_count=17)
    with pytest.raises(GX3FormatError, match="instance differs"):
        rewrite_gx3_axis_parameters(**paths, module_member=second, axis=2, speed_limit=180000)
    with pytest.raises(GX3FormatError, match="instance differs"):
        adjust_cam_curve(**paths, module_member=second, point_count=17)
    assert not output.exists()
    other = data.replace("202600000000001".encode("utf-16le"), "202600000000002".encode("utf-16le"))
    source.write_bytes(archive({first: data, second: other}))
    with pytest.raises(ValueError, match="Select a cam number"):
        adjust_cam_curve(**paths, module_member=second, cam_number=True, point_count=17)
    adjust_cam_curve(**paths, module_member=second, point_count=17)
    assert read_container(output).members[first] == data
    assert read_rd77_motion(output)[second].select_cam().resolution == 17


@pytest.mark.parametrize(("offset", "value"), [(33263, 1600), (33273, 300)])
def test_rd77_noop_still_checks_stored_cycle_and_stroke(tmp_path, offset, value):
    member = "123456789abcdef0_RD77GF4_202600000000001.iut"
    source, output = tmp_path / "input.gx3", tmp_path / "output.gx3"
    malformed = bytearray(_coordinate() + bytes(1693))
    pack_into("<d", malformed, offset, value)
    source.write_bytes(archive({member: motion_iut("RD77GF4", 4, malformed)}))
    with pytest.raises(GX3FormatError, match="cycle length or stroke"):
        adjust_cam_curve(path=source, output_path=output, point_count=3)
    assert not output.exists()
