# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exercise the same cam requests against both offline project writers."""
from struct import unpack_from

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.bus_motion import create_gx3_cam_project, create_pcw_project, diagnose_cam_curve
from gx3.container import read_container
from gx3.motion import read_rd77_motion
from gxw.pcw import read_pcw
from plc import cam, iut
from tests.test_gx3_offline import archive
from tests.test_motion_projects import motion_iut, pcw_project
from tests.test_pcw_creation import coordinates, design

MEMBER = "123456789abcdef0_RD77GF4_202600000000001.iut"
SECOND = "123456789abcdef1_RD77GF4_202600000000002.iut"


def blank(unit=3):
    return motion_iut("RD77GF4", 4, None, axis_unit=unit)


def test_default_gx3_and_pcw_share_solver_coordinates_and_axis_edits(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    templates = tmp_path / "gxworks-agent/templates"
    templates.mkdir(parents=True)
    with pytest.raises(ValueError, match="RD77GF4"):
        create_gx3_cam_project(cams=[coordinates()], output_policy="preview")
    gx, pcw = tmp_path / "new.gx3", tmp_path / "new.pcw"
    (templates / "RD77GF4.gx3").write_bytes(archive({MEMBER: blank()}))
    (templates / "QD77MS2.pcw").write_bytes(pcw_project())
    axes = [dict(axis=1, pulses_per_revolution=24000, travel_per_revolution=12000, speed_limit=140000)]
    cams = [dict(design(), cam_number=2, stroke=400), coordinates()]
    blocked = create_gx3_cam_project(output_path=gx, axes=axes, cams=cams)
    assert blocked["motion_check"]["unchecked_cams"] == [12] and not gx.exists()
    cams[1]["motor"] = dict(master_rpm=1, position_units_per_load_rev=1000, motor_to_load_ratio=1, max_rpm=5)
    r = create_gx3_cam_project(output_path=gx, axes=axes, cams=cams)
    q = create_pcw_project(output_path=pcw, axes=axes, cams=cams)
    assert r["published"] and q["published"] and r["module_member"] == MEMBER
    assert r["cams"] == q["cams"] and r["point_count"] == 21
    assert r["cam_storage_bytes"] == 4096 and q["cam_storage_bytes"] == 168
    assert not r["cam_storage_estimated"]
    saved = read_rd77_motion(gx.read_bytes())[MEMBER]
    qd = read_pcw(pcw.read_bytes())
    assert saved.cams == qd.cams and saved.axes[0] == qd.axes[0]
    assert saved.axes[1:] == iut.read_motion_iut(blank()).axes[1:]
    raw = read_container(gx.read_bytes()).members[MEMBER]
    items = iut._directory(raw)[2]
    assert any(key.startswith(r"No.0012_\1903000C_") for key in items)
    body = items[r"99999\7000\12"]
    assert body.end - body.payload == 33285 + 16 * 5 + 1704
    assert unpack_from("<II", raw, body.end - 1704) == (2, 66)
    assert raw[body.end - 1622:body.end - 14] == b"0\0" * 804
    assert unpack_from("<HHIIH", raw, body.end - 14) == (0, 1041, 1, 1, 1)


def test_only_selected_gx3_instance_changes(tmp_path):
    template, output = tmp_path / "both.gx3", tmp_path / "new.gx3"
    target = blank(0).replace("202600000000001".encode("utf-16le"), "202600000000002".encode("utf-16le"))
    members = {MEMBER: blank(), SECOND: target, "program.bin": b"unrelated"}
    original = archive(members)
    template.write_bytes(original)
    args = dict(template_path=template, output_path=output, cams=[coordinates(1024)],
                axes=[dict(axis=4, travel_per_revolution=40000)])
    with pytest.raises(ValueError, match="Select module_member"):
        create_gx3_cam_project(**args)
    template.write_bytes(archive({MEMBER: blank(), SECOND: blank()}))
    with pytest.raises(ValueError, match="instance differs"):
        create_gx3_cam_project(**args, module_member=SECOND)
    assert not output.exists()
    template.write_bytes(original)
    report = create_gx3_cam_project(**args, module_member=SECOND)
    assert report["axes"][3]["unit_code"] == 0 and report["axes"][3]["travel_per_revolution_raw"] == 40000
    after = read_container(output.read_bytes()).members
    assert after == {**members, SECOND: after[SECOND]} and original == template.read_bytes()
    assert any(key.startswith(r"No.1024_\19030400_") for key in iut._directory(after[SECOND])[2])
    assert diagnose_cam_curve(path=output, module_member=SECOND)["cam"]["number"] == 1024


@pytest.mark.parametrize("suffix,create,limit", [
    (".pcw", create_pcw_project, 256), (".gx3", create_gx3_cam_project, 1024),
])
def test_native_csv_and_non_destructive_append(tmp_path, suffix, create, limit):
    source, first, final = [tmp_path / (label + suffix) for label in ("blank", "first", "final")]
    source.write_bytes(pcw_project() if suffix == ".pcw" else archive({MEMBER: blank()}))
    csv = tmp_path / "signed.csv"
    csv.write_bytes(b"[HEADER],0x0101,0x0000," + b"0" * 804 + b",1041,0,0\r\n"
                    b"12\r\n101\r\n3\r\n0\r\n0\r\n0\r\n0\r\n250\r\n-125\r\n500\r\n0\r\n500,0x03\r\n500,0x03\r\nEOF\r\n")
    spec = dict(cam_number=12, csv_path=csv)
    with pytest.raises(ValueError, match="native CSV stroke"):
        create(template_path=source, output_path=first, cams=[dict(spec, stroke=200)])
    create(template_path=source, output_path=first, cams=[spec])
    original = first.read_bytes()
    args = dict(template_path=first, output_path=final)
    with pytest.raises(ValueError, match="append=true"):
        create(**args, cams=[coordinates(1)])
    for batch, message in (([coordinates(1), coordinates()], "already exist"),
                           ([coordinates(1)] * 2, "distinct"), ([coordinates(limit + 1)], "distinct")):
        with pytest.raises(ValueError, match=message):
            create(**args, append=True, cams=batch)
    assert not final.exists()
    result = create(**args, append=True, cams=[dict(coordinates(limit), point_count=17)])
    assert result["preserved_cam_numbers"] == [12] and result["point_count"] == 17
    assert result["cam_storage_bytes"] == (160 if suffix == ".pcw" else 4096)
    assert first.read_bytes() == original
    old = diagnose_cam_curve(path=first)["cam"]
    assert old["stroke"] == 500 and old["points"][1] == (250, -125)
    assert diagnose_cam_curve(path=final, cam_number=12)["cam"] == old
    assert diagnose_cam_curve(path=final, cam_number=limit)["point_count"] == 17


def test_gx3_invalid_template_and_axis_edits_publish_nothing(tmp_path):
    template, output = tmp_path / "blank.gx3", tmp_path / "final.gx3"
    args = dict(template_path=template, output_path=output, cams=[coordinates()])
    template.write_bytes(archive({"config": b"empty"}))
    with pytest.raises(ValueError, match="extended parameters"):
        create_gx3_cam_project(**args)
    template.write_bytes(archive({MEMBER: blank()}))
    for axes in ([dict(axis=5, speed_limit=4)], [dict(axis=1, speed_limit=1)] * 2,
                 [dict(axis=1, speed_limit=1_000_000_001)],
                 [dict(axis=1, speed_limit=1), dict(axis=2, speed_limit=-1)]):
        with pytest.raises(ValueError):
            create_gx3_cam_project(**args, axes=axes)
    with pytest.raises(ValueError, match="extension"):
        create_gx3_cam_project(**dict(args, output_path=output.with_suffix(".pcw")))
    assert not output.exists() and not output.with_suffix(".pcw").exists()


def test_rd77_capacity_follows_native_csv_blocks():
    # Native size calculation on nine 158-point cams with CSV lengths 2035..2043.
    specs = []
    for n in range(1, 10):
        points = tuple(cam.Point(i, 10 if 0 < i < n else i % 2 if i < 157 else 0) for i in range(158))
        specs.append(iut.CoordinateCam(n, cam.CamTable(points, (), b""), 10))
    motion = iut.read_motion_iut(iut.create_coordinate_cams(blank(), specs))
    assert motion.cam_storage_bytes == 28672
    layout = iut.RD77_LAYOUT
    assert [layout.stored_bytes(c) for c in motion.cams] == [2048] * 4 + [4096] * 5
    layout.check_storage(3145728)
    with pytest.raises(ValueError, match="3145728"):
        layout.check_storage(3145729)


def test_coordinate_limits_follow_destination_even_for_cross_format_input(tmp_path):
    qd, rd = tmp_path / "template.pcw", tmp_path / "template.gx3"
    qd.write_bytes(pcw_project())
    rd.write_bytes(archive({MEMBER: blank()}))
    points = (cam.Point(0, 0), cam.Point(35000, 2000), cam.Point(70000, 0))
    table = cam.CamTable(points, (), b"", point_limit=iut.RD77_LAYOUT.point_limit)
    maximum, _ = cam.adjust(table, point_count=65535)
    with pytest.raises(ValueError, match="65535"):
        cam.adjust(table, point_count=65536)
    spec = iut.CoordinateCam(1, maximum, 2000)
    raw = iut.create_coordinate_cams(blank(), [spec])
    assert iut.read_motion_iut(raw).select_cam().coordinate_table().points == maximum.points
    with pytest.raises(ValueError, match="16384"):
        iut.create_coordinate_cams(motion_iut("QD77MS2", 2, None), [spec])
    source = tmp_path / "rd.csv"
    source.write_bytes(cam.CamTable(maximum.points, (b"1", b"101", b"", b"0", b"0"),
                       b"70000,0x03\r\n2000,0x03\r\nEOF", preamble=b"[HEADER],0x0101,0x0000," + b"0" * 804
                       + b",1041,0,0", point_limit=65535).export())
    assert cam.parse_csv(source.read_bytes()).points == maximum.points
    with pytest.raises(ValueError, match="16384"):
        create_pcw_project(template_path=qd, cams=[dict(cam_number=1, csv_path=source)], output_policy="preview")
    request = design()
    request["sampling"]["max_points"] = 65535
    preview = create_gx3_cam_project(template_path=rd, output_policy="preview", cams=[request])
    assert preview["point_count"] == 16 and preview["motion_check"]["status"] == "passed"
