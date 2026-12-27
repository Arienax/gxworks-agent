# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Saved-program repairs and readable document delivery share a stable contract."""
import copy

import pytest

from application.read_delivery import (
    ReadDeliveryStore, ReadDeliveryReceiver, assemble_read_pages, _fits,
)
from agent_runtime.tool_errors import ToolPreconditionError


def collect(store, page, binding):
    pages = [page]
    while pages[-1]['data']['delivery']['next']:
        follow = pages[-1]['data']['delivery']['next']
        pages.append(store.resume(follow['tool'], follow['arguments'], binding))
    return pages


def assert_cited_document(actual, expected, version):
    from plc.specification.fact_citations import cite_document
    expected = copy.deepcopy(expected)
    citations = cite_document(expected, model=expected['plc_model'],
                              language=expected['target_mode'], version=version)
    assert citations and actual == expected


def test_large_resolved_documents_keep_readable_facts_and_schema_references():
    schema = {'type': 'object', '$defs': {'item': {'type': 'string'}},
              'properties': {'value': {'$ref': '#/$defs/item'}}}
    document = {'plc_model': 'FX3U', 'target_mode': 'ladder',
                'generation_input': {'output_schema': schema, 'knowledge': [
                    {'kind': 'instruction', 'target': f'OP{i}', 'value': {'rule': str(i) + '资料' * 180}}
                    for i in range(18)]}}
    store = ReadDeliveryStore(max_tokens=1000, max_bytes=5000)
    pages = collect(store, store.prepare({'ok': True, 'tool': 'get_generation_context',
        'data': document}, {}, ('v1',)), ('v1',))
    assert len(pages) > 1
    assert all(p['data']['context_schema_version'] == 4 and 'objects' not in p['data'] for p in pages)
    assert all(_fits(p, 1000, 5000) for p in pages)
    assert_cited_document(assemble_read_pages(pages), document, pages[0]['data']['delivery']['fact_version'])
    receiver = ReadDeliveryReceiver()
    for i, page in enumerate(pages):
        receiver.receive('get_generation_context', page, binding='v1',
            cursor=None if i == 0 else page['data']['delivery']['document_id'] + ':' + str(i))
    with pytest.raises(ValueError):
        ReadDeliveryReceiver().receive('get_generation_context', pages[1], binding='v1', cursor='bad')


def _grouped_instruction():
    return {'kind': 'instruction', 'target': 'OUT', 'scope': {'models': ['FX5U']},
            'context': {'language': 'ladder'}, 'value': {
                'family': 'OUT', 'forms': [{'opcode': 'OUT', 'conditions': ['not a pulse']}],
                'parameter_tables': [{'parameters': [{'role': 'write', 'position': 1}]}],
                'knowledge_status': 'unknown',
                'additional_knowledge': [
                    {'conditions': [{'operand': i, 'requires': ['X0', 'M1']}],
                     'scope': {'models': ['FX5U']}, 'knowledge_status': 'unknown',
                     'semantics': {'constraint': '完整条件"\\' * 70}}
                    for i in range(11)]}}


@pytest.mark.parametrize('tool,path', [
    ('search_plc_manual', ('results',)),
    ('get_generation_context', ('generation_input', 'knowledge')),
    ('get_generation_context', ('instruction_research', 'manual', 'knowledge')),
    ('get_design_context', ('knowledge',)),
])
def test_instruction_pages_preserve_whole_groups_headers_and_citations(tool, path):
    import json
    from agent_runtime.messages import ToolResult
    from application.context_units import ContextUnits
    from application.read_delivery import GROUP_PAGE, merge_read_documents
    from integrations.mcp.tool_adapter import to_mcp_result

    unit = _grouped_instruction()
    manual = tool == 'search_plc_manual'
    item = ({'fact_kind': 'instruction', 'fact_target': 'OUT', 'plc_models': ['FX5U'],
             'instruction_opcode': 'OUT', 'knowledge': [unit]} if manual else unit)
    doc = {'plc_model': 'FX5U', 'target_mode': 'ladder'}
    owner = doc
    for key in path[:-1]:
        owner = owner.setdefault(key, {})
    owner[path[-1]] = [item]
    payload = {'ok': True, 'tool': tool, 'data': doc}
    store, cache = ReadDeliveryStore(), ContextUnits()
    binding = ('project', 'FX5U', 'v1')
    full = store.prepare(payload, {'read_budget_tokens': 32000}, binding)
    assert full['data']['delivery']['complete'] and GROUP_PAGE not in json.dumps(full)
    args = {'read_budget_tokens': 1500}
    pages = collect(store, store.prepare(payload, args, binding), binding)
    assert len(pages) >= 3
    merged, groups, ids = {}, [], set()
    for i, page in enumerate(pages):
        assert _fits(page, 1500, 32768)
        result = ToolResult('read', tool, '', page)
        mcp = to_mcp_result(result, read_units=cache)
        assert not mcp.is_error and to_mcp_result(result, read_units=cache).content == mcp.content
        section = json.loads(mcp.content[0].text)['data']['document']
        merged = merge_read_documents(merged, section)
        rows = section
        for key in path:
            rows = rows[key]
        row, = rows
        if manual:
            assert {k: v for k, v in row.items() if k != 'knowledge'} == {
                k: v for k, v in item.items() if k != 'knowledge'}
            row, = row['knowledge']
        ids.add(row['citation_id'])
        assert row['kind'] == 'instruction' and row['target'] == 'OUT'
        assert row['scope'] == unit['scope'] and row['context'] == unit['context']
        assert row['value']['family'] == 'OUT' and row['value']['knowledge_status'] == 'unknown'
        assert row[GROUP_PAGE]['total'] == len(unit['value']['additional_knowledge'])
        if i:
            assert row[GROUP_PAGE]['offset'] == len(groups)
            assert not {'forms', 'parameter_tables'}.intersection(row['value'])
        else:
            for key in ('forms', 'parameter_tables'):
                assert row['value'][key] == unit['value'][key]
        groups.extend(row['value']['additional_knowledge'])
    assert len(ids) == 1 and groups == unit['value']['additional_knowledge']
    assert not cache.units
    assert merged == assemble_read_pages(pages) == full['data']['document']


def test_grouped_result_keeps_siblings_and_distinct_repeated_instructions():
    from application.read_delivery import merge_read_documents
    unit = _grouped_instruction()
    row = {'fact_kind': 'instruction', 'knowledge': [{'kind': 'process'}, unit, unit]}
    payload = {'ok': True, 'tool': 'search_plc_manual', 'data': {'results': [row, row]}}
    store = ReadDeliveryStore()
    full = store.prepare(payload, {'read_budget_tokens': 64000}, ('v1',))
    pages = collect(store, store.prepare(payload, {'read_budget_tokens': 1800}, ('v1',)), ('v1',))
    assert assemble_read_pages(pages) == full['data']['document']
    with pytest.raises(ValueError, match='instruction groups'):
        merge_read_documents(pages[0]['data']['document'], pages[2]['data']['document'])
    changed = copy.deepcopy(pages[1]['data']['document'])
    changed['results'][0]['knowledge'][0]['scope'] = {'models': ['FX3U']}
    with pytest.raises(ValueError, match='instruction groups'):
        merge_read_documents(pages[0]['data']['document'], changed)


def test_header_can_fill_its_own_page_without_splitting_the_first_group():
    unit = _grouped_instruction()
    unit['value']['parameter_tables'] = [{'description': 'x' * 1800}]
    unit['value']['additional_knowledge'] = [{'conditions': ['y' * 1900]}]
    payload = {'ok': True, 'tool': 'get_design_context', 'data': {'knowledge': [unit]}}
    store = ReadDeliveryStore(max_bytes=3500)
    pages = collect(store, store.prepare(payload, {}, ('v1',)), ('v1',))
    assert len(pages) == 2 and all(_fits(p, 6000, 3500) for p in pages)
    assert pages[0]['data']['document']['knowledge'][0]['value']['additional_knowledge'] == []
    assert assemble_read_pages(pages) == ReadDeliveryStore().prepare(payload, {}, ('v1',))['data']['document']


@pytest.mark.parametrize('path,kind', [('knowledge', 'process'), ('networks', 'instruction')])
def test_similarly_named_non_instruction_data_stays_indivisible(path, kind):
    unit = {**_grouped_instruction(), 'kind': kind}
    with pytest.raises(ToolPreconditionError) as caught:
        ReadDeliveryStore(max_tokens=1000).prepare(
            {'ok': True, 'tool': 'get_generation_context', 'data': {path: [unit]}}, {}, ('v1',))
    assert caught.value.code == 'READ_BUDGET_TOO_SMALL'
    assert caught.value.details['object_location'] == [path]


@pytest.mark.parametrize('large_header', [False, True])
def test_instruction_retry_covers_later_larger_groups_and_preserves_original_request(large_header):
    unit = _grouped_instruction()
    if large_header:
        unit['value']['parameter_tables'][0]['description'] = '表' * 1300
    unit['value']['additional_knowledge'][3]['conditions'].append('单条完整条件' * 720)
    payload = {'ok': True, 'tool': 'search_plc_manual', 'data': {'results': [{'knowledge': [unit]}]}}
    args = {'query': 'OUT', 'plc_model': 'FX5U', 'aspects': ['constraints'], 'read_budget_tokens': 1000}
    store = ReadDeliveryStore()
    with pytest.raises(ToolPreconditionError) as caught:
        store.prepare(payload, args, ('v1',))
    error = caught.value
    assert error.code == 'READ_BUDGET_TOO_SMALL' and not store._documents
    assert error.details['object_kind'] == ('instruction_header' if large_header else 'additional_knowledge_group')
    required = error.details['required_read_budget_tokens']
    assert required > 1000 and error.details['host_output_tokens'] == 2 * required
    retry = {**args, 'read_budget_tokens': required}
    assert error.next_actions == [{'tool': payload['tool'], 'arguments': retry}]
    pages = collect(store, store.prepare(payload, retry, ('v1',)), ('v1',))
    assert assemble_read_pages(pages) == store.prepare(payload, {'read_budget_tokens': 64000}, ('v1',))['data']['document']


def test_host_instructions_split_on_headings_and_round_trip():
    text = ''.join(f'# Rule {i}\n' + '说明' * 310 + '\n' for i in range(9))
    doc = {'analysis_instructions': text, 'analysis_schema': {'type': 'object'}}
    store = ReadDeliveryStore(max_tokens=1000, max_bytes=5000)
    pages = collect(store, store.prepare({'ok': True, 'tool': 'get_design_context',
        'data': doc}, {}, ('v1',)), ('v1',))
    assert len(pages) > 1 and all(_fits(p, 1000, 5000) for p in pages)
    assert assemble_read_pages(pages) == doc


def test_explicit_legacy_paging_remains_available():
    store = ReadDeliveryStore(max_tokens=1000, max_bytes=5000)
    document = {'knowledge': [{'fact': 'x' * 800 + str(i)} for i in range(20)]}
    pages = collect(store, store.prepare({'ok': True, 'tool': 'search_plc_manual', 'data': document},
        {'read_format': 'paged'}, ('facts',)), ('facts',))
    assert all(p['data']['context_schema_version'] == 3 for p in pages)
    assert assemble_read_pages(pages) == document


@pytest.mark.parametrize('lost_reads', [1, 2])
def test_host_recovers_lost_cursor_without_delivering_partial_documents(lost_reads):
    from application.read_delivery import collect_host_read

    tool = 'search_plc_manual'
    store = ReadDeliveryStore(max_tokens=1000, max_bytes=5000)
    query = {'query': 'BMOV', 'top_k': 4}
    starts = []

    def read_page(read_id, args):
        if 'cursor' not in args:
            assert args == query
            starts.append(read_id)
            return store.prepare({'ok': True, 'tool': tool, 'data': {
                'query': query['query'], 'knowledge': [
                    {'fact': '资料' * 180, 'index': i, 'read': len(starts)} for i in range(16)],
            }}, args, ('FX3U', 'ladder', 'v1'))
        if len(starts) <= lost_reads:
            return {'ok': False, 'error': {'code': 'STALE_READ_CURSOR'}}
        return store.resume(tool, args, ('FX3U', 'ladder', 'v1'))

    result = collect_host_read(tool, query, 'request', read_page)
    assert starts == ['request', 'request:restart']
    if lost_reads == 2:
        assert result['error']['code'] == 'ENGINEERING_CONTEXT_CHANGED'
        assert 'data' not in result and 'next_actions' not in result['error']
    else:
        assert result['ok'] and result['data']['delivery']['next'] is None
        assert [row['index'] for row in result['data']['document']['knowledge']] == list(range(16))
        assert {row['read'] for row in result['data']['document']['knowledge']} == {2}


def test_reopened_generation_automatically_uses_only_a_unique_context(tmp_path):
    from application.generation_receipts import ToolReceiptStore

    receipts = ToolReceiptStore(tmp_path)
    binding = 'a' * 64
    store = ReadDeliveryStore(receipt_store=receipts)

    def read(store, suffix):
        receipt = 'generation-context-' + suffix * 32
        result = store.prepare({'tool': 'get_generation_context', 'ok': True, 'data': {
            'generation_context_id': receipt, 'knowledge': [{'text': f'Task {suffix}'}],
        }}, {}, ('project', 'version', 'facts'), review_binding=binding)
        return result['data']['delivery']['document_id'], receipt

    first = read(store, 'b')
    store = ReadDeliveryStore(receipt_store=receipts)
    assert store.check_review(binding, None)['generation_context_id'] == first[1]
    assert store.check_review('e' * 64, None) is None

    second = read(store, 'c')
    store = ReadDeliveryStore(receipt_store=receipts)
    with pytest.raises(ToolPreconditionError) as ambiguous:
        store.check_review(binding, None)
    assert {(row['context_document'], row['generation_context_id'])
            for row in ambiguous.value.details['context_candidates']} == {first, second}
    for document_id, receipt in (first, second):
        explicit = {'context_document': document_id, 'manual_documents': []}
        assert store.check_review(binding, explicit)['generation_context_id'] == receipt


def test_paged_read_resumes_from_saved_position_and_checks_project_revision(tmp_path):
    from application.generation_receipts import ToolReceiptStore

    receipts = ToolReceiptStore(tmp_path)
    tool = 'get_generation_context'
    original_binding = ('project-a', 'confirmed-v1', 'FX3U', 'facts-v1')
    document = {'plc_model': 'FX3U', 'knowledge': [
        {'text': '某一独立操作数条件。' * 75, 'index': index} for index in range(10)],
        'generation_context_id': 'generation-context-' + 'c' * 32,
    }
    first_store = ReadDeliveryStore(max_tokens=1100, receipt_store=receipts)
    first = first_store.prepare({'ok': True, 'tool': tool, 'data': document}, {}, original_binding)
    cursor = first['data']['delivery']['next']['arguments']
    second = first_store.resume(tool, cursor, original_binding)
    next_cursor = second['data']['delivery']['next']['arguments']
    reopened = ReadDeliveryStore(max_tokens=1100, receipt_store=ToolReceiptStore(tmp_path))
    with pytest.raises(ToolPreconditionError) as error:
        reopened.resume(tool, next_cursor, ('project-a', 'confirmed-v2', 'FX3U', 'facts-v1'))
    assert error.value.code == 'STALE_READ_CURSOR'
    pages = [first, second, *collect(reopened, reopened.resume(tool, next_cursor, original_binding), original_binding)]
    assert [row['index'] for row in assemble_read_pages(pages)['knowledge']] == list(range(10))
    assert not list((tmp_path / 'pending_reads').glob('*.json'))
    assert not list((tmp_path / 'read_progress').glob('*.json'))


def test_mcp_generation_continues_the_same_read_after_restarting(tmp_path, monkeypatch):
    from dataclasses import replace
    from itertools import count
    from agent_runtime.messages import ToolCall
    from application.engineering_session import EngineeringSession

    workspace, state = tmp_path / 'workspace', tmp_path / 'state'
    tool = 'get_generation_context'
    calls = count()
    knowledge = [{'text': '当前型号的一项完整工程事实。' * 50, 'index': index} for index in range(9)]

    def invoke(session, name, args):
        result = session.invoke(ToolCall(f'restart-{next(calls)}', name, args))
        assert not result.is_error, result.data
        return result.data

    with EngineeringSession(workspace, state_dir=state) as session:
        invoke(session, 'create_project', {'name': 'Resume context', 'plc_model': 'FX3U'})
        project_id = session.project_id
        registry = session.service.projects.runtime.registry
        monkeypatch.setitem(registry._tools, tool, replace(registry._tools[tool],
            handler=lambda _context, _args: {'plc_model': 'FX3U', 'target_mode': 'ladder', 'knowledge': knowledge}))
        first = invoke(session, tool, {'user_requirement': 'Original requirement', 'read_budget_tokens': 1500})

    pages = [first]
    assert first['data']['delivery']['next']
    with EngineeringSession(workspace, state_dir=state, project_id=project_id) as session:
        while follow := pages[-1]['data']['delivery']['next']:
            pages.append(invoke(session, follow['tool'], follow['arguments']))
    assert {page['data']['delivery']['document_id'] for page in pages} == {first['data']['delivery']['document_id']}
    expected = {'plc_model': 'FX3U', 'target_mode': 'ladder', 'knowledge': knowledge}
    from knowledge.mode import is_references_only
    if is_references_only():
        from knowledge.manual_locator import manual_read_workflow
        expected['manual_workflow'] = manual_read_workflow([])
    assert_cited_document(assemble_read_pages(pages), expected, first['data']['delivery']['fact_version'])


def test_host_budget_is_checked_after_reusing_delivered_facts():
    from agent_runtime.messages import ToolCall, ToolResult
    from application.context_units import ContextUnits
    from integrations.mcp.tool_adapter import invoke_host_read, to_mcp_result

    name = 'search_plc_manual'
    store, units = ReadDeliveryStore(), ContextUnits()
    fact = {'text': '原生接口的行为及操作数约束。' * 145}
    calls = []

    def invoke(call):
        calls.append(call.arguments)
        if 'cursor' in call.arguments:
            page = store.resume(name, call.arguments, ('facts-v1',))
        else:
            page = store.prepare({'ok': True, 'tool': name, 'data': {
                'plc_model': 'FX3U', 'language': 'ladder',
                'results': [{'knowledge': [fact]} for _ in range(4 if call.arguments['query'] == 'broader' else 1)],
            }}, call.arguments, ('facts-v1',))
        return ToolResult(call.id, name, '', page)

    budget = 3200
    first = invoke_host_read(ToolCall('one', name, {'query': 'known'}), invoke, budget, read_units=units)
    assert not first.is_error
    first_fact, = first.data['data']['document']['results'][0]['knowledge']
    second = invoke_host_read(ToolCall('two', name, {'query': 'broader'}), invoke, budget, read_units=units)
    assert not second.is_error
    assert any('cursor' in arguments for arguments in calls)
    assert not to_mcp_result(second, read_units=units).is_error
    data = second.data['data']
    assert data['delivery']['complete'] and data['delivery']['next'] is None
    refs = [row['knowledge'][0]['$conversation_ref'] for row in data['document']['results']]
    assert len(refs) == 4 and len(set(refs)) == 1
    assert units.restore({'id': refs[0]})['data'] == first_fact


def test_host_rejects_oversize_mcp_wrapper_without_caching_undelivered_facts():
    from agent_runtime.messages import ToolCall, ToolResult
    from application.context_units import ContextUnits
    from application.read_delivery import serialized_size
    from integrations.mcp.tool_adapter import _read_result, invoke_host_read

    name = 'search_plc_manual'
    store, units = ReadDeliveryStore(), ContextUnits()
    fact = {'text': '操作数的位置和写法。' * 220}
    payload = {'ok': True, 'tool': name, 'data': {
        'plc_model': 'FX3U', 'language': 'ladder', 'results': [{'knowledge': [fact]}]}}

    def invoke(call):
        return ToolResult(call.id, name, '', store.prepare(payload, call.arguments, ('facts-v1',)))

    query = ToolCall('read', name, {'query': 'operand'})
    body = invoke(query).data
    wire = _read_result(body).model_dump(by_alias=True, exclude_none=True)
    budget = serialized_size(wire)['estimated_tokens']
    assert 1000 <= budget < 6000
    assert serialized_size(body)['estimated_tokens'] < budget
    blocked = invoke_host_read(query, invoke, budget - 1, read_units=units)
    assert blocked.is_error and blocked.data['error']['code'] == 'HOST_CONTEXT_TOO_LARGE'
    assert not units.units

    complete = invoke_host_read(query, invoke, budget, read_units=units)
    assert not complete.is_error
    result = complete.data['data']['document']['results'][0]['knowledge'][0]
    assert result['text'] == fact['text']


def test_only_host_delivered_contexts_are_eligible_for_implicit_submission(tmp_path):
    from agent_runtime.messages import ToolCall, ToolResult
    from application.generation_receipts import ToolReceiptStore
    from integrations.mcp.tool_adapter import invoke_host_read

    receipts = ToolReceiptStore(tmp_path)
    store = ReadDeliveryStore(receipt_store=receipts)
    tool, project, binding = 'get_generation_context', 'project-a', 'c' * 64
    original_binding = (project, 'version')

    def invoke(call):
        if call.arguments.get('cursor'):
            body = store.resume(tool, call.arguments, original_binding)
        else:
            large = call.arguments['user_requirement'] == 'oversize'
            receipt = 'generation-context-' + ('a' if large else 'b') * 32
            body = store.prepare({'ok': True, 'tool': tool, 'data': {
                'generation_context_id': receipt, 'knowledge': [{'text': 'a' * 1200}] * (32 if large else 1),
            }}, call.arguments, original_binding, fact_owner=project, review_binding=binding,
                defer_read=call.defer_read)
        return ToolResult(call.id, tool, '', body)

    def finish(name, identity, accepted):
        reopened = ReadDeliveryStore(receipt_store=receipts)
        assert reopened.check_review(binding, None) is None
        assert reopened.finish_host_read(name, identity, 'other-project', accepted=True) is None
        return store.finish_host_read(name, identity, project, accepted=accepted)

    denied = invoke_host_read(ToolCall('large', tool, {'user_requirement': 'oversize'}), invoke, 1000,
                              finish_read=finish)
    assert denied.data['error']['code'] == 'HOST_CONTEXT_TOO_LARGE'
    assert store.check_review(binding, None) is None
    assert not list((tmp_path / 'pending_reads').glob('*.json'))

    delivered = invoke_host_read(ToolCall('small', tool, {'user_requirement': 'small'}), invoke, 16000,
                                 finish_read=finish)
    assert not delivered.is_error
    reopened = ReadDeliveryStore(receipt_store=receipts)
    assert reopened.check_review(binding, None)['generation_context_id'] == 'generation-context-' + 'b' * 32


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('stage', ['single', 'hosted', 'first', 'middle', 'last', 'exception'])
def test_rejected_mcp_wrapper_cannot_publish_review_or_citations(tmp_path, monkeypatch, compact, stage):
    import json
    from dataclasses import replace
    from agent_runtime.plc_tools import build_default_tool_registry, build_tool_context
    from agent_runtime.runtime import InProcessToolRuntime
    from application.generation_receipts import ToolReceiptStore
    from application.read_delivery import manual_binding, read_review_binding
    from integrations.mcp import tool_adapter
    from integrations.mcp.context_provider import StaticToolContextProvider
    from integrations.mcp.discovery import DiscoveryAdapter

    receipts = ToolReceiptStore(tmp_path)
    registry = build_default_tool_registry(receipt_store=receipts)
    context = build_tool_context({'id': 'p1', 'plc_model': 'FX5U', 'target_mode': 'ladder'})
    tool = 'get_generation_context'
    receipt = 'generation-context-' + 'e' * 32
    unit = _grouped_instruction()
    if stage == 'single':
        unit['value']['additional_knowledge'] = unit['value']['additional_knowledge'][:1]
    registry._tools[tool] = replace(registry._tools[tool], handler=lambda *_: {
        'plc_model': 'FX5U', 'target_mode': 'ladder', 'generation_context_id': receipt, 'knowledge': [unit]})
    direct = tool_adapter.MCPToolAdapter(InProcessToolRuntime(registry), StaticToolContextProvider(context),
                                        read_budget_tokens=32000 if stage == 'hosted' else None)
    adapter = DiscoveryAdapter(direct, mode='standalone') if compact else direct
    store = registry._read_delivery
    binding, scope = read_review_binding(context), manual_binding(context)
    original = tool_adapter._read_result_fits
    blocked = []

    def oversized_wrapper(public, response=None):
        if response is not None and public.get('ok'):
            delivery = public['data']['delivery']
            if (delivery['page'] == {'first': 0, 'middle': 1, 'exception': 1}.get(stage)
                    or stage in {'single', 'hosted', 'last'} and delivery['complete']):
                identity = delivery['document_id']
                assert not receipts.read('reads', identity)
                blocked.append((identity, set(store._documents[identity]['citations'])))
                if stage == 'exception':
                    raise ValueError('Could not serialize the final MCP response')
                response.meta['padding'] = 'x' * 300000
        return original(public, response)

    monkeypatch.setattr(tool_adapter, '_read_result_fits', oversized_wrapper)
    args = {} if stage in {'single', 'hosted'} else {'read_budget_tokens': 1500}
    for i in range(16):
        response = (adapter.call_tool('gxworks_read', {'name': tool, 'arguments': args}, str(i))
                    if compact else adapter.call_tool(tool, args, str(i)))
        body = json.loads(response.content[0].text)
        if response.is_error:
            break
        with pytest.raises(ToolPreconditionError) as pending:
            store.check_review(binding, None)
        assert pending.value.code == 'INSTRUCTION_READ_INCOMPLETE'
        args = body['data']['delivery']['next']['arguments']
    expected = 'TOOL_FAILED' if stage == 'exception' else 'READ_OBJECT_TOO_LARGE'
    assert response.is_error and body['error']['code'] == expected
    (identity, citations), = blocked
    assert citations and not direct.read_units.units
    if stage in {'middle', 'exception'}:
        skipped = direct.call_tool(tool, {'cursor': identity + ':2'}, 'skip-rejected-page')
        assert skipped.is_error and json.loads(skipped.content[0].text)['error']['code'] == 'STALE_READ_CURSOR'
    assert not receipts.read('read_ids', receipt) and not receipts.generation_reads(binding)
    assert not list(receipts.fact_reads(('p1', scope), citations))
    assert not any(receipts.read(kind, identity) for kind in ('reads', 'pending_reads', 'read_progress'))
    for owner in (store, ReadDeliveryStore(receipt_store=receipts)):
        assert not owner.referenced_citations('p1', scope, citations)
        assert owner.check_review(binding, None) is None
        with pytest.raises(ToolPreconditionError) as denied:
            owner.check_review(binding, {'context_document': identity}, receipt)
        assert denied.value.code == 'INSTRUCTION_REVIEW_REQUIRED'


@pytest.mark.parametrize('initial_defer', [True, False])
def test_manual_group_pages_bind_project_until_durable_completion(tmp_path, initial_defer):
    from dataclasses import replace
    from agent_runtime.plc_tools import build_default_tool_registry, build_tool_context
    from application.generation_receipts import ToolReceiptStore
    from application.read_delivery import manual_binding

    receipts = ToolReceiptStore(tmp_path)
    registry = build_default_tool_registry(receipt_store=receipts)
    tool = 'search_plc_manual'
    registry._tools[tool] = replace(registry._tools[tool], handler=lambda *_: {
        'plc_model': 'FX5U', 'language': 'ladder', 'results': [{'knowledge': [_grouped_instruction()]}]})
    context = build_tool_context({'id': 'p1', 'plc_model': 'FX5U'})
    other = build_tool_context({'id': 'p2', 'plc_model': 'FX5U'})
    cpu = build_tool_context({'id': 'p1', 'plc_model': 'FX3U'})
    scope = manual_binding(context)
    first = registry.call(tool, {'query': 'OUT', 'read_budget_tokens': 1500}, context, defer_read=initial_defer)
    delivery = first['data']['delivery']
    identity, args = delivery['document_id'], delivery['next']['arguments']
    citation = first['data']['document']['results'][0]['knowledge'][0]['citation_id']
    store = registry._read_delivery
    assert not store.finish_host_read(tool, identity, 'p1', accepted=True)
    for owner, change, code in [
        (context, {'cursor': identity + ':2'}, 'READ_PAGE_SKIPPED'),
        (context, {'query': 'MOV'}, 'STALE_READ_CURSOR'),
        (context, {'cursor': 'read-' + '0' * 32 + ':1'}, 'STALE_READ_CURSOR'),
        (context, {'cursor': identity + ':²'}, 'STALE_READ_CURSOR'),
        (other, {}, 'STALE_READ_CURSOR'), (cpu, {}, 'STALE_READ_CURSOR'),
    ]:
        assert registry.call(tool, {**args, **change}, owner, defer_read=True)['error']['code'] == code
        assert not receipts.read('reads', identity)
        assert not store.referenced_citations('p1', scope, {citation})
    pages = [first]
    saved = build_tool_context(context.project, version={'id': 'new-version', 'target_mode': 'ladder'})
    while follow := pages[-1]['data']['delivery']['next']:
        page = registry.call(tool, follow['arguments'], saved, defer_read=True)
        assert page['ok'] and not receipts.read('reads', identity)
        pages.append(page)
        if len(pages) == 2:
            # An application read handed to MCP must stay deferred on reopen.
            assert receipts.read('pending_reads', identity)['defer_read']
            registry = build_default_tool_registry(receipt_store=receipts)
            store = registry._read_delivery
            assert registry.call(tool, args, other, defer_read=True)['error']['code'] == 'STALE_READ_CURSOR'
    assert store.finish_host_read(tool, identity, 'p1', accepted=True)
    assert registry.call(tool, args, saved, defer_read=True) == pages[1]
    assert store.finish_host_read(tool, identity, 'p1', accepted=True)
    reopened = ReadDeliveryStore(receipt_store=receipts)
    assert citation in reopened.referenced_citations('p1', scope, {citation})
    assert not reopened.referenced_citations('p2', scope, {citation})
    for project in ('p1', 'p2'):
        generation = reopened.prepare({'ok': True, 'tool': 'get_generation_context', 'data': {
            'generation_context_id': 'task-' + project}}, {}, (project,), fact_owner=project)
        review = {'context_document': generation['data']['delivery']['document_id'], 'manual_documents': [identity]}
        result = reopened.check_review((project,), review, manual_scope=scope, fact_owner=project)
        assert (citation in result['citations']) == (project == 'p1')
        assert result['model_facts'] == (assemble_read_pages(pages)['results'][0]['knowledge'] if project == 'p1' else [])


def test_referenced_facts_match_project_cpu_language_and_library_version(tmp_path):
    from application.generation_receipts import ToolReceiptStore

    tool = 'search_plc_manual'
    scope = ('FX3U', 'ladder', 'search-db', 'owner-db', 'facts-v1')
    receipts = ToolReceiptStore(tmp_path)
    store = ReadDeliveryStore(max_tokens=1300, receipt_store=receipts)
    read = store.prepare({'ok': True, 'tool': tool, 'data': {'results': [
        {'knowledge': [{'text': '当前型号操作数边界及作用。' * 70, 'index': i}]} for i in range(6)],
    }}, {}, scope, manual_scope=scope, fact_owner='project-a')
    citation = read['data']['document']['results'][0]['knowledge'][0]['citation_id']
    assert read['data']['delivery']['next']
    reopened = ReadDeliveryStore(receipt_store=receipts)
    assert not reopened.referenced_citations('project-a', scope, {citation})
    collect(store, read, scope)
    assert citation in reopened.referenced_citations('project-a', scope, {citation})
    assert not reopened.referenced_citations('project-b', scope, {citation})
    for different_scope in [('Q03UDE', *scope[1:]), (scope[0], 'st', *scope[2:]), (*scope[:-1], 'facts-v2')]:
        assert not reopened.referenced_citations('project-a', different_scope, {citation})


def test_default_read_pages_fit_codex_wrapper_without_losing_body():
    import json
    from agent_runtime.messages import ToolResult
    from integrations.mcp.tool_adapter import to_mcp_result
    from application.read_delivery import serialized_size
    # Repeated nested JSON and Chinese text exercise the escaping used when a
    # Codex host prints the MCP result object instead of its text content.
    document = {'plc_model': 'Q03UDE', 'target_mode': 'ladder', 'knowledge': [
        {'target': str(i), 'value': {'rule': '条件仅约束此构造；现场参数未知。' * 70,
                                   'parameters': [{'name': 'S', 'role': 'input'}]}}
        for i in range(20)]}
    store = ReadDeliveryStore()
    pages = collect(store, store.prepare({'ok': True, 'tool': 'get_generation_context',
        'data': document}, {}, ('v1',)), ('v1',))
    received = []
    for page in pages:
        mcp = to_mcp_result(ToolResult('call', 'get_generation_context', '', page))
        wire = mcp.model_dump(by_alias=True, exclude_none=True)
        assert mcp.structured_content is None and not mcp.is_error
        assert serialized_size(wire)['estimated_tokens'] <= 6000
        assert serialized_size(wire)['utf8_bytes'] <= 32 * 1024
        # Exercise both documented text-only printing and historical whole-result
        # printing; this is serialization coverage, not a claim about a tokenizer.
        printed = json.dumps(wire, ensure_ascii=False)
        received.append(json.loads(json.loads(printed)['content'][0]['text']))
    assert len(pages) > 1
    assert_cited_document(assemble_read_pages(received), document, received[0]['data']['delivery']['fact_version'])


def test_large_multi_axis_document_negotiates_budget_without_reducing_knowledge():
    from application.context_units import ContextUnits
    # Independent axes and one indivisible interface larger than a default
    # page. No PLC instruction or sorter-specific path participates here.
    interface = {'axis_parameters': {f'parameter_{i}': {
        'type': 'DINT', 'unit': 'pulse', 'description': '接口参数说明' * 8}
        for i in range(600)}}
    document = {'plc_model': 'Q03UDE', 'target_mode': 'ladder',
                'generation_input': {'call_interface': {'positioning': interface},
                    'knowledge': [{'axis': i, 'interface': 'positioning',
                                   'rules': '独立状态及诊断。' * 180} for i in range(24)]}}
    store = ReadDeliveryStore()
    args = {'user_requirement': '多轴独立定位与同步控制', 'read_format': 'resolved'}
    with pytest.raises(ToolPreconditionError) as caught:
        store.prepare({'ok': True, 'tool': 'get_generation_context', 'data': document}, args, ('v1',))
    error = caught.value
    assert error.code == 'READ_BUDGET_TOO_SMALL'
    retry = error.next_actions[0]['arguments']
    assert {k: v for k, v in retry.items() if k != 'read_budget_tokens'} == args
    assert error.details['host_output_tokens'] == retry['read_budget_tokens'] * 2
    pages = collect(store, store.prepare({'ok': True, 'tool': 'get_generation_context', 'data': document},
                                        retry, ('v1',)), ('v1',))
    assert_cited_document(assemble_read_pages(pages), document, pages[0]['data']['delivery']['fact_version'])
    assert len(assemble_read_pages(pages)['generation_input']['knowledge']) == 24

    # A cached large fact can be recovered completely with the same host
    # budget negotiation, rather than asking the model to narrow its content.
    units = ContextUnits()
    units.units['large-interface'] = interface
    with pytest.raises(ToolPreconditionError) as caught:
        units.restore({'id': 'large-interface'})
    restored = units.restore(caught.value.next_actions[0]['arguments'])
    assert restored['data'] == interface


def test_manual_facts_survive_program_save_but_not_model_language_or_fact_changes():
    store = ReadDeliveryStore()
    scope = ('FX3U', 'ladder', 'facts-1')
    manual = store.prepare({'ok': True, 'tool': 'search_plc_manual', 'data': {
        'knowledge': [{'kind': 'instruction', 'target': 'BMOV', 'value': {'arity': 3}}]}},
        {}, scope, manual_scope=scope)
    context = store.prepare({'ok': True, 'tool': 'get_generation_context', 'data': {
        'generation_context_id': 'after-save'}}, {}, ('v2',))
    review = {'context_document': context['data']['delivery']['document_id'],
              'manual_documents': [manual['data']['delivery']['document_id']]}
    result = store.check_review(('v2',), review, 'after-save', manual_scope=scope)
    assert any(f.get('target') == 'BMOV' for f in result['model_facts'])
    for changed in [('Q', 'ladder', 'facts-1'), ('FX3U', 'st', 'facts-1'), ('FX3U', 'ladder', 'facts-2')]:
        result = store.check_review(('v2',), copy.deepcopy(review), 'after-save', manual_scope=changed)
        assert not any(f.get('target') == 'BMOV' for f in result['model_facts'])


def test_context_unit_restore_reloads_local_body_and_returns_partial_availability(tmp_path):
    from application.context_units import ContextUnits

    path = tmp_path / 'context-units.json'
    reader = ContextUnits(path)
    ContextUnits(path).remember({'recorded': {'text': 'Manual body'}})
    result = reader.restore({'ids': ['recorded', 'unavailable']})
    assert result['ok']
    assert result['data'] == {'units': {'recorded': {'text': 'Manual body'}}, 'unavailable_ids': ['unavailable']}
    assert reader.restore({'id': 'recorded'})['data'] == {'text': 'Manual body'}


def test_mcp_reuses_facts_across_resolved_pages():
    from application.context_units import ContextUnits
    store = ReadDeliveryStore(max_tokens=1000, max_bytes=5000)
    units = ContextUnits()
    document = {'plc_model': 'FX3U', 'target_mode': 'ladder', 'knowledge': [
        {'kind': 'instruction', 'target': str(i), 'value': {'text': str(i) + 'x' * 1000}}
        for i in range(15)]}
    def read():
        return collect(store, store.prepare({'ok': True, 'tool': 'get_generation_context', 'data': document},
            {}, ('v1',)), ('v1',))
    for page in read():
        units.project(page)
    repeated = [units.project(p) for p in read()]
    rows = [r for p in repeated for r in p['data']['document'].get('knowledge', [])]
    assert len(rows) == 15 and all('$conversation_ref' in r for r in rows)


def _offered_repair(**settings):
    from application.candidate_edits import CandidateEdits
    edits = CandidateEdits()
    original = {'generation_context_id': 'task-A',
                'implementation_review': {'selected': 'MOV', 'manual_documents': ['read-1']},
                'ladder': {'r': [{'i': ['NO X0'], 'o': ['MOVQ D1 D2']}]}, **settings}
    error = ToolPreconditionError('INSTRUCTION_BINDING_FAILED', 'invalid opcode',
                                  details={'binding_issues': [{'path': '$.rungs[0].outputs[0]'}]})
    edits.offer(original, error)
    return edits, original, error.details, {'ladder': {'repair_id': error.details['repair_id'],
        'repairs': [{'index': 0, 'rung': {'i': ['NO X0'], 'o': ['MOV D1 D2']}}]}}


def test_local_repair_same_program_restores_exact_submission_and_exclusive_example():
    import json
    edits, original, details, patch = _offered_repair(program_name='MAIN')
    repeated = {**patch, 'program_name': 'MAIN', 'generation_context_id': 'task-A'}
    before = copy.deepcopy(repeated)
    restored = edits.expand(repeated)
    assert restored == edits.expand(patch) == edits.expand({**patch, 'program_name': 'MAIN'})
    assert restored['program_name'] == 'MAIN'
    assert restored['implementation_review'] == original['implementation_review']
    assert repeated == before
    assert edits.expand({**repeated, 'implementation_review': original['implementation_review']}) == restored
    message = details['repair_instruction']
    example, _ = json.JSONDecoder().raw_decode(message[message.index('{'):])
    assert set(example) == {'ladder'} and set(example['ladder']) == {'repair_id', 'repairs'}
    assert set(example['ladder']['repairs'][0]) == {'index', 'rung'}
    assert all(field in message for field in ('不要重传', 'program_name', 'implementation_review'))


@pytest.mark.parametrize('scenario,code', [
    ('rename', 'CANDIDATE_REPAIR_CONFLICT'), ('case', 'CANDIDATE_REPAIR_CONFLICT'),
    ('space', 'CANDIDATE_REPAIR_CONFLICT'), ('review', 'CANDIDATE_REPAIR_CONFLICT'),
    ('task', 'CANDIDATE_REPAIR_CONFLICT'), ('unknown', 'CANDIDATE_REPAIR_CONFLICT'),
    ('index', 'CANDIDATE_REPAIR_SCOPE'), ('duplicate', 'CANDIDATE_REPAIR_SCOPE'),
    ('expired', 'CANDIDATE_REPAIR_EXPIRED'),
])
def test_local_repair_repeated_name_does_not_relax_other_checks(scenario, code):
    edits, _, details, patch = _offered_repair(program_name='MAIN')
    patch['program_name'] = 'MAIN'
    changes = {'rename': {'program_name': 'SECOND'}, 'case': {'program_name': 'main'},
               'space': {'program_name': 'MAIN '}, 'review': {'implementation_review': {'selected': 'ADD'}},
               'task': {'generation_context_id': 'task-B'}, 'unknown': {'unrelated': 1}}
    patch.update(changes.get(scenario, {}))
    repairs = patch['ladder']['repairs']
    if scenario == 'index':
        repairs[0]['index'] = 1
    elif scenario == 'duplicate':
        repairs.append(copy.deepcopy(repairs[0]))
    elif scenario == 'expired':
        edits.discard(details['repair_id'])
    with pytest.raises(ToolPreconditionError) as caught:
        edits.expand(patch)
    assert caught.value.code == code


@pytest.mark.parametrize('settings,submitted', [({}, 'MAIN'), ({'program_name': None}, None),
                                                ({'program_name': 1}, 1)])
def test_local_repair_name_requires_a_stored_string(settings, submitted):
    edits, _, _, patch = _offered_repair(**settings)
    with pytest.raises(ToolPreconditionError) as caught:
        edits.expand({**patch, 'program_name': submitted})
    assert caught.value.code == 'CANDIDATE_REPAIR_CONFLICT'


def test_rejected_candidate_scoped_retry_and_saved_read_replay(tmp_path, monkeypatch):
    from agent_runtime.messages import ToolCall
    from application.engineering_session import EngineeringSession

    monkeypatch.setattr('application.gxw_delivery.installation', lambda: None)
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        def invoke(identity, tool, **args):
            return session.invoke(ToolCall(identity, tool, args)).data

        invoke('new', 'create_project', name='Repair', plc_model='FX3U', generation_mode='direct')
        args = dict(user_requirement='X0 drives Y0. X1 transfers D0 to D1.', read_budget_tokens=64000)
        read = invoke('input', 'get_generation_context', **args)
        assert read['ok'] and read['data']['delivery']['complete']
        assert invoke('input', 'get_generation_context', **args) == read
        context_id = read['data']['document']['generation_context_id']
        tool = 'create_program_candidate'
        rows = [{'b': [{'i': ['NO X0'], 'o': ['COIL Y0']}]},
                {'b': [{'i': ['NO X1'], 'o': ['MOVQ D0 D1']}]}]
        rejected = invoke('first', tool, generation_context_id=context_id, program_name='MAIN', ladder={'r': rows})['error']
        assert rejected['code'] == 'INSTRUCTION_BINDING_FAILED' and rejected['allowed_indexes'] == [1]
        patch = {'repair_id': rejected['repair_id'], 'repairs': [{'index': 0, 'rung': rows[0]}]}
        assert invoke('scope', tool, ladder=patch)['error']['code'] == 'CANDIDATE_REPAIR_SCOPE'
        patch['repairs'] = [{'index': 1, 'rung': rows[1]}]
        assert invoke('unchanged', tool, ladder=patch)['error']['code'] == 'REPAIR_NO_PROGRESS'
        patch['repairs'][0]['rung'] = {'b': {'i': 'NO X1', 'o': 'MOV D0 D18'}}
        assert invoke('address', tool, ladder=patch)['error']['added_addresses'] == ['D18']
        patch['repairs'][0]['rung'] = {'b': {'i': 'NO X1', 'o': 'MOV D0 D1'}}
        saved = invoke('edit', tool, ladder=patch, program_name='MAIN')
        assert saved['ok'] and saved['status'] == 'saved'
        program = session.service.store.load_program_ir(session.project_id, saved['version_id'])
        ops = [(i['op'], i.get('args')) for n in program['networks'] for i in n['instructions']]
        assert ('OUT', ['Y0']) in ops and ('MOV', ['D0', 'D1']) in ops
        assert invoke('again', tool, ladder=patch)['error']['code'] == 'CANDIDATE_REPAIR_EXPIRED'


@pytest.mark.parametrize('contact,output,fix,reason', [
    ('X28', 'COIL Y1', 'COIL Y1', 'X28'),
    ('X1', 'BMOV D0 D1000 K513', 'BMOV D0 D1000 K4', 'K513'),
    ('X1', 'FMOV K0 D1000 K513', 'FMOV K0 D1000 K4', 'K513'),
    ('X1', 'COIL Y0', 'COIL Y1', 'duplicate COIL'),
])
def test_validation_repair_roundtrip(tmp_path, monkeypatch, contact, output, fix, reason):
    from agent_runtime.messages import ToolCall
    from application.engineering_session import EngineeringSession
    from knowledge.mode import is_references_only
    from plc.validation import validate_ladder_full

    if reason == 'K513' and is_references_only():
        pytest.skip('transfer count evidence requires the instruction facts corpus')
    if reason == 'duplicate COIL':
        # Exercise a real strict validator failure, without making the
        # production structural fast path enforce the full policy.
        monkeypatch.setattr('plc.generation.validate_ladder_candidate_structure', validate_ladder_full)
    monkeypatch.setattr('application.gxw_delivery.installation', lambda: None)
    with EngineeringSession(tmp_path / 'work', state_dir=tmp_path / 'state') as session:
        def invoke(identity, tool='create_program_candidate', **args):
            return session.invoke(ToolCall(identity, tool, args)).data

        invoke('new', 'create_project', name='Repair', plc_model='FX3U', generation_mode='direct')
        read = invoke('ctx', 'get_generation_context', user_requirement='X0 Y0 X1 Y1 D0 D1000',
                      read_budget_tokens=64000)
        receipt = read['data']['document']['generation_context_id']
        rows = [{'b': [{'i': ['NO X0'], 'o': ['COIL Y0']}]},
                {'b': [{'i': ['NO ' + contact], 'o': [output]}]}]
        err = invoke('bad', program_name='MAIN', generation_context_id=receipt, ladder={'r': rows})['error']
        assert err['code'] == 'TOOL_FAILED' and err['input_validation'] and reason in err['message']
        assert err['allowed_indexes'] == [1] and err['rejected_rungs'] == [{'index': 1, 'rung': rows[1]}]
        assert 'repair_id' in err['repair_instruction']
        edit = {'index': 0, 'rung': {'b': [{'i': ['NO X7'], 'o': [fix]}]}}
        patch = {'repair_id': err['repair_id'], 'repairs': [edit]}
        assert invoke('index', ladder=patch)['error']['code'] == 'CANDIDATE_REPAIR_SCOPE'
        edit['index'] = 1
        assert invoke('device', ladder=patch)['error']['added_addresses'] == ['X7']
        edit['rung']['b'][0]['i'] = ['NO X1']
        assert invoke('wrong', ladder=patch, program_name='OTHER')['error']['code'] == 'CANDIDATE_REPAIR_CONFLICT'
        assert invoke('ok', ladder=patch, program_name='MAIN')['status'] == 'saved'


def test_validation_repair_requires_unique_source_and_repairable_path():
    from application.candidate_edits import CandidateEdits, validation_sources
    from plc.validation import PLCJsonValidationError, ValidationProfileUnavailableError
    edits = CandidateEdits()
    rows = [{'i': ['NO X0'], 'o': ['COIL Y0']}, {'i': ['NO X28'], 'o': ['COIL Y1']}]
    args = {'generation_context_id': 'task', 'ladder': {'r': rows, 'device_comments': {'X28': 'part'}}}
    prepared = {'representation': 'compact_ladder', 'construction_binding': {}}

    def offer(path='$.rungs[0].branches[0]', mapping=(1, 0), ids=(1, 2), cls=PLCJsonValidationError):
        error = cls(path + ': invalid')
        error.input_rung_ids = ids
        error.source_network_indexes = validation_sources(error, prepared, {'source_network_indexes': mapping})
        details = {}
        edits.offer_validation(args, error, 'FX3U', details)
        return details

    assert offer()['allowed_indexes'] == [1]
    assert not offer(ids=()) and not offer(ids=(2, 1))
    assert not offer(cls=ValidationProfileUnavailableError)
    for invalid in ((1, 1), (1, 2), (0,), (True, 0), (0, 1, 1), None):
        assert not offer(mapping=invalid)
    for path in ('$.rungs', '$.rungs[2]', '$.plc_model', '$.rungs[0]x', '$.device_comments.X0'):
        assert not offer(path)
    assert offer('$.device_comments.X28')['allowed_indexes'] == [1]
    rows[0]['i'] = ['NO X28']
    assert not offer('$.device_comments.X28')
    rows[0]['i'] = ['FRAG op']
    assert not offer()
    rows[0]['i'] = ['NO X0']
    rows[1]['i'] *= 300
    assert 'rejected_rungs' not in offer()


def test_saved_compact_program_accepts_local_correction_without_retrieval(tmp_path, monkeypatch):
    from application.gxw_delivery import DeliveryUnavailable
    # An offline GXW also has ordered source. Exercise the retained compact
    # source path independently of the installed template catalog.
    def no_template(*args, **kwargs):
        raise DeliveryUnavailable('source-only project')
    monkeypatch.setattr('application.gxw_delivery.create_blank', no_template)
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from application import generation_context
    from tests.test_mcp import _mcp_body
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        def call(name, args, identity):
            result = _mcp_body(adapter.call_tool(name, args, identity))
            assert result['ok'], result
            return result
        call('create_project', {'name': 'Partial correction', 'plc_model': 'FX3U',
                               'generation_mode': 'direct'}, 'project')
        manual_pages = []
        args = {'query': 'LD OUT', 'plc_model': 'FX3U', 'language': 'ladder', 'top_k': 1}
        while True:
            manual = call('search_plc_manual', args, 'manual-' + str(len(manual_pages)))
            manual_pages.append(manual)
            follow = manual['data']['delivery']['next']
            if not follow:
                break
            args = follow['arguments']
        manual_id = manual_pages[0]['data']['delivery']['document_id']
        saved = call('create_program_candidate', {'ladder': {'r': [
            {'c': ['NO X0'], 'b': [{'i': [], 'o': ['COIL Y0']}]},
            {'c': ['NO X1'], 'b': [{'i': [], 'o': ['COIL Y1']}]},
        ]}}, 'first')
        assert saved['status'] == 'saved'
        assert saved['data']['continuation']['version_id'] == saved['version_id']
        def no_retrieval(*args, **kwargs):
            pytest.fail('A saved local correction must not rebuild RAG or repeat selection')
        monkeypatch.setattr(generation_context, '_build_knowledge_context', no_retrieval)
        pages = []
        args = {'workflow': 'direct_generation', 'user_requirement': 'Y0 改为 X0 或 X2 驱动'}
        while True:
            page = call('get_generation_context', args, 'context-' + str(len(pages)))
            pages.append(page)
            follow = page['data']['delivery']['next']
            if not follow:
                break
            args = follow['arguments']
        ctx = assemble_read_pages(pages)
        assert ctx['output_contract']['protocol'] == 'compact_ladder/1.4'
        assert ctx['output_contract']['mode'] == 'partial'
        assert ctx['generation_input']['current_program']['r']
        corrected = call('create_program_candidate', {
            'generation_context_id': ctx['generation_context_id'],
            'implementation_review': {'context_document': pages[0]['data']['delivery']['document_id'],
                                      'manual_documents': [manual_id]},
            'ladder': {'mode': 'partial', 'delete_rung_ids': [], 'device_comments': [], 'r': [
                {'rung_id': 1, 'c': [], 'b': [{'i': [{'or': [['NO X0'], ['NO X2']]}], 'o': ['COIL Y0']}]}]},
        }, 'correct')
        assert corrected['status'] == 'saved' and corrected['version_id'] != saved['version_id']
        program = session.service.projects.program(session.project_id, corrected['version_id'])
        operations = [(i['op'], i['args']) for n in program['networks'] for i in n['instructions']]
        assert ('OR', ['X2']) in operations
        assert ('OUT', ['Y1']) in operations and ('LD', ['X1']) in operations
        stale = _mcp_body(adapter.call_tool('create_program_candidate', {
            'generation_context_id': ctx['generation_context_id'], 'ladder': {'r': []}}, 'stale'))
        assert not stale['ok']  # An unrelated later save is never silently overwritten.
