# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public success projections, operation-bound pages and transport parity."""
import copy
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from agent_runtime.messages import ToolCall, ToolResult
from agent_runtime.runtime import InProcessToolRuntime, public_tool_result_data
from agent_runtime.tool_context import ToolContext
from agent_runtime.tool_errors import ToolPreconditionError
from application.context_units import ContextUnits, RESTORE_TOOL
from application.generation_receipts import NormalizationReceipts, ToolReceiptStore
from application.normalization_receipts import bind_normalization
from integrations.mcp.discovery import DiscoveryAdapter
from integrations.mcp.tool_adapter import MCPToolAdapter, to_mcp_result
from plc.generation import normalization_summary


TOOL = 'create_program_candidate'
SCOPE = dict(subject='operator', project_id='one', base_version_id='input', operation_id='proposal')
READ = dict(subject='operator', project_id='one', version_id='saved')


def _original():
    # Same reason frequencies as the 158-row result, with synthetic network ids.
    counts = {'edge_evaluation_site': 53, 'different_branch_conditions': 35,
              'volatile_or_unverified_read': 30, 'unresolved_operand_effect': 22,
              'native_parallel_row_limit': 6, 'read_after_write': 5, 'parallel_shared_form': 4,
              'shared_evaluation_site': 2, 'stateful_or_opaque_parallel': 1}
    rows = [{'reason': code, 'rung_ids': [i + 1]} for i in range(53) for code, n in counts.items() if i < n]
    changes = [{'operation': 'remove_duplicate_condition', 'rung_ids': [i + 1]} for i in range(47)]
    return normalization_summary({'skipped': rows, 'changes': changes})


def _saved(normalization=None):
    return {'ok': True, 'tool': TOOL, 'status': 'saved', 'version_id': 'saved', 'data': {
        'normalization': normalization if normalization is not None else _original(),
        'version_id': 'saved', 'activation_blocked': False, 'proposal_status': 'accepted',
        'requires_confirmation': False, 'save_result': {'version_id': 'saved', 'status': 'accepted'},
        'engineering_delivery': {'goal_status': 'passed', 'checks': {'save': 'passed', 'compile': 'not_run'}},
        'warnings': ['retain me'], '_candidate_ir': {'private': 'private-marker'}}}


def _public(raw):
    return public_tool_result_data(ToolResult('one', raw['tool'], '', raw))


def _content(result):
    body = json.loads(result.content[0].text)
    if result.structured_content is not None:
        assert result.structured_content == body
    return body


@pytest.mark.parametrize('name', [TOOL, 'patch_program'])
@pytest.mark.parametrize('status', ['saved', 'confirmation_required'])
def test_candidate_scan_warning_projection_is_bounded_and_private(name, status):
    from plc.scan_diagnostics import SNAPSHOT
    secret = {'sources': ['internal'], 'fact_ids': ['internal'], 'audit': 'internal',
              'provenance': 'internal', 'validation': {'details': 'internal'}}
    row = dict(code=SNAPSHOT, severity='warning', message='状态', suggestion='同步',
               addresses=['M0'] * 18, network_refs=['N0001'] * 16, rung_ids=list(range(50)),
               evidence=['trigger=level', secret, 'write'] * 12, **secret)
    data = {'diagnostics': {'findings': [row] * 30 + [{**row, 'code': 'internal'}], **secret},
            'maintainability_review': secret}
    raw = dict(ok=True, tool=name, status=status, data=data)
    result = _public(raw)
    assert _public(result) == result and 'internal' not in json.dumps(result)
    warnings = result['data']['scan_warnings']
    assert warnings['total_count'] == 30 and warnings['truncated']
    assert len(json.dumps(warnings, ensure_ascii=False).encode()) <= 4096
    first = warnings['items'][0]
    assert first['code'] == SNAPSHOT and first['severity'] == 'warning'
    assert all(len(first[k]) <= 12 for k in ('addresses', 'network_refs', 'rung_ids'))
    assert first['evidence'] == ['trigger=level', 'write'] * 2


def _scan_candidate():
    return {'ladder': {'r': [{'b': [{'i': [f'= D19 K{k}'], 'o': [f'MOV K{k+1} D23']}]}
                             for k in (1, 2)]}}


@pytest.mark.parametrize('route', ['direct', 'compact'])
def test_saved_ordered_patch_returns_scan_warnings(tmp_path, route):
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from plc.ir import canonical_sha256
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        direct = LocalMCPToolAdapter(session)
        compact = DiscoveryAdapter(direct, mode='local')

        def call(name, args):
            reply = (direct.call_tool(name, args, name) if route == 'direct' else
                     compact.call_tool('gxworks_apply', dict(name=name, arguments=args), name))
            value = _content(reply)
            assert value['ok'], value.get('error')
            return value

        call('create_project', dict(name='Scan', plc_model='FX3U', generation_mode='direct'))
        saved = call(TOOL, _scan_candidate())
        ir = session.service.store.load_program_ir(session.project_id, saved['version_id'])
        assert 'instruction_sequence' in ir['source']['format']
        patched = call('patch_program', {'patch': {'base_revision': ir['revision'],
            'base_ir_sha256': canonical_sha256(ir), 'device_comments': {'D19': '状态快照'}}})
        for response in (saved, patched):
            assert response['status'] == 'saved' and not response['data']['activation_blocked']
            warning, = response['data']['scan_warnings']['items']
            assert warning['code'] == 'STATE_SNAPSHOT_DISCONNECTED'
            assert 'diagnostics' not in response['data']


def test_saved_projection_is_idempotent_and_all_rows_recover_after_restart(tmp_path, monkeypatch):
    store = ToolReceiptStore(tmp_path)
    receipts = NormalizationReceipts(store)
    raw = _saved()
    original = copy.deepcopy(raw)
    bound = bind_normalization(receipts, raw, **SCOPE)
    public = _public(bound)
    summary = public['data']['normalization']['skipped_summary']
    assert raw == original == bound and _public(public) == public
    assert public['data']['warnings'] == ['retain me'] and 'private-marker' not in json.dumps(public)
    assert public['data']['engineering_delivery'] == raw['data']['engineering_delivery']
    assert public['data']['normalization']['changes'] == raw['data']['normalization']['changes']
    assert summary['by_reason'] == {'edge_evaluation_site': 53, 'different_branch_conditions': 35,
                                    'native_parallel_row_limit': 6, 'parallel_shared_form': 4,
                                    'shared_evaluation_site': 2}
    assert summary['count'] == 100
    assert Counter(r['reason'] for r in public['data']['normalization']['skipped']) == {
        'volatile_or_unverified_read': 30, 'unresolved_operand_effect': 22, 'read_after_write': 5,
        'stateful_or_opaque_parallel': 1}
    ref = summary['detail_ref']
    action, = public['data']['next_actions']
    assert action == {'tool': RESTORE_TOOL, 'arguments': {'id': ref}}
    info = public['data']['normalization_detail']
    assert info['optional'] and info['lifetime'] == 'workspace' and info['expires_at'] > 0
    path, = (tmp_path / 'normalization').glob('*.json')
    assert json.loads(path.read_text('utf-8'))['normalization'] == raw['data']['normalization']
    assert store._path('normalization', ref) is None and store._path('generation', path.stem) is None
    monkeypatch.setattr(store, 'write', lambda *args: pytest.fail('replay must not write'))
    restarted = NormalizationReceipts(store)
    assert _public(bind_normalization(restarted, raw, **SCOPE)) == public
    result = {'skipped': [], 'changes': []}
    seen = set()
    while ref:
        assert ref not in seen
        seen.add(ref)
        args = {'id': ref, 'read_budget_tokens': 1000}
        page = restarted.restore(args, **READ)
        assert page == restarted.restore(args, **READ)
        data = page['data']
        assert data['total'] == 205 and data['offset'] == sum(map(len, result.values()))
        assert (data['skipped_total'], data['changes_total']) == (158, 47)
        for key, values in result.items():
            values.extend(data['normalization'][key])
        ref = data.get('next_ref')
    assert len(seen) > 1 and result == original['data']['normalization']


@pytest.mark.parametrize('status,overrides', [
    ('pending', {}), ('confirmation_required', {}), ('saved_behavior_draft', {}),
    ('saved_native_diagnostic', {}), ('failed', {}), ('unknown', {}), (None, {}),
    ('saved', {'requires_confirmation': True}), ('saved', {'activation_blocked': True}),
    ('saved', {'proposal_status': 'pending'}), ('saved', {'pending_action': {'type': 'accept'}}),
    ('saved', {'engineering_delivery': {'goal_status': 'blocked'}}),
    ('saved', {'engineering_delivery': None}), ('saved', {'engineering_delivery': {'goal_status': 'passed'}}),
    ('saved', {'engineering_delivery': {'goal_status': 'passed', 'required_checks': ['save', 'compile'],
                                        'checks': {'save': 'passed', 'compile': 'not_run'}}}),
    ('saved', {'save_result': {}}), ('saved', {'save_result': {'status': 'accepted'}}),
    ('saved', {'verification': {'blockers': ['unresolved']}}),
    ('saved', {'validation': {'gx_compile': 'failed'}}), ('saved', {'behavior_check': {'status': 'failed'}}),
    ('saved', {'save_result': {'status': 'saved_native_diagnostic'}}),
    ('saved', {'save_result': {'status': 'accepted', 'version_id': 'another'}}),
])
def test_incomplete_or_blocked_outcomes_keep_full_receipt(status, overrides):
    raw = _saved()
    raw['status'] = status
    raw['data'].update(overrides)
    public = _public(bind_normalization(NormalizationReceipts(None), raw, **SCOPE))
    assert public['data']['normalization'] == raw['data']['normalization'] and 'next_actions' not in public['data']


def test_unknown_reasons_duplicates_and_storage_failures_do_not_lose_information(tmp_path, monkeypatch):
    store = ToolReceiptStore(tmp_path)
    receipts = NormalizationReceipts(store)
    keep = [{'message': '边沿条件保留原求值次数和位置'}, {'reason': 'instruction_fact_gap'},
            {'reason': 'new_reason'}, {'reason': 'edge_evaluation_site', 'warning': 'verify'}]
    row = {'message': 'changed wording', 'reason': 'edge_evaluation_site'}
    raw = _saved({'skipped': [row, *keep, row], 'changes': [{'message': 'x'}] * 2})
    public = _public(bind_normalization(receipts, raw, **SCOPE))
    normalized = public['data']['normalization']
    assert normalized['skipped'] == keep and normalized['skipped_summary']['count'] == 2
    ref = normalized['skipped_summary']['detail_ref']
    assert receipts.restore({'id': ref}, **READ)['data']['normalization'] == raw['data']['normalization']
    assert 'skipped_summary' not in _public({**raw, '_normalization_receipt': ref})['data']['normalization']

    def failed_write(*args):
        raise OSError('unavailable')

    monkeypatch.setattr(store, 'write', failed_write)
    assert _public(bind_normalization(receipts, raw, **{**SCOPE, 'operation_id': 'other'})) == _public(raw)


def test_every_page_is_scoped_and_expires_without_touching_knowledge(tmp_path):
    clock = [1]
    receipts = NormalizationReceipts(ToolReceiptStore(tmp_path), clock=lambda: clock[0], ttl=10)
    raw = _saved()
    ref = _public(bind_normalization(receipts, raw, **SCOPE))['data']['normalization']['skipped_summary']['detail_ref']
    units = ContextUnits()
    units.remember({'fact': {'source': 'manual'}})
    before = copy.deepcopy(units.units)

    def restore(ref, **scope):
        return units.restore({'id': ref, 'read_budget_tokens': 1000},
                             detail_reader=lambda args: receipts.restore(args, **{**READ, **scope}))

    next_ref = restore(ref)['data']['next_ref']
    for current in (ref, next_ref):
        for wrong in ({'project_id': 'two'}, {'subject': 'stranger'}, {'version_id': 'other'}, {'version_id': 'input'}):
            with pytest.raises(ToolPreconditionError, match='明细不可用'):
                restore(current, **wrong)
        for fake in (current + '0', current.split('.')[0] + '.' + 'a' * 32, 'detail-../../bad'):
            with pytest.raises(ToolPreconditionError):
                restore(fake)
    for args in ({'ids': [ref]}, {'ids': ['fact', ref]}, {'id': ref, 'ids': ['fact']}, {'id': ref, 'subject': 'operator'}):
        with pytest.raises(ValueError):
            units.restore(args)
    clock[0] += 10
    for current in (ref, next_ref):
        with pytest.raises(ToolPreconditionError) as error:
            restore(current)
        assert error.value.code == 'DETAIL_EXPIRED'
    assert _public(bind_normalization(receipts, raw, **SCOPE)) == _public(raw)
    assert units.units == before


def _runtime(envelope):
    from agent_runtime.runtime import build_default_tool_runtime
    registry = build_default_tool_runtime().registry
    calls = []

    def issue(name, arguments, context):
        calls.append(name)
        return copy.deepcopy(envelope)

    registry.call = issue
    return InProcessToolRuntime(registry), calls


def test_runtime_and_standalone_project_once_and_restore_is_session_bound():
    from integrations.mcp.context_provider import StaticToolContextProvider
    raw = _saved()
    runtime, calls = _runtime(raw)
    context = ToolContext({'id': 'one'}, {'id': 'saved'},
                          normalization_receipts=NormalizationReceipts(None), receipt_subject='python')
    result = runtime.invoke(ToolCall('op', TOOL, {}), context)
    assert result.data == raw and json.loads(result.content) == public_tool_result_data(result)
    ref = json.loads(result.content)['data']['normalization']['skipped_summary']['detail_ref']
    page = runtime.invoke(ToolCall('read', RESTORE_TOOL, {'id': ref}), context)
    assert page.data['data']['total'] == 205 and calls == [TOOL]

    provider = StaticToolContextProvider(context)
    direct = MCPToolAdapter(runtime, provider)
    compact = DiscoveryAdapter(direct, mode='standalone')
    reply = direct.call_tool(TOOL, {}, 'apply')
    data = _content(reply)['data']
    assert data == reply.structured_content['data']
    action, = data['next_actions']
    assert data['normalization_detail']['lifetime'] == 'session' and action['tool'] == RESTORE_TOOL
    folded = _content(compact.call_tool('gxworks_apply', {'name': TOOL, 'arguments': {}}, 'apply'))['data']
    assert data['normalization'] == folded['normalization']
    target, = folded['next_actions']
    assert target['tool'] == 'gxworks_read'
    assert target['arguments'] == {'name': RESTORE_TOOL, 'arguments': action['arguments']}
    assert _content(direct.call_tool(TOOL, {}, 'apply'))['data']['next_actions'] == [action]
    other = MCPToolAdapter(runtime, provider)
    assert _content(other.call_tool(RESTORE_TOOL, action['arguments'], 'read'))['error']['code'] == 'DETAIL_UNAVAILABLE'
    recovered = {'skipped': [], 'changes': []}
    while target:
        page = compact.call_tool(target['tool'], target['arguments'], 'page', read_budget_tokens=1000)
        assert page.structured_content is None and not page.is_error
        part = _content(page)['data']
        for field in recovered:
            recovered[field].extend(part['normalization'][field])
        target = next(iter(part.get('next_actions', [])), None)
        if target:
            assert target['tool'] == 'gxworks_read' and target['arguments']['arguments']['id'] == part['next_ref']
    assert recovered == raw['data']['normalization'] and calls == [TOOL] * 4


def test_local_saved_gxw_replays_same_reference_and_reopens_without_engineering_writes(tmp_path, monkeypatch):
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    with EngineeringSession(workspace, state_dir=state) as session:
        direct = LocalMCPToolAdapter(session)
        compact = DiscoveryAdapter(direct, mode='local')
        created = _content(direct.call_tool('create_project', {
            'name': 'Receipt', 'plc_model': 'FX3U', 'generation_mode': 'direct'}, 'new'))
        assert created['ok']
        project = session.project_id
        args = {'ladder': {'r': [{'b': [{'i': ['NO X0'], 'o': ['COIL Y0']}]},
                                 {'b': [{'i': ['NO X1'], 'o': ['COIL Y1']}]}]}, 'request_key': 'only-once'}
        saved = _content(direct.call_tool(TOOL, args, 'first'))
        assert saved.get('status') == 'saved', saved.get('error')
        version = session.service.projects.raw_version(project, saved['version_id'])
        assert 'gxw' in version['artifacts'] and 'skipped_summary' not in version['normalization']
        assert 'skipped_summary' in saved['data']['normalization'], saved['data']['normalization']
        ref = saved['data']['normalization']['skipped_summary']['detail_ref']
        retried = _content(compact.call_tool('gxworks_apply', {'name': TOOL, 'arguments': args}, 'retry'))
        assert retried['data']['request']['replayed']
        assert saved['data']['normalization'] == retried['data']['normalization']
        action, = retried['data']['next_actions']
        assert action['tool'] == 'gxworks_read' and action['arguments']['arguments'] == {'id': ref}
        assert _content(compact.call_tool(action['tool'], action['arguments'], 'read'))['data']['normalization'] == version['normalization']
        assert len(session.service.projects.raw_project(project)['versions']) == 1
    with EngineeringSession(workspace, state_dir=state, project_id=project) as session:
        before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*') if p.is_file()}
        restored = session.invoke(ToolCall('page', RESTORE_TOOL, {'id': ref}))
        assert restored.data['data']['normalization'] == version['normalization']
        assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*') if p.is_file()} == before
        replay = session.invoke(ToolCall('reconnect', TOOL, args)).data
        assert replay['data']['request']['replayed'] and replay['data']['normalization'] == saved['data']['normalization']
        assert len(session.service.projects.raw_project(project)['versions']) == 1
    monkeypatch.setenv('GXWORKS_MCP_CALLER_SCOPE', 'different-host')
    with EngineeringSession(workspace, state_dir=state, project_id=project) as session:
        denied = session.invoke(ToolCall('page', RESTORE_TOOL, {'id': ref}))
        assert denied.is_error and denied.data['error']['code'] == 'DETAIL_UNAVAILABLE'


@pytest.mark.parametrize('keyed', [False, True])
def test_authenticated_service_rechecks_pending_approval_and_routes_detail_to_backend(tmp_path, keyed):
    import io
    from urllib.parse import urlsplit
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient
    from application.workbench import WorkbenchService
    from integrations.mcp.service_client import ApplicationServiceClient, ServiceMCPToolAdapter
    from integrations.web.app import create_app
    from integrations.web.schemas import AgentCall

    origin, token = 'http://127.0.0.1:8765', 'isolated-agent-token'
    service = WorkbenchService(tmp_path / 'workspace', tmp_path / 'state')
    app = create_app(service.projects.workspace, state_dir=service.state_dir, origin=origin,
                     service=service, agent_token=token)
    with TestClient(app, base_url=origin) as web:
        project, other = [service.create_project(name=name, plc_model='FX3U')['id'] for name in ('one', 'two')]
        reads, submissions = [], []

        class Opener:
            def open(self, request, timeout):
                response = web.request(request.get_method(), urlsplit(request.full_url).path,
                                       content=request.data, headers=request.headers)
                assert response.status_code == 200, response.text
                if request.data:
                    record = response.json()
                    assert record['data'] == json.loads(record['content'])
                    if record['name'] == RESTORE_TOOL:
                        reads.append(json.loads(request.data))
                    elif record['name'] == TOOL:
                        submissions.append(json.loads(request.data))
                return io.BytesIO(response.content)

        client = ApplicationServiceClient(origin, token, opener=Opener())
        direct = ServiceMCPToolAdapter(client, project)
        compact = DiscoveryAdapter(direct, mode='service')
        args = _scan_candidate()
        if keyed:
            args['request_key'] = 'service-save'
        pending = _content(direct.call_tool(TOOL, args, 'candidate'))
        assert pending.get('status') == 'confirmation_required', pending.get('error')
        assert pending['data']['scan_warnings']['items'][0]['code'] == 'STATE_SNAPSHOT_DISCONNECTED'
        original = pending['data']['normalization']
        assert pending['data']['proposal_status'] == 'pending' and 'skipped_summary' not in original
        stored, = (service.receipt_store.directory / 'normalization').glob('*.json')
        staged = json.loads(stored.read_text('utf-8'))
        assert staged['normalization'] == original and 'pages' not in staged
        assert not service.projects.raw_project(project)['versions']
        service.proposals.accept(pending['proposal_id'])
        saved = _content(direct.call_tool(TOOL, args, 'retry' if keyed else 'candidate'))
        assert saved['status'] == 'saved' and not saved['data']['requires_confirmation']
        assert saved['data']['scan_warnings'] == pending['data']['scan_warnings']
        if keyed:
            assert saved['data']['request']['state'] == 'completed' and saved['data']['request']['replayed']
        assert 'pending_action' not in saved['data']
        action, = saved['data']['next_actions']
        ref = saved['data']['normalization']['skipped_summary']['detail_ref']
        assert action['arguments'] == {'id': ref}
        assert token not in stored.read_text('utf-8') and token not in json.dumps(saved)
        again = _content(compact.call_tool('gxworks_apply', {'name': TOOL, 'arguments': args}, 'candidate'))
        assert again['data']['normalization'] == saved['data']['normalization']
        assert again['data']['scan_warnings'] == saved['data']['scan_warnings']
        action, = again['data']['next_actions']
        assert action['tool'] == 'gxworks_read'
        before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*') if p.is_file()}
        restored = _content(compact.call_tool(action['tool'], action['arguments'], 'read'))
        assert restored['data']['normalization'] == original and len(reads) == 1
        rejected = _content(ServiceMCPToolAdapter(client, other).call_tool(RESTORE_TOOL, {'id': ref}, 'foreign'))
        assert rejected['error']['code'] == 'DETAIL_UNAVAILABLE'
        assert web.post('/api/agent/tools/call', json=reads[0]).status_code == 403
        assert service.agent_call(reads[0])['data']['error']['code'] == 'DETAIL_UNAVAILABLE'
        assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*') if p.is_file()} == before
        denied_replay = service.agent_call(AgentCall.model_validate(submissions[0]).model_dump())
        assert denied_replay['is_error'] and denied_replay['data']['error']['code'] == 'DETAIL_UNAVAILABLE'
        assert 'normalization' not in denied_replay['content'] and ref not in denied_replay['content']
        assert len(service.projects.raw_project(project)['versions']) == 1
        assert list(stored.parent.glob('*.json')) == [stored]


@pytest.mark.parametrize('tool,limit', [('validate_gx3_ladder', 8000), ('inspect_gx3_project', 16000)])
def test_gx3_final_adapter_byte_boundaries(tool, limit):
    def wire_size(reply):
        text = reply.content[0].text if limit == 8000 else reply.model_dump_json(by_alias=True, exclude_none=True)
        return len(text.encode('utf-8'))

    for target in (limit - 1, limit):
        identity = 'audit'
        body = {'ok': True, 'tool': tool, 'data': {'message': '测试'}}
        base = to_mcp_result(ToolResult(identity, tool, '', body))
        # Inspection includes two copies and the single call id in _meta.
        count, extra = divmod(target - wire_size(base), 1 if limit == 8000 else 2)
        identity += 'i' * extra
        body['data']['message'] += 'x' * count
        reply = to_mcp_result(ToolResult(identity, tool, '', body))
        if target < limit:
            assert not reply.is_error and wire_size(reply) == target
            assert reply.structured_content == _content(reply) == body
        else:
            assert reply.is_error and _content(reply)['error']['code'] == 'GX3_RESULT_TOO_LARGE'


def test_gx3_oversize_result_never_echoes_arbitrary_action_payloads():
    tool = 'edit_gx3_project'
    action = {'tool': RESTORE_TOOL, 'arguments': {'id': 'detail-' + 'a' * 8100}}
    raw = {'tool': tool, 'ok': True, 'data': {'next_actions': [action]}}
    refusal = to_mcp_result(ToolResult('overflow', tool, '', raw))
    assert refusal.is_error and _content(refusal)['error']['next_actions'] == []


def test_gx3_publication_is_snapshot_bound_and_compact_remeasures_after_routing(tmp_path):
    from application.engineering_delivery import gx3_delivery, gx3_file_id
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    source, output = tmp_path / 'source.gx3', tmp_path / 'published.gx3'
    source.write_bytes(b'input snapshot')
    output.write_bytes(b'output snapshot')
    tool = 'edit_gx3_project'
    arguments = {'path': str(source), 'output_path': str(output)}
    goal = gx3_delivery('FX5U', source_id=gx3_file_id(source, source.read_bytes()),
                        output_id=gx3_file_id(output, output.read_bytes()))
    original = {'skipped': [{'reason': 'edge_evaluation_site', 'message': 'edge'}] * 158,
                'changes': [{'message': 'retain this change'}]}
    raw = {'ok': True, 'tool': tool, 'data': {'status': 'passed', 'engineering_delivery': goal,
           'output_path': str(output), 'normalization': original, 'message': ''}}
    receipts = NormalizationReceipts(ToolReceiptStore(tmp_path / 'receipts'))
    context = ToolContext({}, inspection=SimpleNamespace(), normalization_receipts=receipts, receipt_subject='local')
    runtime, calls = _runtime(raw)
    reply = runtime.invoke(ToolCall('publish', tool, arguments), context)
    public = json.loads(reply.content)
    assert public == public_tool_result_data(reply) and reply.data == raw
    ref = public['data']['normalization']['skipped_summary']['detail_ref']
    assert public['data']['normalization']['changes'] == original['changes']
    assert calls == [tool]

    def read():
        return runtime.invoke(ToolCall('read', RESTORE_TOOL, {'id': ref, 'read_budget_tokens': 32000}), context)

    assert read().data['data']['normalization'] == original
    assert calls == [tool]
    for path in (source, output):
        initial = path.read_bytes()
        path.write_bytes(b'changed')
        assert read().data['error']['code'] == 'DETAIL_UNAVAILABLE'
        path.write_bytes(initial)
    # A stored result can fit direct while its compact next action crosses 8,000 B.
    reply.data['data']['message'] = 'x' * (7999 - len(reply.content.encode('utf-8')))
    session = SimpleNamespace(list_tools=runtime.list_tools, invoke=lambda request: reply)
    direct = LocalMCPToolAdapter(session)
    direct_result = direct.call_tool(tool, arguments, 'same')
    assert not direct_result.is_error and len(direct_result.content[0].text.encode('utf-8')) == 7999
    compact = DiscoveryAdapter(direct, mode='local')
    refused = compact.call_tool('gxworks_apply', {'name': tool, 'arguments': arguments}, 'same')
    assert refused.is_error and _content(refused)['error']['code'] == 'GX3_RESULT_TOO_LARGE'
    action, = _content(refused)['error']['next_actions']
    assert action['tool'] == 'gxworks_read' and action['arguments']['arguments'] == {'id': ref}


def test_private_fields_are_filtered_for_initial_projection_and_every_detail_reader():
    raw = _saved({'skipped': [{'reason': 'edge_evaluation_site', '_inputs': ['private']},
                              {'reason': 'unresolved_operand_effect', 'private_payload': 'private'}],
                  'changes': [{'message': 'public', 'token': 'private', 'pending_action': {'program_ir': 'private'}}]})
    receipts = NormalizationReceipts(None)
    public = _public(bind_normalization(receipts, raw, **SCOPE))
    assert 'private' not in json.dumps(public)
    ref = public['data']['normalization']['skipped_summary']['detail_ref']
    page = receipts.restore({'id': ref}, **READ)
    assert page['data']['normalization'] == {
        'skipped': [{'reason': 'edge_evaluation_site'}, {'reason': 'unresolved_operand_effect'}],
        'changes': [{'message': 'public'}]}
    assert raw['data']['normalization']['changes'][0]['token'] == 'private'


def test_incomplete_store_and_oversize_rows_cannot_issue_broken_pages(tmp_path):
    receipts = NormalizationReceipts(ToolReceiptStore(tmp_path))
    row = {'reason': 'edge_evaluation_site', 'message': '很长的保留说明' * 700}
    raw = _saved({'skipped': [row], 'changes': []})
    public = _public(bind_normalization(receipts, raw, **SCOPE))
    ref = public['data']['normalization']['skipped_summary']['detail_ref']
    with pytest.raises(ToolPreconditionError) as blocked:
        receipts.restore({'id': ref, 'read_budget_tokens': 1000}, **READ)
    assert blocked.value.code == 'READ_BUDGET_TOO_SMALL'
    assert receipts.restore({'id': ref, 'read_budget_tokens': 32000}, **READ)['data']['normalization']['skipped'] == [row]
    path, = (tmp_path / 'normalization').glob('*.json')
    payload = json.loads(path.read_text('utf-8'))
    payload['pages'] = []
    path.write_text(json.dumps(payload), encoding='utf-8')
    assert _public(bind_normalization(receipts, raw, **SCOPE)) == _public(raw)
    with pytest.raises(ToolPreconditionError) as unreadable:
        receipts.restore({'id': ref}, **READ)
    assert unreadable.value.code == 'DETAIL_UNAVAILABLE'
