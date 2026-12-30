# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exercise real GXW container parsing, version creation and language-specific Web views."""
import base64
from functools import lru_cache
from hashlib import md5
from pathlib import Path
import struct
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
import pytest

from application.workbench import WorkbenchService
from gxw.container_writer import replace_project_stream
from gxw.declarations import edit_declarations, parse_declarations, serialize_declarations
from gxw.ladder_program_writer import build_ladder_project
from gxworks2.csv_export import lower_ladder_program
from gxw.offline_project import read_offline_project
from gxw.project_metadata import read_task_source
from gxw.source_header import source_payload_offset
from integrations.web.app import create_app


MAIN = 'POU_01.Program.pou'
SIMPLE_MAIN = 'POU_01.Program.lnb'
ST_FB = 'FB_AlarmLatch.Program.pou'
ST_FUNCTION = 'F_Count.Program.pou'
FBD_FB = r'FB_Graph.Body\Library.lnb'
LANGUAGES = {'ladder': 1, 'st': 193, 'fbd': 208, 'sfc': 240}
KINDS = {'program': 0x1000000, 'function_block': 0x1000002, 'function': 0x1000003}


def words(*values):
    return struct.pack('<' + 'I' * len(values), *values)


def wide(text=''):
    payload = text.encode('utf-16le') + b'\0\0'
    return words(len(payload) // 2) + payload


@lru_cache
def ladder_file():
    ladder = {'rungs': [{'branches': [{'inputs': [{'type': 'NO', 'address': 'X0'}],
                                      'outputs': [{'type': 'COIL', 'address': 'Y0'}]}]}]}
    return build_ladder_project(lower_ladder_program(ladder, plc_model='FX3U'), plc_model='FX3U').data


@lru_cache
def project_file(main_language, companions=(), *, unbound=False, simple=False, task_state='readable'):
    """Reuse the checked-in FX3U container and encode independently framed source bodies."""
    original = Path(__file__).resolve().parents[1].joinpath('src/gxw/templates/fx3u.gxw').read_bytes()
    project = read_offline_project(original)
    directory = ET.fromstring(project.outer['projectdatalist.xml'])
    rows = {row.findtext('iID'): row for row in directory.iter('D_Projectdata')}
    history = ET.fromstring(project.outer['history.xml'])
    history_rows = {row.findtext('iProjectdataID'): row for row in history.iter('D_History')}
    nested = project.outer['_hdb']
    original_pou = project.streams['1.Program.pou']
    prefix = original_pou[:source_payload_offset(original_pou)]
    ladder = read_offline_project(ladder_file())
    ladder_pou = ladder.streams[ladder.select()['source_name']]

    def store(stream_id, value):
        nonlocal nested
        nested, _ = replace_project_stream(nested, stream_id, value)
        history_rows[stream_id].find('iFileSize').text = str(len(value))
        history_rows[stream_id].find('szMD5val').text = base64.b64encode(
            md5(value).digest()).decode('ascii')

    def add_unit(source_id, labels_id, folder, name, logical, language, kind, body, folder_type):
        labels = logical.replace('.Program.pou', '.Labels.lh').replace('.lnb', '.lnl')
        for sid, role, logical_name in ((source_id, 2, logical), (labels_id, 1, labels)):
            for field, value in {'szName': logical_name, 'ucProductType': 1, 'ucReserve': 0,
                                 'ucFolderType': folder_type, 'ucFileType': role, 'uiFolderNo': folder}.items():
                rows[sid].find(field).text = str(value)
            history_rows[sid].find('szProjectdataName').text = logical_name

        if language == 'st':
            text = wide(body) if body is not None else words(2) + b'\x00\xd8\x00\x00'
            size = len(text) + 12
            payload = prefix + b'\xc1' + words(size, size, 0) + text + bytes(28)
        elif language == 'sfc':
            payload = prefix + words(240, 20, 20, 0, 0, 4, 4, 0, 0, 0)
        elif language == 'ladder':
            payload = ladder_pou
        else:
            payload = original_pou
        declaration = prefix + wide(name) + words(KINDS[kind], 0) + wide() + wide('INT' if kind == 'function' else '')
        if language == 'sfc':
            declaration += words(1) + wide() * 6
        declaration += words(0)
        if language == 'st' and kind == 'function_block':
            document = parse_declarations(declaration, logical_name=labels)
            declaration = serialize_declarations(edit_declarations(document, upserts=[
                {'name': 'Flag', 'data_type': 'BOOL', 'class_name': 'VAR'}]))
        store(source_id, payload)
        store(labels_id, declaration)

    main = SIMPLE_MAIN if simple else MAIN
    add_unit('16', '15', 1, 'POU_01', main, main_language, 'program', '',
             8 if main_language == 'sfc' or simple else 7)
    for index, (name, logical, language, kind, text) in enumerate(companions):
        add_unit(str(41 + index * 2), str(42 + index * 2), 20 + index, name, logical, language, kind, text,
                 92 if logical == FBD_FB else 8 if language == 'sfc' else 7)
    task = project.streams['1.tsk']
    layout = read_task_source(task)
    task_rows = [] if unbound else [
        row['raw'].replace(wide('1'), wide('POU_01'), 1) for row in layout['rows']]
    if task_state == 'duplicate':
        task_rows.append(task_rows[0])
    task_data = task[:layout['count_offset']] + words(len(task_rows)) + b''.join(task_rows) + layout['suffix']
    store('13', task_data if task_state != 'unreadable' else task[:layout['count_offset']] + words(0xffffffff))
    if task_state == 'missing':
        rows['13'].find('bScrapFlag').text = 'true'
    raw, _ = replace_project_stream(original, '_hdb', nested)
    raw, _ = replace_project_stream(raw, 'projectdatalist.xml', ET.tostring(directory, encoding='utf-8'))
    raw, _ = replace_project_stream(raw, 'history.xml', ET.tostring(history, encoding='utf-8'))
    return raw


@pytest.fixture
def client(tmp_path):
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    service = WorkbenchService(workspace, state, settings=MagicMock())
    with TestClient(create_app(workspace, state_dir=state, service=service),
                    base_url='http://127.0.0.1:8765') as http:
        http.headers['Origin'] = 'http://127.0.0.1:8765'
        yield http


def upload(raw):
    return {'filename': 'sample.gxw', 'data_base64': base64.b64encode(raw).decode('ascii')}


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def import_file(client, raw, request_id, **binding):
    stored = checked(client.post('/api/gxw/import', json={
        **upload(raw), 'request_id': request_id, **binding}), 201)
    assert stored['status'] == 'accepted' and stored['version_id'], stored
    version = next(row for row in stored['project']['versions'] if row['id'] == stored['version_id'])
    assert version['validation']['gx_compile'] == 'not_run', version['validation']
    response = client.get(f"/api/projects/{stored['project_id']}/versions/{stored['version_id']}/artifacts/gxw")
    assert response.status_code == 200 and response.content == raw
    return {key: stored[key] for key in ('project_id', 'version_id')}


def test_fbd_program_st_fb_and_st_function_switch_and_edit(client):
    raw = project_file('fbd', (
        ('FB_AlarmLatch', ST_FB, 'st', 'function_block', ''),
        ('F_Count', ST_FUNCTION, 'st', 'function', 'F_Count := 1;'),
    ))
    body = upload(raw)
    legacy = checked(client.post('/api/fbd/inspect', json=body))
    assert ST_FB < MAIN and legacy['programs'] == [MAIN]
    inspected = checked(client.post('/api/gxw/inspect', json=body))
    assert inspected['selected_source']['source_name'] == MAIN
    assert {(row['source_name'], row['language'], row['unit_kind']) for row in inspected['programs']} == {
        (MAIN, 'fbd', 'program'), (ST_FB, 'st', 'function_block'), (ST_FUNCTION, 'st', 'function')}
    binding = import_file(client, raw, 'fbd-mixed')
    assert checked(client.get('/api/gxw/source', params=binding))['language'] == 'fbd'
    for name, text in ((ST_FB, ''), (ST_FUNCTION, 'F_Count := 1;')):
        source = checked(client.get('/api/gxw/source', params={**binding, 'program': name}))
        assert source['source_name'] == name and source['model']['st_text'] == text
        if name == ST_FB:
            local = next(table for table in source['declaration_tables'] if table['scope'] == 'local')
            assert local['rows'][0]['name'] == 'Flag'
    editor = checked(client.post('/api/fbd/editor', json={**binding, 'program': MAIN}))
    assert editor['model']['program'] == MAIN and '<svg' in editor['source_svg']
    # Save a source transaction while the active version still projects FBD.
    edited = checked(client.post('/api/gxw/edit', json={
        **binding, 'request_id': 'st-fb-edit', 'program': ST_FB,
        'edits': [{'source_name': ST_FB, 'command': {'st_text': 'Flag := TRUE;'}}],
    }), 201)
    assert edited['base_version_id'] == binding['version_id']
    accepted = checked(client.post(f"/api/proposals/{edited['id']}/decision", json={'decision': 'accept'}))
    changed = {'project_id': binding['project_id'], 'version_id': accepted['proposal']['result']['version_id']}
    content = checked(client.get('/api/gxw/source', params=changed))
    assert content['source_name'] == ST_FB and content['model']['st_text'] == 'Flag := TRUE;'
    preserved = checked(client.get('/api/gxw/source', params={**changed, 'program': MAIN}))
    assert preserved['model'] == checked(client.get('/api/gxw/source', params=binding))['model']


@pytest.mark.parametrize('language', ['st', 'ladder', 'sfc'])
def test_import_existing_project_and_switch_languages(client, language):
    removed = 'Removed.Program.pou'
    start = import_file(client, project_file('fbd', (
        ('Removed', removed, 'st', 'program', 'Counter := 0;'),
    )), 'start-fbd', program=MAIN)
    raw = project_file(language, (
        ('FB_AlarmLatch', ST_FB, 'st', 'function_block', ''),
        ('FB_Graph', FBD_FB, 'fbd', 'function_block', ''),
    ), unbound=language == 'st')
    inspected = checked(client.post('/api/gxw/inspect', json=upload(raw)))
    assert inspected['selected_source']['language'] == language
    saved = import_file(client, raw, f'import-{language}', **start)
    assert saved['project_id'] == start['project_id'] and saved['version_id'] != start['version_id']
    history = checked(client.get(f"/api/projects/{saved['project_id']}/versions/{saved['version_id']}/diff",
                                 params={'base_version_id': start['version_id']}))
    assert (history['kind'], history['before_mode'], history['after_mode']) == ('gxw', 'fbd', language)
    assert history['has_changes'] is True
    changes = {entry['source_name']: entry for entry in history['source_changes']}
    assert (changes[MAIN]['change'], changes[MAIN]['before_language'], changes[MAIN]['after_language']) == (
        'language_changed', 'fbd', language)
    assert changes[removed]['change'] == 'removed'
    assert changes[ST_FB]['change'] == changes[FBD_FB]['change'] == 'added'
    view = checked(client.get('/api/gxw/source', params=saved))
    assert view['source_name'] == MAIN and view['language'] == language
    for logical, kind in ((ST_FB, 'st'), (FBD_FB, 'fbd')):
        extra = checked(client.get('/api/gxw/source', params={**saved, 'program': logical}))
        assert extra['language'] == kind and extra['unit_kind'] == 'function_block'
    legacy = checked(client.post('/api/fbd/inspect', json=upload(raw)))
    assert legacy['programs'] == [FBD_FB]
    editor = checked(client.post('/api/fbd/editor', json={**saved, 'program': FBD_FB}))
    assert editor['model']['program'] == FBD_FB and '<svg' in editor['source_svg']
    if language == 'ladder':
        url = f"/api/projects/{saved['project_id']}/versions/{saved['version_id']}/explorer"
        assert '<svg' in checked(client.get(url, params={'program': MAIN}))['svg']
    elif language == 'sfc':
        assert view['model']['graph']


@pytest.mark.parametrize('language', ['fbd', 'st', 'ladder', 'sfc'])
def test_pure_projects(client, language):
    raw = ladder_file() if language == 'ladder' else project_file(language)
    inspected = checked(client.post('/api/gxw/inspect', json=upload(raw)))
    assert {row['program_kind'] for row in inspected['programs']} == {LANGUAGES[language]}
    binding = import_file(client, raw, f'pure-{language}')
    assert checked(client.get('/api/gxw/source', params=binding))['language'] == language


def test_multiple_programs_simple_source_and_invalid_envelope(client):
    other = 'Second.Program.pou'
    mixed = project_file('st', (('Second', other, 'st', 'program', 'Counter := 1;'),), unbound=True)
    inspected = checked(client.post('/api/gxw/inspect', json=upload(mixed)))
    assert inspected['selected_source'] is None and len(inspected['programs']) == 2
    saved = import_file(client, mixed, 'choose-second', program=other)
    assert checked(client.get('/api/gxw/source', params=saved))['source_name'] == other
    simple = project_file('fbd', simple=True)
    simple_saved = import_file(client, simple, 'simple-lnb')
    assert checked(client.get('/api/gxw/source', params=simple_saved))['source_name'] == SIMPLE_MAIN
    unsupported_envelope, _ = replace_project_stream(simple, 'Project.gd2', b'unsupported envelope')
    assert checked(client.post('/api/gxw/inspect', json=upload(unsupported_envelope)))['integrity']['supported'] is False
    assert client.post('/api/gxw/import', json={**upload(unsupported_envelope), 'request_id': 'unsupported'}).status_code == 400
    assert client.post('/api/gxw/inspect', json=upload(b'invalid')).status_code == 400



def test_st_version_can_open_ladder_and_sfc_programs(client):
    ladder = 'Ladder.Program.pou'
    sfc = 'Sequence.Program.pou'
    raw = project_file('st', (
        ('Ladder', ladder, 'ladder', 'program', ''),
        ('Sequence', sfc, 'sfc', 'program', ''),
    ))
    stored = import_file(client, raw, 'st-with-ladder-and-sfc', program=MAIN)
    assert checked(client.get('/api/gxw/source', params=stored))['language'] == 'st'
    for logical, language in ((ladder, 'ladder'), (sfc, 'sfc'), (MAIN, 'st')):
        view = checked(client.get('/api/gxw/source', params={**stored, 'program': logical}))
        assert view['language'] == language and view['source_name'] == logical
    url = f"/api/projects/{stored['project_id']}/versions/{stored['version_id']}/explorer"
    assert '<svg' in checked(client.get(url, params={'program': ladder}))['svg']


def test_opaque_st_sibling_does_not_block_readable_st_source(client):
    opaque = 'Opaque.Program.pou'
    raw = project_file('st', (('Opaque', opaque, 'st', 'program', None),))
    inspected = checked(client.post('/api/gxw/inspect', json=upload(raw)))
    assert inspected['selected_source'] is None
    checked(client.post('/api/gxw/import', json={**upload(raw), 'request_id': 'ambiguous-program'}), 400)
    rejected = next(row for row in inspected['programs'] if row['source_name'] == opaque)
    assert not rejected['readable'] and 'UTF-16' in rejected['reason']
    stored = import_file(client, raw, 'readable-st', program=MAIN)
    assert checked(client.get('/api/gxw/source', params=stored))['model']['st_text'] == ''
    failure = checked(client.get('/api/gxw/source', params={**stored, 'program': opaque}), 400)
    assert failure['error']['code'] == 'invalid_gxw'


@pytest.mark.parametrize('task_state,unbound,expected', [
    ('duplicate', False, 'ambiguous'),
    ('unreadable', False, 'unverified'),
    ('missing', False, 'unverified'),
    ('readable', True, 'unassigned'),
    ('readable', False, 'source_bound'),
])
def test_st_task_membership_reports_saved_evidence(client, task_state, unbound, expected):
    raw = project_file('st', task_state=task_state, unbound=unbound)
    imported = checked(client.post('/api/gxw/import', json={**upload(raw), 'request_id': expected}), 201)
    binding = {key: imported[key] for key in ('project_id', 'version_id')}
    version = next(v for v in imported['project']['versions'] if v['id'] == binding['version_id'])
    assert version['validation']['task_membership'] == expected
    view = checked(client.get('/api/gxw/source', params=binding))
    assert view['model']['st_text'] == ''
    if expected in {'ambiguous', 'unverified'}:
        result = checked(client.post('/api/gxw/edit', json={
            **binding, 'request_id': 'blocked-edit', 'program': MAIN,
            'edits': [{'source_name': MAIN, 'command': {'st_text': 'Flag := TRUE;'}}],
        }), 400)
        assert 'task membership is ' + expected in result['error']['message']


@pytest.mark.parametrize('code', ['GXW_PROJECT_PROTECTED', 'GXW_BLOCK_PASSWORD_PROTECTED', 'GXW_PROTECTION_UNKNOWN'])
def test_gxw_protection_survives_mixed_source_web_routes(client, code, tmp_path):
    from types import SimpleNamespace
    from application.dsh_jobs import ToolBridge
    from tests.test_gxw_protection_services import gxw_with_protection

    protected = gxw_with_protection(code)
    workspace_id = checked(client.get('/api/workspace'))['workspace_id']
    for route, arguments in (
        ('/api/gxw/inspect', {'workspace_id': workspace_id}),
        ('/api/gxw/import', {'request_id': 'protected-import', 'workspace_id': workspace_id}),
        ('/api/gxw/import', {'request_id': 'protected-stale', 'workspace_id': '0' * 16}),
    ):
        result = checked(client.post(route, json={**upload(protected), **arguments}), 403)
        assert result['error']['code'] == code

    stored = import_file(client, project_file('st'), 'replace-with-protected', workspace_id=workspace_id)
    service = client.app.state.service.current()
    artifact = service.projects.artifact(stored['project_id'], stored['version_id'], 'gxw')
    # A job bound to a previously readable version must check the bytes it actually reads.
    bridge = ToolBridge(service, 'protection', tmp_path)
    try:
        bridge.bind(SimpleNamespace(job_id='protected', checkpoint=lambda: None, emit=lambda *_: None),
                    dict(stored, kind='analysis', project=service.projects.project(stored['project_id'])))
        artifact.write_bytes(protected)
        for operation, args in [('read_gxw_source', {'program': MAIN}), ('compile_project', {})]:
            denied = bridge.invoke({'name': operation, 'arguments': args, 'call_id': 'protected-' + operation})
            assert not denied['ok'] and denied['error']['code'] == code, (operation, denied.get('error'))
            assert not denied['error'].get('next_actions') and 'data' not in denied
        assert not bridge.saved and not bridge.proposed
    finally:
        bridge.close()
    result = checked(client.get('/api/gxw/source', params={**stored, 'program': MAIN}), 403)
    assert result['error']['code'] == code
    result = checked(client.post('/api/gxw/edit', json={
        **stored, 'request_id': 'protected-edit', 'program': MAIN,
        'edits': [{'source_name': MAIN, 'command': {'st_text': 'Flag := TRUE;'}}],
    }), 403)
    assert result['error']['code'] == code
    path = f"/api/projects/{stored['project_id']}/versions/{stored['version_id']}/explorer"
    result = checked(client.get(path, params={'program': MAIN}), 403)
    assert result['error']['code'] == code
    version_path = f"/api/projects/{stored['project_id']}/versions/{stored['version_id']}"
    for suffix in ('program', 'diagnostics', 'artifacts/gxw', 'artifacts/st'):
        response = client.get(f'{version_path}/{suffix}')
        assert response.status_code == 403 and response.json()['error']['code'] == code, suffix
    assert artifact.read_bytes() == protected


def test_gxw_import_rejects_old_workspace_binding(client, tmp_path):
    former = checked(client.get('/api/workspace'))['workspace_id']
    checked(client.post('/api/workspaces', json={'path': str(tmp_path / 'new-workspace')}))
    active = checked(client.get('/api/workspace'))['workspace_id']
    assert active != former
    raw = project_file('st')
    checked(client.post('/api/gxw/inspect', json={**upload(raw), 'workspace_id': former}), 409)
    checked(client.post('/api/gxw/import', json={
        **upload(raw), 'request_id': 'old-workspace', 'workspace_id': former,
    }), 409)
    assert not checked(client.get('/api/projects'))['projects']
    import_file(client, raw, 'active-workspace', workspace_id=active)
