# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Program language, CPU and revision limits on native LD instructions."""
import pytest

from application.compact_bindings import CompactBindings, CompactBindingError
from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import generation_app_instr_mnemonics
from plc.native_scope import native_exclusion, native_limit
from plc.ordered_source import source_coverage_findings, validate_ordered_rung
from plc.validation import _validate_element, PLCJsonValidationError


def check(cpu, op, **context):
    return check_instruction_constraints(op, {}, plc_model=cpu, language='ladder',
                                         root_dimensions=['constraints.cpu_availability'], context=context)


@pytest.mark.parametrize('cpu,opcode,page', [
    ('FX1', 'DPLSY', 5), ('FX0N', 'BMOVP', 249), ('FX1N', 'NEG', 76),
    ('FX2N', 'DDRVA', 81), ('FX2NC', 'DDRVI', 81), ('FX3G', 'EADD', 507),
    ('FX3U', 'ABS', 555), ('FX3UC', 'MODBUS', 699),
    ('Q00J', 'SFTL', 410), ('Q02H', 'MEAN', 454), ('Q12PRH', 'STMR', 344),
    ('Q00J', 'RSET', 681), ('Q00UJ', 'RSETP', 681), ('Q00J', 'SP.TO', 857),
    ('Q00UJ', 'SP.TO', 855), ('Q00UJ', 'S.TO', 857),
    ('Q01', 'S.RTREAD', 834), ('Q01', 'SP.DATE-', 723),
    ('Q03UDE', 'CMP', 209), ('Q04UDH', 'WSFR', 412), ('Q00U', 'PID', 737),
    ('L02', 'DATE2SEC', 699), ('L26-BT', 'QDRSET', 683),
    ('FX5S', 'FROM', 936), ('FX5S', 'DTODP', 946), ('FX5UJ', 'WBFM', 953),
])
def test_unavailable_native_forms_are_not_offered_even_with_a_catalogue_entry(cpu, opcode, page):
    issue = native_exclusion(opcode, cpu)
    assert issue and page in issue['source']['pdf_pages']
    assert opcode not in generation_app_instr_mnemonics(cpu)
    assert not CompactBindings(cpu).instruction_forms([opcode])
    assert check(cpu, opcode)['status'] == 'failed'
    scoped = check_instruction_constraints(opcode, {}, plc_model=cpu, language='st')
    assert not any(row.get('code') == issue['code'] for row in scoped['findings'])


@pytest.mark.parametrize('cpu,opcode', [
    ('FX0N', 'BMOV'), ('FX0', 'PWM'), ('FX1', 'DANDP'), ('FX1N', 'DDRVA'), ('FX3G', 'DEADD'),
    ('FX3U', 'DEADDP'), ('FX3UC', 'DABS'), ('FX3U', 'SORT2'), ('FX3U/FX3UC', 'DSORT2'),
    ('FX5UJ', 'FROM'), ('FX5U', 'WBFM'), ('Q03UDV', 'WSFR'), ('L02', 'CMP'),
    ('Q03UD', 'MEAN'), ('Q12H', 'STMR'), ('Q03UDV', 'DATE2SEC'),
    ('L02', 'RSETP'), ('Q00', 'RSET'), ('Q01U', 'RSETP'), ('Q00J', 'FROM'),
    ('Q00U', 'S.TO'), ('Q00UJ', 'TO'), ('Q00UJ', 'DFRO'),
    ('Q02H', 'S.RTREAD'), ('Q00U', 'SCL'), ('Q03UDV', 'DMEAN'),
])
def test_hardware_exclusion_does_not_extend_to_adjacent_model_or_form(cpu, opcode):
    assert native_exclusion(opcode, cpu) is None


@pytest.mark.parametrize('cpu,op,minimum', [
    ('Q03UDV', 'CMP', 16043), ('L02/L02-P', 'CMP', 16042),
    ('Q04UDPV', 'WSFR', 16112), ('L26', 'PID', 16112), ('Q03UD', 'MEAN', 10102),
    ('Q06UDEH', 'TYPERD', 11043), ('Q03UDV', 'DATE2SEC', 19042),
    ('Q00', 'E+P', 4122), ('Q00J', 'SIN', 4122), ('Q01', 'ORE>=', 4122),
    ('Q01', 'SRNDP', 4122), ('Q00', 'SP.TO', 4122), ('Q00J', 'EMOV', 4122),
    ('L02', 'S.RTREAD', 13012), ('L26', 'SP.RTWRITE', 13012),
    ('Q02H', 'S.DATE+', 7032), ('Q25PRH', 'SP.DATERD', 7032),
    ('Q12PH', 'SP.DATE-', 7032), ('Q06UDEH', 'S.REFDVWRB', 14072),
    ('Q06UDPV', 'SP.REFDVRDW', 16043),
])
def test_serial_limits_apply_to_native_ladder_only(cpu, op, minimum):
    assert native_limit(op, cpu).serial == minimum
    pending = check(cpu, op)
    assert any(x.get('minimum') == minimum and x['status'] == 'unverified' for x in pending['checks'])
    below = check(cpu, op, cpu_serial_first_five=minimum - 1)
    assert below['status'] == 'failed'
    assert below['findings'][0]['minimum'] == minimum
    assert check(cpu, op, cpu_serial_first_five=minimum)['status'] != 'failed'


def test_cpu_condition_survives_an_unconditional_arity_in_the_compact_registry():
    for serial, status in ((None, 'unverified'), (16042, 'failed'), (16043, 'passed')):
        bindings = CompactBindings('Q03UDV', {'hardware_profile': {'cpu_serial_first_five': serial}})
        form, = bindings.instruction_forms(['CMP'])
        assert bindings.positional_binding('CMP', 3) == (True, form['applicability'])
        assert form['applicability']['status'] == status
        assert bindings.accepts_positional('CMP', 3) == (status != 'failed')
        if status == 'failed':
            with pytest.raises(CompactBindingError) as exc:
                bindings.call({'form_ref': form['form_ref'], 'parameters': []}, '$')
            assert exc.value.binding_diagnostic['reason'] == 'cpu_serial_below_minimum'


@pytest.mark.parametrize('cpu', ['FXU', 'FX2C', 'FX1S', 'FX1N', 'FX1NC', 'FX2N', 'FX2NC'])
def test_speed_detection_width_is_a_separate_capability(cpu):
    assert native_limit('SPD', cpu) is None
    assert native_limit('DSPD', cpu).unavailable
    assert check(cpu, 'DSPD')['status'] == 'failed'


def test_speed_detection_does_not_borrow_the_header_minimum():
    assert native_limit('SPD', 'FX3UC') is None
    assert native_limit('DSPD', 'FX3UC').version == '2.20'
    assert 376 in native_limit('DSPD', 'FX3UC').pages
    assert native_limit('DSPD', 'FX3U') is None
    assert check('FX3UC', 'DSPD', cpu_version='2.19')['status'] == 'failed'
    assert check('FX3UC', 'DSPD', cpu_version='2.20')['status'] != 'failed'


def test_fx_version_is_distinct_from_serial_and_checked_only_when_requested():
    op, cpu = 'SORT2', 'FX3UC'
    assert native_limit(op, cpu).version == '2.20'
    assert native_limit(op, 'FX3U') is None
    assert not CompactBindings(cpu).positional_binding(op, 5)[1]
    assert check(cpu, op, cpu_version='2.19')['status'] == 'failed'
    assert check(cpu, op, cpu_version='2.20')['status'] != 'failed'
    # VRRD has an admitted signature even in the older owner store.
    op, cpu = 'VRRD', 'FX3U'
    for version, status in ((None, 'unverified'), ('2.69', 'failed'), ('2.70', 'passed')):
        bindings = CompactBindings(cpu, {'cpu_version': version, 'check_cpu_version': True})
        form, = bindings.instruction_forms([op])
        assert form['applicability'] == bindings.positional_binding(op, 2)[1]
        assert form['applicability']['status'] == status
        if status == 'failed':
            with pytest.raises(CompactBindingError) as exc:
                bindings.call({'form_ref': form['form_ref'], 'parameters': []}, '$')
            assert exc.value.binding_diagnostic['reason'] == 'cpu_version_below_minimum'


@pytest.mark.parametrize('cpu,op,args,code,severity', [
    ('FX2NC', 'VRRDP', ['K0', 'D1'], 'SOURCE_INSTRUCTION_INEFFECTIVE', 'warning'),
    ('FX1NC', 'VRSC', ['K0', 'D1'], 'SOURCE_INSTRUCTION_INEFFECTIVE', 'warning'),
    ('FX3GC', 'VRRD', ['K0', 'D0'], 'SOURCE_INSTRUCTION_INEFFECTIVE', 'warning'),
    ('Q03UD', 'CMP', ['D0', 'D1', 'M0'], 'SOURCE_INSTRUCTION_UNAVAILABLE', 'error'),
    ('Q00UJ', 'FROM', ['H3E1', 'K0', 'D20', 'K1'], 'SOURCE_INSTRUCTION_UNAVAILABLE', 'error'),
])
def test_stored_source_remains_readable_and_separates_no_effect_from_unavailable(cpu, op, args, code, severity):
    rung = {'rung_id': 1, 'ordered_instructions': [{'op': 'LD', 'args': ['X0']}, {'op': op, 'args': args}]}
    with pytest.raises(ValueError, match='not supported|has no effect|cannot use CPU shared memory'):
        validate_ordered_rung(rung, plc_model=cpu)
    validate_ordered_rung(rung, plc_model=cpu, require_catalogued=False)
    reports = source_coverage_findings([{'rung_id': 1, 'id': 'n1', 'ladder': rung}], plc_model=cpu)
    assert any(issue['code'] == code and issue['severity'] == severity for issue in reports)


def test_typed_edge_contact_does_not_bypass_legacy_restriction():
    elem = {'type': 'P', 'address': 'M3'}
    with pytest.raises(PLCJsonValidationError, match='not supported'):
        _validate_element(elem, '$', {'P'}, plc_model='FX0N')
    _validate_element(elem, '$', {'P'}, plc_model='FX3G')


@pytest.mark.parametrize('cpu,op,minimum,page', [
    ('FX0N', 'RS', '1.20', 239), ('FX0N', 'HEX', '1.20', 251),
    ('FXU', 'DFMOVP', '3.07', 150), ('FXU', 'DMEAN', '3.07', 179),
    ('FXU', 'DABSD', '3.07', 212), ('FXU', 'FLTP', '3.07', 183),
])
def test_early_version_bound_is_form_specific(cpu, op, minimum, page):
    from plc.native_scope import native_requirement

    limit = native_limit(op, cpu)
    assert limit.version == minimum and page in limit.pages
    assert native_requirement(op, cpu, {'cpu_version': '1.10'})['status'] == 'failed'
    assert native_requirement(op, cpu, {'cpu_version': minimum}) is None
    assert check(cpu, op, cpu_version='1.10')['status'] == 'failed'
    if op.startswith('D'):
        assert native_limit(op[1:], cpu) is None
        assert native_limit(op, 'FX2C') is None


@pytest.mark.parametrize('cpu', ['FXU', 'FX2C'])
def test_regional_pid_version_disagreement_and_retirement_bound(cpu):
    from plc.native_scope import native_requirement

    assert native_requirement('PID', cpu, {'cpu_version': '3.10'})['status'] == 'failed'
    for ver in ('3.11', '3.29'):
        issue = native_requirement('PID', cpu, {'cpu_version': ver})
        assert issue['status'] == 'unverified' and issue['reason'] == 'source_version_disagreement'
        assert issue['source']['alternative']['pdf_pages'] == [21, 228]
    assert native_requirement('PID', cpu, {'cpu_version': '3.30'}) is None
    for op in ('ANRD', 'ANWRP', 'MNET', 'BLK', 'MCDE'):
        assert native_requirement(op, cpu, {'cpu_version': '3.29'}) is None
        retired = check(cpu, op, cpu_version='3.30')
        assert retired['status'] == 'failed'
        assert retired['findings'][0]['reason'] == 'cpu_version_retired'
        assert retired['findings'][0]['maximum_exclusive'] == '3.30'
        review = check(cpu, op, check_cpu_version=True)
        assert any(x.get('code') == 'CPU_VERSION_RETIRED' and x['status'] == 'unverified'
                   for x in review['checks'])


@pytest.mark.parametrize('cpu,op,page', [
    ('FX0N', 'BMOV', 148), ('FXU', 'DFMOVP', 147), ('FX2C', 'BMOVP', 146),
    ('FX1S', 'BMOVP', 143), ('FX2NC', 'DFMOV', 144), ('FX3GC', 'BMOV', 258),
    ('FX3U', 'DFMOV', 262), ('FX3UC', 'FMOVP', 262),
])
def test_transfer_count_witness_is_scoped_to_the_exact_instruction(cpu, op, page):
    for number in (1, 511, 513, -1):
        args = ['D0', 'D50', f'K{number}']
        values = {'$OPERANDS': args, '$2': number}
        report = check_instruction_constraints(op, values, plc_model=cpu, language='ladder',
            context={'project_mode': 'native_ladder_instruction', 'cpu_version': '3.30'},
            root_dimensions=['parameters.3.range'])
        row, = [r for r in report['checks'] if r['dimension'] == 'parameters.3.range']
        assert any(page in s['pdf_pages'] for s in row['sources'])
        expected = 'passed' if number in (1, 511) else 'unverified' if number < 0 and page != 262 else 'failed'
        assert row['status'] == expected
        st = check_instruction_constraints(op, values, plc_model=cpu, language='st')
        assert not any(r['fact_id'].startswith('native_transfer:') for r in st['checks'])


@pytest.mark.parametrize('op', ['SFTL', 'SFTLP', 'SFTR', 'SFTRP', 'WSFL', 'WSFLP', 'WSFR', 'WSFRP'])
def test_n2_limits_and_same_head_behavior_follow_the_cpu_and_shift_unit(op):
    word = op.startswith('WS')
    device = 'D' if word else 'M'
    maximum = 512 if word else 1024

    def shift(cpu, first, second, same_head=False):
        values = {'$OPERANDS': [device + '10', device + ('10' if same_head else '100'), f'K{first}', f'K{second}'],
                  'N1': first, 'N2': second, '$2': first, '$3': second}
        return check_instruction_constraints(op, values, plc_model=cpu, language='ladder',
            context={'project_mode': 'native_ladder_instruction'})['status']

    for cpu in ('FX3G', 'FX3UC'):
        assert shift(cpu, maximum, maximum) == 'passed'
        assert shift(cpu, maximum + 1, 1) == 'failed'
        assert shift(cpu, 8, 9) == 'failed'
        assert shift(cpu, 8, -1) == 'failed'
        assert shift(cpu, 8, 1, same_head=True) == ('failed' if word or cpu == 'FX3UC' else 'passed')


@pytest.mark.parametrize('cpu,op', [('FX2N', 'DDRVA'), ('Q03UD', 'CMP'), ('FX5S', 'FROM')])
def test_cpu_exclusions_reach_direct_lane_and_nested_definition(cpu, op):
    from plc.instruction_resolution import resolve_instruction_lanes
    from plc.target_capabilities import resolve_target_applicability
    direct = resolve_target_applicability(op, cpu)
    lanes = resolve_instruction_lanes(op, plc_model=cpu)
    readings = [direct, lanes['target_applicability']]
    if lanes.get('instruction_definition'):
        readings.append(lanes['instruction_definition']['applicability'])
    for item in readings:
        assert not item['available']
        assert item['native_ladder']['code'] == 'PLC_NATIVE_CPU_UNAVAILABLE'


def test_supported_model_keeps_the_serial_requirement_and_ordinary_add():
    from plc.target_capabilities import resolve_target_applicability
    assert resolve_target_applicability('ADD', 'FX2N')['available']
    cmp = resolve_target_applicability('CMP', 'Q03UDV')['native_ladder']
    assert cmp['status'] == 'unverified' and cmp['minimum'] == 16043


def test_exact_review_overrides_a_shared_family_only_with_an_exact_source():
    from copy import deepcopy
    from plc.instruction_knowledge import _bind_owner_cpu_source

    common = dict(id='family:BMOV:availability', dimension='constraints.cpu_availability',
                  status='source_verified', verification='source_checked',
                  conditions=[{'context': 'project_mode', 'equals': 'native_ladder_instruction'}],
                  scope={'models': ['FX0N'], 'forms': ['BMOV'], 'languages': ['ladder']})
    family = dict(common, value={'available': False, 'model_states': {'FX0N': 'unsupported'}})
    key = 'JY992D59101'
    source = dict(manual_id='jy992d59101c', revision='C', manual_number=key, pdf_pages=[5, 148],
                  opcode='BMOV', target_model='FX0N', source_ref='jy992d59101c:C:pages=5,148')
    checked = dict(common, sources=[source], value={'basis': 'native_instruction_format_table',
                   'available': True, 'model_states': {'FX0N': 'supported'}})

    def bind(owner):
        return _bind_owner_cpu_source(deepcopy(family), [owner], opcode='BMOV', cpu='FX0N')

    assert bind(checked) == checked
    assert bind(dict(checked, verification='not_performed')) == family
    assert bind(dict(checked, sources=[dict(source, opcode='BMOVP')])) == family
    assert bind(dict(checked, sources=[dict(source, target_model='FX0')])) == family
    assert bind(dict(checked, conditions=[])) == family
    assert bind(dict(checked, scope=dict(checked['scope'], languages=['st']))) == family


@pytest.mark.parametrize('cpu,op,head', [
    ('Q00J', 'FROM', 'H3E0'), ('Q00UJ', 'DFROP', 'K993'), ('Q00UJ', 'TO', 'H03e2'),
    ('Q00', 'FROMP', 'K995'), ('Q01', 'DTO', 'H3E1'), ('Q02H', 'TOP', 'K+992'),
    ('Q12PH', 'DTOP', 'H3E0'), ('Q12PRH', 'DFRO', 'H3E3'), ('L02/L02-P', 'FROM', 'H3E1'),
    ('Q12PH', 'DFRO', 'H3E1'), ('Q02H', 'DFROP', 'H3E0'), ('Q02', 'DFRO', 'K993'),
])
def test_unavailable_cpu_shared_memory_is_not_a_module_buffer_exclusion(cpu, op, head):
    for address in (head, 'H0', 'D1', 'H3E0Z1', 'K2M992'):
        args = [address, 'K0', 'D20', 'K1']
        issue = native_exclusion(op, cpu, operands=args)
        assert bool(issue) == (address == head)
        if issue:
            assert issue['operand_index'] == 0 and issue['code'] == 'PLC_CPU_SHARED_MEMORY_TARGET'
            assert head in issue['message']
        report = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder',
                                               root_dimensions=['constraints.cpu_availability'])
        assert any(f.get('code') == 'PLC_CPU_SHARED_MEMORY_TARGET'
                   for f in report['findings']) == (address == head)


def test_ordered_operand_failure_preserves_error_class_path_and_observed_opcode():
    rung = {'rung_id': 1, 'ordered_instructions': [
        {'op': 'LD', 'args': ['M0']}, {'op': 'OUT', 'args': ['M8000Z0']}]}
    with pytest.raises(PLCJsonValidationError) as exc:
        validate_ordered_rung(rung, plc_model='FX3U')
    assert exc.value.path == 'ordered_instructions[1].args[0]'
    assert exc.value.observed_opcode == 'OUT'


def test_transfer_limits_apply_to_the_selected_address_only():
    assert native_limit('TO', 'Q00', operands=['K992']).serial == 4122
    assert native_limit('FROM', 'Q00', operands=['H3E2']).serial == 4122
    assert native_limit('FROM', 'Q03UDV', operands=['H3E3']) is None
    assert native_limit('FROM', 'FX3U', operands=['H3E0']) is None
    assert native_limit('TO', 'Q00', operands=['H0002']) is None
    for op, args in [('FROM', ['H3E1']), ('S.TO', ['H3E0'])]:
        def details(cpu, **ctx):
            return [q for q in check_instruction_constraints(
                op, {'$OPERANDS': args}, plc_model=cpu, language='ladder', context=ctx,
                root_dimensions=['constraints.cpu_availability'])['findings']
                if q.get('code') == 'CPU_FUNCTION_VERSION_MINIMUM']
        assert details('Q06H', cpu_serial_first_five=99999)[0]['status'] == 'unverified'
        assert details('Q02H', cpu_function_version_rank=1)[0]['status'] == 'failed'
        assert details('Q02H', cpu_function_version_rank=2) == []
        assert details('Q12PH') == []
    assert native_limit('FROM', 'Q02', operands=['H20']) is None
