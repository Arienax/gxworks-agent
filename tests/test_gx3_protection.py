# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Require positive evidence before reading or using an existing GX3 project."""
from base64 import b64encode
from collections import OrderedDict
from dataclasses import replace
from io import BytesIO
import json
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zipfile import ZipFile

import py7zr
import pytest

from agent_runtime.tool_errors import ToolPreconditionError
from application.engineering_session import EngineeringSession
from application.gx3_inspection import GX3Inspection
from application.offline_project import inspect_project_container
from application.project_review import review_bytes
from gx3.container import read_container
from gx3.models import GX3ProtectionError
from gxworks3.adapter import CallReceipt, GxWorks3Adapter, GxWorks3Error, WorkerReceipt
from shared import gx3_access
from tests.test_gx3_offline import archive, config


BLOCK = "GX3_BLOCK_PASSWORD_PROTECTED"
UNKNOWN = "GX3_PROTECTION_UNKNOWN"
ENCRYPTED = "GX3_PROTECTED"
METHOD = "GetPOUsLockedByBlockPassword"


def receipt(count):
    calls = (CallReceipt("VendorAuthenticode", 1, 0, None, {}),
             CallReceipt("Project.CoCreateInstance", 1, 0, None, {}),
             CallReceipt("Project.InitializeEX", 1, 0, None, {}),
             CallReceipt("OpenProject", 1, 0, 0, {"read_only": True, "user_interface_mode": 2}),
             CallReceipt(METHOD, 1, 0, 0, {"filter": 0, "count": count}),
             CallReceipt("CloseProject", 1, 0, 0, {}))
    return WorkerReceipt("check_protection", 123, int(bool(count)), 3, BLOCK if count else None, None, calls)


def project():
    return archive({"Config.xml": config(), "not-for-disclosure": b"private contents"})


def unexpected(*args, **kwargs):
    pytest.fail("A refused input reached an operation beyond its protection query")


@pytest.fixture(autouse=True)
def isolate_query(monkeypatch, tmp_path):
    real_query = gx3_access._query
    monkeypatch.setattr("shared.paths.local_data_dir", lambda name="app": tmp_path / name)
    monkeypatch.setattr(gx3_access, "_decisions", OrderedDict())
    monkeypatch.setattr(gx3_access, "_query", unexpected)
    return real_query


@pytest.fixture(params=[BLOCK, UNKNOWN, ENCRYPTED])
def refusal(request, monkeypatch):
    raw = project()
    if request.param == ENCRYPTED:
        # A local header flag must be sufficient, even without a matching directory flag.
        data = bytearray(raw)
        data[6] |= 1
        raw = bytes(data)
    else:
        def query(content):
            assert content == raw
            if request.param == UNKNOWN:
                raise GxWorks3Error("adapter_unavailable", "not-for-disclosure")
            return receipt(2)

        monkeypatch.setattr(gx3_access, "_query", query)
    return request.param, raw


def test_decisions_bind_to_exact_bytes_and_failures_are_retried(monkeypatch):
    first = project()
    second = first.replace(b"synthetic", b"revision2")
    responses = iter([receipt(0), replace(receipt(0), code="timeout"), receipt(1)])
    seen = []

    def query(raw):
        seen.append(raw)
        return next(responses)

    monkeypatch.setattr(gx3_access, "_query", query)
    assert read_container(first).kind == "zip"
    assert gx3_access.locked_pous(first) is False
    assert gx3_access.locked_pous(second) is None
    assert gx3_access.locked_pous(second) is True
    assert gx3_access.locked_pous(second) is True
    assert seen == [first, second, second]


def test_incomplete_or_contradictory_receipts_never_authorize(monkeypatch):
    clear = receipt(0)
    *setup, opened, query, closed = clear.calls

    def sequence(*calls):
        return replace(clear, calls=(*setup, *calls))

    invalid = [
        replace(clear, operation="compile"), replace(clear, exit_code=1), replace(clear, code=BLOCK),
        replace(clear, calls=clear.calls[1:]),
        replace(clear, calls=(replace(setup[0], hresult=1), *clear.calls[1:])),
        sequence(opened, closed), sequence(opened, query),
        sequence(opened, query, query, closed), sequence(query, opened, closed),
        sequence(replace(query, method="GetPOUNames"), opened, query, closed),
        sequence(opened, query, replace(closed, return_code=1)),
        sequence(replace(opened, data={"read_only": False, "user_interface_mode": 2}), query, closed),
        sequence(replace(opened, data={"read_only": True, "user_interface_mode": 1}), query, closed),
        sequence(opened, replace(query, hresult=-1), closed),
        sequence(opened, replace(query, return_code=None), closed),
        sequence(opened, replace(query, data={"count": 0, "filter": 1}), closed),
    ]
    invalid += [sequence(opened, replace(query, data={"filter": 0, "count": count}), closed)
                for count in [None, -1, "0", False, 0.0, 1]]
    for worker in invalid:
        monkeypatch.setattr(gx3_access, "_query", lambda raw: worker)
        assert gx3_access.locked_pous(project()) is None, worker
        assert not gx3_access._decisions


def test_missing_native_installation_stops_without_an_access_decision(isolate_query, monkeypatch):
    monkeypatch.setattr(gx3_access, "_query", isolate_query)
    monkeypatch.setattr("gxworks3.adapter.find_gxworks3", lambda: None)
    monkeypatch.setattr(GxWorks3Adapter, "_run", unexpected)
    with pytest.raises(GX3ProtectionError) as error:
        read_container(project())
    assert error.value.code == UNKNOWN and not gx3_access._decisions


def test_no_extraction_metadata_review_or_registration(refusal, monkeypatch):
    code, raw = refusal
    monkeypatch.setattr(ZipFile, "read", unexpected)
    monkeypatch.setattr("gx3.offline_project.read_metadata", unexpected)
    for read in (read_container, review_bytes):
        with pytest.raises(GX3ProtectionError) as rejected:
            read(raw)
        assert rejected.value.code == code
    summary = inspect_project_container(raw)
    assert summary["code"] == code
    inspection = GX3Inspection(monotonic, 60)
    for value in (inspection.preview(raw), inspection.inspect_gx3_project(data_base64=b64encode(raw).decode())):
        assert value["code"] == code and value["status"] == summary["status"]
        assert value["status"] == ("unreadable" if code == UNKNOWN else "protected")
        assert not value["sources"] and value["gx3_ref"] is None and not value["next_actions"]
        assert "not-for-disclosure" not in json.dumps(value)
    assert not inspection.entries


@pytest.mark.parametrize("password", [None, "test-only"])
def test_seven_zip_before_extraction(monkeypatch, password):
    stream = BytesIO()
    with py7zr.SevenZipFile(stream, "w", password=password) as output:
        output.writestr(config().encode(), "Config.xml")
    if not password:
        monkeypatch.setattr(gx3_access, "_query", lambda raw: receipt(1))
    monkeypatch.setattr(py7zr.SevenZipFile, "extractall", unexpected)
    with pytest.raises(GX3ProtectionError) as rejected:
        read_container(stream.getvalue())
    assert rejected.value.code == (ENCRYPTED if password else BLOCK)


def test_path_cache_cannot_authorize_a_replacement_with_the_same_stat(tmp_path, monkeypatch):
    src = tmp_path / "input.gx3"
    original = project()
    src.write_bytes(original)
    monkeypatch.setattr("application.gx3_inspection._file_identity", lambda path: (1, 2, len(original), 3, 4))
    monkeypatch.setattr(gx3_access, "_query", lambda raw: receipt(int(raw != original)))
    inspection = GX3Inspection(monotonic, 60)
    prior = inspection.load(path=src)
    assert prior.ref in inspection.entries
    src.write_bytes(original.replace(b"synthetic", b"revision2"))
    assert inspection.inspect_gx3_project(path=src)["code"] == BLOCK
    with pytest.raises(ToolPreconditionError) as rejected:
        inspection.project_bytes(prior)
    assert rejected.value.code == "STALE_GX3_REF"
    assert list(inspection.entries) == [prior.ref]


def test_no_native_edit_compile_or_simulation(refusal, tmp_path, monkeypatch):
    code, raw = refusal
    path, output = tmp_path / "in.gx3", tmp_path / "output" / "out.gx3"
    path.write_bytes(raw)
    adapter = GxWorks3Adapter()
    monkeypatch.setattr(adapter, "_installation", unexpected)
    for run in (lambda: adapter.compile_and_reopen_gx3(path, save_output_path=output),
                lambda: adapter.read_simulator3_devices(raw, ["D0"], plc_model="FX5U"),
                lambda: adapter.simulate_scenario(raw, [{"reads": ["D0"]}], plc_model="FX5U")):
        with pytest.raises(GxWorks3Error) as rejected:
            run()
        assert rejected.value.code == code
    assert path.read_bytes() == raw and not output.parent.exists()


def test_offline_writes_and_parameter_tools_refuse_the_entire_file(tmp_path, refusal):
    from application import bus_motion
    from gx3.writer import edit_device_comments

    code, raw = refusal
    src, output = tmp_path / "source.gx3", tmp_path / "copies" / "out.gx3"
    src.write_bytes(raw)
    for run in (lambda: edit_device_comments(raw, {"D0": "test"}),
                lambda: bus_motion.audit_plc_communication(projects=[{"id": "PLC", "path": src}],
                                                           include_sources=False),
                lambda: bus_motion.rewrite_plc_ethernet(path=src, output_path=output, ip="192.0.2.60"),
                lambda: bus_motion.inspect_motion_project(path=src),
                lambda: bus_motion.rewrite_gx3_axis_parameters(path=src, output_path=output, axis=1,
                                                               speed_limit=200000)):
        with pytest.raises(GX3ProtectionError) as rejected:
            run()
        assert rejected.value.code == code
    assert src.read_bytes() == raw and not output.parent.exists()


def test_active_editor_refuses_without_desktop_access(tmp_path, refusal, monkeypatch):
    from gxworks3.live import GX3LiveError, read_active_st, replace_active_st

    code, raw = refusal
    path = tmp_path / "saved.gx3"
    path.write_bytes(raw)
    monkeypatch.setattr("gxworks3.live_windows._windows", unexpected)
    args = dict(process_id=123, project_path=path, program="MAIN")
    for run in (lambda: read_active_st(**args), lambda: replace_active_st(**args, old="X0", new="X1")):
        with pytest.raises(GX3LiveError) as rejected:
            run()
        assert rejected.value.code == code and rejected.value.edit_dispatched is False
    assert path.read_bytes() == raw


@pytest.mark.parametrize("count", [None, 1])
def test_protected_blank_exception_does_not_publish_blocked_or_unknown_files(tmp_path, monkeypatch, count):
    from application.gx3_authoring import GX3Authoring
    from gx3.native_support import PROTECTED_DEFAULT_CPUS
    from gxworks3.adapter import CreateReceipt

    def create(self, cpu, language, destination):
        destination.write_bytes(project())
        return CreateReceipt("passed", None, cpu, language)

    monkeypatch.setattr(GxWorks3Adapter, "create_gx3_project", create)
    monkeypatch.setattr(gx3_access, "_query", lambda raw: receipt(count))
    inspection = GX3Inspection(monotonic, 60)
    output = tmp_path / "target.gx3"
    with pytest.raises(ToolPreconditionError) as rejected:
        GX3Authoring(inspection).create_gx3_project(
            plc_model=sorted(PROTECTED_DEFAULT_CPUS)[0], language="st", output_path=str(output))
    assert rejected.value.code == (BLOCK if count else UNKNOWN)
    assert not inspection.entries and not output.exists()


@pytest.mark.parametrize("compact", [False, True], ids=["direct", "compact"])
def test_mcp_denials_precede_reads_writes_and_compile_requests(tmp_path, refusal, compact, monkeypatch):
    pytest.importorskip("mcp")
    from integrations.mcp.discovery import APPLY, READ, DiscoveryAdapter
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    code, raw = refusal
    src = tmp_path / "source.gx3"
    src.write_bytes(raw)
    output = tmp_path / "out" / "result.gx3"
    monkeypatch.setattr(GxWorks3Adapter, "_run", unexpected)
    with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        if compact:
            adapter = DiscoveryAdapter(adapter, mode="local")

        def call(name, route, **arguments):
            command = {"name": name, "arguments": arguments}
            call_id = name + "-" + next(iter(arguments))
            response = (adapter.call_tool(route, command, call_id) if compact else
                        adapter.call_tool(name, arguments, call_id))
            body = json.loads(response.content[0].text)
            assert "not-for-disclosure" not in json.dumps(body)
            if name == "inspect_gx3_project":
                assert body["ok"] and not response.is_error, body
                assert body["data"]["code"] == code
                assert body["data"]["gx3_ref"] is None and not body["data"]["sources"]
                assert not body["data"]["next_actions"]
            else:
                assert response.is_error and not body["ok"] and body["error"]["code"] == code, (name, body)
                assert not body["error"].get("next_actions") and "data" not in body

        path = str(src)
        call("inspect_gx3_project", READ, path=path)
        call("inspect_gx3_project", READ, data_base64=b64encode(raw).decode())
        call("read_gx3_source", READ, path=path, source="MAIN")
        call("trace_gx3_device", READ, path=path, device="D0")
        call("lint_gx3_project", READ, path=path)
        call("read_gx3_simulator_devices", READ, path=path, devices=["D0"])
        call("run_gx3_simulator_scenario", APPLY, path=path, steps=[{"reads": ["D0"]}])
        call("validate_gx3_st", READ, path=path, plc_model="FX5U", st_text="D0 := 1;")
        call("export_project_review", APPLY, path=path, output_dir=str(output.parent))
        call("edit_gx3_project", APPLY, path=path, output_path=str(output), st_edits=[{"st_text": "D0 := 1;"}])
        call("compile_gx3_project", APPLY, path=path, save_output_path=str(output), request_key="blocked")
        assert not session.inspection.gx3.entries
        assert session.inspection.gx3_authoring.compile_requests.lookup("blocked") is None
        assert not session.service.projects.list_projects()
        assert session.service.proposals is None or not session.service.proposals.list()
        assert not output.parent.exists() and src.read_bytes() == raw


def test_web_and_loopback_preserve_refusal(tmp_path, refusal):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.mcp.service_client import ApplicationServiceClient
    from integrations.web.app import create_app

    code, raw = refusal
    path = tmp_path / "input.gx3"
    path.write_bytes(raw)
    origin, token = "http://127.0.0.1:8765", "test-only-token"
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    service = WorkbenchService(workspace, state, model_factory=lambda: (None, {}))
    app = create_app(workspace, state_dir=state, origin=origin, agent_token=token, service=service)
    with TestClient(app, base_url=origin, headers={"Origin": origin, "Authorization": f"Bearer {token}"}) as client:
        current = service.create_project(name="Empty", target_mode="st")
        command = dict(name="read_gx3_source", arguments={"path": str(path), "source": "MAIN"},
                       project_id=current["id"], call_id="web-read")
        response = client.post("/api/agent/tools/call", json=command)
        assert response.status_code == 403, response.text
        assert response.json()["error"]["code"] == code and "not-for-disclosure" not in response.text

        class Opener:
            def open(self, request, timeout):
                result = client.post(urlsplit(request.full_url).path, content=request.data, headers=request.headers)
                assert result.status_code == 403
                raise HTTPError(request.full_url, result.status_code, result.reason_phrase,
                                result.headers, BytesIO(result.content))

        remote = ApplicationServiceClient(origin, token, opener=Opener())
        result = remote.call_tool(command["name"], command["arguments"], "loopback-read", project_id=current["id"])
        assert result.is_error and not result.data["ok"] and result.data["error"]["code"] == code
        assert not service.projects.project(current["id"])["versions"]
        assert not service.proposals.list() and path.read_bytes() == raw
