# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Ordinary Ladder FB identity and native PLCopen round trips."""
from copy import deepcopy
import struct
from xml.etree import ElementTree as ET

import pytest

from gx3.ld_mld import LadderFbCall, LadderMld
from gx3.lddb import LadderTarget, _ladder_owner, bind_ladder_target
from gx3.models import GX3FormatError
from gxworks3.project_xml import (check_ladder_calls, check_ladder_context, check_ladder_registration,
                                  check_new_ladder_fbs, declaration_import_xml,
                                  fb_file_names, ladder_mld_contents, ladder_mld_import_xml, stage_unused_ladder_fb)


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
    stage, restore, instance = stage_unused_ladder_fb(original, payload, "Latch", "FX5U")
    staged = ET.fromstring(stage)
    caller = staged.find(".//{*}pou[@name='MainPou']")
    assert f"FBCALL Latch ({instance})" in ladder_mld_contents(caller)
    requested = staged.find(".//{*}pou[@name='Latch']")
    assert ladder_mld_contents(requested) == BODY.instructions
    cold = deepcopy(original)
    cold.find(".//{*}pous")[1] = requested
    cold.find(".//{*}pous")[0] = caller
    assert stage_unused_ladder_fb(cold, payload, "Latch", "FX5U") is None
    with pytest.raises(ValueError, match="Program"):
        check_ladder_context(original, requested, cold)
    restored, = ET.fromstring(restore).findall(".//{*}pou")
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
    from gxworks3.adapter import _normalized_mld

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
