# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.
"""Offline generation and saved source checks for multi-operand ladder programs."""

import base64
import json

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


def _generate(generation, pid, text, **fields):
    client, service, provider = generation
    _, result = _complete(client, service, client.post("/api/jobs", json={
        "kind": "generation", "project_id": pid, "request_id": "complex-ladder",
        "text": text, "response_language": "en", **fields}))
    assert result["status"] == "saved", result
    assert len(provider.requests) == 1
    raw = service.projects.artifact(pid, result["version_id"], "gxw").read_bytes()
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


@pytest.mark.parametrize("indexed", [r"U0Z1\G100", r"U0\G100Z1"])
def test_q03udv_source_edit_round_trips_module_words_bits_and_index(generation, indexed):
    _, service, provider = generation
    raw = blank_ladder_baseline("Q03UDV")
    name = read_ordered_program(read_offline_project(raw))["selected"]["source_name"]
    imported = service.gxw_files.import_project(data_base64=base64.b64encode(raw).decode(), program=name)
    lines = ["LD M0", f"MOV {indexed} D10", r"DMOV U2\G120 D20", r"MOV D10 U1\G200",
             "LD M1", r"OUT U9\G36320.1"]

    def answer(request):
        assert request.response_contract.name == "gxw_existing_edit"
        context = wire_context(request.messages)
        assert context["output_contract"]["tool"] == "patch_program"
        end, = [row for network in context["current_model"]["networks"]
                for row in network["raw_instructions"] if row["op"] == "END"]
        edit = {"operation": "insert_before", "record_index": end["record_index"],
                "instructions": [{"op": line.split()[0], "args": line.split()[1:]} for line in lines]}
        return {"summary": "Add module transfers", "arguments": {"patch": {"instruction_edits": [edit]}}}

    provider.answer = answer
    saved = _generate(generation, imported["project_id"], "Add module transfers to MAIN",
                      version_id=imported["version_id"], generation_action="edit")
    assert _lines(saved) == [*lines, "END"]
    ir = saved["program_ir"]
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
