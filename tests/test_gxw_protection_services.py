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


@pytest.fixture
def upload():
    return encoded(gxw_with_protection(ERROR_CODE))


def encoded(raw):
    return base64.b64encode(raw).decode('ascii')


def directory_state(root):
    return {path.relative_to(root): path.read_bytes() if path.is_file() else None for path in root.rglob('*')}


def test_inspection_rejects_protection_before_registering_a_source(upload):
    inspection = ProgramInspectionService()
    with pytest.raises(GXWProtectionError) as rejected:
        inspection.inspect_gxw_project(data_base64=upload, program=PROGRAM)
    assert rejected.value.code == ERROR_CODE
    assert inspection._sources == {}


def test_gxw_file_service_rejects_inspection_and_import_without_saving(tmp_path, upload):
    workbench = WorkbenchService(tmp_path / 'workspace', tmp_path / 'state', model_factory=lambda: (None, {}))
    workbench.start()
    try:
        before = directory_state(workbench.projects.workspace)
        for operation in (workbench.gxw_files.inspect, workbench.gxw_files.import_project):
            with pytest.raises(GXWProtectionError) as rejected:
                operation(data_base64=upload, program=PROGRAM)
            assert rejected.value.code == ERROR_CODE
            assert workbench.projects.list_projects() == []
            assert workbench.proposals.list() == []
            assert directory_state(workbench.projects.workspace) == before
        assert not (workbench.state_dir / 'gxw_commands').exists()
    finally:
        workbench.close()


@pytest.mark.parametrize('operation', ['inspect_upload', 'read_snapshot', 'libraries_snapshot'])
def test_fbd_snapshot_services_reject_protection(operation):
    raw = gxw_with_protection(ERROR_CODE)
    source = encoded(raw) if operation == 'inspect_upload' else raw
    with pytest.raises(GXWProtectionError) as rejected:
        getattr(fbd, operation)(source)
    assert rejected.value.code == ERROR_CODE


@pytest.mark.parametrize('error_code', [ERROR_CODE, BLOCK_ERROR_CODE, UNKNOWN_ERROR_CODE])
def test_web_reports_protection_without_saving(tmp_path, error_code):
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient
    from integrations.mcp.service_client import ApplicationServiceClient
    from integrations.web.app import create_app

    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    workbench = WorkbenchService(workspace, state, model_factory=lambda: (None, {}))
    origin = 'http://127.0.0.1:8765'
    token = 'protected-gxw-test'
    upload = encoded(gxw_with_protection(error_code))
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


def reject_mcp_upload(adapter, tool, upload, *, error_code=ERROR_CODE, call_id=None, **arguments):
    result = adapter.call_tool(tool, {'data_base64': upload, **arguments}, call_id or tool)
    payload = json.loads(result.content[0].text)
    assert result.is_error and payload['ok'] is False, (tool, payload)
    assert payload['error']['code'] == error_code, (tool, payload)
    assert not {'data', 'proposal_id', 'version_id'} & payload.keys()
    assert adapter.session.inspection._sources == {}


def test_mcp_reports_protection_without_registering_or_saving(tmp_path, upload):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        workbench = session.service
        before = directory_state(session.workspace)

        reject_mcp_upload(adapter, 'inspect_gxw_project', upload, program=PROGRAM)
        reject_mcp_upload(adapter, 'import_gxw_project', upload, program=PROGRAM)
        assert session.project_id is None and session.version_id is None
        assert workbench.projects.list_projects() == []
        assert workbench.proposals.list() == []
        assert directory_state(session.workspace) == before
        assert not (workbench.state_dir / 'gxw_commands').exists()

        result = adapter.call_tool('create_project', {'name': 'FBD import target', 'plc_model': 'FX3U',
                                   'target_mode': 'fbd', 'generation_mode': 'direct'}, 'create-project')
        assert not result.is_error, result.content
        before = directory_state(session.workspace)
        reject_mcp_upload(adapter, 'read_fbd_project', upload, call_id='read-fbd-without-program')
        reject_mcp_upload(adapter, 'read_fbd_project', upload, program=PROGRAM)
        reject_mcp_upload(adapter, 'read_fbd_libraries', upload, include_source=True)
        reject_mcp_upload(adapter, 'create_fbd_candidate', upload, operation='import', program=PROGRAM)
        assert session.version_id is None
        assert workbench.projects.project(session.project_id)['versions'] == []
        assert workbench.proposals.list() == []
        assert directory_state(session.workspace) == before


@pytest.mark.parametrize('mode', ['st', 'sfc'])
def test_mcp_rejects_protected_st_and_sfc_uploads(tmp_path, monkeypatch, upload, mode):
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
        reject_mcp_upload(adapter, f'read_{mode}_project', upload, program=PROGRAM)
        reject_mcp_upload(adapter, f'create_{mode}_candidate', upload, operation='import', program=PROGRAM)
        assert session.version_id is None
        assert session.service.projects.project(session.project_id)['versions'] == []
        assert session.service.proposals.list() == []
        assert directory_state(session.workspace) == before
        assert list(staging.iterdir()) == []


@pytest.mark.parametrize('error_code', [BLOCK_ERROR_CODE, UNKNOWN_ERROR_CODE])
def test_mcp_preserves_block_password_and_unknown_protection_codes(tmp_path, error_code):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        before = directory_state(session.workspace)
        reject_mcp_upload(adapter, 'inspect_gxw_project', encoded(gxw_with_protection(error_code)),
                          error_code=error_code, program=PROGRAM)
        assert session.project_id is None and session.version_id is None
        assert directory_state(session.workspace) == before
