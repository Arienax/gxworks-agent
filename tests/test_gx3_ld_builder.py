# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Structured LD tests with temporary, generated GX3 containers."""
import pytest

from gx3.analysis import build_gx3_xref, trace_gx3_device
from gx3.container import read_container, read_database
from gx3.ld_builder import build_ld_rungs, validate_gx3_ladder
from gx3.lddb import parse_ladder, verify_lddb_roundtrip
from gx3.models import GX3FormatError
from gx3.offline_project import read_gx3_project
from gx3.writer import write_ld_rungs
from tests.test_gx3_offline import LD_MEMBER, archive, config, db


END = ("_guid/00000000-0000-0000-0000-000000000099", 1000000.0, 5,
       "V1:0:end{type=end:dim=1x1}", 1, 1, 0)


def blank_ladder(tmp_path, cpu="FX5U"):
    ld = db(tmp_path, "empty-ld", """CREATE TABLE LadderBlocks(
        id TEXT PRIMARY KEY, pos REAL, blocktype INTEGER, data TEXT,
        rowsize INTEGER, translated INTEGER, ConvTarget INTEGER);
        CREATE TABLE DeletedBlockTable(id TEXT PRIMARY KEY);
        CREATE TRIGGER LadderBlockDeleteTrigger AFTER DELETE ON LadderBlocks FOR EACH ROW
        WHEN OLD.blocktype <> 255 BEGIN INSERT INTO DeletedBlockTable(id) VALUES(OLD.id); END;
        """, [
        ("INSERT INTO LadderBlocks VALUES (?,?,?,?,?,?,?)", [END])])
    return archive({"Config.xml": config(cpu, 528 if cpu == "FX5U" else 4097), LD_MEMBER: ld})


def contact(device, kind="no"):
    return dict(kind=kind, device=device)


def group(op, *items):
    return dict(op=op, items=list(items))


def output(op, *args):
    return dict(op=op, args=list(args))


def rung(conditions, *outputs):
    return dict(conditions=conditions, outputs=list(outputs))


@pytest.mark.parametrize("cpu, address, raw_address", [("FX5U", "X10", 16), ("R04CPU", "XA", 10)])
def test_grid_series_and_radix(cpu, address, raw_address):
    rungs = [rung(group("series", contact(address), contact("X1", "nc")), output("OUT", "Y0"))]
    report, (built,) = build_ld_rungs(rungs, plc_model=cpu)
    assert report["status"] == "passed"
    decoded = parse_ladder(built.data, cpu)
    assert decoded["dimensions"] == (3, 1)
    assert decoded["verticals"] == []
    a, b, coil = decoded["cells"]
    assert a["operands"][0]["device"] == address
    assert a["operands"][0]["raw_address"] == raw_address
    assert b["polarity"] == "normally_closed" and coil["kind"] == "coil"
    assert verify_lddb_roundtrip(built.data, decoded, cpu)


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_inline_st_synthesis_is_reported_as_unsupported(tmp_path, cpu):
    rungs = [rung(contact("M0"), {"op": "INLINE_ST", "st_text": "D10 := D0 + 1;"})]
    report = validate_gx3_ladder(rungs, plc_model=cpu)
    assert "INLINE_ST" not in report["supported_ops"]["outputs"]
    assert report["diagnostics"][0]["code"] == "GX3_INLINE_ST_SYNTHESIS_UNSUPPORTED"
    with pytest.raises(GX3FormatError, match="Inline ST"):
        write_ld_rungs(blank_ladder(tmp_path, cpu), rungs)


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_nested_branches_and_mixed_outputs_are_readable(tmp_path, cpu):
    conditions = group("series", contact("X0"), group("parallel",
        group("series", contact("M1"), group("parallel", contact("M2"), contact("M3", "nc")), contact("M4")),
        contact("M5")), contact("X1", "nc"))
    raw = write_ld_rungs(blank_ladder(tmp_path, cpu), [
        rung(conditions, output("OUT", "Y0"), output("SET", "M10"), output("MOV", 10, "D0"))]).raw
    project = read_gx3_project(raw)
    block, end = project["sources"][0]["blocks"]
    assert block["analysis_state"].status == "checked" and end["kind"] == "end"
    assert block["dimensions"] == (8, 3)
    assert sum(cell["kind"] == "wire" for cell in block["cells"]) == 2
    assert len(block["verticals"]) == 8
    assert [(r["device"], r["access"]) for r in build_gx3_xref(project)["devices"]["D0"]] == [("D0", "write")]
    for device in ("Y0", "M10", "D0"):
        trace = trace_gx3_device(project, device)
        assert trace["unresolved_path_count"] == 0
        paths = trace["writers"][0]["enable_paths"][0]["condition"]["paths"]
        assert [[c["device"] for c in row["contacts"]] for row in paths] == [
            ["X0", "M1", "M2", "M4", "X1"],
            ["X0", "M1", "M3", "M4", "X1"],
            ["X0", "M5", "X1"],
        ]
        assert paths[1]["contacts"][2]["polarity"] == "normally_closed"


_OUTPUT_INPUTS = {
    "OUT": ["M1"], "SET": ["M1"], "RST": ["M1"], "PLS": ["M1"], "PLF": ["M1"], "ALT": ["M1"],
    "ZRST": ["M1", "M10"], "MOV": [10, "D20"], "MOVP": ["D0", "D20"], "DMOV": [65536, "D20"],
    "BMOV": ["D0", "D20", 3], "FMOV": [10, "D20", 3],
    **dict.fromkeys(("INC", "INCP", "DEC", "DECP"), ["D20"]),
    **dict.fromkeys(("ADD", "SUB", "MUL", "DIV", "+", "-", "*", "/"), ["D0", 2, "D20"]),
}


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_all_supported_forms_and_comparison_widths(cpu):
    info = validate_gx3_ladder([], plc_model=cpu)
    outputs = [
        dict(op=op, device="C0" if op == "OUT_C" else "T0", preset=preset)
        for op in ("OUT_T", "OUT_C", "OUTH") for preset in (50, "D10")
        if op in info["supported_ops"]["outputs"]
    ] + [output(op, *args) for op, args in _OUTPUT_INPUTS.items() if op in info["supported_ops"]["outputs"]]
    assert {row["op"] for row in outputs} == set(info["supported_ops"]["outputs"])
    comparisons = [dict(kind="compare", op=op, width=width, left="D0", right=rhs)
                   for op in ("=", "<>", ">", ">=", "<", "<=") for width in (16, 32) for rhs in (-7, "D2")]
    rungs = [rung(contact("X0", "rising"), value) for value in outputs]
    rungs += [rung(condition, output("OUT", "M2")) for condition in comparisons]
    report, built = build_ld_rungs(rungs, plc_model=cpu)
    assert report["status"] == "passed", report
    for row in built:
        decoded = parse_ladder(row.data, cpu)
        assert decoded["analysis_state"].status == "checked"
        assert verify_lddb_roundtrip(row.data, decoded, cpu)
    for row in built[-len(comparisons):]:
        parsed = parse_ladder(row.data, cpu)["cells"][0]
        assert parsed["width"] == 3
        assert [operand["access"] for operand in parsed["operands"]] == ["read", "read"]


def test_static_diagnostic_paths_and_bounds():
    rungs = [
        rung(contact("X8"), output("OUT", "Y0")),
        rung(contact("M8000"), output("OUT", "Y0")),
        rung(dict(kind="compare", op="=", left="D0", right=32768), output("OUT", "Y0")),
        rung([], output("MOV", 0, "X0")),
        rung([], output("ZRST", "Y7", "M0")),
        rung(group("series", *[contact("X0")] * 33), output("OUT", "Y0")),
    ]
    report = validate_gx3_ladder(rungs, plc_model="FX5U")
    assert report["error_count"] == len(rungs)
    issues = report["diagnostics"]
    assert [row["rung_index"] for row in issues] == list(range(len(rungs)))
    assert issues[0]["path"] == "rungs[0].conditions.device" and "X10" in issues[0]["suggestion"]
    assert issues[1]["code"] == "GX3_DEVICE_UNAVAILABLE" and "SM400" in issues[1]["suggestion"]
    assert [row["code"] for row in issues[2:]] == [
        "GX3_LD_CONSTANT_RANGE", "GX3_LD_OPERAND_TYPE", "GX3_LD_RESET_RANGE", "GX3_LD_GRID_LIMIT"]
    assert validate_gx3_ladder([], plc_model="FX5UC")["diagnostics"][0]["code"] == "GX3_LD_CPU_UNSUPPORTED"


def test_replace_and_append_keep_end_and_original(tmp_path):
    source = tmp_path / "original.gx3"
    original = blank_ladder(tmp_path)
    source.write_bytes(original)
    first = rung(contact("X0"), output("OUT", "M0"))
    second = rung([], {"op": "OUT_T", "device": "T0", "preset": "D10"})
    replaced = write_ld_rungs(source, [first, second], mode="replace")
    appended = write_ld_rungs(replaced.raw, [first], mode="append")
    replaced_again = write_ld_rungs(appended.raw, [second], mode="replace")
    ends = []
    for payload, count in [(original, 0), (replaced.raw, 2), (appended.raw, 3), (replaced_again.raw, 1)]:
        blocks = read_gx3_project(payload)["sources"][0]["blocks"]
        assert len(blocks) == count + 1
        assert [row["pos"] for row in blocks[:-1]] == list(range(1, count + 1))
        assert [row["kind"] for row in blocks] == ["rung"] * count + ["end"]
        assert blocks[-1]["pos"] > count
        assert all(row["translated"] == 0 and row["ConvTarget"] == 1 for row in blocks[:-1])
        ends.append((blocks[-1]["row_id"], blocks[-1]["data"]))
    assert ends == [(END[0], END[3])] * 4
    old_ids = {row["row_id"] for row in read_gx3_project(appended.raw)["sources"][0]["blocks"][:-1]}
    member = read_container(replaced_again.raw).members[LD_MEMBER]
    with read_database(member, LD_MEMBER) as conn:
        assert {row[0] for row in conn.execute("SELECT id FROM DeletedBlockTable")} == old_ids
    assert source.read_bytes() == original
    with pytest.raises(GX3FormatError, match="X10"):
        write_ld_rungs(source, [rung(contact("X8"), output("OUT", "M0"))])
