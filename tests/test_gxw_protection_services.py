# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Protected GXW data is refused by the shared service, Web, and MCP."""

import base64
import io
import json
import struct
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest

from application import fbd
from application.engineering_session import EngineeringSession
from application.program_inspection import ProgramInspectionService
from application.workbench import WorkbenchService
from gxw.container_writer import replace_project_stream, validate_cfb_streams
from gxw.object_model import default_baseline
from gxw.project_metadata import project_stream_mapping
from gxw.protection import GXWProtectionError


ERROR_CODE = 'GXW_PROJECT_PROTECTED'
BLOCK_ERROR_CODE = 'GXW_BLOCK_PASSWORD_PROTECTED'
UNKNOWN_ERROR_CODE = 'GXW_PROTECTION_UNKNOWN'
PROGRAM = '1.Program.pou'


def gxw_with_protection(code):
    raw = default_baseline()
    outer = validate_cfb_streams(raw)
    if code == BLOCK_ERROR_CODE:
        hdb = outer['_hdb']
        name = project_stream_mapping(outer)['BlockPassword.bpw']
        metadata = bytearray(validate_cfb_streams(hdb)[name])
        magic, version, count, field = struct.unpack_from('<IIII', metadata)
        assert (magic, version, count, field) == (0xffffffff, 1, 1, 1)
        struct.pack_into('<I', metadata, 12, field | 0x80000000)
        nested = replace_project_stream(hdb, name, bytes(metadata))[0]
        return replace_project_stream(raw, '_hdb', nested)[0]

    metadata = outer['projectlist.xml']
    unprotected = b'<bUserManage>false</bUserManage>'
    assert metadata.count(unprotected) == 1
    marker = {ERROR_CODE: b'true', UNKNOWN_ERROR_CODE: b'invalid'}[code]
    updated = metadata.replace(unprotected, b'<bUserManage>' + marker + b'</bUserManage>')
    return replace_project_stream(raw, 'projectlist.xml', updated)[0]


@pytest.fixture(params=[ERROR_CODE, BLOCK_ERROR_CODE, UNKNOWN_ERROR_CODE])
def error_code(request):
    return request.param


@pytest.fixture
def upload(error_code):
    return encoded(gxw_with_protection(error_code))


def encoded(raw):
    return base64.b64encode(raw).decode('ascii')


def directory_state(root):
    return {path.relative_to(root): path.read_bytes() if path.is_file() else None for path in root.rglob('*')}


def test_inspection_rejects_protection_before_registering_a_source(upload, error_code):
    inspection = ProgramInspectionService()
    with pytest.raises(GXWProtectionError) as rejected:
        inspection.inspect_gxw_project(data_base64=upload, program=PROGRAM)
    assert rejected.value.code == error_code
    assert inspection._sources == {}


def test_gxw_file_service_rejects_inspection_and_import_without_saving(tmp_path, upload, error_code):
    workbench = WorkbenchService(tmp_path / 'workspace', tmp_path / 'state', model_factory=lambda: (None, {}))
    workbench.start()
    try:
        before = directory_state(workbench.projects.workspace)
        for operation in (workbench.gxw_files.inspect, workbench.gxw_files.import_project):
            with pytest.raises(GXWProtectionError) as rejected:
                operation(data_base64=upload, program=PROGRAM)
            assert rejected.value.code == error_code
            assert workbench.projects.list_projects() == []
            assert workbench.proposals.list() == []
            assert directory_state(workbench.projects.workspace) == before
        assert not (workbench.state_dir / 'gxw_commands').exists()
    finally:
        workbench.close()


@pytest.mark.parametrize('operation', ['inspect_upload', 'read_snapshot', 'libraries_snapshot'])
def test_fbd_snapshot_services_reject_protection(operation, error_code):
    raw = gxw_with_protection(error_code)
    source = encoded(raw) if operation == 'inspect_upload' else raw
    with pytest.raises(GXWProtectionError) as rejected:
        getattr(fbd, operation)(source)
    assert rejected.value.code == error_code


def test_web_reports_protection_without_saving(tmp_path, error_code, upload):
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient
    from integrations.mcp.service_client import ApplicationServiceClient
    from integrations.web.app import create_app

    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    workbench = WorkbenchService(workspace, state, model_factory=lambda: (None, {}))
    origin = 'http://127.0.0.1:8765'
    token = 'protected-gxw-test'
    app = create_app(workspace, state_dir=state, origin=origin, agent_token=token, service=workbench)
    with TestClient(app, base_url=origin, headers={'Origin': origin, 'Authorization': f'Bearer {token}'}) as client:
        existing = workbench.create_project(name='FBD import target', target_mode='fbd')
        before = directory_state(workspace)
        source = {'data_base64': upload, 'program': PROGRAM}
        requests = (
            ('/api/gxw/inspect', source),
            ('/api/gxw/import', {**source, 'request_id': 'protected-gxw'}),
            ('/api/fbd/inspect', {'data_base64': upload, 'filename': 'protected.gxw'}),
            ('/api/fbd/proposals', {**source, 'operation': 'import', 'project_id': existing['id'],
                                    'request_id': 'protected-fbd'}),
            ('/api/agent/tools/call', {'name': 'create_fbd_candidate', 'project_id': existing['id'],
                                       'call_id': 'protected-agent-fbd',
                                       'arguments': {**source, 'operation': 'import'}}),
        )
        for path, command in requests:
            response = client.post(path, json=command)
            assert response.status_code == 403, (path, response.text)
            assert response.json()['error']['code'] == error_code
            assert directory_state(workspace) == before
            assert workbench.proposals.list() == []
            assert workbench.projects.project(existing['id'])['versions'] == []

        class Opener:
            def open(self, request, timeout):
                response = client.post(urlsplit(request.full_url).path, content=request.data, headers=request.headers)
                assert response.status_code == 403, response.text
                raise HTTPError(request.full_url, response.status_code, response.reason_phrase,
                                response.headers, io.BytesIO(response.content))

        remote = ApplicationServiceClient(origin, token, opener=Opener())
        result = remote.call_tool('read_fbd_project', source, 'protected-service-read', project_id=existing['id'])
        assert result.is_error and result.data['ok'] is False, result.data
        assert result.data['error']['code'] == error_code, result.data
        assert directory_state(workspace) == before
        assert workbench.proposals.list() == []
        assert not (state / 'gxw_commands').exists()
        assert not (state / 'fbd_commands').exists()


def reject_mcp_input(adapter, tool, error_code, *, call_id=None, **arguments):
    result = adapter.call_tool(tool, arguments, call_id or tool)
    payload = json.loads(result.content[0].text)
    assert result.is_error and payload['ok'] is False, (tool, payload)
    assert payload['error']['code'] == error_code, (tool, payload)
    assert not payload['error'].get('next_actions')
    assert not {'data', 'source_ref', 'proposal_id', 'version_id'} & payload.keys()
    assert adapter.session.inspection._sources == {}


def test_mcp_reports_protection_without_registering_or_saving(tmp_path, upload, error_code):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        workbench = session.service
        before = directory_state(session.workspace)

        raw = base64.b64decode(upload)
        path = tmp_path / 'protected.gxw'
        path.write_bytes(raw)
        for tool in ('inspect_gxw_project', 'import_gxw_project'):
            for key, value in [('path', str(path)), ('data_base64', upload)]:
                reject_mcp_input(adapter, tool, error_code, call_id=f'{tool}-{key}', program=PROGRAM, **{key: value})
        review = tmp_path / 'review'
        reject_mcp_input(adapter, 'export_project_review', error_code, path=str(path), output_dir=str(review))
        assert not review.exists()
        assert path.read_bytes() == raw
        assert session.project_id is None and session.version_id is None
        assert workbench.projects.list_projects() == []
        assert workbench.proposals.list() == []
        assert directory_state(session.workspace) == before
        assert not (workbench.state_dir / 'gxw_commands').exists()

        result = adapter.call_tool('create_project', {'name': 'FBD import target', 'plc_model': 'FX3U',
                                   'target_mode': 'fbd', 'generation_mode': 'direct'}, 'create-project')
        assert not result.is_error, result.content
        before = directory_state(session.workspace)
        reject_mcp_input(adapter, 'read_fbd_project', error_code, data_base64=upload, call_id='read-fbd-without-program')
        reject_mcp_input(adapter, 'read_fbd_project', error_code, data_base64=upload, program=PROGRAM)
        reject_mcp_input(adapter, 'read_fbd_libraries', error_code, data_base64=upload, include_source=True)
        reject_mcp_input(adapter, 'create_fbd_candidate', error_code, data_base64=upload, operation='import', program=PROGRAM)
        assert session.version_id is None
        assert workbench.projects.project(session.project_id)['versions'] == []
        assert workbench.proposals.list() == []
        assert directory_state(session.workspace) == before


@pytest.mark.parametrize('mode', ['st', 'sfc'])
def test_mcp_rejects_protected_st_and_sfc_uploads(tmp_path, monkeypatch, upload, mode, error_code):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        result = adapter.call_tool('create_project', {'name': f'{mode.upper()} import target',
                                   'plc_model': 'FX3U', 'target_mode': mode,
                                   'generation_mode': 'direct'}, 'create-project')
        assert not result.is_error, result.content
        before = directory_state(session.workspace)
        staging = tmp_path / 'candidate-staging'
        staging.mkdir()
        monkeypatch.setattr(tempfile, 'tempdir', str(staging))
        reject_mcp_input(adapter, f'read_{mode}_project', error_code, data_base64=upload, program=PROGRAM)
        reject_mcp_input(adapter, f'create_{mode}_candidate', error_code, data_base64=upload,
                         operation='import', program=PROGRAM)
        assert session.version_id is None
        assert session.service.projects.project(session.project_id)['versions'] == []
        assert session.service.proposals.list() == []
        assert directory_state(session.workspace) == before
        assert list(staging.iterdir()) == []


def test_protected_project_rejected_before_offline_edit_or_review(error_code):
    from application.offline_project import inspect_project_container
    from application.project_review import review_bytes
    from gxw.offline_edit import edit_offline_project

    raw = gxw_with_protection(error_code)
    for operation in (inspect_project_container, review_bytes, lambda data: edit_offline_project(data, [])):
        with pytest.raises(GXWProtectionError) as rejected:
            operation(raw)
        assert rejected.value.code == error_code


def test_bound_editor_refuses_before_accessing_the_window(tmp_path, error_code, monkeypatch):
    from gxworks2 import live_st
    from gxworks2.live_ladder_ui import LiveLadderWindow

    path = tmp_path / 'saved.gxw'
    raw = gxw_with_protection(error_code)
    path.write_bytes(raw)

    def unexpected(*args, **kwargs):
        pytest.fail('A protected editor reached the desktop')

    monkeypatch.setattr(live_st.NativeEngineeringDriver, 'attach', unexpected)
    ladder = LiveLadderWindow(None, program='MAIN')
    monkeypatch.setattr(ladder, '_frame', unexpected)
    for run in (lambda: live_st.read_st_source(1, path, 'FX3U', 'MAIN'),
                lambda: live_st.edit_st_selection(1, path, 'FX3U', 'MAIN', 'X0', 'X1', prefix='', suffix=''),
                lambda: ladder.inspect_live_ladder_target(None, project_path=path, program_name='MAIN', activate=True)):
        with pytest.raises(GXWProtectionError) as rejected:
            run()
        assert rejected.value.code == error_code
    assert path.read_bytes() == raw
