"""Lossless model views, independent of the validator and the source definitions."""
import copy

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


def test_real_bmov_direction_overlap_and_count(full_registry):
    value = _manual(full_registry, 'BMOV')
    sem = next(g['semantics'] for g in value['additional_knowledge'] if 'effects.range_copy' in g['semantics'])
    assert sem['effects.range_copy']['max_count'] == 512
    rule = next(rule for entry in sem['effects.documented_processing'] for rule in entry['rules']
                if rule['kind'] == 'range_copy')
    assert rule['overlap'] == 'preserve_source_data_by_automatic_transfer_order'
    assert rule['direction_selector'] == {
        'device': 'M8024', 'false': {'source': 'S', 'destination': 'D'}, 'true': {'source': 'D', 'destination': 'S'}}
