# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from gxworks3 import adapter, finder
from plc.target_identity import (
    GX3_CPU_GROUPS, GX3_PARAMETER_ONLY, PARAMETER_ONLY, gx3_native_menu_alias, gx3_target_identity,
    is_parameter_only, target_members, target_platform,
)
from plc.target_support import DEFAULT_TARGET_SUPPORT, GXWORKS3_NATIVE_VERSION, TargetEvidence, TargetSupportRegistry


@pytest.fixture
def fake_adapter(tmp_path, monkeypatch):
    # This transport double exchanges opaque byte strings, not GX3 archives.
    monkeypatch.setattr(adapter, "_check_access", lambda source: None)
    trace = tmp_path / "trace.ndjson"
    monkeypatch.setenv("GX3_FAKE_TRACE", str(trace))
    monkeypatch.delenv("GX3_FAKE_MODE", raising=False)
    monkeypatch.delenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", raising=False)
    normalize = adapter._windows_path
    if os.name != "nt":
        monkeypatch.setattr(adapter, "_windows_path", lambda path: normalize("C:" + str(Path(path).resolve())))
    fake = Path(__file__).with_name("fake_gxworks3_worker.py")
    command = adapter._worker_command
    monkeypatch.setattr(adapter, "_worker_command", lambda exe, req, res: [str(exe), str(fake), *command(exe, req, res)[1:]])
    installation = finder.GxWorks3Installation(
        tmp_path / "GPPW3" / "GXW3.exe", tmp_path / "GPPW3" / "GXW3Call.dll", "1.128.0.1", "1.28.5.1",
    )
    controller = adapter.GxWorks3Adapter(
        executable=sys._base_executable, installation=installation, cache_directory=tmp_path / "cache",
    )

    def requests():
        return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.exists() else []

    return controller, requests


@pytest.mark.parametrize(("mode", "locked"), [
    ("", False), ("block_password", True), ("missing_method", None), ("legacy_protocol", None)])
def test_check_protection_worker_uses_disposable_read_only_copy(fake_adapter, monkeypatch, mode, locked):
    from shared.gx3_access import _locked

    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    worker = controller.check_protection(b"copy of project")
    assert _locked(worker) is locked
    request, = requests()
    assert request["operation"] == "check_protection" and request["protocol"] == 2
    assert [row.method for row in worker.calls if row.method != "GetPOUsLockedByBlockPassword"] == [
        "VendorAuthenticode", "Project.CoCreateInstance", "Project.InitializeEX", "OpenProject", "CloseProject"]
    assert not Path(request["workspace"]).exists()


def test_windows_paths_are_absolute_and_use_backslashes():
    assert adapter._windows_path("D:/work/another/../input.gx3") == r"D:\work\input.gx3"
    assert adapter._windows_path("//server/share/folder/output.xml") == r"\\server\share\folder\output.xml"


def test_bodymld_readback_accepts_native_spellings_without_masking_changes():
    expected = (";*原文", "LD XB", "ANI XA", "OUT YC", "LDE< D020 E60.0",
                "MOV K+0001 D00", 'LD$= "Case  ""Sensitive""" "case"', "END", "<STB1>", "D0 := 1;", "</STB1>")
    cold = (";*原文", " ld  X0B ", "ANI x00a", "OUT Y0c", "LDE< D20 E60",
            "MOV K1 D0", 'LD$= "Case  ""Sensitive""" "case"', "END", "<STB1>", "D0 := 1;", "</STB1>")
    assert adapter._ladder_readback_diff(expected, expected, cold, "R04CPU") is None
    assert adapter._ladder_readback_diff(("LD X010", "END"), ("LD X10", "END"), ("LD X10", "END"), "FX5U") is None
    changed = (*cold[:6], 'LD$= "CASE  ""Sensitive""" "case"', *cold[7:])
    assert adapter._ladder_readback_diff(expected, changed, changed, "R04CPU") == {
        "index": 6, "comparison": "expected_vs_cold", "warm_equals_cold": True,
        "expected": expected[6], "actual": changed[6],
    }
    warm = (*cold[:9], "D0 := 2;", cold[-1])
    assert adapter._ladder_readback_diff(expected, warm, cold, "R04CPU") == {
        "index": 9, "comparison": "warm_vs_cold", "warm_equals_cold": False,
        "expected": "D0 := 2;", "actual": "D0 := 1;",
    }


def test_ladder_import_diagnostic_is_bounded_and_indexes_submitted_lines():
    worker = adapter.WorkerReceipt("compile_and_verify", None, 1, 0, "declaration_import_failed", "e" * 300)
    lines = (";*行声明", "LD SM400", "EMOV E60 D0", "MOV " + "a" * 150, "LD X0", "OUT Y0",
             "LD X1", "END", "<STB1>", "UnrelatedInlineST := 1;", "</STB1>")
    result = adapter._ladder_import_diagnostic(lines, worker)
    assert result["instruction_count"] == 7
    assert result["native_message"] == "e" * 159 + "…"
    assert [row["index"] for row in result["sample"]] == [2, 3, 4, 5]
    assert result["sample"][0]["instruction"] == "EMOV E60 D0"
    assert len(result["sample"][1]["instruction"]) == 80


@pytest.mark.skipif(os.name != "nt", reason="Windows installation discovery")
def test_finder_requires_both_versioned_files_and_supports_overrides(tmp_path, monkeypatch):
    root = tmp_path / "GPPW3"
    root.mkdir()
    exe, dll = root / "GXW3.exe", root / "GXW3Call.dll"
    exe.touch()
    monkeypatch.setattr(finder, "_registered_executables", lambda: iter(()))
    monkeypatch.setattr(finder, "_fixed_drive_executables", lambda: iter(()))
    monkeypatch.setattr(finder, "_file_version", lambda path: "1.128.0.1" if path == exe else "1.28.5.1")
    monkeypatch.setenv("GXWORKS3_EXE", str(exe))
    assert finder.find_gxworks3() is None
    dll.touch()
    assert finder.find_gxworks3() == finder.GxWorks3Installation(exe, dll, "1.128.0.1", "1.28.5.1")
    monkeypatch.delenv("GXWORKS3_EXE")
    monkeypatch.setenv("GXWORKS3_ROOT", str(tmp_path))
    assert finder.find_gxworks3().root == root


def test_catalog_cache_persists_cpu_and_language_tables(fake_adapter):
    controller, requests = fake_adapter
    first = controller.fetch_native_catalog(language_cpus=(528,))
    assert not first.cache_hit
    assert first.series[0].name == "FX5CPU"
    assert first.cpus[0].id == 528 and first.cpus[0].series_id == 11
    assert {entry.id for entry in first.languages[528]} == {1, 2, 3, 4, 0xFFFFFFFF}
    other = adapter.GxWorks3Adapter(executable=controller.executable, installation=controller.installation,
                                    cache_directory=controller.cache_directory)
    cached = other.fetch_native_catalog(language_cpus=(528,))
    assert cached == replace(first, cache_hit=True)
    assert not other.fetch_native_catalog(refresh=True).cache_hit
    assert [(req["include_cpus"], req["language_cpus"]) for req in requests()] == [
        (True, []), (False, [528]), (True, []), (False, [528]),
    ]
    assert all(not Path(req["workspace"]).exists() for req in requests())


@pytest.mark.parametrize("changed", ["executable_version", "call_dll_version", "root"])
def test_catalog_misses_on_each_installation_identity_change(fake_adapter, tmp_path, changed):
    controller, requests = fake_adapter
    controller.fetch_native_catalog()
    installation = controller.installation
    if changed == "root":
        installation = replace(installation, executable=tmp_path / "other" / "GXW3.exe",
                               call_dll=tmp_path / "other" / "GXW3Call.dll")
    else:
        installation = replace(installation, **{changed: "2.0.0.0"})
    other = adapter.GxWorks3Adapter(executable=controller.executable, installation=installation,
                                    cache_directory=controller.cache_directory)
    assert not other.fetch_native_catalog().cache_hit
    assert len(requests()) == 2


@pytest.mark.parametrize(("cpu", "language", "code"), [
    ("Q03UDV", "ladder", "requires_gxworks3"), ("L02", "st", "requires_gxworks3"),
    ("FX0N", "ladder", "requires_gxworks3"), ("FX3UC", "ladder", "requires_gxworks3"),
    ("FX5U", "sfc", "unsupported_headless_sfc"), ("R04CPU", "SFC", "unsupported_headless_sfc"),
    ("RJ72GF15-T2(LR)", "ladder", "parameter_only_target"), ("MX-R", "ladder", "concrete_cpu_required"),
])
def test_create_rejects_unsupported_targets_before_launch(fake_adapter, tmp_path, cpu, language, code):
    controller, requests = fake_adapter
    result = controller.create_gx3_project(cpu, language, tmp_path / "out.gx3")
    assert (result.status, result.code, result.worker) == ("unsupported", code, None)
    assert requests() == []


@pytest.mark.parametrize(("language", "language_id"), [("ladder", 1), ("st", 2), ("fbd", 4), ("unspecified", 0xFFFFFFFF)])
def test_create_preserves_fx5uc_identity_and_uses_fx5u_native_menu(fake_adapter, tmp_path, language, language_id):
    controller, requests = fake_adapter
    destination = tmp_path / "out.gx3"
    result = controller.create_gx3_project("FX5UC", language, destination)
    assert result.status == "passed"
    assert result.cpu == "FX5UC"
    request = requests()[-1]
    assert (request["cpu"], request["series"], request["language"]) == (528, 11, language_id)
    assert request["project_path"].endswith(r"\create\out.gx3")
    assert result.save.artifact.path == destination
    assert result.save.artifact.bytes == len(destination.read_bytes())
    assert result.save.artifact.sha256 == hashlib.sha256(destination.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        controller.create_gx3_project("FX5U", language, destination)


def test_ladder_fb_rebuild_with_lost_conversion_never_publishes(fake_adapter, tmp_path, monkeypatch):
    from gx3 import offline_project

    controller, _ = fake_adapter
    source, output = tmp_path / "before.gx3", tmp_path / "out.gx3"
    source.write_bytes(b"uncompiled")
    original = dict(member="fb_LDDB.db", language="LD", body_kind="ladder", name="Latch",
                    kind="FUNCTION_BLOCK", label_id="42", blocks=[dict(data="contact", compile_state="translated")])
    lost = dict(original, name=original["member"], kind="unknown", label_id=None,
                blocks=[dict(data="contact", compile_state="stale")])
    monkeypatch.setattr(offline_project, "read_gx3_project",
                        lambda path: {"sources": [original if path.name == "input.gx3" else lost]})
    result = controller.compile_and_reopen_gx3(source, save_output_path=output)
    assert result.compile.status == result.cold_reopen.status == "passed"
    assert result.status == "failed" and result.code == "ladder_readback_mismatch"
    assert "Latch" in result.readback_diff["reason"] and not output.exists()


@pytest.mark.parametrize("mode", ["", "invalid_xml", "cold_uncompiled", "wrong_pou"])
def test_compile_save_cold_reopen_and_xml_have_independent_receipts(fake_adapter, tmp_path, monkeypatch, mode):
    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    output = tmp_path / "published.gx3"
    result = controller.compile_and_reopen_gx3(source, save_output_path=output, export_xml=True)
    warm, cold = requests()
    assert (warm["operation"], cold["operation"]) == ("compile_and_verify", "inspect_cold")
    assert warm["check_program"] is True and result.compile.check_program is True
    assert warm["pid"] != cold["pid"] and warm["workspace"] != cold["workspace"]
    assert result.worker.pid == warm["pid"] and result.cold_reopen.worker.pid == cold["pid"]
    assert source.read_bytes() == b"uncompiled"
    assert not any(Path(req["workspace"]).exists() for req in (warm, cold))
    assert result.compile.status == result.save.status == "passed"
    assert (result.compile.compiled_before, result.compile.compiled_after) == (False, True)
    assert (result.compile.errors, result.compile.warnings, result.compile.check_warnings) == (0, 1, 2)
    assert result.xml_export.compile.call.return_code == 0x1901
    assert result.xml_export.cold_reopen.status == "passed"
    assert result.xml_export.compile.status == ("failed" if mode == "invalid_xml" else "passed")
    passes_cold = mode not in {"wrong_pou", "cold_uncompiled"}
    assert (result.cold_reopen.status == "passed") is passes_cold
    assert output.exists() is passes_cold
    if passes_cold:
        assert output.read_bytes() == b"compiled"
    assert result.status == ("failed" if mode else "passed")


@pytest.mark.parametrize("missing", [None, "FBFILE", "FUNFILE"])
def test_compile_checks_pou_download_files_before_publish(fake_adapter, tmp_path, monkeypatch, missing):
    controller, requests = fake_adapter
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    output = tmp_path / "published.gx3"
    monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((0x09, "FBFILE"), (0x0A, "FUNFILE")))
    if missing:
        monkeypatch.setenv("GX3_FAKE_MODE", "missing_fb_download" if missing == "FBFILE" else "missing_pou_download")
    result = controller.compile_and_reopen_gx3(source, save_output_path=output)
    assert result.compile.status == result.cold_reopen.status == "passed"
    assert requests()[-1]["include_download_files"] is True
    assert result.pou_download.call.succeeded()
    assert result.pou_download.missing == ((missing,) if missing else ())
    assert result.code == ("incomplete_pou_download" if missing else None)
    assert result.status == ("failed" if missing else "passed")
    assert output.exists() == (not missing)


@pytest.mark.parametrize("case,allowed", [
    ("definition", True), ("bool", True), ("instance", False), ("call", False),
    ("partial", False), ("unknown", False), ("missing", False), ("array", False), ("no_globals", False),
])
def test_zero_fb_requires_complete_evidence_of_no_instance(fake_adapter, tmp_path, monkeypatch, case, allowed):
    from application.gx3_authoring import _compile_result

    controller, requests = fake_adapter
    source, output = tmp_path / "original.gx3", tmp_path / "published.gx3"
    source.write_bytes(b"uncompiled")
    monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    monkeypatch.setenv("GX3_FAKE_MODE", "zero_fb_" + case)
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((9, "FBFILE"),))
    result = controller.compile_and_reopen_gx3(source, save_output_path=output)
    assert result.compile.status == result.cold_reopen.status == "passed"
    assert requests()[-1]["xml_path"] and result.xml_export.cold_reopen.status == "skipped"
    assert output.exists() is allowed
    assert result.code == (None if allowed else "incomplete_pou_download")
    summary = _compile_result(result)["pou_download"]
    assert summary["definition_only"] == (["FBFILE"] if allowed else [])
    assert summary["required_count"] == (0 if allowed else 1)


def test_compile_publishes_fb_and_fun_when_download_layout_is_unconfirmed(fake_adapter, tmp_path, monkeypatch):
    from application.gx3_authoring import _compile_result

    controller, requests = fake_adapter
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    output = tmp_path / "published.gx3"
    monkeypatch.setenv("GX3_FAKE_MODE", "refresh_pou_download")
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((0x09, "FBFILE"), (0x0A, "FUNFILE")))

    result = controller.compile_and_reopen_gx3(source, save_output_path=output, export_xml=True)

    assert result.status == result.compile.status == result.save.status == result.cold_reopen.status == "passed"
    assert result.code is None and result.cold_reopen.cpu == "FX5U"
    assert result.cold_reopen.pous == ("ProgPou", "FB")
    assert result.xml_export.compile.status == result.xml_export.cold_reopen.status == "passed"
    assert not any(request.get("include_download_files") for request in requests())
    assert result.worker.call("ImportProjectXml").succeeded()
    assert result.pou_download == adapter.PouDownloadReceipt(
        "unsupported", "download_layout_unconfirmed", ("FBFILE", "FUNFILE"))
    public = _compile_result(result)
    assert public["status"] == "passed" and public["pou_download"]["status"] == "unsupported"
    assert public["pou_download"]["code"] == "download_layout_unconfirmed" and "未验证" in public["message"]
    assert output.read_bytes() == b"compiled" and source.read_bytes() == b"uncompiled"


@pytest.mark.parametrize(("opt_in", "dll_version", "required", "enabled"), [
    (None, "1.28.5.1", (), False),
    ("1", "1.28.5.1", ("FBFILE",), True),
    ("1", "1.29.0.1", ("FBFILE",), True),
    (None, "1.29.0.1", ("FBFILE",), False),
    ("1", "1.29.0.0", ("FBFILE",), True),
    ("1", "9.90.0.1", ("FBFILE",), True),
    (None, "9.90.0.1", ("FBFILE",), False),
])
def test_warm_download_request_requires_opt_in_independent_of_dll_version(
        fake_adapter, tmp_path, monkeypatch, opt_in, dll_version, required, enabled):
    controller, requests = fake_adapter
    installation = replace(controller._installation(), call_dll_version=dll_version)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    if opt_in is not None:
        monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", opt_in)
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: tuple((0x09, name) for name in required))

    result, _ = controller._compile_copy(installation, tmp_path, source, 10, export_xml=True, check_program=True,
                                         expected_comments={}, comment_context="MAIN", keep_diagnostics=False,
                                         verify_warm_download=True)

    assert result.status == result.cold_reopen.status == "passed"
    assert [request.get("include_download_files", False) for request in requests()] == [enabled, enabled]
    if enabled:
        assert result.pou_download.status == "passed" and result.pou_download.call.succeeded()
        assert result.worker.call("GetFileListForDownload").succeeded()
    else:
        assert result.pou_download == adapter.PouDownloadReceipt("unsupported", "download_layout_unconfirmed", required)


def test_unconfirmed_download_layout_is_reported_without_download_evidence():
    worker = adapter.WorkerReceipt("inspect_cold", None, 1, 0, "download_layout_unconfirmed", None)
    receipt = adapter._pou_download_receipt(("FBFILE",), worker)
    assert receipt.status == "failed"
    assert receipt.code == "download_layout_unconfirmed"
    assert receipt.required == ("FBFILE",) and receipt.call is None


@pytest.mark.parametrize("cpu_variant", [0x01, 0x03, 0x05, 0x15])
def test_cpu_parameter_pou_list_uses_record_type_not_cpu_variant(cpu_variant):
    from gx3.metadata import pou_parameter_entries, pou_parameter_files

    record = b"\xff\xff\x18\0\0\0\x02\x37\0" + bytes((cpu_variant,))
    record += b"\x02\0\x09\0\x07\0" + "FBFILE\0".encode("utf-16-le")
    record += b"\x0a\0\x08\0" + "FUNFILE\0".encode("utf-16-le")
    assert pou_parameter_entries(record) == ((0x09, "FBFILE"), (0x0A, "FUNFILE"))
    assert pou_parameter_files(record) == ("FBFILE", "FUNFILE")


@pytest.mark.parametrize(("version", "dll"), [("1.128.0.1", "1.28.5.1"), ("1.130.0.1", "1.29.0.1")])
def test_compile_reimports_function_in_the_rebuild_session(fake_adapter, tmp_path, monkeypatch, version, dll):
    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version=version, call_dll_version=dll)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    output = tmp_path / "published.gx3"
    monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    monkeypatch.setenv("GX3_FAKE_MODE", "refresh_pou_download")
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((0x0A, "FUNFILE"),))
    result = controller.compile_and_reopen_gx3(source, save_output_path=output)
    assert result.status == result.pou_download.status == "passed"
    assert result.pou_download.missing == ()
    assert [request["operation"] for request in requests()] == [
        "inspect_cold", "compile_and_verify", "inspect_cold",
    ]
    calls = [call.method for call in result.worker.calls]
    assert calls.index("ImportProjectXml") < calls.index("RebuildProject")
    assert output.read_bytes() == b"compiled" and source.read_bytes() == b"uncompiled"


def test_compile_verifies_fb_download_without_exporting_functions(fake_adapter, tmp_path, monkeypatch):
    controller, requests = fake_adapter
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((0x09, "FBFILE"),))
    result = controller.compile_and_reopen_gx3(source)
    assert result.status == result.pou_download.status == "passed"
    assert [request["operation"] for request in requests()] == ["compile_and_verify", "inspect_cold"]
    assert requests()[-1]["include_download_files"] is True


@pytest.mark.parametrize("dll", ["1.27.5.1", "1.28.5.1", "1.29.0.1", "9.90.0.1"])
def test_simulator_requests_do_not_depend_on_installed_versions(fake_adapter, tmp_path, dll):
    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version="9.900.0.1",
                                      call_dll_version=dll)
    source = tmp_path / "source.gx3"
    source.write_bytes(b"compiled")
    result = controller.simulate_scenario(source, [{"writes": {"D0": 2}}], plc_model="FX5U")
    assert result.status == "executed" and result.code == "no_behavioral_assertions"
    assert result.steps[0].milliseconds == result.worker.call("ScenarioStep").milliseconds
    request, = requests()
    assert request["operation"] == "simulate_scenario" and "include_download_files" not in request


@pytest.mark.parametrize("version", ["1.123.0.1", "1.135.0.1"])
@pytest.mark.parametrize("kind", ["declarations", "ladder"])
@pytest.mark.parametrize("mode", ["import_ok", "import_bad_compile", "import_bad_cold"])
def test_unverified_import_versions_require_round_trip(fake_adapter, tmp_path, monkeypatch, version, kind, mode):
    from gx3.ld_mld import LadderMld
    from application.gx3_authoring import _compile_result

    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version=version,
                                      call_dll_version="9.90.0.1")
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    monkeypatch.setenv("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES", "1")
    source, output = tmp_path / "original.gx3", tmp_path / "published.gx3"
    source.write_bytes(b"uncompiled")
    if kind == "declarations":
        def run():
            return controller.import_project_declarations(
                source, output, plc_model="FX5U", global_labels=[dict(name="ThresholdValue", data_type="INT")])

        if mode == "import_ok":
            result = run()
            assert result.status == "passed" and result.import_version == adapter.ImportVersion(version, False)
        else:
            with pytest.raises(adapter.GxWorks3Error) as exc:
                run()
            assert exc.value.code == "declaration_readback_mismatch"
    else:
        result = controller.import_ladder_and_reopen(
            source, output, LadderMld(("LD M0", "OUT Y0"), ()), plc_model="FX5U")
        assert result.code == (None if mode == "import_ok" else "ladder_readback_mismatch")
        assert _compile_result(result)["import_version"] == dict(version=version, previously_verified=False)
    warm, cold = requests()[-2:]
    assert (warm["operation"], cold["operation"]) == ("compile_and_verify", "inspect_cold")
    assert warm["pid"] != cold["pid"] and warm["xml_path"] and cold["xml_path"]
    assert not any(row.get("include_download_files") for row in requests())
    assert output.exists() == (mode == "import_ok") and source.read_bytes() == b"uncompiled"


@pytest.mark.parametrize("options", [{}, {"check_program": False}, {"check_program": None}])
def test_ladder_import_program_check_is_explicit_and_reported(fake_adapter, tmp_path, monkeypatch, options):
    from gx3.ld_mld import LadderMld

    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", "import_ok")
    source, output = tmp_path / "original.gx3", tmp_path / "out.gx3"
    source.write_bytes(b"uncompiled")
    ladder = LadderMld(("LD M0", "OUT Y0"), ())
    check = options.get("check_program", True)
    if check is None:
        with pytest.raises(adapter.GxWorks3Error) as failure:
            controller.import_ladder_and_reopen(source, output, ladder, plc_model="FX5U", **options)
        assert failure.value.code == "invalid_check_program" and not requests()
        return
    result = controller.import_ladder_and_reopen(source, output, ladder, plc_model="FX5U", **options)
    assert result.status == result.cold_reopen.status == "passed" and output.exists()
    warm, = [row for row in requests() if row["operation"] == "compile_and_verify"]
    assert warm["check_program"] is check and result.compile.check_program is check
    assert source.read_bytes() == b"uncompiled"


@pytest.mark.parametrize("model, error", [("FX5UC", None), ("FX5UJ", "ladder_export_failed"),
                                         ("UnknownCPU", "invalid_ladder_import")])
def test_ladder_import_matches_native_menu_without_merging_iqf_owners(fake_adapter, tmp_path, monkeypatch,
                                                                    model, error):
    from gx3.ld_mld import LadderMld
    from plc.target_identity import target_members

    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", "import_ok")
    source, output = tmp_path / "source.gx3", tmp_path / "out.gx3"
    source.write_bytes(b"uncompiled")
    ladder = LadderMld(("LD M0", "OUT Y0"), ())
    if error:
        with pytest.raises(adapter.GxWorks3Error) as failure:
            controller.import_ladder_and_reopen(source, output, ladder, plc_model=model)
        assert failure.value.code == error and not output.exists()
        assert not any(row["operation"] == "compile_and_verify" for row in requests())
    else:
        result = controller.import_ladder_and_reopen(source, output, ladder, plc_model=model)
        assert result.status == "passed" and result.cold_reopen.cpu == "FX5U"
        assert target_members(model) == ("FX5UC",)


def _ladder_xml_project(tmp_path, monkeypatch, original, fb_name):
    """Supply the fake worker with a complete export and the opaque archive's offline metadata."""
    from types import SimpleNamespace
    from xml.etree import ElementTree
    from gx3.lddb import bind_ladder_target
    from gxworks3.project_xml import _fb_labels

    path = tmp_path / "original.xml"
    ElementTree.ElementTree(original).write(path, encoding="utf-8")
    monkeypatch.setenv("GX3_FAKE_MODE", "project_xml")
    monkeypatch.setenv("GX3_FAKE_PROJECT_XML", str(path))
    monkeypatch.setattr(adapter, "_pou_parameter_entries", lambda path: ((9, "FBFILE"),))
    labels = _fb_labels(original.find(f".//{{*}}pou[@name='{fb_name}']"))
    group = dict(scope="function_block", rows=[
        {"RowID": i, "name": name, "type": dtype, "class": kind} for i, (kind, name, dtype) in enumerate(labels)])
    source = dict(name=fb_name, member="fb_LDDB.db", snapshot="v1", language="LD", body_kind="ladder",
                  label_id="42", kind="FUNCTION_BLOCK")
    project = dict(container=SimpleNamespace(fingerprint="v1"), sources=[source], labels=dict(groups={"42": group}),
                   dirty_rungs=[])
    monkeypatch.setattr("gx3.offline_project.read_gx3_project", lambda path: project)
    input_file = tmp_path / "input.gx3"
    input_file.write_bytes(b"uncompiled")
    return input_file, tmp_path / "out.gx3", bind_ladder_target(project, source, "v1")


@pytest.mark.parametrize("edit,xpath,attr,value,reason", [
    ("call", ".//{*}variable[@name='g_stRB_In']//{*}dimension", "lower", "1", "g_stRB_In"),
    ("call", ".//{*}globalVars", "constant", "true", "g_stRB_In"),
    ("append", ".//{*}variable[@name='iHistory']//{*}dimension", "upper", "5", "ST_RobotIn"),
    ("append", ".//{*}variable[@name='g_stRB_In']//{*}dimension", "lower", "1", "g_stRB_In"),
    ("body", ".//{*}variable[@name='iHistory']//{*}dimension", "upper", "5", "ST_RobotIn"),
    ("body", ".//{*}variable[@name='g_stRB_In']//{*}dimension", "lower", "1", "g_stRB_In"),
    ("append", ".//{*}variable[@name='stReply']", "name", "Unrelated", None),
])
def test_ladder_cold_declaration_dependencies(fake_adapter, tmp_path, monkeypatch, edit, xpath, attr, value, reason):
    from test_gx3_ladder_fb import _robot_xml, _robot_call, _call_readback
    from gx3.ld_mld import LadderMld, plan_ladder_rungs

    original = _robot_xml("FX5U")
    rows = [_robot_call(source="stMainIn", target="stMainOut")]
    if edit != "call":
        original, _, _ = _call_readback(original, rows)
    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps([xpath, attr, value]))
    ladder = {"call": plan_ladder_rungs(rows, plc_model="FX5U")[1],
              "append": LadderMld(("LD M0", "OUT Y0"), ()),
              "body": LadderMld(("LDI stIn.bEnable", "OUT stOut.bReady"), ())}[edit]
    controller, requests = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, ladder, plc_model="FX5U", target=target if edit == "body" else None,
        pou_name=None if edit == "body" else "MainPou", mode="append" if edit == "append" else "replace")
    assert [row["operation"] for row in requests()] == ["inspect_cold", "compile_and_verify", "inspect_cold"]
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    if reason:
        assert result.status == "failed" and result.code == "declaration_readback_mismatch"
        assert reason in result.readback_diff["reason"] and not output.exists()
    else:
        assert result.status == "passed" and output.exists()


@pytest.mark.parametrize("name,field,attr,value", [
    ("aSource", "dimension", "lower", "1"), ("aDest", "derived", "name", "ST_Other"),
    ("iHistory", "dimension", "upper", "5"), ("aScratch", "dimension", "upper", "4")])
def test_whole_array_native_cold_checks_prevent_publication(fake_adapter, tmp_path, monkeypatch, name, field, attr, value):
    from test_gx3_ladder_fb import _array_xml, _array_call
    from gx3.ld_mld import plan_ladder_rungs

    original = _array_xml("ARRAY[0..2] OF ST_RobotIn")
    source, output, _ = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps([f".//{{*}}variable[@name='{name}']//{{*}}{field}", attr, value]))
    controller, _ = fake_adapter
    _, ladder = plan_ladder_rungs([_array_call()], plc_model="FX5U")
    result = controller.import_ladder_and_reopen(source, output, ladder, plc_model="FX5U", pou_name="MainPou")
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert result.code == "declaration_readback_mismatch" and result.readback_diff["reason"] and not output.exists()


@pytest.mark.parametrize("name,attr,value", [("vFirst", "readOnly", "true"), ("vSecond", "constant", "1"),
                                             ("vSecond", "lower", "1"), ("iHistory", "upper", "9")])
def test_ladder_cold_inout_operands_are_checked_before_publish(fake_adapter, tmp_path, monkeypatch, name, attr, value):
    from test_gx3_ladder_fb import _inout_xml, _inout_call
    from gx3.ld_mld import plan_ladder_rungs

    original = _inout_xml("ARRAY[0..2] OF ST_RobotIn")
    source, output, _ = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    xpath = f".//{{*}}variable[@name='{name}']" + ("//{*}dimension" if attr in {"lower", "upper"} else "")
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps([xpath, attr, value]))
    controller, _ = fake_adapter
    _, ladder = plan_ladder_rungs([_inout_call()], plc_model="FX5U")
    result = controller.import_ladder_and_reopen(source, output, ladder, plc_model="FX5U", pou_name="MainPou")
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert result.code == "declaration_readback_mismatch" and not output.exists()
    assert ("ST_RobotIn" if name == "iHistory" else name) in result.readback_diff["reason"]


@pytest.mark.parametrize("cpu", ["FX5U", "R04ENCPU"])
@pytest.mark.parametrize("dtype", ["WORD", "DWORD"])
def test_word_array_element_cold_bounds_prevent_publication(fake_adapter, tmp_path, monkeypatch, cpu, dtype):
    from test_gx3_ladder_fb import _array_call, _array_xml
    from gx3.ld_mld import plan_ladder_rungs

    original = _array_xml(dtype, actual=f"ARRAY[0..2] OF {dtype}", cpu=cpu, language="st")
    original.find(".//{*}variable[@name='aSource']").set("name", "gValues")
    source, output, _ = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    change = (".//{*}variable[@name='gValues']//{*}dimension", "lower", "1")
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps(change))
    _, ladder = plan_ladder_rungs([_array_call("gValues[1]", None)], plc_model=cpu)
    controller, _ = fake_adapter
    result = controller.import_ladder_and_reopen(source, output, ladder, plc_model=cpu, pou_name="MainPou")
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert result.status == "failed" and result.code == "declaration_readback_mismatch"
    assert "gValues" in result.readback_diff["reason"] and not output.exists()


def _edit_inout_project(fake_adapter, tmp_path, monkeypatch, original, edit, changes):
    from gx3.ld_mld import LadderMld

    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps(changes))
    controller, requests = fake_adapter
    if edit == "append":
        ladder = LadderMld(("LD M0", "OUT Y0"), ())
        options = dict(pou_name="MainPou", mode="append")
    else:
        ladder = LadderMld(("LD bFirst", "OUT bStatus"), ())
        options = dict(target=target)
    result = controller.import_ladder_and_reopen(source, output, ladder, plc_model="FX5U", **options)
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert [r["operation"] for r in requests()][-2:] == [
        "build_and_verify" if edit == "restore" else "compile_and_verify", "inspect_cold"]
    assert output.exists() == (result.status == "passed")
    return result


@pytest.mark.parametrize("edit", ["declaration", "append", "body", "restore"])
@pytest.mark.parametrize("swap", [True, False], ids=["swap", "renumber"])
def test_inout_cold_pin_order_before_publication(fake_adapter, tmp_path, monkeypatch, edit, swap):
    from test_gx3_ladder_fb import _call_readback, _idle_inout_xml, _inout_call, _inout_spec, project

    fb = _inout_spec()
    numbers = {row["name"]: i for i, row in enumerate(fb["local_labels"], 1)}
    if swap:
        numbers = {"refFirst": numbers["refSecond"], "refSecond": numbers["refFirst"]}
    else:
        numbers = {name: line * 10 for name, line in numbers.items()}
    changes = [(f".//{{*}}variable[@name='{name}']//{{*}}variableLineNumber", "number", str(line))
               for name, line in numbers.items()]
    if edit == "declaration":
        controller, requests = fake_adapter
        source, output, _ = _ladder_xml_project(tmp_path, monkeypatch, project(), "Latch")
        monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps(changes))

        def declare():
            return controller.import_project_declarations(
                source, output, plc_model="FX5U", new_pous=[fb], stage_ladder_calls=True)

        if swap:
            with pytest.raises(adapter.GxWorks3Error, match="FB_RobotCtrl") as failure:
                declare()
            assert failure.value.code == "declaration_readback_mismatch" and not output.exists()
        else:
            assert declare().status == "passed" and output.exists()
        assert [r["operation"] for r in requests()] == [
            "inspect_cold", "import_project_declarations", "compile_and_verify", "inspect_cold"]
        return

    original = _idle_inout_xml("none" if edit == "restore" else "local")
    if edit != "restore":
        original, _, _ = _call_readback(original, [_inout_call("D10", "D10")])
    result = _edit_inout_project(fake_adapter, tmp_path, monkeypatch, original, edit, changes)
    if swap:
        assert result.status == "failed" and result.code == "declaration_readback_mismatch"
        assert "FB_RobotCtrl" in result.readback_diff["reason"]
    else:
        assert result.status == "passed"


def test_inout_declaration_readback_propagates_protection(fake_adapter, tmp_path, monkeypatch):
    from gx3.models import GX3ProtectionError
    from test_gx3_ladder_fb import _inout_spec, project

    def protected(*args):
        raise GX3ProtectionError("GX3_BLOCK_PASSWORD_PROTECTED")

    controller, _ = fake_adapter
    source, output, _ = _ladder_xml_project(tmp_path, monkeypatch, project(), "Latch")
    monkeypatch.setattr("gxworks3.project_xml.check_declaration_readback", protected)
    with pytest.raises(GX3ProtectionError) as failure:
        controller.import_project_declarations(source, output, plc_model="FX5U", new_pous=[_inout_spec()])
    assert failure.value.code == "GX3_BLOCK_PASSWORD_PROTECTED" and not output.exists()


@pytest.mark.parametrize("edit", ["append", "body"])
@pytest.mark.parametrize("attr,value", [("readOnly", "true"), ("address", "D100")])
def test_existing_scalar_inout_cold_drift_prevents_publication(fake_adapter, tmp_path, monkeypatch, edit, attr, value):
    from test_gx3_ladder_fb import _call_readback, _inout_call, _inout_xml

    original, _, _ = _call_readback(_inout_xml(), [_inout_call()])
    change = (".//{*}globalVars/{*}variable[@name='vFirst']", attr, value)
    result = _edit_inout_project(fake_adapter, tmp_path, monkeypatch, original, edit, change)
    assert result.status == "failed" and result.code == "declaration_readback_mismatch"
    assert "vFirst" in result.readback_diff["reason"]


@pytest.mark.parametrize("operand", ["vFirst", "vSecond", "g_stRB_In", "g_stRB_Out"])
def test_append_follows_inline_st_arguments_and_callee_body(fake_adapter, tmp_path, monkeypatch, operand):
    from xml.etree import ElementTree
    from test_gx3_ladder_fb import _inout_xml

    original = _inout_xml("ARRAY[0..1,0..2] OF INT", language="st")
    original.find(".//{*}pou[@name='FB_RobotCtrl']//{*}html").text = "iResult := g_stRB_In[1].iCmd;"
    mld = original.find(".//{*}pou[@name='MainPou']//{*}bodyMLD")
    source = "RobotA(refFirst := vFirst, refSecond := vSecond); (* g_stRB_Out[1] *)"
    mld[:] = [ElementTree.Element(mld[0].tag, content=line)
              for line in ("LD SM400", "STB1", "END", "<STB1>", source, "</STB1>")]
    change = (f".//{{*}}variable[@name='{operand}']//{{*}}dimension", "lower", "1")
    result = _edit_inout_project(fake_adapter, tmp_path, monkeypatch, original, "append", change)
    if operand == "g_stRB_Out":
        assert result.status == "passed"
    else:
        assert result.status == "failed" and result.code == "declaration_readback_mismatch"
        assert operand in result.readback_diff["reason"]


@pytest.mark.parametrize("operand,field,attr,value", [
    ("g_stRB_In", "//{*}dimension", "lower", "1"), ("vSecond", "", "readOnly", "true"),
    ("vSecond", "/{*}type/{*}INT", None, "DINT"), ("vFirst", "", "address", "D100")])
def test_append_checks_dynamic_ld_subscript_dependencies(
        fake_adapter, tmp_path, monkeypatch, operand, field, attr, value):
    from test_gx3_ladder_fb import _inout_xml

    original = _inout_xml()
    original.find(".//{*}pou[@name='MainPou']//{*}instruction").set("content", "LD g_stRB_In[vSecond].bEnable")
    change = (f".//{{*}}variable[@name='{operand}']{field}", attr, value)
    result = _edit_inout_project(fake_adapter, tmp_path, monkeypatch, original, "append", change)
    if operand == "vFirst":
        assert result.status == "passed"
    else:
        assert result.status == "failed" and result.code == "declaration_readback_mismatch"
        assert operand in result.readback_diff["reason"]


@pytest.mark.parametrize("instance,intermediate", [
    ("none", []), ("local", ["compile_and_verify"]), ("global", ["compile_and_verify"]),
    ("scalar", ["build_and_verify"]),
])
def test_unused_ld_fb_stages_then_restores_full_caller(fake_adapter, tmp_path, monkeypatch, instance, intermediate):
    from test_gx3_ladder_fb import _idle_inout_xml
    from gx3.ld_mld import LadderMld

    original = _idle_inout_xml(instance, "ARRAY[0..1,0..2] OF ST_RobotIn")
    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    controller, requests = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert result.status == "passed" and output.read_bytes() == b"compiled"
    assert result.fb_conversion["existing_instance"] == (instance in {"local", "global"})
    assert result.fb_conversion["temporary_symbol_count"] == 3
    assert result.fb_conversion["referenced_rebuild"]["cold_reopen"] == "passed"
    assert result.fb_conversion["final_method"] == "BuildProject"
    phases = ["compile_and_verify", *intermediate, "build_and_verify"]
    assert [r["operation"] for r in requests()] == ["inspect_cold", *(op for s in phases for op in (s, "inspect_cold"))]


@pytest.mark.parametrize("phase,before,after,reason", [
    ("compile", "MOV TempArg0 TempConvert0.refFirst", "MOV TempArg1 TempConvert0.refFirst", "IN transfer"),
    ("cold", "MOV TempConvert0.refSecond TempArg1", "MOV TempConvert0.refSecond TempArg0", "OUT transfer"),
    ("cold", "refSecond IN:INT", "refSecond OUT:INT", "direction"),
    ("cold", "refFirst OUT:INT", "refFirst OUT:DINT", "type differs"),
    ("cold", "LD M1", "LD M2", "Program"),
])
def test_bad_temporary_call_cannot_be_hidden_by_clean_final_export(
        fake_adapter, tmp_path, monkeypatch, phase, before, after, reason):
    from test_gx3_ladder_fb import _idle_inout_xml
    from gx3.ld_mld import LadderMld

    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, _idle_inout_xml("none"), "FB_RobotCtrl")
    xpath = f".//{{*}}instruction[@content='{before}']"
    monkeypatch.setenv("GX3_FAKE_STAGE_CHANGE", json.dumps([phase, xpath, "content", after]))
    controller, requests = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert result.status == "failed" and result.code == "fb_conversion_failed" and not output.exists()
    assert result.readback_diff["phase"] == "referenced" and reason in result.readback_diff["reason"]
    assert [r["operation"] for r in requests()] == ["inspect_cold", "compile_and_verify", "inspect_cold"]


@pytest.mark.parametrize("where,symbol,reason", [
    ("cold", "TempArg0", "XML"), ("cold", "TEMPARG1", "XML"), ("cold", "TempConvert0", "XML"),
    ("labels", "TempArg0", "LabelData.db"), ("labels", "temparg1", "LabelData.db"),
    ("labels", "TempConvert0", "LabelData.db"), ("dirty", None, "Unconverted rungs"),
    ("lost_label", "RobotA", "LabelData.db instances"),
    ("global", "OtherInstance", "Global instances"), ("local", "OtherInstance", "Program"),
])
def test_ld_fb_restore_rejects_residue_or_lost_instance(fake_adapter, tmp_path, monkeypatch, where, symbol, reason):
    from test_gx3_ladder_fb import _idle_inout_xml
    from gx3.ld_mld import LadderMld
    from gx3 import offline_project

    original = _idle_inout_xml("global" if where == "global" else "local")
    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    if where in {"labels", "dirty", "lost_label"}:
        from copy import deepcopy
        read = offline_project.read_gx3_project

        def read_with_residue(path):
            project = deepcopy(read(path))
            if where == "lost_label":
                if path == source:
                    project["labels"]["groups"]["23"] = dict(scope="program", rows=[dict(name=symbol, type="FB_RobotCtrl")])
            elif path.name == "compiled.gx3":
                if where == "labels":
                    project["labels"]["groups"]["23"] = dict(rows=[dict(name=symbol)])
                else:
                    project["dirty_rungs"] = ["FB_RobotCtrl"]
            return project

        monkeypatch.setattr(offline_project, "read_gx3_project", read_with_residue)
    else:
        name = "vFirst" if where == "cold" else "RobotA"
        monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps([f".//{{*}}variable[@name='{name}']", "name", symbol]))
    controller, requests = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert [r["operation"] for r in requests()][-2:] == ["build_and_verify", "inspect_cold"]
    assert result.compile.errors == 0 and result.cold_reopen.status == "passed"
    assert result.status == "failed" and result.code == "declaration_readback_mismatch"
    assert reason in result.readback_diff["reason"] and not output.exists()


@pytest.mark.parametrize("failure", [None, "referenced", "final"])
def test_private_ld_fb_file_registration_is_checked_and_restored(fake_adapter, tmp_path, monkeypatch, failure):
    from test_gx3_ladder_fb import _idle_inout_xml
    from gx3.ld_mld import LadderMld
    from gx3.fb_files import FBFileEdit

    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, _idle_inout_xml("none"), "FB_RobotCtrl")
    edits = []

    def register(path, missing):
        assert path == source and missing == ("FBFILE",)
        return FBFileEdit("cpu.w3pa", b"before", b"private")

    def apply(self, path, *, restore=False):
        edits.append(restore)
        assert restore == (path.parent.parent.name == "referenced")
        return path.read_bytes()

    def entries(path):
        private = path.parent.parent.name == "referenced"
        if failure == "referenced" and private or failure == "final" and path.name == "compiled.gx3" and not private:
            private = not private
        return ((9, "FBFILE"),) if private else ()

    monkeypatch.setattr(FBFileEdit, "plan", staticmethod(register))
    monkeypatch.setattr(FBFileEdit, "apply", apply)
    monkeypatch.setattr(adapter, "_pou_parameter_entries", entries)
    controller, _ = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert edits == ([False] if failure == "referenced" else [False, True])
    if failure:
        assert result.status == "failed" and not output.exists()
        assert "CPU" in result.readback_diff["reason"]
    else:
        assert result.status == "passed" and output.exists()
        assert result.fb_conversion["temporary_files"] == ["FBFILE"]


@pytest.mark.parametrize("language", ["st", "inline"])
@pytest.mark.parametrize("operand,accepted", [("vSecond", False), ("g_stRB_In", True)])
def test_ld_fb_edit_checks_bound_st_array_arguments_only(
        fake_adapter, tmp_path, monkeypatch, language, operand, accepted):
    from xml.etree import ElementTree
    from test_gx3_ladder_fb import _add_st_caller, _idle_inout_xml
    from gx3.ld_mld import LadderMld

    original = _idle_inout_xml("global" if language == "st" else "local", "ARRAY[0..1,0..2] OF INT")
    text = "M30 := g_stRB_In[1].bEnable; RobotA(refFirst := vFirst, refSecond := vSecond);"
    if language == "st":
        _add_st_caller(original, text)
    else:
        mld = original.find(".//{*}pou[@name='MainPou']//{*}bodyMLD")
        mld[:] = [ElementTree.Element(mld[0].tag, content=line)
                  for line in ("LD SM400", "STB1", "END", "<STB1>", text, "</STB1>")]
    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, original, "FB_RobotCtrl")
    xpath = f".//{{*}}variable[@name='{operand}']//{{*}}dimension"
    monkeypatch.setenv("GX3_FAKE_COLD_CHANGE", json.dumps([xpath, "lower", "1"]))
    controller, requests = fake_adapter
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert [r["operation"] for r in requests()] == ["inspect_cold", "compile_and_verify", "inspect_cold"]
    assert output.exists() == accepted
    if accepted:
        assert result.status == "passed"
    else:
        assert result.code == "declaration_readback_mismatch" and operand in result.readback_diff["reason"]


def test_unexported_native_pou_prevents_private_ld_conversion(fake_adapter, tmp_path, monkeypatch):
    from test_gx3_ladder_fb import _idle_inout_xml
    from gx3.ld_mld import LadderMld

    source, output, target = _ladder_xml_project(tmp_path, monkeypatch, _idle_inout_xml("none"), "FB_RobotCtrl")
    monkeypatch.setenv("GX3_FAKE_EXTRA_POU", "MissingCaller")
    controller, requests = fake_adapter
    with pytest.raises(adapter.GxWorks3Error, match="Cannot determine whether FB_RobotCtrl is called") as failure:
        controller.import_ladder_and_reopen(
            source, output, LadderMld(("LD bFirst", "OUT bStatus"), ()), plc_model="FX5U", target=target)
    assert failure.value.code == "invalid_ladder_import" and not output.exists()
    assert [r["operation"] for r in requests()] == ["inspect_cold"]


def test_matching_ladder_exports_cannot_mask_a_dropped_local_edit(fake_adapter, tmp_path, monkeypatch):
    from gx3.ld_mld import LadderMld

    controller, _ = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", "import_bad_local")
    source, output = tmp_path / "original.gx3", tmp_path / "out.gx3"
    source.write_bytes(b"uncompiled")
    result = controller.import_ladder_and_reopen(
        source, output, LadderMld(("LD M0", "OUT Y0"), ()), plc_model="FX5U",
        local_labels=[dict(name="LocalCount", data_type="INT")])
    assert result.code == "declaration_readback_mismatch" and not output.exists()


@pytest.mark.parametrize("version", ["1.123.0.1", "1.135.0.1"])
def test_fbd_library_import_still_rejects_unavailable_cpu_before_native_write(fake_adapter, tmp_path, version):
    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version=version,
                                      call_dll_version="1.29.0.1")
    source = tmp_path / "source.gx3"
    source.write_bytes(b"compiled")
    with pytest.raises(adapter.GxWorks3Error) as exc:
        controller.import_project_declarations(source, tmp_path / "out.gx3", plc_model="R08CPU",
                                               global_labels=[dict(name="Tmr", data_type="TON")],
                                               fbd_library_types=("TON",))
    assert exc.value.code == "unsupported_declaration_cpu" and not requests()


@pytest.mark.parametrize("version", ["1.123.0.1", "1.128.0.1", "1.130.0.1", "1.135.0.1"])
def test_fbd_library_declarations_follow_installed_catalog(fake_adapter, tmp_path, monkeypatch, version):
    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version=version)
    monkeypatch.setenv("GX3_FAKE_MODE", "import_ok")
    monkeypatch.setattr("gx3.offline_project.read_gx3_project", lambda source: {"dirty_rungs": []})
    source, output = tmp_path / "source.gx3", tmp_path / "out.gx3"
    source.write_bytes(b"uncompiled")
    saved = controller.import_project_declarations(
        source, output, plc_model="FX5U", fbd_library_types=("TON",),
        local_labels=[dict(pou="ProgPou", declarations=[dict(name="MyTimer", data_type="TON")])])
    assert saved.status == "passed" and saved.import_version.version == version
    assert saved.import_version.previously_verified is (version in {"1.128.0.1", "1.130.0.1"})
    assert [r["operation"] for r in requests()] == ["inspect_cold", "import_project_declarations"]
    with pytest.raises(adapter.GxWorks3Error) as invalid:
        controller.import_project_declarations(
            source, tmp_path / "bad.gx3", plc_model="FX5U", fbd_library_types=("MOV",),
            local_labels=[dict(pou="ProgPou", declarations=[dict(name="BadInstance", data_type="MOV")])])
    assert invalid.value.code == "invalid_declarations" and not (tmp_path / "bad.gx3").exists()


@pytest.mark.parametrize("pou_type", ["function", "function_block"])
@pytest.mark.parametrize("version", ["1.128.0.1", "1.130.0.1"])
def test_add_pou_can_save_uncalled_definition(fake_adapter, tmp_path, monkeypatch, pou_type, version):
    controller, requests = fake_adapter
    controller.installation = replace(controller._installation(), executable_version=version)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    output = tmp_path / "edited.gx3"
    monkeypatch.setenv("GX3_FAKE_MODE", "import_ok")
    labels = [{"name": "InValue", "class": "VAR_INPUT", "data_type": "INT"}]
    save = controller.add_pou(source, output, plc_model="FX5U", name="MyPou", pou_type=pou_type,
                              local_labels=labels, st_text="MyPou := InValue;" if pou_type == "function" else "D0 := InValue;",
                              return_type="INT" if pou_type == "function" else None)
    assert save.status == "passed" and save.artifact.path == output
    assert save.import_version == adapter.ImportVersion(version, True)
    assert [request["operation"] for request in requests()] == [
        "inspect_cold", "import_project_declarations", "compile_and_verify", "inspect_cold"]
    assert source.read_bytes() == b"uncompiled"
    assert output.read_bytes() == b"uncompiled"


@pytest.mark.parametrize(("mode", "enabled"), [("", False), ("legacy_check_receipt", None)])
def test_compile_disabled_check_and_cold_comment_receipt(fake_adapter, tmp_path, monkeypatch, mode, enabled):
    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    result = controller.compile_and_reopen_gx3(source, check_program=False,
                                              expected_comments={"M0": "visible", "M1": "stored only"},
                                              comment_context="MAIN")
    warm, cold = requests()
    assert warm["check_program"] is False
    assert result.status == "passed" and result.compile.check_program is enabled
    assert result.compile.check_warnings == 0
    assert cold["devices"] == ["M0", "M1"] and cold["comment_context"] == "MAIN"
    visibility = result.cold_reopen.comment_visibility
    assert (visibility.status, visibility.requested, visibility.read, visibility.matched) == ("mismatch", 2, 2, 1)


def test_timeout_terminates_worker_and_cleans_working_directory(fake_adapter, tmp_path, monkeypatch):
    controller, requests = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", "timeout")
    monkeypatch.setattr(adapter, "_CANCEL_GRACE", 0.1)
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    result = controller.compile_and_reopen_gx3(source, timeout=1)
    assert result.code == "timeout" and result.worker.exit_code is not None
    assert result.worker.call("OpenProject") is not None
    assert result.cold_reopen.status == "skipped"
    request, = requests()
    assert not Path(request["workspace"]).exists()


def test_retained_diagnostics_include_native_logs_and_export_files(fake_adapter, tmp_path):
    controller, _requests = fake_adapter
    source = tmp_path / "original.gx3"
    source.write_bytes(b"uncompiled")
    result = controller.compile_and_reopen_gx3(source, export_xml=True, keep_diagnostics=True)
    directory = result.diagnostics_directory
    try:
        assert result.status == "passed"
        assert result.save.artifact.path.is_relative_to(directory)
        assert result.xml_export.compile.path.is_file()
        assert result.xml_export.cold_reopen.path.is_file()
        assert "Arbitrary stdout" in (directory / "compile" / "worker.log").read_text()
        assert "Arbitrary stderr" in (directory / "cold" / "worker.log").read_text()
    finally:
        shutil.rmtree(directory)


def test_simulator_samples_only_valid_local_devices(fake_adapter, tmp_path):
    controller, requests = fake_adapter
    source = tmp_path / "compiled.gx3"
    source.write_bytes(b"compiled")
    for bad in ([], ["D0", "unqualified\n"], [r"U0\G0"], ["D0;M0"], "D0"):
        with pytest.raises(ValueError):
            controller.read_simulator3_devices(source, bad)
    assert requests() == []
    result = controller.read_simulator3_devices(source, ["d0", "D10", "WAB"])
    assert result.status == "passed"
    assert result.simulation.devices == ("D0", "D10", "WAB") and result.simulation.values == (0, 0, 0)
    assert result.simulation.active and not result.simulation.already_running and result.simulation.stopped
    assert [receipt.method for receipt in result.worker.calls] == [
        "OpenProject", "IsProjectCompiled", "StartSimulator", "IsSimulation",
        "ReadDeviceRandom", "ReadDeviceRandom", "StopSimulator", "CloseProject",
    ]
    assert source.read_bytes() == b"compiled"
    source.write_bytes(b"uncompiled")
    rejected = controller.read_simulator3_devices(source, ["D0"])
    assert rejected.code == "uncompiled_project"
    assert rejected.worker.call("StartSimulator") is None


@pytest.mark.parametrize("mode, code, run_status, error_code", [
    ("cpu_error", "simulator_cpu_error", "STOP", "0x21A0"),
    ("stopped", "simulator_plc_stopped", "STOP", "0x0000"),
    ("paused", "simulator_plc_stopped", "PAUSE", "0x0000"),
    ("sm0_error", "simulator_cpu_error", "RUN", "0x0000"),
    ("still_starting", "simulator_plc_stopped", "UNKNOWN", "0x0000"),
    ("missing_diagnostics", "simulator_diagnostics_unavailable", None, None),
])
def test_simulator_rejects_unhealthy_or_unverified_cpu(fake_adapter, monkeypatch, mode, code, run_status, error_code):
    controller, _ = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    result = controller.read_simulator3_devices(b"compiled", ["D20"], plc_model="FX5U")
    assert (result.status, result.code) == ("failed", code)
    assert result.simulation.values == () and result.simulation.stopped
    diagnostics = result.simulation.diagnostics
    if run_status is None:
        assert diagnostics is None
    else:
        assert (diagnostics.run_status, diagnostics.error_code) == (run_status, error_code)
        assert result.worker.call("ReadDeviceRandom", phase="sample") is None


def test_simulator_uses_diagnostics_after_first_scan(fake_adapter, monkeypatch):
    controller, _ = fake_adapter
    monkeypatch.setenv("GX3_FAKE_MODE", "first_scan")
    result = controller.read_simulator3_devices(b"compiled", ["D20"], plc_model="FX5U")
    assert result.status == "passed" and result.simulation.values == (100,)
    assert result.simulation.diagnostics.run_status == "RUN"


@pytest.mark.parametrize(("cpu", "steps", "code"), [
    ("FX5U", [], "invalid_scenario"),
    ("FX5U", [{}] * 33, "invalid_scenario"),
    ("FX5U", [{"wait_ms": 15001}], "invalid_scenario"),
    ("FX5U", [{"wait_ms": 15000}] * 4, "invalid_scenario"),
    ("FX5U", [{"wait_ms": True}], "invalid_scenario"),
    ("FX5U", [{"writes": {"X8": 1}}], "invalid_devices"),
    ("R04CPU", [{"writes": {"XG": 1}}], "invalid_devices"),
    ("FX5U", [{"writes": {"SM400": 1}}], "invalid_devices"),
    ("R04CPU", [{"writes": {"SD0": 0}}], "invalid_devices"),
    ("FX5U", [{"writes": {"D0": -32769}}], "invalid_device_value"),
    ("FX5U", [{"writes": {"D0": 65536}}], "invalid_device_value"),
    ("FX5U", [{"writes": {"D0": True}}], "invalid_device_value"),
    ("FX5U", [{"writes": {"X0": 2}}], "invalid_device_value"),
    ("R04CPU", [{"writes": {"x0b": 1, "XB": 0}}], "invalid_devices"),
    ("R04CPU", [{"reads": ["D0"], "expect": {"M0": 0}}], "invalid_scenario"),
    ("RJ72GF15-T2", [{}], "unsupported_simulator_cpu"),
])
def test_scenario_validation_precedes_worker(fake_adapter, cpu, steps, code):
    controller, requests = fake_adapter
    with pytest.raises(adapter.GxWorks3Error) as error:
        controller.simulate_scenario(b"compiled", steps, plc_model=cpu)
    assert error.value.code == code
    assert requests() == []


def test_scenario_normalizes_values_and_keeps_mismatches(fake_adapter, monkeypatch):
    controller, requests = fake_adapter
    original_run = controller._run
    timeouts = []

    def run(installation, directory, operation, timeout, **kwargs):
        timeouts.append(timeout)
        return original_run(installation, directory, operation, timeout, **kwargs)

    monkeypatch.setattr(controller, "_run", run)
    result = controller.simulate_scenario(b"compiled", [
        {"label": "on", "writes": {"xb": True, "D0": -7}, "reads": ["xb", "D0"], "expect": {"XB": 0, "d0": -7}},
        {"wait_ms": 0},
    ], plc_model="R04CPU")
    assert result.code == "assertion_mismatch" and result.failed_step is None and result.simulation.stopped
    first, second = result.steps
    assert first.values == {"XB": 1, "D0": 65529}
    assert first.label == "on" and not first.passed and second.passed
    assert first.mismatches == {"XB": {"expected": 0, "actual": 1}}
    assert result.completed_writes == ({"XB": 1, "D0": 65529}, {})
    request, = requests()
    assert timeouts == [180]
    assert request["operation"] == "simulate_scenario" and request["expected_cpu"] == "R04"
    assert request["steps"][0] == dict(writes={"XB": 1, "D0": 65529}, reads=["K4X0", "D0"], wait_ms=150)


@pytest.mark.parametrize(("cpu", "expected_cpu"), [
    ("FX5UC", "FX5U"), ("FX5S", "FX5S"), ("FX5UJ", "FX5UJ"), ("R04ENCPU", "R04EN"), ("R08PCPU", "R08P"),
])
def test_scenario_uses_exact_native_cpu_and_readonly_diagnostic_addresses(fake_adapter, cpu, expected_cpu):
    controller, requests = fake_adapter
    controller.simulate_scenario(b"compiled", [{
        "writes": {"X0": 1, "D0": 2}, "reads": ["SD0", "SD203", "SM403"],
        "expect": {"SD0": 0, "SD203": 0, "SM403": 1},
    }], plc_model=cpu)
    request, = requests()
    assert request["expected_cpu"] == expected_cpu
    assert request["steps"][0]["reads"] == ["SD0", "SD203", "K4SM400"]


def test_scenario_inventory_preserves_protected_and_parameter_only_targets():
    from gx3.native_support import PROTECTED_DEFAULT_CPUS, SIMULATOR_CPUS

    assert adapter._SCENARIO_CPUS == SIMULATOR_CPUS and len(SIMULATOR_CPUS) == 21
    for cpu in PROTECTED_DEFAULT_CPUS.union(GX3_PARAMETER_ONLY):
        with pytest.raises(adapter.GxWorks3Error) as error:
            adapter._simulator_cpu(cpu, scenario=True)
        assert error.value.code == ("GX3_PROTECTED" if cpu in PROTECTED_DEFAULT_CPUS else "unsupported_simulator_cpu")


@pytest.mark.parametrize("mode", ["scenario_inactive", "scenario_external", "scenario_cpu_error"])
def test_scenario_preserves_gate_and_runtime_failures(fake_adapter, monkeypatch, mode):
    monkeypatch.setenv("GX3_FAKE_MODE", mode)
    controller, _ = fake_adapter
    result = controller.simulate_scenario(b"compiled", [{}, {"writes": {"D0": 1}}, {}], plc_model="FX5U")
    assert result.status == "failed" and result.simulation.stopped
    if mode == "scenario_cpu_error":
        assert result.code == "simulator_cpu_error" and result.failed_step == 1
        assert len(result.steps) == 2 and not result.steps[1].passed
        assert (result.steps[1].diagnostics.sd0, result.steps[1].diagnostics.sd203) == (0x3400, 2)
        assert result.completed_writes == ({},)
    else:
        assert result.code == "simulation_inactive" and result.worker.call("DeviceWriteOpen") is None
        assert result.failed_step == (1 if mode == "scenario_external" else None)
        assert result.completed_writes == (({},) if mode == "scenario_external" else ())


@pytest.mark.parametrize("cpu, native_cpu", [("FX5U", "FX5U"), ("R04CPU", "R04")])
def test_simulator_decodes_individual_bits_from_native_words(fake_adapter, monkeypatch, cpu, native_cpu):
    controller, requests = fake_adapter
    devices = ["d020", "M10", "M11", "M12", "Y0", "Y1", "SM400", "SM401"]
    sample = controller.read_simulator3_devices(b"compiled", devices, plc_model=cpu)
    assert sample.status == "passed"
    assert sample.simulation.devices == ("D20", *devices[1:])
    assert sample.simulation.values == (100, 1, 0, 1, 1, 0, 1, 0)
    assert requests()[-1]["devices"] == ["D20", "K4M0", "K4Y0", "K4SM400"]
    assert requests()[-1]["expected_cpu"] == native_cpu
    with pytest.raises(adapter.GxWorks3Error, match="unique"):
        controller.read_simulator3_devices(b"compiled", ["d020", "D20"], plc_model=cpu)
    with pytest.raises(adapter.GxWorks3Error, match="in-range"):
        controller.read_simulator3_devices(b"compiled", ["D0.1"], plc_model=cpu)

    monkeypatch.setenv("GX3_FAKE_MODE", "already_running")
    occupied = controller.read_simulator3_devices(b"compiled", ["D20"], plc_model=cpu)
    assert occupied.code == "simulator_already_running"
    assert occupied.simulation.already_running and not occupied.simulation.stopped
    assert occupied.worker.call("ReadDeviceRandom") is None and occupied.worker.call("StopSimulator") is None


def test_gxworks3_identity_covers_51_exact_native_names():
    native_iqr = {"R" + suffix for suffix in (
        "00", "01", "02", "04", "08", "16", "32", "120", "04EN", "08EN", "16EN", "32EN", "120EN",
        *(size + suffix for size in ("08", "16", "32", "120") for suffix in ("P", "PSF", "SF")),
    )}
    expected = {
        "FX5S", "FX5UJ", "FX5U", "R16NC", "L04H", "L08H", "L16H", "L32H",
        *native_iqr, *GX3_PARAMETER_ONLY,
        "MXR-Z500", "MXR500-64", "MXR500-128", "MXR500-256", "MXR300-0", "MXR300-16", "MXR300-32", "MXR300-64",
        "MXF100-8", "MXF100-8-EC", "MXF100-16", "MXF100-16-EC", "MXF100S-0", "MXF100S-8", "MXF100S-16",
    }
    assert len(expected) == 51
    concrete = {gx3_target_identity(name)[1] for name in expected}
    assert len(concrete) == 51 and all(target_platform(name) == "gxworks3" for name in expected)
    assert {cpu for _, cpus in GX3_CPU_GROUPS for cpu in cpus} - concrete == {"FX5UC", "MX-R", "MX-F"}
    assert set(GX3_PARAMETER_ONLY) <= PARAMETER_ONLY
    assert {cpu for cpu in concrete if is_parameter_only(cpu)} == set(GX3_PARAMETER_ONLY)
    assert gx3_native_menu_alias("FX5UC") == ("FX5U", 11, 528)
    assert target_members("FX5UC") == ("FX5UC",)


def test_device_comment_xml_reports_the_installed_version(tmp_path):
    from xml.etree import ElementTree

    xml = tmp_path / "comments.xml"
    adapter._write_device_comment_xml(xml, "FX5U", {"X0": "Start"}, version="1.135.0.1")
    header = ElementTree.parse(xml).find("{*}fileHeader")
    assert header.get("productVersion") == "1.135.0.1"


def test_evidence_does_not_cross_cpu_version_or_operation():
    def operations(cpu, version=GXWORKS3_NATIVE_VERSION, **kwargs):
        return DEFAULT_TARGET_SUPPORT.target(cpu, software_version=version, **kwargs)["operations"]

    assert {op for op, data in operations("FX5U").items() if data["status"] == "verified"} == {
        "create_ladder", "create_st", "create_fbd", "compile", "save", "cold_reopen", "xml_export",
        "import_declarations", "simulation",
    }
    assert operations("R04")["cold_reopen"]["status"] == "verified"
    assert operations("R08CPU")["cold_reopen"]["status"] == "verified"
    assert operations("FX5UC")["compile"]["status"] == "verified"
    assert operations("FX5U", "1.129.0.1")["compile"]["status"] == "unverified"
    fbd = {"create_fbd", "compile", "save", "cold_reopen", "xml_export", "import_declarations"}
    for cpu in ("FX5U", "R04CPU", "FX5UJ", "R04ENCPU"):
        verified = {op for op, row in operations(cpu, "1.130.0.1").items() if row["status"] == "verified"}
        expected = fbd | {"create_ladder", "simulation"} if cpu in {"FX5U", "R04CPU"} else fbd
        assert verified == (expected | {"create_st"} if cpu == "FX5U" else expected)
    assert operations("R08CPU", "1.130.0.1")["create_fbd"]["status"] == "unverified"
    assert operations("R08CPU", "1.130.0.1")["simulation"]["status"] == "unverified"
    assert operations("FX5U", scope="other")["compile"]["status"] == "unverified"
    assert operations("FX5U")["create_unspecified"]["status"] == "unverified"
    assert operations("FX5U")["create_sfc"]["reason"] == "unsupported_headless_sfc"
    for cpu in ("L04HCPU", "R16NCCPU"):
        assert operations(cpu)["create_ladder"]["status"] == "verified"
        assert operations(cpu)["create_st"]["status"] == "unverified"
    for cpu in GX3_PARAMETER_ONLY:
        assert {data["reason"] for data in operations(cpu).values()} == {"parameter_only_target"}
        with pytest.raises(ValueError, match="parameter-only"):
            TargetSupportRegistry([TargetEvidence(cpu, "compile", "verified", "test", GXWORKS3_NATIVE_VERSION, "test")])


@pytest.mark.parametrize("cpu", GX3_PARAMETER_ONLY)
def test_parameter_only_remote_head_rejected_by_public_authoring_and_simulator(tmp_path, cpu):
    from application.gx3_authoring import GX3Authoring

    output = tmp_path / "head.gx3"
    creation = GX3Authoring(None).create_gx3_project(plc_model=cpu, language="ladder", output_path=str(output),
                                                    initial_rungs=[])
    assert creation["status"] == "failed" and creation["code"] == "parameter_only_target"
    assert not output.exists()
    with pytest.raises(adapter.GxWorks3Error) as failure:
        adapter.simulator_device_plan(cpu, ["D0"])
    assert failure.value.code == "parameter_only_target"


@pytest.mark.parametrize("cpu", sorted(adapter.PROTECTED_DEFAULT_CPUS))
def test_native_support_reports_protected_cpu_creation_and_program_boundary(cpu):
    operations = DEFAULT_TARGET_SUPPORT.target(cpu, software_version=GXWORKS3_NATIVE_VERSION)["operations"]
    assert all(operations[f"create_{language}"]["status"] == "verified" for language in ("ladder", "st", "fbd"))
    for operation in ("compile", "cold_reopen", "import_declarations", "simulation"):
        assert operations[operation]["status"] == "unsupported"
        assert operations[operation]["reason"] == "GX3_PROTECTED"
    unknown = DEFAULT_TARGET_SUPPORT.target(cpu, software_version="1.135.0.1")["operations"]
    assert unknown["compile"]["status"] == "unverified"
    with pytest.raises(adapter.GxWorks3Error) as failure:
        adapter.simulator_device_plan(cpu, ["D0"])
    assert failure.value.code == "GX3_PROTECTED"
