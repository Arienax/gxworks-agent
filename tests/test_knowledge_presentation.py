# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Lossless model views, independent of the validator and the source definitions."""
import copy
import json

import pytest

from knowledge.instruction_presentation import instruction_form_units, model_instruction_view


WORD = dict(device_unit_bits=16, high_words_follow=True, low_word_offset=0, value_bits=16, word_count=1)
INT = dict(kind='int', bits=16, signed=False)


def _instruction(parameters, semantics, **group):
    return dict(kind='instruction', target='OP', scope={'models': ['FX3U']}, value=dict(
        family='OP', forms=[dict(opcode='OP', data_bits=16, modifiers={'pulse': False})],
        parameter_tables=[dict(representation='native_ladder_instruction', parameters=parameters)],
        additional_knowledge=[dict(semantics=semantics, **group)]))


@pytest.mark.parametrize('change', [
    {}, {'word_count': 2, 'value_bits': 32}, {'word_count': 4, 'value_bits': 64},
    {'value_bits': 8}, {'low_word_offset': 1}, {'high_words_follow': False},
    {'high_words_follow': 1}, {'device_unit_bits': 32}, {'word_count': True}, {'alignment': 2},
])
def test_only_exact_single_word_layout_is_implicit(change):
    layout = {**WORD, **change}
    param = dict(name='D', position=1, type=INT, direction='output', word_device_layout=layout)
    unit = _instruction([param], {})
    original = copy.deepcopy(unit)
    view = model_instruction_view(unit)
    actual = view['value']['parameter_tables'][0]['parameters'][0]
    assert actual.get('word_device_layout') == (layout if change else None)
    assert unit == original


def test_qualifications_share_a_bucket_only_inside_the_same_conditions():
    rule = dict(rule='device_class_requires_CPU', code='PLC_DEVICE_CPU', device_kinds=['R'],
                allowed_models=['FX3G', 'FX3U'])
    qualified = dict(rule, role='device_cpu_scope', status='formalized')
    digits = dict(rule='bit_digit_counts_must_match')
    unresolved = dict(rule='other', status='unresolved', minimum=7)
    unit = _instruction([], {
        'parameters.source_qualifications': [{'qualifications': [qualified, digits]},
                                              {'qualifications': [digits, unresolved]}],
        'constraints.device_models': rule,
    }, knowledge_status='source_verified')
    unit['value']['additional_knowledge'].append(dict(conditions=[{'context': 'other'}],
        semantics={'parameters.source_qualifications': {'qualifications': [qualified]}}))
    first, second = model_instruction_view(unit)['value']['additional_knowledge']
    assert first['knowledge_status'] == 'source_verified'
    assert first['semantics'] == {'constraints.device_models': [rule, digits, unresolved]}
    assert second == dict(conditions=[{'context': 'other'}], semantics={'constraints.device_models': rule})


def test_roles_and_execution_are_checked_per_claim_even_on_complete_tables():
    roles = dict(operands=[dict(name='S', purpose_class='operand')])
    extra = dict(operands=[dict(name='S', purpose_class='operand', data_type='any16')])
    unknown = dict(operands=[dict(name='N', purpose_class='operand')])
    ports = dict(binding='documented_structured_block_ports', symbols=['EN', 'ENO', 's'],
                 argument_order='not_inferred', types_and_directions='separate_facts')
    constraint = dict(ports, enable='required')
    for param in [dict(name='S'), dict(name='S', type=INT, purpose='source')]:
        unit = _instruction([param], {
            'parameters.operand_roles': [roles, extra, unknown],
            'parameters.connection_role': [ports, constraint],
            'execution.form': [dict(form='continuous', width_bits=16), dict(form='continuous', width_bits=32)],
            'execution.source_form': [dict(form='continuous'), dict(form='pulse'), dict(form='continuous', on='edge')],
        })
        group, = model_instruction_view(unit)['value']['additional_knowledge']
        assert group['semantics'] == {
            'parameters.operand_roles': [extra, unknown],
            'parameters.connection_role': constraint,
            'execution.form': dict(form='continuous', width_bits=32),
            'execution.source_form': [dict(form='pulse'), dict(form='continuous', on='edge')],
        }


@pytest.mark.parametrize('dimension', ['effects.bound_relation', 'effects.expression_write', 'effects.conditional_results'])
def test_effect_types_are_redundant_only_for_the_same_operand_and_exact_type(dimension):
    param = dict(name='D', type=INT, purpose='target', facet_alternatives={'type': [INT], 'purpose': ['target', 'result']})
    binding = dict(parameter='D', type=INT)
    different = [dict(binding, type=dict(INT, **change)) for change in [{'bits': 32}, {'signed': True}]]
    effects = [dict(inputs=['D'], output='D', operand_binding=dict(inputs=[binding], output=out))
               for out in [binding, *different, dict(binding, offset=1), dict(binding, parameter='X')]]
    unit = _instruction([param], {dimension: effects})
    view = model_instruction_view(unit)['value']
    assert view['parameter_tables'][0]['parameters'][0]['facet_alternatives'] == {'purpose': ['result']}
    results = view['additional_knowledge'][0]['semantics'][dimension]
    assert results[0] == dict(inputs=['D'], output='D')
    assert [row['operand_binding']['output'] for row in results[1:]] == [
        row['operand_binding']['output'] for row in effects[1:]]


def test_factored_forms_do_not_borrow_a_trigger_or_width_from_a_sibling():
    sem = {'execution.form': dict(form='continuous', width_bits=16)}
    unit = _instruction([], sem)
    unit['value']['forms'].append(dict(opcode='DOPP', data_bits=32, modifiers={'pulse': True}))
    a, b = instruction_form_units(model_instruction_view(unit))
    assert [a['target'], b['target']] == ['OP', 'DOPP']
    assert b['value']['additional_knowledge'][0]['semantics'] == sem


def test_applicability_requires_identical_conditions_on_every_form():
    condition = [{'context': 'serial_number', 'minimum': '16112'}]
    shared = {'model_states': {'Q03UDV': 'supported'}}
    other = {'available': True}
    unit = _instruction([], {'identity.applicability': [shared, other]}, conditions=condition)
    unit['value']['forms'] = [dict(opcode=name, applicability=[
        dict(value=shared, conditions=condition), dict(value=other, conditions=conditions)])
        for name, conditions in [('OP', condition), ('OPP', [{'context': 'different'}])]]
    group, = model_instruction_view(unit)['value']['additional_knowledge']
    assert group == dict(conditions=condition, semantics={'identity.applicability': other})


def test_conditional_table_cannot_erase_a_general_type_or_last_qualified_role():
    effect = dict(inputs=['D'], operand_binding={'inputs': [dict(parameter='D', type=INT)]})
    unit = _instruction([dict(name='D', type=INT)], {'effects.bound_relation': effect})
    condition = [{'context': 'program_context', 'equals': 'sfc'}]
    unit['value']['parameter_tables'][0]['conditions'] = condition
    other = dict(conditions=condition, knowledge_status='unresolved', semantics={
        'parameters.operand_roles': {'operands': [dict(name='D', purpose_class='operand')]}})
    unit['value']['additional_knowledge'].append(other)
    assert model_instruction_view(unit)['value']['additional_knowledge'] == unit['value']['additional_knowledge']


@pytest.fixture(scope='module')
def full_registry():
    from knowledge import index_access, mode
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    if (mode.is_references_only() or not index_access.index_path()
            or not DEFAULT_INSTRUCTION_REGISTRY.selected_owner_database_path()):
        pytest.skip('Requires mounted fact index and Owner Store')
    from agent_runtime.plc_tools import build_default_tool_registry
    return build_default_tool_registry()


def _read(registry, tool, cpu, **args):
    from agent_runtime.plc_tools import build_tool_context
    ctx = build_tool_context({'id': 'presentation', 'plc_model': cpu, 'target_mode': 'ladder'})
    res = registry.call(tool, {**args, 'read_budget_tokens': 64000}, ctx)
    assert res['ok'] and res['data']['delivery']['complete']
    return res['data']['document']


def _manual(registry, opcode, cpu='FX3U'):
    doc = _read(registry, 'search_plc_manual', cpu, query=opcode, language='ladder', plc_model=cpu)
    return next(unit['value'] for row in doc['results'] for unit in row['knowledge']
                if unit['kind'] == 'instruction' and unit['target'] == opcode)


@pytest.mark.parametrize('opcode', ['DMOV', 'DINC'])
def test_real_double_word_layout(full_registry, opcode):
    value = _manual(full_registry, opcode)
    layouts = [p['word_device_layout'] for t in value['parameter_tables'] for p in t['parameters']
               if 'word_device_layout' in p]
    assert layouts and all((layout['value_bits'], layout['word_count']) == (32, 2) for layout in layouts)


def test_real_wsfr_serial_condition(full_registry):
    value = _manual(full_registry, 'WSFR', 'Q03UDV')
    assert any(c.get('kind') == 'serial_number_minimum' and str(c.get('minimum')) == '16112'
               for group in value['additional_knowledge'] for c in group.get('conditions', []))


def test_real_wsfl_keeps_bounds_operands_and_cpu_restrictions(full_registry):
    value = _manual(full_registry, 'WSFL')
    sem = next(g['semantics'] for g in value['additional_knowledge'] if 'effects.bound_relation' in g['semantics'])
    bounds = sem['constraints.operand_relation']['ordered_bounds']
    assert {'maximum': 512, 'parameter': 'N1'} in bounds
    assert {'maximum_operand': 'N1', 'minimum': 0, 'parameter': 'N2'} in bounds
    assert sem['constraints.operand_devices']['rule'] == 'bit_digit_counts_must_match'
    models = {k: row['allowed_models'] for row in sem['constraints.device_models'] for k in row.get('device_kinds', [])}
    assert models == {'R': ['FX3G', 'FX3GC', 'FX3U', 'FX3UC'], 'U_G': ['FX3U', 'FX3UC']}
    assert 'parameters.source_qualifications' not in sem
    assert 'operand_binding' not in sem['effects.bound_relation']
    assert sem['effects.bound_relation']['inputs'] == ['S', 'D', 'N1', 'N2']


def _range_copies(semantics):
    # The original FX3U store formalized only the forward copy. Multiple
    # qualified claims in a single group share the same dimension as a list.
    copies = semantics.get('effects.range_copy', [])
    return copies if isinstance(copies, list) else [copies]


def test_real_bmov_direction_overlap_and_count(full_registry):
    value = _manual(full_registry, 'BMOV')
    sem = next(g['semantics'] for g in value['additional_knowledge'] if 'effects.range_copy' in g['semantics'])
    copies = _range_copies(sem)
    assert len(copies) in (1, 2)
    assert all(c['max_count'] == 512 and c['read_mode'] == 'snapshot' for c in copies)
    expected = [(False, 'S', 'D'), (True, 'D', 'S')]
    assert sorted((c['required_state']['M8024'], c['source'], c['destination'])
                  for c in copies) == expected[:len(copies)]
    rule = next(rule for entry in sem['effects.documented_processing'] for rule in entry['rules']
                if rule['kind'] == 'range_copy')
    assert rule['overlap'] == 'preserve_source_data_by_automatic_transfer_order'
    assert rule['direction_selector'] == {
        'device': 'M8024', 'false': {'source': 'S', 'destination': 'D'}, 'true': {'source': 'D', 'destination': 'S'}}


def _device(kind, target, models, **value):
    return dict(kind=kind, target=target, scope={'models': models}, value=value)


def test_device_family_scope_addresses_and_citations_are_reconciled_together():
    from knowledge.fact_coverage import included_evidence_ids
    from knowledge.evidence import KnowledgeContext
    from shared.model_context import knowledge_unit_key, technical_block, technical_context_units

    def output(address, model='FX3U', status='valid'):
        return _device('device_family', 'Y', [model], cpu=model, family='Y', address=address,
                       range_basis='model_address_numbering', numbering_status=status,
                       allocation_constraints={'io_combined_maximum_points': 256})
    raw = [output('Y0'), output('Y1'), output('Y1'), output('Y8', status='invalid'), output('Y2', 'FX5U')]
    records = [dict(id=str(i), model_text=technical_block(unit), citation_origin={'id': str(i)})
               for i, unit in enumerate(raw)]
    ctx = KnowledgeContext('\n'.join(row['model_text'] for row in records),
                           {'plc_model': 'FX3U', 'records': records})
    origins = {}
    fx3, fx5 = technical_context_units(ctx, origins=origins)
    assert fx3['value']['addresses'] == ['Y0', 'Y1']
    assert fx3['value']['additional_records'] == [raw[3]['value']]
    assert fx3['value']['allocation_constraints'] == {'io_combined_maximum_points': 256}
    assert fx5 == raw[4]
    assert origins[knowledge_unit_key(fx3)] == [{'id': str(i)} for i in range(4)]
    assert set(included_evidence_ids(technical_block(fx3), records)) == {'0', '1', '2', '3'}
    fx3['value']['addresses'].remove('Y1')
    assert set(included_evidence_ids(technical_block(fx3), records)) == {'0', '3'}


def test_unmatched_cpus_and_qualified_family_claims_are_never_reassigned():
    from shared.model_context import technical_block, technical_context_units
    claims = [_device('device_family', 'D', ['FX3U', 'FX3UC'], maximum_number=8511),
              _device('device_family', 'D', ['FX5U', 'FX5UC'], maximum_number=7999)]
    conditional = dict(claims[0], conditions=[dict(context='cpu', allowed_models=['FX3UC'])])
    text = '\n'.join(technical_block(u) for u in [*claims, conditional])
    assert technical_context_units(text) == [*claims, conditional]
    current, other, restricted = technical_context_units(text, plc_model='FX3U')
    assert current['scope']['models'] == restricted['scope']['models'] == ['FX3U']
    assert restricted['conditions'] == conditional['conditions']
    assert other == claims[1]


def test_fuzzy_device_filter_respects_named_confirmed_and_instruction_dependencies():
    from knowledge.device_presentation import select_device_evidence
    from shared.model_context import technical_block

    def hit(name, function, origin='residual'):
        packet = _device('device', name, ['FX3U'], semantic_facts={'function': function})
        return dict(fact_kind='device', fact_target=name, _origin=origin, model_text=technical_block(packet))
    rows = [hit('M8013', 'clock_pulse'), hit('M8198', 'high_speed_counter_edge_count_selector'),
            hit('M8318', 'bfm_initialization_failure'), hit('M8394', 'hcmov_interrupt_program_drive_contact'),
            hit('M8168', 'smov_hex_data_handling', 'required_dependency'),
            hit('D8120', 'serial_format', 'named'), hit('M8029', 'completion_flag'),
            hit('M100', 'clock_pulse'), hit('M8011', 'clock_pulse', 'supporting')]
    effect = dict(fact_kind='instruction', fact_target='EXAMPLE',
                  text=json.dumps({'required_state': {'M8318': False}}))
    kept = select_device_evidence([*rows, effect], plc_model='FX3U', task_type='generate',
                                  query='M8013', confirmed_spec={'bindings': [{'address': 'M8198'}]})
    assert [r['fact_target'] for r in kept] == ['M8013', 'M8198', 'M8318', 'M8168', 'D8120', 'M8029', 'M100', 'EXAMPLE']


@pytest.mark.parametrize('device,function,requirement', [
    ('M8199', 'high_speed_counter_edge_count_selector', 'C255 计数'),
    ('M8411', 'modbus_configuration_request', 'Modbus 串口通信'),
    ('M8351', 'y001_positioning_instruction_activation', '脉冲输出定位'),
    ('SM412', 'clock', '周期脉冲'),
])
def test_special_subsystems_need_an_explicit_use_or_dependency(device, function, requirement):
    from knowledge.device_presentation import select_device_evidence
    from shared.model_context import technical_block
    cpu = 'Q03UDV' if device.startswith('SM') else 'FX3U'
    packet = _device('device', device, [cpu], semantic_facts={'function': function})
    row = dict(fact_kind='device', fact_target=device, _origin='residual', model_text=technical_block(packet))
    def select(query):
        return select_device_evidence([row], query=query, plc_model=cpu, task_type='generate')
    assert not select('到位反馈，超时五秒报警')
    assert select(requirement) == [row]
    assert select(device) == [row]


def _knowledge(registry, query, tool):
    if tool == 'get_generation_context':
        doc = _read(registry, tool, 'FX3U', user_requirement=query, workflow='direct_generation')
        return doc['generation_input']['knowledge']
    doc = _read(registry, tool, 'FX3U', query=query, language='ladder', plc_model='FX3U')
    return [unit for row in doc['results'] for unit in row['knowledge']]


@pytest.mark.parametrize('tool', ['search_plc_manual', 'get_generation_context'])
@pytest.mark.parametrize('query,device,function', [
    ('1 秒闪烁报警灯', 'M8013', 'clock_pulse'),
    ('高速计数器 C251 计数方向', 'M8198', 'high_speed_counter_edge_count_selector'),
    ('M8002 首扫初始化', 'M8002', 'initial_pulse'),
    ('上电初始化', 'M8002', 'initial_pulse'),
    ('常通', 'M8000', 'plc_run_state_monitor'),
    ('D8120 串口通信格式', 'D8120', None),
])
def test_device_selection_keeps_named_and_functional_targets(full_registry, tool, query, device, function):
    units = _knowledge(full_registry, query, tool)
    if function is None:
        # The index supplies address numbering, not a serial-format bit table.
        family = next(u for u in units if u['kind'] == 'device_family' and u['target'] == 'D')
        assert family['value']['address'] == device
        assert family['value']['numbering_status'] == 'valid'
        assert 'io_combined_maximum_points' not in family['value'].get('allocation_constraints', {})
        return
    match = next(u for u in units if u['kind'] == 'device' and u['target'] == device)
    assert match['scope']['models'] == ['FX3U']
    facts = match['value']['semantic_facts']
    assert facts['function'] == function
    if device == 'M8013':
        assert facts['period_ms'] == 1000
    if device == 'M8198':
        assert 'C251' in facts['counters']
        assert sum(u['kind'] == 'device_family' and u['target'] == 'C' for u in units) == 1


def test_timer_tables_remain_complete_and_clock_selection_is_explicit(full_registry):
    units = _knowledge(full_registry, '到位超时5秒后停机报警，定时器复位后再启动。', 'get_generation_context')
    assert not {u.get('target') for u in units} & {'M8011', 'M8012', 'M8013', 'M8014', 'M8198', 'M8199'}
    timer, = [u['value'] for u in units if u['kind'] == 'device_family' and u['target'] == 'T']
    assert timer['maximum_number'] == 511
    assert 'io_combined_maximum_points' not in timer.get('allocation_constraints', {})
    for first, last, ms, latched in [(0, 199, 100, False), (200, 245, 10, False),
                                     (246, 249, 1, True), (250, 255, 100, True), (256, 511, 1, False)]:
        for n in range(first, last + 1):
            out, = [r for r in timer['OUT'] if r['first'] <= n <= r['last']]
            region, = [r for r in timer['ranges'] if r['first'] <= n <= r['last']]
            assert out['unit_ms'] == region['unit_ms'] == ms
            assert out['reset_on_disable'] is not latched and region['latched'] is latched
            assert (region['timer_class'] == 'accumulative') is latched
    assert next(r for r in timer['ranges'] if r['first'] == 192)['timer_class'] == 'subroutine_and_interrupt_subroutine'


def test_bulk_copy_keeps_instruction_dependency_without_special_module_noise(full_registry):
    units = _knowledge(full_registry, '如何批量复制连续寄存器？', 'get_generation_context')
    assert not {'M8168', 'M8318', 'M8394'} & {u.get('target') for u in units}
    bmov = next(u for u in units if u.get('target') == 'BMOV' and u['kind'] == 'instruction')
    assert any(c['required_state'] == {'M8024': False}
               for g in bmov['value']['additional_knowledge'] for c in _range_copies(g['semantics']))
    for u in units:
        if u.get('target') == 'M8024':
            assert u['value']['semantic_facts']['function'] == 'bmov_direction_reverse'


def test_manual_inline_schema_matches_direct_and_stays_compact():
    pytest.importorskip('mcp')
    from agent_runtime.plc_tools import build_tool_context
    from agent_runtime.runtime import build_default_tool_runtime
    from integrations.mcp.context_provider import StaticToolContextProvider
    from integrations.mcp.discovery import DiscoveryAdapter
    from integrations.mcp.tool_adapter import MCPToolAdapter
    tool = 'search_plc_manual'
    direct = MCPToolAdapter(build_default_tool_runtime(), StaticToolContextProvider(build_tool_context({'plc_model': 'FX5U'})))
    compact = DiscoveryAdapter(direct, mode='standalone')
    rows = compact.call_tool('gxworks_discover', {'query': tool}, 'inline').structured_content['data']['matches']
    schema = next(row['inputSchema'] for row in rows if row['name'] == tool)
    assert schema == next(t.input_schema for t in direct.list_tools() if t.name == tool)
    assert len(json.dumps(schema, ensure_ascii=False).encode()) == 2205 < 3200


@pytest.mark.parametrize('kind,data,missing', [
    ('contact', dict(combine='and', test='rising_edge', operand='s', negate_test=False,
                     combines_with='preceding_ladder_operation_result'), 'combine'),
    ('coil', dict(target='d', operation='assign', value='preceding_operation_result'), 'value'),
    ('pulse_output', dict(target='d', edge='falling', trigger_object='execution_command',
                          normal_on_duration_scans=1, otherwise=False), 'edge'),
    ('timer', dict(target='d', preset='sv', done_comparison='current_greater_or_equal_preset',
                   retentive_reset_instruction='RST', when_disabled={
                       'T': 'clear_value_and_contact', 'ST': 'hold_value_and_contact'}), 'when_disabled'),
    ('counter', dict(target='d', preset='sv', device_kind='LC', increment=1,
                     count_event='execution_command_rising_edge', preset_zero_effective_value=1,
                     while_command_on='no_additional_count',
                     after_count_up='hold_value_and_contact_until_reset'), 'count_event'),
    ('device_state', dict(target='d', operation='reset', bit_value=False, when_disabled='unchanged',
                          word_value=0, timer_counter={'current_value': 0, 'contact': False}), 'timer_counter'),
    ('reset', dict(operation='clear', first='d1', last='d2', same_device_type_required=True,
                   inclusive=True, nonascending='reset_first_only'), 'last'),
    ('arithmetic', dict(operation='increment', target='d', amount=1, signed=True, width_bits=32), 'amount'),
    ('exchange', dict(operands=['d1', 'd2'], width_bits=16), 'operands'),
    ('rotation', dict(target='d', distance='n', direction='left', width_bits=32, includes_carry=False),
     'includes_carry'),
    ('rotation', dict(operation='rotate', data_operand='D', count_operand='n', direction='right',
                      width_bits=16, bits_per_digit=4, carry_device='SM700', carry_flag='included',
                      carry_result='last_shifted_bit', operand_width_policy='word_width_or_digit_specified_bits',
                      reference_domain='positive_effective_count', count_policy='modulo_effective_operand_bits'),
     'carry_result'),
    ('shift', dict(operation='shift_device_span', direction='right', data_operand='D', range_count_operand='n',
                   carry_device='SM700', carry_result='last_shifted_out_element', shift_units=1, element_bits=1,
                   fill_value=0, fill_position='last_element', source_state='before_instruction_evaluation',
                   reference_domain='positive_span_count'), 'fill_value'),
    ('shift', dict(source='s', start='d', region_length='n1', distance='n2', direction='left',
                   unit='bit', fill_start='start'), 'source'),
    ('population_count', dict(source='s', target='d', width_bits=32, counted_bit=1), 'counted_bit'),
    ('bit_judgment', dict(source='s', target='d', bit_position='n', width_bits=32,
                          result='selected_bit_state', least_significant_bit=0), 'result'),
    ('aggregate', dict(operation='mean', source_start='s', target='d', count='n', width_bits=16,
                       remainder='discard'), 'remainder'),
    ('aggregate', dict(operation='sum', source_start='s', target='d', count='n', source_width_bits=32,
                       result_width_bits=64, signed=True, reads_destination_before_write=False), 'result_width_bits'),
    ('annunciator', dict(operation='assign_command', target='d', number_table='SD64..SD79',
                         count_register='SD63', table_capacity=16, remove_table_entry=False), 'remove_table_entry'),
    ('annunciator', dict(operation='reset', target='d', number_table='SD64..SD79',
                         count_register='SD63', table_capacity=16, remove_table_entry=True), 'count_register'),
    ('queue', dict(operation='read_oldest', order='FIFO', source='s', target='d', span_including_pointer='n',
                   pointer='s', read_offset=1, pointer_delta=-1, remaining_data='shift_toward_pointer_one_word',
                   when_empty='unchanged'), 'pointer_delta'),
    ('counted_table', dict(operation='read_oldest', table='d', transfer_to='s', count_at_offset=0,
                           first_data_offset=1, pointer_delta=-1, apply_delta='successful_operation_only',
                           element_bits=16, table_access='read_write', read_offset=1,
                           remaining='compact_forward_one_word'), 'remaining'),
    ('character_string', dict(operation='concatenate', sources=['S1', 'S2'], destination='D', terminator_byte=0,
                              first_byte='low', transfer_through='first_nul', zero_unused_high_byte=True,
                              remove_first_terminator=True, when_both_empty='write_zero_word'), 'remove_first_terminator'),
    ('in_place', dict(operation='exchange', operands=['D1', 'D2'], reads=['D1', 'D2'], writes=['D1', 'D2'],
                      normal_operation='exchange_original_values', width_bits=32, trigger='pulse'), 'reads'),
    ('in_place', dict(operation='decrement', operands=['D'], reads=['D'], writes=['D'], delta=-1,
                      unsigned=True, width_bits=16, trigger='continuous'), 'delta'),
    ('counted_table', dict(operation='insert', table='d', value='s', count_at_offset=0, first_data_offset=1,
                           pointer_delta=1, apply_delta='successful_operation_only', element_bits=16,
                           table_access='read_write', position='n', position_origin=1, following='move_back_one_word',
                           upper_bound='previous_count_plus_one'), 'pointer_delta'),
    ('documented_processing', dict(declaration_kind='standard_function', operation='right_shift',
                                   output_type='same_as_data_input', data_types=['WORD', 'DWORD'], count='n',
                                   low_bits={'WORD': 4, 'DWORD': 5}, vacant_bits=0, source='s',
                                   destination='d'), 'vacant_bits'),
    ('documented_processing', dict(declaration_kind='standard_function', operation='bitwise_xor',
                                   output_type='same_as_data_input', data_types=['BOOL', 'WORD', 'DWORD'],
                                   inputs='s1..sN', minimum=2, maximum=28, source='s1', destination='d',
                                   set_bit_when='odd_count_of_set_input_bits'), 'maximum'),
    ('queue', dict(operation='append', source='s', target='d', span_including_pointer='n',
                   pointer='d', write_offset='previous_count_plus_one', pointer_delta=1,
                   reference_domain='space_available'), 'write_offset'),
])
def test_documented_effect_requires_result_and_bindings(kind, data, missing):
    from knowledge.instruction_presentation import substantive_effect

    def accepts(value):
        return substantive_effect({'dimension': 'effects.' + kind, 'value': value})

    assert accepts(data)
    assert not accepts({k: v for k, v in data.items() if k != missing})
    assert not accepts(dict(data, knowledge_scope='operation_summary'))
    assert not accepts(dict(data, full_source_relation_complete=False))
    assert not accepts(dict(data, unresolved_items=['result']))
    assert not accepts({**data, missing: 'unknown'})


@pytest.mark.parametrize('other,details', [
    ('execution.trigger', {'trigger': 'execution_condition_rising_edge'}),
    ('execution.form', {'form': 'pulse'}),
    ('execution.disabled_state', {'trigger': 'rising_edge'}),
])
def test_active_drive_modes_cannot_contradict_the_declared_execution_form(other, details):
    from knowledge.structured_facts import _aspect_state, instruction_aspect_gap_reasons

    base = dict(id='base', dimension='execution.form', value={'form': 'continuous'},
                status='source_verified', verification='source_checked',
                sources=[{'manual_id': 'fx3_programming_r', 'pdf_page': 565}],
                scope={'models': ['FX3U'], 'languages': ['ladder'], 'forms': ['TCMP']})
    second = dict(base, id='other', dimension=other, value=details)
    packet = dict(target='TCMP', value=dict(facts=[base, second]))
    scope = dict(model='FX3U', language='ladder')
    state = _aspect_state(packet, 'execution', query='TCMP', **scope)
    assert state == 'unresolved'
    assert instruction_aspect_gap_reasons(packet, 'execution', state=state, **scope) == ['source_conflict']
    second['scope'] = dict(base['scope'], languages=['st'])
    assert _aspect_state(packet, 'execution', query='TCMP', **scope) == 'answered'
    second['scope'] = base['scope']
    second['conditions'] = [{'context': 'project_mode', 'equals': 'structured_ladder_block'}]
    second['selection_applicability'] = 'unverified'
    assert 'source_conflict' not in instruction_aspect_gap_reasons(packet, 'execution', state=state, **scope)
    second.update(selection_applicability='applicable', value={'trigger': 'each_evaluation_when_execution_condition_true'},
                  dimension='execution.trigger')
    assert _aspect_state(packet, 'execution', query='TCMP', **scope) == 'answered'


@pytest.mark.parametrize('model, token, meaning, page, right', [
    ('FX5U', 'SD0', 'latest_self_diagnostic_error_code', 868, 'read'),
    ('FX5U', 'SM0', 'latest_self_diagnostic_error', 841, 'read'),
    ('R04CPU', 'SM50', 'error_reset', 933, 'read_write'),
    ('L04HCPU', 'SD75', 'annunciator_number', 638, 'read'),
    ('MXF100-8', 'SM56', 'instruction_execution_fault', 2894, 'read'),
    ('MXR300-16', 'SD12', 'diagnostic_error_code', 2589, 'read'),
])
def test_diagnostic_access_and_purpose_answer_only_supported_questions(model, token, meaning, page, right):
    from knowledge.structured_facts import _special_permission_records, authored_packet, retrieval_coverage
    from shared.model_context import technical_fact_packet

    selected = _special_permission_records([token], model, None)
    record, = selected
    packet = authored_packet(record)
    assert packet['sources'][0]['pdf_pages'] == [page]
    unit = technical_fact_packet(packet)
    assert unit['value']['definition']['meaning'] == meaning
    assert unit['value']['access'] == right
    args = dict(plc_model=model, targets={'devices': [token]})
    for query in ('含义', '用途和读写权限', ' meaning and read access'):
        result = retrieval_coverage(token + query, selected, **args)
        assert result['status'] == 'complete'
        assert result['targets'][0]['aspects'][0] == dict(aspect='purpose', status='answered')
    for query in ('', '用途和限制', '发生原因', '功能和接线', '怎么读', '复位方法'):
        assert retrieval_coverage(token + query, selected, **args)['status'] == 'incomplete'


@pytest.mark.parametrize('model, address, expected, status', [
    ('FX5UC', 'SM8571', 'not_applicable', 'complete'),
    ('FX5UJ', 'SD8166.A', 'not_applicable', 'complete'),
    ('FX5S', 'SM8161', 'read_write', 'complete'),
    ('FX5U', 'SD9241', 'write', 'complete'),
    ('R04CPU', 'SM772', 'conditional', 'incomplete'),
    ('R08SFCPU', 'SM772', 'not_applicable', 'complete'),
    ('L04HCPU', 'SD414', 'read_write', 'complete'),
    ('MXR300-16', 'SM420', 'read', 'complete'),
    ('MXF100-8', 'SM6300', 'conditional', 'incomplete'),
    ('MXF100S-8', 'SD5586', 'read', 'complete')])
def test_setting_side_answers_only_the_selected_device_permission(model, address, expected, status):
    from knowledge.structured_facts import resolve_device_records, retrieval_coverage, authored_packet
    from shared.model_context import technical_fact_packet
    results = resolve_device_records([address, address.lower()], plc_model=model)
    permissions = [r for r in results if r.get('device_permission')]
    assert len(permissions) == 1
    record = permissions[0]
    packet = authored_packet(record)
    unit = technical_fact_packet(packet)
    assert unit['value']['access'] == expected
    assert unit['target'] == address and unit['scope']['models'] == [model]
    assert packet['sources'][0]['pdf_pages'] and packet['sources'][0]['official_url']
    args = dict(plc_model=model, targets={'devices': [address]})
    query = address + ' 的读写权限'
    coverage = retrieval_coverage(query, permissions, delivered_records=[], **args)
    assert coverage['status'] == status and coverage['targets'][0]['delivery'] == 'pending'
    assert retrieval_coverage(query + '和作用', permissions, **args)['status'] == 'incomplete'
    assert retrieval_coverage(address, permissions, **args)['status'] == 'incomplete'
    if address == 'SM420':
        assert unit['value']['instruction_writers'] == ['DUTY']
    if address == 'SM6300':
        applied = resolve_device_records([address], plc_model=model, hardware_context={'analog_adapter_1': 'FX5-4AD-ADP'})
        assert next(r['device_permission'] for r in applied if r.get('device_permission'))['access'] == 'read'
