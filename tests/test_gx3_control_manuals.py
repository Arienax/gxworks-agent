# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Verify actual manual handoff independently of instruction execution."""
import json

import pytest

from knowledge.manual_locator import locate_manuals, manual_read_workflow, official_manual


@pytest.mark.parametrize('model,query,manual,pages', [
    ('R04CPU', 'MPS', 'sh081266engaf', [166, 167]),
    ('R04CPU', 'SM402', 'sh081264engar', [941]),
    ('R04CPU', 'Z0', 'sh081264engar', [403, 404, 405]),
    ('R04CPU', 'OUT Y0', 'sh081266engaf', [172, 173]),
    ('R16PCPU', 'out c1 k0', 'sh081266engaf', [180, 181]),
    ('L08HCPU', 'LZ1', 'sh082170chnh', [507, 508, 509]),
    ('R04ENCPU', 'D1000Z0', 'sh081264engar', [403, 404, 405]),
    ('FX5UJ', 'D1108Z2', 'jy997d55401ah', [69, 70]),
    ('FX5UC', 'OUT C0 K65535', 'jy997d55801ac', [141, 142]),
    ('L04HCPU', 'MOV', 'sh082172chnc', [496, 497]),
    ('L16HCPU', 'SM412', 'sh082170chnh', [619]),
    ('L32HCPU', 'D1108ZZ0', 'sh082170chnh', [507, 508, 509]),
    ('MXR300-16', 'DMOV', 'sh082644enge', [503, 504]),
    ('MXR500-128', 'D1108LZ1', 'sh082641enge', [448, 449, 450]),
    ('MXF100-8', 'OUT_T', 'sh082691engf', [227, 228, 229]),
    ('MXF100-16', 'SM402', 'sh082634engf', [2896]),
    ('MXF100-16-EC', 'MOV', 'sh082691engf', [509, 510]),
    ('MXF100S-0', 'SM402', 'sh082728enga', [2284]),
    ('MXF100S-16', 'M8013', 'sh082728enga', [2284]),
    ('MXF100S-8', 'D100LZ2', 'sh082728enga', [450, 451, 452]),
    ('MXF100S-16', 'OUT_C', 'sh082691engf', [233, 234]),
    ('R16NCCPU', 'PLC CPU Initial Setup', 'ib1501452engg', [158, 159]),
])
def test_control_form_routes_to_specific_manual_and_pages(model, query, manual, pages):
    found = locate_manuals(query, plc_model=model, language='ladder', top_k=1)
    row, = found['references']
    assert row['manual_id'] == manual and row['pdf_pages'] == pages
    assert model in official_manual(manual)['plc_models']
    assert manual_read_workflow([row])['page_requests'] == [{'manual_id': manual, 'pdf_pages': pages}]


@pytest.mark.parametrize('model,query,instruction,conditions', [
    ('FX5U', 'OUT T0 K0', [138, 139, 140], [62, 63, 64]),
    ('FX5S', 'OUT C0 D2', [141, 142], [65, 66, 67]),
    ('R04CPU', 'OUT T1 D20', [174, 175, 176], [385, 390]),
    ('L04HCPU', 'OUT T2 K1', [161, 162, 163], [492, 497]),
    ('MXR500-128', 'OUT C15 D1', [227, 228], [437, 438, 439]),
    ('MXF100-16', 'OUT T1Z0 K2', [227, 228, 229], [509, 510, 511, 490, 496]),
])
def test_out_selects_its_operands_instruction_and_conditions(model, query, instruction, conditions):
    found = locate_manuals(query, plc_model=model, language='ladder')
    pages = manual_read_workflow(found['references'])['page_requests']
    assert [r['pdf_pages'] for r in pages] == [instruction, conditions]
    assert pages[0]['manual_id'] != pages[1]['manual_id']


@pytest.mark.parametrize('model,page', [
    ('FX5U', 123), ('R16ENCPU', 159), ('L04HCPU', 146), ('MXR300-16', 208), ('MXF100-8', 214)])
def test_rising_contacts_are_not_normalized_to_level_instructions(model, page):
    for name in ('LDP', 'ANDP', 'ORP'):
        row, = locate_manuals(name, plc_model=model, language='ladder', top_k=1)['references']
        assert row['pdf_pages'][0] == page and row['matched_targets'][0] == name


def test_local_cache_cards_never_fetch_and_cannot_override_direct_pdf_policies(tmp_path, monkeypatch):
    from knowledge import official_manual_pages as reader
    monkeypatch.setattr(reader, '_cache_paths', lambda name: [tmp_path / name])
    monkeypatch.delenv('GXW2_MANUAL_SOURCE_DIR', raising=False)
    monkeypatch.setattr(reader, '_download', lambda *a: pytest.fail('portal redirect'))
    manual = reader._registered_publication('sh082172chnc')
    assert manual['cache_only']
    with pytest.raises(reader.ManualReadError) as error:
        reader._cached_pdf(manual, None, download_if_missing=True)
    assert error.value.code == 'MANUAL_CACHE_MISS'
    monkeypatch.setattr(reader, 'official_manual', lambda key: {**manual, 'official_url': 'https://example.org/not.pdf'})
    with pytest.raises(reader.ManualReadError) as error:
        reader._registered_publication('sh082172chnc')
    assert error.value.code == 'INVALID_MANUAL_URL'


def test_cpu_list_and_index_rules_remain_scoped_to_their_publication():
    assert 'MXF100S-8' in official_manual('sh082691engf')['plc_models']
    assert 'MXF100S-8' not in official_manual('sh082634engf')['plc_models']
    assert 'MXF100-8-EC' in official_manual('sh082691engf')['plc_models']
    assert 'MXF100-8-EC' not in official_manual('sh082728enga')['plc_models']
    assert 'MXF100S-8' in official_manual('sh082728enga')['plc_models']
    assert 'MXF100-8-EC' in official_manual('sh082634engf')['plc_models']
    assert not locate_manuals('MOV', plc_model='R16NCCPU', language='ladder')['references']
    assert not locate_manuals('MOV', plc_model='RJ72GF15-T2', language='ladder')['references']


@pytest.mark.parametrize('status,expect_pages', [('complete', False), ('incomplete', True)])
def test_delivered_identity_does_not_mask_an_unanswered_control_aspect(monkeypatch, status, expect_pages):
    from agent_runtime.manual_tools import _search_plc_manual
    from agent_runtime.tool_context import build_tool_context
    monkeypatch.setattr('knowledge.mode.is_references_only', lambda: False)
    monkeypatch.setattr('knowledge.retriever.retrieve_fact_aware_knowledge', lambda *a, **kw: [])
    monkeypatch.setattr('knowledge.structured_facts.retrieval_coverage', lambda *a, **kw: {
        'targets': [{'kind': 'instruction', 'target': 'SET', 'identity_found': True,
                     'delivery': 'delivered', 'status': status}]})
    context = build_tool_context({'plc_model': 'FX5U'})
    result = _search_plc_manual(context, {'query': 'SET', 'language': 'ladder', 'aspects': ['effects']})
    assert result['mode'] == 'full_facts'
    assert result['coverage']['targets'][0]['delivery'] == 'delivered'
    assert bool(result.get('references')) is expect_pages
    if expect_pages:
        assert result['references'][0]['manual_id'] == 'jy997d55801ac'
        assert result['references'][0]['pdf_pages'] == [147, 148]


def test_counter_revision_does_not_mix_the_old_limit_into_the_read_plan():
    refs = locate_manuals('OUT C1 K65535', plc_model='FX5U', language='ladder')['references']
    assert manual_read_workflow(refs)['page_requests'] == [
        {'manual_id': 'jy997d55801ac', 'pdf_pages': [141, 142]},
        {'manual_id': 'jy997d55401ah', 'pdf_pages': [65, 66, 67]},
    ]
    assert not any(row['manual_id'] == 'fx5_programming_ab' and 139 in row['pdf_pages'] for row in refs)
    assert official_manual('fx5_programming_ab')['revision'] == 'AB'
    assert official_manual('fx5_application_ag')['revision'] == 'AG'


@pytest.mark.parametrize('model,device,limit,changed', [
    ('FX5U', 'C', 32767, True), ('FX5UC', 'T', 32767, False),
    ('FX5S', 'C', 65535, False), ('R04CPU', 'C', 32767, False),
])
def test_revised_limit_is_visible_even_if_the_old_fact_was_complete(monkeypatch, model, device, limit, changed):
    from agent_runtime.manual_tools import _search_plc_manual
    from agent_runtime.tool_context import build_tool_context
    condition = {'operand': 'd', 'device_kind': [device]}
    interval = {'subject': {'operand': 'Set_value'}, 'minimum': 0, 'maximum': limit}
    restriction = {'constraints.documented_restriction': [{'ranges': [interval]}]}
    value = {'additional_knowledge': [{'conditions': [condition], 'semantics': restriction}]}
    existing = [{'fact_target': 'OUT', 'knowledge': [{'kind': 'instruction', 'target': 'OUT', 'value': value}]}]
    monkeypatch.setattr('knowledge.mode.is_references_only', lambda: False)
    monkeypatch.setattr('knowledge.retriever.retrieve_fact_aware_knowledge', lambda *a, **kw: [])
    monkeypatch.setattr('shared.model_context.technical_knowledge_results', lambda *a, **kw: existing)
    monkeypatch.setattr('knowledge.structured_facts.retrieval_coverage', lambda *a, **kw: {
        'targets': [{'kind': 'instruction', 'target': 'OUT', 'identity_found': True,
                     'delivery': 'delivered', 'status': 'complete'}]})
    result = _search_plc_manual(build_tool_context({'plc_model': model}),
                                {'query': f'OUT {device}0 D1', 'language': 'ladder'})
    assert result['results'] == existing and interval['maximum'] == limit
    assert ('0～65535' in result.get('guidance', '')) is changed
    if changed:
        assert result['references'][0]['pdf_pages'] == [141, 142]
        assert '0～32767' in result['guidance']


@pytest.mark.parametrize('compact', [False, True])
def test_absent_owner_falls_back_to_both_manual_pages_end_to_end(tmp_path, monkeypatch, compact):
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from integrations.mcp.discovery import DiscoveryAdapter
    monkeypatch.setattr('knowledge.mode.is_references_only', lambda: False)
    monkeypatch.setattr('knowledge.fact_corpus.model_corpus_status', lambda model: {
        'status': 'no_facts_for_model', 'plc_model': model, 'missing_members': [model]})
    session = EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state')
    adapter = LocalMCPToolAdapter(session)
    if compact:
        adapter = DiscoveryAdapter(adapter, mode='local')

    def call(model='R04CPU'):
        name = 'search_plc_manual'
        args = dict(query='MOV D0 D1000Z0', plc_model=model, language='ladder')
        if compact:
            name, args = 'gxworks_read', dict(name=name, arguments=args)
        return json.loads(adapter.call_tool(name, args, 'manual').content[0].text)

    try:
        answer = call()
        assert answer['ok'], answer
        document = answer['data']['document']
        assert document['mode'] == 'references_only' and not document['results']
        assert document['coverage']['fact_corpus']['missing_members'] == ['R04CPU']
        assert document['manual_workflow']['page_requests'] == [
            {'manual_id': 'sh081266engaf', 'pdf_pages': [528, 529]},
            {'manual_id': 'sh081264engar', 'pdf_pages': [403, 404, 405]}]
        assert call('RJ72GF15-T2')['error']['code'] == 'KNOWLEDGE_UNAVAILABLE'
        monkeypatch.setattr('knowledge.fact_corpus.model_corpus_status', lambda model: {
            'status': 'index_unavailable', 'plc_model': model})
        assert call()['error']['code'] == 'KNOWLEDGE_INDEX_UNAVAILABLE'
    finally:
        session.close()


@pytest.mark.parametrize('mode,model,query,manual,pages', [
    ('full_facts', 'R04CPU', 'MOV D0 D1000Z0', 'sh081264engar', [403, 404, 405]),
    ('references_only', 'R04CPU', 'MOV D0 D1000Z0', 'sh081264engar', [403, 404, 405]),
    ('references_only', 'FX5U', 'OUT C0 K65535', 'jy997d55401ah', [65, 66, 67]),
    ('full_facts', 'L04HCPU', 'OUT T2 K1', 'sh082170chnh', [492, 497]),
])
def test_generation_keeps_manual_device_conditions_when_no_owner_is_available(
        monkeypatch, mode, model, query, manual, pages):
    from agent_runtime.plc_tools import build_default_tool_registry, build_tool_context
    from application.read_delivery import assemble_read_pages
    monkeypatch.setattr('knowledge.mode.is_references_only', lambda: mode == 'references_only')
    monkeypatch.setattr('knowledge.fact_corpus.model_corpus_status', lambda cpu: {
        'plc_model': cpu, 'status': 'no_facts_for_model', 'missing_members': [cpu]})
    context = build_tool_context({'id': 'manual-generation', 'plc_model': model, 'target_mode': 'ladder'})
    registry = build_default_tool_registry()
    args, answers = {'user_requirement': query}, []
    while True:
        result = registry.call('get_generation_context', args, context)
        assert result['ok'], result
        answers.append(result)
        follow = result['data']['delivery']['next']
        if not follow:
            break
        args = follow['arguments']
    doc = assemble_read_pages(answers)
    flow = doc['manual_workflow']
    assert {'manual_id': manual, 'pdf_pages': pages} in flow['page_requests']
    if mode == 'full_facts':
        assert flow['fact_corpus']['missing_members'] == [model]
        coverage = doc.get('knowledge_coverage') or doc['generation_input']['knowledge_coverage']
        assert coverage['reason'] == 'no_facts_for_model'
        assert coverage['status'] == 'references_only'
    else:
        assert 'fact_corpus' not in flow


@pytest.mark.parametrize('question,mode', [
    ('ANDP', 'native_ladder_instruction'), ('ANDP 结构化梯形图', 'structured_ladder_block'),
    ('ANDP structured ladder', 'structured_ladder_block'),
])
def test_manual_scope_is_evaluated_in_the_same_interface_that_is_shown(monkeypatch, question, mode):
    from agent_runtime.manual_tools import _search_plc_manual
    from agent_runtime.tool_context import build_tool_context
    from application.compact_bindings import CompactBindings

    observed = []
    monkeypatch.setattr('knowledge.mode.is_references_only', lambda: False)
    monkeypatch.setattr('knowledge.retriever.retrieve_fact_aware_knowledge',
                        lambda *a, **kw: observed.append(kw) or [])
    monkeypatch.setattr('knowledge.structured_facts.retrieval_coverage', lambda *a, **kw: {'targets': []})
    monkeypatch.setattr(CompactBindings, 'instruction_forms', lambda *a: [{'opcode': 'ANDP'}])
    context = build_tool_context({'plc_model': 'FX5U'})
    result = _search_plc_manual(context, {'query': question, 'language': 'ladder'})
    assert result['project_mode'] == mode == observed[0]['project_mode']
    assert ('instruction_forms' in result) == (mode == 'native_ladder_instruction')
