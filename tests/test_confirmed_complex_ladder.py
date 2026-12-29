# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).
"""Offline generation and saved source checks for multi-operand ladder programs."""

import base64
import copy
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from application.compact_protocol import expand_compact_ladder
from application.workbench import WorkbenchService
from gxw.models import GXWFormatError
from gxw.offline_project import edit_ladder_project, read_offline_project, read_ordered_program
from gxw.project_templates import blank_ladder_baseline
from model_runtime.provider import TextDelta
from plc.validation import PLCJsonValidationError, validate_ladder_full
from test_web_api import ORIGIN, _app, _complete, offline, offline_runtime_profile
from tests.test_context_compiler import wire_context


# One representative per (source grammar, CPU storage mode). A menu entry
# such as Q02/Q02H is a single target in a saved GX Works2 project.
GXW_REPRESENTATIVES = {
    ("fx1s", None): "FX1S", ("fx3g", None): "FX3G/FX3GC", ("fx3u", None): "FX3U/FX3UC",
    ("q", "q61"): "Q00J", ("q", "q63"): "Q02PH", ("q", "q66"): "Q00UJ",
    ("q", "q02"): "Q06H", ("q", "q71"): "Q04UDV", ("q02", "q02"): "Q02/Q02H",
    ("q03udv", "q71"): "Q03UDV", ("l", "q66"): "L02/L02-P",
}


def test_gxw_representatives_cover_programmable_storage_groups():
    from gxw.token_profiles import source_token_profile
    from plc.storage.tables import cpu_storage_mode
    from plc.target_identity import CPU_GROUPS, PARAMETER_ONLY

    groups = {cpu: (source_token_profile(cpu), cpu_storage_mode(cpu))
              for _, models in CPU_GROUPS for cpu in models if cpu not in PARAMETER_ONLY}
    assert set(groups.values()) == set(GXW_REPRESENTATIVES)
    assert all(groups[cpu] == key for key, cpu in GXW_REPRESENTATIVES.items())


@pytest.mark.parametrize("cpu", GXW_REPRESENTATIVES.values())
def test_gxw_complex_source_round_trip_per_storage_group(cpu):
    from gxw.token_encoder import encode_instruction
    from gxw.token_listing import decode_token_program
    from gxw.token_pou import parse_token_fragment
    from gxw.token_profiles import source_token_profile

    profile = source_token_profile(cpu)

    def encode(line):
        op, *args = line.split()
        return encode_instruction(op, args, profile=profile, plc_model=cpu, text_encoding="cp936")

    lines = ["LD M0", "DMOV K100000 D20", "BMOV D20 D40 K4"]
    shift = "SFTL M10 M100 K16 K1"
    if profile == "q02":
        # The Q02 descriptor table has no SFTL entry. Never borrow Q03UDV bytes.
        with pytest.raises(GXWFormatError, match="no proven storage descriptor for SFTL"):
            encode(shift)
    else:
        lines.append(shift)
    if cpu.startswith(("Q", "L")):
        lines.extend([r"MOV U0\G100Z1 D10", r"MOV D10 U1\G200", "LD M1", r"OUT U9\G36320.1"])
    lines.append("END")
    raw = b"".join(map(encode, lines))
    listing = decode_token_program(parse_token_fragment(raw, 0, len(raw)), profile=profile, text_encoding="cp936")
    assert not listing.gaps
    assert [" ".join([row.mnemonic, *row.args]) for row in listing.instructions] == lines
    assert listing.reconstruct() == raw


def _with_binding_specs(monkeypatch, target, update):
    from application.compact_bindings import CompactBindings

    resolve = CompactBindings._form

    def form(self, opcode, count=None):
        result = resolve(self, opcode, count)
        if result is None or opcode != target:
            return result
        return replace(result, spec=update(self.plc_model, result.spec))

    monkeypatch.setattr(CompactBindings, "_form", form)


def _operand_fact(model, opcode, names, conditions=()):
    from plc.instruction_definition import InstructionFactGroup

    return InstructionFactGroup(
        id=model, dimension="parameters.typed_operands", status="source_verified",
        verification="source_checked", sources=({"source_id": "synthetic_member"},),
        scope={"models": [model], "forms": [opcode], "languages": ["ladder"]},
        value={"operands": [{"name": name} for name in names]}, conditions=conditions,
    )


@pytest.mark.parametrize("cpu", ["Q02/Q02H", "FX3U/FX3UC", "L02/L02-P"])
def test_combined_cpu_binds_matching_member_signatures_only(monkeypatch, cpu):
    from application.compact_bindings import CompactBindings, positional_form_issues

    # Real DMOV has a verified order. Remove it only on the binding copies,
    # leaving the catalogue and operand validation intact.
    first, second = cpu.split("/")
    signatures = {first: ["s", "d"], second: ["S", "D"]}

    def member_spec(model, spec):
        fields = tuple(key for key in spec.verified_fields if key != "operand_order")
        names = signatures.get(model)
        facts = (_operand_fact(model, "DMOV", names),) if names else ()
        return replace(spec, verified_fields=fields, native_operand_order=(), definition_facts=facts)

    _with_binding_specs(monkeypatch, "DMOV", member_spec)
    bindings = CompactBindings(cpu)
    form, = bindings.instruction_forms(["DMOV"])
    assert form["form_ref"] == f"{cpu}:DMOV:2"
    assert [item["name"] for item in form["parameters"]] == ["S", "D"]
    assert bindings.accepts_positional("DMOV", 2)
    assert not bindings.accepts_positional("DMOV", 3)
    value = bindings.call({"form_ref": form["form_ref"], "parameters": [
        {"name": "D", "value": "D20"}, {"name": "S", "value": "K100000"}]}, "output")
    assert value["operands"] == ["K100000", "D20"]
    ladder = {"rungs": [{"rung_id": 1, "branches": [{"outputs": [value]}]}]}
    literal = {"selected_approach": {"explicit_user_constraints": {"instruction_instances": [value]}}}
    for names in (["D", "S"], None):
        signatures[second] = names
        rejected = CompactBindings(cpu)
        assert not rejected.accepts_positional("DMOV", 2)
        assert not rejected.instruction_forms(["DMOV"])
        for spec in ({}, literal):
            issue, = positional_form_issues(ladder, spec, rejected)
            assert issue["reason"] == "instruction_form_unresolved"
    assert bindings.accepts_positional("SET", 1)
    assert not bindings.accepts_positional("SET", 2)


def test_unresolved_definition_cannot_fall_back_to_bounded_arity(monkeypatch):
    from application.compact_bindings import CompactBindings

    def unresolved(model, spec):
        return replace(spec, verified_fields=("arity",), native_operand_order=(),
                       definition_facts=(_operand_fact(model, "DMOV", ["S", "S"]),))

    _with_binding_specs(monkeypatch, "DMOV", unresolved)
    assert not CompactBindings("FX3U").accepts_positional("DMOV", 2)


def test_serial_binding_survives_projection_and_cannot_be_overridden_by_literal():
    from application.compact_bindings import CompactBindingError, CompactBindings, positional_form_issues
    from application.confirmed_generation_context import project_confirmed_specification
    from plc.native_scope import native_limit

    limit = native_limit("SFTL", "Q03UDV")
    assert (limit.manual, limit.pages, limit.serial) == ("SH080809ENG-X", (410,), 16112)
    instance = {"opcode": "SFTL", "operands": ["M20", "M300", "K32", "K2"]}
    ladder = {"rungs": [{"rung_id": 1, "branches": [{"outputs": [{"type": "APP_INSTR", **instance}]}]}]}
    spec = {"selected_approach": {"explicit_user_constraints": {"instruction_instances": [instance]}}}
    for hardware, status in [({}, "unverified"), ({"cpu_serial_first_five": "16111"}, "failed"),
                             ({"serial_first5": 16112}, "passed"),
                             ({"serial_first5": 16112, "cpu_serial_first_five": 16111}, "unverified")]:
        projected = project_confirmed_specification({"hardware_profile": hardware})
        bindings = CompactBindings("Q03UDV", projected)
        issues = positional_form_issues(ladder, spec, bindings)
        condition = bindings.applicability["SFTL"]
        assert condition["status"] == status
        assert condition["cpu_serial_first_five_minimum"] == 16112
        assert condition.get("cpu_serial_check_required", False) is (status == "unverified")
        form, = bindings.instruction_forms(["SFTL"])
        assert form["applicability"] == condition
        assert bool(issues) == (status == "failed")
        if issues:
            assert issues[0]["reason"] == "cpu_serial_below_minimum"
            with pytest.raises(CompactBindingError) as error:
                bindings.call({"form_ref": "Q03UDV:SFTL:4", "parameters": []}, "output")
            assert error.value.reason == "cpu_serial_below_minimum"


@pytest.mark.parametrize("cpu,minima,expected", [
    ("Q03UDV", [1234], 16112), ("Q03UDV", [17000], 17000), ("L02/L02-P", [16400, 17000], 17000),
])
def test_verified_order_keeps_stricter_definition_or_native_minimum(monkeypatch, cpu, minima, expected):
    from application.compact_bindings import CompactBindings

    def fact(model, minimum):
        uint = {"kind": "int", "bits": 32, "signed": False}
        guard = {"kind": "serial_number_minimum", "digits": 5, "minimum": f"{minimum:05d}",
                 "required_context": [{"digits": 5, "field": "cpu_serial_first_five", "type": "UINT32",
                                       "meaning": "first_five_CPU_serial_digits_as_decimal"}],
                 "predicate": {"op": "ge", "type": {"kind": "bool"}, "args": [
                     {"op": "state", "type": uint, "name": "cpu_serial_first_five"},
                     {"op": "constant", "type": uint, "value": minimum}]}}
        return _operand_fact(model, "SFTL", ["SRC", "DEST", "WIDTH", "SHIFT"], (guard,))

    facts = tuple(fact(model, minimum) for model, minimum in zip(cpu.split("/"), minima, strict=True))
    _with_binding_specs(monkeypatch, "SFTL", lambda model, spec: replace(spec, definition_facts=facts))
    for serial, status in [(expected - 1, "failed"), (expected, "passed")]:
        bindings = CompactBindings(cpu, {"hardware_profile": {"serial_first5": serial}})
        form, = bindings.instruction_forms(["SFTL"])
        assert [row["name"] for row in form["parameters"]] == ["S", "D", "N1", "N2"]
        assert form["applicability"] == {"cpu_serial_first_five_minimum": expected, "status": status}
        assert bindings.positional_binding("SFTL", 4) == (True, form["applicability"])
        assert bindings.accepts_positional("SFTL", 4) == (status == "passed")


def test_manual_mode_uses_unique_cpu_arity_without_requiring_literal_user_code(monkeypatch):
    from application.compact_bindings import CompactBindings
    bindings = CompactBindings("Q03UDV")
    monkeypatch.setattr("knowledge.mode.is_references_only", lambda: False)
    assert not bindings.matches_stored_arity("WSFL", 4)
    monkeypatch.setattr("knowledge.mode.is_references_only", lambda: True)
    assert not bindings.matches_stored_arity("WSFL", 2)
    assert not bindings.matches_stored_arity("MOVQ", 4)
    monkeypatch.setattr("plc.instructions.source_instruction_arities", lambda *_: frozenset({3, 4}))
    assert not bindings.matches_stored_arity("WSFL", 4)


@pytest.mark.parametrize("ordered", [True, False])
@pytest.mark.parametrize("prefix", ["", "K"])
def test_zone_order_repair_requires_unique_explicit_roles_and_preserves_dynamic_bounds(ordered, prefix):
    from application.field_repair import repair_zone_order
    clause = f"DZCP 比较值 D24，下限为 {prefix}-50000，上限为 {prefix}70000，结果 M16。"
    args = ["D24", "K-50000", "K70000", "M16"]
    expected = ["K-50000", "K70000", "D24", "M16"]
    if ordered:
        call = {"op": "DZCP", "args": args}
        rows = [{"instructions": [call]}]
    else:
        call = {"type": "APP_INSTR", "opcode": "DZCP", "operands": args}
        rows = [{"branches": [{"outputs": [call]}]}]
    for request in ("DZCP D24 K-50000 K70000 M16", clause * 2, clause.replace("70000", "65000"),
                    clause.replace("结果 M16", "结果 M8"), clause.replace("下限", "阈值")):
        assert not repair_zone_order(rows, "FX3U", request, ordered=ordered)
    assert not repair_zone_order(rows * 2, "FX3U", clause, ordered=ordered)
    change, = repair_zone_order(rows, "FX3U", clause, ordered=ordered)
    assert change["before"] == args and change["after"] == expected
    assert call["args" if ordered else "operands"] == expected
    assert not repair_zone_order(rows, "FX3U", clause, ordered=ordered)


def test_compiled_owner_dependencies_survive_without_family_catalogue():
    from plc.instruction_knowledge import compose_programming_facts
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY

    registry = copy.copy(DEFAULT_INSTRUCTION_REGISTRY)
    registry._family_knowledge = ()
    arity = {"id": "family:SFTL:example", "dimension": "parameters.arity",
             "scope": {"models": ["Q03UDV"], "forms": ["SFTL"], "languages": ["ladder"]},
             "conditions": [{"context": "project_mode", "equals": "native_ladder_instruction"}],
             "sources": [], "value": {"minimum": 4, "maximum": 4}}
    order = {**arity, "id": "owner:example", "dimension": "parameters.order",
             "value": {"order": ["S", "D", "N1", "N2"]}, "depends_on": [arity["id"]]}
    facts, _ = compose_programming_facts(registry, "SFTL", cpu="Q03UDV", existing=[arity, order])
    assert facts[:2] == [arity, order]
    registry._family_knowledge = ({"vendor": "mitsubishi", "base_opcode": "SFTL", "facts": []},)
    with pytest.raises(ValueError, match="retired family scope"):
        compose_programming_facts(registry, "SFTL", cpu="Q03UDV", existing=[arity, order])


@pytest.fixture
def generation(offline, tmp_path):
    class Provider:
        profile = offline_runtime_profile()

        def __init__(self):
            self.requests = []

        def stream(self, request):
            self.requests.append(request)
            assert len(self.requests) == 1, "unexpected repair request"
            yield TextDelta(json.dumps(self.answer(request)))

    provider = Provider()
    service = WorkbenchService(tmp_path / "workspace", tmp_path / "state",
                               model_factory=lambda: (provider, provider.profile))
    with TestClient(_app(service.store.base_dir, service.state_dir, service=service),
                    base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        yield client, service, provider


def _save(generation, pid, text, **fields):
    client, service, provider = generation
    _, result = _complete(client, service, client.post("/api/jobs", json={
        "kind": "generation", "project_id": pid, "request_id": "complex-ladder",
        "text": text, "response_language": "en", **fields}))
    assert result["status"] == "saved", result
    assert len(provider.requests) == 1
    return result["version_id"]


def _generate(generation, pid, text, **fields):
    vid = _save(generation, pid, text, **fields)
    raw = generation[1].projects.artifact(pid, vid, "gxw").read_bytes()
    return read_ordered_program(read_offline_project(raw))


def _lines(saved):
    return [" ".join([row["op"], *row["args"]]) for row in saved["source_records"]]


def _generate_fx3u(generation, rows, text):
    client, service, provider = generation
    project = client.post("/api/projects", json={"name": "complex", "plc_model": "FX3U"})
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    service.store.set_confirmed_spec(pid, {"summary": text, "io_table": [], "parameters": []})
    provider.answer = lambda request: {"r": rows}
    return _generate(generation, pid, text)


def test_fx3u_repaired_double_word_pulse_and_zone_keep_adjacent_devices(generation):
    saved = _generate_fx3u(generation, [
        {"i": ["NO X0"], "o": ["DMOV K100000 D0", "DDADDP D0 D2 D4"]},
        {"b": {"i": ["NO X1"], "o": ["DZCP K-100000 K100000 D4 M20"]}},
    ], "Pulse-add the two double words and compare the result against the signed limits.")
    assert _lines(saved) == ["LD X0", "DMOV K100000 D0", "DADDP D0 D2 D4", "LD X1",
                             "DZCP K-100000 K100000 D4 M20", "END"]
    first, second = saved["program_ir"]["networks"]
    assert {"D0", "D1", "D2", "D3"} <= set(first["reads"])
    assert {"D4", "D5"} <= set(first["writes"])
    assert {"D4", "D5"} <= set(second["reads"])
    assert set(second["writes"]) == {"M20", "M21", "M22"}


@pytest.mark.parametrize("rows,expected", [
    pytest.param([
        {"c": ["NO X0", "NC X1"], "b": [
            {"i": ["NO M0"], "o": ["BMOV D0 D20 K8"]},
            {"i": ["NC M1"], "o": ["SFTLP M10 M100 K16 K1"]},
            {"i": [], "o": ["FMOV K0 D40 K8"]}]},
    ], ["LD X0", "ANI X1", "MPS", "AND M0", "BMOV D0 D20 K8", "MRD", "ANI M1",
        "SFTLP M10 M100 K16 K1", "MPP", "FMOV K0 D40 K8"], id="shared-branches-and-shift"),
    pytest.param([
        {"b": [{"i": [{"or": [["NO X0", "NC X1"], ["NO X2", ">= D0 K5"]]}],
                "o": ["DMUL D4 D6 D8", "DDIV D8 D12 D16"]}]},
    ], ["LD X0", "ANI X1", "LD X2", "AND>= D0 K5", "ORB", "DMUL D4 D6 D8",
        "DDIV D8 D12 D16"], id="parallel-compare-multiply-divide"),
    pytest.param([
        {"b": [{"i": ["NO X0"], "o": ["DFROM K0 K10 D30 K2"]}]},
        {"b": [{"i": ["NO X1"], "o": ["DTO K1 K20 D30 K2"]}]},
    ], ["LD X0", "DFROM K0 K10 D30 K2", "LD X1", "DTO K1 K20 D30 K2"],
        id="double-word-buffer-transfers"),
])
def test_fx3u_complex_generation_saved_in_one_request(generation, rows, expected):
    saved = _generate_fx3u(generation, rows, "Generate the confirmed arithmetic and transfer networks.")
    assert _lines(saved) == [*expected, "END"]


def test_q00uj_parallel_compare_and_block_move_keep_source_without_template(generation, monkeypatch):
    from application import gxw_delivery
    from plc.ir import ir_to_ladder, lower_rung_instructions

    def unavailable(*args, **kwargs):
        raise gxw_delivery.DeliveryUnavailable("No offline template")

    monkeypatch.setattr(gxw_delivery, "create_blank", unavailable)
    client, service, provider = generation
    pid = client.post("/api/projects", json={"name": "source", "plc_model": "Q00UJ"}).json()["id"]
    text = "Compare two input paths, execute DMOV D10 D20, then BMOV D30 D40 K4 on X3."
    # The public references-only catalogue has no Q00UJ DMOV parameter order.
    # Bind the exact requested operands in the confirmed specification.
    service.store.set_confirmed_spec(pid, {
        "summary": text, "io_table": [], "parameters": [],
        "selected_approach": {"name": "Transfer", "explicit_user_constraints": {
            "instruction_instances": [{"opcode": "DMOV", "operands": ["D10", "D20"]}]}}})
    provider.answer = lambda request: {"r": [
        {"i": [{"or": [["NO X0", "NC X1"], ["NO X2", ">= D0 K5"]]}], "o": ["DMOV D10 D20"]},
        {"i": ["NO X3"], "o": ["BMOV D30 D40 K4"]}]}
    vid = _save(generation, pid, text)
    program = service.projects.program(pid, vid)
    assert program["plc"]["cpu"] == "Q00UJ"
    assert [" ".join([row["op"], *row["args"]]) for rung in ir_to_ladder(program)["rungs"]
            for row in lower_rung_instructions(rung)] == [
        "LD X0", "ANI X1", "LD X2", "AND>= D0 K5", "ORB", "DMOV D10 D20", "LD X3", "BMOV D30 D40 K4"]
    assert service.projects.artifact(pid, vid, "program_csv").stat().st_size


def _insert_q03udv_source(generation, lines):
    _, service, provider = generation
    raw = blank_ladder_baseline("Q03UDV")
    name = read_ordered_program(read_offline_project(raw))["selected"]["source_name"]
    imported = service.gxw_files.import_project(data_base64=base64.b64encode(raw).decode(), program=name)

    def answer(request):
        assert request.response_contract.name == "gxw_existing_edit"
        context = wire_context(request.messages)
        assert context["output_contract"]["tool"] == "patch_program"
        end, = [row for network in context["current_model"]["networks"]
                for row in network["raw_instructions"] if row["op"] == "END"]
        edit = {"operation": "insert_before", "record_index": end["record_index"],
                "instructions": [{"op": line.split()[0], "args": line.split()[1:]} for line in lines]}
        return {"summary": "Insert networks", "arguments": {"patch": {"instruction_edits": [edit]}}}

    provider.answer = answer
    saved = _generate(generation, imported["project_id"], "Insert networks before END in MAIN",
                      version_id=imported["version_id"], generation_action="edit")
    assert _lines(saved) == [*lines, "END"]
    return saved["program_ir"]


def test_q03udv_source_edit_preserves_shift_instead_of_substituting_bit_operations(generation):
    _insert_q03udv_source(generation, [
        "LD X0", "ANI X1", "LD X2", "AND>= D0 K5", "ORB", "DMOV D10 D20",
        "LD X3", "SFTL M10 M100 K16 K1"])


@pytest.mark.parametrize("indexed", [r"U0Z1\G100", r"U0\G100Z1"])
def test_q03udv_source_edit_round_trips_module_words_bits_and_index(generation, indexed):
    ir = _insert_q03udv_source(generation, [
        "LD M0", f"MOV {indexed} D10", r"DMOV U2\G120 D20", r"MOV D10 U1\G200", "LD M1", r"OUT U9\G36320.1"])
    first, second = ir["networks"]
    assert {"Z1", r"U0\G100", r"U2\G120"} <= set(first["reads"])
    assert {"D10", "D20", "D21", r"U1\G200"} <= set(first["writes"])
    assert second["writes"] == [r"U9\G36320.1"]
    assert any(row["code"] == "SOURCE_BUFFER_MEMORY_SEMANTICS_UNVERIFIED"
               and row["severity"] == "unverified" for row in ir["analysis"]["findings"])


def test_q03udv_invalid_buffer_digits_report_the_offending_instruction():
    raw = blank_ladder_baseline("Q03UDV")
    source = read_ordered_program(read_offline_project(raw))
    end, = [row for row in source["source_records"] if row["op"] == "END"]
    edit = {"operation": "insert_before", "record_index": end["record_index"],
            "expected": {"op": "END", "args": []},
            "instructions": [{"op": "LD", "args": ["M0"]},
                             {"op": "MOV", "args": [r"U0\G1F", "D10"]}]}
    with pytest.raises(GXWFormatError, match=r"instructions\[1\].*invalid Q device number"):
        edit_ladder_project(raw, source["selected"]["source_name"], [edit])


@pytest.mark.parametrize("cpu,output,reason", [
    ("FX3U", "DMOV K100000", "exactly 2 operands"),
    ("FX3U", "DADD D0 D2", "exactly 3 operands"),
    ("FX3U", "BMOV D0 D10 K8 K2", "exactly 3 operands"),
    ("FX3U", "SFTL M10 M100 K16", "exactly 4 operands"),
    ("Q03UDV", r"MOV U0\G1F D10", "invalid operand token"),
])
def test_compact_validation_rejects_bad_arity_and_invalid_buffer_digits(cpu, output, reason):
    ladder = expand_compact_ladder({"r": [{"i": ["NO M0"], "o": [output]}]})
    with pytest.raises(PLCJsonValidationError, match=reason):
        validate_ladder_full(ladder, plc_model=cpu)


@pytest.mark.parametrize("cpu", ["Q03UDV", "L02/L02-P"])
@pytest.mark.parametrize("line,valid", [
    (r"BMOV U0\G120Z1 D200 K8", True), (r"BMOV D200 UAZ2\G96 K8", True),
    (r"BMOV U1Z2\G20Z1 D200 K4", False), (r"BMOV U1\G20.0 D200 K4", False),
    (r"BMOV D200 D210 U1\G20", False), (r"BMOV U1\G1F D20 K4", False),
    ("WSFL D0 D50 K16 K2", True), ("WSFR D0 D50 K2 K16", False),
    ("WSFL D0 D50 K16 K-1", False),
    ("DZCP K-60000 K60000 D20 M0", True), ("DZCP K2 K-2 D20 M0", False),
    ("DZCP D20 K-60000 K60000 M0", True),
])
def test_graphical_and_ordered_operand_checks_agree(cpu, line, valid):
    from plc.ordered_source import validate_ordered_rung
    op, *args = line.split()
    ladder = expand_compact_ladder({"r": [{"i": ["NO M0"], "o": [line]}]})
    rung = {"rung_id": 1, "ordered_instructions": [{"op": "LD", "args": ["M0"]}, {"op": op, "args": args}]}
    for validate in (lambda: validate_ladder_full(ladder, plc_model=cpu),
                     lambda: validate_ordered_rung(rung, plc_model=cpu)):
        if valid:
            validate()
        else:
            with pytest.raises(ValueError, match="operand"):
                validate()
