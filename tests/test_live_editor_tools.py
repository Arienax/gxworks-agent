# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_runtime.messages import ToolCall
from agent_runtime.plc_tools import build_default_tool_registry, build_tool_context
from agent_runtime.tool_policy import LIVE_EDITOR_READ_TOOL_NAMES, LIVE_EDITOR_TOOL_NAMES
from application.engineering_session import EngineeringSession
from gxworks2 import api as gx2
from gxworks2 import live_st as gx2_st
from gxworks2.engineering_errors import NativeEngineeringDriverError
from gxworks2.live_ladder import LiveLadderDiffError
from gxworks3 import live as gx3


GX2_TARGET = {'session_id': 'a' * 32, 'project_path': 'C:/Projects/Test.gxw'}
GX3_TARGET = {'process_id': 54, 'project_path': 'C:/Projects/Test.gx3', 'program': 'Main'}
GX2_ST = {**GX2_TARGET, 'cpu': 'Q03UDV', 'owner': 'Main', 'prefix': 'A := ', 'expected': '0',
          'suffix': ';', 'replacement': '1'}
GX2_ST_READ = {key: GX2_ST[key] for key in ('session_id', 'project_path', 'cpu', 'owner')}
LADDER = {**GX2_TARGET, 'program_name': 'Main'}
LD = {'op': 'LD', 'args': ['X0']}
OUT = {'op': 'OUT', 'args': ['Y0']}
DIFF = [{'step': 0, 'expected': LD, 'replacement': {'op': 'LDI', 'args': ['X1']},
          'before': None, 'after': OUT}]
RUNG = [LD, OUT]
INSERT = {'operation': 'insert_rung', 'step': 2, 'before': RUNG, 'after': None, 'replacement': RUNG}
DELETE = {'operation': 'delete_rung', 'step': 0, 'before': None, 'after': None, 'expected': RUNG}


def test_router_inventory_matches_local_mcp_discovery(tmp_path):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    skill = Path(__file__).resolve().parents[1] / 'skills' / 'gxworks-mcp-router'
    refs = skill / 'references'
    names = (refs / 'tool-names.txt').read_text(encoding='utf-8').splitlines()
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        discovered = [tool.name for tool in LocalMCPToolAdapter(session).list_tools()]
    assert sorted(names) == sorted(discovered)
    for path in (skill / 'SKILL.md', refs / 'tool-catalog.md', refs / 'workflows.md'):
        document = path.read_text(encoding='utf-8')
        assert all(f'`{name}`' in document for name in LIVE_EDITOR_TOOL_NAMES), path


def test_live_editor_tools_require_local_permission_and_validate_shapes():
    registry = build_default_tool_registry()
    context = build_tool_context({})
    args = {'read_live_ladder': LADDER, 'apply_live_ladder_diff': {**LADDER, 'edits': DIFF},
            'read_active_st': GX3_TARGET, 'replace_active_st': {**GX3_TARGET, 'old': '0', 'new': '1'},
            'read_gxworks2_active_st': GX2_ST_READ, 'edit_st_selection': GX2_ST}
    assert set(args) == set(LIVE_EDITOR_TOOL_NAMES) <= set(registry.names)
    for name, arguments in args.items():
        assert registry.call(name, arguments, context)['error']['code'] == 'PERMISSION_DENIED'
        assert registry.call(name, {**arguments, 'window_handle': 100}, context)['error']['code'] == 'INVALID_ARGUMENTS'
    invalid_edit = {key: value for key, value in DIFF[0].items() if key != 'before'}
    assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': [invalid_edit]}, context)[
        'error']['code'] == 'INVALID_ARGUMENTS'
    for edits in ([INSERT, DELETE], [INSERT], [DELETE]):
        assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': edits}, context)[
            'error']['code'] == 'PERMISSION_DENIED'
    for edits in ([INSERT, *DIFF], [{**DELETE, 'replacement': RUNG}], [{**INSERT, 'after': LD}]):
        assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': edits}, context)[
            'error']['code'] == 'INVALID_ARGUMENTS'
    for mode in ('auto', 'local_block', 'csv'):
        assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': DIFF, 'write_mode': mode}, context)[
            'error']['code'] == 'PERMISSION_DENIED'
    assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': DIFF, 'write_mode': 'native'}, context)[
        'error']['code'] == 'INVALID_ARGUMENTS'
    replace_rung = {**DELETE, 'operation': 'replace_rung', 'replacement': RUNG, 'notes': [None, '线圈注解']}
    assert registry.call('apply_live_ladder_diff', {**LADDER, 'edits': [replace_rung]}, context)[
        'error']['code'] == 'PERMISSION_DENIED'


def test_local_mcp_dispatches_only_source_bound_live_edits(monkeypatch, tmp_path):
    pytest.importorskip('mcp')
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    monkeypatch.setattr('application.execution.DesktopResourceLock', nullcontext)
    target = SimpleNamespace(process_id=37)

    def read_ladder(actual, **arguments):
        assert actual is target and arguments == {key: LADDER[key] for key in ('project_path', 'program_name')}
        return {'instructions': [{'step': 0, **LD}, {'step': 1, **OUT}]}

    def edit_ladder(actual, **arguments):
        assert actual is target
        assert arguments.pop('edits') in (DIFF, [INSERT, DELETE])
        assert arguments == {key: LADDER[key] for key in ('project_path', 'program_name')}
        return {'status': 'applied', 'submitted': True, 'verified': True,
                'software_version': '1.615.0.1', 'version_support_tier': 'adapted'}

    def edit_st(pid, path, cpu, owner, expected, replacement, *, prefix, suffix, kind, target_session,
                expected_sha256, syntax_check):
        assert pid == 37 and target_session is target
        assert (path, cpu, owner, expected, replacement, prefix, suffix, kind) == (
            GX2_TARGET['project_path'], 'Q03UDV', 'Main', '0', '1', 'A := ', ';', 'program')
        assert expected_sha256 == 'a' * 64 and syntax_check is True
        return {'status': 'matched', 'owner': owner, 'owner_kind': kind, 'write_scope': 'selection',
                'read_source': 'active_richedit', 'save_performed': False, 'native_text': 'A := 1;',
                'software_version': '1.635.0.1', 'version_support_tier': 'verified'}

    def read_st(**arguments):
        assert arguments == GX3_TARGET
        return {'status': 'read', 'source': 'A := 0;'}

    def read_gx2_st(pid, path, cpu, owner, *, kind, target_session):
        assert pid == 37 and target_session is target
        assert (path, cpu, owner, kind) == (GX2_TARGET['project_path'], 'Q03UDV', 'Main', 'program')
        return {'status': 'read', 'source': '(* 注释 😀 *)\r\nA := 0;'}

    def replace_st(**arguments):
        assert arguments == {**GX3_TARGET, 'old': '0', 'new': '1', 'expected_source': 'A := 0;'}
        raise gx3.GX3LiveError('GX3_ST_READBACK_UNCONFIRMED', 'Readback failed', edit_dispatched=True)

    monkeypatch.setattr(gx2, 'read_live_ladder', read_ladder)
    monkeypatch.setattr(gx2, 'apply_live_ladder_diff', edit_ladder)
    monkeypatch.setattr(gx2, 'edit_st_selection', edit_st)
    monkeypatch.setattr(gx2_st, 'read_st_source', read_gx2_st)
    monkeypatch.setattr(gx3, 'read_active_st', read_st)
    monkeypatch.setattr(gx3, 'replace_active_st', replace_st)

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        def resolve(session_id):
            assert session_id == GX2_TARGET['session_id']
            return target

        monkeypatch.setattr(session.inspection, 'live_gxworks2_session', resolve)
        adapter = LocalMCPToolAdapter(session)
        tools = {tool.name: tool for tool in adapter.list_tools()}
        for name in LIVE_EDITOR_TOOL_NAMES:
            assert tools[name].annotations.read_only_hint is (name in LIVE_EDITOR_READ_TOOL_NAMES)

        def call(name, arguments):
            response = adapter.call_tool(name, arguments, name)
            return json.loads(response.content[0].text)

        assert call('read_live_ladder', LADDER)['data']['instructions'][0] == {'step': 0, **LD}
        for edits in (DIFF, [INSERT, DELETE]):
            assert call('apply_live_ladder_diff', {**LADDER, 'edits': edits})['data'] == {
                'status': 'applied', 'submitted': True, 'verified': True, 'project_saved': False,
                'software_version': '1.615.0.1', 'version_support_tier': 'adapted',
                'write_scope': 'active_program_csv', 'readback': {'source': 'independent_csv_export', 'status': 'matched'}}
        def local_ladder(actual, **arguments):
            assert actual is target and arguments['write_mode'] == 'local_block'
            return {'status': 'applied', 'submitted': True, 'verified': True, 'atomic_undo': False,
                    'write_scope': 'ladder_block_list', 'clipboard_status': 'restored',
                    'readback': {'source': 'independent_ladder_block_list', 'status': 'matched'}}

        monkeypatch.setattr(gx2, 'apply_live_ladder_diff', local_ladder)
        local_receipt = call('apply_live_ladder_diff', {**LADDER, 'edits': DIFF, 'write_mode': 'local_block'})['data']
        assert local_receipt['write_scope'] == 'ladder_block_list'
        assert local_receipt['readback']['source'] == 'independent_ladder_block_list'
        assert local_receipt['atomic_undo'] is False and local_receipt['clipboard_status'] == 'restored'
        receipt = call('edit_st_selection', {**GX2_ST, 'expected_sha256': 'a' * 64, 'syntax_check': True})['data']
        assert receipt['status'] == 'matched' and receipt['save_performed'] is False and 'native_text' not in receipt
        assert (receipt['software_version'], receipt['version_support_tier']) == ('1.635.0.1', 'verified')
        assert call('read_gxworks2_active_st', GX2_ST_READ)['data']['source'] == '(* 注释 😀 *)\r\nA := 0;'
        first = call('read_gxworks2_active_st', {**GX2_ST_READ, 'max_lines': 1})['data']
        second = call('read_gxworks2_active_st', {**GX2_ST_READ, 'start_line': first['next_start_line']})['data']
        assert first['source_sha256'] == second['source_sha256']
        assert first['source'] + second['source'] == '(* 注释 😀 *)\r\nA := 0;'
        assert call('read_active_st', GX3_TARGET)['data']['source'] == 'A := 0;'
        error = call('replace_active_st', {**GX3_TARGET, 'old': '0', 'new': '1', 'expected_source': 'A := 0;'})['error']
        assert error['code'] == 'GX3_ST_READBACK_UNCONFIRMED' and error['edit_dispatched'] is True

        monkeypatch.setattr(gx3, 'read_active_st', lambda **args: {'source': 'X' * 50000})
        assert call('read_active_st', GX3_TARGET)['error']['code'] == 'READ_OBJECT_TOO_LARGE'

        def unknown(*args, **kwargs):
            raise LiveLadderDiffError('readback_unavailable', 'No readback', outcome='unknown')

        monkeypatch.setattr(gx2, 'apply_live_ladder_diff', unknown)
        ld_error = call('apply_live_ladder_diff', {**LADDER, 'edits': DIFF})['error']
        assert ld_error['outcome'] == 'unknown' and ld_error['write_scope'] == 'active_program_csv'
        assert ld_error['readback'] == {'source': 'independent_csv_export', 'status': 'unavailable'}

        monkeypatch.setattr(gx2, 'apply_live_ladder_diff', lambda *args, **kwargs:
                            {'status': 'unchanged', 'submitted': False, 'verified': True})
        unchanged = call('apply_live_ladder_diff', {**LADDER, 'edits': DIFF})['data']
        assert unchanged['write_scope'] == 'none' and unchanged['readback'] == {'status': 'not_required'}

        def gx2_st_unconfirmed(*args, **kwargs):
            raise NativeEngineeringDriverError('ST readback unavailable', observation={
                'edit_dispatched': True, 'status': 'unconfirmed', 'write_scope': 'selection',
                'read_source': 'active_richedit', 'native_text': 'unconfirmed text'})

        monkeypatch.setattr(gx2, 'edit_st_selection', gx2_st_unconfirmed)
        st_failure = call('edit_st_selection', GX2_ST)
        assert not st_failure['ok']
        assert st_failure['error'] == {
            'code': 'GX2_ST_READBACK_UNCONFIRMED', 'message': 'ST readback unavailable', 'next_actions': [],
            'edit_dispatched': True, 'status': 'unconfirmed', 'write_scope': 'selection', 'read_source': 'active_richedit'}
        monkeypatch.setattr(gx2, 'edit_st_selection', lambda *args, **kwargs: {'status': 'unconfirmed'})
        assert not call('edit_st_selection', GX2_ST)['ok']
        session._host_owned = True
        try:
            assert not set(LIVE_EDITOR_TOOL_NAMES) & {tool.name for tool in adapter.list_tools()}
            assert session.invoke(ToolCall('host', 'edit_st_selection', GX2_ST)).data['error']['code'] == 'PERMISSION_DENIED'
        finally:
            session._host_owned = False
