# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Structured LD tests with temporary, generated GX3 containers."""
import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from gx3.analysis import build_gx3_xref, lint_gx3_project, trace_gx3_device
from gx3.container import read_container, read_database
from gx3.devices import device_radix, format_ld_device, ld_device_number
from gx3.ld_builder import build_ld_rungs, validate_gx3_ladder
from gx3.lddb import parse_ladder, verify_lddb_roundtrip
from gx3.models import GX3FormatError
from gx3.native_support import IQF_LD_CPUS, IQR_LD_CPUS
from gx3.offline_project import read_gx3_project
from gx3.writer import write_ld_rungs
from plc.validation import parse_device_reference
from tests.test_gx3_offline import LD_MEMBER, archive, config, db


END = ("_guid/00000000-0000-0000-0000-000000000099", 1000000.0, 5,
       "V1:0:end{type=end:dim=1x1}", 1, 1, 0)
LD_CPUS = sorted(IQF_LD_CPUS | IQR_LD_CPUS)


def test_iqf_long_counter_contact_and_numeric_widths():
    from gx3.ld_mld import plan_ladder_rungs

    def plan(condition, output):
        return plan_ladder_rungs([dict(conditions=condition, outputs=[output])], plc_model="FX5U")

    contact = dict(kind="no", device="LC0")
    coil = dict(op="OUT", device="Y0")
    for left, right in (("LC0", 10), (10, "LC0")):
        compare = dict(kind="compare", left=left, op="=", right=right)
        report, body = plan(compare, coil)
        assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_WIDTH"
        report, body = plan(dict(compare, width=32), coil)
        assert report["status"] == "passed" and body.instructions[0].startswith("LDD= ")
    for op, args in (("MOV", ["LC0", "D0"]), ("MOVP", ["D0", "LC1"]), ("CMP", ["LC0", 10, "M0"])):
        report, body = plan(contact, dict(op=op, args=args))
        assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_WIDTH"
    report, body = plan(contact, dict(op="DMOV", args=["LC0", "D0"]))
    assert report["write_path"] == "bodyMLD" and body.instructions == ("LD LC0", "DMOV LC0 D0")
    report, body = plan(dict(kind="compare", left="LCN0", op="=", right=10, data_type="int32"), coil)
    assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_OPERAND"


@pytest.mark.parametrize("cpu", sorted(IQF_LD_CPUS))
def test_iqf_long_counter_arithmetic_in_bodymld(cpu):
    from gx3.ld_mld import plan_ladder_rungs

    def plan(op, *args):
        return plan_ladder_rungs([dict(conditions=dict(kind="no", device="X1"),
                                       outputs=[dict(op=op, args=list(args))])], plc_model=cpu)

    for op in ("ADD", "SUB", "INC", "DEC", "ADDP", "SUBP", "INCP", "DECP", "+", "-"):
        args = ["LC0"] if op.startswith(("INC", "DEC")) else ["LC0", 1, "D0"]
        report, body = plan(op, *args)
        assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_WIDTH"
        report, body = plan("D" + op, *args)
        assert report["status"] == "passed" and body.instructions[-1].startswith("D" + op + " LC0")
    for op, args in (("ADD", ("D0", 1, "LC0")), ("MUL", ("D0", "LC0", "D2")),
                     ("DIV", ("LC1", 2, "D0"))):
        report, body = plan(op, *args)
        assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_WIDTH"
    for op, args in (("DMOV", ("LCN0", "D0")), ("DINC", ("LCN0",)), ("DADD", ("D0", 1, "LCN1"))):
        report, body = plan(op, *args)
        assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_COUNTER_OPERAND"
    report, body = plan("MUL", "D0", 2, "LC0")
    assert report["status"] == "passed"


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


def test_line_statement_storage_order_and_replacement(tmp_path):
    project = blank_ladder(tmp_path)
    start = rung(contact("X0"), output("OUT", "Y0"))
    text = '开机:st{#}<>&"\\😀\r第二行'
    first = write_ld_rungs(project, [dict(start, comment=text), start]).raw
    appended = write_ld_rungs(first, [dict(start, comment="追加")], mode="append").raw

    def blocks(raw):
        return read_gx3_project(raw)["sources"][0]["blocks"]

    before = blocks(first)
    after = blocks(appended)
    assert [row["blocktype"] for row in after] == [1, 0, 0, 1, 0, 5]
    assert [row["pos"] for row in after] == list(range(1, 7))
    assert after[:3] == before[:3]
    assert [(row["comment"], row["rowsize"], row["statement_storage"])
            for row in after if row["kind"] == "statement"] == [
                (text.replace("\r", "\n"), 1, "peripheral"), ("追加", 1, "peripheral"),
            ]
    replacement = blocks(write_ld_rungs(appended, [start]).raw)
    assert [row["kind"] for row in replacement] == ["rung", "end"]
    assert replacement[-1]["id"] == before[-1]["id"]


@pytest.mark.parametrize("text", ["中" * 1023 + "\n", "😀" * 513, "非法\0字符", "\ud800"])
def test_line_statement_rejects_unwritable_text(text):
    source = dict(rung(contact("X0"), output("OUT", "Y0")), comment=text)
    result = validate_gx3_ladder([source], plc_model="FX5U")
    assert result["error_count"] == 1
    assert result["diagnostics"][0]["path"] == "rungs[0].comment"


@pytest.mark.parametrize("cpu", LD_CPUS)
def test_grid_series_and_radix(cpu):
    iqf = cpu in IQF_LD_CPUS
    address, logical, raw_address = ("X10", 8, 16) if iqf else ("X1A", 26, 26)
    assert [device_radix(cpu, prefix) for prefix in ("X", "Y", "B", "W")] == [8 if iqf else 16] * 2 + [16, 16]
    assert ld_device_number(cpu, "X", logical) == raw_address
    assert format_ld_device(cpu, "X", raw_address) == address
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


@pytest.mark.parametrize("cpu", LD_CPUS)
def test_nested_branches_and_mixed_outputs_are_readable(tmp_path, cpu):
    first_address = "X10" if cpu in IQF_LD_CPUS else "X1A"
    conditions = group("series", contact(first_address), group("parallel",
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
    xref = build_gx3_xref(project)
    assert [(r["device"], r["access"]) for r in xref["devices"]["D0"]] == [("D0", "write")]
    assert not any(ref.get("address_uncertain") for ref in xref["references"])
    lint = lint_gx3_project(project, xref=xref)
    assert lint["analysis_state"].status != "unreadable"
    for device in ("Y0", "M10", "D0"):
        trace = trace_gx3_device(project, device)
        assert trace["unresolved_path_count"] == 0
        paths = trace["writers"][0]["enable_paths"][0]["condition"]["paths"]
        assert [[c["device"] for c in row["contacts"]] for row in paths] == [
            [first_address, "M1", "M2", "M4", "X1"],
            [first_address, "M1", "M3", "M4", "X1"],
            [first_address, "M5", "X1"],
        ]
        assert paths[1]["contacts"][2]["polarity"] == "normally_closed"


_OUTPUT_INPUTS = {
    "OUT": ["M1"], "SET": ["M1"], "RST": ["M1"], "PLS": ["M1"], "PLF": ["M1"], "ALT": ["M1"], "FF": ["M1"],
    "ZRST": ["M1", "M10"], "MOV": [10, "D20"], "MOVP": ["D0", "D20"], "DMOV": [65536, "D20"],
    "BMOV": ["D0", "D20", 3], "FMOV": [10, "D20", 3],
    **dict.fromkeys(("INC", "INCP", "DEC", "DECP"), ["D20"]),
    **dict.fromkeys(("ADD", "SUB", "MUL", "DIV", "+", "-", "*", "/"), ["D0", 2, "D20"]),
}


@pytest.mark.parametrize("cpu,address,add", [("FX5U", "X10", "ADD"), ("R04CPU", "X1A", "+")])
def test_complex_lddb_signed_double_word_and_block_copy(tmp_path, cpu, address, add):
    from gx3.ld_mld import plan_ladder_rungs

    compare = dict(kind="compare", op=">=", width=32, left="D0", right=100000)
    rows = [
        rung(group("series", contact(address), compare), output("DMOV", -100000, "D20")),
        rung(contact("M0"), output("BMOV", "D20", "D40", 4)),
        rung(contact("M1"), output("ADD", "D40", 2, "D50")),
    ]
    report, body = plan_ladder_rungs(rows, plc_model=cpu)
    assert report["status"] == "passed" and report["write_path"] == "lddb" and body is None
    saved = write_ld_rungs(blank_ladder(tmp_path, cpu), rows).raw
    project = read_gx3_project(saved)
    load, copy, arithmetic, end = project["sources"][0]["blocks"]
    assert end["kind"] == "end"

    def decoded(block):
        assert block["analysis_state"].status == "checked"
        return [(cell["operator"], [arg.get("device") or arg.get("value") for arg in cell["operands"]])
                for cell in block["cells"]]

    assert decoded(load) == [("a", [address]), (">=", ["D0", 100000]), ("DMOV", [-100000, "D20"])]
    assert decoded(copy)[-1] == ("BMOV", ["D20", "D40", 4])
    assert decoded(arithmetic)[-1] == (add, ["D40", 2, "D50"])
    devices = build_gx3_xref(project)["devices"]
    for device in ("D20", "D40"):
        assert [ref["access"] for ref in devices[device]] == ["write", "read"]
    bad, _ = plan_ladder_rungs([rung(contact("M0"), output("BMOV", "D20", "D40"))], plc_model=cpu)
    assert bad["diagnostics"][0]["code"] == "GX3_LD_ARGUMENTS"
    assert bad["diagnostics"][0]["path"] == "rungs[0].outputs[0].args"


@pytest.mark.parametrize("cpu,address", [("FX5U", "X10"), ("R04CPU", "X1A")])
def test_complex_bodymld_shift_and_block_copy_preserve_branch_stack(cpu, address):
    from xml.etree import ElementTree as ET
    from gx3.ld_mld import plan_ladder_rungs
    from gxworks3.project_xml import ladder_mld_contents, ladder_mld_import_xml

    rows = [{"conditions": contact(address), "branches": [
        rung(contact("M1"), output("SFTL", "M10", "M100", 16, 1)),
        rung(contact("M2", "nc"), output("BMOV", "D0", "D20", 4)),
    ]}]
    report, body = plan_ladder_rungs(rows, plc_model=cpu)
    assert report["status"] == "passed" and report["write_path"] == "bodyMLD"
    original = ET.fromstring("""<project xmlns="http://www.plcopen.org/xml/tc6_0201">
        <fileHeader/><contentHeader/><types><pous><pou name="ProgPou" pouType="program">
        <body><LD/><addData><data><bodyMLD><instruction content="END"/>
        </bodyMLD></data></addData></body></pou></pous></types></project>""")
    payload, *_ = ladder_mld_import_xml(original, body, cpu=cpu)
    assert ladder_mld_contents(ET.fromstring(payload).find(".//{*}pou")) == (
        f"LD {address}", "MPS", "AND M1", "SFTL M10 M100 K16 K1",
        "MPP", "ANI M2", "BMOV D0 D20 K4", "END")


@pytest.mark.parametrize("cpu", LD_CPUS)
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


@pytest.mark.parametrize("cpu", LD_CPUS)
def test_model_specific_pulse_and_arithmetic_serialization(cpu):
    iqf = cpu in IQF_LD_CPUS
    report, built = build_ld_rungs([
        rung(contact("X0"), output("PLS", "M1")),
        rung(contact("X0"), output("PLF", "M2")),
        rung(contact("X0"), output("ADD", "D0", 2, "D20")),
        rung(contact("X0"), output("FF", "M54")),
    ], plc_model=cpu)
    assert report["status"] == "passed"
    pulse, fall, arithmetic, invert = [parse_ladder(row.data, cpu)["cells"][-1] for row in built]
    assert pulse["operator"] == "PLS" and ("ct=a" if iqf else "ct=p") in pulse["raw"]
    assert fall["operator"] == "PLF" and ("ct=a" if iqf else "ct=f") in fall["raw"]
    assert arithmetic["operator"] == ("ADD" if iqf else "+")
    assert invert["operator"] == "FF" and invert["operands"][0]["access"] == "read_write"
    assert ("ALT" in report["supported_ops"]["outputs"]) == iqf


@pytest.mark.parametrize("op", ["ALT", "ALTP"])
def test_iqr_alt_error_points_to_ff(op):
    report = validate_gx3_ladder([rung([], output(op, "M54"))], plc_model="R04CPU")
    assert report["error_count"] == 1
    diagnostic = report["diagnostics"][0]
    assert diagnostic["code"] == "GX3_LD_OUTPUT_OP" and op in diagnostic["message"]
    assert "iQ-R" in diagnostic["suggestion"] and "FF" in diagnostic["suggestion"]


def test_native_ladder_plan_uses_shared_il_and_preserves_operand_case():
    from gx3.ld_mld import plan_ladder_rungs

    start = rung(contact("X0"), output("OUT", "Y0"))
    report, body = plan_ladder_rungs([start], plc_model="FX5U")
    assert report["write_path"] == "lddb" and body is None

    condition = group("series", contact("gEnable"),
                      group("parallel", contact("M0"), group("series", contact("M1"), contact("M2"))))
    extended = dict(rung(condition, output("MOV", 10, "D0Z0"), output("OUT_ST", "ST0", 2)), comment="中文")
    report, body = plan_ladder_rungs([start, extended, rung([], output("FOR", 3)), rung([], output("NEXT"))],
                                     plc_model="FX5U")
    assert report["status"] == "passed" and report["write_path"] == "bodyMLD"
    assert body.instructions == (
        "LD X0", "OUT Y0", ";*中文", "LD gEnable", "LD M0", "LD M1", "AND M2", "ORB", "ANB",
        "MOV K10 D0Z0", "OUT ST0 K2", "FOR K3", "NEXT",
    )


@pytest.mark.parametrize(("cpu", "instruction", "code"), [
    ("FX5U", output("SFTL", "X8Z0", "M10", 8, 1), "GX3_LD_DEVICE_RADIX"),
    ("FX5U", output("SFTL", "M8000", "M10", 8, 1), "GX3_DEVICE_UNAVAILABLE"),
    ("R04CPU", output("ALT", "M10"), "GX3_LD_OUTPUT_OP"),
])
def test_native_route_preserves_cpu_checks(cpu, instruction, code):
    from gx3.ld_mld import plan_ladder_rungs

    report, body = plan_ladder_rungs([rung([], instruction)], plc_model=cpu)
    assert body is None
    assert report["diagnostics"][0]["code"] == code


def test_bodymld_append_preserves_statements_and_inline_blocks():
    from xml.etree import ElementTree as ET

    from gx3.ld_mld import plan_ladder_rungs
    from gxworks3.project_xml import ladder_mld_contents, ladder_mld_import_xml

    original = ET.fromstring("""<project xmlns="http://www.plcopen.org/xml/tc6_0201">
        <fileHeader/><contentHeader/><types><pous><pou name="ProgPou" pouType="program">
        <body><LD/><addData><data><bodyMLD>
        <instruction content=";*旧行声明"/><instruction content="LD SM400"/>
        <instruction content="STB1"/><instruction content="END"/>
        <instruction content="&lt;STB1&gt;"/><instruction content="D0 := 1;"/>
        <instruction content="&lt;/STB1&gt;"/>
        </bodyMLD></data></addData></body></pou></pous></types></project>""")
    row = dict(rung([], dict(op="INLINE_ST", st_text="D1 := 2;")), comment="新行声明")
    _, body = plan_ladder_rungs([row], plc_model="FX5U")
    payload, _, _, _ = ladder_mld_import_xml(original, body, cpu="FX5U", mode="append")
    assert ladder_mld_contents(ET.fromstring(payload).find(".//{*}pou")) == (
        ";*旧行声明", "LD SM400", "STB1", ";*新行声明", "LD SM400", "STB2", "END",
        "<STB1>", "D0 := 1;", "</STB1>", "<STB2>", "D1 := 2;", "</STB2>",
    )


@pytest.mark.parametrize("cpu", ["R04ENCPU", "FX5U"])
def test_ld_structure_operands_keep_case_members_and_element_identity(cpu):
    from gx3.ld_mld import plan_ladder_rungs, structure_reference
    from gxworks3.adapter import _normalized_mld

    bindings = dict(stIn="g_stRB_In[1]", bPermit="g_stRB_In[1].bEnable", stAlt="stMachine.stRobot")
    row = dict(fb_call=dict(instance="RobotA", inputs=bindings, outputs=dict(stOut="g_stRB_Out[2]")))
    report, body = plan_ladder_rungs([row], plc_model=cpu)
    assert report["status"] == "passed" and report["write_path"] == "bodyMLD"
    call, = body.instructions
    assert dict(call.inputs) == bindings and call.outputs == (("stOut", "g_stRB_Out[2]"),)
    assert structure_reference(bindings["stIn"]) == (("g_stRB_In", (1,)),)
    assert structure_reference(bindings["stAlt"]) == (("stMachine", ()), ("stRobot", ()))
    assert structure_reference(bindings["bPermit"]) == (("g_stRB_In", (1,)), ("bEnable", ()))
    assert structure_reference("cells[1,2].parts[0,-1,3]") == (("cells", (1, 2)), ("parts", (0, -1, 3)))
    assert not structure_reference("cells[1,2,3,4]") and not structure_reference("cells[1,idx]")
    normalize = lambda line: _normalized_mld((line,), cpu)
    expected = normalize("MOVE g_stRB_In[1] RobotA.stIn")
    assert expected == normalize("move  G_STRB_IN[1]  robota.STIN")
    assert expected != normalize("MOVE g_stRB_In[2] RobotA.stIn")
    assert expected != normalize("MOV g_stRB_In[1] RobotA.stIn")
    assert normalize("MOVE H01 RobotA.stIn") != normalize("MOVE H1 RobotA.stIn")


def test_local_ld_declarations_preserve_body_and_enable_fb_calls():
    from xml.etree import ElementTree as ET

    from gx3.ld_mld import plan_ladder_rungs
    from gxworks3.project_xml import declaration_import_xml, ladder_mld_contents, ladder_mld_import_xml

    original = ET.fromstring("""<project xmlns="http://www.plcopen.org/xml/tc6_0201">
        <fileHeader/><contentHeader/><types><pous><pou name="ProgPou" pouType="program">
        <body><LD/><addData><data><bodyMLD>
        <instruction content=";*保留行声明"/><instruction content="LD X0"/>
        <instruction content="OUT Y0"/><instruction content="END"/>
        </bodyMLD></data></addData></body></pou></pous></types></project>""")
    definitions = [
        dict(name="MotorFB", pou_type="function_block", st_text="Running := Request;",
             local_labels=[dict(name="Request", data_type="BOOL", **{"class": "VAR_INPUT"}),
                           dict(name="Running", data_type="BOOL", **{"class": "VAR_OUTPUT"})]),
        dict(name="AddOne", pou_type="function", return_type="INT", st_text="AddOne := InputValue + 1;",
             local_labels=[dict(name="InputValue", data_type="INT", **{"class": "VAR_INPUT"})]),
    ]
    imported = ET.fromstring(declaration_import_xml(
        original, "R04CPU", new_pous=definitions,
        local_labels=[dict(pou="ProgPou", declarations=[dict(name="motor", data_type="MotorFB")])]))
    program = imported.find(".//{*}pou[@name='ProgPou']")
    assert ladder_mld_contents(program) == ladder_mld_contents(original.find(".//{*}pou"))
    assert program.find(".//{*}variable[@name='motor']/{*}type/{*}derived").get("name") == "MotorFB"
    assert imported.find(".//{*}pou[@name='MotorFB']//{*}pouProperties").get("isEnEno") == "true"
    program.find(".//{*}bodyMLD").clear()  # Immediately after declaration import, the LD is unconverted.
    good = dict(instance="motor", inputs={"Request": "M0"}, outputs={"Running": "M1"})
    rows = [{"fb_call": good}, {"conditions": contact("X0"), "fb_call": dict(good, eno="M2")}]

    def generate(rungs):
        report, body = plan_ladder_rungs(rungs, plc_model="R04CPU")
        assert report["status"] == "passed"
        return ladder_mld_import_xml(imported, body, cpu="R04CPU")[2]

    lines = generate(rows)
    first, second = [i for i, line in enumerate(lines) if line == "OUT motor.EN"]
    assert (lines[first - 1], lines[second - 1]) == ("LD SM400", "LD X0")
    assert "LD motor.ENO" in lines and "OUT M2" in lines

    with pytest.raises(ValueError, match=r"motor \(MotorFB\) input.*unknown.*BadIn.*duplicate.*request.*Declared input pins.*Request"):
        generate([{"fb_call": dict(good, inputs={"BadIn": "M0", "Request": "M0", "request": "X0"})}])
    with pytest.raises(ValueError, match=r"output.*unknown.*BadOut.*Declared output pins.*Running"):
        generate([{"fb_call": dict(good, outputs={"BadOut": "M0"})}])
    with pytest.raises(ValueError, match=r"AddOne input.*unknown.*Wrong.*missing.*InputValue.*Declared input pins"):
        generate([{"fun_call": dict(function="AddOne", inputs={"Wrong": "D0"}, result="D1")}])


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_bodymld_typed_comparisons_branches_and_interrupt_pointer(cpu):
    from gx3.ld_mld import plan_ladder_rungs

    compare = dict(kind="compare", op=">", left=2.0, right="E1.5", data_type="float")
    string_compare = dict(kind="compare", op="<>", left='"a b"', right='"A b"', width="string")
    rows = [
        {"conditions": contact("M0"), "branches": [
            rung(compare, output("OUT", "Y0")),
            rung(string_compare, output("OUT", "Y1")),
            rung([], output("EMOV", -1.5, "D0")),
        ]},
        rung([], output("I50")),
        rung([], output("IRET")),
    ]
    report, body = plan_ladder_rungs(rows, plc_model=cpu)
    assert report["status"] == "passed" and report["write_path"] == "bodyMLD"
    assert set(report["body_mld_capabilities"]) == {"float_compare", "string_compare", "extended_outputs", "branches",
                                                    "INLINE_ST", "fb_call", "fun_call", "I[n]"}
    assert report["rung_summaries"][0]["output_count"] == 3
    assert body.instructions == ("LD M0", "MPS", "ANDE> E2 E1.5", "OUT Y0", "MRD",
                                 'AND$<> "a b" "A b"', "OUT Y1", "MPP", "EMOV E-1.5 D0", "I50", "IRET")
    for width in (16, 32):
        legacy = dict(kind="compare", op="=", left="D0", right=1, width=width)
        report, body = plan_ladder_rungs([rung(legacy, output("OUT", "Y0"))], plc_model=cpu)
        assert report["status"] == "passed" and report["write_path"] == "lddb" and body is None
        assert "body_mld_capabilities" not in report


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
@pytest.mark.parametrize("bits", [16, 32])
def test_integer_type_alias_uses_the_same_offline_grid(cpu, bits):
    from gx3.ld_mld import plan_ladder_rungs

    def rows(**fields):
        compare = dict(kind="compare", op=">=", left="D0", right=1, **fields)
        return [rung(group("series", contact("X0"), compare), output("OUT", "Y0"))]

    _, expected = build_ld_rungs(rows(width=bits), plc_model=cpu)
    for extra in ({}, {"width": bits}):
        typed = rows(data_type=f"int{bits}", **extra)
        report, body = plan_ladder_rungs(typed, plc_model=cpu)
        assert report["write_path"] == "lddb" and not report["error_count"] and body is None
        assert build_ld_rungs(typed, plc_model=cpu)[1] == expected
    for bad in (dict(width=48 - bits, data_type=f"int{bits}"), dict(data_type="uint16"),
                dict(data_type="int16", width=16.0)):
        report, body = plan_ladder_rungs(rows(**bad), plc_model=cpu)
        assert report["error_count"] and body is None


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_bodymld_real_literals_use_instruction_operand_roles(cpu):
    from gx3.ld_mld import plan_ladder_rungs

    fx = cpu == "FX5U"
    move = "DEMOVP" if fx else "EDMOVP"
    compare = (output("DECMP", 60, 75.5, "M0"), output("DEZCP", 50, 60, "gTemp", "M3")) if fx else (
        output("ECMP", 60, 75.5, "M0"), output("EZCP", 50, 60, "gTemp", "M3"))
    convert = (output("DEBCD", "D38", "D40"), output("DEBIN", "D40", "D42")) if fx else (
        output("EDCMP", 60, "D40", "M10"), output("EDZCP", 50, 60, "D44", "M13"))
    rows = [
        rung(dict(kind="compare", op="<", left=60, right="D20", data_type="float"), output("OUT", "Y0")),
        rung(dict(kind="compare", op=">=", left="D20", right=75.5, width="float"), output("OUT", "Y1")),
        rung([], output("EMOV", 60, "D28"), output("EMOVP", "E60.0", "D30"), output(move, 60, "D32")),
        rung([], *compare),
        rung([], *convert),
        rung([], output("E+", "gReal", 60, "D0"), output("E-P", 60, "D2"),
             output("E*P", 60, 2, "D4"), output("E/P", "D6", 2, "D8")),
        rung([], output("MOV", 60, "D20")),
    ]
    report, body = plan_ladder_rungs(rows, plc_model=cpu)
    assert report["status"] == "passed", report
    assert body.instructions == (
        "LDE< E60 D20", "OUT Y0", "LDE>= D20 E75.5", "OUT Y1",
        "LD SM400", "EMOV E60 D28", "EMOVP E60 D30", f"{move} E60 D32",
        "LD SM400", "DECMP K60 E75.5 M0" if fx else "ECMP E60 E75.5 M0",
        "DEZCP K50 K60 gTemp M3" if fx else "EZCP E50 E60 gTemp M3",
        "LD SM400", "DEBCD D38 D40" if fx else "EDCMP E60 D40 M10",
        "DEBIN D40 D42" if fx else "EDZCP E50 E60 D44 M13",
        "LD SM400", "E+ gReal E60 D0", "E-P E60 D2", "E*P E60 E2 D4", "E/P D6 E2 D8",
        "LD SM400", "MOV K60 D20",
    )


@pytest.mark.parametrize("value", ["K60", "H42700000", "60", "E60.0.1", '"ABC"', True, "TRUE"])
def test_bodymld_rejects_non_real_literals_at_source_operands(value):
    from gx3.ld_mld import plan_ladder_rungs

    condition = dict(kind="compare", op="=", left=value, right="D20", data_type="float")
    report, body = plan_ladder_rungs([rung(condition, output("OUT", "Y0")),
                                     rung([], output("EMOV", value, "D0"))], plc_model="R04CPU")
    assert body is None
    assert [(d["code"], d["path"]) for d in report["diagnostics"]] == [
        ("GX3_LD_REAL_OPERAND", "rungs[0].conditions.left"), ("GX3_LD_REAL_OPERAND", "rungs[1].outputs[0].args[0]"),
    ]
    assert all("E60" in d["suggestion"] for d in report["diagnostics"])


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 1e39, 1e-100,
                                   10**50, "E1E39", "E1E-500", "E1E99999999999999999999"])
def test_bodymld_rejects_values_outside_finite_single_precision(value):
    from gx3.ld_mld import plan_ladder_rungs

    report, body = plan_ladder_rungs([rung([], output("EMOV", value, "D0"))], plc_model="FX5U")
    assert body is None and report["diagnostics"][0]["code"] == "GX3_LD_FLOAT_RANGE"


@pytest.mark.parametrize("row, code", [
    ({"branches": [], "outputs": [{"op": "OUT", "device": "Y0"}]}, "GX3_LD_BRANCHES"),
    ({"branches": [None]}, "GX3_LD_OBJECT_REQUIRED"),
    ({"branches": [{"outputs": [{"op": "I0"}]}]}, "GX3_LD_CONTROL_POSITION"),
    ({"conditions": {"kind": "no", "device": "M0"}, "outputs": [{"op": "I0"}]}, "GX3_LD_CONTROL_POSITION"),
    ({"conditions": {"kind": "compare", "op": "=", "width": 32, "data_type": "float", "left": 1, "right": 2},
      "outputs": [{"op": "OUT", "device": "Y0"}]}, "GX3_LD_COMPARE_OP"),
])
def test_bodymld_rejects_ambiguous_branch_or_pointer_shape(row, code):
    from gx3.ld_mld import plan_ladder_rungs

    report, body = plan_ladder_rungs([row], plc_model="FX5U")
    assert body is None and report["diagnostics"][0]["code"] == code


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
@pytest.mark.parametrize("op,source", [("FMOV", 0), ("BMOV", "D0")])
def test_gx3_transfer_counts_use_their_own_native_limits(cpu, op, source):
    rungs = [rung(contact("X0"), output(op, source, "D1000", count)) for count in (513, 0, 32768)]
    report, built = build_ld_rungs(rungs[:1], plc_model=cpu)
    assert report["status"] == "passed" and len(built) == 1
    issues = validate_gx3_ladder(rungs[1:], plc_model=cpu)["diagnostics"]
    assert [issue["code"] for issue in issues] == ["GX3_LD_TRANSFER_COUNT"] * 2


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
    assert validate_gx3_ladder([], plc_model="L04HCPU")["diagnostics"][0]["code"] == "GX3_LD_CPU_UNSUPPORTED"


@pytest.mark.parametrize("cpu", sorted(IQF_LD_CPUS))
def test_iqf_does_not_accept_hex_xy_or_legacy_m8000(cpu):
    report = validate_gx3_ladder([
        rung(contact("XA"), output("OUT", "Y0")),
        rung(contact("M8000"), output("OUT", "Y0")),
    ], plc_model=cpu)
    assert [row["code"] for row in report["diagnostics"]] == ["GX3_LD_DEVICE_RADIX", "GX3_DEVICE_UNAVAILABLE"]
    assert parse_device_reference("WA", cpu)["number"] == 10


@pytest.mark.parametrize("cpu", ["R00CPU", "R01CPU", "R02CPU"])
def test_compact_iqr_uses_the_8k_xy_numbering_range(cpu):
    assert parse_device_reference("X1FFF", cpu)["number"] == 8191
    assert parse_device_reference("Y2000", cpu) is None
    assert validate_gx3_ladder([rung(contact("M8000"), output("OUT", "Y1F"))], plc_model=cpu)["status"] == "passed"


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


@pytest.mark.parametrize("cpu,op,args", [
    ("FX5U", "EDMOV", [1.5, "D0"]), ("R04CPU", "DEMOV", [1.5, "D0"]),
    ("FX5U", "ECMP", ["D10", "D20", "M0"]), ("FX5U", "EZCPP", ["D0", "D2", "D4", "M0"]),
    ("FX5U", "EADD", ["D0", "D10", "D20"]), ("R04CPU", "DEADD", ["D0", "D10", "D20"]),
    ("FX5U", "DEBCD", [10, "D0"]), ("FX5U", "DEBIN", ["E1.5", "D10"]),
    ("FX5U", "ADD", [10, "D0"]), ("FX5U", "SUB", ["D1", "D0"]),
    ("FX5U", "+_U", [-1, "D0"]), ("R04CPU", "D+P_U", [4294967296, "D0", "D10"]),
    ("R04CPU", "ED*", [5, "D0"]), ("R04CPU", "EDMOV", ["E1.5+309", "D0"]),
    ("FX5U", "EMOV", ["E-0", "D0"]), ("R04CPU", "EMOV", ["E1.5-80", "D0"])])
def test_gx3_arithmetic_rejects_mixed_cpu_and_illegal_numeric_forms(cpu, op, args):
    from gx3.ld_mld import plan_ladder_rungs
    report, body = plan_ladder_rungs([rung([], output(op, *args))], plc_model=cpu)
    assert body is None and report["error_count"] == 1, report


def test_gx3_real_exponents_and_symbol_aliases_are_preserved_by_the_editor():
    from gx3.ld_mld import plan_ladder_rungs
    report, body = plan_ladder_rungs([
        rung([], output("EDMOV", "E1.5+60", "D10"), output("ED+", 1.5e-60, "D20", "D24")),
        rung([], output("EMOV", "E1.5E-20", "D30"), output("D+P_U", 4294967295, "D50", "D60")),
        rung([], output("ADD", 1, "D70"))], plc_model="R04CPU")
    assert report["status"] == "passed", report
    assert body.instructions == (
        "LD SM400", "EDMOV E1.5+60 D10", "ED+ E1.5-60 D20 D24",
        "LD SM400", "EMOV E1.5-20 D30", "D+P_U K4294967295 D50 D60",
        "LD SM400", "+ K1 D70")


@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_counter_grid_and_operand_edits_cross_the_unsigned_threshold(tmp_path, cpu):
    from gx3.writer import edit_ld_operand

    rows = [rung(contact("M1"), dict(op="OUT_C", device="C0", preset=65535)),
            rung(contact("M2"), dict(op="OUT_T", device="T1", preset=32767))]
    raw = write_ld_rungs(blank_ladder(tmp_path, cpu), rows).raw
    first, second, _ = read_gx3_project(raw)["sources"][0]["blocks"]
    cell = first["cells"][-1]
    assert cell["operands"][1]["raw"] == "c{s=#:v=65535:si=u}"
    for value, sign in [(32767, "s"), (32768, "u"), (0, "s")]:
        raw = edit_ld_operand(raw, first["id"], cell["pos"], 1, value).raw
        reloaded = read_gx3_project(raw)["sources"][0]["blocks"][0]
        new = reloaded["cells"][-1]["operands"][1]
        assert (new["value"], new["literal_sign"]) == (value, sign)
    for block, value in ((first, -1), (first, 65536), (second, 32768), (second, -1)):
        with pytest.raises(GX3FormatError):
            edit_ld_operand(raw, block["id"], block["cells"][-1]["pos"], 1, value)


@pytest.mark.parametrize(("cpu", "command", "code"), [
    ("FX5U", output("OUT", "LC0", 4294967296), "PLC_TC_PRESET_RANGE"),
    ("R04CPU", output("OUT", "LC0"), "PLC_TC_PRESET_REQUIRED"),
    ("FX5U", output("OUT_LC", "LC0", "H1"), "PLC_TC_PRESET_RADIX"),
    ("R04CPU", output("OUT_LST", "LST0", -1), "PLC_TC_PRESET_RANGE"),
    ("R04CPU", output("OUTHS", "T0", 3), "GX3_OUTHS_UNAVAILABLE"),
    ("FX5U", output("OUT_C", "T0", 10), "GX3_LD_ARGUMENTS"),
    ("FX5U", output("OUT", "C0", "T0"), "PLC_TC_PRESET_DEVICE"),
    ("FX5U", output("ABSD", "D0", "C0", "M0", 65), "FX_DRUM_KEY_OPERAND"),
    ("FX5U", output("INCD", "D0", "C0", "M0"), "GX3_LD_ARGUMENTS"),
])
def test_extended_ld_presets_and_drum_limits(cpu, command, code):
    from gx3.ld_mld import plan_ladder_rungs

    report, body = plan_ladder_rungs([rung([], command)], plc_model=cpu, force_mld=True)
    assert body is None and report["diagnostics"][0]["code"] == code


def test_extended_ld_preserves_preset_labels_and_long_decimal_range():
    from gx3.ld_mld import plan_ladder_rungs

    rows = [rung([], output("OUT_LC", "LC0", 4294967295)),
            rung([], output("OUT_T", "Timer_A", "Goal"))]
    report, body = plan_ladder_rungs(rows, plc_model="FX5U", force_mld=True)
    assert not report["error_count"]
    assert body.instructions[1::2] == ("OUT LC0 K4294967295", "OUT Timer_A Goal")


def test_extended_ld_explains_default_point_shortage_without_changing_admission():
    from gx3.ld_mld import plan_ladder_rungs

    rows = [rung([], output("OUT", f"ST{i}", 1)) for i in range(20)]
    report, body = plan_ladder_rungs(rows, plc_model="R04CPU")
    assert body and not report["error_count"] and report["warning_count"] == len(rows)
    assert report["truncated"] and report["diagnostics"][0]["code"] == "PLC_TC_ALLOCATION"
    assert report["diagnostics"][0]["addresses"] == ["ST0"]
    mixed, body = plan_ladder_rungs([*rows[:1], rung([], output("FOR", 2)), rung([], output("NEXT"))],
                                     plc_model="R04CPU")
    assert body and mixed["warning_count"] == 1
    fx, body = plan_ladder_rungs(rows[:1], plc_model="FX5U")
    assert body and not fx["warning_count"]
