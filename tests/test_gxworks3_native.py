# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Opt-in acceptance against a local GX Works3 installation and external inputs."""

import os
from pathlib import Path
import subprocess
import time

import pytest

from gxworks3.adapter import GxWorks3Adapter
from gxworks3.finder import find_gxworks3
from plc.target_identity import gx3_target_identity
from tools.offline_inputs import private_path


def _gxworks3_processes(installation):
    names = {"gxw3", "gxsimulator3"}
    names.update(path.stem.casefold() for path in (installation.root / "GXSimulator3").rglob("*.exe"))
    listing = subprocess.check_output(["tasklist.exe", "/FO", "CSV", "/NH"], text=True, errors="replace")
    return [line for line in listing.splitlines()
            if Path(line.split('","', 1)[0].lstrip('"')).stem.casefold() in names]


@pytest.mark.skipif(
    os.name != "nt" or os.environ.get("GXWORKS3_LIVE_TEST") != "1",
    reason="enable with GXWORKS3_LIVE_TEST=1 on Windows",
)
def test_native_gxworks3_catalog_create_compile_reopen_and_simulate(tmp_path):
    installation = find_gxworks3()
    if installation is None:
        pytest.skip("GX Works3 is unavailable")
    if installation.executable_version != "1.128.0.1":
        pytest.skip("these expected native receipts are scoped to GX Works3 1.128.0.1")
    inputs = {
        "R04CPU": private_path("research/fixtures/gx3/r04cpu_uncompiled_dirty.gx3"),
        "FX5U": private_path("research/fixtures/gx3/fx5u_st_uncompiled_dirty.gx3"),
    }
    if not all(path.is_file() for path in inputs.values()):
        pytest.skip("external GX Works3 inputs are unavailable")
    assert not _gxworks3_processes(installation), "Close any GX Works3 or Simulator3 sessions before this test."
    adapter = GxWorks3Adapter(installation=installation, cache_directory=tmp_path / "catalog")
    try:
        catalog = adapter.fetch_native_catalog()
        assert (len(catalog.series), len(catalog.cpus), catalog.cache_hit) == (5, 51, False)
        assert all(gx3_target_identity(row.name) is not None for row in catalog.cpus)
        assert adapter.fetch_native_catalog().cache_hit
        for cpu, language in (("FX5U", "st"), ("R04CPU", "ladder")):
            created = adapter.create_gx3_project(cpu, language, tmp_path / f"{cpu}-new.gx3")
            assert created.status == "passed", created
            assert created.save.artifact.bytes > 0
        for cpu, source in inputs.items():
            original = source.read_bytes()
            compiled = tmp_path / f"{cpu}-compiled.gx3"
            result = adapter.compile_and_reopen_gx3(source, save_output_path=compiled, export_xml=True)
            assert result.status == "passed", result
            assert (result.compile.compiled_before, result.compile.compiled_after, result.cold_reopen.compiled) == (False, True, True)
            assert gx3_target_identity(result.cold_reopen.cpu)[1] == cpu
            assert "ProgPou" in result.cold_reopen.pous
            assert result.worker.pid != result.cold_reopen.worker.pid
            assert result.save.artifact.path == compiled
            assert result.xml_export.compile.root and result.xml_export.cold_reopen.root
            assert source.read_bytes() == original
        sample = adapter.read_simulator3_devices(tmp_path / "FX5U-compiled.gx3", ["D0", "D10"])
        assert sample.status == "passed", sample
        assert sample.simulation.devices == ("D0", "D10")
        assert sample.simulation.values == (0, 0)
        assert sample.simulation.stopped
    finally:
        deadline = time.monotonic() + 10
        while (remaining := _gxworks3_processes(installation)) and time.monotonic() < deadline:
            time.sleep(0.5)
        assert not remaining, remaining
