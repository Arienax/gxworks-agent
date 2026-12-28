# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Inspect the ten externally held official GX3 samples when available."""
import json

import pytest

from application.offline_project import inspect_project_container
from gx3.analysis import build_gx3_xref, diff_gx3_projects, trace_gx3_device
from gx3.offline_project import read_gx3_project
from tools.offline_inputs import private_path


pytestmark = pytest.mark.private_materials


_SAMPLE_ROOT = private_path("research/fixtures/gx3")


@pytest.fixture
def official_samples():
    manifest = _SAMPLE_ROOT / "manifest.json"
    if not manifest.is_file():
        pytest.skip("private official GX3 samples are unavailable")
    records = json.loads(manifest.read_text(encoding="utf-8-sig"))["fixtures"]
    paths = {record["name"]: _SAMPLE_ROOT / record["name"] for record in records}
    if not all(path.is_file() for path in paths.values()):
        pytest.skip("one or more of the private official GX3 samples are unavailable")
    return records, paths


def test_manifest_samples_and_gx3_dispatch(official_samples):
    records, paths = official_samples
    assert len(records) == 10
    outcomes = {}
    for row in records:
        path = paths[row["name"]]
        outcomes[path.name] = inspect_project_container(path.read_bytes(), filename=path)
        if path.name.endswith("_password_protected.gx3"):
            assert outcomes[path.name]["status"] == "protected"
        else:
            assert outcomes[path.name]["status"] == "inspected"
            assert outcomes[path.name]["cpu"] == row["cpu"]
    assert outcomes["l04hcpu_ld_basic.gx3"]["metadata"]["hardware"] is None
    assert len(outcomes["r04cpu_uncompiled_dirty.gx3"]["dirty_rungs"]) == 2
    assert len(outcomes["fx5u_st_strict.gx3"]["sources"]) == 3
    assert outcomes["fx5u_fbd_ld_empty.gx3"]["analysis_state"]["status"] == "partial"
    print("GX3 manifest: 9 inspected, 1 protected")


def test_official_ld_dirty_exact_differences(official_samples):
    _, paths = official_samples
    before = read_gx3_project(paths["r04cpu_mixed_core.gx3"])
    after = read_gx3_project(paths["r04cpu_uncompiled_dirty.gx3"])
    diff = diff_gx3_projects(before, after)["sections"]
    changed_operands = [op for row in diff["ladder"]["changes"] for op in row["operands"]]
    assert [(op["before"], op["after"]) for op in changed_operands] == [("X1F", "X1E")]
    assert len(diff["ladder"]["changes"]) == 2
    change, = diff["inline_st"]["changes"]
    assert "-D20 := 200;" in change["lines"] and "+D20 := 100;" in change["lines"]
    assert before["metadata"]["hardware"][0]["ObjectName"] == "R04CPU"
    assert diff["hardware"]["status"] == "same"
    trace = trace_gx3_device(before, "Y10")
    assert trace["writers"][0]["enable_paths"][0]["condition"]["contacts"][0]["device"] == "X1F"


def test_official_strict_st_labels_memory_and_inline(official_samples):
    _, paths = official_samples
    st = read_gx3_project(paths["fx5u_st_strict.gx3"])
    assert {item["kind"] for item in st["sources"]} == {"PROGRAM", "FUNCTION_BLOCK", "FUNCTION"}
    assert all(item["analysis_state"].status == "checked" for item in st["sources"])
    assert st["compile_state"] == "unconfirmed_offline"
    groups = st["labels"]["groups"]
    rows = {r["name"]: r for group in groups.values() for r in group["rows"]}
    assert rows["Acc"]["class"] == "VAR_IN_OUT"
    assert rows["Motor1"]["type"] == "ST_Motor"
    assert groups[rows["Motor1"]["related_labels"][0]]["scope"] == "struct"
    assert [d["count"] for d in rows["Buf"]["dimensions"]] == [2, 2, 2]
    refs = build_gx3_xref(st)["devices"]
    assert any(ref["access"] == "allocation" for ref in refs["D100"])
    assert any(ref["access"] == "allocation" for ref in refs["M100"])
    assert [ref["value"] for ref in refs["D10"] if ref["access"] == "initial_value"] == [1234]
    assert [ref["value"] for ref in refs["M10"] if ref["access"] == "initial_value"] == [1]
    dirty_st = read_gx3_project(paths["fx5u_st_uncompiled_dirty.gx3"])
    sections = diff_gx3_projects(st, dirty_st)["sections"]
    assert sections["compile_state"]["status"] == "unreadable"
    assert len(sections["st"]["changes"]) == 1
    inline = read_gx3_project(paths["fx5u_ld_inline_st.gx3"])
    rows = [row for pou in inline["sources"] for row in pou["inline_st"].values()]
    assert rows and all(row["ast"] for row in rows)
    refs = build_gx3_xref(inline)["references"]
    outputs = [ref["device"] for ref in refs
               if ref["language"] == "Inline ST" and ref["access"] == "write" and ref["device"]]
    assert outputs
    paths = trace_gx3_device(inline, outputs[0])["writers"][0]["enable_paths"]
    assert paths[0]["condition"]["contacts"][0]["device"] == "X0"


def test_gx3_sample_review_preserves_source_changes_and_protection(official_samples):
    from application.project_review import compare_reviews, review_path
    from gx3.models import GX3ProtectionError

    records, paths = official_samples
    exported = {}
    for item in records:
        path = paths[item['name']]
        if path.name.endswith('_password_protected.gx3'):
            with pytest.raises(GX3ProtectionError):
                review_path(path)
            continue
        review = review_path(path)
        assert review.cpu == item['cpu'] and review.archive() == review_path(path).archive()
        exported[path.name] = review
    for a, b, kinds in [('r04cpu_mixed_core', 'r04cpu_uncompiled_dirty', {'ladder', 'inline_st'}),
                        ('fx5u_st_strict', 'fx5u_st_uncompiled_dirty', {'st'})]:
        delta = compare_reviews(exported[a + '.gx3'], exported[b + '.gx3'])
        assert {change['kind'] for change in delta['changes']} == kinds, delta
