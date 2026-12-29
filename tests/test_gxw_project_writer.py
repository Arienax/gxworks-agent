# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


from tools.offline_inputs import private_path
import base64
from dataclasses import replace
import json
from pathlib import Path
import struct
import zipfile

import pytest

from src.gxw.container import CompoundFile, ENDOFCHAIN, FATSECT, FREESECT
from src.gxw.container_writer import validate_cfb_streams
from src.gxw.declarations import parse_declarations, edit_declarations, serialize_declarations
from src.gxw.experiment import compare_programs, run_regression
from src.gxw.models import GXWFormatError, NodeKind
from src.gxw.project_metadata import current_rows, logical_mapping, project_stream_mapping, mark_observed_source_compile_pending, md5_base64, synchronize_history
from src.gxw.project_writer import build_gxw_project, write_gxw_project
from src.gxw.structured_pou import parse_structured_pou
from src.gxw.structured_pou_writer import replace_node_symbol, serialize_structured_pou
from src.gxw.structured_writer import build_series_program, insert_parallel_contact, structured_from_ladder
from tests.test_gxw_container_writer import _directory_entry, _header
from tests.test_gxw_structured_writer import _simple_x1_y1_baseline_from_sample_51


@pytest.mark.private_materials
@pytest.mark.parametrize('changed', [False, True])
def test_st_workspace_export_uses_proven_offline_save_without_an_envelope(changed):
    from gxw.fb_authoring import _context
    from gxw.models import GXWFormatError
    from gxw.project_writer import prepare_st_project_write, write_prepared_project
    from gxw.text_pou import parse_st_pou
    from tests.test_gxw_object_model import st_program_semantic_witness
    _, raw, _ = st_program_semantic_witness(True)
    logical = 'OwnedProgram_C2.Program.pou'
    streams = _context(raw, require_fbd=False)[1]
    source = parse_st_pou(streams[logical])
    # This independently frozen Workspace-export envelope has no Project.gd2.
    assert not validate_cfb_streams(raw).get('Project.gd2')
    prepared = prepare_st_project_write(raw, logical, source, source.text + ('\r\nD0:=9;' if changed else ''))
    assert prepared.requires_native_save is False
    result = write_prepared_project(prepared)
    actual = _context(result.data, require_fbd=False)[1]
    assert parse_st_pou(actual[logical]).text == source.text + ('\r\nD0:=9;' if changed else '')
    assert result.report['validation']['native_save'] == 'not_run'
    assert result.report['validation']['compile_state'] == ('stale' if changed else 'unchanged')
    assert {name: data for name, data in actual.items() if name != logical} == {
        name: data for name, data in streams.items() if name != logical}
    if not changed:
        assert result.data == raw
    foreign = replace(prepared, outer={**prepared.outer, 'Project.gd2': b'opaque-native-envelope'})
    with pytest.raises(GXWFormatError, match='prepared outer context'):
        write_prepared_project(foreign)


@pytest.mark.private_materials
@pytest.mark.parametrize('damage', ['foreign_source', 'missing_source'])
def test_st_workspace_export_still_rejects_foreign_or_missing_current_source(damage):
    from gxw.fb_authoring import _context
    from gxw.models import GXWFormatError
    from gxw.project_writer import prepare_st_project_write
    from gxw.text_pou import parse_st_pou, serialize_st_pou
    from tests.test_gxw_object_model import st_program_semantic_witness
    _, raw, _ = st_program_semantic_witness(True)
    logical = 'OwnedProgram_C2.Program.pou'
    source = parse_st_pou(_context(raw, require_fbd=False)[1][logical])
    if damage == 'foreign_source':
        source = parse_st_pou(serialize_st_pou(source, 'D0:=123;'))
    else:
        logical = 'Missing.Program.pou'
    with pytest.raises(GXWFormatError):
        prepare_st_project_write(raw, logical, source, ';')


def cfb_fixture(streams):
    """Synthetic CFB container; real extracted POU records remain unchanged."""
    sectors = [bytearray(512)]
    fat = [FREESECT] * 128
    fat[0] = ENDOFCHAIN

    def allocate(data):
        if not data:
            return ENDOFCHAIN
        start = len(sectors)
        for pos in range(0, len(data), 512):
            sid = len(sectors)
            sectors.append(bytearray(data[pos:pos + 512].ljust(512, b"\0")))
            fat[sid] = sid + 1 if pos + 512 < len(data) else ENDOFCHAIN
        return start

    mini, minifat, entries = bytearray(), [FREESECT] * 128, []
    for name, payload in streams.items():
        if len(payload) < 4096:
            start = len(mini) // 64 if payload else ENDOFCHAIN
            count = (len(payload) + 63) // 64
            for sid in range(start, start + count):
                minifat[sid] = sid + 1 if sid + 1 < start + count else ENDOFCHAIN
            mini.extend(payload.ljust(count * 64, b"\0"))
        else:
            start = allocate(payload)
        entries.append((name, start, len(payload)))
    root_start = allocate(mini)
    minifat_start = allocate(struct.pack("<128I", *minifat)) if mini else ENDOFCHAIN
    directory = bytearray(_directory_entry(
        "Root Entry", 5, child=1 if entries else FREESECT, start_sector=root_start, stream_size=len(mini)))
    for index, (name, start, size) in enumerate(entries, 1):
        directory.extend(_directory_entry(
            name, 2, right=index + 1 if index < len(entries) else FREESECT,
            start_sector=start, stream_size=size))
    sectors[0][:] = directory[:512].ljust(512, b"\0")
    if len(directory) > 512:
        fat[0] = allocate(directory[512:])
    fat_sector = len(sectors)
    fat[fat_sector] = FATSECT
    sectors.append(bytearray(struct.pack("<128I", *fat)))
    # Enough length for this CFB to be used as a regular outer _hdb stream.
    while len(sectors) < 7:
        sectors.append(bytearray(512))
    return _header(first_directory_sector=0, fat_sector=fat_sector,
                   first_minifat_sector=minifat_start, num_minifat_sectors=int(bool(mini))) + b"".join(sectors)


def history_xml(logical, stream, payload, *, size=None, digest=None, prefix="", storage=None):
    return (f'<DSHISTORY {prefix}><D_History><iID>{stream if storage is None else storage}</iID><iProjectdataID>{stream}</iProjectdataID>'
            f'<szProjectdataName>{logical}</szProjectdataName><iFileSize> {len(payload) if size is None else size} </iFileSize>'
            f'<szMD5val>{md5_base64(payload) if digest is None else digest}</szMD5val>'
            '<Unknown attribute="保留&gt;值">untouched</Unknown></D_History></DSHISTORY>').encode()


EMPTY_BLOCK_PASSWORD = struct.pack("<III", 0xFFFFFFFF, 1, 0)
ALLOW_ALL_PERMISSIONS = (
    b"<DSPROJECTDATAPROTECTION><L_ProjectdataProtection>"
    b"<bDataView>true</bDataView><bDataEdit>true</bDataEdit><bDataSave>true</bDataSave>"
    b"<bListViewPermission>true</bListViewPermission><bReadPermission>true</bReadPermission>"
    b"<bWritePermission>true</bWritePermission>"
    b"</L_ProjectdataProtection></DSPROJECTDATAPROTECTION>"
)


def ordinary_project_streams(nested, *, history, mapping=None):
    streams = {
        "_hdb": cfb_fixture({**nested, "BlockPassword.bpw": EMPTY_BLOCK_PASSWORD}),
        "history.xml": history,
        "projectlist.xml": b"<DSPROJECT><D_Project><bUserManage>false</bUserManage></D_Project></DSPROJECT>",
        "dataprotection.xml": ALLOW_ALL_PERMISSIONS,
    }
    if mapping is not None:
        streams["projectdatalist.xml"] = mapping.replace(
            b"</DSPROJECTDATA>",
            b"<D_Projectdata><iID>BlockPassword.bpw</iID><szName>BlockPassword.bpw</szName>"
            b"</D_Projectdata></DSPROJECTDATA>",
            1,
        )
    return streams


def project_fixture():
    program, _ = _simple_x1_y1_baseline_from_sample_51()
    nested = {"83": program.raw, "opaque": b"KEEP THIS UNKNOWN PAYLOAD"}
    mapping = b'<DSPROJECTDATA><D_Projectdata><iID>83</iID><szName>1.Program.pou</szName><bScrapFlag>false</bScrapFlag></D_Projectdata></DSPROJECTDATA>'
    history = history_xml("1.Program.pou", "83", program.raw)
    return cfb_fixture(ordinary_project_streams(nested, mapping=mapping, history=history)), program


@pytest.mark.private_materials
@pytest.mark.parametrize("change", [{}, {"initial_value": "124"}, {"comment": "Q" * 3000}])
def test_native_partial_nested_container_declaration_edits_preserve_other_payloads(change):
    archive = private_path('research/' + 'evidence/gxw-partial-sector-20260927.zip')
    with zipfile.ZipFile(archive) as z:
        source = z.read("native/native-saved.gxw")
    outer = validate_cfb_streams(source)
    nested = validate_cfb_streams(outer["_hdb"])
    logical = "Global1.gh"
    physical = logical_mapping(outer["projectdatalist.xml"])[logical]
    doc = parse_declarations(nested[physical], logical_name=logical)
    edited = edit_declarations(doc, upserts=[dict(name="InputValue", **change)]) if change else doc
    result = build_gxw_project(source, declarations={logical: edited})
    after = validate_cfb_streams(result.data)
    expected = serialize_declarations(edited)
    if change:
        expected = mark_observed_source_compile_pending(expected, logical_name=logical)
    assert validate_cfb_streams(after["_hdb"]) == dict(nested, **{physical: expected})
    assert {k: v for k, v in after.items() if k not in ("_hdb", "history.xml")} == {
        k: v for k, v in outer.items() if k not in ("_hdb", "history.xml")}
    if change:
        assert any(a["mode"].startswith("pad_final_sector+") for a in result.report["allocations"])
        assert len(after["_hdb"]) % 512 == 0
    else:
        assert result.data == source
        assert result.report["allocations"] == []


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16le", "utf-16be"])
def test_history_exact_size_digest_and_unknown_lexical_bytes(encoding):
    old, new = b"old", b"a different length"
    text = history_xml("p.Program.pou", "83", old).decode()
    raw = text.encode(encoding)
    if encoding == "utf-16le":
        raw = b"\xff\xfe" + raw
    elif encoding == "utf-16be":
        raw = b"\xfe\xff" + raw
    result, changes, preserved = synchronize_history(raw, {"p.Program.pou": ("83", old, new)})
    expected = raw.replace(b" 3 ".decode().encode(encoding), f" {len(new)} ".encode(encoding))
    expected = expected.replace(md5_base64(old).encode(encoding), md5_base64(new).encode(encoding))
    assert result == expected and preserved == []
    assert {c["field"] for c in changes} == {"iFileSize", "szMD5val"}


def test_unknown_digest_preserved_size_repaired_and_diffgram_before_untouched():
    old, new = b"old", b"new payload"
    current = history_xml("p.Program.pou", "83", old, size=1, digest="unknown")
    raw = b'<diffgr:diffgram xmlns:diffgr="urn:test">' + current + b'<diffgr:before>' + current + b'</diffgr:before></diffgr:diffgram>'
    result, changes, preserved = synchronize_history(raw, {"p.Program.pou": ("83", old, new)})
    assert result.count(b" 1 ") == 1 and result.count(b"unknown") == 2
    assert len(changes) == 1 and preserved[0]["status"] == "unknown"


@pytest.mark.parametrize("damage", ["duplicate", "missing", "name", "id", "dtd"])
def test_history_invalid_mapping_fails_closed(damage):
    raw = history_xml("p.Program.pou", "83", b"old")
    if damage == "duplicate":
        row = raw[raw.index(b"<D_History>"):raw.index(b"</D_History>") + len(b"</D_History>")]
        raw = raw.replace(b"</DSHISTORY>", row + b"</DSHISTORY>")
    elif damage == "missing":
        raw = raw.replace(b"iFileSize", b"unknownSize")
    elif damage == "name":
        raw = raw.replace(b"p.Program.pou", b"other.Program.pou")
    elif damage == "id":
        raw = raw.replace(b">83<", b">82<")
    else:
        raw = b'<!DOCTYPE DSHISTORY [<!ENTITY x "bad">]>' + raw
    with pytest.raises(GXWFormatError):
        synchronize_history(raw, {"p.Program.pou": ("83", b"old", b"new")})


@pytest.mark.private_materials
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16le", "utf-16be"])
def test_edit_native_renamed_program_preserves_history_alias_and_other_streams(encoding):
    # Native SetObjectName + SaveProject changes the live POU name while its
    # Program history can retain the previous name after editing and reopening.
    _, original = project_fixture()
    logical = "计时模块_延迟控制.Program.pou"
    model = replace(original, logical_name=logical)
    mapping = (f'<DSPROJECTDATA><D_Projectdata><iID>83</iID><szName>{logical}</szName>'
               '<bScrapFlag>false</bScrapFlag></D_Projectdata></DSPROJECTDATA>').encode()
    history = history_xml("1.Program.pou", "83", model.raw).decode().encode(encoding)
    if encoding == "utf-16le":
        history = b"\xff\xfe" + history
    elif encoding == "utf-16be":
        history = b"\xfe\xff" + history
    nested = {"83": model.raw, "opaque": b"KEEP THIS UNKNOWN PAYLOAD"}
    streams = ordinary_project_streams(nested, mapping=mapping, history=history)
    source = cfb_fixture(streams)
    assert build_gxw_project(source, model).data == source
    edited = replace_node_symbol(model, "X1", "X123")
    result = build_gxw_project(source, edited)
    outer = validate_cfb_streams(result.data)
    body = serialize_structured_pou(edited)
    assert validate_cfb_streams(outer["_hdb"]) == {
        **nested, "83": body, "BlockPassword.bpw": EMPTY_BLOCK_PASSWORD,
    }
    assert outer["projectdatalist.xml"] == streams["projectdatalist.xml"]
    expected_history = history.replace(f" {len(model.raw)} ".encode(encoding), f" {len(body)} ".encode(encoding))
    expected_history = expected_history.replace(md5_base64(model.raw).encode(encoding), md5_base64(body).encode(encoding))
    assert outer["history.xml"] == expected_history
    assert result.report["preserved_metadata"][0]["value"] == "1.Program.pou"
    reread = parse_structured_pou(body, logical_name=logical)
    assert [n.symbol for n in reread.nodes] == ["X123", "Y1"]
    assert build_gxw_project(result.data, replace_node_symbol(reread, "X123", "X2")).data != result.data


@pytest.mark.parametrize("mapping,history_name", [
    (None, "old.Program.pou"),
    ({"new.Program.pou": "84"}, "old.Program.pou"),
    ({"new.Program.pou": "83", "other.Program.pou": "83"}, "old.Program.pou"),
    ({"new.Program.pou": "83", "old.Program.pou": "84"}, "old.Program.pou"),
    ({"new.Program.pou": "83"}, "old.Labels.lh"),
])
def test_history_alias_requires_unique_current_directory_identity(mapping, history_name):
    raw = history_xml(history_name, "83", b"old")
    with pytest.raises(GXWFormatError, match="history name/ID mismatch"):
        synchronize_history(raw, {"new.Program.pou": ("83", b"old", b"new")}, current_mapping=mapping)


@pytest.mark.private_materials
def test_project_noop_is_byte_identical():
    raw, model = project_fixture()
    result = build_gxw_project(raw, model)
    assert result.data == raw
    assert result.report["metadata_changes"] == []


@pytest.mark.private_materials
def test_project_growth_preserves_other_streams_and_reports_real_offsets():
    raw, model = project_fixture()
    edited = build_series_program(model, ["X0", "X100"], "Y0")
    result = build_gxw_project(raw, edited)
    outer = CompoundFile(result.data)
    nested = CompoundFile(outer.read_stream("_hdb"))
    actual = nested.read_stream("83")
    assert nested.read_stream("opaque") == b"KEEP THIS UNKNOWN PAYLOAD"
    assert outer.read_stream("projectdatalist.xml") == CompoundFile(raw).read_stream("projectdatalist.xml")
    parsed = parse_structured_pou(actual)
    assert [n.symbol for n in parsed.nodes] == ["X0", "X100", "Y0"]
    rows, _ = current_rows(outer.read_stream("history.xml"), "DSHISTORY", "D_History")
    assert rows[0].fields()["iFileSize"].text.strip() == str(len(actual))
    assert rows[0].fields()["szMD5val"].text == md5_base64(actual)
    changes = result.report["objects"][0]["binary_changes"]
    replayed = model.raw
    for change in reversed(changes):
        start = change["old_offset"]
        assert replayed[start:start + change["old_length"]].hex() == change["before_hex"]
        replayed = replayed[:start] + bytes.fromhex(change["after_hex"]) + replayed[start + change["old_length"]:]
    assert replayed == actual


@pytest.mark.private_materials
def test_stale_model_and_invalid_output_do_not_write(tmp_path):
    raw, model = project_fixture()
    source, output = tmp_path / "base.gxw", tmp_path / "new.gxw"
    source.write_bytes(raw)
    foreign = replace(model, raw=serialize_structured_pou(replace_node_symbol(model, "X1", "X2")))
    with pytest.raises(GXWFormatError, match="stale"):
        write_gxw_project(source, output, foreign)
    assert not output.exists() and source.read_bytes() == raw
    with pytest.raises(GXWFormatError, match="new file"):
        write_gxw_project(source, source, model)
    output.write_bytes(b"existing")
    with pytest.raises(GXWFormatError):
        write_gxw_project(source, output, model)
    assert output.read_bytes() == b"existing"


@pytest.mark.private_materials
def test_repeated_series_symbols_and_parallel_nets():
    _, model = project_fixture()
    series = parse_structured_pou(serialize_structured_pou(build_series_program(model, ["X0", "X0", "X2"], "Y0")))
    assert [n.symbol for n in series.nodes] == ["X0", "X0", "X2", "Y0"]
    parallel = parse_structured_pou(serialize_structured_pou(insert_parallel_contact(model, "X2")))
    from src.gxw.semantic import build_semantic_model
    semantic = build_semantic_model(parallel)
    a, b = semantic.contacts
    assert a.execution_in.net_index == b.execution_in.net_index
    assert a.execution_out.net_index == b.execution_out.net_index == semantic.coils[0].execution_in.net_index
    assert a.execution_in.net_index != a.execution_out.net_index


@pytest.mark.private_materials
def test_roundtrip_detects_lost_wire_and_ignores_offset_noise():
    _, model = project_fixture()
    series = parse_structured_pou(serialize_structured_pou(build_series_program(model, ["X0", "X1"], "Y0")))
    shifted = replace(series, nodes=tuple(replace(n, offset=n.offset + 1000) for n in series.nodes),
                       wires=tuple(replace(w, offset=w.offset + 1000) for w in series.wires))
    assert all(compare_programs(series, shifted)["checks"].values())
    broken = replace(series, wires=series.wires[:-1])
    checks = compare_programs(series, broken)["checks"]
    assert checks["devices"] and not checks["topology"] and not checks["wires"] and not checks["semantic_graph"]


@pytest.mark.private_materials
def test_existing_ladder_json_and_ir_generate_same_object_model():
    _, template = project_fixture()
    model = json.loads(private_path('research/models/series.json').read_text())
    from plc.ir import build_plc_ir
    plain = structured_from_ladder(template, model)
    ir = structured_from_ladder(template, build_plc_ir(model))
    assert serialize_structured_pou(plain) == serialize_structured_pou(ir)
    assert [n.symbol for n in plain.nodes] == ["X0", "X1", "Y0"]


@pytest.mark.private_materials
def test_regression_suite_a_to_f_and_original_hash(tmp_path):
    raw, _ = project_fixture()
    baseline = tmp_path / "base.gxw"
    baseline.write_bytes(raw)
    report = run_regression(baseline, tmp_path / "projects", tmp_path / "results")
    assert list(report["variants"]) == list("ABCDEF")
    assert (tmp_path / "projects/A.gxw").read_bytes() == raw
    for key in "ABCDEF":
        assert (tmp_path / f"results/{key}.json").is_file()
    for key, delta in [("B", 0), ("C", 1), ("D", 1), ("E", 2), ("F", 3)]:
        p = report["variants"][key]["comparison"]["programs"]["1.Program.pou"]
        assert p["counts_after"]["records"] - p["counts_before"]["records"] == delta
    assert baseline.read_bytes() == raw


@pytest.mark.private_materials
@pytest.mark.parametrize("count", [1, 3, 7, 13])
def test_sizes_follow_serialized_program_not_experiment_constants(count):
    raw, model = project_fixture()
    result = build_gxw_project(raw, build_series_program(model, [f"M{i}" for i in range(count)], "Y0"))
    cfb = CompoundFile(result.data)
    pou = CompoundFile(cfb.read_stream("_hdb")).read_stream("83")
    rows, _ = current_rows(cfb.read_stream("history.xml"), "DSHISTORY", "D_History")
    assert int(rows[0].fields()["iFileSize"].text) == len(pou)
    parsed = parse_structured_pou(pou)
    assert len(parsed.nodes) == count + 1 and len(parsed.wires) == count + 2


@pytest.mark.private_materials
def test_series_insertion_rejects_hidden_tap_on_wire_interior():
    from src.gxw.structured_pou_writer import insert_series_contact_after
    from src.gxw.models import Point
    _, model = project_fixture()
    contact = next(n for n in model.nodes if n.kind == NodeKind.CONTACT)
    output = contact.port_point(1)
    wire = next(w for w in model.wires if w.start == output or w.end == output)
    x = (wire.start.x + wire.end.x) // 2
    tap = replace(wire, offset=max(r.offset for r in model.iter_records()) + 1,
                  start=Point(x, output.y), end=Point(x, output.y + 2))
    with pytest.raises(GXWFormatError, match="untapped"):
        insert_series_contact_after(replace(model, wires=(*model.wires, tap)), contact.symbol, "X2")


def test_cfb_preflight_rejects_aliased_ministreams():
    raw = cfb_fixture({"one": b"A" * 64, "two": b"B" * 64})
    damaged = bytearray(raw)
    # Both stream slots now claim the first mini-sector.
    struct.pack_into("<I", damaged, 512 + 2 * 128 + 116, 0)
    with pytest.raises(GXWFormatError, match="overlapping"):
        validate_cfb_streams(bytes(damaged))


@pytest.mark.private_materials
def test_multiple_programs_use_distinct_mapping_and_history_ids():
    _, model = project_fixture()
    nested = {"83": model.raw, "917": model.raw, "opaque": b"preserve"}
    mapping = b'<DSPROJECTDATA>' + b''.join(
        f'<D_Projectdata><iID>{sid}</iID><szName>{name}.Program.pou</szName></D_Projectdata>'.encode()
        for sid, name in [("83", "a"), ("917", "b")]) + b'</DSPROJECTDATA>'
    h = b'<DSHISTORY>' + b''.join(history_xml(f'{name}.Program.pou', sid, model.raw)
        .split(b'>', 1)[1].rsplit(b'</DSHISTORY>', 1)[0]
        for sid, name in [("83", "a"), ("917", "b")]) + b'</DSHISTORY>'
    raw = cfb_fixture(ordinary_project_streams(nested, mapping=mapping, history=h))
    a = replace(build_series_program(model, ["X0", "X1"], "Y0"), logical_name="a.Program.pou")
    b = replace(replace_node_symbol(model, "X1", "M100"), logical_name="b.Program.pou")
    result = build_gxw_project(raw, {a.logical_name: a, b.logical_name: b})
    container = CompoundFile(result.data)
    payloads = validate_cfb_streams(container.read_stream("_hdb"))
    assert payloads["opaque"] == b"preserve"
    rows, _ = current_rows(container.read_stream("history.xml"), "DSHISTORY", "D_History")
    for row in rows:
        fields = row.fields()
        assert int(fields["iFileSize"].text) == len(payloads[fields["iProjectdataID"].text])


@pytest.mark.private_materials
@pytest.mark.parametrize('storage', ['47', '917'])
def test_compacted_project_uses_current_history_storage_id_without_rebinding_directory(storage):
    # Original Calculator uses project ID 53 and storage ID 47. The physical
    # ID comes from history, independently of payload content or folder order.
    _, model = project_fixture()
    name = 'Calculator.Program.pou'
    metadata = (f'<DSPROJECTDATA><D_Projectdata><iID>53</iID><szName>{name}</szName>'
                '</D_Projectdata></DSPROJECTDATA>').encode()
    history = history_xml(name, '53', model.raw, storage=storage)
    streams = ordinary_project_streams({storage: model.raw, 'opaque': b'KEEP'}, mapping=metadata, history=history)
    raw = cfb_fixture(streams)
    assert logical_mapping(metadata) == {name: '53'}
    assert project_stream_mapping(CompoundFile(raw)) == {name: storage, 'BlockPassword.bpw': 'BlockPassword.bpw'}
    edited = replace(replace_node_symbol(model, 'X1', 'X123'), logical_name=name)
    result = build_gxw_project(raw, edited)
    outer = validate_cfb_streams(result.data)
    payloads = validate_cfb_streams(outer['_hdb'])
    assert payloads == {storage: serialize_structured_pou(edited), 'opaque': b'KEEP',
                        'BlockPassword.bpw': EMPTY_BLOCK_PASSWORD}
    assert outer['projectdatalist.xml'] == streams['projectdatalist.xml']
    row = current_rows(outer['history.xml'], 'DSHISTORY', 'D_History')[0][0].fields()
    assert row['iID'].text == storage and row['iProjectdataID'].text == '53'
    assert int(row['iFileSize'].text) == len(payloads[storage])
    assert build_gxw_project(result.data, parse_structured_pou(payloads[storage], logical_name=name)).data == result.data


@pytest.mark.parametrize('suffix', ['.pou', '.lh', '.lnb', '.lnl'])
def test_renamed_source_and_library_history_keep_old_names_only_with_unique_storage_binding(suffix):
    current, historical = 'Current' + suffix, 'Previous' + suffix
    raw = history_xml(historical, '53', b'old', storage='47')
    updated, changes, preserved = synchronize_history(raw, {current: ('47', b'old', b'longer')},
                                                     current_mapping={current: '47'})
    assert historical.encode() in updated and current.encode() not in updated
    assert preserved[0]['status'] == 'native-source-name-alias'
    assert any(change['field'] == 'iFileSize' for change in changes)
    with pytest.raises(GXWFormatError, match='history name/ID mismatch'):
        synchronize_history(raw, {current: ('47', b'old', b'longer')},
                            current_mapping={current: '47', historical: '48'})


@pytest.mark.private_materials
@pytest.mark.parametrize("tool", ["gxw_patch_symbol.py", "gxw_patch_symbol_same_size.py", "gxw_insert_series_contact.py"])
def test_legacy_commands_sync_history_and_never_overwrite(tmp_path, tool):
    import subprocess
    import sys
    raw, _ = project_fixture()
    source, output = tmp_path / "base.gxw", tmp_path / "out.gxw"
    source.write_bytes(raw)
    args = [sys.executable, str(Path("tools") / tool), str(source), "X1", "X2", "-o", str(output)]
    subprocess.run(args, check=True, capture_output=True)
    report = json.loads(output.with_suffix(".write.json").read_text(encoding="utf-8"))
    assert any(c["field"] == "szMD5val" for c in report["metadata_changes"])
    assert source.read_bytes() == raw
    saved = output.read_bytes()
    assert subprocess.run(args, capture_output=True).returncode != 0
    assert output.read_bytes() == saved


@pytest.mark.private_materials
@pytest.mark.parametrize("case_index", range(3))
@pytest.mark.parametrize("localized", [False, True])
def test_compile_pending_matches_native_setter_payloads(case_index, localized):
    import hashlib

    fixture = json.loads((private_path('tests/fixtures/gxw_compile_pending.json')).read_text(encoding="utf-8"))
    case = fixture["cases"][case_index]
    original = base64.b64decode(case["original_base64"])
    native = base64.b64decode(case["native_marked_base64"])
    assert hashlib.sha256(original).hexdigest() == case["original_sha256"]
    assert hashlib.sha256(native).hexdigest() == case["native_marked_sha256"]
    assert case["native_reopen_status"] == 1
    logical = case['logical_name']
    if localized:
        logical = logical.replace('.Program.pou', '.程序.pou').replace('.Labels.lh', '.标签.lh')
    actual = mark_observed_source_compile_pending(original, logical_name=logical)
    assert actual == native
    assert mark_observed_source_compile_pending(actual, logical_name=logical) == native


@pytest.mark.private_materials
@pytest.mark.parametrize('case_index', range(4))
def test_zero_prefix_ordinary_and_library_pending_matches_native_save_and_cold_get(case_index):
    from src.gxw.source_header import source_payload_offset
    fixture = json.loads(private_path('tests/fixtures/gxw_source_compile_status_native.json').read_text(encoding='utf-8'))
    case = fixture['cases'][case_index]
    original, native = (base64.b64decode(case[field]) for field in ('before_base64', 'after_base64'))
    assert fixture['provenance']['cpu'] == 'Q13UDV'
    assert fixture['provenance']['native_version'] == '1.635.0.1'
    assert fixture['save_runner']['returncode'] == fixture['cold_runner']['returncode'] == 0
    assert case['native_before_status'] == 0 and case['native_after_status'] == case['native_cold_status'] == 1
    offset = source_payload_offset(original)
    changed = mark_observed_source_compile_pending(original, logical_name=case['logical_name'])
    assert changed[:offset] == native[:offset]
    assert changed[offset:] == original[offset:]
    if not case['body_changed']:
        assert changed == native
    assert mark_observed_source_compile_pending(native, logical_name=case['logical_name']) == native
    assert [index for index in range(offset) if original[index] != changed[index]] == case['header_changes'] == [50]


@pytest.mark.private_materials
@pytest.mark.parametrize('case_index', [2, 3])
def test_library_source_and_labels_transaction_marks_the_native_pending_word(case_index):
    from gxw.offline_project import read_offline_project
    from gxw.project_writer import write_project_replacements
    from gxw.source_header import source_payload_offset
    fixture = json.loads(private_path('tests/fixtures/gxw_source_compile_status_native.json').read_text(encoding='utf-8'))
    case = fixture['cases'][case_index]
    raw = Path(fixture['provenance']['source']).read_bytes()
    project = read_offline_project(raw)
    name = case['logical_name']
    original, native = (base64.b64decode(case[field]) for field in ('before_base64', 'after_base64'))
    assert project.streams[name] == original
    # Submit the independently native-edited payload with its old pending word;
    # the shared transaction, not the language planner, owns status invalidation.
    submitted = bytearray(native)
    offset = source_payload_offset(original) - 4
    submitted[offset:offset + 4] = original[offset:offset + 4]
    if submitted == original:
        # The labels witness changes only the pending word. Make a valid local
        # comment change so this is a real table edit, not a status-only write.
        document = parse_declarations(original, logical_name=name)
        from gxw.declarations import serialize_declarations
        rows = [replace(row, comment=row.comment + ' offline') if index == 0 else row
                for index, row in enumerate(document.rows)]
        submitted = bytearray(serialize_declarations(replace(document, rows=tuple(rows))))
    result = write_project_replacements(raw, {name: (project.mapping[name], original, bytes(submitted))})
    saved = read_offline_project(result.data)
    expected = mark_observed_source_compile_pending(submitted, logical_name=name)
    assert saved.streams[name] == expected
    assert struct.unpack_from('<I', saved.streams[name], offset)[0] == case['native_after_status']
    assert all(value == saved.streams[logical] for logical, value in project.streams.items() if logical != name)


@pytest.mark.private_materials
@pytest.mark.parametrize("variant", ["unknown-header", "unknown-marker", "resource", "truncated"])
def test_compile_pending_does_not_reinterpret_other_payloads(variant):
    fixture = json.loads((private_path('tests/fixtures/gxw_compile_pending.json')).read_text(encoding="utf-8"))
    case = fixture["cases"][0]
    raw = bytearray(base64.b64decode(case["original_base64"]))
    logical = case["logical_name"]
    if variant == "unknown-header":
        raw[0] ^= 1
    elif variant == "unknown-marker":
        struct.pack_into("<I", raw, 50, 2)
    elif variant == "resource":
        logical = "MAIN.res"
    else:
        raw = raw[:53]
    before = bytes(raw)
    with pytest.raises(GXWFormatError):
        mark_observed_source_compile_pending(raw, logical_name=logical)
    assert raw == before


@pytest.mark.private_materials
@pytest.mark.parametrize('logical', ['POU_01.Program.pou', 'POU_01.Labels.lh'])
def test_nonempty_description_pending_matches_independent_native_setter(logical):
    from gxw.integrity import read_project_hdb
    root = private_path('research/experiments/offline-sfc-20261021/described-source-pending-v2')
    before = validate_cfb_streams((root / 'described-input.gxw').read_bytes())
    after = validate_cfb_streams((root / 'native-set-status-save/candidate.gxw').read_bytes())
    mapping = logical_mapping(before['projectdatalist.xml'])
    original = read_project_hdb(before).payloads[mapping[logical]]
    native = read_project_hdb(after).payloads[logical_mapping(after['projectdatalist.xml'])[logical]]
    assert mark_observed_source_compile_pending(original, logical_name=logical) == native
    assert original != native


@pytest.mark.private_materials
def test_described_fbd_source_roundtrips_and_grows_with_native_body_unchanged(tmp_path):
    from gxw.integrity import read_project_hdb
    from src.gxw.structured_pou_writer import serialize_structured_pou
    from gxw.source_header import source_payload_offset
    root = private_path('research/experiments/offline-sfc-20261021/described-source-pending-v2')
    raw = (root / 'described-input.gxw').read_bytes()
    outer = validate_cfb_streams(raw)
    logical = 'POU_01.Program.pou'
    source = read_project_hdb(outer).payloads[logical_mapping(outer['projectdatalist.xml'])[logical]]
    program = parse_structured_pou(source, logical_name=logical)
    assert serialize_structured_pou(program) == source
    payload = source_payload_offset(source)
    native_original = validate_cfb_streams((root / 'original.gxw').read_bytes())
    old = read_project_hdb(native_original).payloads[logical_mapping(native_original['projectdatalist.xml'])[logical]]
    assert source[payload:] == old[source_payload_offset(old):]
    target = program.nodes[0]
    edited = replace_node_symbol(program, target.symbol, target.symbol + '_serialized_variable_width', node_offset=target.offset)
    saved = build_gxw_project(raw, edited)
    resulting = read_project_hdb(validate_cfb_streams(saved.data)).payloads[logical_mapping(outer['projectdatalist.xml'])[logical]]
    assert resulting[:payload - 4] == source[:payload - 4]
    assert len(resulting) > len(source)
    rebuilt = parse_structured_pou(resulting, logical_name=logical)
    assert rebuilt.nodes[0].symbol == target.symbol + '_serialized_variable_width'

@pytest.mark.parametrize('cpu', ['FX3U/FX3UC'])
def test_container_builder_reproduces_a_readable_native_project_envelope(cpu):
    from src.gxw.container_builder import build_compound_file
    from src.gxw.offline_project import read_offline_project
    from src.gxw.project_metadata import project_gui_configuration
    from src.gxw.project_templates import blank_ladder_baseline

    raw = blank_ladder_baseline(cpu)
    outer = CompoundFile(raw)
    streams = {entry.name: outer.read_stream(entry.name) for entry in outer.iter_streams()}
    nested = CompoundFile(streams['_hdb'])
    streams['_hdb'] = build_compound_file(
        {entry.name: nested.read_stream(entry.name) for entry in nested.iter_streams()})
    rebuilt = build_compound_file(streams)

    original, copy = read_offline_project(raw), read_offline_project(rebuilt)
    assert copy.context == original.context
    assert copy.sources() == original.sources()
    assert project_gui_configuration(rebuilt) == project_gui_configuration(raw)
    assert sorted(streams) == sorted(entry.name for entry in CompoundFile(rebuilt).iter_streams())
    # Rebuilding every sector reproduces the captured envelope extent exactly.
    assert len(rebuilt) == len(raw)
