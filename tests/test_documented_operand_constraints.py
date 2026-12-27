# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Shared source-shaped relations and their actual native execution binding."""
import copy

import pytest

from plc.instruction_constraints import check_fact_constraints, check_instruction_constraints
from plc.instruction_constraints import _condition
from plc.instruction_definition import UnknownInstructionSemantics


def _typed_device_groups(kinds, *, order=('d', 'Set_value'), maximum=10):
    selector = {'device_kind': list(kinds), 'operand': 'd'}
    mode = {'context': 'project_mode', 'equals': 'native_ladder_instruction'}
    common = dict(scope={'forms': ['COPY'], 'models': ['FX5U'], 'languages': ['ladder']},
                  status='source_verified', verification='source_checked',
                  sources=[{'manual_id': 'example', 'pdf_page': 12}])
    name = kinds[0]
    table = dict(common, id=name + '-pins', dimension='parameters.typed_operands',
                 conditions=[selector, mode], value={'representation': mode['equals'],
                 'operand_count': len(order), 'operands': [{'name': k} for k in order]})
    limit = dict(common, id=name + '-range', dimension='constraints.numeric_ranges',
                 conditions=[selector, mode], depends_on=[table['id']],
                 value={'ranges': [{'operand_index': 1, 'minimum': 0, 'maximum': maximum}]})
    return table, limit


def _device_report(groups, operands, *, context=None, value=12):
    return check_fact_constraints(groups, {'$OPERANDS': operands, '$1': value},
        target='COPY', plc_model='FX5U', language='ladder',
        context={'project_mode': 'native_ladder', **(context or {})})


@pytest.mark.parametrize('device,active,excluded,status', [
    ('C0', 'C', 'T', 'passed'), ('c1z0', 'C', 'T', 'passed'),
    ('T0', 'T', 'C', 'failed'), ('T1Z0', 'T', 'C', 'failed'),
    ('ST0', 'T', 'C', 'failed'),
])
def test_condition_uses_the_device_of_the_checked_form(device, active, excluded, status):
    groups = [*_typed_device_groups(('T', 'ST')), *_typed_device_groups(('C',), maximum=20)]
    result = _device_report(groups, [device, 'K12'])
    checks = {r['fact_id']: r['status'] for r in result['checks']}
    assert checks[active + '-range'] == status
    assert checks[excluded + '-range'] == 'not_applicable'
    assert result['status'] == status


def test_conditional_device_binding_keeps_unknowns_and_cannot_be_spoofed():
    groups = _typed_device_groups(('T', 'ST'))
    for tokens in (['label', 'K12'], ['T0'], [], ['T0Zbad', 'K12'], ['T99999999', 'K12'],
                   ['T0', 'K12', 'K3'], ['K1', 'K12']):
        result = _device_report(groups, tokens, context={'$OPERAND_ROLES': ['D', 'SET_VALUE']})
        assert result['status'] == 'unverified'
    assert _device_report(groups, ['T0', 'D1Z0'], value=None)['status'] == 'unverified'
    assert _device_report([dict(groups[0], depends_on=['missing']), groups[1]], ['T0', 'K12'])['status'] == 'unverified'
    assert _device_report([dict(groups[0], status='declared_unverified'), groups[1]], ['T0', 'K12'])['status'] == 'unverified'
    assert _device_report(groups, ['T0', 'K12'], context={'project_mode': 'structured_ladder_block'})['status'] != 'failed'
    assert _device_report(_typed_device_groups(('unknown_class',)), ['T0', 'K12'])['status'] == 'unverified'


def test_device_selector_does_not_assume_first_operand_or_mix_signatures():
    groups = _typed_device_groups(('T',), order=('s', 'd'))
    from plc.instruction_constraints import bind_operand_signature
    args = dict(target='COPY', plc_model='FX5U', language='ladder', context={'project_mode': 'native_ladder'})
    assert bind_operand_signature(groups, **args, operand_tokens=['D10', 'T0']) == ('S', 'D')
    assert bind_operand_signature(groups, **args, operand_tokens=['T0', 'D10']) is None
    assert bind_operand_signature(groups, **args) is None
    both = [*groups, *_typed_device_groups(('C',))]
    assert bind_operand_signature(both, **args, operand_tokens=['C0', 'T0']) is None


def test_ordinary_bit_selection_excludes_special_coils_and_unknown_labels():
    from plc.instruction_constraints import bind_operand_signature
    groups = _typed_device_groups(('ordinary_bit_excluding_F_T_ST_C_LC',), order=('d',))
    def bind(device):
        return bind_operand_signature(groups, target='COPY', plc_model='FX5U', language='ladder',
            context={'project_mode': 'native_ladder_instruction'}, operand_tokens=[device])
    assert bind('M0') == bind('Y10') == ('D',)
    for token in ('C1', 'T1', 'F1', 'D5', 'ST1', 'LC1', 'missing'):
        assert bind(token) is None


@pytest.mark.parametrize('cpu', ['R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_long_timers_do_not_match_ordinary_coils_or_short_presets(cpu):
    from plc.instruction_constraints import _device_kind_matches
    def matches(kinds, operand):
        return _device_kind_matches({'operand': 'd', 'device_kind': kinds}, ('D',), [operand], cpu)
    for device in ('LT1', 'LST1'):
        assert matches(['LT', 'LST'], device)
        assert not matches(['T', 'ST'], device)
        assert not matches(['ordinary_bit_excluding_F_T_ST_C_LC'], device)
        assert matches(['bit_word_timer_counter_excluding_F'], device)


def _bound_range_inputs(style='decimal_or_word'):
    table, limits = _typed_device_groups(('T', 'ST'), maximum=32767)
    value = limits['value']
    value['native_token'] = style
    value['parameter_binding'] = dict(basis='reviewed_language_signature', language='ladder',
                                      signature_fact=table['id'], operand_index=1, direction='input',
                                      parameter_name='Set_value')
    table['value']['operands'][1]['direction'] = 'input'
    if style == 'nesting_number':
        table['value']['operands'][1]['name'] = value['parameter_binding']['parameter_name'] = 'n'
        value['ranges'][0]['maximum'] = 14
    return [table, limits]


@pytest.mark.parametrize('token,number,status', [
    ('K32767', 32767, 'passed'), ('K32768', 1, 'failed'), ('K-1', -1, 'failed'),
    ('H10', 16, 'failed'), ('H8000', None, 'failed'), ('K4M0', 3, 'failed'),
    ('T12', 6, 'failed'), ('C2', 1, 'failed'), ('ST3Z0', 2, 'failed'),
    ('D0', 12, 'passed'), ('D0Z0', None, 'unverified'), ('Label', 4, 'unverified'),
    ('D2.1', 1, 'failed'), ('LC3', 6, 'failed'), ('M2', 1, 'failed'),
])
def test_typed_native_preset_restricts_the_spelling_before_interpreting_a_number(token, number, status):
    result = _device_report(_bound_range_inputs(), ['T0', token], value=number)
    assert result['status'] == status, result


@pytest.mark.parametrize('token,status', [
    ('N0', 'passed'), ('n14', 'passed'), ('N15', 'failed'), ('K1', 'failed'),
    ('D0', 'failed'), ('unknown_label', 'unverified'), ('N-1', 'failed'),
])
def test_native_nesting_device_is_not_an_arbitrary_integer(token, status):
    result = _device_report(_bound_range_inputs('nesting_number'), ['T0', token], value=2)
    assert result['status'] == status, result


@pytest.mark.parametrize('mutation', ['direction', 'name', 'requires', 'bad_flag', 'index', 'unknown_kind'])
def test_token_restrictions_need_the_declared_pin_and_its_dependency(mutation):
    table, check = _bound_range_inputs()
    binding = check['value']['parameter_binding']
    if mutation == 'direction':
        table['value']['operands'][1]['direction'] = 'output'
    if mutation == 'name':
        binding['parameter_name'] = 'd'
    if mutation == 'requires':
        check['depends_on'].clear()
    if mutation == 'bad_flag':
        binding['operand_index'] = True
    if mutation == 'index':
        check['value']['ranges'][0]['operand_index'] = 0
    if mutation == 'unknown_kind':
        check['value']['native_token'] = 'automatic'
    assert _device_report([table, check], ['T0', 'K10'])['status'] == 'unverified'


def _count_facts():
    common = {'scope': {'forms': ['COPY'], 'models': ['FX3U'], 'languages': ['ladder']},
              'status': 'source_verified', 'verification': 'source_checked',
              'sources': [{'manual_id': 'example', 'pdf_page': 12}],
              'conditions': [{'context': 'project_mode', 'equals': 'native_ladder_instruction'}]}
    table = dict(common, id='pins', dimension='parameters.typed_operands', value={
        'representation': 'native_ladder_instruction', 'operand_count': 2, 'operands': [
            {'name': 'D', 'direction': 'output'},
            {'name': 'N', 'direction': 'input', 'role': 'element_count',
             'type': {'kind': 'int', 'bits': 16, 'signed': True}}]})
    count = dict(common, id='count', dimension='parameters.2.range',
                 value={'position': 2, 'symbol': 'N', 'value': {'maximum': 10}})
    return [table, copy.deepcopy(count)]


def _count_report(facts, *, token='K11', number=11, mode='native_ladder', **kwargs):
    return check_fact_constraints(facts, {'$OPERANDS': ['D0', token], '$1': number},
        target='COPY', plc_model='FX3U', language='ladder', context={'project_mode': mode}, **kwargs)


@pytest.mark.parametrize('change', [
    {'scope': {'models': ['FX5U']}}, {'scope': {'forms': ['COPYP']}},
    {'scope': {'forms': ['COPY'], 'models': ['FX3U', 'FX5U'], 'languages': ['ladder']}},
    {'conditions': []}, {'conditions': [{'context': 'project_mode', 'equals': 'structured_ladder_block'}]},
    {'status': 'candidate_evidence'}, {'status': 'conflict'}, {'depends_on': ['missing']},
    {'sources': [{'manual_id': 'other'}]}, {'dimension': 'parameters.1.range'},
    {'value': {'position': 1, 'symbol': 'N', 'value': {'maximum': 10}}},
    {'value': {'position': 2, 'symbol': 'D', 'value': {'maximum': 10}}},
    {'value': {'position': 2, 'symbol': 'N', 'value': {'maximum': 10, 'unit': 'ms'}}},
    {'value': {'position': 2, 'symbol': 'N', 'value': {'maximum': True}}},
])
def test_parameter_range_needs_an_exact_native_count_witness(change):
    facts = _count_facts()
    assert _count_report(facts)['status'] == 'failed'
    facts[1].update(change)
    assert _count_report(facts)['status'] != 'failed'


def test_parameter_range_preserves_scope_ambiguity_and_stricter_rules():
    table, count = _count_facts()
    for mode in (None, 'structured_ladder_block'):
        assert _count_report([table, count], mode=mode)['status'] != 'failed'
    assert _count_report([table, count], phase='result')['status'] != 'failed'
    assert _count_report([table, count], token='D50', number=None)['status'] == 'unverified'
    assert _count_report([table, count], token='K10')['status'] == 'unverified'
    contrary = dict(count, id='different', value=dict(count['value'], value={'maximum': 12}))
    assert _count_report([table, count, contrary])['status'] == 'unverified'
    order = dict(count, id='order', dimension='parameters.order',
                 value={'representation': 'native_ladder_instruction', 'symbols': ['N', 'D']})
    assert _count_report([table, count, order])['status'] == 'unverified'
    strict = dict(count, id='strict', dimension='constraints.numeric_ranges',
                  value={'ranges': [{'operand_index': 1, 'maximum': 6}]})
    result = _count_report([table, count, strict], token='K7', number=7)
    assert result['status'] == 'failed' and result['findings'][0]['fact_id'] == 'strict'
    selected = _count_report([table, count, strict], root_ids=['strict'])
    assert selected['root_selection'] == ['strict'] and len(selected['checks']) == 1


@pytest.mark.parametrize('change', [
    {'unit': 'ms'}, {'direction': 'output'}, {'role': 'milliseconds'}, {'type': {'kind': 'int', 'bits': 16}},
    {'type': {'kind': 'int', 'bits': 16, 'signed': True, 'encoding': 'bcd'}},
])
def test_parameter_range_cannot_reinterpret_another_operand_domain(change):
    facts = _count_facts()
    facts[0]['value']['operands'][1].update(change)
    assert _count_report(facts)['status'] != 'failed'


@pytest.mark.parametrize('condition', [
    {'context': 'cpu_version', 'minimum': '3.00'}, {'context': 'machine_variant', 'equals': 'v2'}])
def test_parameter_range_keeps_conditions_and_dependencies(condition):
    facts = _count_facts()
    facts.append(dict(facts[0], id='available', dimension='identity.applicability',
                      value={'available': True}, conditions=[condition]))
    for group in facts[:2]:
        group['depends_on'] = ['available']
    result = check_fact_constraints(facts, {'$OPERANDS': ['D0', 'K11'], '$1': 11}, target='COPY',
        plc_model='FX3U', language='ladder', context={'project_mode': 'native_ladder', 'cpu_version': '2.20'})
    assert result['status'] != 'failed'


@pytest.mark.parametrize('opcode', ['BMOV', 'BMOVP'])
@pytest.mark.parametrize('src,dst,expected', [('K1M10', 'K1Y20', 'passed'), ('K1M10', 'K2Y20', 'failed'),
                                                ('D0', 'D10', 'passed')])
def test_fx3_block_transfer_digit_counts(opcode, src, dst, expected):
    values = {'$OPERANDS': [src, dst, 'K3'], '$2': 3, 'N': 3}
    result = check_instruction_constraints(opcode, values, plc_model='FX3U', language='ladder',
                                           context={'project_mode': 'native_ladder_instruction'})
    assert result['status'] == expected
    if expected == 'failed':
        assert any(r.get('reason') == 'digit_specification_count_mismatch' for r in result['checks'])


@pytest.mark.parametrize('number,observed,status', [(1, 1, 'passed'), (512, 512, 'passed'),
    (513, 513, 'failed'), (2, 3, 'unverified'), (2, None, 'unverified'), (2, True, 'unverified')])
def test_count_device_requires_the_value_of_the_actual_register(number, observed, status):
    def read(head, offset):
        assert (head, offset) == ('D50', 0)
        return observed

    values = {'$OPERANDS': ['D0', 'D100', 'D50'], '$2': number, 'N': number}
    context = {'project_mode': 'native_ladder_instruction', 'memory_reader': read}
    result = check_instruction_constraints('BMOV', values, plc_model='FX3U', language='ladder', context=context)
    count, = [r for r in result['checks'] if r['dimension'] == 'parameters.3.range']
    assert count['status'] == status and 'literal_base' not in count
    if status != 'unverified':
        assert (count['count_device'], count['count_value']) == ('D50', number)
    if status == 'failed':
        assert 'D50 (513)' in count['message'] and 'maximum 512' in count['message']
    context.pop('memory_reader')
    result = check_instruction_constraints('BMOV', values, plc_model='FX3U', language='ladder', context=context)
    assert result['status'] == 'unverified'


@pytest.mark.parametrize('op,count,expected', [
    ('BMOV', 'K513', 'failed'), ('BMOV', 'K0', 'passed'), ('BMOV', 'D50', 'unverified'),
    ('FMOV', 'K0', 'failed'), ('FMOV', 'K4', 'passed'), ('FMOV', 'K511', 'passed'),
    ('FMOV', 'H1FF', 'passed'), ('FMOV', 'K512', 'unverified'), ('FMOV', 'H200', 'unverified'),
    ('FMOV', 'K513', 'failed'), ('FMOV', 'H201', 'failed')])
def test_fx3u_transfer_count_range_reaches_both_ladder_validators(op, count, expected):
    from plc.instruction_constraints import literal_operand_values
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    from plc.validation import PLCJsonValidationError, validate_ladder_candidate_structure, validate_ladder_full

    args = ['D0' if op == 'BMOV' else 'K0', 'D1000', count]
    spec = DEFAULT_INSTRUCTION_REGISTRY.resolve(op, cpu='FX3U', operand_count=3)
    values = literal_operand_values(spec, args, plc_model='FX3U', opcode=op)
    result = check_instruction_constraints(op, values, plc_model='FX3U', language='ladder',
        context={'project_mode': 'native_ladder_instruction', 'cpu_version': '2.20'})
    check, = [row for row in result['checks'] if row['dimension'] == 'parameters.3.range']
    assert check['status'] == expected and check['operand'] == count
    assert (result['status'] == 'failed') == (expected == 'failed')
    assert any(s.get('manual_number') == 'JY997D16601' and s.get('revision') == 'R'
               and (258 if op == 'BMOV' else 262) in s['pdf_pages'] for s in check['sources'])
    if op == 'BMOV' and count == 'K0':
        assert check['range'] == {'maximum': 512}
    if count in ('K512', 'H200'):
        assert check['reason'] == 'source_range_disagreement'
        assert check['literal_base'] == (10 if count == 'K512' else 16)
        assert check['literal_range_status'] == ('passed' if count == 'K512' else 'failed')
        assert {r['base']: r['maximum'] for r in check['encoded_ranges']} == {10: 512, 16: 511}
    ladder = {'device_comments': {}, 'rungs': [{'rung_id': 1, 'header_element': None, 'shared_inputs': [],
        'branches': [{'branch_id': 1, 'y_offset_level': 0, 'inputs': [{'type': 'NO', 'address': 'X0'}],
                      'outputs': [{'type': 'APP_INSTR', 'opcode': op, 'operands': args}]}]}]}
    for validate, options in [(validate_ladder_candidate_structure, {}),
                              (validate_ladder_full, {'confirmed_spec': {'cpu_version': '2.20'}})]:
        if expected == 'failed':
            with pytest.raises(PLCJsonValidationError, match='operand_outside_numeric_range') as error:
                validate(ladder, plc_model='FX3U', **options)
            assert error.value.path.endswith('.operands[2]') and count in str(error.value)
        else:
            assert validate(ladder, plc_model='FX3U', **options) is ladder


def test_serial_qualified_form_keeps_hardware_check_separate_from_editor_binding():
    from plc.instruction_constraints import bind_operand_signature

    uint = {'kind': 'int', 'bits': 32, 'signed': False}
    guard = {'kind': 'serial_number_minimum', 'digits': 5, 'minimum': '01234',
             'required_context': [{'digits': 5, 'field': 'cpu_serial_first_five', 'type': 'UINT32',
                                   'meaning': 'first_five_CPU_serial_digits_as_decimal'}],
             'predicate': {'op': 'ge', 'type': {'kind': 'bool'}, 'args': [
                 {'op': 'state', 'type': uint, 'name': 'cpu_serial_first_five'},
                 {'op': 'constant', 'type': uint, 'value': 1234}]}}
    fact = {'id': 'example', 'dimension': 'parameters.typed_operands',
            'status': 'source_verified', 'verification': 'source_checked',
            'sources': [{'source_id': 'synthetic_serial'}],
            'scope': {'models': ['Q03UDV'], 'forms': ['TEST'], 'languages': ['ladder']},
            'conditions': [guard, {'context': 'project_mode', 'equals': 'native_ladder_instruction'}],
            'value': {'operand_count': 2, 'operands': [{'name': 'S'}, {'name': 'D'}]}}
    args = dict(target='TEST', plc_model='Q03UDV', language='ladder')
    context = {'project_mode': 'native_ladder_instruction'}
    requirements = {}
    assert bind_operand_signature([fact], **args, context=context) is None
    assert bind_operand_signature([fact], **args, context=context, structural_requirements=requirements) == ('S', 'D')
    assert requirements == {'cpu_serial_first_five_minimum': 1234}
    assert check_fact_constraints([fact], {}, **args, context=context)['status'] == 'unverified'
    for serial, status in [(1233, 'failed'), (1234, 'passed'), (True, 'unverified')]:
        current = dict(context, cpu_serial_first_five=serial)
        assert check_fact_constraints([fact], {}, **args, context=current)['status'] == status
        assert bool(bind_operand_signature([fact], **args, context=current)) == (status == 'passed')
    for change in [{'minimum': '01233'}, {'digits': 4}, {'kind': 'unrecognized'}]:
        changed = dict(fact, conditions=[dict(guard, **change)])
        assert bind_operand_signature([changed], **args, context=context, structural_requirements={}) is None
    assert bind_operand_signature([dict(fact, depends_on=['missing'])], **args,
                                  context=context, structural_requirements={}) is None
    assert bind_operand_signature([fact], **args, context={'project_mode': 'structured_ladder_block'},
                                  structural_requirements={}) is None


def report(value, *, operands=('M10', 'M100', 'K64', 'K1'), numbers=None,
           model='FX3U', verified=True, extra_signature=None):
    def fact(identity, dimension, body):
        return {'id': identity, 'dimension': dimension, 'value': body,
                'status': 'source_verified' if verified else 'unknown',
                'verification': 'source_checked' if verified else 'not_checked',
                'sources': [{'source_id': 'synthetic_relation_test'}],
                'scope': {'models': [model], 'forms': ['TEST'], 'languages': ['ladder']},
                'depends_on': [], 'conditions': []}
    signature = fact('signature', 'parameters.typed_operands', {
        'operand_count': 4, 'operands': [{'name': name} for name in ('S', 'D', 'N1', 'N2')]})
    rule = fact('relation', 'constraints.documented_restriction', value)
    rule['depends_on'] = ['signature']
    facts = [signature, rule]
    if extra_signature:
        extra = copy.deepcopy(signature)
        extra['id'] = 'conflicting-signature'
        extra['value']['operands'][0]['name'] = extra_signature
        facts.append(extra)
    return check_fact_constraints(facts, {'$OPERANDS': list(operands),
        **({'N1': 64, 'N2': 1} if numbers is None else numbers)},
        target='TEST', plc_model=model, language='ladder')


BOUNDS = {'ordered_bounds': [{'parameter': 'N2', 'minimum': 0, 'maximum_operand': 'N1'},
                             {'parameter': 'N1', 'maximum': 1024}]}
HEADS = {'rules': [{'kind': 'same_head', 'operands': ['S', 'D'],
                    'models': ['FX3U', 'FX3UC'], 'result': 'operation_error', 'code': 6710}]}
WORD_BIT = {'rules': [{'kind': 'word_bit_operand', 'operand': 'S',
                       'models': ['FX3U', 'FX3UC'], 'index_modification': False}]}


@pytest.mark.parametrize('numbers,status', [({'N1':64,'N2':1}, 'passed'),
    ({'N1':0,'N2':0}, 'passed'), ({'N1':1024,'N2':1024}, 'passed'),
    ({'N1':64,'N2':65}, 'failed'), ({'N1':-1,'N2':0}, 'failed'),
    ({'N1':1025,'N2':1}, 'failed'), ({'N1':64,'N2':-1}, 'failed'),
    ({'N1':64}, 'unverified'), ({'N1':64,'N2':True}, 'unverified')])
def test_ordered_numeric_relations(numbers, status):
    assert report(BOUNDS, numbers=numbers)['status'] == status


@pytest.mark.parametrize('source,destination,status', [('M10','M100','passed'),
    ('M010','M10','failed'), ('D10.0','D10.1','passed'),
    ('M10Z0','M100','unverified')])
def test_heads_use_bound_operand_roles_and_device_identity(source, destination, status):
    assert report(HEADS, operands=(source,destination,'K64','K1'))['status'] == status


@pytest.mark.parametrize('source,model,status', [('M10','FX3G','passed'),
    ('D0.0','FX3G','failed'), ('D0.F','FX3U','passed'),
    ('D0.0Z0','FX3U','failed'), ('D0.0V1','FX3UC','failed')])
def test_word_bit_qualification_does_not_restrict_ordinary_bits(source, model, status):
    assert report(WORD_BIT, operands=(source,'M100','K64','K1'), model=model)['status'] == status


def test_unrecognised_clauses_and_ambiguous_bindings_remain_unknown():
    unknown = copy.deepcopy(BOUNDS)
    unknown['ordered_bounds'][0]['undocumented_rule'] = True
    assert report(unknown)['status'] == 'unverified'
    assert report({'rules': [*HEADS['rules'], {'kind': 'unimplemented'}]})['status'] == 'unverified'
    assert report(HEADS, extra_signature='SOURCE')['status'] == 'unverified'


@pytest.mark.parametrize('op', ['SFTL', 'SFTR', 'SFTLP', 'SFTRP', 'WSFL', 'WSFR'])
def test_actual_native_shift_constraints_do_not_require_invented_cpu_version(op):
    word = op.startswith('WS')
    operands = ['D10','D100','K8','K1'] if word else ['M10','M100','K64','K1']
    result = check_instruction_constraints(op, {'$OPERANDS':operands, 'S':None, 'D':None,
        'N1':8 if word else 64, 'N2':1, '$2':8 if word else 64, '$3':1},
        plc_model='FX3U', language='ladder', context={'project_mode':'native_ladder_instruction'})
    assert result['status'] == 'passed', result['findings']


@pytest.mark.parametrize('model,minimum', [('FX3U','2.20'), ('FX3UC','1.00'), ('FX3GC','1.40')])
def test_raw_condition_has_no_runtime_first_release_fallback(model, minimum):
    context = {'$PLC_MODEL':model}
    with pytest.raises(UnknownInstructionSemantics):
        _condition({'context':'cpu_version','minimum':minimum}, {}, context)
    assert context == {'$PLC_MODEL':model}


@pytest.mark.parametrize('condition,context', [
    ({'context':'cpu_version','minimum':'1.10'}, {'$PLC_MODEL':'FX3G'}),
    ({'context':'cpu_version','minimum_exclusive':'2.20'}, {'$PLC_MODEL':'FX3U'}),
    ({'context':'cpu_version','minimum':'2.20','maximum_exclusive':'3.00'}, {'$PLC_MODEL':'FX3U'}),
    ({'context':'cpu_version','maximum_exclusive':'2.20'}, {'$PLC_MODEL':'FX3U'}),
    ({'context':'cpu_version','minimum':'2.20'}, {'$PLC_MODEL':'FX3U/FX3UC'}),
    ({'context':'software_version','minimum':'2.20'}, {'$PLC_MODEL':'FX3U'}),
])
def test_later_features_upper_bounds_unknown_models_and_software_stay_unknown(condition, context):
    with pytest.raises(UnknownInstructionSemantics):
        _condition(condition, {}, context)


def test_explicit_version_is_not_overridden_by_first_release():
    assert not _condition({'context':'cpu_version','minimum':'2.20'}, {},
                          {'$PLC_MODEL':'FX3U','cpu_version':'2.19'})


@pytest.mark.parametrize('op', ['WSFL', 'WSFR'])
@pytest.mark.parametrize('source,destination,status', [('D10','D10','failed'),
    ('K4M10','K2M100','failed'), ('K4M10','K4M100','passed')])
def test_word_shift_alias_and_group_width_are_not_waived(op, source, destination, status):
    result = check_instruction_constraints(op,
        {'$OPERANDS':[source,destination,'K8','K1'], 'N1':8, 'N2':1, '$2':8,'$3':1},
        plc_model='FX3U', language='ladder', context={'project_mode':'native_ladder_instruction'})
    assert result['status'] == status, result['findings']


@pytest.mark.parametrize(('op', 'pin', 'page'), [
    ('SHL', '_N', 178), ('SHL_E', '_N', 178), ('SHR', '_K', 180), ('SHR_E', '_N', 180),
])
def test_fx_any_bit_shift_count_uses_the_exact_plain_or_enabled_pin(op, pin, page):
    limit = dict(id='shift', dimension='constraints.shift_count',
                 status='source_verified', verification='source_checked',
                 scope={'forms': [op], 'languages': ['st', 'fbd'], 'models': ['FX1N']},
                 sources=[dict(manual_id='fxcpu_application_k', manual_number='JY997D34801',
                               revision='K', pdf_pages=[page])],
                 value=dict(data_type='ANY_BIT', selector='n'))

    def status(values):
        return check_fact_constraints([limit], values, target=op, plc_model='FX1N', language='st')['status']

    assert status({pin: 8}) == status({'n': 1}) == 'passed'
    assert status({pin: 1.5}) == status({pin: -1}) == status({pin: 1 << 32}) == 'failed'
    assert status({'_N' if pin == '_K' else '_K': 8}) == 'unverified'
    assert status({pin: 8, 'n': 6}) == status({pin: 'D0'}) == 'unverified'
    limit['sources'][0]['pdf_pages'] = [177]
    assert status({pin: 8}) == 'unverified'


def _project_ladder_query(groups, query, *, op='COPY', mode='native_ladder_instruction', **kwargs):
    from knowledge.fact_selection import project_packet
    packet = {'kind': 'instruction', 'target': op, 'value': {'target_model': 'FX5U', 'facts': list(groups)}}
    projected = project_packet(packet, plc_model='FX5U', language='ladder', project_mode=mode,
                               query=query, **kwargs)
    return {f['id']: f['selection_applicability'] for f in projected['value']['facts']}


def test_native_query_binds_known_operands_only_to_the_exact_owner():
    groups = [*_typed_device_groups(('T', 'ST')), *_typed_device_groups(('C',))]
    for query in ('COPY T0 K12', 'copy t0z0 d100', ' COPY  ST0\tH02 '):
        assert _project_ladder_query(groups, query) == {'T-pins': 'applicable', 'T-range': 'applicable'}
    for query in ('COPY', 'COPY C0', 'COPY C0 K3 K4', 'OUT C0 K12', 'copy MyCounter K0',
                  'COPY C0 K12 用法', 'COPY C0 K12\nCOPY T0 K12', 'COPY C0 K4\nMOV D0 D1'):
        assert _project_ladder_query(groups, query) == {row['id']: 'unverified' for row in groups}
    explicit = {'parameter_values': {'$OPERANDS': ['C2', 'K3']}}
    assert _project_ladder_query(groups, 'COPY T0 K10', instance_context=explicit) == {
        'C-pins': 'applicable', 'C-range': 'applicable'}
    assert _project_ladder_query(groups, 'COPY T0 K10', mode='structured_ladder_block') == {}


def test_two_and_three_operand_forms_keep_the_matching_effect_dependencies_only():
    groups = []
    for names in [('s', 'd'), ('s1', 's2', 'd')]:
        table, rule = _typed_device_groups(('C',), order=names)
        n = str(len(names))
        table['id'] = 'args' + n
        table['conditions'] = table['conditions'][1:]
        rule.update(id='effect' + n, dimension='effects.dataflow', depends_on=[table['id']],
                    conditions=[{'kind': 'operand_form', 'required_operands': list(names)}],
                    value={'inputs': list(names), 'outputs': ['d']})
        groups.extend((table, rule))
    for query, n in [('COPY D0 D1', '2'), ('COPY K1 D1 D2', '3')]:
        assert _project_ladder_query(groups, query, aspects=['effects']) == {
            'args' + n: 'applicable', 'effect' + n: 'applicable'}
    for query in ('COPY', 'COPY D0', 'COPY D0 D1 D2 D3'):
        both = _project_ladder_query(groups, query, aspects=['effects'])
        assert both['effect2'] == both['effect3'] == 'unverified'
    # Equal arity without a unique order cannot authorize a particular use.
    other = copy.deepcopy(groups[0])
    other['id'] = 'other'
    other['value']['operands'].reverse()
    ambiguous = _project_ladder_query([*groups, other], 'COPY D1 D2', aspects=['effects'])
    assert ambiguous['effect2'] == ambiguous['effect3'] == 'unverified'


@pytest.mark.parametrize('op', ['SET', 'RST', 'OUT'])
def test_fx5_sfc_step_forms_are_not_selected_for_an_ordinary_relay(op):
    coil, effect = _typed_device_groups(('ordinary_bit_excluding_F_T_ST_C_LC',), order=('d',))
    for g in (coil, effect):
        g['scope']['forms'] = [op]
    sfc = dict(coil, id='step', conditions=[{'context': 'program_context', 'equals': 'sfc'}])
    groups = [coil, sfc]
    assert _project_ladder_query(groups, op + ' M20', op=op) == {coil['id']: 'applicable'}
    for suffix in ('', ' S0', r' BL1\S10', ' StepTag'):
        both = _project_ladder_query(groups, op + suffix, op=op)
        assert both['step'] == both[coil['id']] == 'unverified'
