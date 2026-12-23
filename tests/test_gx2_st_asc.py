# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Generated source, GX2 ASC transfer, and confirmed version outcomes."""

import json

import pytest

from application import gxw_delivery as delivery
from gxworks2 import asc_import, st_asc
from plc.st_candidate import prepare_source_candidate
from plc.st_validation import inspect_st_program

BUNDLE = """TYPE SampleRecord : STRUCT rawValue : INT; END_STRUCT END_TYPE
FUNCTION F_Adjust : INT
VAR_INPUT Sum : INT; OffsetArg : INT; END_VAR
(* Sum is an input. *)
F_Adjust := Sum - OffsetArg;
END_FUNCTION
FUNCTION_BLOCK FB_Test
VAR_INPUT iValue : INT; END_VAR
VAR_OUTPUT qFlag : BOOL; END_VAR
qFlag := iValue > 0;
END_FUNCTION_BLOCK
PROGRAM SortSamples
VAR sample : SampleRecord; meter : FB_Test; END_VAR
sample.rawValue := 12;
meter(iValue := F_Adjust(OffsetArg := 2, Sum := sample.rawValue), qFlag => lamp);
END_PROGRAM"""
LAMP = {'name': 'lamp', 'class_name': 'VAR_GLOBAL', 'device': 'Y10', 'data_type': 'BOOL'}


def build(text=BUNDLE, cpu='FX3U'):
    return prepare_source_candidate(text, [LAMP], plc_model=cpu)


def test_asc_line_comments_follow_syntax_ranges_and_preserve_crlf():
    text = ("PROGRAM Main\r\nVAR sText : STRING; END_VAR\r\n(* 保留 // 原文 *)\r\n"
            "sText := 'http://abc'; // 注释 (* 内容 *)\r\nEND_PROGRAM // 结束")
    candidate, report = prepare_source_candidate(text, plc_model='L02')
    expected = text.replace('// 注释 (* 内容 *)', '(* 注释 ( * 内容 * ) *)').replace('// 结束', '(* 结束 *)')
    assert candidate['source_text'] == expected
    change, = report['source_corrections']
    assert change['code'] == 'ST_GX2_LINE_COMMENT' and change['line'] == 4
    same, checked = prepare_source_candidate(expected, plc_model='L02')
    assert same == candidate and 'source_corrections' not in checked


@pytest.mark.parametrize('cpu', ['FX3U', 'L02', 'Q03UDV'])
def test_signed_device_comparison_and_complementary_coil_are_lowered_in_place(cpu):
    text = """PROGRAM ScanMain
VAR iCompareD21 : INT; END_VAR
IF X0 THEN
    D21 := D21 + 1;
    IF D21 < 30000 THEN D20 := 1; END_IF;
END_IF;
IF X2 THEN Y3 := FALSE; ELSE Y3 := TRUE; END_IF;
END_PROGRAM"""
    result, checked = prepare_source_candidate(text, plc_model=cpu)
    source = result['source_text']
    assert 'iCompareD212 : INT;' in source
    assert 'D21 := D21 + 1;\n    iCompareD212 := D21;\n    IF iCompareD212 < 30000' in source
    assert 'Y3 := NOT(X2);' in source and source.count('Y3 :=') == 1
    assert [row['code'] for row in checked['source_corrections']] == [
        'ST_GX2_INT_COMPARISON', 'ST_SINGLE_OUTPUT_WRITE']
    assert prepare_source_candidate(source, plc_model=cpu)[0] == result


def test_early_output_reset_is_removed_only_when_overwritten_without_observers():
    source = """PROGRAM ScanMain
IF X0 THEN D0 := 0; Y3 := FALSE; END_IF;
Y3 := X1;
END_PROGRAM"""
    def lower(text):
        return prepare_source_candidate(text, plc_model='L02')[0]['source_text']
    assert 'Y3 := FALSE;' not in lower(source)
    for middle in ('Y4 := Y3;', 'Y4 := Y03;', 'IF X2 THEN RETURN; END_IF;'):
        text = source.replace('Y3 := X1;', middle + '\nY3 := X1;')
        assert lower(text) == text
    for text in (source.replace('D0 := 0; ', ''), source.replace('Y3 := X1;', 'IF X1 THEN Y3 := TRUE; END_IF;')):
        assert lower(text) == text


@pytest.mark.parametrize('cpu', ['FX1N', 'L02', 'Q03UDV'])
def test_bit_string_counters_are_rejected_before_native_import(cpu):
    source = ('PROGRAM Main\nVAR bits : WORD; n : INT; END_VAR\n'
              'bits := bits - 1;\nbits := 1 + bits;\nCASE bits OF 1: n := 0; END_CASE;\nbits := n;\nEND_PROGRAM')
    report = inspect_st_program(source, plc_model=cpu)
    errors = [row for row in report['findings'] if row['code'] == 'ST_TYPE']
    assert [row['line'] for row in errors] == [3, 4, 5, 6]
    assert all(row['severity'] == 'error' and 'INT' in row['suggested_fix'] for row in errors)
    with pytest.raises(ValueError, match='WORD := INT'):
        prepare_source_candidate(source, plc_model=cpu)
    valid = ('PROGRAM Main\nVAR bits : WORD; mask : WORD; n : INT; END_VAR\n'
             'bits := bits AND mask; n := n + 1; D0 := D0 - 1;\nEND_PROGRAM')
    assert prepare_source_candidate(valid, plc_model=cpu)[1]['status'] == 'passed'


@pytest.mark.parametrize('op', ['+', '-', '*', '/', 'MOD'])
def test_gx2_bit_string_pair_is_not_numeric_even_when_types_match(op):
    text = f'VAR bits : WORD; mask : WORD; END_VAR\nbits := bits {op} mask;'
    report = inspect_st_program(text, plc_model='L02')
    assert any(row['code'] == 'ST_TYPE' and op in row['message'] for row in report['findings'])


def test_lower_by_interface_recheck_corrected_text_and_preserve_original_scope():
    candidate, report = build()
    src = candidate['source_text']
    assert 'F_Adjust(sample.rawValue, 2)' in src
    assert 'lamp := meter.qFlag;' in src
    assert 'F_Adjust := iSumValue - OffsetArg;' in src
    assert '(* Sum is an input. *)' in src and 'END_STRUCT;' in src
    assert {r['code'] for r in report['source_corrections']} == {
        'ST_FUNCTION_POSITIONAL',
        'ST_FB_OUTPUT_READ',
        'ST_RESERVED_NAME',
        'ST_END_STRUCT_SEMICOLON',
    }
    assert report['status'] == 'passed'
    same, clean = build(src)
    assert same == candidate and 'source_corrections' not in clean
    original = inspect_st_program(BUNDLE.replace('END_STRUCT ', 'END_STRUCT; '), plc_model='FX3U')
    assert {'ST_FUNCTION_POSITIONAL', 'ST_RESERVED_NAME'} <= {f['code'] for f in original['findings']}


@pytest.mark.parametrize('cpu,base,index,expected', [
    ('FX1N', 'BOOL', 'idx', True), ('FX1N/FX1NC', 'BOOL', 'idx', True),
    ('FX1N', 'BOOL', '0', False), ('FX1N', 'INT', 'idx', False),
    ('L02', 'BOOL', 'idx', False), ('FX5U', 'BOOL', 'idx', False),
])
def test_fx1n_native_index_feedback_is_type_and_cpu_specific(cpu, base, index, expected):
    text = (f'PROGRAM App VAR idx : INT; aFlags : ARRAY [0..3] OF {base}; val : {base}; END_VAR\n'
            f'val := aFlags[{index}];\nEND_PROGRAM')
    report = inspect_st_program(text, plc_model=cpu)
    rows = [f for f in report['findings'] if f['code'] == 'ST_BOOL_ARRAY_INDEX']
    assert bool(rows) == expected, report
    if expected:
        assert rows[0]['line'] == 2 and 'F0160' in rows[0]['suggested_fix'] and rows[0]['severity'] == 'warning'


def test_asc_form_and_device_radix_from_target():
    for cpu, iec in [('FX3U', '%QX8'), ('Q03UDV', '%QX16'), ('L02', '%QX16')]:
        candidate, _ = build(cpu=cpu)
        plan = st_asc.plan_asc(candidate, cpu)
        text = plan.data.decode('gbk')
        assert 'SampleRecord:\r\n' in text and text.count("'ST'\r\nBODY\r\n") == 3
        assert text.count('\r\nEND_BODY\r\n') == 3
        assert 'lamp AT ' + iec + ': BOOL;' in text
        assert 'PROGRAM SortSamples WITH TaskScan: scProgramType' in text
        assert 'SINGLE:=TRUE, INTERVAL:=T#0ms, PRIORITY:=31' in text
        assert text.count('meter: FB_Test;') == 1
        assert not any(x in text for x in ('END_STRUCT\r\n', '=>', '\r\r\n'))


def test_fx_negated_int_division_is_scoped_grouped_and_visible_before_generation():
    expr = '- ((0 - iTotal) / iCount)'
    code = f"""PROGRAM MeanTest
VAR iTotal : INT; iCount : INT; iMean : INT; END_VAR
iMean := 2 * {expr};
END_PROGRAM"""
    (finding,) = [
        f
        for f in inspect_st_program(code, plc_model='FX3U')['findings']
        if f['code'] == 'ST_NEGATED_INT_QUOTIENT'
    ]
    assert finding['line'] == 3 and '0 -' in finding['suggested_fix']
    converted, check = build(code)
    corrected = code.replace(expr, f'(0 {expr})')
    assert converted['source_text'] == corrected
    assert check['source_corrections'][0]['code'] == 'ST_NEGATED_INT_QUOTIENT'
    assert 'source_corrections' not in build(corrected)[1]
    assert build(code, 'Q03UDV')[0]['source_text'] == code
    for other in (
        code.replace(': INT', ': DINT'),
        code.replace(expr, '-iTotal'),
        code.replace(expr, '-32'),
    ):
        assert build(other)[0]['source_text'] == other


def test_fx3u_signed_integer_conversions_check_both_widths_and_call_shape():
    text = """PROGRAM Counts
VAR iValue : INT; diValue : DINT; END_VAR
diValue := INT_TO_DINT(iValue) * INT_TO_DINT(75);
iValue := DINT_TO_INT(diValue MOD INT_TO_DINT(10));
END_PROGRAM"""
    candidate, report = build(text)
    assert report['semantic'] == 'passed' and candidate['source_text'] == text
    for invalid in ('TRUE', 'diValue', 'iValue, 1', 'DINT#1'):
        with pytest.raises(ValueError, match='INT_TO_DINT'):
            build(text.replace('INT_TO_DINT(iValue)', f'INT_TO_DINT({invalid})'))
    with pytest.raises(ValueError, match='ST_TYPE'):
        build(text.replace('iValue := DINT_TO_INT', 'diValue := DINT_TO_INT'))


def test_reset_and_multiple_writes_use_one_output_after_final_loop_terminator():
    code = """PROGRAM Scan
VAR iIdx : INT; END_VAR
lamp := FALSE;
FOR iIdx := 0 TO 4 DO
    IF NOT X0 THEN lamp := TRUE; END_IF;
END_FOR; (* last loop *)
END_PROGRAM"""
    candidate, report = build(code)
    src = candidate['source_text']
    assert src.count('lamp :=') == 1 and 'NOT(X0)' in src
    assert 'END_FOR; (* last loop *)' in src
    assert src.index('END_FOR;') < src.index('lamp := lampNext;') < src.index('END_PROGRAM')
    assert ';;' not in src
    assert {'ST_SINGLE_OUTPUT_WRITE', 'ST_NOT_GROUP'} == {f['code'] for f in report['source_corrections']}
    # A read in the same scan prevents delayed publication.
    candidate, report = build(code.replace('NOT X0', 'NOT lamp'))
    assert 'lampNext' not in candidate['source_text']
    for text in (
        code.replace('FALSE', 'TRUE'),
        code.replace('NOT X0', 'NOT Y10'),
        code.replace('lamp := FALSE;', 'lamp := FALSE; IF X1 THEN RETURN; END_IF;'),
    ):
        assert 'lampNext' not in build(text)[0]['source_text']


@pytest.mark.parametrize(
    'change', [('OffsetArg := 2', 'MissingArg := 2'), ('qFlag => lamp', 'iValue => lamp')]
)
def test_invalid_interface_is_not_erased_by_lowering(change):
    with pytest.raises(ValueError, match='ST_CALL_ARGUMENT'):
        build(BUNDLE.replace(*change))


def test_asc_rejects_address_conflict_and_lossy_codepage():
    candidate, _ = build()
    candidate['declarations'][0]['iec_address'] = '%QX9'
    with pytest.raises(st_asc.ASCError, match='不一致'):
        st_asc.plan_asc(candidate, 'FX3U')
    candidate, _ = build(BUNDLE.replace('(* Sum', '(* 🚦 Sum'))
    with pytest.raises(st_asc.ASCError, match='936'):
        st_asc.plan_asc(candidate, 'FX3U')


def test_asc_verify_ignores_success_popup_when_pou_or_task_missing(monkeypatch):
    plan = st_asc.plan_asc(build()[0], 'FX3U')
    monkeypatch.setattr(st_asc, 'project_context_snapshot', lambda _: {'cpu': 'FX3U', 'pous': []})
    with pytest.raises(st_asc.ASCError, match='程序单元'):
        plan.verify(b'incomplete')


def test_scan_registration_requires_the_exact_entry_and_rechecks_the_execution_group():
    from types import SimpleNamespace

    driver = SimpleNamespace(_text=lambda name: name)
    plan = SimpleNamespace(cpu='Q03UDV', task='TaskScan', program='SortSamples')
    scan = ('nav_settings', 'nav_scan_program', 'MAIN', 'TaskScan', 'SortSamples')
    unassigned = (scan[0], 'nav_no_execution_type', *scan[2:])
    assert asc_import._entry_path(driver, [unassigned], plan, allow_unassigned=True) == unassigned
    assert asc_import._entry_path(driver, [scan], plan) == scan
    for invalid in ([unassigned], [scan, unassigned], [scan[:-1] + ('Other',)], []):
        with pytest.raises(st_asc.ASCError):
            asc_import._entry_path(driver, invalid, plan)
    with pytest.raises(st_asc.ASCError):
        asc_import._entry_path(
            driver, [(scan[0], 'nav_standby_program', *scan[2:])], plan, allow_unassigned=True
        )
    plan.cpu = 'FX3U'
    execution = (scan[0], 'nav_execution', *scan[2:])
    assert asc_import._entry_path(driver, [execution], plan) == execution
    with pytest.raises(st_asc.ASCError):
        asc_import._entry_path(driver, [unassigned], plan, allow_unassigned=True)


@pytest.mark.parametrize('empty', [True, False])
def test_focus_retry_only_on_own_empty_idle_frame(empty, monkeypatch):
    from unittest.mock import Mock

    driver = Mock(timeout=30)
    driver._empty_warm_frame.return_value = empty
    driver._dialogs.return_value = []
    driver._window.return_value.is_enabled.return_value = True
    error = asc_import.NativeEngineeringDriverError('focus', observation={'dialogs': []})
    focus = Mock(side_effect=[error, None])
    monkeypatch.setattr(asc_import.EngineeringWindow, '_foreground', focus)
    if empty:
        asc_import._activate_empty_frame(driver)
        assert focus.call_count == 2
    else:
        with pytest.raises(asc_import.NativeEngineeringDriverError):
            asc_import._activate_empty_frame(driver)
        assert focus.call_count == 1
    assert driver.timeout == 30
    driver._command.assert_not_called()


def staged(tmp_path):
    candidate, checked = build()
    payload = delivery.fallback(tmp_path, 'st', 'FX3U', candidate, None)
    meta = payload['metadata']
    meta.update(
        semantic_validation=checked, artifacts={k: v['path'] for k, v in payload['artifacts'].items()}
    )
    return meta


def test_source_only_without_ide_preserves_asc_and_checks(tmp_path, monkeypatch):
    meta = staged(tmp_path)
    monkeypatch.setattr(delivery, 'installation', lambda: None)
    delivery.finalize_saved(tmp_path, meta)
    assert meta['delivery']['degraded'] and meta['delivery']['actual_format'] == 'txt'
    assert meta['artifacts']['asc'] == 'program.asc' and 'gxw' not in meta['artifacts']
    assert meta['validation']['asc_import'] == 'not_run' and meta['validation']['cold_reopen'] == 'not_run'
    assert meta['semantic_validation']['source_corrections']


def test_asc_feedback_distinguishes_allocation_conflict_from_duplicate_coil():
    from application.st_delivery import _diagnostics

    rows = [
        {'code': 'F1028', 'data_name': 'Process', 'severity': 'Error', 'message': 'address conflict'},
        {'code': 'C9300', 'data_name': 'Process', 'severity': 'CheckWarning', 'message': 'M609'},
    ]
    conflict, duplicate = _diagnostics({'diagnostics': {'rows': rows}})
    assert conflict['severity'] == 'error' and conflict['source_name'] == 'Process'
    assert '自动分配范围' in conflict['suggested_fix']
    assert duplicate['severity'] == 'warning' and duplicate['message'] == 'M609'
    assert duplicate['native_severity'] == 'CheckWarning'
    assert '软元件' in duplicate['suggested_fix']


def test_missing_native_warning_counts_are_not_reported_as_zero():
    from application.engineering_delivery import native_compile_summary

    for missing in ('warnings', 'check_warnings'):
        counts = dict(errors=0, warnings=0, check_warnings=0, check_program_enabled=True)
        del counts[missing]
        summary = native_compile_summary(**counts)
        assert summary[missing] is None and summary['warning_total'] is None
        assert '警告合计 未知' in summary['message']


def test_web_full_st_asc_is_prepared_on_accept_and_available_for_download(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from application.workbench import WorkbenchService
    from tests.test_web_api import ORIGIN, _app

    calls = []

    def unavailable(plan, report, notify):
        calls.append(plan.data)
        raise asc_import.ASCUnavailable('已有 GX Works2 窗口')

    monkeypatch.setattr(delivery, 'installation', lambda: 'GD2.exe')
    monkeypatch.setattr(asc_import, 'generate_asc_project', unavailable)
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    service = WorkbenchService(workspace, state)
    with TestClient(_app(workspace, state, service=service), base_url=ORIGIN) as client:
        headers = {'Origin': ORIGIN}
        project = client.post(
            '/api/projects',
            json={'name': 'Samples', 'plc_model': 'FX3U', 'target_mode': 'st'},
            headers=headers,
        ).json()['id']
        proposal = service.agent_call(
            {
                'project_id': project,
                'version_id': None,
                'name': 'create_st_candidate',
                'arguments': {'operation': 'generate', 'st_text': BUNDLE, 'declarations': [LAMP]},
                'call_id': 'samples',
            }
        )['proposal_id']
        preview = client.get('/api/proposals/' + proposal + '/preview')
        assert preview.status_code == 200 and 'meter.qFlag' in preview.text and not calls
        saved = client.post(
            '/api/proposals/' + proposal + '/decision', json={'decision': 'accept'}, headers=headers
        )
        assert saved.status_code == 200, saved.text
        version = saved.json()['proposal']['result']['version_id']
        download = client.get(f'/api/projects/{project}/versions/{version}/artifacts/asc')
        assert download.status_code == 200 and calls == [download.content]


@pytest.mark.parametrize('stage', ['asc_import', 'compile', 'cold_reopen', 'completed'])
def test_confirmed_asc_reports_each_phase_and_does_not_repeat(tmp_path, monkeypatch, stage):
    from application import native_st

    meta = staged(tmp_path)
    monkeypatch.setattr(delivery, 'installation', lambda: 'GD2.exe')
    calls = []

    def native(plan, report, notify):
        calls.append(plan)
        report.update(phase='asc_import')
        if stage == 'asc_import':
            raise st_asc.ASCError('缺少声明')
        failed = stage == 'compile'
        report.update(
            program='SortSamples.程序.pou',
            asc_import='passed',
            gx_compile='failed' if failed else 'passed',
            native_save='passed',
            phase='cold_reopen',
            counts={'Error': int(failed), 'Warning': 2, 'CheckWarning': 3},
        )
        if failed:
            report['diagnostics'] = {
                'rows': [
                    {'code': 'C1028', 'severity': 'Error', 'message': '未定义', 'data_name': 'SortSamples'}
                ]
            }
        if stage == 'cold_reopen':
            raise st_asc.ASCError('重开结果不一致')
        report.update(
            phase='completed',
            cold_reopen='passed',
            task_path=('MAIN', 'TaskScan', 'SortSamples'),
            execution_type='execution',
        )
        return b'saved'

    def project(output, **kwargs):
        assert kwargs['program_name'] == 'SortSamples.程序.pou'
        assert kwargs['imported'] == b'saved'
        (output / 'program.gxw').write_bytes(kwargs['imported'])
        return {
            'artifacts': {'gxw': {'path': 'program.gxw'}, 'st': {'path': 'program.st'}},
            'metadata': {
                'program_name': kwargs['program_name'],
                'validation': {'source_readback': 'matched'},
            },
        }

    monkeypatch.setattr(asc_import, 'generate_asc_project', native)
    monkeypatch.setattr(native_st, 'prepare_candidate', project)
    delivery.finalize_saved(tmp_path, meta)
    delivery.finalize_saved(tmp_path, meta)
    assert len(calls) == 1
    validation = meta['validation']
    assert validation['source_corrections']
    assert validation['asc_import'] == ('failed' if stage == 'asc_import' else 'passed')
    if stage == 'asc_import':
        assert 'native_summary' not in validation
    else:
        summary = validation['native_summary']
        assert summary['errors'] == int(stage == 'compile')
        assert (summary['warnings'], summary['check_warnings'], summary['warning_total']) == (2, 3, 5)
        assert summary['message'] in validation['messages']
    if stage == 'completed':
        assert meta['artifacts']['st_source'] == 'program.txt' and meta['artifacts']['gxw'] == 'program.gxw'
        assert validation['cold_reopen'] == 'passed' and meta['delivery']['primary_artifact'] == 'gxw'
        assert validation['task_path'] == ['MAIN', 'TaskScan', 'SortSamples']
        assert validation['execution_type'] == 'execution'
        assert 'activation_blocked' not in meta
    else:
        assert meta['activation_blocked'] and 'gxw' not in meta['artifacts']
        if stage == 'compile':
            assert validation['gx_compile'] == 'failed' and validation['cold_reopen'] == 'passed'
            assert 'rejected_gxw' in meta['artifacts']
            detail = json.loads((tmp_path / 'native_diagnostics.json').read_bytes())['findings'][0]
            assert detail['source_name'] == 'SortSamples' and '位置' in detail['suggested_fix']
        if stage == 'cold_reopen':
            assert validation['gx_compile'] == 'passed' and validation['cold_reopen'] != 'passed'


def test_st_project_contract_and_keyed_repair(tmp_path, monkeypatch):
    from agent_runtime.messages import ToolCall
    from application.engineering_session import EngineeringSession

    monkeypatch.setattr(delivery, 'installation', lambda: 'GD2.exe')
    calls = []

    def native(plan, report, notify):
        calls.append(plan)
        report.update(phase='open', session={'pid': 123, 'exited': True})
        raise st_asc.ASCError('window not ready')

    monkeypatch.setattr(asc_import, 'generate_asc_project', native)
    with EngineeringSession(tmp_path / 'ws', state_dir=tmp_path / 'state') as session:
        def invoke(tool, **args):
            from uuid import uuid4
            return session.invoke(ToolCall(uuid4().hex, tool, args)).data

        project = dict(name='ST', plc_model='L02', target_mode='st')
        error = invoke('create_project', **project, native_project_type='GXWorks2')['error']
        assert 'native_project_type' in error['message'] and 'structured' in error['message']
        error = invoke('create_project', **project, use_labels=False)['error']
        assert error['code'] == 'INVALID_ARGUMENTS' and 'use_labels=true' in error['message']
        assert error['next_actions'][0]['arguments']['use_labels'] is True
        assert not session.project_id
        created = invoke('create_project', **project)['data']['project']
        assert created['native_project_type'] == 'structured' and created['use_labels']
        assert invoke('get_project_artifacts')['error']['code'] == 'NO_SAVED_VERSION'
        assert 'operation' in invoke('create_st_candidate', st_text=BUNDLE)['error']['message']
        assert 'st_text' in invoke('create_st_candidate', operation='generate')['error']['message']
        wrong = invoke('create_st_candidate', operation='edit_st_program', st_text='Y0 := X0;',
                       source_name='P.程序.pou', implementation_review={'context_document': 'old', 'manual_documents': []})
        assert 'implementation_review' in wrong['error']['message']
        orphan = invoke('create_st_candidate', operation='generate',
                        st_text='(* 启动 *)\nY0 := X0;\n  END_PROGRAM // 结束')['error']
        assert orphan['code'] == 'ST_SYNTAX_ERROR' and (orphan['line'], orphan['column']) == (3, 3)
        assert 'PROGRAM 和程序名' in orphan['suggested_fix']
        args = dict(operation='generate', st_text='PROGRAM Main\nY0 := X0;', request_key='draft')
        bad = invoke('create_st_candidate', **args)['error']
        assert bad['code'] == 'ST_SYNTAX_ERROR' and bad['line'] == 2 and 'END_PROGRAM' in bad['suggested_fix']
        assert 'request_key' in bad['retry_guidance']
        args['st_text'] += '\nEND_PROGRAM'
        conflict = invoke('create_st_candidate', **args)['error']
        assert conflict['code'] == 'GX2_REQUEST_CONFLICT'
        action = conflict['next_actions'][0]
        assert invoke(action['tool'], **action['arguments'])['data']['error']['code'] == bad['code']
        assert not calls
        args['request_key'] = 'corrected'
        result = invoke('create_st_candidate', **args)
        assert result['status'] == 'saved_native_diagnostic', result
        vid = result['version_id']
        assert result['data']['next_actions'][0]['arguments'] == {'version_id': vid}
        assert invoke('create_st_candidate', **args)['data']['request']['replayed']
        assert len(calls) == 1
        assert invoke('get_project_artifacts')['data']['version_id'] == vid
        assert invoke('read_st_project', program='Main')['data']['version_id'] == vid
        pid = session.project_id
    with EngineeringSession(tmp_path / 'ws', state_dir=tmp_path / 'state', project_id=pid) as session:
        status = invoke('get_operation_status', request_key='corrected')['data']
        assert status['activation_blocked'] and status['validation']['native_phase'] == 'open'
        assert invoke('create_st_candidate', **dict(args, request_key='retry'))['version_id'] != vid
        assert invoke('get_project_artifacts')['error']['code'] == 'VERSION_REQUIRED'
        assert invoke('read_st_project')['error']['code'] == 'VERSION_REQUIRED'
        source = invoke('read_st_project', version_id=vid)['data']
        assert source['activation_blocked'] and 'END_PROGRAM' in source['programs'][0]['st_text']
        assert invoke('read_st_project', version_id=vid, data_base64='AA==')['error']['code'] == 'INVALID_ARGUMENTS'
        assert invoke('get_project_artifacts', version_id='v0999')['error']['code'] == 'VERSION_NOT_FOUND'
        manifest = invoke('get_project_artifacts', version_id=vid)['data']
        assert manifest['activation_blocked'] and manifest['version_id'] == vid
        assert 'asc' in [item['id'] for item in manifest['artifacts']]
        assert not session.version_id and not session.service.projects.raw_project(pid).get('active_version_id')
        assert len(calls) == 2


def test_asc_completion_without_dialog_requires_new_program_in_owned_tree(monkeypatch):
    from types import SimpleNamespace

    picker, question, *_ = asc_import._CAPTIONS['zh-CN']
    prompts = iter([(SimpleNamespace(handle=1), picker, '', {1: ''}),
                    (SimpleNamespace(handle=2), 'GD2', question, {6: '', 7: ''})])
    answers = []
    entries = iter([[(('nav_pous', 'Programs', name), None)] for name in ('Other', 'MyProgram')])
    stale = RuntimeError('tree rebuilding')
    stale.hresult = -2147220992
    from unittest.mock import Mock
    tree = Mock(side_effect=[stale, (None, next(entries)), (None, next(entries))])
    monkeypatch.setattr(asc_import, '_modal', lambda driver: next(prompts, None))
    monkeypatch.setattr(asc_import, '_answer', lambda driver, modal, button: answers.append(button))
    monkeypatch.setattr(asc_import, '_tree', tree)
    monkeypatch.setattr(asc_import.EngineeringWindow, '_foreground', lambda self: None)

    def wait(check, message, **kwargs):
        result = check()
        if kwargs.get('timeout') == 90:
            assert not result
            assert not check()
            result = check()
        assert result, message
        return result

    driver = SimpleNamespace(native_ui_language='zh-CN', _command=lambda _: None, _file_name=lambda *_: None,
                             _text=lambda key: 'GD2' if key == 'application' else key, _idle=lambda: None,
                             _window=lambda: SimpleNamespace(is_enabled=lambda: True), _dialogs=lambda: [], _wait=wait)
    asc_import._import(driver, 'example.asc', 'MyProgram')
    assert answers == [6] and tree.call_count == 3


def test_current_version_compilation_is_not_inherited_by_uploads_or_stale_reads(monkeypatch):
    from agent_runtime.messages import ToolResult
    from agent_runtime.native_tools import _read_st_project
    from agent_runtime.runtime import public_tool_result_data
    from agent_runtime.tool_context import build_tool_context
    from gxw import fb_authoring

    monkeypatch.setattr(fb_authoring, 'st_program_snapshot', lambda raw: {
        'compilation': 'not_run', 'programs': [{'name': 'SortSamples', 'program': 'SortSamples.程序.pou'}]})
    monkeypatch.setattr('application.fbd.decode_upload', lambda _: b'other')
    version = {
        'id': 'v0001',
        'delivery': {'route': 'gx2_asc'},
        'validation': {
            'gx_compile': 'passed',
            'cold_reopen': 'passed',
            'source_readback': 'matched',
            'compile_state': 'current',
            'task_path': ['MAIN', 'TaskScan', 'SortSamples'],
            'execution_type': 'scan',
        },
    }
    context = build_tool_context({}, version=version, native_snapshot=b'saved')
    read = _read_st_project(context, {})
    assert _read_st_project(context, {'program': 'SortSamples'})['programs'][0]['program'] == 'SortSamples.程序.pou'
    assert read['compilation'] == 'passed' and read['compilation_source'] == 'saved_version'
    assert read['task_path'] == version['validation']['task_path']
    assert read['execution_type'] == 'scan'
    uploaded = _read_st_project(context, {'data_base64': 'other'})
    assert uploaded['compilation'] == 'not_run' and 'task_path' not in uploaded
    version['validation']['compile_state'] = 'stale'
    stale = build_tool_context({}, version=version, native_snapshot=b'edited')
    edited = _read_st_project(stale, {})
    assert edited['compilation'] == 'not_run'
    def public(snapshot):
        envelope = {'tool': 'read_st_project', 'ok': True, 'data': snapshot}
        return public_tool_result_data(ToolResult('read', 'read_st_project', '', envelope))['data']

    assert public(read)['compilation'] == 'passed'
    assert public(uploaded)['compilation'] == public(edited)['compilation'] == 'not_run'
    assert 'compilation' not in public({'compilation': {'debug': 'private'}})
