# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from struct import pack_into, unpack_from

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.bus_motion import (configure_motion_project, create_gx3_cam_project, create_pcw_project,
                                    inspect_motion_project)
from gx3.container import read_container
from gxw.pcw import pcw_iut
from plc.iut import _directory, read_motion_iut
from tests.test_gx3_cam_creation import MEMBER, SECOND
from tests.test_gx3_offline import archive
from tests.test_motion_projects import _record, motion_iut, pcw_project

CAM = dict(cam_number=2, stroke=400, points=[dict(master=t, position=p)
                                             for t, p in [(0, 0), (750, 400), (1500, 0)]])
CONFIG = dict(
    axis_parameters=[dict(axis=1, acceleration_ms=310, deceleration_ms=415, acceleration_1_ms=720,
                          deceleration_2_ms=825, home_address=-500, home_speed=6000, creep_speed=210)],
    positions=[dict(axis=1, number=1, method="absolute", pattern="continue", acceleration=1, deceleration=2,
                    address=1500, speed=12000, m_code=20, dwell_ms=200),
               dict(axis=1, number=2, method="incremental", address=-1500, speed=10000),
               dict(axis=1, number=3, method="absolute", address=100, speed=16000)],
    blocks=[dict(axis=1, number=0, steps=[1, 3]),
            dict(axis=1, number=1, steps=[dict(position=3, start="wait", parameter=1)],
                 conditions=[dict(number=1, target=3, operator=1, address=120, p1=10)])],
    synchronous_axes=[dict(axis=2, main_axis=1, cam_number=2, gear_numerator=3, gear_denominator=2,
                           clutch_mode=2, clutch_off_mode=4, cam_phase_advance_us=-80, output_smoothing_ms=20)],
    marks=[dict(number=2, compensation_us=-7, upper=9, lower=4)],
)


def project(model, assigned=False):
    count = {"QD77MS2": 2, "QD77MS4": 4, "QD77MS16": 16, "RD77GF4": 4}[model]
    rd = model == "RD77GF4"
    inputs = bytearray(1344 if count == 16 else 320)
    for i in range(4):
        pack_into("<HIII", inputs, 80 * i + 22, 3, 1, 1, 4000)
    extra = [_record("99999\\6000\\200", bytes(448 if rd else 352 if count == 16 else 88)),
             _record("99999\\9000\\5003" if count == 16 else "99999\\9000\\5000", inputs)]
    if count != 16:
        extra.append(_record("99999\\9000\\5002", bytes(16)))
    if model == "QD77MS2":
        commands = bytearray(5120)
        for i in range(2):
            pack_into("<H", commands, 320 * i, 3)
            pack_into("<III", commands, 320 * i + 20, 200000, 1000, 1000)
            extra.append(_record(f"99999\\9000\\{(201 + i) * 10000}\\2000", bytes(4000)))
        extra.append(_record("99999\\9000\\5004", commands))
    for a in range(1, count + 1):
        output, clutch = bytearray(54), bytearray(102)
        for n in (2, 3, 5, 9, 11):
            pack_into("<H", output, n * 2, 1)
        for n in (17, 18, 20):
            pack_into("<H", clutch, n * 2, 1)
        drive = bytearray(64 if rd else 962)
        if assigned:
            pack_into("<H", drive, 0, 4098 if rd else 32)
        for kind, data in ((5000, output), (5001, clutch), (3000, bytes(2000)),
                           (2000, bytes(24000 if rd else 12000)), (1300 if rd else 1100, drive)):
            extra.append(_record(f"99999\\9000\\{a * 10000}\\{kind}", data))
    if rd:
        return archive({MEMBER: motion_iut(model, count, None, extra_records=extra), "other": b"opaque"})
    return pcw_project(model, count, extra_records=extra)


def payload(raw, key):
    entry = _directory(raw)[2][key]
    return raw[entry.payload:entry.end]


@pytest.mark.parametrize("model", ["QD77MS2", "QD77MS4", "QD77MS16", "RD77GF4"])
def test_create_and_edit_motion(tmp_path, model):
    rd = model == "RD77GF4"
    suffix = ".gx3" if rd else ".pcw"
    source, profile, result, copy = [tmp_path / (name + suffix) for name in ("in", "drive", "out", "copy")]
    original = project(model)
    source.write_bytes(original)
    profile.write_bytes(project(model, True))
    create = create_gx3_cam_project if rd else create_pcw_project
    motion = dict(CONFIG, system_path=profile)
    if rd:
        motion["axis_parameters"] = [dict(home_method=8, **{k: v for k, v in CONFIG["axis_parameters"][0].items()
                                                           if k != "creep_speed"})]
    else:
        motion.update(amplifiers=[dict(axis=1, virtual=True)])
    info = create(template_path=source, output_path=result, cams=[CAM], motion=motion)
    assert info["published"] and source.read_bytes() == original and info["hardware_configuration"] == "configured"
    raw = read_container(result.read_bytes()).members[MEMBER] if rd else pcw_iut(result.read_bytes())
    assert payload(raw, "unknown") == b"unrelated motion data"
    assert read_motion_iut(raw).select_cam(2).stroke == 400
    # Native Q and R editors use different strides. Da.3/4 occupy bits 4..7.
    table = payload(raw, "99999\\9000\\10000\\2000")
    assert unpack_from("<HHHHIi", table) == (0x0191, 20, 200, 0, 12000, 1500)
    assert unpack_from("<i", table, (40 if rd else 20) + 12)[0] == -1500
    blocks = payload(raw, "99999\\9000\\10000\\3000")
    assert unpack_from("<HH", blocks) == (0x8001, 3)
    assert unpack_from("<H", blocks, 500) == (0x201,)
    assert unpack_from("<HHIi", blocks, 600) == (0x103, 0, 120, 10)
    assert unpack_from("<H", payload(raw, "99999\\9000\\20000\\5001"))[0] == 0x42
    mark = payload(raw, "99999\\6000\\200")
    assert unpack_from("<h", mark, 36 if rd else 24)[0] == -7
    assert unpack_from("<ii", mark, 42 if rd else 30) == (9, 4)
    saved = inspect_motion_project(path=result, first=2, count=1)
    p = saved["motion"]
    assert p["findings"] == []
    assert p["plc_interface"][0]["cd3_word"] == (4300 if rd or model == "QD77MS16" else 1500)
    assert p["plc_interface"][0]["blocks"][1] == dict(block=1, cd3_value=7001, cd4_points=[1])
    assert p["plc_interface"][1]["cd380_bit"] == 1 and p["plc_interface"][1]["cd400_word"] == 44100
    assert saved["next_position"] == 3 and [row["number"] for row in p["positions"]] == [2]
    assert p["axis_parameters"][0]["home_address"] == -500 and p["servo_inputs"][0]["input_type"] == 1
    assert p["synchronous_axes"][1]["cycle_length"] == 1500 and p["synchronous_axes"][1]["stroke"] == 400
    assert p["system"][0]["module_setting"] == 4098 if rd else p["system"][0]["virtual"]
    change = dict(positions=[dict(axis=1, number=2, address=-300)])
    preview = configure_motion_project(path=result, motion=change, output_path=copy, preview=True)
    assert preview["changed"] and not copy.exists() and not preview["published"]
    modified = configure_motion_project(path=result, motion=change, output_path=copy)
    assert modified["motion"]["positions"][0]["address"] == -300
    again = configure_motion_project(path=copy, motion=change, preview=True)
    assert not again["changed"]
    assert inspect_motion_project(path=copy, sections=["cams", "blocks"])["motion"] == {
        "cams": p["cams"], "blocks": p["blocks"]}
    with pytest.raises(FileExistsError):
        configure_motion_project(path=result, motion=change, output_path=copy)


@pytest.mark.parametrize("change, message", [
    (dict(positions=[dict(axis=1, number=2, clear=True)]), "requires following"),
    (dict(positions=[dict(axis=1, number=3, clear=True)]), "missing position"),
    (dict(positions=[dict(axis=1, number=1, speed=125000)]), "Pr.8"),
    (dict(axis_parameters=[dict(axis=1, bias_speed=11000, creep_speed=11000, home_speed=12000)]), "Pr.7"),
    (dict(blocks=[dict(axis=1, number=1, conditions=[dict(number=1, clear=True)])]), "missing condition"),
    (dict(marks=[dict(number=2, clear=True, signal=1)]), "Clear one mark"),
    (dict(blocks=[dict(axis=1, number=0, steps=[10])]), "missing position"),
    (dict(blocks=[dict(axis=1, number=1, steps=[dict(position=1, start="wait", parameter=2)])]), "condition"),
    (dict(axis_parameters=[dict(axis=1, acceleration_ms=False)]), "Pr.9"),
    (dict(axis_parameters=[dict(axis=1, home_speed=50)]), "creep_speed"),
    (dict(axis_parameters=[dict(axis=1, upper_limit=1)]), "position 1"),
    (dict(synchronous_axes=[dict(axis=2, gear_denominator=0)]), "Pr.404"),
    (dict(synchronous_axes=[dict(axis=2, cycle_length=42)]), "cycle length"),
    (dict(synchronous_axes=[dict(axis=2, main_axis=2)]), "Circular"),
    (dict(synchronous_axes=[dict(axis=1, main_axis=2)]), "Circular"),
    (dict(synchronous_axes=[dict(axis=2, cam_number=4)]), "cam number"),
    (dict(servo_inputs=[dict(axis=1, input_type=0)]), "disabled"),
    (dict(marks=[dict(number=1, signal=3)]), "signal exceeds"),
    (dict(positions=[dict(axis=1, number=1, address=0)] * 2), "Duplicate"),
    (dict(marks=[dict(number=1, link_bit=5)]), "mark detection"),
    (dict(unknown=[]), "named"),
])
def test_no_publication_on_broken_link(tmp_path, change, message):
    blank, source, target = [tmp_path / name for name in ("blank.pcw", "seed.pcw", "copy.pcw")]
    blank.write_bytes(project("QD77MS2"))
    create_pcw_project(template_path=blank, output_path=source, cams=[CAM], motion=CONFIG)
    original = source.read_bytes()
    with pytest.raises(ValueError, match=message):
        configure_motion_project(path=source, output_path=target, motion=change)
    assert not target.exists() and source.read_bytes() == original


def test_clear_conditions_and_marks_preserves_other_rows(tmp_path):
    blank, source, target = [tmp_path / name for name in ("blank.pcw", "seed.pcw", "copy.pcw")]
    blank.write_bytes(project("QD77MS2"))
    create_pcw_project(template_path=blank, output_path=source, cams=[CAM], motion=CONFIG)
    change = dict(marks=[dict(number=2, clear=True)],
                  blocks=[dict(axis=1, number=1, steps=[], conditions=[dict(number=1, clear=True)])])
    configure_motion_project(path=source, output_path=target, motion=change)
    data = inspect_motion_project(path=target)["motion"]
    assert data["findings"] == [] and data["marks"] == []
    assert [b["number"] for b in data["blocks"]] == [0]
    assert [p["number"] for p in data["positions"]] == [1, 2, 3]


def test_choose_module_and_profile(tmp_path):
    source, target = tmp_path / "in.gx3", tmp_path / "copy.gx3"
    members = read_container(project("RD77GF4")).members
    second = members[MEMBER].replace("202600000000001".encode("utf-16le"), "202600000000002".encode("utf-16le"))
    source.write_bytes(archive({**members, SECOND: second}))
    with pytest.raises(ValueError, match="module_member"):
        inspect_motion_project(path=source)
    configure_motion_project(path=source, module_member=SECOND, output_path=target, motion={"marks": CONFIG["marks"]})
    assert read_container(target.read_bytes()).members[MEMBER] == members[MEMBER]
    assert inspect_motion_project(path=target, module_member=SECOND, sections=["marks"])["motion"]["marks"][0]["lower"] == 4
    q2, q4 = tmp_path / "2.pcw", tmp_path / "4.pcw"
    q2.write_bytes(project("QD77MS2"))
    q4.write_bytes(project("QD77MS4"))
    with pytest.raises(ValueError, match="same Simple Motion"):
        configure_motion_project(path=q2, motion={"system_path": q4}, preview=True)
    with pytest.raises(ValueError, match="cancelled"):
        configure_motion_project(path=q2, motion={"marks": CONFIG["marks"]}, preview=True, cancelled=lambda: True)


@pytest.mark.parametrize("model", ["QD77MS2", "QD77MS4", "QD77MS16", "RD77GF4"])
def test_encoder_drives_cam_and_retains_servo_settings(tmp_path, model):
    rd = model == "RD77GF4"
    suffix = ".gx3" if rd else ".pcw"
    source, target = [tmp_path / (name + suffix) for name in ("in", "out")]
    source.write_bytes(project(model))
    create = create_gx3_cam_project if rd else create_pcw_project
    encoder = dict(axis=4, encoder_type=201, numerator=3, denominator=2, cycle_length=2400,
                   smoothing_ms=40, phase_advance_us=-45, phase_filter_ms=25, rotation_limit=2)
    if model != "QD77MS16":
        encoder["resolution"] = 8192
    config = dict(servo_inputs=[dict(axis=1, input_type=2)],
                  encoder_inputs=[encoder, dict(axis=1, encoder_type=101)],
                  synchronous_axes=[dict(axis=2, main_axis=804, cam_number=2)])
    create(template_path=source, cams=[CAM], motion=config, output_path=target)
    data = inspect_motion_project(path=target)["motion"]
    assert not data["findings"] and data["servo_inputs"][0]["input_type"] == 2
    assert data["synchronous_axes"][1]["main_axis"] == 804
    assert encoder.items() <= data["encoder_inputs"][3].items()
    raw = read_container(target.read_bytes()).members[MEMBER] if rd else pcw_iut(target.read_bytes())
    inputs = payload(raw, "99999\\9000\\5003" if model == "QD77MS16" else "99999\\9000\\5000")
    assert unpack_from("<HHiIIHiHH", inputs, 260) == (201, 3, 3, 2, 2400, 40, -45, 25, 2)
    if model != "QD77MS16":
        assert unpack_from("<i", payload(raw, "99999\\9000\\5002"), 12)[0] == 8192
    else:
        with pytest.raises(ValueError, match="Pr.329"):
            configure_motion_project(path=target, preview=True, motion=dict(encoder_inputs=[dict(axis=4, resolution=3)]))
    for edit, reason in [({"encoder_type": 0}, "Disabled"), ({"unit_code": 0}, "pulse axes"),
                         ({"encoder_type": 1 if rd else 301}, "Pr.320"), ({"denominator": 0}, "Pr.323")]:
        with pytest.raises(ValueError, match=reason):
            configure_motion_project(path=target, preview=True, motion=dict(encoder_inputs=[dict(axis=4, **edit)]))


def test_command_axes_are_separate_from_servo_positions(tmp_path):
    source, target = [tmp_path / name for name in ("blank.pcw", "cam.pcw")]
    source.write_bytes(project("QD77MS2"))
    config = dict(command_axes=[dict(axis=1, enabled=1, cycle_length=4369, speed_limit=123456)],
                  command_positions=[dict(axis=1, number=99, method="absolute", pattern="continue", speed=13000, address=2222),
                                     dict(axis=1, number=100, method="incremental", speed=5000, address=-2222)],
                  synchronous_axes=[dict(axis=2, main_axis=201, cam_number=2)])
    create_pcw_project(template_path=source, output_path=target, cams=[CAM], motion=config)
    info = inspect_motion_project(path=target, first=99, count=2)
    data = info["motion"]
    assert not data["positions"] and not data["findings"]
    assert data["command_axes"][0]["cycle_length"] == 4369
    assert data["command_positions"][1]["address"] == -2222
    raw = pcw_iut(target.read_bytes())
    assert unpack_from("<IH", payload(raw, "99999\\9000\\5004"), 300) == (4369, 1)
    assert unpack_from("<Ii", payload(raw, "99999\\9000\\2010000\\2000"), 99 * 40 + 8) == (5000, -2222)
    with pytest.raises(ValueError, match="Disabled command"):
        configure_motion_project(path=target, preview=True, motion=dict(command_axes=[dict(axis=1, enabled=0)]))
    with pytest.raises(ValueError, match="requires following"):
        configure_motion_project(path=target, preview=True, motion=dict(command_positions=[dict(axis=1, number=100, clear=True)]))
    for model in ("QD77MS4", "RD77GF4"):
        source = tmp_path / ("old.pcw" if model == "QD77MS4" else "old.gx3")
        source.write_bytes(project(model))
        with pytest.raises(ValueError, match="Command generation"):
            configure_motion_project(path=source, preview=True, motion=config)


@pytest.mark.parametrize("model,count", [("QD77MS2", 2), ("QD77MS4", 4), ("QD77MS16", 16), ("RD77GF4", 4)])
def test_simultaneous_start_cross_axis_reference(tmp_path, model, count):
    suffix = ".gx3" if model == "RD77GF4" else ".pcw"
    source, edited = tmp_path / ("in" + suffix), tmp_path / ("copy" + suffix)
    source.write_bytes(project(model))
    pair = {"axis": count, "position": 600}
    row = dict(axis=1, number=600, method="absolute", address=-1500, speed=1000)
    motion = dict(positions=[row, dict(row, axis=count)],
                  blocks=[dict(axis=1, number=4, steps=[dict(position=600, start="simultaneous", parameter=10)],
                               conditions=[dict(number=10, simultaneous=[pair])])],
                  marks=[dict(number=1, lower=200, upper=-100, mode_count=-3)])
    info = configure_motion_project(path=source, motion=motion, output_path=edited)
    assert info["motion"]["blocks"][0]["conditions"] == [dict(number=10, simultaneous=[pair])]
    assert info["motion"]["plc_interface"][0]["blocks"][0]["cd3_value"] == 7004
    with pytest.raises(ValueError, match="simultaneous reference"):
        configure_motion_project(path=edited, motion=dict(positions=[dict(axis=count, number=600, clear=True)]),
                                 preview=True)


def test_rd77_mark_link_and_model_specific_homing(tmp_path):
    source = tmp_path / "in.gx3"
    source.write_bytes(project("RD77GF4"))
    marks = [dict(number=1, link_type=19, link_number=17, link_bit=3, edge=1, compensation_us=-32, upper=1500,
                  lower=-220, mode_count=3, data_type=2, source_axis=1, buffer_address=0)]
    result = configure_motion_project(path=source, preview=True, motion=dict(
        marks=marks, axis_parameters=[dict(axis=1, unit_code=0, unit_multiplier=10, home_method=8)]))
    assert result["motion"]["marks"] == marks
    assert "creep_speed" not in result["motion"]["axis_parameters"][0]
    for change, message in [(dict(home_method=6), "Pr.43"), (dict(home_shift=1), "does not use")]:
        with pytest.raises(ValueError, match=message):
            configure_motion_project(path=source, motion=dict(axis_parameters=[dict(axis=1, **change)]), preview=True)


def test_synchronous_inputs_and_clutch_bits(tmp_path):
    seed, created, copy = [tmp_path / name for name in ("in.pcw", "cams.pcw", "copy.pcw")]
    seed.write_bytes(project("QD77MS4"))
    config = dict(CONFIG, synchronous_axes=[dict(CONFIG["synchronous_axes"][0], secondary_axis=3, auxiliary_axis=4,
                                                  auxiliary_clutch_mode=1, auxiliary_clutch_on_address=-90,
                                                  speed_change_gear=3, speed_change_numerator=4,
                                                  speed_change_denominator=5)])
    create_pcw_project(template_path=seed, output_path=created, cams=[CAM], motion=config)
    edit = dict(synchronous_axes=[dict(axis=2, clutch_off_mode=3)])
    report = configure_motion_project(path=created, output_path=copy, motion=edit)
    row = report["motion"]["synchronous_axes"][1]
    assert row["clutch_mode"] == 2 and row["clutch_off_mode"] == 3
    assert row["main_composite"] == row["auxiliary_composite"] == 17
    assert row["auxiliary_clutch_on_address"] == -90 and row["speed_change_denominator"] == 5
    assert [s["input_type"] for s in report["motion"]["servo_inputs"]] == [1, 0, 1, 1]
    with pytest.raises(ValueError, match="pulse axes"):
        configure_motion_project(path=copy, motion=dict(axis_parameters=[dict(axis=1, unit_code=0)]), preview=True)
    with pytest.raises(ValueError, match="explicitly disabled"):
        configure_motion_project(path=copy, motion=dict(edit, servo_inputs=[dict(axis=1, input_type=0)],
                                 synchronous_axes=[dict(axis=2, main_axis=1)]), preview=True)
