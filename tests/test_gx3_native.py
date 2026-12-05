# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Opt-in GX3 edits, isolated native rebuild and independently reopened output."""
import os

import pytest

from gx3.offline_project import read_gx3_project
from gx3.writer import edit_device_comments, edit_inline_st_source, edit_st_source
from gxworks3.adapter import GxWorks3Adapter, compile_and_reopen_gx3
from gxworks3.finder import find_gxworks3
from tests.test_gxworks3_native import _gxworks3_processes
from tools.offline_inputs import private_path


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
