# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Ordinary Ladder FB identity and native PLCopen round trips."""
from copy import deepcopy
import struct
from xml.etree import ElementTree as ET

import pytest

from gx3.ld_mld import LadderFbCall, LadderMld, plan_ladder_rungs
from gx3.lddb import LadderTarget, _ladder_owner, bind_ladder_target
from gx3.models import GX3FormatError, GX3ProtectionError
from gxworks3.adapter import _normalized_mld
from gxworks3.project_xml import (check_ladder_calls, check_ladder_context, check_ladder_registration,
                                  check_new_ladder_fbs, declaration_import_xml,
                                  fb_file_names, ladder_mld_contents, ladder_mld_import_xml,
                                  preflight_st_declarations, stage_unused_ladder_fb)


def project():
    return ET.fromstring("""<project xmlns="http://www.plcopen.org/xml/tc6_0201">
      <fileHeader/><contentHeader/><types><dataTypes/><pous>
      <pou name="MainPou" pouType="program"><body><LD/><addData><data><bodyMLD>
      <instruction content="LD M1"/><instruction content="OUT Y0"/><instruction content="END"/>
      </bodyMLD></data></addData></body></pou>
      <pou name="Latch" pouType="functionBlock"><interface><localVars>
      <variable name="Held"><type><BOOL/></type></variable></localVars></interface>
      <body><LD/><addData><data><bodyMLD><instruction content="LD Held"/>
      <instruction content="OUT M0"/></bodyMLD></data></addData></body>
      <addData><data><pouProperties isEnEno="false" isMcMcr="false"/></data></addData></pou>
      </pous></types><instances><configurations><configuration><resource name="MAIN">
      <pouInstance name="MainPou" typeName=""/></resource></configuration></configurations></instances>
      </project>""")


TARGET = LadderTarget("fb_LDDB.db", "Latch", "functionBlock", "42", (("VAR", "Held", "BOOL"),), "v1")
BODY = LadderMld(("LDI Held", "OUT M0"), ())


def test_shared_fb_file_requires_direct_unique_local_table_and_matching_metadata():
    groups = {"42": dict(scope="function_block"), "43": dict(scope="function_block")}
    tables = {"42": "Latch", "43": "Other"}
    names = ["Latch", "Other"]
    def rung(table, shape="cb"):
        return dict(kind="rung", data="V1:1:26:_lid/" + table + "/1:" + shape + "{")
    assert _ladder_owner([rung("42"), rung("43", "fbcs")], names, groups, tables) == ("FUNCTION_BLOCK", "42")
    for blocks, owners in [([rung("42")], ["Other"]), ([rung("42")], ["Latch", "LATCH"]),
                           ([rung("42"), rung("43")], names), ([rung("42", "fbcs")], names),
                           ([rung("42"), rung("99")], names)]:
        assert _ladder_owner(blocks, owners, groups, tables) == ("unknown", None)


@pytest.mark.parametrize("bad", ["unresolved", "duplicate", "canvas", "stale", "local", "kind"])
def test_ld_source_cannot_fall_back_to_single_main(bad):
    fb = dict(language="LD", member=TARGET.member, name="Latch", kind="FUNCTION_BLOCK",
              label_id="42", body_kind="ladder", snapshot="v1")
    sources = [dict(name="MainPou", language="LD", member="main_LDDB.db"), fb]
    groups = {"42": dict(scope="function_block", rows=[
        dict(RowID=1, name="Held", type="BOOL", **{"class": "VAR"})])}
    if bad == "unresolved":
        fb["name"] = fb["member"]
    elif bad == "duplicate":
        sources.append(dict(fb, name="LATCH", member="other_LDDB.db"))
    elif bad == "canvas":
        fb["body_kind"] = "fbd"
    elif bad == "local":
        fb["label_id"] = "43"
    elif bad == "kind":
        fb["kind"] = "PROGRAM"
    with pytest.raises(GX3FormatError):
        bind_ladder_target(dict(sources=sources, labels=dict(groups=groups)), fb,
                           "v2" if bad == "stale" else "v1")


@pytest.mark.parametrize("bad", ["missing", "duplicate", "canvas", "local", "type", "no_mld"])
def test_native_identity_cannot_select_a_program_or_canvas(bad):
    root = project()
    pous = root.find(".//{*}pous")
    fb = pous[1]
    if bad == "missing":
        pous.remove(fb)
    elif bad == "duplicate":
        pous.append(deepcopy(fb))
    elif bad == "canvas":
        ET.SubElement(fb.find("{*}body"), "{http://www.plcopen.org/xml/tc6_0201}FBD")
    elif bad == "local":
        fb.find(".//{*}variable").set("name", "Other")
    elif bad == "type":
        fb.set("pouType", "program")
    else:
        body = fb.find("{*}body")
        body.remove(body.find("{*}addData"))
    with pytest.raises(ValueError):
        ladder_mld_import_xml(root, BODY, cpu="FX5U", target=TARGET)


def test_fb_body_and_scan_are_verified_independently_of_interface():
    original = project()
    payload, name, lines, _ = ladder_mld_import_xml(original, BODY, cpu="FX5U", target=TARGET)
    requested, = ET.fromstring(payload).findall(".//{*}pou")
    assert name == "Latch" and lines == BODY.instructions == ladder_mld_contents(requested)
    cold = deepcopy(original)
    with pytest.raises(ValueError, match="body"):
        check_ladder_context(original, requested, cold)
    cold.find(".//{*}pous")[1] = deepcopy(requested)
    check_ladder_context(original, requested, cold)
    for xpath, attr in [(".//{*}pouInstance", "name"), (".//{*}pouProperties", "isEnEno"),
                        (".//{*}instruction", "content"), (".//{*}variable", "name")]:
        wrong = deepcopy(cold)
        wrong.find(xpath).set(attr, "changed")
        with pytest.raises(ValueError):
            check_ladder_context(original, requested, wrong)


def test_unchanged_peer_must_survive_in_the_same_fb_file():
    original = project()
    pous = original.find(".//{*}pous")
    def tag(name):
        return original.tag.replace("}project", "}" + name)

    ET.SubElement(pous[1].find("{*}addData/{*}data"), tag("pouFolder"), name="Blocks")
    peer = deepcopy(pous[1])
    peer.set("name", "Peer")
    pous.append(peer)
    folder = ET.SubElement(ET.SubElement(original, tag("projectFolders")), tag("folder"),
                           type="functionBlock", name="Blocks", functionBlockType="subroutine")
    assert fb_file_names(original, ["Latch", "Peer"]) == ("Blocks",)
    payload, *_ = ladder_mld_import_xml(original, BODY, cpu="FX5U", target=TARGET)
    requested = ET.fromstring(payload).find(".//{*}pou")
    cold = deepcopy(original)
    cold.find(".//{*}pous")[1] = deepcopy(requested)
    cold.find(".//{*}pou[@name='Peer']//{*}instruction").set("step", "42")
    check_ladder_context(original, requested, cold)
    for node, attr in [("instruction", "content"), ("variable", "name"), ("pouProperties", "isEnEno"),
                       ("pouFolder", "name")]:
        changed = deepcopy(cold)
        changed.find(".//{*}pou[@name='Peer']//{*}" + node).set(attr, "wrong")
        with pytest.raises(ValueError, match="Peer"):
            check_ladder_context(original, requested, changed)
    cold.find(".//{*}pous").remove(cold.find(".//{*}pou[@name='Peer']"))
    with pytest.raises(ValueError, match="membership"):
        check_ladder_context(original, requested, cold)
    folder.set("functionBlockType", "macro")
    assert fb_file_names(original, ["Latch"]) == ()


def test_unused_fb_private_reference_must_be_removed_before_publication():
    original = project()
    payload, *_ = ladder_mld_import_xml(original, BODY, cpu="FX5U", target=TARGET)
    stage = stage_unused_ladder_fb(original, payload, "Latch", "FX5U")
    assert not stage.instantiated and stage.symbols == (stage.call.instance,) and stage.caller == "MainPou"
    staged = ET.fromstring(stage.temporary)
    caller = staged.find(".//{*}pou[@name='MainPou']")
    assert f"FBCALL Latch ({stage.call.instance})" in ladder_mld_contents(caller)
    requested = staged.find(".//{*}pou[@name='Latch']")
    assert ladder_mld_contents(requested) == BODY.instructions
    cold = deepcopy(original)
    cold.find(".//{*}pous")[1] = requested
    cold.find(".//{*}pous")[0] = caller
    assert stage_unused_ladder_fb(cold, payload, "Latch", "FX5U") is None
    with pytest.raises(ValueError, match="Program"):
        check_ladder_context(original, requested, cold)
    restored, = ET.fromstring(stage.restore).findall(".//{*}pou")
    cold.find(".//{*}pous")[0] = restored
    check_ladder_context(original, requested, cold)
    assert restored.find(".//{*}derived") is None


def test_fb_file_registration_preserves_options_and_unrelated_records():
    from gx3.fb_files import _extend_files
    before = struct.pack("<II", 8, 0xE11)
    options = b"".join(struct.pack("<IIIH", 0xFFFFFFFF, i, 2, i % 2) for i in range(1, 5))
    suffix = struct.pack("<II", 8, 0xE13)
    empty = before + struct.pack("<6I", 80, 0xE12, 1, 1, 4, 0) + options + suffix
    first = _extend_files(empty, ["Existing"])
    both = _extend_files(first, ["Blocks"])
    assert both == _extend_files(empty, ["Existing", "Blocks"])
    assert both.startswith(before) and both.endswith(options + suffix)
    assert struct.unpack_from("<I", both, 28) == (2,)
    assert struct.pack("<III", 1, 0x80000001, 14) + "Blocks\0".encode("utf-16-le") in both
    for data, folders in [(both, ["BLOCKS"]), (first, ["A\0B"]), (empty[:-1], ["B"]),
                          (empty.replace(options, bytes(len(options))), ["B"]), (empty + empty, ["B"])]:
        with pytest.raises(GX3FormatError):
            _extend_files(data, folders)


def test_incremental_compile_requires_its_own_success_and_compiled_state():
    from gxworks3.adapter import CallReceipt, WorkerReceipt, _compile_receipt

    def compile_result(method, phase, compiled):
        calls = (CallReceipt("IsProjectCompiled", 0, 0, 0, dict(phase="open", compiled=False)),
                 CallReceipt(method, 0, 0, 0, dict(errors=0, warnings=0, checkWarnings=0)),
                 CallReceipt("IsProjectCompiled", 0, 0, 0, dict(phase=phase, compiled=compiled)))
        return _compile_receipt(WorkerReceipt("build_and_verify", 1, 0, 0, None, None, calls))

    ok = compile_result("BuildProject", "after_build", True)
    assert ok.status == "passed" and ok.check_program is None
    assert compile_result("RebuildProject", "after_rebuild", True).status == "skipped"
    assert compile_result("BuildProject", "after_rebuild", True).status == "failed"
    assert compile_result("BuildProject", "after_build", False).status == "failed"


def test_unresolved_fb_never_selects_the_only_native_program():
    original = project()
    fb = original.find(".//{*}pou[@pouType='functionBlock']")
    fb.find("{*}body").clear()
    with pytest.raises(ValueError, match="unique"):
        ladder_mld_import_xml(original, BODY, cpu="FX5U")


def test_fb_array_bounds_are_part_of_target_identity():
    from dataclasses import replace
    root = project()
    dtype = root.find(".//{*}variable/{*}type")
    dtype.clear()
    array = ET.SubElement(dtype, dtype.tag.replace("}type", "}array"))
    ET.SubElement(array, dtype.tag.replace("}type", "}dimension"), lower="1", upper="8")
    base = ET.SubElement(array, dtype.tag.replace("}type", "}baseType"))
    ET.SubElement(base, dtype.tag.replace("}type", "}BOOL"))
    target = replace(TARGET, declarations=(("VAR", "Held", "ARRAY[1..8] OF BOOL"),))
    ladder_mld_import_xml(root, BODY, cpu="FX5U", target=target)
    array[0].set("upper", "9")
    with pytest.raises(ValueError, match="label table"):
        ladder_mld_import_xml(root, BODY, cpu="FX5U", target=target)


def _spec():
    return dict(name="KeepRun", pou_type="function_block", language="ladder",
                local_labels=[{"name": name, "data_type": "BOOL", "class": group} for name, group in (
                    ("RequestBit", "VAR_INPUT"), ("Held", "VAR"), ("Running", "VAR_OUTPUT"))],
                rungs=[dict(conditions=dict(kind="no", device="RequestBit"), outputs=[dict(op="OUT", device="Held")]),
                       dict(conditions=dict(kind="no", device="Held"), outputs=[dict(op="OUT", device="Running")])])


def _robot_declarations():
    structures = [
        dict(name="ST_RobotIn", fields=[dict(name="bEnable", data_type="BOOL"), dict(name="iCmd", data_type="INT"),
                                        dict(name="iHistory", data_type="ARRAY[0..1] OF INT")]),
        dict(name="ST_Detail", fields=[dict(name="iCount", data_type="INT")]),
        dict(name="ST_RobotOut", fields=[dict(name="bReady", data_type="BOOL"), dict(name="iStatus", data_type="INT"),
                                         dict(name="parts", data_type="ARRAY[0..1] OF ST_Detail")]),
        dict(name="ST_Machine", fields=[dict(name="stRobot", data_type="ST_RobotIn"),
                                        dict(name="stReply", data_type="ST_RobotOut")]),
    ]
    labels = [dict(name="g_stRB_" + side, data_type="ARRAY[0..2] OF ST_Robot" + side) for side in ("In", "Out")]
    fb = dict(name="FB_RobotCtrl", pou_type="function_block", language="ladder",
              local_labels=[{"name": "stIn", "class": "VAR_INPUT", "data_type": "ST_RobotIn"},
                            {"name": "bPermit", "class": "VAR_INPUT", "data_type": "BOOL"},
                            {"name": "stOut", "class": "VAR_OUTPUT", "data_type": "ST_RobotOut"},
                            dict(name="stPrivate", data_type="ST_RobotIn")],
              rungs=[dict(conditions=dict(kind="no", device="stIn.bEnable"),
                          outputs=[dict(op="OUT", device="stOut.bReady")]),
                     dict(outputs=[dict(op="MOV", args=["stIn.iCmd", "stPrivate.iCmd"])]),
                     dict(outputs=[dict(op="MOV", args=["stPrivate.iCmd", "stOut.iStatus"])])])
    return dict(structs=structures, global_labels=labels, new_pous=[fb])


def _robot_xml(cpu, language="ladder"):
    args = _robot_declarations()
    fb, = args["new_pous"]
    if language == "st":
        del fb["rungs"]
        fb.update(language="st", st_text="stOut.bReady := stIn.bEnable; stOut.iStatus := stIn.iCmd;")
    args["local_labels"] = [dict(pou="MainPou", declarations=[
        dict(name="RobotA", data_type=fb["name"]), dict(name="RobotB", data_type=fb["name"]),
        dict(name="stMainIn", data_type="ST_RobotIn"), dict(name="stMainOut", data_type="ST_RobotOut"),
        dict(name="stMachine", data_type="ST_Machine")])]
    preflight_st_declarations(cpu, dict(pous=[dict(name="MainPou", kind="program")]), **args)
    return ET.fromstring(declaration_import_xml(project(), cpu, **args))


def _robot_call(instance="RobotA", source="g_stRB_In[1]", target="g_stRB_Out[1]"):
    return dict(fb_call=dict(instance=instance, inputs=dict(bPermit="g_stRB_In[1].bEnable", stIn=source),
                             outputs=dict(stOut=target)))


def _call_readback(original, rungs, local_labels=(), *, cpu="FX5U"):
    report, body = plan_ladder_rungs(rungs, plc_model=cpu)
    assert report["status"] == "passed"
    payload, caller, lines, _ = ladder_mld_import_xml(original, body, cpu=cpu, pou_name="MainPou",
                                                     local_labels=local_labels)
    requested = ET.fromstring(payload)
    actual = deepcopy(original)
    pous = actual.find(".//{*}pous")
    pous.remove(pous.find("./{*}pou[@name='MainPou']"))
    pous.append(deepcopy(requested.find(".//{*}pou[@name='MainPou']")))
    calls = tuple(row for row in body.instructions if isinstance(row, LadderFbCall))

    def check():
        return check_ladder_calls(original, requested, actual, caller, calls, "replace",
                                  lambda rows: _normalized_mld(rows, cpu), cpu=cpu)

    return actual, lines, check


@pytest.mark.parametrize("cpu", ["R04ENCPU", "FX5U"])
@pytest.mark.parametrize("language", ["ladder", "st"])
def test_ld_program_passes_one_structure_per_pin_to_project_fb(cpu, language):
    original = _robot_xml(cpu, language)
    definition = original.find(".//{*}pou[@name='FB_RobotCtrl']")
    if language == "ladder":
        assert ladder_mld_contents(definition) == (
            "LD stIn.bEnable", "OUT stOut.bReady", "LD SM400", "MOV stIn.iCmd stPrivate.iCmd",
            "LD SM400", "MOV stPrivate.iCmd stOut.iStatus")
    else:
        assert definition.find("./{*}body/{*}ST") is not None
    report, body = plan_ladder_rungs([_robot_call(), _robot_call("RobotB", "stMainIn", "stMainOut"),
                                      _robot_call(source="stMachine.stRobot")], plc_model=cpu)
    assert report["status"] == "passed"
    _, _, lines, _ = ladder_mld_import_xml(original, body, cpu=cpu, pou_name="MainPou")
    assert lines[:16] == (
        ";*;FB BLK START", "LD SM400", "OUT RobotA.EN", "LD TRUE", "MOVE g_stRB_In[1] RobotA.stIn",
        "LD g_stRB_In[1].bEnable", "OUT RobotA.bPermit", "FBCALL FB_RobotCtrl (RobotA)", "EN IN:BOOL",
        "stIn IN:ST_RobotIn", "bPermit IN:BOOL", "ENO OUT:BOOL", "stOut OUT:ST_RobotOut",
        "LD TRUE", "MOVE RobotA.stOut g_stRB_Out[1]", ";*;FB BLK END")
    assert "MOVE stMainIn RobotB.stIn" in lines and "MOVE RobotB.stOut stMainOut" in lines
    assert "MOVE stMachine.stRobot RobotA.stIn" in lines


def test_ld_fb_draft_resolves_saved_structures_and_retains_pin_classes():
    from gx3.st_context import draft_context

    args = _robot_declarations()
    saved = dict(structures=[dict(name=s["name"], members=s["fields"]) for s in args.pop("structs")], pous=[])
    preflight_st_declarations("FX5U", saved, **args)
    draft = draft_context(saved, **args)
    fb, = draft["pous"]
    assert fb["language"] == "ladder" and fb["kind"] == "function_block" and saved["pous"] == []
    assert [(v["name"], v["class_name"], v["data_type"]) for v in fb["declarations"]] == [
        ("EN", "VAR_INPUT", "BOOL"), ("ENO", "VAR_OUTPUT", "BOOL"),
        ("stIn", "VAR_INPUT", "ST_RobotIn"), ("bPermit", "VAR_INPUT", "BOOL"),
        ("stOut", "VAR_OUTPUT", "ST_RobotOut"), ("stPrivate", "VAR", "ST_RobotIn")]


@pytest.mark.parametrize("dtype", ["ST_Missing", "FB_RobotCtrl", "TON", "ARRAY[0..2] OF FB_RobotCtrl",
                                    "ARRAY[0..2] OF TON", "ARRAY[0..2] OF WORD", "ARRAY[0..2] OF STRING[4]",
                                    "ARRAY[1..2,1..2,1..2,1..2] OF INT", "ARRAY[0..32768] OF INT",
                                    "WORD", "DWORD", "TIME", "STRING[16]"])
def test_ld_fb_type_scope_excludes_nonstructure_derived_types_and_invalid_arrays(dtype):
    args = _robot_declarations()
    args["new_pous"][0]["local_labels"][0]["data_type"] = dtype
    for validate in (lambda: preflight_st_declarations("FX5U", {}, **args),
                     lambda: declaration_import_xml(project(), "FX5U", **args)):
        with pytest.raises(ValueError, match=r"LD FB FB_RobotCtrl\.stIn \(VAR_INPUT"):
            validate()


@pytest.mark.parametrize("cpu", ["R08ENCPU", "FX5UC"])
def test_structure_pin_scope_is_narrower_than_general_declaration_import(cpu):
    with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
        preflight_st_declarations(cpu, {}, **_robot_declarations())
    original = _robot_xml("FX5U", "st")
    _, body = plan_ladder_rungs([_robot_call()], plc_model=cpu)
    with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
        ladder_mld_import_xml(original, body, cpu=cpu, pou_name="MainPou")


@pytest.mark.parametrize("source,target", [
    ("g_stRB_In", "stMainOut"), ("stMainIn", "g_stRB_Out"), ("g_stRB_In[3]", "stMainOut"),
    ("g_stRB_In[-1]", "stMainOut"), ("g_stRB_In[idx]", "stMainOut"), ("stMainIn[0]", "stMainOut"),
    ("g_stRB_In[1].bEnable", "stMainOut"), ("stMainOut", "stMainIn"), ("stMainIn", "g_stRB_In[1]"),
    ("stMachine.unknown", "stMainOut"), ("K1", "stMainOut"), ("stMainIn", "M0")])
def test_ld_struct_bindings_require_an_element_or_label_of_the_declared_type(source, target):
    original = _robot_xml("FX5U")
    _, body = plan_ladder_rungs([_robot_call(source=source, target=target)], plc_model="FX5U")
    with pytest.raises(ValueError, match=r"RobotA\.st(In|Out)"):
        ladder_mld_import_xml(original, body, cpu="FX5U", pou_name="MainPou")


def test_structure_pin_requires_the_named_type_even_when_members_match():
    original = _robot_xml("FX5U")
    types = original.find(".//{*}dataTypes")
    clone = deepcopy(types.find("./{*}dataType[@name='ST_RobotIn']"))
    clone.set("name", "ST_RobotInCopy")
    types.append(clone)
    original.find(".//{*}variable[@name='g_stRB_In']//{*}derived").set("name", "ST_RobotInCopy")
    with pytest.raises(ValueError, match="expected ST_RobotIn, got ST_RobotInCopy"):
        _call_readback(original, [_robot_call()])


@pytest.mark.parametrize("target,where", [
    ("g_stRB_Out[1]", ".//{*}globalVars"),
    ("g_stRB_Out[1]", ".//{*}variable[@name='g_stRB_Out']"),
    ("stMainOut", ".//{*}pou[@name='MainPou']//{*}localVars"),
    ("stMachine.stReply", ".//{*}variable[@name='stMachine']"),
    ("stMachine.stReply", ".//{*}variable[@name='stReply']"),
])
def test_structure_output_requires_a_writable_path_on_import_and_readback(target, where):
    original = _robot_xml("FX5U")
    rows = [_robot_call(target=target)]
    actual, _, check = _call_readback(original, rows)
    assert check()["call_count"] == 1
    actual.find(where).set("constant", "true")
    with pytest.raises(ValueError, match="writable"):
        check()
    original.find(where).set("constant", "true")
    with pytest.raises(ValueError, match="writable"):
        _call_readback(original, rows)


def test_constant_structure_input_is_readable_but_expressions_are_not_output_labels():
    original = _robot_xml("FX5U")
    original.find(".//{*}globalVars").set("constant", "true")
    _, _, check = _call_readback(original, [_robot_call(target="stMainOut")])
    assert check()["call_count"] == 1
    with pytest.raises(ValueError, match="constant-index element"):
        _call_readback(original, [_robot_call(target="g_stRB_Out[idx+1]")])
    interface = original.find(".//{*}pou[@name='MainPou']/{*}interface")
    local = interface.find("{*}localVars")
    target = local.find("./{*}variable[@name='stMainOut']")
    local.remove(target)
    ET.SubElement(interface, "{http://www.plcopen.org/xml/tc6_0201}constantVars").append(target)
    with pytest.raises(ValueError, match="writable"):
        _call_readback(original, [_robot_call(target="stMainOut")])


@pytest.mark.parametrize("attribute", ["constant", "readOnly"])
@pytest.mark.parametrize("where", [".//{*}globalVars", ".//{*}variable[@name='g_stRB_In']",
                                   ".//{*}variable[@name='bEnable']", ".//{*}dataType[@name='ST_RobotIn']//{*}struct"])
def test_scalar_member_input_checks_its_own_root_and_effective_permissions(where, attribute):
    original = _robot_xml("FX5U")
    rows = [_robot_call(source="stMainIn", target="stMainOut")]
    actual, _, check = _call_readback(original, rows)
    actual.find(where).set(attribute, "false")
    assert check()["call_count"] == 1
    actual.find(where).set(attribute, "true")
    with pytest.raises(ValueError, match="declaration differs"):
        check()
    original.find(where).set(attribute, "1")
    assert check()["call_count"] == 1


def test_scalar_member_readback_does_not_rely_on_another_structure_pin():
    original = _robot_xml("FX5U")
    actual, _, check = _call_readback(original, [_robot_call(source="stMainIn", target="stMainOut")])
    actual.find(".//{*}variable[@name='g_stRB_In']//{*}dimension").set("lower", "1")
    with pytest.raises(ValueError, match="root declaration differs.*bPermit.*g_stRB_In"):
        check()
    for device in ("M0", "X0"):
        row = _robot_call()
        row["fb_call"]["inputs"]["bPermit"] = device
        assert _call_readback(original, [row])[2]()["call_count"] == 1


@pytest.mark.parametrize("dtype,operand", [("INT", "D10"), ("INT", "K10"), ("REAL", "E1.5"),
                                           ("INT", "g_stRB_In[2].iHistory[1]")])
def test_numeric_input_checks_declared_members_without_requiring_device_or_literal_roots(dtype, operand):
    original = _robot_xml("FX5U")
    pin = original.find(".//{*}variable[@name='bPermit']/{*}type")
    pin[0].tag = pin[0].tag.replace("BOOL", dtype)
    row = _robot_call(source="stMainIn", target="stMainOut")
    row["fb_call"]["inputs"]["bPermit"] = operand
    actual, _, check = _call_readback(original, [row])
    assert check()["call_count"] == 1
    if "iHistory" in operand:
        actual.find(".//{*}variable[@name='g_stRB_In']//{*}dimension").set("lower", "1")
        with pytest.raises(ValueError, match="root declaration differs"):
            check()


@pytest.mark.parametrize("where,attribute,value", [
    (".//{*}variable[@name='g_stRB_In']//{*}dimension", "lower", "1"),
    (".//{*}variable[@name='g_stRB_In']//{*}derived", "name", "ST_RobotOut"),
    (".//{*}variable[@name='g_stRB_Out']//{*}dimension", "upper", "3"),
    (".//{*}variable[@name='bEnable']", "name", "bDifferent"),
    (".//{*}variable[@name='iHistory']//{*}dimension", "upper", "4"),
    (".//{*}dataType[@name='ST_Detail']//{*}variable", "name", "iChanged"),
    (".//{*}variable[@name='localInputs']//{*}dimension", "lower", "1"),
    (".//{*}variable[@name='stReply']", "name", "stChanged"),
])
def test_structure_readback_rejects_declaration_drift_with_identical_mld(where, attribute, value):
    rows = [_robot_call(), _robot_call("RobotB", "localInputs[1]", "stMainOut"),
            _robot_call(source="stMachine.stRobot")]
    actual, lines, check = _call_readback(_robot_xml("FX5U"), rows, [
        dict(name="localInputs", data_type="ARRAY[0..2] OF ST_RobotIn")])
    assert check()["call_count"] == 3
    actual.find(where).set(attribute, value)
    assert ladder_mld_contents(actual.find(".//{*}pou[@name='MainPou']")) == lines
    with pytest.raises(ValueError, match="declaration differs|expected ST_RobotIn"):
        check()


def test_readback_requires_unique_nested_types_and_ignores_unrelated_types():
    actual, _, check = _call_readback(_robot_xml("FX5U"), [_robot_call()])
    types = actual.find(".//{*}dataTypes")
    types.find("./{*}dataType[@name='ST_Machine']//{*}variable[@name='stReply']").set("name", "ignored")
    assert check()["call_count"] == 1
    types.append(deepcopy(types.find("./{*}dataType[@name='ST_Detail']")))
    with pytest.raises(ValueError, match="ambiguous native structure type"):
        check()


def _array_xml(dtype, *, actual=None, cpu="FX5U", language="ladder"):
    args = _robot_declarations()
    args["structs"].append(dict(name="ST_Other", fields=deepcopy(args["structs"][0]["fields"])))
    args["global_labels"].extend(dict(name=n, data_type=actual or dtype) for n in ("aSource", "aDest"))
    fb, = args["new_pous"]
    fb["local_labels"] = [dict(name=n, data_type=dtype, **{"class": c}) for n, c in (
        ("aInput", "VAR_INPUT"), ("aScratch", "VAR"), ("aOutput", "VAR_OUTPUT"))]
    fb["rungs"] = [dict(outputs=[dict(op="MOV", args=["D0", "D1"])])]
    if language == "st":
        del fb["rungs"]
        fb.update(language="st", st_text="D1 := D0;")
    args["local_labels"] = [dict(pou="MainPou", declarations=[dict(name="RobotA", data_type=fb["name"])])]
    preflight_st_declarations(cpu, dict(pous=[dict(name="MainPou", kind="program")]), **args)
    return ET.fromstring(declaration_import_xml(project(), cpu, **args))


def _array_call(source="aSource", dest="aDest"):
    return dict(fb_call=dict(instance="RobotA", inputs={"aInput": source} if source else {},
                             outputs={"aOutput": dest} if dest else {}))


@pytest.mark.parametrize("cpu", ["R04ENCPU", "FX5U"])
@pytest.mark.parametrize("language", ["ladder", "st"])
@pytest.mark.parametrize("dtype,header", [
    ("ARRAY[0..3] OF INT", "INT(0..3)"), ("ARRAY[0..7] OF BOOL", "BOOL(0..7)"),
    ("ARRAY[0..1, 0..2] OF INT", "INT(0..1,0..2)"), ("ARRAY[-1..1] OF REAL", "REAL(-1..1)"),
    ("ARRAY[0..1,0..1,0..2] OF DINT", "DINT(0..1,0..1,0..2)"),
    ("ARRAY[0..2] OF ST_RobotIn", "ST_RobotIn(0..2)")])
def test_whole_array_headers_and_moves_for_both_fb_languages(dtype, header, cpu, language):
    original = _array_xml(dtype, cpu=cpu, language=language)
    actual, lines, check = _call_readback(original, [_array_call()], cpu=cpu)
    assert lines == (";*;FB BLK START", "LD SM400", "OUT RobotA.EN", "LD TRUE", "MOVE aSource RobotA.aInput",
                     "FBCALL FB_RobotCtrl (RobotA)", "EN IN:BOOL", "aInput IN:" + header, "ENO OUT:BOOL",
                     "aOutput OUT:" + header, "LD TRUE", "MOVE RobotA.aOutput aDest", ";*;FB BLK END", "END")
    assert check()["connected_pins"] == 3
    actual.find(".//{*}variable[@name='aDest']//{*}dimension").set("upper", "8")
    with pytest.raises(ValueError, match="declaration differs.*aDest"):
        check()


@pytest.mark.parametrize("direction", ["in", "out"])
@pytest.mark.parametrize("formal,actual", [
    ("ARRAY[0..3] OF INT", "ARRAY[1..4] OF INT"),
    ("ARRAY[0..1,0..2] OF INT", "ARRAY[0..5] OF INT"),
    ("ARRAY[0..1,0..2] OF INT", "ARRAY[0..2,0..1] OF INT"),
    ("ARRAY[0..2] OF ST_RobotIn", "ARRAY[0..2] OF ST_Other"),
    ("ARRAY[0..2] OF INT", "ARRAY[0..2] OF BOOL"), ("ARRAY[0..2] OF INT", "INT")])
def test_array_pin_requires_identical_layout_and_named_element(formal, actual, direction):
    row = _array_call(dest=None) if direction == "in" else _array_call(source=None)
    with pytest.raises(ValueError, match="expected ARRAY"):
        _call_readback(_array_xml(formal, actual=actual), [row])


def test_whole_array_member_and_nested_definition_are_checked_on_readback():
    original = _array_xml("ARRAY[0..1] OF INT")
    actual, lines, check = _call_readback(original, [_array_call("g_stRB_In[1].iHistory")])
    assert "MOVE g_stRB_In[1].iHistory RobotA.aInput" in lines and check()["call_count"] == 1
    actual.find(".//{*}variable[@name='iCmd']").set("name", "iEdited")
    with pytest.raises(ValueError, match="ST_RobotIn"):
        check()
    for wrong in ("aSource[1]", "g_stRB_In.iHistory", "g_stRB_In[3].iHistory", "D0", "TON"):
        with pytest.raises(ValueError, match="RobotA.aInput"):
            _call_readback(original, [_array_call(wrong)])


@pytest.mark.parametrize("operand", ["aSource", "aSource[0]", "aSource[0,3]", "aSource[2,0]",
                                     "aSource[1,idx]", "aSource[1,1,1]"])
def test_scalar_pin_requires_a_complete_constant_subscript_on_known_arrays(operand):
    original = _array_xml("ARRAY[0..1,0..2] OF INT")
    original.find(".//{*}variable[@name='aInput']/{*}type")[0] = ET.Element(
        "{http://www.plcopen.org/xml/tc6_0201}INT")
    assert _call_readback(original, [_array_call("aSource[1,2]")])[2]()["call_count"] == 1
    with pytest.raises(ValueError, match="RobotA.aInput"):
        _call_readback(original, [_array_call(operand)])


def test_array_draft_and_native_label_data_agree_on_all_dimensions():
    from gx3.labels import label_type
    from gx3.st_context import draft_context
    from gxworks3.project_xml import _fb_labels

    dtype = "ARRAY[-1..1, 0..2] OF ST_RobotIn"
    original = _array_xml(dtype)
    saved = label_type(dict(type="ST_RobotIn", dimensions=[dict(start=-1, count=3), dict(start=0, count=3)]))
    assert saved == "ARRAY[-1..1,0..2] OF ST_RobotIn"
    assert {t for _, _, t in _fb_labels(original.find(".//{*}pou[@name='FB_RobotCtrl']"))} == {saved}
    args = _robot_declarations()
    args["new_pous"][0]["local_labels"][0]["data_type"] = dtype
    draft = draft_context({}, **args)
    assert draft["pous"][0]["declarations"][2]["data_type"] == saved
    assert args["new_pous"][0]["local_labels"][0]["data_type"] == dtype


def test_array_scope_does_not_enable_unconfirmed_cpu_or_derived_elements():
    for cpu in ("R04CPU", "FX5UC"):
        with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
            _array_xml("ARRAY[0..3] OF INT", cpu=cpu)
        with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
            _call_readback(_array_xml("ARRAY[0..3] OF INT", language="st"), [_array_call()], cpu=cpu)
    for name in ("TON", "FB_RobotCtrl", "ST_Missing"):
        original = _array_xml("ARRAY[0..2] OF ST_RobotIn", language="st")
        original.find(".//{*}variable[@name='aInput']//{*}derived").set("name", name)
        with pytest.raises(ValueError, match="declared structure"):
            _call_readback(original, [_array_call()])


def test_array_prefixed_structure_keeps_ld_fb_label_identity():
    from gx3.labels import label_type
    from gx3.st_context import draft_context
    from gxworks3.project_xml import _fb_labels

    fb = _spec()
    array = "ARRAY[0..2] OF ArrayRobot"
    fb["local_labels"].extend([dict(name="robot", data_type="ArrayRobot"), dict(name="fleet", data_type=array)])
    args = dict(structs=[dict(name="ArrayRobot", fields=[dict(name="bReady", data_type="BOOL")])], new_pous=[fb])
    original = ET.fromstring(declaration_import_xml(project(), "FX5U", **args))
    definition = original.find(".//{*}pou[@name='KeepRun']")
    rows = [{"RowID": i, "class": row.get("class", "VAR"), "name": row["name"], "type": row["data_type"]}
            for i, row in enumerate(fb["local_labels"])]
    rows[-1].update(type="ArrayRobot", dimensions=[dict(start=0, count=3)])
    assert label_type(rows[-1]) == array and label_type(rows[-2]) == "ArrayRobot"
    assert label_type(dict(rows[-1], type=" array [0..2] OF ArrayRobot")) == " array [0..2] OF ArrayRobot"
    draft = draft_context({}, **args)
    assert [row["data_type"] for row in draft["pous"][0]["declarations"][-2:]] == ["ArrayRobot", array]
    source = dict(name="KeepRun", member="fb_LDDB.db", snapshot="v1", language="LD", body_kind="ladder",
                  label_id="42", kind="FUNCTION_BLOCK")
    decoded = dict(sources=[source], labels=dict(groups={"42": dict(scope="function_block", rows=rows)}))
    target = bind_ladder_target(decoded, source, "v1")
    assert target.declarations == _fb_labels(definition)
    _, name, lines, _ = ladder_mld_import_xml(original, BODY, cpu="FX5U", target=target)
    assert name == "KeepRun" and lines == BODY.instructions
    definition.find(".//{*}dimension").set("lower", "1")
    with pytest.raises(ValueError, match="label table"):
        ladder_mld_import_xml(original, BODY, cpu="FX5U", target=target)


def _inout_spec(dtype="INT"):
    labels = [dict(name=n, data_type=t, **{"class": k}) for n, t, k in [
        ("bFirst", "BOOL", "VAR_INPUT"), ("refFirst", dtype, "VAR_IN_OUT"), ("bStatus", "BOOL", "VAR_OUTPUT"),
        ("iSeed", "INT", "VAR_INPUT"), ("refSecond", dtype, "VAR_IN_OUT"), ("iResult", "INT", "VAR_OUTPUT")]]
    return dict(name="FB_RobotCtrl", pou_type="function_block", language="ladder", local_labels=labels,
                rungs=[dict(outputs=[dict(op="MOV", args=["iSeed", "iResult"])])])


def _inout_xml(dtype="INT", *, cpu="FX5U", language="ladder", actual=None):
    args = _robot_declarations()
    fb = _inout_spec(dtype)
    args["new_pous"] = [fb]
    if language == "st":
        del fb["rungs"]
        fb.update(language="st", st_text="iResult := iSeed;")
    args["global_labels"].extend(dict(name=n, data_type=actual or dtype) for n in ("vFirst", "vSecond"))
    args["local_labels"] = [dict(pou="MainPou", declarations=[dict(name="RobotA", data_type=fb["name"])])]
    preflight_st_declarations(cpu, dict(pous=[dict(name="MainPou", kind="program")]), **args)
    return ET.fromstring(declaration_import_xml(project(), cpu, **args))


def _idle_inout_xml(instance="local", dtype="INT"):
    original = _inout_xml(dtype)
    original.find(".//{*}configuration").append(project().find(".//{*}resource"))
    group = original.find(".//{*}pou[@name='MainPou']/{*}interface/{*}localVars")
    row = group.find("{*}variable")
    if instance == "scalar":
        row.find("{*}type")[0] = ET.Element(original.tag.replace("project", "INT"))
    elif instance != "local":
        group.remove(row)
        if instance == "global":
            original.find(".//{*}globalVars").append(row)
    return original


def _stage_inout(original, **options):
    from gxworks3.project_xml import _fb_labels
    target = LadderTarget("fb_LDDB.db", "FB_RobotCtrl", "functionBlock", "42",
                          _fb_labels(original.find(".//{*}pou[@name='FB_RobotCtrl']")), "v1")
    body = LadderMld(("LD bFirst", "OUT bStatus"), ())
    payload, *_ = ladder_mld_import_xml(original, body, cpu="FX5U", target=target)
    return stage_unused_ladder_fb(original, payload, target.name, "FX5U", **options)


@pytest.mark.parametrize("instance", ["none", "local", "global", "scalar"])
@pytest.mark.parametrize("dtype", ["INT", "ST_RobotIn", "ARRAY[0..1,0..2] OF INT", "ARRAY[0..2] OF ST_RobotIn"])
def test_unused_inout_private_locals_follow_formals_and_avoid_existing_names(instance, dtype):
    from gxworks3.project_xml import _fb_labels

    original = _idle_inout_xml(instance, dtype)
    for name, replacement in [("vFirst", "TEMPCONVERT0"), ("vSecond", "tempArg1")]:
        original.find(f".//{{*}}variable[@name='{name}']").set("name", replacement)
    main = original.find(".//{*}pou[@name='MainPou']")
    mld = main.find(".//{*}bodyMLD")
    mld.insert(1, ET.Element(mld[0].tag, content="FEND"))
    stage = _stage_inout(original, reserved=("tempconvert1", "temparg0"))
    assert stage.instantiated == (instance in {"local", "global"})
    assert (stage.detach is not None) == (instance == "scalar")
    assert stage.symbols == ("TempConvert2", "TempArg2", "TempArg3")
    assert stage.call.in_outs == (("refFirst", "TempArg2"), ("refSecond", "TempArg3"))
    assert stage.caller == "MainPou"
    staged = ET.fromstring(stage.temporary)
    caller = staged.find(".//{*}pou[@name='MainPou']")
    assert {("VAR", "TempConvert2", "FB_RobotCtrl"), ("VAR", "TempArg2", dtype),
            ("VAR", "TempArg3", dtype)} <= set(_fb_labels(caller))
    lines = ladder_mld_contents(caller)
    assert lines.index("FBCALL FB_RobotCtrl (TempConvert2)") < lines.index("FEND")
    stage.check_removed(original)
    restored = ET.fromstring(stage.restore).find(".//{*}pou")
    assert ladder_mld_contents(restored) == ladder_mld_contents(main)
    assert (restored.find("{*}interface") is None) == stage.instantiated


def _add_st_caller(original, source):
    ns = original.tag.split("}")[0] + "}"
    program = ET.SubElement(original.find(".//{*}pous"), ns + "pou", name="StCaller", pouType="program")
    st = ET.SubElement(ET.SubElement(program, ns + "body"), ns + "ST")
    ET.SubElement(st, "{http://www.w3.org/1999/xhtml}html").text = source
    ET.SubElement(original.find(".//{*}resource"), ns + "pouInstance", name="StCaller")
    return program


@pytest.mark.parametrize("language", ["ladder", "st", "inline"])
def test_called_ld_fb_uses_existing_call_in_any_readable_caller(language):
    original = _idle_inout_xml("global" if language == "st" else "local")
    source = "IF M10 THEN robotA(refFirst := vFirst, refSecond := vSecond); END_IF;"
    if language == "st":
        _add_st_caller(original, source)
    elif language == "inline":
        mld = original.find(".//{*}pou[@name='MainPou']//{*}bodyMLD")
        mld[:] = [ET.Element(mld[0].tag, content=s) for s in ("LD SM400", "STB1", "END", "<STB1>", source, "</STB1>")]
    else:
        original, _, _ = _call_readback(original, [_inout_call()])
    assert _stage_inout(original) is None


def test_comments_literals_and_shadowed_names_are_not_st_calls_to_the_target():
    original = _idle_inout_xml("global")
    st = _add_st_caller(original, "(* RobotA(); *) txt := 'RobotA()'; // robotA();\n")
    assert _stage_inout(original).instantiated
    other = deepcopy(original.find(".//{*}pou[@name='MainPou']/{*}interface"))
    row = deepcopy(original.find(".//{*}variable[@name='RobotA']"))
    row.find(".//{*}derived").set("name", "OtherFB")
    other.find("{*}localVars").append(row)
    st.insert(0, other)
    st.find(".//{*}html").text = "RobotA();"
    assert _stage_inout(original).instantiated


@pytest.mark.parametrize("source", ["FBD", "canvas", "partial_ld", "bad_st", "inline", "orphan", "indirect",
                                     "wrong_instance", "missing_body", "other_source", "missing_type", "unlisted"])
def test_unreadable_or_ambiguous_callers_cannot_prove_unused(source):
    original = _idle_inout_xml("global")
    main = original.find(".//{*}pou[@name='MainPou']")
    mld = main.find(".//{*}bodyMLD")
    if source == "FBD":
        main.find(".//{*}LD").tag = original.tag.replace("project", "FBD")
    elif source == "canvas":
        ET.SubElement(main.find(".//{*}data"), original.tag.replace("project", "bodyFBD"))
    elif source == "partial_ld":
        ET.SubElement(main.find(".//{*}LD"), original.tag.replace("project", "block"), typeName="FB_RobotCtrl")
    elif source == "missing_body":
        st = _add_st_caller(original, "RobotA();")
        st.remove(st.find("{*}body"))
    elif source == "other_source":
        ET.SubElement(main.find(".//{*}data"), original.tag.replace("project", "bodyUnknown"))
    elif source == "missing_type":
        _add_st_caller(original, "RobotA();")
        original.find(".//{*}variable[@name='RobotA']/{*}type").clear()
    elif source == "unlisted":
        ET.SubElement(original.find(".//{*}resource"), original.tag.replace("project", "pouInstance"), name="Missing")
    elif source in ("bad_st", "indirect"):
        _add_st_caller(original, "RobotA(" if source == "bad_st" else "owner.RobotA();")
    elif source == "wrong_instance":
        mld[0].set("content", "FBCALL FB_RobotCtrl (missing)")
    else:
        mld[0].set("content", "STB1")
        if source == "inline":
            mld.extend(ET.Element(mld[0].tag, content=line) for line in ("<STB1>", "RobotA(", "</STB1>"))
    with pytest.raises(ValueError, match="Cannot determine whether FB_RobotCtrl is called"):
        _stage_inout(original)


def _inout_call(first="vFirst", second="vSecond"):
    return dict(fb_call=dict(instance="RobotA", in_outs={"refSecond": second, "RefFirst": first}))


@pytest.mark.parametrize("edited", ["MainPou", "FB_RobotCtrl"])
def test_existing_inout_dependencies_respect_local_shadowing(edited):
    from gxworks3.project_xml import check_ladder_dependencies

    original, _, _ = _call_readback(_inout_xml(), [_inout_call()], [dict(name="vFIRST", data_type="INT")])
    actual = deepcopy(original)
    actual.find(".//{*}globalVars/{*}variable[@name='vFirst']").set("readOnly", "true")
    check_ladder_dependencies(original, original, actual, edited)
    actual.find(".//{*}localVars/{*}variable[@name='vFIRST']").set("readOnly", "true")
    with pytest.raises(ValueError, match="vFIRST.*readOnly"):
        check_ladder_dependencies(original, original, actual, edited)


def test_ld_dependency_roots_ignore_members_literals_and_comments():
    from gx3.ld_mld import instruction_roots

    assert instruction_roots("MOV aRows[ix+1,stPos.col].values[iSlot].word target[1]") == {
        "arows", "ix", "stpos", "islot", "target"}
    assert instruction_roots('MOV "x vFirst vSecond" vCount') == {"vcount"}
    assert not instruction_roots(";*; vFirst vSecond")


def test_inout_caller_and_operand_checks_propagate_protection(monkeypatch):
    from gxworks3 import project_xml

    original = _idle_inout_xml()
    actual, _, check = _call_readback(original, [_inout_call()])
    resolve = project_xml._ld_variable

    def protected(root, pou, name, *args, **kwargs):
        if root is actual and name.casefold() == blocked:
            raise GX3ProtectionError()
        return resolve(root, pou, name, *args, **kwargs)

    monkeypatch.setattr(project_xml, "_ld_variable", protected)
    blocked = "robota"
    with pytest.raises(GX3ProtectionError):
        project_xml._ladder_fb_calls(actual, "FB_RobotCtrl")
    blocked = "vfirst"
    with pytest.raises(GX3ProtectionError):
        check()


@pytest.mark.parametrize("language", ["ladder", "st"])
@pytest.mark.parametrize("other", ["refSecond", "bFirst", "bStatus"])
def test_inout_readback_compares_effective_order_in_each_direction(language, other):
    from gxworks3.project_xml import check_declaration_readback

    original = _inout_xml(language=language)
    actual = deepcopy(original)
    for line in actual.findall(".//{*}interface//{*}variableLineNumber"):
        line.set("number", str(10 * int(line.get("number"))))
    check_declaration_readback(original, actual)
    first, second = [actual.find(f".//{{*}}variable[@name='{key}']//{{*}}variableLineNumber")
                     for key in ("refFirst", other)]
    first.attrib["number"], second.attrib["number"] = second.attrib["number"], first.attrib["number"]
    with pytest.raises(ValueError, match="FB_RobotCtrl"):
        check_declaration_readback(original, actual)


@pytest.mark.parametrize("cpu", ["R04ENCPU", "FX5U"])
@pytest.mark.parametrize("language", ["ladder", "st"])
@pytest.mark.parametrize("dtype,header,move", [
    ("BOOL", "BOOL", "OUT"), ("INT", "INT", "MOV"), ("DINT", "DINT", "DMOV"), ("REAL", "REAL", "EMOV"),
    ("ST_RobotIn", "ST_RobotIn", "MOVE"), ("ARRAY[0..7] OF BOOL", "BOOL(0..7)", "MOVE"),
    ("ARRAY[0..1,0..2] OF INT", "INT(0..1,0..2)", "MOVE"),
    ("ARRAY[0..2] OF ST_RobotIn", "ST_RobotIn(0..2)", "MOVE")])
def test_inout_both_directions_follow_native_declaration_rows(cpu, language, dtype, header, move):
    original = _inout_xml(dtype, cpu=cpu, language=language)
    actual, lines, check = _call_readback(original, [_inout_call()], cpu=cpu)
    assert check()["connected_pins"] == 5
    assert lines[7:17] == ("FBCALL FB_RobotCtrl (RobotA)", "EN IN:BOOL", "bFirst IN:BOOL",
                            f"refFirst IN:{header}", "iSeed IN:INT", f"refSecond IN:{header}",
                            "ENO OUT:BOOL", f"refFirst OUT:{header}", "bStatus OUT:BOOL", f"refSecond OUT:{header}")
    assert lines[17] == "iResult OUT:INT"
    for i, suffix in enumerate(("First", "Second")):
        value, pin = "v" + suffix, "RobotA.ref" + suffix
        for start, left, right in ((3, value, pin), (18, pin, value)):
            expected = (f"LD {left}", f"OUT {right}") if move == "OUT" else ("LD TRUE", f"{move} {left} {right}")
            assert lines[start + 2*i:start + 2*i + 2] == expected
    actual.find(".//{*}variable[@name='refFirst']//{*}variableLineNumber").set("number", "9")
    with pytest.raises(ValueError, match="declarations"):
        check()


@pytest.mark.parametrize("dtype", ["BOOL", "ST_RobotIn", "ARRAY[0..1,0..2] OF INT"])
@pytest.mark.parametrize("field", [None, "inputs", "outputs"])
def test_inout_cannot_be_omitted_or_bound_on_an_optional_side(dtype, field):
    call = _inout_call()
    missing = call["fb_call"]["in_outs"].pop("RefFirst")
    if field:
        call["fb_call"][field] = {"refFirst": missing}
    with pytest.raises(ValueError, match="in_outs.*refFirst|refFirst.*in_outs"):
        _call_readback(_inout_xml(dtype), [call])


@pytest.mark.parametrize("value", ["TRUE", "FALSE", "K5", "H0A", "E1.5", "aGrid[idx]", 11, 2.5, "vFirst+1"])
def test_inout_ladder_planner_rejects_literals_and_expressions(value):
    report, ladder = plan_ladder_rungs([_inout_call(value)], plc_model="FX5U")
    assert report["error_count"] and ladder is None
    assert "in_outs" in str(report["diagnostics"]) and "RefFirst" in str(report["diagnostics"])


def test_inout_binding_names_are_case_insensitive_and_distinct():
    call = _inout_call()
    call["fb_call"]["in_outs"]["REFFIRST"] = "vSecond"
    report, ladder = plan_ladder_rungs([call], plc_model="FX5U")
    assert report["error_count"] and ladder is None and "REFFIRST" in str(report["diagnostics"])
    call["fb_call"]["in_outs"] = dict(refFirst="vFirst", refSecond="vSecond", iSeed="D1")
    with pytest.raises(ValueError, match="in_outs.*iSeed"):
        _call_readback(_inout_xml(), [call])


@pytest.mark.parametrize("dtype,operand", [
    ("BOOL", "M0"), ("INT", "D10"), ("DINT", "D12"), ("REAL", "D14"),
    ("BOOL", "g_stRB_In[1].bEnable"), ("ST_RobotIn", "g_stRB_In[1]"),
    ("ARRAY[0..1] OF INT", "g_stRB_In[1].iHistory")])
def test_inout_aliases_bind_the_same_writable_operand_twice(dtype, operand):
    _, _, check = _call_readback(_inout_xml(dtype), [_inout_call(operand, operand)])
    assert check()["connected_pins"] == 5


@pytest.mark.parametrize("dtype,operand", [
    ("INT", "M0"), ("BOOL", "D0"), ("BOOL", "X0"), ("DINT", "D999999"), ("INT", "UnknownName"),
    ("ARRAY[0..1,0..2] OF INT", "D0"), ("ST_RobotIn", "g_stRB_In"), ("BOOL", "g_stRB_In[1].iCmd")])
def test_inout_rejects_untyped_storage_or_wrong_kind(dtype, operand):
    with pytest.raises(ValueError, match="in_outs.*refFirst"):
        _call_readback(_inout_xml(dtype), [_inout_call(operand)])


@pytest.mark.parametrize("dtype", ["INT", "ST_RobotIn", "ARRAY[0..2] OF ST_RobotIn"])
@pytest.mark.parametrize("where", [".//{*}globalVars", ".//{*}variable[@name='vFirst']"])
@pytest.mark.parametrize("attr", ["constant", "readOnly"])
def test_inout_requires_writable_actual_on_import_and_readback(dtype, where, attr):
    original = _inout_xml(dtype)
    actual, _, check = _call_readback(original, [_inout_call()])
    actual.find(where).set(attr, "true")
    with pytest.raises(ValueError, match="writable"):
        check()
    original.find(where).set(attr, "1")
    with pytest.raises(ValueError, match="writable"):
        _call_readback(original, [_inout_call()])


@pytest.mark.parametrize("side", ["in", "out", "both", "header", "bounds", "class", "element"])
def test_inout_independent_readback_catches_changed_binding_type_or_direction(side):
    original = _inout_xml("ARRAY[0..2] OF ST_RobotIn")
    actual, _, check = _call_readback(original, [_inout_call()])
    if side == "bounds":
        actual.find(".//{*}variable[@name='vFirst']//{*}dimension").set("lower", "1")
    elif side == "class":
        actual.find(".//{*}inOutVars").tag = "{http://www.plcopen.org/xml/tc6_0201}localVars"
    elif side == "element":
        actual.find(".//{*}variable[@name='iHistory']//{*}dimension").set("upper", "4")
    else:
        for ins in actual.findall(".//{*}pou[@name='MainPou']//{*}instruction"):
            s = ins.get("content")
            if side == "header" and s.startswith("refFirst OUT:"):
                ins.set("content", s.replace("OUT:", "IN:"))
            if (side in {"in", "both"} and s.startswith("MOVE v") or
                    side in {"out", "both"} and s.startswith("MOVE RobotA.")):
                ins.set("content", s.replace("vFirst", "_tmp").replace("vSecond", "vFirst").replace("_tmp", "vSecond"))
    with pytest.raises(ValueError):
        check()


@pytest.mark.parametrize("dtype", ["WORD", "DWORD", "TIME", "ARRAY[0..2] OF WORD", "TON"])
def test_inout_excludes_unverified_st_types_and_unsupported_cpus(dtype):
    with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
        _inout_xml("BOOL", cpu="R04CPU")
    with pytest.raises(ValueError):
        _call_readback(_inout_xml(dtype, language="st"), [_inout_call()])


@pytest.mark.parametrize("formal,actual", [
    ("ARRAY[0..3] OF INT", "ARRAY[1..4] OF INT"),
    ("ARRAY[0..1,0..2] OF INT", "ARRAY[0..5] OF INT"),
    ("ARRAY[0..1,0..2] OF INT", "ARRAY[0..2,0..1] OF INT")])
def test_inout_preserves_ordered_bounds_even_when_storage_size_matches(formal, actual):
    with pytest.raises(ValueError, match="in_outs.*expected ARRAY"):
        _call_readback(_inout_xml(formal, actual=actual), [_inout_call()])


def test_inout_member_flags_and_ambiguous_order_prevent_import():
    original = _inout_xml("INT")
    first = original.find(".//{*}variable[@name='refFirst']//{*}variableLineNumber")
    first.set("number", "1")
    with pytest.raises(ValueError, match="pin order"):
        _call_readback(original, [_inout_call()])
    first.set("number", "2")
    original.find(".//{*}variable[@name='iCmd']").set("readOnly", "true")
    with pytest.raises(ValueError, match="writable"):
        _call_readback(original, [_inout_call(first="g_stRB_In[1].iCmd")])


def test_composite_pins_do_not_enable_library_fbs_or_fun_calls():
    original = _robot_xml("FX5U", "st")
    _, body = plan_ladder_rungs([_robot_call()], plc_model="FX5U")
    for kind in ("TON", "FB_RobotCtrl"):
        changed = deepcopy(original)
        dtype = changed.find(".//{*}variable[@name='stIn']/{*}type")
        dtype[0].set("name", kind)
        with pytest.raises(ValueError, match="FB_RobotCtrl.stIn"):
            ladder_mld_import_xml(changed, body, cpu="FX5U", pou_name="MainPou")
    fun = dict(name="ReadCmd", pou_type="function", return_type="INT", st_text="ReadCmd := stIn.iCmd;",
               local_labels=[{"name": "stIn", "class": "VAR_INPUT", "data_type": "ST_RobotIn"}])
    payload = declaration_import_xml(original, "FX5U", new_pous=[fun])
    original.find(".//{*}pous").append(ET.fromstring(payload).find(".//{*}pou"))
    _, call = plan_ladder_rungs([dict(fun_call=dict(function="ReadCmd", inputs=dict(stIn="stMainIn"),
                                                  result="D0"))], plc_model="FX5U")
    with pytest.raises(ValueError, match="unsupported LD pin type: DERIVED"):
        ladder_mld_import_xml(original, call, cpu="FX5U", pou_name="MainPou")
    original.find(".//{*}pou[@name='ReadCmd']//{*}variable/{*}type")[0] = deepcopy(
        original.find(".//{*}variable[@name='g_stRB_In']/{*}type/{*}array"))
    with pytest.raises(ValueError, match="unsupported LD pin type: ARRAY"):
        ladder_mld_import_xml(original, call, cpu="FX5U", pou_name="MainPou")


@pytest.mark.parametrize("cpu", ["FX5U", "R04ENCPU"])
@pytest.mark.parametrize("dtype,move", [("WORD", "MOV"), ("DWORD", "DMOV")])
def test_existing_st_scalar_pin_accepts_word_array_element_and_checks_bounds(cpu, dtype, move):
    original = _array_xml(dtype, actual=f"ARRAY[0..2] OF {dtype}", cpu=cpu, language="st")
    original.find(".//{*}variable[@name='aSource']").set("name", "gValues")
    actual, lines, check = _call_readback(original, [_array_call("gValues[1]", "aDest[2]")], cpu=cpu)
    assert f"{move} gValues[1] RobotA.aInput" in lines and f"{move} RobotA.aOutput aDest[2]" in lines
    assert check()["call_count"] == 1
    for invalid in ("gValues[3]", "gValues", "gValues[1,1]"):
        with pytest.raises(ValueError, match="RobotA.aInput"):
            _call_readback(original, [_array_call(invalid, "aDest[2]")], cpu=cpu)
    actual.find(".//{*}variable[@name='gValues']//{*}dimension").set("lower", "1")
    with pytest.raises(ValueError, match="root declaration differs.*gValues"):
        check()
    with pytest.raises(ValueError, match="unsupported LD pin type: ARRAY"):
        _call_readback(_array_xml(f"ARRAY[0..2] OF {dtype}", cpu=cpu, language="st"), [_array_call()], cpu=cpu)


@pytest.mark.parametrize("cpu", ["R04CPU", "FX5UC"])
@pytest.mark.parametrize("kind,operand", [("INT", "gInts[1]"), ("BOOL", "g_stRB_In[1].bEnable")])
def test_scalar_pin_resolves_arrays_without_enabling_typed_formals(cpu, kind, operand):
    original = _array_xml(kind, actual="ARRAY[0..2] OF INT", cpu=cpu, language="st")
    original.find(".//{*}variable[@name='aSource']").set("name", "gInts")
    actual, _, check = _call_readback(original, [_array_call(operand, None)], cpu=cpu)
    assert check()["call_count"] == 1
    actual.find(f".//{{*}}variable[@name='{operand.split('[')[0]}']//{{*}}dimension").set("lower", "1")
    with pytest.raises(ValueError, match="root declaration differs"):
        check()
    for invalid in (operand.replace("[1]", "[3]"), "g_stRB_In[1].iCmd" if kind == "BOOL" else "gInts"):
        with pytest.raises(ValueError, match="RobotA.aInput"):
            _call_readback(original, [_array_call(invalid, None)], cpu=cpu)


@pytest.mark.parametrize("cpu", ["R04CPU", "FX5UC"])
def test_scalar_array_operands_do_not_enable_composite_or_inout_pins(cpu):
    scalar = _array_xml("INT", cpu=cpu, language="st")
    with pytest.raises(ValueError, match="in-range index"):
        _call_readback(scalar, [_array_call("aSource[1]", None)], cpu=cpu)
    for formal, call in [(_robot_xml("FX5U", "st"), _robot_call()),
                         (_array_xml("ARRAY[0..2] OF INT", language="st"), _array_call()),
                         (_inout_xml(language="st"), _inout_call())]:
        with pytest.raises(ValueError, match="R04ENCPU/FX5U"):
            _call_readback(formal, [call], cpu=cpu)


def test_scalar_funcall_and_existing_st_word_dword_fb_preserve_native_transfers():
    fun = dict(name="AddOne", pou_type="function", return_type="INT", st_text="AddOne := iRaw + 1;",
               local_labels=[{"name": "iRaw", "data_type": "INT", "class": "VAR_INPUT"}])
    fb = dict(name="WordPair", pou_type="function_block", st_text="wOut := wIn; dwOut := dwIn;",
              local_labels=[{"name": prefix + suffix, "data_type": kind, "class": category}
                            for suffix, category in (("In", "VAR_INPUT"), ("Out", "VAR_OUTPUT"))
                            for prefix, kind in (("w", "WORD"), ("dw", "DWORD"))])
    original = ET.fromstring(declaration_import_xml(project(), "FX5U", new_pous=[fun, fb], local_labels=[
        dict(pou="MainPou", declarations=[dict(name="PairA", data_type="WordPair")])]))
    _, lines, check = _call_readback(original, [
        dict(fun_call=dict(function="AddOne", inputs=dict(iRaw="D0"), result="D1")),
        dict(fb_call=dict(instance="PairA", inputs=dict(wIn="D2", dwIn="D4"),
                          outputs=dict(wOut="D6", dwOut="D8")))])
    assert lines == (
        ";*;FUN BLK START", "LD TRUE", "MOV D0 iRaw", "FUNCALL AddOne", "iRaw IN:INT", "AddOne OUT:INT",
        "LD TRUE", "MOV AddOne D1", ";*;FUN BLK END",
        ";*;FB BLK START", "LD SM400", "OUT PairA.EN", "LD TRUE", "MOV D2 PairA.wIn", "LD TRUE",
        "DMOV D4 PairA.dwIn", "FBCALL WordPair (PairA)", "EN IN:BOOL", "wIn IN:UINT_WORD", "dwIn IN:DWORD",
        "ENO OUT:BOOL", "wOut OUT:UINT_WORD", "dwOut OUT:DWORD", "LD TRUE", "MOV PairA.wOut D6",
        "LD TRUE", "DMOV PairA.dwOut D8", ";*;FB BLK END", "END")
    assert check()["sites"] == [dict(instruction_index=16, instance="PairA", definition="WordPair", connected_pins=5)]


@pytest.mark.parametrize("language", ["ladder", "st"])
def test_structure_pins_do_not_admit_free_form_fb_bodies(language):
    original = _robot_xml("FX5U", language)
    fb = original.find(".//{*}pou[@name='FB_RobotCtrl']")
    body = fb.find("{*}body")
    if language == "ladder":
        ET.SubElement(body.find("{*}addData/{*}data"), "{http://www.plcopen.org/xml/tc6_0201}bodyFBD")
    else:
        ET.SubElement(body, "{http://www.plcopen.org/xml/tc6_0201}FBD")
    _, plan = plan_ladder_rungs([_robot_call()], plc_model="FX5U")
    with pytest.raises(ValueError, match="ordinary"):
        ladder_mld_import_xml(original, plan, cpu="FX5U", pou_name="MainPou")


@pytest.mark.parametrize("bad", ["swap_in", "swap_out", "declaration", "header", "direction", "order", "move",
                                 "instance", "enable", "bounds", "empty_body"])
def test_native_structure_calls_compare_submitted_bindings_independently(bad):
    original = _robot_xml("R04ENCPU")
    actual = deepcopy(original)
    # The intermediate declaration export can lack converted instructions.
    original.find(".//{*}pou[@name='FB_RobotCtrl']/{*}body/{*}addData/{*}data/{*}bodyMLD").clear()
    _, body = plan_ladder_rungs([_robot_call(), _robot_call("RobotB", "g_stRB_In[2]", "g_stRB_Out[2]")],
                                plc_model="R04ENCPU")
    payload, caller, _, _ = ladder_mld_import_xml(original, body, cpu="R04ENCPU", pou_name="MainPou")
    old = actual.find(".//{*}pou[@name='MainPou']")
    old.find("./{*}body")[1] = ET.fromstring(payload).find(".//{*}body/{*}addData")

    def check():
        # Even when the generated document and the native export agree, the request is authoritative.
        return check_ladder_calls(original, actual, actual, caller, body.instructions, "replace",
                                  lambda rows: _normalized_mld(rows, "R04ENCPU"))

    assert check()["connected_pins"] == 8
    if bad == "declaration":
        actual.find(".//{*}variable[@name='stIn']/{*}type/{*}derived").set("name", "ST_RobotOut")
    elif bad == "enable":
        actual.find(".//{*}pou[@name='FB_RobotCtrl']/{*}addData/{*}data/{*}pouProperties").set("isEnEno", "false")
    elif bad == "bounds":
        actual.find(".//{*}variable[@name='g_stRB_In']/{*}type/{*}array/{*}dimension").attrib.pop("upper")
    elif bad == "empty_body":
        actual.find(".//{*}pou[@name='FB_RobotCtrl']/{*}body/{*}addData/{*}data/{*}bodyMLD").clear()
    else:
        replacements = {
            "instance": {"FBCALL FB_RobotCtrl (RobotA)": "FBCALL FB_RobotCtrl (RobotB)"},
            "swap_in": {"MOVE g_stRB_In[1] RobotA.stIn": "MOVE g_stRB_In[2] RobotA.stIn",
                        "MOVE g_stRB_In[2] RobotB.stIn": "MOVE g_stRB_In[1] RobotB.stIn"},
            "swap_out": {"MOVE RobotA.stOut g_stRB_Out[1]": "MOVE RobotA.stOut g_stRB_Out[2]",
                         "MOVE RobotB.stOut g_stRB_Out[2]": "MOVE RobotB.stOut g_stRB_Out[1]"},
            "header": {"stIn IN:ST_RobotIn": "stIn IN:ST_RobotOut"},
            "direction": {"stIn IN:ST_RobotIn": "stIn OUT:ST_RobotIn"},
            "order": {"stIn IN:ST_RobotIn": "bPermit IN:BOOL", "bPermit IN:BOOL": "stIn IN:ST_RobotIn"},
            "move": {"MOVE RobotA.stOut g_stRB_Out[1]": "MOV RobotA.stOut g_stRB_Out[1]"},
        }[bad]
        for row in old.findall(".//{*}instruction"):
            if row.get("content") in replacements:
                row.set("content", replacements[row.get("content")])
    with pytest.raises(ValueError):
        check()


def test_readback_rejects_same_type_structure_swap_inside_one_call():
    original = _robot_xml("FX5U")
    pins = original.find(".//{*}pou[@name='FB_RobotCtrl']/{*}interface/{*}inputVars")
    other = deepcopy(pins.find("./{*}variable[@name='stIn']"))
    other.set("name", "stOther")
    pins.append(other)
    row = _robot_call()
    row["fb_call"]["inputs"]["stOther"] = "g_stRB_In[2]"
    actual, _, check = _call_readback(original, [row])
    main = actual.find(".//{*}pou[@name='MainPou']")
    assert check()["connected_pins"] == 5
    main.find(".//{*}instruction[@content='MOVE g_stRB_In[1] RobotA.stIn']").set(
        "content", "MOVE g_stRB_In[2] RobotA.stIn")
    main.find(".//{*}instruction[@content='MOVE g_stRB_In[2] RobotA.stOther']").set(
        "content", "MOVE g_stRB_In[1] RobotA.stOther")
    with pytest.raises(ValueError, match=r"IN transfer differs for RobotA\.stIn"):
        check()


def test_ld_draft_preserves_protection_errors(monkeypatch):
    from application.gx3_authoring import _draft

    def denied(*args, **kwargs):
        raise GX3ProtectionError("GX3_BLOCK_PASSWORD_PROTECTED")

    monkeypatch.setattr("gxworks3.project_xml.preflight_st_declarations", denied)
    with pytest.raises(GX3ProtectionError) as exc:
        _draft("FX5U", {}, _robot_declarations())
    assert exc.value.code == "GX3_BLOCK_PASSWORD_PROTECTED"


def test_ld_fb_definition_does_not_schedule_or_terminate_program():
    root = ET.fromstring(declaration_import_xml(project(), "FX5U", new_pous=[_spec()]))
    fb, = root.findall(".//{*}pou")
    assert fb.get("pouType") == "functionBlock"
    assert fb.find(".//{*}pouProperties").get("isEnEno") == "true"
    assert root.find(".//{*}pouInstance") is None
    assert ladder_mld_contents(fb) == ("LD RequestBit", "OUT Held", "LD Held", "OUT Running")


@pytest.mark.parametrize("patch", [dict(st_text="Held := TRUE;"), dict(rungs=[]), dict(pou_type="program"),
                                   dict(local_labels=[dict(name="Held", data_type="STRING")])])
def test_ld_fb_rejects_mixed_languages_wrong_kind_and_type(patch):
    with pytest.raises(ValueError):
        declaration_import_xml(project(), "FX5U", new_pous=[dict(_spec(), **patch)])


def test_single_contact_edit_requires_unique_baseline():
    root = project()
    edit = LadderMld((), (), ("LD Held", "LDI Held"))
    _, _, contents, _ = ladder_mld_import_xml(root, edit, cpu="FX5U", target=TARGET)
    assert contents == ("LDI Held", "OUT M0")
    old = root.find(".//{*}pou[@name='Latch']//{*}bodyMLD")
    old.append(deepcopy(old[0]))
    with pytest.raises(ValueError, match="unique native"):
        ladder_mld_import_xml(root, edit, cpu="FX5U", target=TARGET)


def test_new_ladder_fb_calls_require_final_body_and_same_schedule():
    spec = _spec()
    staged = ET.fromstring(declaration_import_xml(project(), "FX5U", new_pous=[spec]))
    actual = deepcopy(staged)
    staged.find(".//{*}bodyMLD").clear()
    check_new_ladder_fbs(staged, actual, [spec], "FX5U")
    for node, field in [("instruction", "content"), ("variable", "name"), ("pouProperties", "isEnEno")]:
        changed = deepcopy(actual)
        changed.find(".//{*}" + node).set(field, "wrong")
        with pytest.raises(ValueError):
            check_new_ladder_fbs(staged, changed, [spec], "FX5U")
    with pytest.raises(ValueError):
        check_new_ladder_fbs(staged, staged, [spec], "FX5U")


def test_ld_fb_staging_accepts_empty_body_but_checks_properties_schedule_and_peers():
    original = project()
    payload = ET.fromstring(declaration_import_xml(original, "FX5U", new_pous=[_spec()]))
    actual = deepcopy(original)
    fb = deepcopy(payload.find(".//{*}pou"))
    fb.find(".//{*}bodyMLD").clear()
    actual.find(".//{*}pous").append(fb)
    check_ladder_registration(original, payload, actual, ["KeepRun"])
    for path, field in [("pou[@name='KeepRun']//{*}pouProperties", "isEnEno"),
                        ("pou[@name='Latch']//{*}instruction", "content"), ("pouInstance", "name")]:
        changed = deepcopy(actual)
        changed.find(".//{*}" + path).set(field, "KeepRun")
        with pytest.raises(ValueError):
            check_ladder_registration(original, payload, changed, ["KeepRun"])


@pytest.mark.parametrize("bad", ["swap", "definition", "instance", "alias", "kind", "direction", "enable", "eno"])
def test_ld_fb_native_calls_compare_submitted_pins_even_when_generated_xml_agrees(bad):
    spec = _spec()
    spec["local_labels"].append({"name": "ReadyBit", "class": "VAR_OUTPUT", "data_type": "BOOL"})
    original = project()
    original.find(".//{*}pous").append(
        ET.fromstring(declaration_import_xml(original, "FX5U", new_pous=[spec])).find(".//{*}pou"))
    calls = tuple(LadderFbCall("SharedInst", (("RequestBit", f"M{i}"),),
                               (("ReadyBit", f"Y{i+1}"), ("Running", f"Y{i}")), ("LD M20",), "M21")
                  for i in (2, 4))
    payload, name, _, _ = ladder_mld_import_xml(
        original, LadderMld(calls, ()), mode="append", cpu="FX5U", pou_name="MainPou",
        local_labels=[dict(name="SharedInst", data_type="KeepRun")])
    actual = deepcopy(original)
    pous = actual.find(".//{*}pous")
    pous.remove(pous[0])
    pous.append(ET.fromstring(payload).find(".//{*}pou"))

    def check():
        # Both the generated document and readback carry the same error.
        return check_ladder_calls(original, actual, actual, name, calls, "append",
                                  lambda lines: _normalized_mld(lines, "FX5U"))

    result = check()
    assert result["connected_pins"] == 10 and result["call_count"] == 2
    assert len({site["instruction_index"] for site in result["sites"]}) == 2
    if bad == "definition":
        actual.find(".//{*}derived").set("name", "Latch")
    else:
        changes = {"swap": {"OUT Y2": "OUT Y3", "OUT Y3": "OUT Y2"},
                   "instance": {"FBCALL KeepRun (SharedInst)": "FBCALL KeepRun (Other)"},
                   "alias": {"LD SharedInst.ReadyBit": "LD SharedInst.Running"},
                   "kind": {"ReadyBit OUT:BOOL": "ReadyBit OUT:INT"},
                   "direction": {"ReadyBit OUT:BOOL": "ReadyBit IN:BOOL"},
                   "enable": {"LD M20": "LD M22"}, "eno": {"OUT M21": "OUT M23"}}[bad]
        for row in actual.findall(".//{*}instruction"):
            if row.get("content") in changes:
                row.set("content", changes[row.get("content")])
    with pytest.raises(ValueError):
        check()


@pytest.mark.parametrize("kind,move", [("INT", "MOV"), ("DINT", "DMOV"), ("REAL", "EMOV")])
def test_numeric_ladder_fb_append_keeps_native_end_convention(kind, move):
    spec = _spec()
    for row in spec["local_labels"]:
        row["data_type"] = kind
    spec["rungs"] = [dict(conditions=[], outputs=[dict(op=move, args=["RequestBit", "Running"])])]
    xml = ET.fromstring(declaration_import_xml(project(), "FX5U", new_pous=[spec]))
    assert ladder_mld_contents(xml.find(".//{*}pou")) == ("LD SM400", move + " RequestBit Running")
    _, _, lines, _ = ladder_mld_import_xml(project(), BODY, mode="append", cpu="FX5U", target=TARGET)
    assert lines == ("LD Held", "OUT M0", "LDI Held", "OUT M0")
