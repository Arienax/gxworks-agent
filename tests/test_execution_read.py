# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native GX read/compare fixtures, with filesystem exports replacing the GUI."""

import threading
import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.execution import GXExecutionCoordinator
from gxworks2.csv_manager import CSVManager
from gxworks2.models import GXWorks2Session
from gxworks2.sync_service import GXWorks2SyncService
from plc.core import PLCCore
from plc.ir import build_plc_ir, ir_to_ladder
from application.session import ProjectSession as SessionStore


def _program(output="Y0"):
    return build_plc_ir({
        "device_comments": {"X0": "启动", output: "运行"},
        "rungs": [{"rung_id": 1, "header_element": None, "shared_inputs": [], "branches": [{
            "branch_id": 1, "y_offset_level": 0,
            "inputs": [{"type": "NO", "address": "X0", "label": ""}],
            "outputs": [{"type": "COIL", "address": output, "label": ""}],
        }]}],
    }, plc_model="FX3U", revision=1)


class FixtureDesktop:
    def __init__(self, directory):
        self.directory = directory
        self.saved = 0
        self.exports = []

    def inspect_project(self, session):
        return {"automation_available": True, "project_open": True, "program_ready": True, "project_name": "Isolated fixture"}

    def export_current_program(self, session, destination):
        self.exports.append(threading.get_ident())
        Path(destination).write_bytes((self.directory / "program.csv").read_bytes())

    def export_current_comments(self, session, destination):
        self.exports.append(threading.get_ident())
        Path(destination).write_bytes((self.directory / "comments.csv").read_bytes())

    def save_project(self, session):
        self.saved += 1
        return {"success": True}


@pytest.fixture
def fixture(tmp_path):
    store = SessionStore(base_dir=tmp_path / "workspace", legacy_dir=tmp_path)
    project = store.create_project("Native read fixture", plc_model="FX3U")
    version_id, directory = store.prepare_version(project["id"])
    program = _program()
    compiled = PLCCore().compile_project(program, directory)
    version = store.complete_version(project["id"], version_id, {
        **store._ir_metadata(program), "target_mode": "ladder", "plc_model": "FX3U", "artifacts": compiled["artifacts"],
    })
    native = tmp_path / "native-gx-export"
    PLCCore().compile_project(_program("Y1"), native)
    desktop = FixtureDesktop(native)
    session = GXWorks2Session(10, 20, "Isolated fixture - GX Works2", executable="GD2.exe", project_open=True, project_name="Isolated fixture", project_state_known=True)
    finder = SimpleNamespace(find_running=lambda: session)
    sync = GXWorks2SyncService(finder, desktop, CSVManager(), tmp_path / "gx-evidence", max_export_attempts=1)
    com_events = []
    com = SimpleNamespace(CoInitialize=lambda: com_events.append(("init", threading.get_ident())), CoUninitialize=lambda: com_events.append(("uninit", threading.get_ident())))
    coordinator = GXExecutionCoordinator(store, resource_lock_path=tmp_path / "gx.lock", com_factory=lambda: com,
        dependencies_factory=lambda operation: {"reader": sync.read_current_snapshot, "inspector": sync.inspect})
    try:
        yield store, project["id"], version, desktop, sync, coordinator, com_events
    finally:
        coordinator.close()


def _files(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_native_read_builds_roundtrip_checked_candidate_without_version_save(fixture):
    store, project_id, version, desktop, sync, coordinator, events = fixture
    before = _files(store.base_dir)
    result = coordinator.submit_read("read_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)
    assert result["status"] == "read", result
    assert result["passed"] is False
    assert result["requires_local_acceptance"] is True
    assert result["_candidate_ir"]["revision"] == 2
    ladder = ir_to_ladder(result["_candidate_ir"])
    assert ladder["rungs"][0]["branches"][0]["outputs"][0]["address"] == "Y001"
    assert result["candidate_metadata"]["source_kind"] == "gxworks2_sync"
    assert "artifacts" not in result["candidate_metadata"]
    assert desktop.saved == 0
    assert result["sync"]["details"]["gx_save"]["attempted"] is False
    assert not sync.baseline_store.state_root.exists()
    assert _files(store.base_dir) == before
    assert [name for name, _ in events] == ["init", "uninit"]
    assert set(desktop.exports) == {events[0][1]}


def test_sync_inspection_returns_three_way_comparison_without_pushing_or_saving(fixture):
    store, project_id, version, desktop, sync, coordinator, events = fixture
    before = _files(store.base_dir)
    result = coordinator.submit_read("inspect_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)
    assert result["status"] == "inspected", result
    assert result["sync"]["status"] == "unbound"
    assert result["sync"]["details"]["diff"]["changed_instruction_count"] > 0
    assert result["sync"]["details"]["baseline_write_enabled"] is False
    assert "_candidate_ir" not in result
    assert result["passed"] is False
    assert desktop.saved == 0
    assert _files(store.base_dir) == before
    assert not sync.baseline_store.state_root.exists()


def test_equal_sync_read_does_not_create_baseline_but_legacy_default_still_does(fixture):
    store, project_id, version, desktop, sync, coordinator, events = fixture
    root = store.version_dir(project_id, version["id"])
    desktop.directory = root
    result = coordinator.submit_read("inspect_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)
    assert result["sync"]["status"] == "synced"
    assert "未写入" in result["sync"]["message"]
    assert not sync.baseline_store.state_root.exists()
    assert desktop.saved == 0
    # The opt-in readonly flags must not alter existing Qt's default behavior.
    original = sync.inspect(root / "program.csv", root / "comments.csv")
    assert original.success is True
    assert desktop.saved == 1
    assert sync.baseline_store.state_root.exists()


def test_empty_project_can_read_native_initial_candidate_without_activation(fixture):
    store, _, _, desktop, sync, coordinator, events = fixture
    empty = store.create_project("Empty read target", plc_model="FX3U")
    before = _files(store.base_dir)
    result = coordinator.submit_read("read_gx", {"project_id": empty["id"], "version_id": None}).result(10)
    assert result["status"] == "read", result
    assert result["_candidate_ir"]["revision"] == 1
    assert result["version_id"] is None
    assert _files(store.base_dir) == before


def test_environment_unavailable_read_is_not_success_or_candidate(fixture):
    store, project_id, version, desktop, sync, coordinator, events = fixture
    sync.finder.find_running = lambda: None
    result = coordinator.submit_read("read_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)
    assert result["status"] == "unavailable"
    assert result["passed"] is False
    assert "_candidate_ir" not in result
    assert desktop.exports == []


def test_read_entry_cannot_be_used_as_approval_shortcut(fixture):
    *_, coordinator, events = fixture
    for operation in ("gx_import", "simulation", "debug", "write_plc"):
        with pytest.raises(ValueError):
            coordinator.submit_read(operation, {})


def test_unverified_native_instruction_is_explicitly_unsupported_not_loosened(fixture):
    store, project_id, version, desktop, sync, coordinator, events = fixture
    path = desktop.directory / "program.csv"
    with path.open(encoding="utf-16", newline="") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    for row in rows[3:]:
        if len(row) > 3 and row[2] == "OUT":
            row[2], row[3] = "FUTURE_VENDOR_OP", "D0 D10"
    with path.open("w", encoding="utf-16", newline="") as stream:
        csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(rows)
    before = _files(store.base_dir)
    result = coordinator.submit_read("read_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)
    assert result["status"] == "unsupported", result
    assert result["error_code"] == "unverified_native_instruction"
    assert result["findings"][0]["opcode"] == "FUTURE_VENDOR_OP"
    assert "_candidate_ir" not in result
    assert result["passed"] is False
    assert _files(store.base_dir) == before


def test_native_read_accepts_an_ordered_export_the_drawing_model_cannot_hold(fixture, tmp_path, monkeypatch):
    """A condition restarting after an output is still a strict CSV import."""
    from gxworks2.csv_manager import GXWORKS2_COMMENT_HEADER, GXWORKS2_HEADER
    store, project_id, version, desktop, sync, coordinator, events = fixture
    rows = [["MAIN"], ["PLC信息:", "FXCPU FX3U/FX3UC"], GXWORKS2_HEADER,
            ["0", "", "LD", "X000", "", "", ""],
            ["1", "", "OUT", "Y000", "", "", ""],
            ["2", "", "ANI", "X001", "", "", ""],
            ["3", "", "OUT", "Y001", "", "", ""],
            ["4", "", "END", "", "", "", ""]]
    with (desktop.directory / "program.csv").open("w", encoding="utf-16", newline="") as stream:
        csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL,
                   lineterminator="\r\n").writerows(rows)
    with (desktop.directory / "comments.csv").open("w", encoding="utf-16", newline="") as stream:
        csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(
            [["COMMENT"], GXWORKS2_COMMENT_HEADER, ["X000", "启动"]])

    before = _files(store.base_dir)
    result = coordinator.submit_read("read_gx", {"project_id": project_id, "version_id": version["id"]}).result(10)

    assert result["status"] == "read", result
    assert result["requires_local_acceptance"] is True
    candidate = result["_candidate_ir"]
    assert candidate["source"]["format"] == "instruction_sequence_v1"
    assert candidate["revision"] == 2
    metadata = result["candidate_metadata"]
    assert metadata["source_format"] == "instruction_sequence_v1"
    assert metadata["st_status"] == "unavailable" and metadata["st_from_ir_sha256"] is None
    assert metadata["preservation"]["status"] == "passed"
    assert metadata["preservation"]["byte_identical"] == {"program": True, "comments": True}
    assert metadata["coverage"]["network_count"] == 1
    assert metadata["coverage"]["graph_preview_status"] == "partial"
    assert desktop.saved == 0
    assert _files(store.base_dir) == before

    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.web.app import create_app

    def no_model():
        pytest.fail("GX read must not open a model")

    service = WorkbenchService(store.base_dir, tmp_path / "state", model_factory=no_model)
    origin = "http://127.0.0.1:8765"
    with TestClient(create_app(service=service, state_dir=service.state_dir, origin=origin), base_url=origin) as client:
        monkeypatch.setattr(service.execution, "_dependencies_factory", lambda _: {"reader": sync.read_current_snapshot})
        monkeypatch.setattr(service.execution, "_com_factory", coordinator._com_factory)
        monkeypatch.setattr(service.execution, "resource_lock_path", tmp_path / "gx.lock")
        submitted = client.post("/api/jobs", headers={"Origin": origin}, json={
            "kind": "gx_read", "project_id": project_id, "version_id": version["id"], "request_id": "ordered-read",
        })
        assert submitted.status_code == 202, submitted.text
        job_id = submitted.json()["id"]
        service.jobs.wait(job_id, timeout=15)
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "completed" and job["result"]["status"] == "read", job
        saved_id = job["result"]["version_id"]
        assert saved_id == store.get_project(project_id)["active_version_id"]
        saved = store.get_version(project_id, saved_id)
        assert saved["delivery"]["actual_format"] == "csv"
        saved_dir = store.version_dir(project_id, saved_id)
        for key, name in (("program_csv", "program.csv"), ("comment_csv", "comments.csv")):
            assert (saved_dir / saved["artifacts"][key]).read_bytes() == (desktop.directory / name).read_bytes()
        preview = client.get(f"/api/projects/{project_id}/versions/{saved_id}/preview")
        assert preview.status_code == 200 and "<svg" in preview.json()["svg"]
        assert desktop.saved == 0

        from application import model_api
        from application.generation_wire import expand_context_document

        monkeypatch.setattr(model_api, "_build_knowledge_context", lambda *args, **kwargs: "")
        monkeypatch.setattr(model_api, "bound_provider_profile", lambda: {})
        baseline = service.projects.tool_context(project_id, saved_id).ladder
        messages, _, _ = model_api._prepare_api_call(
            "修改 X0 的启动条件", "offline", None, "ladder", plc_model="FX3U", is_edit_mode=True,
            confirmed_spec={"summary": "X0 启动输送带"}, current_version_json=baseline, compact_edit=True,
        )
        context = expand_context_document(json.loads(messages[1]["content"]))
        assert context["current_program"]["rungs"] == ir_to_ladder(candidate)["rungs"]
        assert context["current_program"]["device_comments"] == baseline["device_comments"]


def test_read_gx_takes_the_cpu_from_the_export_when_the_project_states_none(fixture):
    """A stored export names its own CPU; the read must not assume FX3U."""
    from gxworks2.csv_manager import GXWORKS2_COMMENT_HEADER, GXWORKS2_HEADER

    store, _project_id, _version, desktop, sync, coordinator, events = fixture
    rows = [["MAIN"], ["PLC信息:", "FXCPU FX3U/FX3UC"], GXWORKS2_HEADER,
            ["0", "", "LD", "X000", "", "", ""],
            ["1", "", "OUT", "Y000", "", "", ""],
            ["2", "", "END", "", "", "", ""]]
    with (desktop.directory / "program.csv").open("w", encoding="utf-16", newline="") as stream:
        csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL,
                   lineterminator="\r\n").writerows(rows)
    with (desktop.directory / "comments.csv").open("w", encoding="utf-16", newline="") as stream:
        csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(
            [["COMMENT"], GXWORKS2_COMMENT_HEADER, ["X000", "启动"]])

    bare = store.create_project("Model from export", plc_model="")
    result = coordinator.submit_read("read_gx",
                                     {"project_id": bare["id"], "version_id": None}).result(10)
    assert result["status"] == "read", result
    # The identity comes from the export's PLC-info line, not a product default;
    # the merged menu option resolves to the member the rest of Core names.
    assert result["_candidate_ir"]["plc"]["cpu"] == "FX3U"
