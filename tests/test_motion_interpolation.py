# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline Da.2 controls on native-sized Q and R axis records."""

import json
from pathlib import Path
from struct import unpack_from

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.bus_motion import (configure_motion_project, create_gx3_cam_project, create_pcw_project,
                                    inspect_motion_project)
from gx3.container import read_container
from gxw.pcw import pcw_iut
from tests.test_motion_settings import CAM, MEMBER, payload, project

EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


def source(tmp_path, model):
    path = tmp_path / ("start.gx3" if model == "RD77GF4" else "start.pcw")
    path.write_bytes(project(model))
    return path


def table(path, axis=1):
    data = path.read_bytes()
    raw = pcw_iut(data) if path.suffix == ".pcw" else read_container(data).members[MEMBER]
    return payload(raw, f"99999\\9000\\{axis * 10000}\\2000")


def line(n=1, *, axis=1, **fields):
    return dict({"axis": axis, "number": n, "method": "absolute", "speed": 1000, "address": 100}, **fields)


def group(*axes, **fields):
    return line(partners=[dict(axis=a, address=0) for a in axes], **fields)


@pytest.mark.parametrize("model", ["QD77MS2", "QD77MS4", "QD77MS16", "RD77GF4"])
def test_create_from_documented_examples(tmp_path, model):
    rd = model == "RD77GF4"
    path = source(tmp_path, model)
    output = tmp_path / ("out" + path.suffix)
    settings = json.loads((EXAMPLES / "motion-positioning.json").read_text(encoding="utf-8"))
    if rd:
        extra = json.loads((EXAMPLES / "motion-positioning-rd.json").read_text(encoding="utf-8"))
        settings["positions"][2:4] = extra["positions"]
    create = create_gx3_cam_project if rd else create_pcw_project
    create(template_path=path, output_path=output, motion=settings, cams=[CAM])
    data = inspect_motion_project(path=output, axes=[1], count=600)["motion"]
    assert not data["findings"]
    assert len(data["positions"]) == 12
    for expected, row in zip(settings["positions"], data["positions"]):
        assert expected.items() <= row.items()
    t = table(output)
    stride = 40 if rd else 20
    assert list(t[1:stride * 12:stride]) == [
        10, 14, 37 if rd else 6, 26 if rd else 9, 129, 131, 2, 132, 128, 130, 2, 1]
    assert unpack_from("<HHH", t, stride * 9) == (0x8201, 1, 12)
    assert unpack_from("<HHH", t, stride * 5) == (0x8300, 3, 0)
    assert unpack_from("<ii", table(output, 2), stride + 12) == (0, 1000)
    if rd:
        # Confirmed in PMConfigv2 and compared against a GX Works3 save.
        assert t[126:128] == b"\x20\x00"
        assert t[140:143] == b"\x03\x01\x02"
        assert t[100:102] == b"\x01\x02"
        assert unpack_from("<H", table(output, 3), 82) == (2,)
        assert unpack_from("<i", table(output, 3), 92) == (500,)
    elif model == "QD77MS16":
        assert t[6:8] == b"\x01\x00"
    else:
        assert t[0] == 4


@pytest.mark.parametrize("model", ["QD77MS4", "QD77MS16", "RD77GF4"])
def test_all_motion_methods_by_native_code(tmp_path, model):
    path = source(tmp_path, model)
    output = tmp_path / ("moves" + path.suffix)
    rows = {}
    axes = [16, 8, 2] if model == "QD77MS16" else [2, 3, 4]
    for count, start in enumerate((1, 10, 21, 26)):
        for i, method in enumerate(("absolute", "incremental", "feed", "forward", "reverse")):
            code = start + i + (6 if count == 1 and i >= 3 else 0)
            if i >= 3:
                peers = [dict(axis=a, speed=1000 + a) for a in axes[:count]]
                rows[code] = line(code, method=method, address=0, partners=peers)
            else:
                rows[code] = group(*axes[:count], method=method, number=code)
    for code, method in enumerate(("speed_position_forward", "speed_position_reverse",
                                   "position_speed_forward", "position_speed_reverse"), 6):
        rows[code] = line(code, method=method)
    for prefix, start in (("arc", 13), ("helical", 32)):
        if prefix == "helical" and model != "RD77GF4":
            continue
        for code, suffix in enumerate(("absolute_via", "incremental_via", "absolute_cw", "absolute_ccw",
                                       "incremental_cw", "incremental_ccw"), start):
            peers = [dict(axis=axes[0], address=0, arc_address=50 if suffix.endswith("via") else 0)]
            if prefix == "helical":
                peers.append(dict(axis=4, address=-500, pitches=999))
            rows[code] = line(code, axis=3, method=f"{prefix}_{suffix}", arc_address=50, partners=peers)
    assert sorted(rows) == list(range(1, 31)) + (list(range(32, 38)) if model == "RD77GF4" else [])
    settings = dict(positions=list(rows.values()), axis_parameters=[dict(axis=1, interpolation_speed=1)])
    configure_motion_project(path=path, output_path=output, motion=settings)
    data = inspect_motion_project(path=output, count=600)["motion"]
    assert data["findings"] == []
    by_id = {(r["axis"], r["number"]): r for r in data["positions"]}
    tables = {a: table(output, a) for a in (1, 3)}
    stride = len(tables[1]) // 600
    for code, expected in rows.items():
        axis = expected["axis"]
        assert tables[axis][(code - 1) * stride + 1] == code
        actual = by_id[axis, code]
        assert actual["method"] == expected["method"]
        assert actual.get("partners", []) == expected.get("partners", [])
    if model == "QD77MS16":
        assert unpack_from("<H", tables[1], 25 * stride + 6) == (0x017f,)


@pytest.mark.parametrize("model", ["QD77MS2", "RD77GF4"])
def test_update_zero_partner_and_release(tmp_path, model):
    path = source(tmp_path, model)
    saved = tmp_path / ("saved" + path.suffix)
    edited = tmp_path / ("edited" + path.suffix)
    configure_motion_project(path=path, output_path=saved, motion=dict(positions=[group(2), line(2, axis=2)]))
    data = inspect_motion_project(path=saved, axes=[2], count=1)["motion"]
    assert data["positions"] == [dict(axis=2, number=1, method="interpolation_axis", reference_axis=1, address=0)]
    assert data["plc_interface"][0]["positioning_numbers"] == [2]
    for row in (line(axis=2), dict(axis=2, number=1, clear=True), group(2, number=2)):
        with pytest.raises(ValueError, match="reference axis|overwrite"):
            configure_motion_project(path=saved, preview=True, motion=dict(positions=[row]))
    with pytest.raises(ValueError, match="missing position"):
        configure_motion_project(path=saved, preview=True, motion=dict(blocks=[dict(axis=2, number=0, steps=[1])]))
    change = dict(axis=1, number=1, partners=[dict(axis=2, address=-200)])
    configure_motion_project(path=saved, output_path=edited, motion=dict(positions=[change]))
    partial = configure_motion_project(path=edited, preview=True, motion=dict(positions=[dict(axis=1, number=1, speed=900)]))
    assert partial["motion"]["positions"][0]["partners"] == change["partners"]
    for action in [dict(clear=True), dict(partners=[])]:
        out = tmp_path / (next(iter(action)) + path.suffix)
        configure_motion_project(path=edited, output_path=out, motion=dict(positions=[dict(axis=1, number=1, **action)]))
        assert table(out, 2) == table(saved, 2)
        assert table(out, 1)[1] == (0 if "clear" in action else 1)
        if model == "RD77GF4":
            assert table(out, 1)[20:23] == bytes(3)


def test_native_options_and_axis_reassignment(tmp_path):
    path = source(tmp_path, "RD77GF4")
    saved = tmp_path / "before.gx3"
    edited = tmp_path / "after.gx3"
    row = group(2, 4, 3, degree_direction=1, m_code_timing=2, interpolation_speed=2)
    configure_motion_project(path=path, output_path=saved, motion=dict(positions=[row]))
    assert table(saved)[6:8] == bytes([0x26, 0])
    change = dict(axis=1, number=1, partners=[dict(axis=4, address=-195)], m_code_timing=0)
    configure_motion_project(path=saved, output_path=edited, motion=dict(positions=[change]))
    assert table(edited)[6:8] == bytes([0x24, 0])
    assert table(edited)[20:23] == bytes([3, 0, 0])
    assert unpack_from("<i", table(edited, 4), 12) == (-195,)
    assert inspect_motion_project(path=edited, axes=[3])["motion"]["positions"] == []


def test_q4_cyclic_order_and_command_axes(tmp_path):
    q4, q2 = source(tmp_path, "QD77MS4"), tmp_path / "q2.pcw"
    q2.write_bytes(project("QD77MS2"))
    valid = group(4, 1, axis=3)
    r = configure_motion_project(path=q4, motion=dict(positions=[valid]), preview=True)
    assert r["motion"]["positions"][0]["partners"] == valid["partners"]
    with pytest.raises(ValueError, match="cyclic"):
        configure_motion_project(path=q4, motion=dict(positions=[group(1, 4, axis=3)]), preview=True)
    rows = [line(method="speed_position_forward"), line(2, method="speed_position_reverse")]
    result = configure_motion_project(path=q2, motion=dict(command_positions=rows), preview=True)
    assert [r["method"] for r in result["motion"]["command_positions"]] == [r["method"] for r in rows]
    for item in (line(method="position_speed_forward"), line(method="feed"), group(2)):
        with pytest.raises(ValueError, match="command generation|Unknown command_positions"):
            configure_motion_project(path=q2, motion=dict(command_positions=[item]), preview=True)


def test_conditional_jump_uses_start_block_and_rechecks_references(tmp_path):
    path = source(tmp_path, "QD77MS2")
    dest = tmp_path / "branch.pcw"
    jump = dict(axis=1, number=2, method="jump", jump_to=4, condition=2)
    positions = [line(pattern="continue"), jump, line(3), line(4)]
    block = dict(axis=1, number=3, steps=[1],
                 conditions=[dict(number=2, target=3, operator=1, address=100, p1=1)])
    configure_motion_project(path=path, motion=dict(positions=positions, blocks=[block]), output_path=dest)
    for change in (dict(block, conditions=[dict(number=2, clear=True)]), dict(axis=1, number=4, steps=[2])):
        with pytest.raises(ValueError, match=f"condition 2 in block {change['number']}"):
            configure_motion_project(path=dest, motion=dict(blocks=[change]), preview=True)
    with pytest.raises(ValueError, match="jump target"):
        configure_motion_project(path=dest, motion=dict(positions=[dict(axis=1, number=4, clear=True)]), preview=True)
    # Switching to a JUMP must not reuse a movement's M code or dwell.
    with pytest.raises(ValueError, match="jump_to"):
        configure_motion_project(path=dest, motion=dict(positions=[dict(axis=1, number=3, method="jump")]), preview=True)


def test_simultaneous_start_rechecks_overlapping_interpolation_groups(tmp_path):
    path = source(tmp_path, "RD77GF4")
    out = tmp_path / "start_groups.gx3"
    block = dict(axis=1, number=0, steps=[dict(start="simultaneous", position=1, parameter=1)],
                 conditions=[dict(number=1, simultaneous=[dict(axis=3, position=2)])])
    rows = [group(2), group(4, number=2, axis=3)]
    configure_motion_project(path=path, motion=dict(positions=rows, blocks=[block]), output_path=out)
    with pytest.raises(ValueError, match="share axes"):
        configure_motion_project(path=out, preview=True, motion=dict(positions=[group(2, number=2, axis=3)]))


@pytest.mark.parametrize("method", ["nop", "jump"])
def test_control_flow_does_not_hide_a_change_of_axes(tmp_path, method):
    path = source(tmp_path, "QD77MS4")
    control = dict(axis=1, number=2, method=method)
    if method == "jump":
        control["jump_to"] = 3
    rows = [group(2, pattern="continue"), control, group(3, number=3)]
    with pytest.raises(ValueError, match="changes interpolation axes"):
        configure_motion_project(path=path, motion=dict(positions=rows), preview=True)
    rows[-1] = group(2, number=3, speed=-1)
    assert configure_motion_project(path=path, motion=dict(positions=rows), preview=True)["changed"]


@pytest.mark.parametrize("extra, reason", [
    (dict(interpolation_speed=2), "composite speed"),
    (dict(arc_address=100), "identical end and arc points"),
    (dict(arc_address=0), "zero arc radius"),
    (dict(partners=[dict(axis=2, address=0, arc_address=0), dict(axis=3, address=1, pitches=1000)]), "pitches"),
    (dict(partners=[dict(axis=2, address=0, arc_address=0), dict(axis=3, address=1)]), "pitches"),
])
def test_invalid_helical_moves(tmp_path, extra, reason):
    path = source(tmp_path, "RD77GF4")
    row = line(method="helical_incremental_cw", arc_address=50,
               partners=[dict(axis=2, address=0, arc_address=0), dict(axis=3, address=-250, pitches=2)])
    with pytest.raises(ValueError, match=reason):
        configure_motion_project(path=path, motion=dict(positions=[{**row, **extra}]), preview=True)


def test_partner_parameters_and_continuous_speed(tmp_path):
    path = source(tmp_path, "RD77GF4")
    output = tmp_path / "lines.gx3"
    rows = [group(2, pattern="continue"), group(2, number=2, speed=-1)]
    configure_motion_project(path=path, motion=dict(positions=rows), output_path=output)
    assert table(output)[48:52] == bytes([255] * 4)
    with pytest.raises(ValueError, match="explicit speed"):
        configure_motion_project(path=output, motion=dict(blocks=[dict(axis=1, number=1, steps=[2])]), preview=True)
    with pytest.raises(ValueError, match="compatible units"):
        configure_motion_project(path=output, motion=dict(axis_parameters=[dict(axis=2, unit_code=0)]), preview=True)
    with pytest.raises(ValueError, match="changes interpolation axes"):
        configure_motion_project(path=output, motion=dict(positions=[group(3, number=2)]), preview=True)


@pytest.mark.parametrize("rows, reason", [
    ([group(1)], "Duplicate interpolation"),
    ([group(2, 2)], "Duplicate interpolation"),
    ([group(2), line(axis=2)], "overwrite"),
    ([line(axis=2), group(2)], "overwrite"),
    ([group(2, 3, 4)], "reference speed"),
    ([group(2, method="forward", address=0)], "needs axis"),
    ([line(method="arc_absolute_cw", arc_address=10)], "number of interpolation"),
    ([group(2, method="arc_incremental_via", arc_address=10)], "arc_address"),
    ([line(method="arc_incremental_via", arc_address=10, partners=[dict(axis=2, address=0, arc_address=0)])],
     "collinear"),
    ([group(2, 3, method="helical_incremental_cw")], "RD77GF4"),
    ([line(method="speed_position_forward", address=-100)], "address"),
    ([line(method="position_speed_reverse", pattern="continue")], "Incompatible pattern"),
    ([line(speed=-1)], "previous command speed"),
    ([line(method="reverse", speed=-1, address=0)], "positive speed"),
    ([dict(axis=1, number=1, method="loop", repetitions=0)], "repetitions"),
    ([dict(axis=1, number=1, method="loop", repetitions=2), line(2)], "before LEND"),
    ([dict(axis=1, number=1, method="lend"), line(2)], "LOOP"),
    ([dict(axis=1, number=1, method="jump", jump_to=1)], "jump target"),
    ([dict(axis=1, number=1, method="jump", jump_to=2, condition=1), line(2)], "condition 1"),
    ([dict(axis=1, number=600, method="nop")], "600 must end"),
])
def test_bad_groups_and_branches_do_not_publish(tmp_path, rows, reason):
    path = source(tmp_path, "QD77MS4")
    output = tmp_path / "rejected.pcw"
    with pytest.raises(ValueError, match=reason):
        configure_motion_project(path=path, motion=dict(positions=rows), output_path=output)
    assert not output.exists()
