# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import copy
import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from application import gxw_delivery
from application.jobs import JobManager
from application.proposals import ProposalService
from application.workspace import ConflictError, WorkspaceBusyError, WorkspaceWriterLock, atomic_json
from application.session import ProjectSession as SessionStore


@pytest.fixture
def services(tmp_path):
    store = SessionStore(base_dir=tmp_path / "workspace")
    project = store.create_project("隔离工程")
    lock = WorkspaceWriterLock(store.base_dir, tmp_path / "locks").acquire()
    state = tmp_path / "state"
    try:
        yield store, project, lock, state
    finally:
        lock.release()


def _bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_atomic_record_survives_transient_windows_reader_lock(tmp_path, monkeypatch, winerror):
    import storage.session as storage
    path = tmp_path / "project.json"
    atomic_json(path, {"revision": 1})
    original_replace = storage.os.replace
    calls, pauses = [], []

    def replace(source, destination):
        calls.append((source, destination))
        assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 1}
        if len(calls) <= 2:
            error = PermissionError("transient sharing failure")
            error.winerror = winerror
            raise error
        return original_replace(source, destination)

    monkeypatch.setattr(storage.os, "replace", replace)
    monkeypatch.setattr(storage.time, "sleep", pauses.append)
    atomic_json(path, {"revision": 2})
    assert len(calls) == 3 and pauses == [0.01, 0.02]
    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 2}
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize("winerror,attempts", [(32, 5), (None, 1), (87, 1)])
def test_atomic_record_keeps_old_document_when_replace_remains_denied(tmp_path, monkeypatch, winerror, attempts):
    import storage.session as storage
    path = tmp_path / "project.json"
    atomic_json(path, {"revision": 1})
    calls = []

    def replace(source, destination):
        calls.append((source, destination))
        error = PermissionError("persistent denied replacement")
        if winerror is not None:
            error.winerror = winerror
        raise error

    monkeypatch.setattr(storage.os, "replace", replace)
    monkeypatch.setattr(storage.time, "sleep", lambda _: None)
    with pytest.raises(PermissionError):
        atomic_json(path, {"revision": 2})
    assert len(calls) == attempts
    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 1}
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize('winerror', [5, 32, 33])
@pytest.mark.parametrize('record', ['project', 'index', 'operation'])
def test_durable_reads_retry_windows_sharing_without_empty_fallback(tmp_path, monkeypatch, winerror, record):
    import storage.session as storage
    from application.projects import ProjectService
    from application.workspace import read_json
    store = SessionStore(tmp_path / 'workspace')
    project = store.create_project('retained')
    path = (store.project_path(project['id']) if record == 'project' else
            store.index_path if record == 'index' else tmp_path / 'operation.json')
    if record == 'operation':
        atomic_json(path, {'id': 'operation1', 'status': 'running'})
    original = Path.open
    calls, pauses = [], []
    def open_record(self, *args, **kwargs):
        if self == path and (not args or args[0] == 'r'):
            calls.append(self)
            if len(calls) <= 2:
                error = PermissionError('temporary sharing conflict')
                error.winerror = winerror
                raise error
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', open_record)
    monkeypatch.setattr(storage.time, 'sleep', pauses.append)
    if record == 'project':
        assert ProjectService(store.base_dir).raw_project(project['id'])['name'] == 'retained'
    elif record == 'index':
        created = store.create_project('second')
        assert store._load_index()['projects'] == [project['id'], created['id']]
    else:
        assert read_json(path)['status'] == 'running'
    assert pauses == [.01, .02]


@pytest.mark.parametrize('failure', ['denied', 'invalid_json', 'invalid_shape', 'invalid_encoding'])
@pytest.mark.parametrize('operation', ['create', 'delete'])
def test_unreadable_index_aborts_before_project_or_index_changes(tmp_path, monkeypatch, caplog, failure, operation):
    import storage.session as storage
    store = SessionStore(tmp_path / 'workspace')
    project = store.create_project('retained')
    if failure != 'denied':
        store.index_path.write_bytes({'invalid_json': b'{', 'invalid_shape': b'[]', 'invalid_encoding': b'\xff'}[failure])
    original_bytes = _bytes(store.base_dir)
    if failure == 'denied':
        original = Path.open
        def denied(self, *args, **kwargs):
            if self == store.index_path:
                error = PermissionError('persistent sharing conflict')
                error.winerror = 32
                raise error
            return original(self, *args, **kwargs)
        monkeypatch.setattr(Path, 'open', denied)
        monkeypatch.setattr(storage.time, 'sleep', lambda _: None)
    with pytest.raises((PermissionError, ValueError)):
        if operation == 'create':
            store.create_project('must not be created')
        else:
            store.delete_project(project['id'])
    monkeypatch.undo()
    assert _bytes(store.base_dir) == original_bytes
    if failure != 'invalid_shape':
        assert 'Cannot read durable JSON record' in caplog.text


def test_concurrent_index_transactions_across_store_instances_keep_every_project(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    stores = [SessionStore(tmp_path / 'workspace') for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        projects = list(pool.map(lambda i: stores[i % 4].create_project(str(i)), range(32)))
    assert set(stores[0]._load_index()['projects']) == {row['id'] for row in projects}
    assert len(stores[0].list_projects()) == 32


def test_json_reader_waits_for_local_replace_but_not_workspace_operation_lock(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import storage.session as storage
    from application.workspace import read_json
    path = tmp_path / 'operation.json'
    atomic_json(path, {'revision': 1})
    replacing, release, reading = threading.Event(), threading.Event(), threading.Event()
    original = storage.os.replace
    def replace(source, target):
        replacing.set()
        assert release.wait(5)
        original(source, target)
    def read():
        reading.set()
        return read_json(path)
    monkeypatch.setattr(storage.os, 'replace', replace)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = pool.submit(atomic_json, path, {'revision': 2})
        try:
            assert replacing.wait(5)
            reader = pool.submit(read)
            assert reading.wait(5)
            assert not reader.done()
        finally:
            release.set()
        writer.result(timeout=5)
        assert reader.result(timeout=5) == {'revision': 2}


def test_missing_optional_json_still_returns_default(tmp_path):
    marker = object()
    assert SessionStore._read_json(tmp_path / 'missing.json', marker) is marker


def _program():
    from plc.ir import build_plc_ir
    return build_plc_ir({"device_comments": {}, "rungs": [{"rung_id": 1, "debug_note": "启动", "header_element": None,
        "shared_inputs": [], "branches": [{"branch_id": 1, "y_offset_level": 0,
        "inputs": [{"type": "NO", "address": "X0", "label": ""}],
        "outputs": [{"type": "COIL", "address": "Y0", "label": ""}]}]}]},
        plc_model="FX3U", program_name="MAIN", revision=1)


def _base(store, project_id):
    from plc.core import PLCCore
    program = _program()
    version_id, output = store.prepare_version(project_id)
    metadata = store._ir_metadata(program)
    metadata.update(target_mode="ladder", plc_model="FX3U", artifacts=PLCCore().compile_project(program, output)["artifacts"])
    return store.complete_version(project_id, version_id, metadata), program


def test_workspace_lock_owns_process_and_thread_boundary_without_workspace_writes(services, tmp_path):
    store, _, lock, _ = services
    before = _bytes(store.base_dir)
    contender = WorkspaceWriterLock(store.base_dir, tmp_path / "locks")
    assert contender.thread_lock is lock.thread_lock
    with pytest.raises(WorkspaceBusyError):
        contender.acquire()
    code = "from application.workspace import WorkspaceWriterLock; import sys; WorkspaceWriterLock(sys.argv[1],sys.argv[2]).acquire()"
    environment = dict(os.environ, PYTHONPATH=str(Path("src").resolve()))
    result = subprocess.run([sys.executable, "-c", code, str(store.base_dir), str(tmp_path / "locks")],
                            env=environment, capture_output=True, timeout=20)
    assert result.returncode != 0
    assert b"WorkspaceBusyError" in result.stderr
    assert _bytes(store.base_dir) == before
    lock.release()
    contender.acquire().release()


def test_application_state_cannot_be_reused_by_another_workspace(services, tmp_path):
    store, _, lock, state = services
    manager = JobManager(state, lock)
    manager.shutdown()
    before = _bytes(state)
    other_store = SessionStore(base_dir=tmp_path / "other-workspace")
    with WorkspaceWriterLock(other_store.base_dir, tmp_path / "locks") as other_lock:
        with pytest.raises(ConflictError, match="another workspace"):
            JobManager(state, other_lock)
        with pytest.raises(ConflictError, match="another workspace"):
            ProposalService(other_store, state, other_lock)
    assert _bytes(state) == before
    assert str(store.base_dir).encode() not in (state / ".workspace.json").read_bytes()
    # Reopening either service for the original workspace remains valid.
    ProposalService(store, state, lock)
    reopened = JobManager(state, lock)
    reopened.shutdown()


def test_job_snapshot_idempotency_and_reconnection(services):
    store, project, lock, state = services
    before = _bytes(store.base_dir)
    manager = JobManager(state, lock)
    started, finish = threading.Event(), threading.Event()
    snapshot = {"project_id": project["id"], "version_id": "v0001", "requirements": {"text": "original"}}
    seen = []
    def worker(ctx):
        started.set()
        assert finish.wait(10)
        seen.append(ctx.snapshot)
        changed = ctx.snapshot
        changed["requirements"]["text"] = "worker mutation"
        assert ctx.snapshot["requirements"]["text"] == "original"
        ctx.emit("progress", {"progress": 50, "api_key": "private", "_candidate_ir": {"hidden": True}})
        return {"proposal_id": "proposal_fake", "_private": "hidden", "path": "C:/private"}
    try:
        job = manager.submit("generate", snapshot, worker, request_id="same")
        assert started.wait(10)
        running = manager.get(job["id"])
        assert running["revision"] > job["revision"] >= 1
        assert manager.get(job["id"])["revision"] == running["revision"]
        snapshot["requirements"]["text"] = "caller mutation"
        duplicate = manager.submit("generate", {"project_id": project["id"], "version_id": "v0001", "requirements": {"text": "original"}}, worker, request_id="same")
        assert duplicate["id"] == job["id"]
        with pytest.raises(ConflictError):
            manager.submit("generate", snapshot, worker, request_id="same")
        assert "snapshot" not in manager.get(job["id"])
    finally:
        finish.set()
        manager.shutdown()
    assert seen[0]["requirements"]["text"] == "original"
    completed = manager.get(job["id"])
    assert completed["status"] == "completed"
    assert completed["revision"] > running["revision"]
    assert completed["result"] == {"proposal_id": "proposal_fake"}
    events = manager.events(job["id"])
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert all(e["project_id"] == project["id"] and e["version_id"] == "v0001" for e in events)
    assert manager.events(job["id"], events[-2]["sequence"]) == events[-1:]
    assert "private" not in json.dumps(events)
    assert _bytes(store.base_dir) == before


def test_job_cancels_only_at_checkpoint_and_restart_does_not_reexecute(services):
    _, project, lock, state = services
    manager = JobManager(state, lock)
    started, finish = threading.Event(), threading.Event()
    ran = []
    def worker(ctx):
        started.set()
        assert finish.wait(10)
        ctx.checkpoint()
        ran.append("effect")
    job = manager.submit("generate", {"project_id": project["id"]}, worker)
    assert started.wait(10)
    before_cancel = manager.get(job["id"])
    cancelling = manager.cancel(job["id"])
    assert cancelling["status"] == "cancelling"
    assert cancelling["revision"] > before_cancel["revision"]
    assert manager.cancel(job["id"])["revision"] == cancelling["revision"]
    finish.set()
    manager.shutdown()
    assert manager.get(job["id"])["status"] == "cancelled"
    assert not ran
    private = manager._load(job["id"])
    private.update(status="running", cancel_requested=False)
    manager._save(private)
    restored = JobManager(state, lock)
    try:
        assert restored.get(job["id"])["status"] == "interrupted"
        assert restored.events(job["id"])[-1]["event_type"] == "interrupted"
        assert not ran
    finally:
        restored.shutdown()


def test_job_snapshot_refuses_credentials(services):
    _, _, lock, state = services
    manager = JobManager(state, lock)
    try:
        with pytest.raises(ValueError, match="Credentials"):
            manager.submit("generate", {"nested": {"api_key": "secret"}}, lambda ctx: {})
        assert manager.list() == []
    finally:
        manager.shutdown()


def test_job_progress_and_cancel_remain_available_during_engineering_transaction(services):
    _, project, lock, state = services
    manager = JobManager(state, lock)
    started, finish = threading.Event(), threading.Event()
    def worker(ctx):
        with lock.thread_lock:
            started.set()
            assert finish.wait(10)
            ctx.checkpoint()
    job = manager.submit("execution", {"project_id": project["id"]}, worker)
    assert started.wait(10)
    try:
        # The long engineering transaction must not lock out the event stream.
        event = manager.emit(job["id"], "progress", {"text": "现场操作中"})
        assert event["sequence"] > 1
        assert manager.events(job["id"])[-1] == event
        assert manager.cancel(job["id"])["cancel_requested"]
    finally:
        finish.set()
        manager.shutdown()
    assert manager.get(job["id"])["status"] == "cancelled"


def test_proposal_new_ir_acceptance_is_private_single_use_and_local(services):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    before = _bytes(store.base_dir)
    independent = {'source': 'operator_acceptance_file', 'status': 'passed_in_cases'}
    self_check = {'source': 'generator_self_check', 'status': 'mismatch'}
    review = {'status': 'not_established', 'blocking': False, 'findings': [{'network_index': 0}]}
    payload = {"_candidate_ir": _program(), "candidate_id": "candidate_unit",
               '_behavior_result': independent, '_io_example_result': self_check, '_fragment_review': review}
    proposal = service.create("accept_local", project["id"], payload,
                              public_summary={"summary": "new", "api_key": "hidden"}, request_id="new")
    assert _bytes(store.base_dir) == before
    assert "_candidate_ir" not in json.dumps(proposal)
    assert "hidden" not in json.dumps(proposal)
    payload["_candidate_ir"]["revision"] = 5
    assert service.read_private(proposal["id"])["_candidate_ir"]["revision"] == 1
    accepted = service.accept(proposal["id"])
    assert accepted["status"] == "accepted"
    assert service.accept(proposal["id"]) == accepted
    current = store.get_project(project["id"])
    assert len(current["versions"]) == 1
    assert current["active_version_id"] == accepted["result"]["version_id"]
    version = store.get_version(project['id'], accepted['result']['version_id'])
    assert version['behavior_result'] == independent and version['io_example_result'] == self_check
    assert version['fragment_review'] == review
    assert not (store.project_dir(project["id"]) / "GX Works2 Backups").exists()


@pytest.mark.parametrize("change", ["active", "spec", "artifact", "payload"])
def test_proposal_rejects_changed_engineering_inputs_before_version_write(services, change):
    store, project, lock, state = services
    version, program = _base(store, project["id"])
    service = ProposalService(store, state, lock)
    proposal = service.create("accept_local", project["id"], {"_candidate_ir": program}, base_version_id=version["id"])
    if change == "active":
        changed = store.get_project(project["id"])
        changed["active_version_id"] = None
        store.save_project(changed)
    elif change == "spec":
        changed = store.get_project(project["id"])
        changed["confirmed_spec"] = {"project_goal": "changed"}
        store.save_project(changed)
    elif change == "artifact":
        path = store.version_dir(project["id"], version["id"]) / version["artifacts"]["ir"]
        path.write_text("{}", encoding="utf-8")
    else:
        record = service._load(proposal["id"])
        record["private_payload"]["_candidate_ir"]["revision"] = 99
        service._save(record)
    before = _bytes(store.base_dir)
    with pytest.raises(ConflictError):
        service.accept(proposal["id"])
    assert service.get(proposal["id"])["status"] == "conflict"
    assert _bytes(store.base_dir) == before


@pytest.mark.parametrize("filename", [
    "program.ir.json:secret", "C:program.ir.json", "C:/private/program.json",
    "//server/share/program.json", "\\rooted.json", "/tmp/program.json",
    "../program.json", "nested\\..\\program.json", "absolute_inside",
])
@pytest.mark.parametrize("operation", ["create", "approve"])
def test_proposal_manifest_paths_rejected_before_artifact_hash_reads(services, monkeypatch, filename, operation):
    store, project, lock, state = services
    version, _ = _base(store, project["id"])
    service = ProposalService(store, state, lock)
    proposal = None
    if operation == "approve":
        proposal = service.create("gx_import", project["id"], {"version_id": version["id"]}, base_version_id=version["id"])
    if filename == "absolute_inside":
        filename = str(store.version_dir(project["id"], version["id"]) / version["artifacts"]["ir"])
    changed = store.get_project(project["id"])
    # Put the malicious entry last to verify preflight happens before any hash.
    changed["versions"][0]["artifacts"]["malicious"] = filename
    store.save_project(changed)
    atomic_json(store.version_dir(project["id"], version["id"]) / "version.json", changed["versions"][0])
    before = _bytes(store.base_dir)
    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "read_bytes", lambda *_: pytest.fail("Unsafe manifest must be rejected before artifact reads"))
        blocked.setattr(store, "load_program_ir", lambda *_args, **_kwargs: pytest.fail("Unsafe manifest reached IR loading"))
        if operation == "create":
            with pytest.raises(ValueError, match="Invalid artifact manifest"):
                service.create("gx_import", project["id"], {"version_id": version["id"]}, base_version_id=version["id"])
        else:
            with pytest.raises(ConflictError):
                service.accept(proposal["id"], lambda *_: pytest.fail("Unsafe proposal must not execute"))
            assert service.get(proposal["id"])["status"] == "conflict"
    assert _bytes(store.base_dir) == before


def test_proposal_patch_reuses_core_without_legacy_migration(services):
    from plc.core import PLCCore
    store, project, lock, state = services
    version, program = _base(store, project["id"])
    replacement = copy.deepcopy(program["networks"][0]["ladder"])
    replacement["branches"][0]["inputs"].append({"type": "NC", "address": "X1", "label": ""})
    from plc.ir import canonical_sha256
    candidate = PLCCore().patch_program(program, {"base_revision": 1, "base_ir_sha256": canonical_sha256(program),
        "target_revision": 2, "operations": [{"operation": "modify_network", "network": "N0001", "ladder": replacement}]})
    service = ProposalService(store, state, lock)
    proposal = service.create("accept_local", project["id"], {"_candidate_ir": candidate["candidate_ir"]}, base_version_id=version["id"])
    before = _bytes(store.version_dir(project["id"], version["id"]))
    accepted = service.accept(proposal["id"])
    assert accepted["result"]["version_id"] == "v0002"
    assert _bytes(store.version_dir(project["id"], version["id"])) == before


def test_external_proposal_actions_require_callback_and_never_retry_uncertain_execution(services):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("gx_import", project["id"], {"version_id": None})
    with pytest.raises(ValueError, match="coordinator"):
        service.accept(proposal["id"])
    seen = []
    def uncertain(payload, approval_id):
        assert service.get(approval_id)["status"] == "executing"
        seen.append(approval_id)
        raise RuntimeError("private failure")
    with pytest.raises(RuntimeError):
        service.accept(proposal["id"], uncertain)
    assert service.get(proposal["id"])["status"] == "interrupted"
    with pytest.raises(ConflictError):
        service.accept(proposal["id"], uncertain)
    assert seen == [proposal["id"]]
    record = service._load(proposal["id"])
    record["status"] = "executing"
    service._save(record)
    restarted = ProposalService(store, state, lock)
    assert restarted.get(proposal["id"])["status"] == "interrupted"
    assert "private failure" not in json.dumps(restarted.get(proposal["id"]))


def test_st_artifacts_are_frozen_and_managed(services):
    store, project, lock, state = services
    staging = state / "generation" / "one"
    st_text = "D0 := 1;"
    payload = gxw_delivery.fallback(
        staging, "st", project["plc_model"],
        {"st_text": st_text, "declarations": []}, "Source-only persistence fixture",
    )
    payload["metadata"].update(
        summary="ST candidate",
        behavior_result={"source": "operator_acceptance_file", "status": "passed_in_cases"},
        io_example_result={"source": "generator_self_check", "status": "mismatch"},
    )
    service = ProposalService(store, state, lock)
    proposal = service.create("accept_local", project["id"], payload)
    (staging / payload["artifacts"]["st"]["path"]).write_text("mutated", encoding="utf-8")
    accepted = service.accept(proposal["id"])
    version = store.get_version(project["id"], accepted["result"]["version_id"])
    saved_source = store.version_dir(project["id"], version["id"]) / version["artifacts"]["st"]
    assert saved_source.read_bytes() == st_text.encode("utf-8")
    assert version["summary"] == "ST candidate"
    assert version['behavior_result'] == payload['metadata']['behavior_result']
    assert version['io_example_result'] == payload['metadata']['io_example_result']
    assert "staging_dir" not in json.dumps(accepted)


@pytest.mark.parametrize("bad_path", ["../outside.st", "C:/outside.st", "program.st:stream"])
def test_st_staging_manifest_refuses_path_escape(services, bad_path):
    store, project, lock, state = services
    staging = state / "staging"
    staging.mkdir(parents=True)
    service = ProposalService(store, state, lock)
    before = _bytes(store.base_dir)
    with pytest.raises(ValueError):
        service.create("accept_local", project["id"], {"target_mode": "st", "staging_dir": str(staging),
            "artifacts": {"st": {"path": bad_path, "sha256": "0" * 64}}})
    assert _bytes(store.base_dir) == before
    assert service.list() == []


def test_concurrent_approvals_execute_callback_once(services):
    from concurrent.futures import ThreadPoolExecutor
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("simulation", project["id"], {})
    seen = []
    def execute(payload, proposal_id):
        seen.append(proposal_id)
        return {"status": "completed", "run_id": "run_once"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(service.accept, proposal["id"], execute) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert results[0] == results[1]
    assert seen == [proposal["id"]]


def test_unavailable_execution_is_failed_consumed_and_never_reported_accepted(services):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("simulation", project["id"], {})
    seen = []
    def execute(payload, proposal_id):
        seen.append(proposal_id)
        return {"status": "unavailable", "passed": False}
    result = service.accept(proposal["id"], execute)
    assert result["status"] == "failed"
    assert result["result"] == {"status": "unavailable", "passed": False}
    assert service.accept(proposal["id"], execute) == result
    assert seen == [proposal["id"]]


def test_legacy_base_is_not_migrated_when_previewed_or_accepted(services):
    store, project, lock, state = services
    version, program = _base(store, project["id"])
    legacy = store.get_project(project["id"])
    legacy["versions"][0]["artifacts"].pop("ir")
    store.save_project(legacy)
    atomic_json(store.version_dir(project["id"], version["id"]) / "version.json", legacy["versions"][0])
    old = _bytes(store.version_dir(project["id"], version["id"]))
    service = ProposalService(store, state, lock)
    before = _bytes(store.base_dir)
    proposal = service.create("accept_local", project["id"], {"_candidate_ir": program}, base_version_id=version["id"])
    assert _bytes(store.base_dir) == before
    service.accept(proposal["id"])
    assert _bytes(store.version_dir(project["id"], version["id"])) == old
    assert "ir" not in store.get_version(project["id"], version["id"])["artifacts"]


def test_public_events_keep_full_accepted_text(services):
    _, _, lock, state = services
    manager = JobManager(state, lock)
    accepted = "完整工程分析。" * 5000
    def worker(ctx):
        ctx.emit("content", {"text": accepted})
        return {"analysis_id": "analysis_complete"}
    job = manager.submit("analysis", {}, worker)
    manager.shutdown()
    content = next(e for e in manager.events(job["id"]) if e["event_type"] == "content")
    assert content["payload"]["text"] == accepted


def test_proposal_reject_is_idempotent_and_cannot_be_approved(services):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("debug", project["id"], {})
    rejected = service.reject(proposal["id"])
    assert rejected["status"] == "rejected"
    assert rejected["revision"] > proposal["revision"] >= 1
    assert service.get(proposal["id"]) == rejected
    assert service.reject(proposal["id"]) == rejected
    with pytest.raises(ConflictError):
        service.accept(proposal["id"], lambda *_: {})


def test_headless_application_modules_import_without_qt_models_or_devices(tmp_path):
    code = '''
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'PyQt6','PyQt5','qt_compat','main','api','model_provider','openai','pywinauto','win32com','config','config_manager','credential_store'}:
            raise AssertionError(fullname)
sys.meta_path.insert(0, Block())
import application.workspace, application.events, application.jobs, application.proposals
'''
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(Path("src").resolve())), capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


@pytest.mark.parametrize('fault', ['version', 'project'])
def test_candidate_commit_write_failure_keeps_only_the_completed_base_version(services, monkeypatch, fault):
    store, project, lock, state = services
    base, _ = _base(store, project['id'])
    service = ProposalService(store, state, lock)
    staging = state / 'staging' / 'commit-failure'
    payload = gxw_delivery.fallback(
        staging, 'st', project['plc_model'],
        {'st_text': 'D0 := 1;', 'declarations': []}, 'Source-only persistence fixture',
    )
    payload['metadata']['summary'] = 'candidate commit boundary'
    proposal = service.create('accept_local', project['id'], payload, base_version_id=base['id'])
    before = _bytes(store.base_dir)
    write, writes, version_paths = store._write_json, [], []

    def fail_write(path, value):
        path = Path(path)
        if path.name == 'version.json':
            writes.append('version')
            version_paths.append(path)
            assert store.get_project(project['id'])['active_version_id'] == base['id']
            if fault == 'version':
                raise OSError('injected version save failure')
        return write(path, value)

    save_record = store._save_project_record
    def fail_project(value):
        writes.append('project')
        assert version_paths and version_paths[0].is_file()
        assert json.loads(version_paths[0].read_text(encoding='utf-8'))['id'] == value['active_version_id']
        if fault == 'project':
            raise OSError('injected project save failure')
        return save_record(value)

    monkeypatch.setattr(store, '_write_json', fail_write)
    monkeypatch.setattr(store, '_save_project_record', fail_project)
    with pytest.raises(OSError, match=f'injected {fault} save failure'):
        service.accept(proposal['id'])
    assert writes == (['version'] if fault == 'version' else ['version', 'project'])
    assert _bytes(store.base_dir) == before
    assert store.get_project(project['id'])['active_version_id'] == base['id']
    assert len(store.get_project(project['id'])['versions']) == 1
    assert store.get_version(project['id'], version_paths[0].parent.name) is None
    assert not version_paths[0].parent.exists()
    assert service.get(proposal['id'])['status'] == 'interrupted'
    with pytest.raises(ConflictError):
        service.accept(proposal['id'])


def test_proposal_revision_changes_only_after_successful_persistence(services, monkeypatch):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("debug", project["id"], {})
    original = service.get(proposal["id"])
    with monkeypatch.context() as patch:
        def fail(*_args, **_kwargs):
            raise OSError("storage unavailable")
        patch.setattr("application.proposals.atomic_json", fail)
        with pytest.raises(OSError, match="storage unavailable"):
            service.reject(proposal["id"])
    assert service.get(proposal["id"]) == original
    assert service.reject(proposal["id"])["revision"] == original["revision"] + 1


def test_legacy_proposal_read_has_no_migration_and_next_write_starts_revision(services):
    store, project, lock, state = services
    service = ProposalService(store, state, lock)
    proposal = service.create("debug", project["id"], {})
    path = service.directory / (proposal["id"] + ".json")
    record = json.loads(path.read_text(encoding="utf-8"))
    del record["revision"]
    atomic_json(path, record)
    before = path.read_bytes()
    assert "revision" not in service.get(proposal["id"])
    assert path.read_bytes() == before
    assert service.reject(proposal["id"])["revision"] == 1
