# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Opt-in GX3 edits, isolated native rebuild and independently reopened output."""
import os
from pathlib import Path
from shutil import rmtree
from time import monotonic, sleep
from xml.etree import ElementTree

import pytest

from gx3.native_support import SIMULATOR_CPUS
from gx3.offline_project import read_gx3_project
from gx3.writer import edit_device_comments, edit_inline_st_source, edit_st_source
from gxworks3.adapter import GxWorks3Adapter, compile_and_reopen_gx3
from gxworks3.finder import find_gxworks3
from tests.test_gxworks3_native import _gxworks3_processes
from tools.offline_inputs import private_path


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
def test_native_block_password_project_copies(tmp_path, monkeypatch):
    from collections import OrderedDict
    from application.gx3_inspection import GX3Inspection
    from application.project_review import review_bytes
    from gx3.models import GX3ProtectionError
    from gxworks3.adapter import GxWorks3Error
    from shared import gx3_access

    directory = os.environ.get("GXWORKS_PROTECTION_SAMPLE_DIR")
    if not directory:
        pytest.skip("Set GXWORKS_PROTECTION_SAMPLE_DIR to the local block-password samples")
    query = gx3_access._query
    workers = []

    def record(raw):
        worker = query(raw)
        workers.append(worker)
        return worker

    monkeypatch.setattr(gx3_access, "_query", record)
    monkeypatch.setattr(gx3_access, "_decisions", OrderedDict())
    for name, count in (("control", 0), ("program", 1), ("fb", 1), ("fun", 1), ("mixed", 2)):
        inspection = GX3Inspection(monotonic, 60)
        source = Path(directory) / (name + ".gx3")
        raw = source.read_bytes()
        result = inspection.inspect_gx3_project(path=str(source))
        assert len(workers) == 1
        worker = workers.pop()
        assert gx3_access._locked(worker) is bool(count)
        assert worker.call("GetPOUsLockedByBlockPassword").data == {"filter": 0, "count": count}
        if count:
            assert result["code"] == "GX3_BLOCK_PASSWORD_PROTECTED" and result["status"] == "protected"
            assert result["gx3_ref"] is None and not result["sources"] and not inspection.entries
            with pytest.raises(GX3ProtectionError) as review:
                review_bytes(raw)
            target = tmp_path / (name + ".gx3")
            with pytest.raises(GxWorks3Error) as compile_error:
                GxWorks3Adapter().compile_and_reopen_gx3(source, save_output_path=target)
            assert compile_error.value.code == review.value.code == result["code"] and not target.exists()
        else:
            assert result["status"] == "inspected" and result["total_sources"] == 3
            assert result["gx3_ref"] in inspection.entries
        assert not workers and source.read_bytes() == raw


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
def test_native_fbd_library_instance_on_installed_version(tmp_path):
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    authoring = GX3Authoring(GX3Inspection(monotonic, 60))
    network = dict(nodes=[
        dict(key="trigger", kind="inVariable", symbol="X0"),
        dict(key="period", kind="inVariable", symbol="T#1s"),
        dict(key="timer", kind="block", type_name="TON", instance_name="DelayUnit"),
        dict(key="out", kind="outVariable", symbol="Y0"),
    ], connections=[
        dict(source=dict(node="trigger"), target=dict(node="timer", port="IN")),
        dict(source=dict(node="period"), target=dict(node="timer", port="PT")),
        dict(source=dict(node="timer", port="Q"), target=dict(node="out")),
    ])
    candidate = dict(local_labels=[dict(name="DelayUnit", data_type="TON")], networks=[network])
    try:
        result = authoring.author_gx3_fbd(plc_model="FX5U", requirement="Delay X0 by 1 second using TON and drive Y0",
                                         candidate=candidate, output_path=str(tmp_path / "timer.gx3"))
        assert result["status"] == "passed", result
        assert result["version"] == installation.executable_version
        assert result["comparison"]["declarations_match"] and result["comparison"]["independent_cold_process"]
        assert result["comparison"]["rebuilt"] and result["comparison"]["worksheet_matches"]
        assert result["topology"]["total_nodes"] == 4 and result["topology"]["total_wires"] == 3
    finally:
        assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_native_append_preserves_declarations_and_integer_grid(tmp_path, cpu):
    from gx3.ld_mld import plan_ladder_rungs
    from gx3.writer import write_ld_rungs

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    adapter = GxWorks3Adapter(installation=installation)
    blank, declared, grid, final = (tmp_path / f"{name}.gx3" for name in ("blank", "declared", "grid", "final"))
    assert adapter.create_gx3_project(cpu, "ladder", blank).status == "passed"
    saved = adapter.import_project_declarations(
        blank, declared, plc_model=cpu,
        structs=[dict(name="LineState", fields=[dict(name="CounterValue", data_type="INT")])],
        global_labels=[dict(name="CurrentLine", data_type="LineState")],
        local_labels=[dict(pou="ProgPou", declarations=[dict(name="LocalCount", data_type="INT")])])
    assert saved.status == "passed", saved
    rows = [dict(conditions=dict(kind="compare", op=">=", left="D0", right=1, data_type="int16"),
                 outputs=[dict(op="OUT", device="Y0")])]
    assert plan_ladder_rungs(rows, plc_model=cpu)[0]["write_path"] == "lddb"
    grid.write_bytes(write_ld_rungs(declared, rows).raw)
    report, mld = plan_ladder_rungs([
        dict(conditions=dict(kind="no", device="M0"), outputs=[dict(op="INLINE_ST", st_text="D2 := D0 + 1;")]),
    ], plc_model=cpu)
    assert report["write_path"] == "bodyMLD" and mld is not None
    result = adapter.import_ladder_and_reopen(grid, final, mld, plc_model=cpu, mode="append")
    assert result.status == result.cold_reopen.status == "passed", result
    assert result.worker.pid != result.cold_reopen.worker.pid
    assert (result.compile.errors, result.compile.warnings, result.compile.check_warnings) == (0, 0, 0)
    project = read_gx3_project(final)
    labels = {(group["scope"], row["name"]) for group in project["labels"]["groups"].values()
              for row in group["rows"]}
    assert {("struct", "CounterValue"), ("global", "CurrentLine"), ("local", "LocalCount")} <= labels
    simulation = adapter.simulate_scenario(final, [
        dict(writes={"M0": 1, "D0": 4}, reads=["Y0", "D2"], expect={"Y0": 1, "D2": 5}, wait_ms=500),
        dict(writes={"D0": 0}, reads=["Y0", "D2"], expect={"Y0": 0, "D2": 1}, wait_ms=500),
    ], plc_model=cpu)
    assert simulation.status == "passed" and simulation.simulation.stopped, simulation
    assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_native_bodymld_types_branches_and_interrupts(tmp_path, cpu):
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    authoring = GX3Authoring(GX3Inspection(monotonic, 60))
    project = tmp_path / "extended.gx3"

    def contact(device, kind="no"):
        return dict(kind=kind, device=device)

    def compare(op, left, right, data_type="float"):
        return dict(kind="compare", op=op, left=left, right=right, data_type=data_type)

    def rung(conditions, op, *args):
        return dict(conditions=conditions, outputs=[dict(op=op, args=list(args))])

    def group(op, *items):
        return dict(op=op, items=list(items))

    rungs = [
        rung(group("parallel", group("series", compare("=", 1.5, "E1.5"), compare(">", 2.0, 1.0)),
                   compare("<", 0.0, 1.0)), "OUT", "M30"),
        rung(group("series", compare("<>", 0.0, 1.0), compare(">=", 1.0, 1.0), compare("<=", 1.0, 1.0)),
             "OUT", "M31"),
        rung(compare("=", 1.25e-5, "E0.0000125"), "OUT", "M38"),
        {"conditions": contact("M10"), "branches": [
            rung(contact("X0"), "OUT", "Y0"),
            rung(contact("X1", "nc"), "OUT", "Y1"),
            rung(contact("X1"), "OUT", "Y2"),
        ]},
        rung([], "EI"), rung(contact("M10"), "DI"), rung([], "FEND"),
        rung([], "I0"), rung([], "SET", "M40"), rung([], "IRET"),
        rung([], "I50"), rung([], "SET", "M41"), rung([], "IRET"),
    ]
    for bit, op, left, right in [(32, "=", "abc", "abc"), (33, "<>", "abc", "ABC"), (34, ">", "B", "A"),
                                 (35, ">=", "A", "A"), (36, "<", "A", "B"), (37, "<=", "a", "a")]:
        rungs.insert(bit - 29, rung(compare(op, f'"{left}"', f'"{right}"', "string"), "OUT", f"M{bit}"))
    try:
        created = authoring.create_gx3_project(plc_model=cpu, language="ladder", output_path=str(project),
                                               initial_rungs=rungs, compile_after_create=True)
        assert created["status"] == "passed", created
        compiled = created["compile"]
        assert compiled["xml_import"] == dict(hresult=0, return_code=0, errors=0), compiled
        assert compiled["cold_reopen"]["status"] == "passed", compiled
        native = compiled["compile"]
        assert (native["errors"], native["warnings"], native["check_warnings"]) == (0, 0, 0), compiled
        reopened = read_gx3_project(project)
        blocks = reopened["sources"][0]["blocks"]
        assert {label for block in blocks for label in block.get("pointer_labels", ())} == {"I0", "I50"}
        assert {cell["comparison_data_type"] for block in blocks for cell in block["cells"]
                if "comparison_data_type" in cell} == {"float", "string"}
        values = {f"M{i}": 1 for i in range(30, 39)} | dict(SD0=0, SD203=0, SM403=1)
        changes = [(dict(M10=0, X0=1, X1=0), dict(Y0=0, Y1=0, Y2=0)),
                   (dict(M10=1), dict(Y0=1, Y1=1, Y2=0)),
                   (dict(X0=0, X1=1), dict(Y0=0, Y1=0, Y2=1))]
        steps = [dict(writes=stimulus, reads=list(values | outputs), expect=values | outputs)
                 for stimulus, outputs in changes]
        observed = authoring.run_gx3_simulator_scenario(path=str(project), steps=steps)
        assert observed["status"] == "passed" and observed["simulation"]["stopped"], observed
        print(f"{cpu} bodyMLD: 0/0/0, cold reopen, {[(step['values']) for step in observed['steps']]}")
    finally:
        assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize(("cpu", "scope", "packed_download"), [
    pytest.param("FX5U", "local", False, id="FX5U-local-default"),
    pytest.param("R04CPU", "global", False, id="R04CPU-global-default"),
    pytest.param("FX5U", "local", True, id="FX5U-local-packed"),
    pytest.param("R04CPU", "global", True, id="R04CPU-global-packed"),
])
def test_native_bodymld_calls_fb_and_fun(tmp_path, monkeypatch, cpu, scope, packed_download):
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    if packed_download:
        monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    else:
        monkeypatch.delenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", raising=False)
    assert not _gxworks3_processes(installation)
    authoring = GX3Authoring(GX3Inspection(monotonic, 60))
    source, project = tmp_path / "source.gx3", tmp_path / "fb.gx3"
    instance = {"name": "calcInstance", "data_type": "CalcFB"}
    labels = {
        "local_labels": [{"pou": "ProgPou", "declarations": [instance]}],
    } if scope == "local" else {"global_labels": [instance]}
    pins = [{"name": name, "data_type": kind, "class": direction} for name, kind, direction in (
        ("BitIn", "BOOL", "VAR_INPUT"), ("WordIn", "INT", "VAR_INPUT"),
        ("BitOut", "BOOL", "VAR_OUTPUT"), ("WordOut", "INT", "VAR_OUTPUT"),
    )]
    try:
        created = authoring.create_gx3_project(plc_model=cpu, language="ladder", output_path=str(source))
        assert created["status"] == "passed", created
        edited = authoring.edit_gx3_project(
            path=str(source), output_path=str(project), **labels,
            new_pous=[
                dict(name="CalcFB", pou_type="function_block", local_labels=pins,
                     st_text="BitOut := BitIn; WordOut := WordIn + 3;"),
                dict(name="CalcFun", pou_type="function", return_type="INT",
                     local_labels=[pins[1]], st_text="CalcFun := WordIn + 17;"),
                dict(name="BitFun", pou_type="function", return_type="BOOL",
                     local_labels=[pins[0]], st_text="BitFun := BitIn;"),
            ],
            ld_rungs=dict(rungs=[
                dict(conditions=dict(kind="no", device="X2"),
                     fb_call=dict(instance="calcInstance", inputs={"BitIn": "X0", "WordIn": "D0"},
                                  outputs={"BitOut": "Y0", "WordOut": "D10"}, eno="Y1")),
                dict(fun_call=dict(function="CalcFun", inputs={"WordIn": "D0"}, result="D11")),
                dict(fun_call=dict(function="BitFun", inputs={"BitIn": "X0"}, result="Y2")),
            ]),
        )
        assert edited["status"] == "passed", edited
        compiled = edited["compile"]
        assert compiled["xml_import"] == dict(hresult=0, return_code=0, errors=0), compiled
        native = compiled["compile"]
        assert (native["errors"], native["warnings"], native["check_warnings"]) == (0, 0, 0), compiled
        assert compiled["cold_reopen"]["status"] == "passed", compiled
        assert {"ProgPou", "CalcFB", "CalcFun", "BitFun"} <= set(compiled["cold_reopen"]["pous"]), compiled
        assert all(item["status"] == "passed" for item in compiled["xml_export"].values()), compiled
        source = read_gx3_project(project)["sources"][0]
        assert source["analysis_state"].status == "partial"
        operators = {cell["operator"] for block in source["blocks"] for cell in block["cells"] if cell["kind"] == "opaque"}
        assert {"CalcFB", "CalcFun", "BitFun"} <= operators
        if not packed_download:
            assert compiled["pou_download"]["status"] == "unsupported", compiled
            assert compiled["pou_download"]["code"] == "download_layout_unconfirmed", compiled
            assert compiled["pou_download"]["required_count"] > 0, compiled
            assert "warm_pou_download" not in compiled
        else:
            assert compiled["pou_download"]["status"] == "passed", compiled
            download = compiled["warm_pou_download"]
            assert download["hresult"] == download["return_code"] == 0, download
            assert {row["name"] for row in download["files"] if row["bytes"] > 0} == {"FBFILE", "FUNFILE"}, download
        cases = [(dict(X0=1, X2=0, D0=10), dict(Y0=0, Y1=0, Y2=1, D10=0, D11=27)),
                 (dict(X2=1), dict(Y0=1, Y1=1, Y2=1, D10=13, D11=27)),
                 (dict(X0=0, D0=21), dict(Y0=0, Y1=1, Y2=0, D10=24, D11=38))]
        steps = [dict(writes=writes, reads=list(values), expect=values) for writes, values in cases]
        result = authoring.run_gx3_simulator_scenario(path=str(project), steps=steps)
        assert result["status"] == "passed" and result["simulation"]["stopped"], result
        print(f"{cpu} {scope} FB/FUN: 0/0/0, {compiled.get('warm_pou_download')}, {result['steps']}")
    finally:
        assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize("cpu", sorted(SIMULATOR_CPUS))
def test_native_simulator_cpu_matrix(tmp_path, cpu, monkeypatch):
    from contextlib import nullcontext

    from application import gx3_authoring
    from application.gx3_inspection import GX3Inspection
    from plc.target_identity import gx3_native_menu_alias

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    adapter = GxWorks3Adapter(installation=installation)
    observed = []
    simulate = adapter.simulate_scenario

    def capture(*args, **kwargs):
        result = simulate(*args, **kwargs)
        observed.append(result.worker)
        return result

    monkeypatch.setattr(adapter, "simulate_scenario", capture)
    monkeypatch.setattr(gx3_authoring, "_native_adapter", lambda: nullcontext(adapter))
    authoring = gx3_authoring.GX3Authoring(GX3Inspection(monotonic, 60))
    project = tmp_path / "simulator.gx3"
    rungs = [dict(conditions=dict(kind="no", device=in_), outputs=[dict(op="OUT", device=out)])
             for in_, out in (("X0", "Y0"), ("X1", "Y1"), ("M10", "M20"))]
    try:
        created = authoring.create_gx3_project(plc_model=cpu, language="ladder", output_path=str(project),
                                               initial_rungs=rungs, compile_after_create=True)
        assert created["status"] == "passed", created
        steps = []
        for on, word in ((1, 123), (0, 456)):
            expected = dict(Y0=on, Y1=1 - on, M20=on, D0=word, SD0=0, SD203=0, SM403=1)
            steps.append(dict(writes=dict(X0=on, X1=1 - on, M10=on, D0=word), reads=list(expected),
                              expect=expected, wait_ms=120))
        result = authoring.run_gx3_simulator_scenario(path=str(project), steps=steps)
        assert result["status"] == "passed" and result["simulation"]["stopped"], result
        worker, = observed
        alias = gx3_native_menu_alias(cpu)
        expected_cpu = alias.name if alias else cpu.removesuffix("CPU")
        online = [call for call in worker.calls if call.method == "IsPlcOnline"]
        assert len(online) == len(steps) and all(call.succeeded() and call.data == {
            "online": 1, "simulation": 1, "cpu": expected_cpu,
        } for call in online), online
        assert worker.call("StopSimulator").succeeded()
        print(f"{cpu}: IsPlcOnline={expected_cpu}, {len(steps)} steps passed, stopped")
    finally:
        assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize(("cpu", "inputs", "outputs", "spare_output"), [
    ("FX5U", ("X10", "X11"), ("Y10", "Y11"), "Y20"),
    ("R04CPU", ("XA", "XB"), ("Y8", "Y9"), "YA"),
])
def test_native_simulator_scenario(tmp_path, cpu, inputs, outputs, spare_output):
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    authoring = GX3Authoring(GX3Inspection(monotonic, 60))
    adapter = GxWorks3Adapter(installation=installation)
    project = tmp_path / "scenario.gx3"

    def rung(conditions, output):
        return dict(conditions=conditions, outputs=[output])

    def contact(device):
        return dict(kind="no", device=device)

    rungs = [rung(contact(x), dict(op="OUT", device=y)) for x, y in zip(inputs, outputs)]
    rungs.extend([
        rung(dict(op="series", items=[contact("M10"), dict(kind="compare", op=">=", left="D0", right=10)]),
             dict(op="OUT", device="M20")),
        rung(contact("M20"), dict(op="OUT_T", device="T0", preset=3)),
        rung(contact("T0"), dict(op="OUT", device="M21")),
    ])
    created = authoring.create_gx3_project(plc_model=cpu, language="ladder", output_path=str(project),
                                           initial_rungs=rungs, compile_after_create=True)
    assert created["status"] == "passed", created
    original = project.read_bytes()
    x1, x2 = inputs
    y1, y2 = outputs
    try:
        invalid = tmp_path / "invalid"
        invalid.mkdir()
        invalid_copy = invalid / "input.gx3"
        invalid_copy.write_bytes(original)
        rejected = adapter._run(installation, invalid, "simulate_scenario", 15, project_path=str(invalid_copy),
                                expected_cpu=cpu.removesuffix("CPU"), steps=[{"writes": {"SM400": 1}}])
        assert rejected.code == "invalid_devices" and not rejected.calls, rejected
        mixed = tmp_path / "mixed"
        mixed.mkdir()
        mixed_copy = mixed / "input.gx3"
        mixed_copy.write_bytes(original)
        rejected = adapter._run(installation, mixed, "simulate_scenario", 15, project_path=str(mixed_copy),
                                expected_cpu=cpu.removesuffix("CPU"), steps=[{"reads": ["D0"]}],
                                include_download_files=True)
        assert rejected.code == "invalid_request" and not rejected.calls, rejected

        stimulus = {x1: 1, x2: 0, "M10": True, "D0": 123, "D1": -7,
                    "L0": 1, "B0": 1, "W0": 4321, spare_output: 1}
        expected = dict(stimulus, M20=1)
        expected.update({y1: 1, y2: 0})
        if cpu == "FX5U":
            stimulus["R0"] = expected["R0"] = 1234
        steps = [
            dict(label="idle", reads=[y1, y2, "M20", "M21"], expect={y1: 0, y2: 0, "M20": 0, "M21": 0}),
            dict(label="set", wait_ms=100, writes=stimulus, reads=list(expected), expect=expected),
            dict(label="hold", wait_ms=900, reads=[x1, y1, "M21"], expect={x1: 1, y1: 1, "M21": 1}),
            dict(label="switch", writes={x1: 0, x2: 1, "D0": 0},
                 reads=[x1, x2, y1, y2, "M20", "M21"], expect={x1: 0, x2: 1, y1: 0, y2: 1, "M20": 0, "M21": 0}),
        ]
        result = adapter.simulate_scenario(project, steps, plc_model=cpu)
        assert result.status == "passed" and result.simulation.stopped, (result.code, result.steps)
        print(f"{cpu} steps: {[step.values for step in result.steps]}")
        worker = result.worker
        online = worker.call("IsPlcOnline")
        assert online.succeeded() and online.data["online"] == online.data["simulation"] == 1
        assert worker.call("StartSimulator").succeeded() and worker.call("StopSimulator").succeeded()
        assert all(worker.call(name).succeeded() for name in ("DeviceWriteOpen", "DeviceWriteRun", "DeviceWriteClose"))

        mismatch = adapter.simulate_scenario(project, [
            dict(label="incorrect expectation", reads=[y1], expect={y1: 1}),
            dict(label="still sampled", reads=[y1], expect={y1: 0}),
        ], plc_model=cpu)
        assert mismatch.code == "assertion_mismatch" and mismatch.simulation.stopped, mismatch
        assert mismatch.steps[0].mismatches == {y1: {"expected": 1, "actual": 0}} and mismatch.steps[1].passed
        print(f"{cpu} mismatch: {mismatch.steps[0].mismatches}, stopped={mismatch.simulation.stopped}")
    finally:
        assert project.read_bytes() == original
        deadline = monotonic() + 10
        while (remaining := _gxworks3_processes(installation)) and monotonic() < deadline:
            sleep(0.2)
        assert not remaining, remaining


@pytest.mark.private_materials
@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize("fixture", ["fx5u_st_strict.gx3", "r04cpu_mixed_core.gx3"])
def test_edit_compile_cold_reopen(tmp_path, fixture):
    installation = find_gxworks3()
    source = private_path("research/fixtures/gx3/" + fixture)
    if installation is None or not source.is_file():
        pytest.skip("local GX Works3 or the external GX3 sample is unavailable")
    assert not _gxworks3_processes(installation), "An existing GX Works3 or Simulator3 session is active"
    original = source.read_bytes()
    project = read_gx3_project(original)

    if fixture.startswith("fx5"):
        pou, block = next((pou, row) for pou in project["sources"] for row in pou["blocks"]
                          if "INT#100" in row["source"])
        new_source = block["source"].replace("INT#100", "INT#101")
        assert new_source != block["source"]
        edited = edit_st_source(original, block["id"], new_source, member=pou["member"])
        edited = edit_device_comments(edited.raw, {"D10": "GX3 offline edit verification"})
        expected = "INT#101"
    else:
        block = next(iter(project["sources"][0]["inline_st"].values()))
        new_source = block["source"].replace("D20 := 200;", "D20 := 201;")
        assert new_source != block["source"]
        edited = edit_inline_st_source(original, block["id"], new_source)
        expected = "D20 := 201;"
    assert edited.compile_state == "stale"
    input_path, output_path = tmp_path / "edited.gx3", tmp_path / "compiled.gx3"
    input_path.write_bytes(edited.raw)
    try:
        result = compile_and_reopen_gx3(input_path, save_output_path=output_path)
        assert result.status == "passed", result
        assert result.compile.errors == 0 and result.compile.compiled_after is True
        assert result.cold_reopen.compiled is True
        assert result.cold_reopen.worker.pid != result.worker.pid
        print(f"{fixture}: errors={result.compile.errors}, warnings={result.compile.warnings}, "
              f"compiled={result.compile.compiled_after}, cold={result.cold_reopen.compiled}")
        reopened = read_gx3_project(output_path)
        if fixture.startswith("fx5"):
            assert any(expected in row["source"] for pou in reopened["sources"] for row in pou["blocks"])
            assert any(row["device"] == "D10" and row["text"] == "GX3 offline edit verification"
                       for row in reopened["comments"])
            comments = GxWorks3Adapter(installation=installation).verify_device_comments(
                output_path, {"D10": "GX3 offline edit verification"})
            assert comments.status == "passed", comments
        else:
            assert any(expected in row["source"] for pou in reopened["sources"] for row in pou["inline_st"].values())
            assert not reopened["dirty_rungs"]
    finally:
        assert source.read_bytes() == original
        assert input_path.read_bytes() == edited.raw
        assert not _gxworks3_processes(installation)


@pytest.mark.skipif(os.name != "nt" or os.getenv("GXWORKS3_LIVE_TEST") != "1",
                    reason="enable GXWORKS3_LIVE_TEST=1 on a local Windows GX Works3 installation")
@pytest.mark.parametrize("cpu", ["FX5U", "R04CPU"])
def test_native_line_statements_and_device_comments(tmp_path, cpu):
    from application.gx3_authoring import GX3Authoring
    from application.gx3_inspection import GX3Inspection

    installation = find_gxworks3()
    if installation is None:
        pytest.skip("local GX Works3 is unavailable")
    assert not _gxworks3_processes(installation)
    authoring = GX3Authoring(GX3Inspection(monotonic, 60))
    devices = {"X0": "启动按钮", "Y0": "运行指示", "X1": "就绪信号", "Y1": "就绪指示"}

    def rung(channel, comment):
        return dict(conditions=dict(kind="no", device=f"X{channel}"),
                    outputs=[dict(op="OUT", device=f"Y{channel}")], comment=comment)

    def read(path, expected, check_devices):
        # Use a fresh inspection session to read the output from disk.
        inspection = GX3Inspection(monotonic, 60)
        inventory = inspection.inspect_gx3_project(path=str(path))
        items, offset = [], 0
        while offset is not None:
            source = inspection.read_gx3_source(path=str(path), source=inventory["sources"][0]["source_id"], offset=offset)
            assert source["analysis_state"]["status"] == "checked", source["analysis_state"]
            items.extend(source["items"])
            offset = source["next_offset"]
        assert [row["kind"] for row in items] == ["statement", "rung"] * len(expected)
        assert [row["comment"] for row in items[::2]] == expected
        observed = {operand["device"]: operand["comment"] for row in items[1::2]
                    for cell in row["cells"] for operand in cell["operands"]}
        assert observed == {device: devices[device] for device in check_devices}
        lint = inspection.lint_gx3_project(path=str(path))
        # Comments for the second rung are imported before that rung exists.
        unused = sorted(set(devices) - set(check_devices))
        findings = [(row["code"], row["device"], row["severity"]) for row in lint["findings"]]
        assert lint["finding_count"] == len(unused)
        assert sorted(findings) == [("commented_io_unused", device, "info") for device in unused]
        print(f"{cpu} {path.name}: unused commented inputs/outputs {unused}")
        assert not any("LD block" in reason for reason in lint["analysis_state"]["reasons"])

    initial = '启动联锁：检查 :st{#} <>&"\\😀\n确认输出'
    created = tmp_path / "created.gx3"
    result = authoring.create_gx3_project(plc_model=cpu, language="ladder", output_path=str(created),
                                          initial_rungs=[rung(0, initial.replace("\n", "\r\n"))],
                                          device_comments=devices, compile_after_create=True)
    assert result["status"] == "passed", result
    assert (result["rung_comment_count"], result["device_comment_count"]) == (1, 4)
    assert [result["compile"]["compile"][key] for key in ("errors", "warnings", "check_warnings")] == [0, 0, 0]
    assert result["compile"]["cold_reopen"]["comment_visibility"]["matched"] == len(devices)
    read(created, [initial], ["X0", "Y0"])

    replaced = tmp_path / "replaced.gx3"
    replacement = "运行条件：更换行声明"
    result = authoring.edit_gx3_project(path=str(created), output_path=str(replaced),
                                        ld_rungs=dict(mode="replace", rungs=[rung(0, replacement)]))
    assert (result["rung_comment_count"], result["device_comment_count"]) == (1, 4)
    read(replaced, [replacement], ["X0", "Y0"])
    appended = tmp_path / "appended.gx3"
    extra = '追加就绪 <>&"\n' + "中" * 1013
    result = authoring.edit_gx3_project(path=str(replaced), output_path=str(appended),
                                        ld_rungs=dict(mode="append", rungs=[rung(1, extra)]))
    assert (result["rung_comment_count"], result["device_comment_count"]) == (1, 4)

    compiled = tmp_path / "compiled.gx3"
    native = GxWorks3Adapter(installation=installation).compile_and_reopen_gx3(
        appended, save_output_path=compiled, export_xml=True, check_program=True,
        expected_comments=devices, keep_diagnostics=True,
    )
    try:
        assert native.status == "passed", native
        assert (native.compile.errors, native.compile.warnings, native.compile.check_warnings) == (0, 0, 0)
        assert native.cold_reopen.status == "passed" and native.cold_reopen.compiled
        assert native.cold_reopen.worker.pid != native.worker.pid
        assert native.cold_reopen.comment_visibility.matched == len(devices)
        # The statements may occupy more than one source page.
        read(compiled, [replacement, extra], list(devices))
        for export in (native.xml_export.compile, native.xml_export.cold_reopen):
            assert export.status == "passed" and export.path is not None
            xml = ElementTree.parse(export.path)
            instructions = [row.get("content") for row in xml.iter() if row.tag.endswith("}instruction")]
            assert instructions == [
                ";*" + replacement, "LD X0", "OUT Y0",
                ";*" + extra.replace("\n", r"\r\n"), "LD X1", "OUT Y1", "END",
            ]
            assert set(devices.values()) <= {node.text for node in xml.iter()}
        print(f"{cpu}: create and edit 0/0/0, cold reopen and warm/cold XML passed, device comments 4/4")
    finally:
        if native.diagnostics_directory:
            rmtree(native.diagnostics_directory)
