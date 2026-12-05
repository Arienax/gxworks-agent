# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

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
    trace = tmp_path / "trace.ndjson"
    monkeypatch.setenv("GX3_FAKE_TRACE", str(trace))
    monkeypatch.delenv("GX3_FAKE_MODE", raising=False)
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
        executable=sys.executable, installation=installation, cache_directory=tmp_path / "cache",
    )

    def requests():
        return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.exists() else []

    return controller, requests


def test_windows_paths_are_absolute_and_use_backslashes():
    assert adapter._windows_path("D:/work/another/../input.gx3") == r"D:\work\input.gx3"
    assert adapter._windows_path("//server/share/folder/output.xml") == r"\\server\share\folder\output.xml"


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
        "ReadDeviceRandom", "StopSimulator", "CloseProject",
    ]
    assert source.read_bytes() == b"compiled"
    source.write_bytes(b"uncompiled")
    rejected = controller.read_simulator3_devices(source, ["D0"])
    assert rejected.code == "uncompiled_project"
    assert rejected.worker.call("StartSimulator") is None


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


def test_evidence_does_not_cross_cpu_version_or_operation():
    def operations(cpu, version=GXWORKS3_NATIVE_VERSION, **kwargs):
        return DEFAULT_TARGET_SUPPORT.target(cpu, software_version=version, **kwargs)["operations"]

    assert {op for op, data in operations("FX5U").items() if data["status"] == "verified"} == {
        "create_ladder", "create_st", "create_fbd", "compile", "save", "cold_reopen", "xml_export", "simulation",
    }
    assert operations("R04")["cold_reopen"]["status"] == "verified"
    assert operations("R08CPU")["cold_reopen"]["status"] == "unverified"
    assert operations("FX5UC")["compile"]["status"] == "unverified"
    assert operations("FX5U", "1.129.0.1")["compile"]["status"] == "unverified"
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
