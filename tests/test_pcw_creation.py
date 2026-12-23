# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Create complete PCW copies without a preexisting cam, editor or PLC."""
from dataclasses import asdict
from struct import unpack_from

import pytest

from application.bus_motion import create_pcw_project, diagnose_cam_curve
from gxw.container_writer import validate_cfb_streams
from gxw.pcw import read_pcw
from gxw.protection import GXWProtectionError
from plc import cam, iut
from tests.test_motion_projects import _coordinate, pcw_project
from tools.flying_shear_sampling import flying_shear


def coordinates(number=12):
    return dict(cam_number=number, points=[dict(master=x, position=y) for x, y in
                [(0, 0), (250, -125), (500, 0), (750, 150), (1000, 0)]])


def design():
    table, windows, motor, limits = flying_shear()
    return dict(cam_number=1, points=[asdict(p) for p in table.points], sync=[asdict(w) for w in windows],
                motor=asdict(motor), sampling=dict(strategy="constrained", max_points=64, divisions=600,
                                                  **asdict(limits)))


def _iut(blob):
    return validate_cfb_streams(validate_cfb_streams(blob)["_hdb"])["1"]


@pytest.mark.parametrize("count", [2, 4, 16])
def test_create_multiple_cams_and_axes(tmp_path, count):
    template, out = tmp_path / "blank.pcw", tmp_path / "new.pcw"
    original = pcw_project("QD77MS" + str(count), count)
    template.write_bytes(original)
    table = flying_shear()[0]
    csv = tmp_path / "cam.csv"
    csv.write_bytes(table.export())
    edits = [dict(axis=1, speed_limit=140000), dict(axis=count, pulses_per_revolution=22000,
                                                    travel_per_revolution=12345)]
    result = create_pcw_project(template_path=template, output_path=out, axes=edits,
                                cams=[coordinates(), dict(cam_number=7, csv_path=csv, stroke=400)])
    assert result["published"] and result["validation"] == "offline_readback"
    assert result["output_policy"] == "draft" and result["motion_check"]["status"] == "not_checked"
    assert template.read_bytes() == original and csv.read_bytes() == table.export()
    raw = out.read_bytes()
    after = read_pcw(raw)
    assert after.axes[0].speed_limit_raw == 140000
    assert (after.axes[-1].pulses_per_revolution, after.axes[-1].travel_per_revolution_raw) == (22000, 12345)
    assert after.axes[1:-1] == read_pcw(original).axes[1:-1]
    assert after.select_cam(7).coordinate_table().points == table.points and after.select_cam(7).stroke == 400
    assert after.select_cam(12).stroke == 150 and after.select_cam(12).points[1] == (250, -125)
    assert len(diagnose_cam_curve(path=out)["cams"]) == 2
    data, before = _iut(raw), _iut(original)
    entries, old = iut._directory(data)[2], iut._directory(before)[2]
    assert len(entries) == len(old) + 4 and list(entries)[:len(old)] == list(old)
    for name, entry in old.items():
        if name not in {r"99999\9000\10000\1000", f"99999\\9000\\{count * 10000}\\1000"}:
            assert data[entry.start:entry.end] == before[entry.start:entry.end]
    key, = (k for k in entries if k.startswith(r"No.012_\1903000C_"))
    label, body = entries[key], entries[r"99999\7000\12"]
    assert unpack_from("<IIIH", data, label.payload - 12) == (0x80001000, 0, 2, 0x1903)
    assert unpack_from("<III", data, body.payload - 12) == (0x500, 0, 33285 + 5 * 16 + 74)
    assert unpack_from("<HII", data, body.payload + 35) == (12, 5, 3)
    assert unpack_from("<HdHdI", data, body.payload + 33261) == (3, 1000, 3, 150, 5)
    assert unpack_from("<II", data, body.end - 74) == (1, 66)
    with pytest.raises(FileExistsError):
        create_pcw_project(template_path=template, output_path=out, cams=[coordinates()])
    assert out.read_bytes() == raw


def test_default_template_preview_checked_and_cancel(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    template = tmp_path / "gxworks-agent/templates/QD77MS2.pcw"
    out = tmp_path / "checked.pcw"
    with pytest.raises(ValueError, match="template_path"):
        create_pcw_project(cams=[coordinates()], output_path=out)
    template.parent.mkdir(parents=True)
    template.write_bytes(pcw_project("QD77MS4", 4))
    with pytest.raises(ValueError, match="default"):
        create_pcw_project(cams=[coordinates()], output_path=out)
    template.write_bytes(pcw_project())
    preview = create_pcw_project(cams=[coordinates(256)], output_policy="preview")
    assert not preview["published"] and preview["cams"][0]["point_count"] == 5
    args = dict(cams=[design(), coordinates()], output_path=out)
    blocked = create_pcw_project(**args)
    assert blocked["motion_check"]["unchecked_cams"] == [12] and not out.exists()
    for schedule in ((True,), (False, True)):
        ticks = iter(schedule)
        result = create_pcw_project(cams=[coordinates()], output_path=out, cancelled=lambda: next(ticks))
        assert result["motion_check"]["status"] == "cancelled" and not out.exists()
    args["cams"][1]["motor"] = dict(master_rpm=1, position_units_per_load_rev=1000, motor_to_load_ratio=1,
                                     max_rpm=5)
    result = create_pcw_project(**args)
    assert result["published"] and result["output_policy"] == "checked"
    assert result["motion_check"]["status"] == "passed" and result["point_count"] == 21
    assert result["cam_storage_bytes"] == 168 and result["hardware_configuration"] == "inherited_from_template"
    assert read_pcw(out.read_bytes()).select_cam(1).resolution == 16


@pytest.mark.parametrize("cams, axes, message", [
    ([], [], "between"), ([coordinates(), coordinates()], [], "distinct"),
    ([coordinates(0)], [], "1..256"), ([coordinates(True)], [], "1..256"), ([coordinates(257)], [], "1..256"),
    ([coordinates(), dict(coordinates(1), stroke=120)], [], "stroke"),
    ([dict(coordinates(), cycle_length=1200)], [], "cycle_length"),
    ([dict(coordinates(), cycle_advance=1)], [], "cycle_advance"),
    ([dict(coordinates(), points=[dict(master=0, position=0)] * 2)], [], "increase"),
    ([coordinates()], [dict(axis=1, speed_limit=4), dict(axis=1, speed_limit=8)], "each axis"),
    ([coordinates()], [dict(axis=1, speed_limit=-1)], "positive"),
    ([coordinates()], [dict(axis=3, speed_limit=1)], "existing"),
])
def test_invalid_inputs_do_not_write(tmp_path, cams, axes, message):
    template, out = tmp_path / "empty.pcw", tmp_path / "new.pcw"
    original = pcw_project()
    template.write_bytes(original)
    with pytest.raises(ValueError, match=message):
        create_pcw_project(template_path=template, output_path=out, cams=cams, axes=axes)
    assert template.read_bytes() == original and not out.exists()


def test_csv_selectors_protection_and_template_integrity(tmp_path):
    template, out = tmp_path / "empty.pcw", tmp_path / "new.pcw"
    params = dict(template_path=template, output_path=out)
    for raw, error in [(pcw_project(protected=True), GXWProtectionError), (pcw_project(invalid_digest=True), ValueError),
                       (pcw_project(cam=_coordinate()), ValueError)]:
        template.write_bytes(raw)
        with pytest.raises(error):
            create_pcw_project(**params, cams=[coordinates()])
    template.write_bytes(pcw_project())
    csv = tmp_path / "input.csv"
    csv.write_bytes(flying_shear()[0].export())
    for item in [dict(cam_number=3, csv_path=csv), dict(coordinates(), csv_path=csv), dict(cam_number=1)]:
        with pytest.raises(ValueError, match="Cam "):
            create_pcw_project(**params, cams=[item])
    with pytest.raises(FileExistsError):
        create_pcw_project(template_path=template, output_path=template, cams=[coordinates()])
    assert not out.exists()


def test_fixed_sampling_preserves_other_table_and_accepts_larger_stroke(tmp_path):
    template, out = tmp_path / "empty.pcw", tmp_path / "sampled.pcw"
    template.write_bytes(pcw_project())
    ramp = dict(cam_number=256, points=[dict(master=0, position=0), dict(master=100, position=10)],
                cycle_advance=10, cycle_length=100, stroke=20)
    result = create_pcw_project(template_path=template, output_path=out,
                                cams=[dict(coordinates(), point_count=17, stroke=350), ramp])
    assert result["point_count"] == 19 and result["cam_storage_bytes"] == 152
    saved = read_pcw(out.read_bytes())
    assert saved.select_cam(12).resolution == 17 and saved.select_cam(12).stroke == 350
    assert saved.select_cam(256).points == ((0, 0), (100, 10))
    assert any(key.startswith(r"No.256_\19030100_") for key in iut._directory(_iut(out.read_bytes()))[2])


def test_combined_storage_limit():
    points = tuple(cam.Point(i, 0) for i in range(cam.MAX_COORDINATE_POINTS))
    specs = [iut.CoordinateCam(i, cam.CamTable(points, (), b""), 1) for i in (1, 2, 3)]
    with pytest.raises(ValueError, match="262144"):
        iut.create_coordinate_cams(_iut(pcw_project()), specs)
