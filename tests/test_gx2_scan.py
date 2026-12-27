# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX Works2 ordinary scan examples from the CPU and instruction manuals."""
import pytest

from plc.runtime_semantics import control_runtime_facts, first_scan_fact, timer_runtime_fact
from simulator.bounded import ScanMachine


FX = ('FX0S FX0 FX0S/FX0 FX0N FX1 FX1S FX1N FX1NC FX1N/FX1NC FXU FX2C FXU/FX2C '
      'FX2N FX2NC FX2N/FX2NC FX3S FX3G FX3GC FX3G/FX3GC FX3U FX3UC FX3U/FX3UC').split()
BASIC = ['Q00J', 'Q00', 'Q01']
QL = BASIC + (
    'Q02 Q02H Q02/Q02H Q06H Q12H Q25H Q02PH Q06PH Q12PH Q25PH Q12PRH Q25PRH '
    'Q00UJ Q00U Q01U Q02U Q03UD Q03UDE Q04UDH Q04UDEH Q06UDH Q06UDEH Q10UDH Q10UDEH '
    'Q13UDH Q13UDEH Q20UDH Q20UDEH Q26UDH Q26UDEH Q50UDEH Q100UDEH '
    'Q03UDV Q04UDV Q04UDPV Q06UDV Q06UDPV Q13UDV Q13UDPV Q26UDV Q26UDPV '
    'L02 L02-P L02/L02-P L02S L02S-P L02S/L02S-P L06 L06-P L06/L06-P '
    'L26 L26-P L26/L26-P L26-BT L26-PBT L26-BT/L26-PBT').split()
SCAN = {'program_type': 'scan'}


def machine(model, *lines, initial=None, context=SCAN):
    items = [{'op': line.split()[0], 'args': line.split()[1:]} for line in lines]
    return ScanMachine({'rungs': [{'rung_id': 1, 'ordered_instructions': items}]},
                       plc_model=model, initial=initial or {}, execution_context=context)


@pytest.mark.parametrize('model', FX + QL)
def test_run_relays_and_scan_scope(model):
    fx = model in FX
    prefix = 'M800' if fx else 'SM40'
    first = first_scan_fact(model, SCAN)
    assert first['devices'] == [prefix + '2'] and first['available']
    assert first['source']['manual_number']
    assert not first_scan_fact(model)['available']
    assert not first_scan_fact(model, {'program_type': 'interrupt'})['available']
    assert not first_scan_fact(model, {**SCAN, 'program_context': 'safety'})['available']
    lines = [line for i in range(4) for line in (f'LD {prefix}{i}', f'OUT M{i}')]
    cpu = machine(model, *lines)
    assert cpu.facts['control']['max_stack_depth'] == (11 if fx else 16)
    for boot in (True, False):
        cpu.scan({}, first_scan=boot)
        assert not cpu.gaps
        assert [cpu.memory[f'M{i}'] for i in range(4)] == [True, False, boot, not boot]
    clocks = cpu.facts['clock_relays']
    if fx:
        assert clocks['M8011']['on_ms'] == 5 and clocks['M8014']['off_ms'] == 30000
    else:
        assert ('SM409' in clocks) == (model not in BASIC)
        assert clocks['SM410']['off_ms'] == 50 and clocks['SM413']['on_ms'] == 1000


@pytest.mark.parametrize('model,limits,last', [
    ('FX0S', [(31, 100)], 15), ('FX0N', [(31, 100), (63, 1)], 31),
    ('FX1', [(199, 100), (200, 10), (245, 10)], 135), ('FX1S', [(31, 100), (63, 1)], 31),
    *[(m, [(0, 100), (199, 100), (200, 10), (245, 10), (246, -1), (249, -1),
           (250, -100), (255, -100)], 199) for m in ['FXU', 'FX2C', 'FX1NC', 'FX1N', 'FX2N', 'FX2NC']],
    ('FX3S', [(31, 100), (63, 1), (127, 1), (128, -1), (131, -1), (132, -100), (137, -100)], 31),
    ('FX3G/FX3GC', [(245, 10), (246, -1), (255, -100), (256, 1), (319, 1)], 199),
    ('FX3U/FX3UC', [(245, 10), (246, -1), (255, -100), (256, 1), (511, 1)], 199),
])
def test_fx_timer_units_retention_and_ordinary_counter_end(model, limits, last):
    for number, unit in limits:
        fact = timer_runtime_fact(model, f'T{number}')
        assert fact['reset_on_disable'] == (unit > 0) and fact['unit_ms'] == abs(unit)
        assert fact['zero_preset'] == 'next_cycle'
    assert timer_runtime_fact(model, 'T0', 'OUTH') is None
    assert control_runtime_facts(model)['counter']['last'] == last


@pytest.mark.parametrize('model,end', [('FX0S', 55), ('FX0N', 62), ('FX1S', 62), ('FX3S', 62)])
def test_switched_interval_depends_on_actual_m8028(model, end):
    for number in (32, end):
        device = f'T{number}'
        assert timer_runtime_fact(model, device) is None
        for state, value in [(False, 1), (True, 10)]:
            cpu = machine(model, 'LD M0', f'OUT {device} K20')
            cpu.scan({'inputs': {'M0': True, 'M8028': state}, 'timer_elapsed_ms': {device: 100}})
            assert not cpu.gaps and cpu.memory[device] == value
    assert timer_runtime_fact('FX0', 'T32', execution_context={'devices': {'M8028': True}}) is None


@pytest.mark.parametrize('model', QL)
def test_ql_default_allocation_and_parameter_steps(model):
    basic = model in BASIC
    t, c = (512, 512) if basic else (2048, 1024)
    assert timer_runtime_fact(model, f'T{t - 1}')['unit_ms'] == 100
    assert timer_runtime_fact(model, f'T{t}') is None
    assert control_runtime_facts(model)['counter']['last'] == c - 1
    for unit, supported in [(0.001, False), (0.01, not basic), (0.1, True), (100, True), (100.01, False)]:
        params = {'simulation': {'timer_units_ms': {'OUTH': unit}}}
        assert (timer_runtime_fact(model, 'T0', 'OUTH', execution_context=params) is not None) == supported


@pytest.mark.parametrize('model', ['FX0N', 'FX1', 'FX2N', 'FX3U', 'Q00', 'Q02PH', 'Q03UDV', 'L02'])
def test_zero_preset_counter_and_timer(model):
    cpu = machine(model, 'LD M0', 'OUT C0 K0', 'LD M0', 'OUT T0 K0',
                  initial={'C0': 0, 'C0.contact': False})
    for on, c, t in [(False, 0, False), (True, 1, model in QL), (True, 1, True), (False, 1, False)]:
        cpu.scan({'inputs': {'M0': on}})
        assert not cpu.gaps
        assert (cpu.memory['C0'], cpu.memory['C0.contact'], cpu.memory['T0.contact']) == (c, bool(c), t)


@pytest.mark.parametrize('model,last', [('FX0', 15), ('FX1S', 31), ('FX1', 135), ('FX2C', 199),
                                        ('FX3U', 199), ('Q00', 511), ('L26', 1023)])
def test_counter_is_completed_only_at_count_time_and_holds_afterwards(model, last):
    addr = f'C{last}'
    cpu = machine(model, 'LD M0', f'OUT {addr} D1', initial={addr: 4, addr + '.contact': False})
    for on, limit, value, done in [(False, 2, 4, False), (True, 2, 2 if model in FX else 5, True),
                                   (False, 8, 2 if model in FX else 5, True), (True, 8, 2 if model in FX else 5, True)]:
        cpu.scan({'inputs': {'M0': on, 'D1': limit}})
        assert not cpu.gaps
        assert cpu.memory[addr] == value and cpu.memory[addr + '.contact'] is done
    invalid = machine(model, 'LD M0', f'OUT C{last + 1} K4', initial={'M0': False})
    invalid.scan({})
    assert invalid.gaps


@pytest.mark.parametrize('model,depth', [('FX1', 11), ('FX3GC', 11), ('Q01', 16), ('L06', 16)])
def test_stack_boundary(model, depth):
    for count in (depth, depth + 1):
        cpu = machine(model, 'LD M0', *(['MPS'] * count), *(['MPP'] * count), 'OUT M1', initial={'M0': True})
        cpu.scan({})
        assert bool(cpu.gaps) == (count > depth)


@pytest.mark.parametrize('model', ['FX0', 'FX0N', 'FX1', 'FX2C', 'FXU/FX2C'])
def test_early_fx_has_pls_but_no_edge_contact_instructions(model):
    cpu = machine(model, 'LDP M0', 'OUT M1', initial={'M0': False})
    cpu.scan({})
    assert any('LDP' in str(g) for g in cpu.gaps)
    cpu = machine(model, 'LD M0', 'PLS M1')
    for on in (False, True):
        cpu.scan({'inputs': {'M0': on}})
        assert not cpu.gaps and cpu.memory['M1'] is on


@pytest.mark.parametrize('model', ['FX3S', 'Q03UD', 'L06'])
def test_clock_does_not_freeze_when_timestamp_is_missing(model):
    bit = 'M8012' if model in FX else 'SM410'
    cpu = machine(model, 'LD ' + bit, 'OUT M1', context={**SCAN, 'clock_phases_ms': {bit: 0}})
    for frame, expected in [({'timestamp_ms': 50}, True), ({}, None), ({'timestamp_ms': 100}, False)]:
        cpu.scan(frame)
        assert cpu.memory['M1'] is expected


@pytest.mark.parametrize('model', FX + ['FX5S', 'FX5UJ', 'FX5U', 'FX5UC'])
@pytest.mark.parametrize('first,last,expected', [
    ('C0', 'C2', {'C0', 'C1', 'C2'}), ('C2', 'C0', {'C2'}),
    ('Y7', 'Y11', {'Y7', 'Y10', 'Y11'}), ('M3', 'M5', {'M3', 'M4', 'M5'}),
])
def test_zrst_covers_the_interior_with_the_right_radix(model, first, last, expected):
    from plc.ir import analyze_instruction_access
    assert set(analyze_instruction_access('ZRST', [first, last], plc_model=model)[1]) == expected
    init = {d: 5 if d.startswith('C') else True for d in
            {'C0', 'C1', 'C2', 'C3', 'Y6', 'Y7', 'Y10', 'Y11', 'Y12', 'M2', 'M3', 'M4', 'M5', 'M6'}}
    cpu = machine(model, 'LD M2', f'ZRST {first} {last}', initial=init)
    cpu.scan({})
    assert not cpu.gaps
    assert {w['device'] for w in cpu.writes} == expected
    for key, value in init.items():
        assert cpu.memory[key] == (0 if key in expected else value)
        if key.startswith('C') and key in expected:
            assert cpu.memory[key + '.contact'] is False


@pytest.mark.parametrize('model', ['FX1N', 'FX2N/FX2NC', 'FX3G', 'FX3UC', 'FX3U/FX3UC'])
def test_zrst_cannot_reset_mixed_counter_widths_or_only_visible_endpoints(model):
    cpu = machine(model, 'LD M0', 'ZRST C198 C201',
                  initial={'M0': True, 'C198': 1, 'C199': 1, 'C200': 1, 'C201': 1})
    cpu.scan({})
    assert cpu.gaps and not any(row['after'] == 0 for row in cpu.writes)


@pytest.mark.parametrize('model', ['FX1S', 'FX2N', 'FX3GC', 'FX3U'])
def test_zrst_releases_an_active_reset_and_clears_previous_coil(model):
    # JY997D34701-M pp.116,230 and JY997D16601-R pp.228,321.
    cpu = machine(model, 'LD M1', 'RST C1', 'LD M2', 'ZRST C0 C2', 'LD M0', 'OUT C1 K2',
                  initial={'C1': 0, 'C1.contact': False})
    for drive, clear, zone, value in [(False, False, False, 0), (True, False, False, 1),
                                      (False, True, False, 0), (True, True, False, 0), (True, True, True, 1)]:
        cpu.scan({'inputs': {'M0': drive, 'M1': clear, 'M2': zone}})
        assert not cpu.gaps and cpu.memory['C1'] == value


@pytest.mark.parametrize('model', ['Q00J', 'Q02H', 'Q12PH', 'Q12PRH', 'Q03UD', 'L02', 'Q03UDV', 'Q04UDPV'])
def test_tc_contact_and_coil_restrict_the_index_not_the_preset(model):
    for op in ('LD C0Z2', 'LD T0Z2', 'OUT T0Z2 K1', 'OUT C0Z2 K1'):
        cpu = machine(model, 'LD M0', op, initial={'M0': False, 'Z2': 1, 'C1.contact': False,
                                                   'T1.contact': False, 'C1': 0})
        cpu.scan({})
        assert bool(cpu.gaps) == (model not in {'Q03UDV', 'Q04UDPV'})
    cpu = machine(model, 'LD M0', 'OUT C0Z1 D0Z2', initial={'M0': False, 'Z1': 0, 'Z2': 1,
                                                             'D1': 1, 'C0': 0, 'C0.contact': False})
    cpu.scan({})
    cpu.scan({'inputs': {'M0': True}})
    assert not cpu.gaps and cpu.memory['C0.contact'] is True


@pytest.mark.parametrize('model', FX + QL + ['FX5S', 'FX5U', 'FX5UJ', 'FX5UC', 'R04CPU', 'R16PSFCPU',
                                             'L16HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
def test_only_the_selected_cpu_owns_the_fixed_scan_contacts(model):
    from plc.device_definitions import device_access_finding
    from plc.validation import _is_read_only_special_device, _validate_writable_device, PLCJsonValidationError
    reserved = (['M8000', 'M8001', 'M8002', 'M8003', 'M8011', 'M8012', 'M8013', 'M8014']
                if model in FX else [f'SM{n}' for n in (400, 401, 402, 403, 410, 411, 412, 413, 414)])
    if model not in FX + BASIC:
        reserved.extend(['SM409', 'SM415'])
    if model.startswith('FX5'):
        reserved.extend(['SM8001', 'SM8002', 'SM8003', 'SM8014'])
    for address in reserved:
        assert _is_read_only_special_device(address, model), (model, address)
        assert device_access_finding(address, model, write=True)['code'] == 'DEVICE_SYSTEM_WRITE'
        with pytest.raises(PLCJsonValidationError):
            _validate_writable_device(address, '$.output', model)
    if model in QL:
        assert not _is_read_only_special_device('M8000', model)
        assert not device_access_finding('M8002', model, write=True)
    if model in BASIC:
        assert not _is_read_only_special_device('SM409', model)
        assert not _is_read_only_special_device('SM415', model)


@pytest.mark.parametrize('model', ['FX3G', 'FX1N', 'L06', 'Q03UD', 'R04CPU', 'FX5U'])
def test_attempt_to_write_a_system_relay_never_replaces_the_cpu_value(model):
    device = 'M8002' if model in FX else 'SM402'
    cpu = machine(model, 'LD M0', 'RST ' + device, initial={'M0': True},
                  context={**SCAN, 'initial_execution_program': False})
    cpu.scan({}, first_scan=True)
    assert cpu.gaps and cpu.memory[device] is True


@pytest.mark.parametrize('model', QL)
def test_native_tc_index_validation_respects_contacts_versus_word_reads(model):
    from plc.scan_operands import tc_finding
    from plc.ordered_source import validate_ordered_rung, source_coverage_findings
    from plc.validation import _validate_element, PLCJsonValidationError

    exception = model.endswith(('UDV', 'UDPV'))
    for op, arg in [('LD', 'C0Z2'), ('ANI', 'ST1Z2'), ('LDP', 'T0Z2'), ('ORPI', 'TS1Z2'),
                    ('LD', 'CS1Z2'), ('OUTH', 'ST1Z2'), ('RST', 'C0Z2')]:
        args = [arg, 'K2'] if op == 'OUTH' else [arg]
        issue = tc_finding(op, args, model)
        if not exception:
            assert issue['code'] == 'PLC_TC_INDEX' and issue['operand_index'] == 0
        else:
            assert issue is None
    for op, args in [('OUT', ['C1Z1', 'D0Z2']), ('OUT', ['T0Z0', 'D0Z3']),
                     ('MOV', ['C0Z2', 'D0']), ('MOV', ['T0Z2', 'D0']), ('LD=', ['T0Z2', 'K1'])]:
        assert tc_finding(op, args, model) is None
    rung = {'rung_id': 1, 'ordered_instructions': [{'op': 'LD', 'args': ['T0Z2']},
                                                  {'op': 'OUT', 'args': ['C1Z0', 'D0Z3']}]}
    elem = {'type': 'NO', 'address': 'T0Z2'}
    if exception:
        validate_ordered_rung(rung, plc_model=model)
        _validate_element(elem, '$', {'NO'}, plc_model=model)
    else:
        with pytest.raises(ValueError, match='Z0 or Z1'):
            validate_ordered_rung(rung, plc_model=model)
        with pytest.raises(PLCJsonValidationError, match='Z0 or Z1'):
            _validate_element(elem, '$', {'NO'}, plc_model=model)
        # A read-only review must keep the stored source and report the issue.
        validate_ordered_rung(rung, plc_model=model, require_catalogued=False)
        findings = source_coverage_findings([{'rung_id': 1, 'id': 'n1', 'ladder': rung}], plc_model=model)
        assert [row['code'] for row in findings].count('PLC_TC_INDEX') == 1


@pytest.mark.parametrize('model,timer_max,counter_max', [
    ('FX1', 32767, 32767), ('FX3U', 32767, 32767), ('Q03UDV', 32767, 32767), ('L02', 32767, 32767),
    ('FX5S', 32767, 65535), ('FX5U', 32767, 65535), ('L16HCPU', 32767, 65535),
    ('R04CPU', 32767, 65535), ('MXR300-16', 65535, 65535), ('MXF100-8', 65535, 65535),
])
def test_native_ladder_literal_preset_rules_do_not_leak_into_other_instructions(model, timer_max, counter_max):
    from plc.instruction_constraints import check_instruction_constraints
    from plc.validation import _validate_element, PLCJsonValidationError
    from plc.scan_operands import tc_finding
    for typ, target, limit in [('TIMER', 'T0', timer_max), ('COUNTER', 'C0', counter_max)]:
        def validate(number):
            _validate_element({'type': typ, 'address': target, 'value': number},
                              '$', {typ}, plc_model=model, is_output=True)
        validate('K0')
        validate(f'K{limit}')
        for bad in ['K-1', f'K{limit+1}']:
            with pytest.raises(PLCJsonValidationError, match='preset'):
                validate(bad)
            issue = check_instruction_constraints('OUT', {'$OPERANDS': [target, bad]}, plc_model=model, language='ladder')
            assert issue['status'] == 'failed' and issue['findings'][0]['code'] == 'PLC_TC_PRESET_RANGE'
            assert tc_finding('MOV', [bad, target], model) is None
        with pytest.raises(PLCJsonValidationError, match='decimal'):
            validate('H10')
    assert tc_finding('OUT', ['Y0'], model) is None
    assert tc_finding('OUT', ['LC0', 'K65536'], model) is None
    assert tc_finding('OUT', ['LT0', 'K65536'], model) is None
    if model == 'FX3U':
        assert tc_finding('OUT', ['C200', 'K-1'], model) is None
        assert tc_finding('OUT', ['C199Z0', 'K32768'], model)['code'] == 'PLC_TC_PRESET_RANGE'


@pytest.mark.parametrize('model', FX)
def test_native_fx_basic_index_qualification_is_not_a_global_device_ban(model):
    from plc.scan_operands import tc_finding
    from plc.instruction_constraints import check_instruction_constraints
    from plc.validation import PLCJsonValidationError, _validate_element

    can_index = model.startswith('FX3U')
    for op, operands in (('LD', ['X0Z0']), ('OUT', ['M10V0']), ('PLS', ['Y0Z1']), ('RST', ['T0Z2']),
                         ('OUT', ['T0', 'D1Z0']), ('OUT', ['C0V1', 'D0Z2']), ('RST', ['C199Z5'])):
        issue = tc_finding(op, operands, model)
        if can_index:
            assert issue is None
        else:
            assert issue['code'] == 'PLC_FX_BASIC_INDEX'
    assert tc_finding('MOV', ['D1Z1', 'D2'], model) is None
    if not can_index:
        return
    for op, operands in (('LD', ['S0V1']), ('LD', ['M8000Z0']), ('OUT', ['C200', 'D1Z1']),
                         ('AND', ['C200Z0']), ('RST', ['D0V1']), ('LDP', ['X0Z0']), ('ORF', ['T0Z0'])):
        issue = tc_finding(op, operands, model)
        assert issue['code'] == 'PLC_FX_BASIC_INDEX'
        assert issue['operand_index'] == int(op == 'OUT')
        result = check_instruction_constraints(op, {'$OPERANDS': operands}, plc_model=model, language='ladder')
        assert 'PLC_FX_BASIC_INDEX' in [f['code'] for f in result['findings']]
    for typ in ('P', 'RISING', 'F', 'FALLING'):
        with pytest.raises(PLCJsonValidationError, match='index modification'):
            _validate_element({'type': typ, 'address': 'X0Z0'}, '$', {typ}, plc_model=model)
    _validate_element({'type': 'NO', 'address': 'X0Z0'}, '$', {'NO'}, plc_model=model)


@pytest.mark.parametrize('model', ['FX3G', 'FX3GC', 'FX3U', 'FX3UC'])
def test_fx_extension_register_as_ordinary_ladder_preset(model):
    cpu = machine(model, 'LD M0', 'OUT T0 R0', 'LD M1', 'OUT C0 R1',
                  initial={'M0': True, 'M1': False, 'R0': 1, 'R1': 2,
                           'T0': 0, 'T0.contact': False, 'C0': 0, 'C0.contact': False})
    cpu.scan({'timestamp_ms': 0})
    cpu.scan({'timestamp_ms': 100, 'inputs': {'M1': True}})
    assert not cpu.gaps
    assert cpu.memory['T0.contact'] is True
    assert (cpu.memory['C0'], cpu.memory['C0.contact']) == (1, False)


@pytest.mark.parametrize('model', ['FX1', 'FXU', 'FX2N', 'FX1N', 'FX3G', 'FX3U'])
def test_signed_32_bit_fx_preset_limits(model):
    from plc.scan_operands import tc_finding
    from plc.validation import parse_device_address
    counter = 'C235' if model == 'FX1' else 'C200'
    assert parse_device_address(counter, model) is not None
    if model == 'FX1':
        assert parse_device_address('C200', model) is None
    for preset in ('K-2147483648', 'K2147483647', 'K0', 'D10'):
        assert tc_finding('OUT', [counter, preset], model) is None
    for preset in ('K-2147483649', 'K2147483648'):
        issue = tc_finding('OUT', [counter, preset], model)
        assert issue['code'] == 'PLC_TC_PRESET_RANGE' and issue['operand_index'] == 1


@pytest.mark.parametrize('model', ['FX0', 'FX0S', 'FX0N', 'FX1', 'FXU', 'FX2C', 'FX1S', 'FX1N',
                                   'FX1NC', 'FX2N', 'FX2NC', 'FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'])
def test_fx_long_preset_keeps_coil_single_and_reads_two_words(model):
    from plc.ir import analyze_instruction_access
    from plc.scan_operands import tc_finding
    from plc.validation import parse_device_address

    target = 'C200' if parse_device_address('C200', model) else 'C235'
    assert parse_device_address(target, model)
    for coil, expected in ((target, {'D10', 'D11'}), ('C0', {'D10'})):
        reads, writes = analyze_instruction_access('OUT', [coil, 'D10'], plc_model=model)
        assert set(reads) == expected and set(writes) == {coil}
    assert not tc_finding('OUT', [target, 'K-2147483648'], model)
    assert tc_finding('OUT', [target, 'K2147483648'], model)['source']['pdf_pages']
