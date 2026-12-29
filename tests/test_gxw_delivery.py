# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GXW delivery, offline templates, compile receipts and language-specific exports."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application import gxw_delivery as delivery


@pytest.mark.parametrize('code,declarations', [
    ('flag := TRUE;', [{'name': 'flag', 'data_type': 'BOOL'}, {'name': 'FLAG', 'data_type': 'BOOL'}]),
    ('flag := TRUE;', [{'name': 'flag', 'data_type': 'ARRAY [4..1] OF BOOL'}]),
    ('flag := TRUE;', [{'name': 'flag', 'data_type': 'INT'}]),
    ('fixed := 2;', [{'name': 'fixed', 'data_type': 'INT', 'class_name': 'VAR_CONSTANT', 'initial_value': '1'}]),
    ('X0 := TRUE;', []), ('D9000 := 1;', []),
    ('flag := TRUE;', [{'name': 'flag', 'data_type': 'BOOL', 'device': 'X0'}]),
    ('value := 1;', [{'name': 'value', 'data_type': 'INT', 'device': 'D9000'}]),
    ('IF THEN Y0 := TRUE; END_IF;', []),
])
def test_new_st_candidate_rejects_definite_errors_before_native_work(code, declarations):
    from plc.st_candidate import prepare_source_candidate
    with pytest.raises(ValueError):
        prepare_source_candidate(code, declarations, plc_model='FX3U')


def test_gx2_st_bundle_preserves_callable_bodies_checks_bindings_and_keeps_the_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(delivery, 'installation', lambda: None)
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    from gxw.active_context import parse_active_label_csv
    from plc.st_candidate import prepare_source_candidate

    source = """TYPE ST_Reading : STRUCT rawValue : INT; END_STRUCT; END_TYPE
FUNCTION F_Adjust : INT
VAR_INPUT iRaw : INT; END_VAR
F_Adjust := iRaw + 1;
END_FUNCTION
FUNCTION_BLOCK FB_Monitor
VAR_INPUT iSignal : INT; END_VAR
VAR_OUTPUT bActive : BOOL; END_VAR
bActive := iSignal > 10;
END_FUNCTION_BLOCK
PROGRAM ScanChannels
VAR
    aSamples : ARRAY[0..3] OF ST_Reading;
    iChannel : INT;
    fbMonitor : FB_Monitor;
END_VAR
FOR iChannel := 0 TO 3 DO
    aSamples[iChannel].rawValue := F_Adjust(aSamples[iChannel].rawValue);
END_FOR;
fbMonitor(iSignal := aSamples[3].rawValue);
Y0 := fbMonitor.bActive;
END_PROGRAM"""
    candidate, report = prepare_source_candidate(source, plc_model='FX3U')
    assert report['status'] == 'passed' and candidate['program_name'] == 'ScanChannels'
    assert [call['definition'] for call in report['calls']] == ['F_Adjust', 'FB_Monitor']
    with pytest.raises(ValueError, match='ST_CALL_ARGUMENT'):
        prepare_source_candidate(source.replace('iSignal :=', 'missingPin :='), plc_model='FX3U')
    with pytest.raises(ValueError, match='FB_Monitor .*ST_TYPE'):
        unused = source.replace('fbMonitor(iSignal := aSamples[3].rawValue);', '').replace('iSignal > 10', 'INT#3')
        prepare_source_candidate(unused, plc_model='FX3U')
    with pytest.raises(ValueError, match='one ordinary Program'):
        prepare_source_candidate(source + '\nPROGRAM Second Y1 := X1; END_PROGRAM', plc_model='FX3U')
    with pytest.raises(ValueError, match='conflicts with declarations: iChannel'):
        prepare_source_candidate(source, [dict(name='iChannel', data_type='INT', initial_value='5')], plc_model='FX3U')
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        session.invoke(ToolCall('create', 'create_project', {'name': 'Channels', 'plc_model': 'FX3U', 'target_mode': 'st'}))
        result = session.invoke(ToolCall('bundle', 'create_st_candidate', {'operation': 'generate',
            'st_text': source.replace('END_STRUCT;', 'END_STRUCT'),
            'declarations': [{'name': 'historyTable', 'data_type': 'ARRAY[1..2,0..3] OF INT'}]}))
        assert not result.is_error, result.content
        data = result.data['data']
        assert data['st_check']['source_corrections'] == [
            dict(code='ST_END_STRUCT_SEMICOLON', line=1, column=source.index('; END_TYPE') + 1)]
        artifacts = session.invoke(ToolCall('artifacts', 'get_project_artifacts', {}))
        assert artifacts.data['data']['st_check'] == data['st_check']
        body = session.service.projects.artifact(session.project_id, data['version_id'], 'st')
        assert data['delivery']['actual_format'] == 'txt' and body.read_text(encoding='utf-8') == source
        asc = session.service.projects.artifact(session.project_id, data['version_id'], 'asc')
        assert 'PROGRAM ScanChannels WITH TaskScan' in asc.read_text(encoding='gbk')
        assert data['validation']['asc_import'] == 'not_run'
        csv = session.service.projects.artifact(session.project_id, data['version_id'], 'global_labels_csv')
        _, columns, rows = parse_active_label_csv(csv.read_bytes())
        assert [row[columns.index('标签名')] for row in rows] == ['historyTable']
        saved = session.service.projects.tool_context(session.project_id, data['version_id'])
        followup = delivery.new_generation_context(saved, {'user_requirement': 'Adjust the threshold'})
        assert followup['generation_input']['current_source'] == {'st_text': source, 'declarations': [
            {'name': 'historyTable', 'data_type': 'ARRAY[1..2,0..3] OF INT'}]}
        assert 'generation_input.current_source' in followup['generation_instructions']


def test_new_st_unverified_expression_reaches_the_saved_tool_result(tmp_path):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        session.invoke(ToolCall('create', 'create_project', {'name': 'Calc', 'plc_model': 'FX3U', 'target_mode': 'st'}))
        result = session.invoke(ToolCall('calc', 'create_st_candidate', {'operation': 'generate',
            'st_text': 'iCount := F_Unknown(iCount);', 'declarations': [{'name': 'iCount', 'data_type': 'INT'}]}))
        assert not result.is_error, result.content
        check = result.data['data']['st_check']
        assert check['syntax'] == 'passed' and check['semantic'] == 'unverified'
        problem, = check['findings']
        assert problem['severity'] == 'unverified' and problem['code'] == 'ST_CALL_COVERAGE'
        assert 'FX3U' in problem['suggested_fix'] and problem['column'] == 11


def test_gx2_st_bundle_repairs_only_missing_struct_terminators(tmp_path):
    from plc.st_candidate import prepare_source_candidate
    from plc.st_validation import inspect_st_program
    from plc.st_frontend import STParseError
    source = """(* 中文注释 END_STRUCT END_TYPE *)
TYPE TypeOne : STRUCT valueOne : INT; END_STRUCT (* 位于类型之间 *)
     TypeTwo : STRUCT valueTwo : INT; END_STRUCT
END_TYPE
PROGRAM Main VAR messageText : STRING[40]; END_VAR
messageText := 'END_STRUCT END_TYPE';
END_PROGRAM"""
    rejected = inspect_st_program(source, plc_model='Q03UDV')
    error = rejected['findings'][0]
    assert rejected['syntax'] == 'failed' and error['line'] == 2 and 'END_STRUCT;' in error['suggested_fix']
    candidate, checked = prepare_source_candidate(source, plc_model='Q03UDV')
    assert [item['line'] for item in checked['source_corrections']] == [2, 3]
    expected = source.replace('INT; END_STRUCT', 'INT; END_STRUCT;')
    assert candidate['source_text'] == expected
    delivery.fallback(tmp_path, 'st', 'Q03UDV', candidate, None)
    assert (tmp_path / 'program.txt').read_text(encoding='utf-8') == expected
    clean, report = prepare_source_candidate(expected, plc_model='Q03UDV')
    assert clean == candidate and 'source_corrections' not in report
    for broken in (source.replace('valueOne : INT;', 'valueOne : INT'),
                   source.replace('messageText :=', 'messageText := + ;')):
        with pytest.raises(STParseError):
            prepare_source_candidate(broken, plc_model='Q03UDV')


def test_gx2_new_fb_retain_class_survives_planning_and_offline_registration():
    from gxw.fb_authoring import authoring_plan, definition_snapshot
    from gxw.fb_registration import create_st_fb
    from gxw.project_templates import blank_fbd_baseline

    raw = blank_fbd_baseline('FX3U')
    command = dict(operation='create_st_fb', source_name='FB_Total', st_text='counter := counter + 1;',
                   declarations=[dict(name='counter', data_type='INT', class_name='VAR_RETAIN')])
    plan, _, rows, _ = authoring_plan(raw, command)
    assert plan['rows'][0]['class_code'] == 10 and rows[0]['class_name'] == 'VAR_RETAIN'
    result = create_st_fb(raw, command, save_policy='checked')
    block = next(d for d in definition_snapshot(result.data)['definitions'] if d['name'] == 'FB_Total')
    assert block['declarations'][0]['class_name'] == 'VAR_RETAIN'
    command['declarations'][0]['class_name'] = 'VAR_GLOBAL'
    with pytest.raises(ValueError, match='local variable class'):
        authoring_plan(raw, command)


def test_global_st_labels_and_addresses_are_delivered_by_mcp(tmp_path):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    from gxw.active_context import parse_active_label_csv
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        session.invoke(ToolCall('create', 'create_project', {'name': 'Labels', 'plc_model': 'FX3U', 'target_mode': 'st'}))
        result = session.invoke(ToolCall('candidate', 'create_st_candidate', {'operation': 'generate',
            'st_text': 'flag := X0;', 'declarations': [{'name': 'flag', 'data_type': 'BOOL',
                'class_name': 'VAR_GLOBAL', 'device': 'M20', 'comment': '启动'}]}))
        assert not result.is_error, result.content
        data = result.data['data']
        version = data['version_id']
        assert data['delivery']['actual_format'] == 'txt'
        body = session.service.projects.artifact(session.project_id, version, 'st')
        assert body.name == 'program.txt' and body.read_text(encoding='utf-8') == 'flag := X0;'
        labels = session.service.projects.artifact(session.project_id, version, 'global_labels_csv')
        _, columns, rows = parse_active_label_csv(labels.read_bytes())
        assert rows[0][columns.index('软元件')] == 'M20'


def test_st_text_bundle_uses_the_checked_declarations_and_native_csv(tmp_path):
    from plc.st_candidate import prepare_source_candidate
    from gxw.active_context import parse_active_label_csv
    candidate, checked = prepare_source_candidate('flag := X0;', [
        {'name': 'flag', 'data_type': 'BOOL', 'device': 'M20', 'comment': '启动'},
        {'name': 'limit', 'data_type': 'INT', 'class_name': 'VAR_CONSTANT', 'initial_value': '5'},
        {'name': 'values', 'data_type': 'ARRAY [0..3] OF DINT'},
        {'name': 'counter', 'data_type': 'INT', 'initial_value': '7'}], plc_model='FX3U')
    assert not any(row['code'] == 'ST_LABEL_COVERAGE' for row in checked['findings'])
    result = delivery.fallback(tmp_path, 'st', 'FX3U', candidate, 'No installation')
    assert result['artifacts']['st']['path'] == 'program.txt'
    assert result['metadata']['delivery']['actual_format'] == 'txt'
    _, columns, rows = parse_active_label_csv((tmp_path / 'global_labels.csv').read_bytes())
    labels = {row[columns.index('标签名')]: dict(zip(columns, row)) for row in rows}
    assert labels['flag']['软元件'] == 'M20' and labels['flag']['注释'] == '启动'
    assert labels['limit']['类'] == 'VAR_GLOBAL_CONSTANT' and labels['limit']['常量'] == '5'
    assert labels['values']['数据类型'] == 'ARRAY [0..3] OF DINT'
    assert labels['values']['软元件'] == '' and labels['counter']['常量'] == ''
    assert result['metadata']['label_export_diagnostics'][0]['initial_value'] == '7'
    assert '7' in (tmp_path / 'program.txt').read_text(encoding='utf-8')
    assert json.loads((tmp_path / 'source_candidate.json').read_text(encoding='utf-8')) == candidate


@pytest.mark.parametrize('prepared_validation', [
    {'status': 'source_candidate', 'gx_compile': 'not_run'},
    {'status': 'source_preserved', 'source_readback': 'matched', 'messages': ['read back']},
])
def test_delivery_preserves_summary_static_results_and_generation_context(tmp_path, monkeypatch, prepared_validation):
    (tmp_path / 'program.st').write_text('Y0 := X0;', encoding='utf-8')
    def prepare(*args, **kwargs):
        return {'artifacts': {'st': {'path': 'program.txt'}}, 'metadata': {
            'summary': 'Generated source candidate', 'validation': prepared_validation,
            'delivery': {'degraded': True, 'reason': 'No installation'},
            'maintainability_review': {'model_calls': 0, 'used_capabilities': ['assignment']},
            'generation_handoff': {'wrong': True}}}
    monkeypatch.setattr(delivery, 'prepare_generated', prepare)
    metadata = {'target_mode': 'st', 'plc_model': 'FX3U', 'summary': 'User summary',
        'artifacts': {'st': 'program.st'}, 'validation': {'status': 'failed', 'static': 'failed',
            'messages': ['static error'], 'native': 'unverified'}, 'generation_handoff': {'receipt': 'kept'}}
    delivery.finalize_saved(tmp_path, metadata)
    assert metadata['summary'] == 'User summary' and metadata['generation_handoff'] == {'receipt': 'kept'}
    assert metadata['maintainability_review'] == {'model_calls': 0, 'used_capabilities': ['assignment']}
    assert metadata['validation']['static'] == metadata['validation']['status'] == 'failed'
    assert metadata['validation']['messages'][0] == 'static error'


@pytest.mark.parametrize('answer', [
    {'st_code': 'Y0 := X0;'}, {'st_text': 'Y0 := X0;', 'declarations': []},
    {'operation': 'generate', 'st_text': 'Y0 := X0;'}])
def test_new_st_response_normalization_follows_the_saved_version(tmp_path, monkeypatch, answer):
    import application.model_api as model_api
    from agent_runtime.tool_context import build_tool_context
    from agent_runtime.plc_tools import build_default_tool_registry
    context = build_tool_context({'id': 'p', 'plc_model': 'FX3U', 'target_mode': 'fbd'},
                                 version={'id': 'v1', 'target_mode': 'st'})
    schema = build_default_tool_registry()._tools['create_st_candidate'].parameters
    schema = next(rule for rule in schema['oneOf'] if rule['properties']['operation'].get('enum') == ['generate'])
    monkeypatch.setattr(delivery, 'new_generation_context', lambda *a, **k: {
        'generation_instructions': 'ST', 'output_contract': {'parameter_schema': schema},
        'generation_handoff': {'receipt': 'retained'}})
    monkeypatch.setattr(model_api, '_request_model', lambda *a, **k: SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(answer))))
    job = SimpleNamespace(emit=lambda *a: None, checkpoint=lambda: None)
    result = delivery.generate_source_candidate(tmp_path, {'text': 'Make ST'}, [], job, context)
    assert result['target_mode'] == 'st'
    assert result['metadata']['generation_handoff'] == {'receipt': 'retained'}
    assert result['metadata']['maintainability_review']
    assert result['artifacts']['global_labels_csv']['path'] == 'global_labels.csv'


def test_new_source_job_preserves_the_requested_change_scope(tmp_path, monkeypatch):
    from application.job_execution import JobExecution
    from plc.change_scope import scope_instruction
    scope = {'addresses': ['Y0']}
    class Captured(Exception): pass
    def generate(output, snapshot, *args):
        assert snapshot['text'] == 'Change output' + scope_instruction(scope)
        raise Captured()
    monkeypatch.setattr(delivery, 'generate_source_candidate', generate)
    execution = JobExecution(projects=SimpleNamespace(store=None), state_dir=tmp_path,
        lock=None, proposals=None, execution=None, previews=None, pending_proposal=None, save_local_proposal=None)
    with pytest.raises(Captured):
        execution.run(SimpleNamespace(job_id='job'), {'kind': 'generation', 'project_id': 'p',
            'text': 'Change output', 'response_language': 'zh-CN',
            'project': {'target_mode': 'fbd'}, 'version': {'target_mode': 'st'}, 'change_scope': scope},
            SimpleNamespace(native_snapshot=None), [], None)


@pytest.mark.parametrize('entry', ['mcp', 'web'])
def test_new_st_semantic_error_never_creates_a_saved_version(tmp_path, monkeypatch, entry):
    arguments = {'operation': 'generate', 'st_text': 'flag := TRUE;',
                 'declarations': [{'name': 'flag', 'data_type': 'INT'}]}
    if entry == 'mcp':
        from application.engineering_session import EngineeringSession
        from agent_runtime.messages import ToolCall
        with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
            session.invoke(ToolCall('create', 'create_project', {'name': 'Rejected', 'plc_model': 'FX3U', 'target_mode': 'st'}))
            result = session.invoke(ToolCall('candidate', 'create_st_candidate', arguments))
            assert result.is_error
            assert session.service.projects.raw_project(session.project_id)['versions'] == []
        return
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    import application.model_api as model_api
    from tests.test_web_api import _app, _Provider, ORIGIN
    monkeypatch.setattr(model_api, '_request_model', lambda *a, **k: SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(arguments))))
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    provider = _Provider()
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {'model': provider.profile['model']}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project = client.post('/api/projects', json={'name': 'Rejected', 'plc_model': 'FX3U', 'target_mode': 'st'}, headers=headers).json()
        service.store.set_confirmed_spec(project['id'], {'schema_version': 4, 'summary': 'test', 'io_table': [], 'parameters': []})
        response = client.post('/api/jobs', json={'kind': 'generation', 'project_id': project['id'],
            'request_id': 'bad-st', 'text': 'Generate'}, headers=headers)
        assert response.status_code == 202, response.text
        job = response.json()['id']
        service.jobs._futures[job].result(timeout=15)
        assert client.get('/api/jobs/' + job).json()['status'] == 'failed'
        assert service.projects.raw_project(project['id'])['versions'] == []
from tests.test_web_api import offline


@pytest.fixture
def missing_template(monkeypatch):
    def unavailable(output, language, cpu, **kwargs):
        raise delivery.DeliveryUnavailable(f'No {language} template for {cpu}')

    monkeypatch.setattr(delivery, 'create_blank', unavailable)


@pytest.mark.parametrize('mode,primary', [('ladder', 'program_csv'), ('st', 'st'), ('fbd', 'fbd'), ('sfc', 'sfc')])
def test_unavailable_creation_has_explicit_language_fallback(tmp_path, missing_template, mode, primary):
    if mode == 'ladder':
        from plc.core import PLCCore
        from tests.test_generation_workflow import _ladder
        candidate = PLCCore().create_program_candidate(_ladder(), plc_model='FX3U')
        result = PLCCore().compile_project(candidate['candidate_ir'], tmp_path, validation_profile='generation_structural')
        metadata = {'target_mode': mode, 'plc_model': 'FX3U', 'artifacts': result['artifacts']}
    else:
        candidate = {'st_text': 'Y0 := X0;'} if mode == 'st' else {'graph_edits': []} if mode == 'sfc' else {'schema_version': 2}
        payload = delivery.fallback(tmp_path, mode, 'FX3U', candidate, None)
        metadata = payload['metadata']
        metadata['artifacts'] = {key: value['path'] for key, value in payload['artifacts'].items()}
    delivery.finalize_saved(tmp_path, metadata)
    assert metadata['delivery']['preferred_format'] == 'gxw'
    assert metadata['delivery']['degraded'] is True
    assert metadata['delivery']['primary_artifact'] == primary
    assert metadata['delivery']['reason'] == f'No {mode} template for FX3U'
    assert (tmp_path / metadata['artifacts'][primary]).is_file()


@pytest.mark.parametrize('found,failed', [(False, False), (True, False), (True, True)])
def test_existing_gxw_is_compiled_when_found_and_never_replaced_with_csv(tmp_path, monkeypatch, found, failed):
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave, WorkspaceSaveError
    calls = []
    (tmp_path / 'program.gxw').write_bytes(b'candidate')
    metadata = {'target_mode': 'st', 'plc_model': 'FX3U', 'delivery_requested': True,
                'artifacts': {'gxw': 'program.gxw'}, 'validation': {
                    'compile_state': 'stale', 'native_compile': 'unverified',
                    'invalidated_results': {'compilation': 'stale', 'addresses': 'stale'}}}
    monkeypatch.setattr(delivery, 'installation', lambda: Path('E:/custom/GPPW2/GD2.exe') if found else None)
    def compile_project(self, raw):
        calls.append(raw)
        if failed:
            raise WorkspaceSaveError('Public check rejected', {'status': 'completed_rejected'})
        return SimpleNamespace(data=b'compiled', report={'validation': {'gx_compile': 'passed', 'cold_reopen': 'passed'}})
    monkeypatch.setattr(NativeWorkspaceSourceSave, 'compile_project', compile_project)
    import application.gxw_files as files
    def prepare(output, *, raw, program, revision=1):
        (output / 'program.gxw').write_bytes(raw)
        return {'artifacts': {'gxw': {'path': 'program.gxw'}}, 'metadata': {}}
    monkeypatch.setattr(files, 'prepare_candidate', prepare)
    delivery.finalize_saved(tmp_path, metadata)
    assert calls == ([b'candidate'] if found else [])
    assert metadata['delivery']['actual_format'] == 'gxw'
    assert metadata['delivery']['degraded'] is False
    assert metadata['validation']['gx_compile'] == ('failed' if failed else 'passed' if found else 'not_run')
    assert (tmp_path / 'program.gxw').read_bytes() == (b'compiled' if found and not failed else b'candidate')
    assert bool(metadata.get('activation_blocked')) == failed
    if found and not failed:
        assert metadata['validation']['compile_state'] == 'current'
        assert metadata['validation']['native_compile'] == 'passed'
        assert metadata['validation']['invalidated_results'] == {'compilation': 'current', 'addresses': 'stale'}


def test_mcp_failed_native_delivery_keeps_its_diagnostic_status_and_artifacts():
    from agent_runtime.messages import ToolResult
    from agent_runtime.runtime import public_tool_result_data
    from application.engineering_session import EngineeringSession
    from integrations.mcp.tool_adapter import to_mcp_result
    session = EngineeringSession.__new__(EngineeringSession)
    session.project_id = 'project'
    session.version_id = None
    proposal = {'action': 'accept_local', 'status': 'accepted',
                'result': {'status': 'saved_native_diagnostic', 'version_id': 'v0001'}}
    finding = {'code': '0x050c9300', 'category': 'duplicate_output', 'severity': 'error',
               'device': 'Y0', 'occurrences': 2, 'steps': [4, 8], 'rung_ids': [1, 2]}
    session.service = SimpleNamespace(
        proposals=SimpleNamespace(get=lambda _id: proposal),
        projects=SimpleNamespace(raw_version=lambda *args: {
            'delivery': {'preferred_format': 'gxw', 'primary_artifact': 'gxw'}, 'activation_blocked': True,
            'validation': {'gx_compile': 'failed', 'native_compile_detail': 'adapter detail',
                           'native_compile_findings': [{**finding, 'internal_notes': 'adapter detail'}]}}))
    session._version_artifacts = lambda *args: {'artifacts': [{'id': 'gxw', 'path': 'candidate.gxw'}],
                                                'engineering_delivery': {'status': 'saved_native_diagnostic'}}
    name = 'create_program_candidate'
    result = session._completed_response({'proposal_id': 'proposal', 'data': {'ok': True, 'tool': name, 'data': {}}})
    public = public_tool_result_data(ToolResult('candidate', name, '', result))
    result = json.loads(to_mcp_result(ToolResult('candidate', name, '', public)).content[0].text)
    assert result['status'] == 'saved_native_diagnostic'
    assert result['data']['version_id'] == 'v0001'
    assert result['data']['validation']['gx_compile'] == 'failed'
    assert result['data']['validation']['native_compile_findings'] == [finding]
    assert 'native_compile_detail' not in result['data']['validation']
    assert result['data']['artifacts'] == [{'id': 'gxw', 'path': 'candidate.gxw'}]
    assert result['data']['activation_blocked'] is True
    assert result['data']['next_actions'] == [{'tool': 'get_project_artifacts', 'arguments': {'version_id': 'v0001'}}]


def test_fbd_saved_candidate_mcp_projects_the_explicit_reuse_receipt():
    from agent_runtime.messages import ToolResult
    from agent_runtime.runtime import public_tool_result_data

    name = 'create_fbd_candidate'
    reuse = {'status': 'passed', 'checks': [{'fb_type': 'FB_Motor', 'minimum_instances': 3,
             'instances': ['Motor1', 'Motor2', 'Motor3'], 'status': 'passed'}], 'findings': []}
    value = {'ok': True, 'tool': name, 'data': {'delivery': {'preferred_format': 'gxw'},
             'validation': {'fbd_reuse': reuse, 'gx_compile': 'not_run'}}}
    result = public_tool_result_data(ToolResult('candidate', name, '', value))
    assert result['data']['validation']['fbd_reuse'] == reuse


@pytest.mark.parametrize('mode', ['st', 'sfc'])
def test_new_generation_discovery_never_starts_native_processes(monkeypatch, mode):
    from agent_runtime.tool_context import build_tool_context
    monkeypatch.setattr(delivery, 'create_blank', lambda *a, **k: pytest.fail('read-only discovery created a project'))
    context = build_tool_context({'id': 'p', 'plc_model': 'FX3U', 'target_mode': mode})
    result = delivery.new_generation_context(context, {'user_requirement': 'Make a program'})
    assert result['output_contract']['operation'] == 'generate'
    assert result['output_contract']['tool'] == 'create_' + mode + '_candidate'
    if mode == 'st':
        from application.st_guidance import ST_GUIDANCE
        assert ST_GUIDANCE in result['generation_instructions']
        assert 'FUNCTION_BLOCK' in result['generation_instructions']


@pytest.mark.parametrize('mode', ['ladder', 'st', 'fbd', 'sfc'])
def test_new_delivery_uses_offline_templates_without_com_or_ide_creation(tmp_path, monkeypatch, mode):
    from gxw.project_templates import blank_fbd_baseline, blank_ladder_baseline
    from gxworks2.engineering_driver import NativeEngineeringDriver
    from gxworks2.workspace_adapter import HEADLESS_REASON, NativeWorkspaceSourceSave

    def forbidden(*args, **kwargs):
        pytest.fail('Offline creation must not invoke the GUI or a headless COM workspace')

    monkeypatch.setattr(delivery, 'installation', lambda: Path('D:/GXWORKS2/GPPW2/GD2.exe'))
    monkeypatch.setattr(NativeEngineeringDriver, 'start_new', forbidden)
    monkeypatch.setattr(NativeWorkspaceSourceSave, 'create_project', forbidden)
    if mode in ('ladder', 'fbd'):
        template = blank_ladder_baseline if mode == 'ladder' else blank_fbd_baseline
        assert delivery.create_blank(tmp_path, mode, 'FX3U') == template('FX3U')
    else:
        with pytest.raises(delivery.DeliveryUnavailable) as caught:
            delivery.create_blank(tmp_path, mode, 'L02')
        assert str(caught.value) == HEADLESS_REASON
    assert list(tmp_path.iterdir()) == []


def test_first_st_fb_uses_new_fbd_factory_for_the_requested_cpu(tmp_path, monkeypatch):
    import application.fbd as fbd
    calls = []
    def create(output, language, cpu):
        calls.append((output, language, cpu))
        raise ValueError('native factory selected')
    monkeypatch.setattr(delivery, 'create_blank', create)
    monkeypatch.setattr(fbd, '_target_baseline', lambda *a: pytest.fail('captured baseline selected'))
    with pytest.raises(ValueError, match='native factory selected'):
        fbd.prepare_candidate(tmp_path, plc_model='Q03UDV', create_new=True,
            authoring={'operation': 'create_st_fb', 'source_name': 'Control', 'st_text': '', 'declarations': []})
    assert calls == [(tmp_path, 'fbd', 'Q03UDV')]


def test_first_st_fb_accepts_a_new_fbd_project_but_other_definitions_need_a_version():
    from agent_runtime.plc_tools import build_default_tool_registry
    from agent_runtime.tool_context import build_tool_context, resolve_tool_context
    from agent_runtime.tool_errors import ToolPreconditionError
    definition = build_default_tool_registry()._tools['create_fbd_candidate']
    context = build_tool_context({'id': 'p', 'plc_model': 'Q03UDV', 'target_mode': 'fbd'})
    assert resolve_tool_context(definition, context, {'operation': 'create_st_fb'}) is context
    with pytest.raises(ToolPreconditionError, match='已保存'):
        resolve_tool_context(definition, context, {'operation': 'configure_project'})
    other = build_tool_context({'id': 'p', 'plc_model': 'Q03UDV', 'target_mode': 'st'})
    with pytest.raises(ToolPreconditionError, match='已保存'):
        resolve_tool_context(definition, other, {'operation': 'create_st_fb'})


def test_fbd_catalog_follows_shared_creation_choices_without_blocking_existing_sources(monkeypatch):
    from application.fbd import _target_baseline, FBDValidationError
    from gxw.project_templates import blank_fbd_baseline, fbd_generation_models, unsupported_fbd_models
    import plc.project_capabilities as capabilities
    raw = blank_fbd_baseline('Q03UDV')
    choices = capabilities.project_creation_options()
    target = next(row for row in choices['native_targets'] if row['menu_cpu'] == 'Q03UDV')
    for project_type in target['project_types']:
        project_type['target_modes'] = [mode for mode in project_type['target_modes'] if mode['value'] != 'fbd']
    monkeypatch.setattr(capabilities, 'project_creation_options', lambda: choices)
    assert 'Q03UDV' not in fbd_generation_models()
    assert any(row['cpu'] == 'Q03UDV' for row in unsupported_fbd_models())
    with pytest.raises(FBDValidationError, match='新建组合'):
        _target_baseline(None, 'Q03UDV')
    assert _target_baseline(raw, 'Q03UDV') == raw


def test_fbd_generation_context_explains_reuse_network_order():
    from application.fbd import build_fbd_generation_context, catalog_snapshot
    from gxw.project_templates import blank_fbd_baseline

    catalog = catalog_snapshot(blank_fbd_baseline('FX3U'))
    context = build_fbd_generation_context('复用现有 FB 并在主图保留保护触点', plc_model='FX3U', catalog=catalog)
    instructions = context['generation_instructions']
    assert 'its single writer in an earlier network' in instructions
    assert 'external protection contact -> physical output' in instructions
    assert 'New networks omit source_block' in instructions


def _new_fbd_model(program=None):
    from application.fbd import _target_context
    program = program or _target_context(None, 'FX3U').program.logical_name
    return {'program': program, 'schema_version': 1, 'canvas_height': 8,
            'nodes': [{'id': 'x', 'template': 'input', 'symbol': 'X0', 'x': 2, 'y': 2},
                      {'id': 'y', 'template': 'output', 'symbol': 'Y0', 'x': 12, 'y': 2}],
            'wires': [{'from': 'x.OUT', 'to': 'y.IN'}]}


def test_new_fbd_contract_keeps_comments_and_binds_the_catalog_program_only_for_validation(tmp_path):
    from agent_runtime.plc_tools import build_default_tool_registry
    from agent_runtime.tool_context import build_tool_context
    from agent_runtime.tool_registry import ToolRegistry
    from application.fbd import unpack_candidate
    arguments = {'operation': 'generate', 'device_comments': {'X0': 'Start'},
                 'model': _new_fbd_model('POU_01.Program.pou')}
    ToolRegistry._validate_arguments(build_default_tool_registry()._tools['create_fbd_candidate'].parameters, arguments)
    context = build_tool_context({'id': 'new-fbd', 'plc_model': 'FX3U', 'target_mode': 'fbd'})
    action = delivery.source_candidate_action(context, arguments, 'fbd')
    assert arguments['model']['program'] == 'POU_01.Program.pou'
    payload = unpack_candidate(action['pending_action']['_fbd_candidate'], tmp_path)
    saved = json.loads((tmp_path / payload['artifacts']['source_candidate']['path']).read_bytes())
    assert saved['model']['program'] == 'POU_01.Program.pou'
    assert saved['device_comments'] == {'X0': 'Start'}


def test_l02_st_timer_and_counter_views_do_not_become_invalid_devices():
    from plc.st_validation import inspect_st_program
    report = inspect_st_program('TIMER_M(X0, TC0, 30); COUNTER_M(X15, CC0, 1000); '
                                'Y0 := TS0 AND NOT CS0; D0 := TN0 + CN0;', plc_model='L02')
    assert report['syntax'] == 'passed'
    assert not [row for row in report['findings'] if row['severity'] == 'error']
    assert report['native_compile'] == 'unverified'


@pytest.mark.parametrize('installed', [False, True])
def test_local_mcp_saves_offline_ladder_once_without_claiming_native_compilation(tmp_path, monkeypatch, installed):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    from tests.test_generation_workflow import _ladder
    from plc.core import PLCCore
    if installed:
        monkeypatch.setattr(delivery, 'installation', lambda: Path('E:/GX/GPPW2/GD2.exe'))
    calls = []
    original = PLCCore.compile_project
    def compile_once(self, *args, **kwargs):
        calls.append(True)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(PLCCore, 'compile_project', compile_once)
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        created = session.invoke(ToolCall('create', 'create_project', {'name': 'Delivery', 'plc_model': 'FX3U', 'target_mode': 'ladder'}))
        assert not created.is_error, created.content
        result = session.invoke(ToolCall('generate', 'create_program_candidate', {'ladder': _ladder()}))
        assert not result.is_error, result.content
        assert result.data['data']['delivery']['actual_format'] == 'gxw'
        version = result.data['data']['version_id']
        saved = session.service.projects.raw_version(session.project_id, version)
        assert saved['validation']['gx_compile'] == 'not_run'
        assert session.service.projects.artifact(session.project_id, version, 'gxw').is_file()
        if installed:
            from gxworks2.workspace_adapter import HEADLESS_REASON
            assert saved['validation']['native_compile_reason'] == HEADLESS_REASON
        repeated = session.invoke(ToolCall('generate', 'create_program_candidate', {'ladder': _ladder()}))
        assert repeated.data['data']['version_id'] == result.data['data']['version_id']
        assert len(calls) == 1


@pytest.mark.parametrize('mode,cpu', [('st', 'FX3U'), ('st', 'L02'), ('sfc', 'FX3U'), ('fbd', 'FX3U')])
def test_local_mcp_new_source_delivery_is_saved_and_downloadable(tmp_path, mode, cpu):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    arguments = {'operation': 'generate', 'st_text': 'IF X0 AND NOT(X1) THEN D0 := D1 + D2; END_IF;'} if mode == 'st' else {
        'operation': 'generate', 'graph_edits': [{'kind': 'rebuild', 'symbols': [
            {'kind': 'initial_step', 'x': 0, 'y': 0, 'number': 0},
            {'kind': 'transition', 'x': 0, 'y': 1, 'number': 0},
            {'kind': 'line', 'x': 0, 'start': 2, 'end': 2},
            {'kind': 'jump', 'x': 0, 'y': 3, 'number': 0}]}]}
    if mode == 'fbd':
        arguments = {'operation': 'generate', 'model': _new_fbd_model()}
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        assert not session.invoke(ToolCall('create', 'create_project', {'name': 'Source', 'plc_model': cpu, 'target_mode': mode})).is_error
        result = session.invoke(ToolCall('generate', 'create_' + mode + '_candidate', arguments))
        assert not result.is_error, result.content
        receipt = result.data['data']['delivery']
        assert receipt['degraded'] is (mode != 'fbd')
        assert receipt['primary_artifact'] == ('gxw' if mode == 'fbd' else mode)
        artifacts = session.invoke(ToolCall('files', 'get_project_artifacts', {}))
        assert not artifacts.is_error, artifacts.content
        assert all(Path(row['path']).is_file() for row in artifacts.data['data']['artifacts'])


def test_native_compile_rejection_keeps_saved_gxw_and_previous_active_version(tmp_path, monkeypatch):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    from tests.test_generation_workflow import _ladder
    from gxw.project_templates import blank_ladder_baseline
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave, WorkspaceSaveError
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        session.invoke(ToolCall('create', 'create_project', {'name': 'Compile', 'plc_model': 'FX3U', 'target_mode': 'ladder'}))
        first = session.invoke(ToolCall('first', 'create_program_candidate', {'ladder': _ladder()}))
        old = first.data['data']['version_id']
        monkeypatch.setattr(delivery, 'installation', lambda: Path('E:/GX/GPPW2/GD2.exe'))
        monkeypatch.setattr(delivery, 'create_blank', lambda *a, **k: blank_ladder_baseline('FX3U'))
        def reject(self, raw):
            raise WorkspaceSaveError('public check rejected', {'status': 'completed_rejected'})
        monkeypatch.setattr(NativeWorkspaceSourceSave, 'compile_project', reject)
        result = session.invoke(ToolCall('second', 'create_program_candidate', {'ladder': _ladder()}))
        assert not result.is_error, result.content
        saved = result.data['data']
        assert saved['delivery']['actual_format'] == 'gxw'
        assert saved['validation']['gx_compile'] == 'failed'
        assert session.service.projects.raw_project(session.project_id)['active_version_id'] == old
        assert saved['version_id'] != old
        assert saved['activation_blocked'] and saved['continuation']['tool'] == 'get_project_artifacts'
        assert saved['continuation']['arguments'] == {'version_id': saved['version_id']}
        assert session.version_id is None
        assert any(row['id'] == 'gxw' and Path(row['path']).is_file() for row in saved['artifacts'])


@pytest.mark.parametrize('source', ['configured', 'running', 'registry'])
def test_finder_accepts_custom_install_directories(tmp_path, monkeypatch, source):
    from gxworks2.finder import GXWorks2Finder
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'data'))
    folder = tmp_path / '非系统盘 自定义目录' / 'GPPW2'
    folder.mkdir(parents=True)
    executable = folder / 'GD2.exe'
    executable.write_bytes(b'test executable')
    monkeypatch.delenv('GXWORKS2_EXE', raising=False)
    monkeypatch.setattr(GXWorks2Finder, 'INSTALL_CANDIDATES', ())
    monkeypatch.setattr(GXWorks2Finder, 'list_running', lambda self: [SimpleNamespace(executable=str(executable))] if source == 'running' else [])
    monkeypatch.setattr(GXWorks2Finder, '_registered_executables', staticmethod(lambda: [executable] if source == 'registry' else []))
    if source == 'configured':
        monkeypatch.setenv('GXWORKS2_EXE', str(executable))
    assert GXWorks2Finder().find_executable() == executable.resolve()


def test_finder_reuses_persisted_installation_and_recovers_after_move(tmp_path, monkeypatch):
    from gxworks2.finder import GXWorks2Finder
    monkeypatch.delenv('GXWORKS2_EXE', raising=False)
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'data'))
    cache = tmp_path / 'data/gxworks2-installation.json'
    old = tmp_path / 'old/GD2.exe'
    new = tmp_path / 'new/GD2.exe'
    old.parent.mkdir()
    old.touch()
    scans = []

    def registered():
        scans.append(1)
        return [old, new]

    monkeypatch.setattr(GXWorks2Finder, '_registered_executables', staticmethod(registered))
    assert GXWorks2Finder().find_executable(sessions=[]) == old
    assert json.loads(cache.read_text(encoding='utf-8')) == {'gx_works2_executable': str(old)}
    assert GXWorks2Finder().find_executable(sessions=[]) == old
    assert len(scans) == 1
    new.parent.mkdir()
    old.rename(new)
    assert GXWorks2Finder().find_executable(sessions=[]) == new
    assert len(scans) == 2
    assert json.loads(cache.read_text(encoding='utf-8')) == {'gx_works2_executable': str(new)}


def test_finder_promotes_the_legacy_app_cache_without_scanning(tmp_path, monkeypatch):
    from gxworks2.finder import GXWorks2Finder
    from storage import user_data

    monkeypatch.delenv('PLC_AI_DATA_DIR', raising=False)
    monkeypatch.delenv('GXWORKS2_EXE', raising=False)
    monkeypatch.setenv('APPDATA', str(tmp_path))
    monkeypatch.setattr(user_data.sys, 'platform', 'win32')
    executable = tmp_path / 'GD2.exe'
    executable.touch()
    previous = tmp_path / 'PLC-AI-Studio' / 'gxworks2-installation.json'
    previous.parent.mkdir()
    record = {'gx_works2_executable': str(executable)}
    previous.write_text(json.dumps(record), encoding='utf-8')
    monkeypatch.setattr(GXWorks2Finder, '_registered_executables',
                        staticmethod(lambda: pytest.fail('a valid legacy installation is already known')))

    assert GXWorks2Finder().find_executable(sessions=[]) == executable
    current = tmp_path / 'gxworks-agent' / previous.name
    assert json.loads(current.read_text(encoding='utf-8')) == record
    assert json.loads(previous.read_text(encoding='utf-8')) == record


@pytest.mark.parametrize('found', [True, False])
def test_finder_checks_all_fixed_drives_and_ignores_stale_candidates(tmp_path, monkeypatch, found):
    from gxworks2.finder import GXWorks2Finder
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('GXWORKS2_EXE', str(tmp_path / 'missing/GD2.exe'))
    monkeypatch.setattr(GXWorks2Finder, 'INSTALL_CANDIDATES', ())
    monkeypatch.setattr(GXWorks2Finder, 'list_running', lambda self: [])
    monkeypatch.setattr(GXWorks2Finder, '_registered_executables', staticmethod(lambda: [tmp_path / 'stale/GD2.exe']))
    monkeypatch.setattr(GXWorks2Finder, '_fixed_drives', staticmethod(lambda: [tmp_path / 'C', tmp_path / '非系统盘 E']))
    target = tmp_path / '非系统盘 E/Program Files (x86)/MELSOFT/GPPW2/GD2.exe'
    if found:
        target.parent.mkdir(parents=True)
        target.write_bytes(b'executable')
    assert GXWorks2Finder().find_executable() == (target.resolve() if found else None)


@pytest.mark.skipif(__import__('os').name != 'nt', reason='Windows registry discovery')
def test_finder_reads_both_registry_hives_and_views(tmp_path, monkeypatch):
    import sys
    from gxworks2.finder import GXWorks2Finder
    calls = []
    class Key:
        def __init__(self, kind): self.kind = kind
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def open_key(hive, path, reserved=0, access=0):
        if isinstance(hive, Key):
            return Key('entry')
        calls.append((hive, access))
        return Key('app' if 'App Paths' in path else 'uninstall')
    def query(key, name):
        if key.kind == 'app': return str(tmp_path / '应用 路径/GD2.exe'), 1
        return ('GX Works2' if name == 'DisplayName' else str(tmp_path / '安装 目录')), 1
    registry = SimpleNamespace(HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2, KEY_READ=4,
        KEY_WOW64_32KEY=8, KEY_WOW64_64KEY=16, OpenKey=open_key, QueryValueEx=query,
        QueryInfoKey=lambda key: (1,), EnumKey=lambda key, index: 'gx')
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    paths = GXWorks2Finder._registered_executables()
    assert {hive for hive, _ in calls} == {1, 2}
    assert {access for _, access in calls} == {12, 20}
    assert tmp_path / '应用 路径/GD2.exe' in paths
    assert tmp_path / '安装 目录/GPPW2/GD2.exe' in paths


def test_new_project_gui_initialization_preserves_source_and_workspace_ranges():
    from gxw.project_templates import blank_fbd_baseline
    from gxw.offline_project import read_offline_project
    from gxw.project_metadata import project_gui_configuration, write_gui_system_variables, initialize_created_project_gui
    from gxw.project_writer import write_project_replacements
    from gxw.visible_engineering import source_projection
    raw = blank_fbd_baseline('FX3U')
    project = read_offline_project(raw)
    name = next(name for name in project.streams if name.casefold() == 'gppw2.gpj')
    original = project.streams[name]
    gui = project_gui_configuration(raw)
    ranges = {key: (0xffffffff, 0xffffffff) for key in gui['workspace_ranges'] if key not in {'R', 'W', 'B'}}
    empty = write_gui_system_variables(original, ranges, cpu='FX3U/FX3UC')
    uninitialized = write_project_replacements(raw, {name: (project.mapping[name], original, empty)}, invalidate=False).data
    assert project_gui_configuration(uninitialized)['status'] != 'matched'
    fixed = initialize_created_project_gui(uninitialized)
    assert project_gui_configuration(fixed)['status'] == 'matched'
    assert source_projection(fixed) == source_projection(uninitialized)
    assert initialize_created_project_gui(fixed) == fixed


@pytest.mark.parametrize('allocation_first', [False, True])
def test_gui_range_edit_preserves_repeated_native_option_sections(allocation_first):
    from gxw.project_metadata import write_gui_system_variables
    allocation = ('[Option]\r\n\tSystemVariable:\r\n'
                  '\t\tDMin\tTYPE_DWORD\t10\r\n\t\tDMax\tTYPE_DWORD\t19\r\n'
                  '\t\tWordDevice\tTYPE_WORD\t0\r\n\t\tBitDevice\tTYPE_WORD\t3\r\n')
    other = '[Option]\r\n\tOptionEditor:\r\n\t\tTitle\tTYPE_STRING\t"配置"\r\n'
    text = (allocation + other if allocation_first else other + allocation) + '\0'
    changed = write_gui_system_variables(text.encode('utf-16le'), {'D': (10, 29)}, cpu='FX3U/FX3UC')
    assert changed.decode('utf-16le') == text.replace('DMax\tTYPE_DWORD\t19', 'DMax\tTYPE_DWORD\t29')


def test_offline_template_rejects_incompatible_inactive_register_pool():
    import struct
    from gxw.models import GXWFormatError
    from gxw.project_templates import blank_fbd_baseline
    from gxw.offline_project import read_offline_project
    from gxw.project_metadata import initialize_created_project_gui, read_project_system_variables, project_gui_configuration
    from gxw.project_writer import write_project_replacements

    raw = blank_fbd_baseline('FX3U')
    project = read_offline_project(raw)
    name = next(name for name in project.streams if name.endswith('.prj'))
    original = project.streams[name]
    offset = read_project_system_variables(original)['offset'] + 8  # R pair in native record.
    metadata = bytearray(original)
    struct.pack_into('<II', metadata, offset, 512, 7999)
    raw = write_project_replacements(raw, {name: (project.mapping[name], original, bytes(metadata))}, invalidate=False).data
    # The offline initializer mirrors the active D/M selectors. It cannot silently
    # discard an incompatible workspace allocation via the retired COM setter.
    assert project_gui_configuration(raw)['differences']['R']['workspace'] == [512, 7999]
    with pytest.raises(GXWFormatError, match='GUI ranges differ from its workspace'):
        initialize_created_project_gui(raw)


@pytest.mark.parametrize('missing_result', [False, True])
def test_uncertain_native_compilation_is_not_converted_to_fallback(tmp_path, monkeypatch, missing_result):
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave, WorkspaceSaveError
    (tmp_path / 'program.gxw').write_bytes(b'candidate')
    metadata = {'target_mode': 'st', 'plc_model': 'FX3U', 'delivery_requested': True,
                'artifacts': {'gxw': 'program.gxw'}, 'validation': {}}
    monkeypatch.setattr(delivery, 'installation', lambda: Path('E:/GX/GD2.exe'))
    def timeout(self, raw):
        error = WorkspaceSaveError('原生工作区没有返回完整结果。' if missing_result else '本次原生工作区操作超时，隔离进程已停止。')
        if missing_result: error.preserve_delivery = True
        raise error
    monkeypatch.setattr(NativeWorkspaceSourceSave, 'compile_project', timeout)
    with pytest.raises(WorkspaceSaveError, match='完整结果' if missing_result else '超时'):
        delivery.finalize_saved(tmp_path, metadata)
    assert metadata['delivery']['actual_format'] == 'gxw'
    assert not metadata['delivery']['degraded']


def test_interrupted_delivery_retains_its_allocated_files_and_recovery_location(tmp_path, monkeypatch):
    from application.engineering_session import EngineeringSession
    from agent_runtime.messages import ToolCall
    from tests.test_generation_workflow import _ladder
    from gxw.project_templates import blank_ladder_baseline
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave, WorkspaceSaveError
    monkeypatch.setattr(delivery, 'installation', lambda: Path('E:/GX/GD2.exe'))
    monkeypatch.setattr(delivery, 'create_blank', lambda *args, **kwargs: blank_ladder_baseline('FX3U'))
    def timeout(self, raw): raise WorkspaceSaveError('Native compile timeout')
    monkeypatch.setattr(NativeWorkspaceSourceSave, 'compile_project', timeout)
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        session.invoke(ToolCall('create', 'create_project', {'name': 'Interrupted', 'plc_model': 'FX3U', 'target_mode': 'ladder'}))
        result = session.invoke(ToolCall('generate', 'create_program_candidate', {'ladder': _ladder()}))
        assert result.is_error
        proposal, = session.service.proposals.list(session.project_id)
        assert proposal['status'] == 'interrupted'
        retained = session.service.proposals._load(proposal['id'])['result']['observation']['delivery_output']
        assert (Path(retained['directory']) / 'program.gxw').is_file()
        assert not session.service.projects.raw_project(session.project_id)['active_version_id']


@pytest.mark.parametrize('mode', ['fbd', 'sfc'])
def test_web_structured_source_preview_and_saved_fallback_use_public_contract(tmp_path, missing_template, mode):
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from tests.test_web_api import _app, ORIGIN
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    service = WorkbenchService(workspace, state)
    if mode == 'fbd':
        arguments = {'operation': 'generate', 'model': _new_fbd_model()}
    else:
        arguments = {'operation': 'generate', 'graph_edits': [{'kind': 'rebuild', 'symbols': [
            {'kind': 'initial_step', 'x': 0, 'y': 0, 'number': 0},
            {'kind': 'transition', 'x': 0, 'y': 1, 'number': 0},
            {'kind': 'jump', 'x': 0, 'y': 2, 'number': 0}]}]}
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project = client.post('/api/projects', json={'name': 'Source', 'plc_model': 'FX3U',
            'target_mode': mode}, headers=headers).json()
        result = service.agent_call({'project_id': project['id'], 'version_id': None,
            'name': 'create_' + mode + '_candidate', 'arguments': arguments, 'call_id': 'new-source'})
        proposal = result['proposal_id']
        preview = client.get('/api/proposals/' + proposal + '/preview')
        assert preview.status_code == 200, preview.text
        assert preview.json()['program']['kind'] == 'source_candidate'
        accepted = client.post('/api/proposals/' + proposal + '/decision', json={'decision': 'accept'}, headers=headers)
        assert accepted.status_code == 200, accepted.text
        version = accepted.json()['proposal']['result']['version_id']
        program = client.get(f'/api/projects/{project["id"]}/versions/{version}/program')
        assert program.status_code == 200, program.text
        assert program.json()['source'] == preview.json()['program']['source']
        saved = client.get('/api/projects/' + project['id']).json()['versions'][0]
        assert saved['delivery']['primary_artifact'] == mode
        assert saved['delivery']['degraded']
        summary = client.get(f'/api/projects/{project["id"]}/versions/{version}/delivery')
        assert summary.status_code == 200, summary.text


@pytest.mark.parametrize('mode', ['st', 'sfc', 'fbd'])
def test_web_new_source_generation_saves_shared_delivery_without_native_install(tmp_path, monkeypatch, offline, mode):
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    import application.model_api as model_api
    from tests.test_web_api import _app, _complete, _Provider, ORIGIN
    source = {'operation': 'generate', 'st_text': 'Y0 := X0;', 'declarations': [
        {'name': 'local_flag', 'data_type': 'BOOL', 'class_name': 'VAR'}]} if mode == 'st' else {
        'operation': 'generate', 'graph_edits': [{'kind': 'rebuild', 'symbols': [
            {'kind': 'initial_step', 'x': 0, 'y': 0, 'number': 0},
            {'kind': 'transition', 'x': 0, 'y': 1, 'number': 0},
            {'kind': 'jump', 'x': 0, 'y': 2, 'number': 0}]}]}
    if mode == 'fbd':
        source = {'summary': 'New FBD', 'model': _new_fbd_model()}
    requests = []
    def respond(*args, **kwargs):
        requests.append(args)
        return SimpleNamespace(message=SimpleNamespace(content=json.dumps(source)))
    monkeypatch.setattr(model_api, '_request_model', respond)
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    provider = _Provider()
    service = WorkbenchService(workspace, state, model_factory=lambda: (provider, {'model': provider.profile['model']}))
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project = client.post('/api/projects', json={'name': 'Generate source', 'plc_model': 'FX3U',
            'target_mode': mode}, headers=headers).json()
        service.store.set_confirmed_spec(project['id'], {'schema_version': 4, 'summary': 'X0 drives Y0',
            'io_table': [{'address': 'X0', 'kind': 'X', 'label': 'Input'}, {'address': 'Y0', 'kind': 'Y', 'label': 'Output'}],
            'parameters': [], 'selected_approach': {'approach_id': 'user', 'name': 'Direct'}})
        _, output = _complete(client, service, client.post('/api/jobs', json={'kind': 'generation',
            'project_id': project['id'], 'request_id': 'generate-source', 'text': 'X0 drives Y0'}, headers=headers))
        assert len(requests) == 1
        receipt = output['generation']['delivery']
        assert receipt['degraded'] is (mode != 'fbd')
        assert receipt['primary_artifact'] == ('gxw' if mode == 'fbd' else mode)
        saved = service.projects.raw_version(project['id'], output['version_id'])
        if mode == 'st':
            candidate = json.loads(service.projects.artifact(project['id'], saved['id'], 'source_candidate').read_bytes())
            assert candidate['declarations'] == source['declarations']
        else:
            preview = client.get('/api/proposals/' + output['proposal_id'] + '/preview')
            assert preview.status_code == 200, preview.text


@pytest.mark.parametrize('literal', ['HFFFF', 'H0FFFF', 'HABC', 'H0000'])
def test_ladder_gxw_readback_accepts_only_hex_literal_leading_zero_spelling(literal):
    from gxw.ladder_program_writer import build_ladder_project, _record_identity, _row_identity
    from gxw.offline_project import read_offline_project, read_ordered_program
    program = SimpleNamespace(device_comments={}, instructions=[
        SimpleNamespace(mnemonic='MOV', operands=(literal, 'D900')),
        SimpleNamespace(mnemonic='MOV', operands=('K0', 'D901'))])
    result = build_ladder_project(program, plc_model='FX3U')
    listing = read_ordered_program(read_offline_project(result.data), result.program)['listing']
    actual = [_record_identity(row) for row in listing.instructions if row.mnemonic != 'END']
    assert actual == [_row_identity({'op': 'MOV', 'args': [literal, 'D900']}),
                      _row_identity({'op': 'MOV', 'args': ['K0', 'D901']})]
    if literal == 'HFFFF':
        assert listing.instructions[0].operands[0].text == 'H0FFFF'


def test_ladder_gxw_readback_still_rejects_instruction_reordering(monkeypatch):
    import gxw.ladder_program_writer as writer
    from gxw.models import GXWFormatError
    read = writer.read_ordered_program
    reads = 0
    def reordered(*args, **kwargs):
        nonlocal reads
        result = read(*args, **kwargs)
        reads += 1
        if reads == 2:
            result = dict(result)
            records = list(result['listing'].records)
            records[0], records[1] = records[1], records[0]
            result['listing'] = SimpleNamespace(records=records)
        return result
    monkeypatch.setattr(writer, 'read_ordered_program', reordered)
    program = SimpleNamespace(device_comments={}, instructions=[
        SimpleNamespace(mnemonic='MOV', operands=('HFFFF', 'D900')),
        SimpleNamespace(mnemonic='MOV', operands=('K0', 'D901'))])
    with pytest.raises(GXWFormatError, match='does not read back'):
        writer.build_ladder_project(program, plc_model='FX3U')


@pytest.mark.parametrize('changed', [['HFFFE', 'D900'], ['K65535', 'D900'], ['HFFFF', 'D901']])
def test_ladder_gxw_readback_hex_normalization_keeps_values_kinds_and_targets(changed):
    from gxw.ladder_program_writer import _row_identity
    expected = _row_identity({'op': 'MOV', 'args': ['H0FFFF', 'D900']})
    assert _row_identity({'op': 'MOV', 'args': changed}) != expected
