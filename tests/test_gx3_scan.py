# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Expected outcomes independent of the runtime form and model tables."""
import pytest

from plc.runtime_semantics import control_runtime_facts, first_scan_fact, timer_runtime_fact
from plc.specification.behavior import normalize_execution_context
from plc.validation import parse_device_address
from simulator.bounded import ScanMachine, check_bounded_traces


FX = ('FX5S', 'FX5UJ', 'FX5U', 'FX5UC')
R = ('R00CPU', 'R01CPU', 'R02CPU', 'R04CPU', 'R08CPU', 'R16CPU', 'R32CPU', 'R120CPU',
     'R04ENCPU', 'R08ENCPU', 'R16ENCPU', 'R32ENCPU', 'R120ENCPU',
     'R08PCPU', 'R16PCPU', 'R32PCPU', 'R120PCPU',
     'R08PSFCPU', 'R16PSFCPU', 'R32PSFCPU', 'R120PSFCPU',
     'R08SFCPU', 'R16SFCPU', 'R32SFCPU', 'R120SFCPU')
LH = ('L04HCPU', 'L08HCPU', 'L16HCPU', 'L32HCPU')
MX = ('MXR300-16', 'MXR300-32', 'MXR300-64', 'MXR500-128', 'MXR500-256',
      'MXF100-8', 'MXF100-16', 'MXF100-8-EC', 'MXF100-16-EC', 'MXF100S-0', 'MXF100S-8', 'MXF100S-16')
SCAN = {'program_type': 'scan', 'initial_execution_program': False}


def ladder(*lines):
    instructions = [{'op': line.split()[0], 'args': line.split()[1:]} for line in lines]
    return {'rungs': [{'rung_id': 1, 'ordered_instructions': instructions}]}


def machine(model, initial, *lines, context=SCAN, **kwargs):
    return ScanMachine(ladder(*lines), plc_model=model, initial=initial, execution_context=context, **kwargs)


@pytest.mark.parametrize('models,last_d,last_m,last_t,last_lt,last_lc', [
    (tuple(m for m in R if not m.endswith(('PCPU', 'PSFCPU'))),
     10117631, 161882111, 8993439, 2529407, 4761215),
    (tuple(m for m in R if m.endswith('PCPU')), 5923327, 94773247, 5265151, 1480831, 2787391),
    (tuple(m for m in R if m.endswith('PSFCPU')), 5917183, 94674943, 5259711, 1479295, 2784543),
    (LH, 879103, 14065663, 781407, 219775, 413695),
    (MX[:5], 10484223, 167747583, 9319295, 2621055, 4933727),
    (MX[5:], 4192767, 67084287, 3726879, 1048191, 1973055),
])
def test_standard_device_numbers_separate_parameter_bounds_from_allocations(
        models, last_d, last_m, last_t, last_lt, last_lc):
    from plc.device_profiles import device_address_rules, native_word_value_bits
    from plc.validation import is_bit_device

    for cpu in models:
        rules = device_address_rules(cpu)
        defaults = rules['default_allocations']
        assert defaults['D'] == (12288 if cpu in R[:3] else 65536 if cpu in MX else 18432)
        assert defaults['LC'] == (0 if cpu in R[:3] else 512)
        for family, maximum in (('D', last_d), ('SW', last_d), ('W', last_d), ('M', last_m),
                                ('B', last_m), ('SB', last_m), ('T', last_t), ('ST', last_t),
                                ('LT', last_lt), ('LST', last_lt), ('LC', last_lc), ('C', last_t),
                                ('L', 32767), ('V', 32767), ('F', 32767)):
            spec = rules['families'][family]
            assert defaults[family] <= maximum and spec['maximum_number'] == maximum, (cpu, family)
            fmt = 'X' if family in ('B', 'SB', 'W', 'SW') else 'd'
            assert parse_device_address(family + format(maximum, fmt), cpu) == (family, maximum)
            assert parse_device_address(family + format(maximum + 1, fmt), cpu) is None
            assert spec['allocation']['current_project_points_required']
        assert is_bit_device('D0.A', cpu) and is_bit_device('SWF.F', cpu)
        assert not is_bit_device('D0.10', cpu)
        for family in ('LT', 'LST', 'LC'):
            assert is_bit_device(family + '0', cpu)
            assert native_word_value_bits(family, 0, cpu) == 32
        if cpu not in MX:
            assert parse_device_address('SD4095.F', cpu) == ('SD', 4095)
            assert parse_device_address('SD4096', cpu) is None


@pytest.mark.parametrize('model', FX + R + LH + MX)
def test_reviewed_system_clock_contacts_are_read_only(model):
    from plc.validation import _is_read_only_special_device, device_address_status

    for n in (400, 401, 402, 403, 409, 410, 411, 412, 413, 414, 415, 420, 421, 422, 423, 424):
        assert parse_device_address(f'SM{n}', model) == ('SM', n)
        assert _is_read_only_special_device(f'SM{n}', model)
    if model in FX:
        assert _is_read_only_special_device('SM8013', model)
        assert device_address_status('SM5000', model) == 'valid'  # JY997D55401-AH p.847
        assert _is_read_only_special_device('SM5000', model)
    if model in FX + MX:
        assert device_address_status('SM20000', model) == 'unverified'
        assert device_address_status('SM50A0', model) == 'invalid'
        assert device_address_status('SM5000.A', model) == 'invalid'


@pytest.mark.parametrize('model,last', [('R01CPU', 12287), ('R04CPU', 18431),
                                        ('L04HCPU', 18431), ('MXR300-16', 65535)])
def test_standard_transfer_needs_all_allocated_words(model, last):
    ok = machine(model, {}, 'LD SM400', f'DMOV K1 D{last - 1}')
    ok.scan({})
    assert not ok.gaps and ok.memory[f'D{last}'] == 0
    for line in (f'DMOV K1 D{last}', f'MOV K1 D{last + 1}', f'RST D{last + 1}', f'OUT T0 D{last + 1}'):
        cpu = machine(model, {}, 'LD SM400', line)
        result = cpu.scan({})
        assert cpu.gaps and cpu.gaps[0]['reason'].startswith('device_allocation_'), line
        # Unresolved effects invalidate old observations. They never assign a known value.
        assert all(write['after'] is None for write in result['writes'])


@pytest.mark.parametrize('model', FX + R + LH + MX)
def test_standard_scan_binds_live_index_in_both_modes_and_preserves_high_word(model):
    program = ladder('LD SM400', 'MOV K7 Z0', 'MOV D10 D1000Z0', 'DMOV D1000Z0 D20',
                     'LD SM402', 'SET M11', 'LD M11', 'OUT Y0')
    initial = {'D1000': 91, 'D1007': 9, 'D1008': 0xFEED, 'D10': 88, 'M11': False,
               'SM400': False, 'SM401': True, 'SM402': False}
    cpu = ScanMachine(program, plc_model=model, initial=initial, execution_context=SCAN)
    first = cpu.scan({}, first_scan=True)
    assert not cpu.gaps
    assert [w['device'] for w in first['writes']] == ['Z0', 'D1007', 'D20', 'D21', 'M11', 'Y0']
    assert [first['after'][k] for k in ('D1000', 'D1007', 'D20', 'D21')] == [91, 88, 88, 0xFEED]
    assert first['after']['Y0'] is True and first['after']['SM403'] is False
    assert first['after']['SM401'] is False and 'D1000Z0' not in first['after']
    second = cpu.scan({'inputs': {'SM402': True, 'M11': False, 'D10': 42}})
    assert not cpu.gaps and second['after']['D20'] == 42 and second['after']['Y0'] is False
    assert second['after']['SM403'] is True
    assert ('SM8002' in second['after']) == (model in FX)
    assert parse_device_address('X10', model) == ('X', 8 if model in FX else 16)
    assert parse_device_address('Z20' if model == 'FX5UJ' else 'Z24', model) is None
    spec = {'plc_model': model, 'selected_approach': {'construction_plan': {'execution_context': SCAN}}}
    trace = {'initial': initial, 'frames': [{}], 'expectations': [
        {'scan': 0, 'requirement_id': 'boot_output',
         'predicate': {'op': 'device', 'type': {'kind': 'bool'}, 'name': 'Y0'}}]}
    report = check_bounded_traces(program, spec, [trace])
    assert report['status'] == 'no_violation_found_in_tested_scope', report['unsupported_or_missing']
    assert report['coverage']['traces_tested'] == 1 and not report['checker_exceptions']


@pytest.mark.parametrize('model', ('R04CPU', 'R00CPU', 'R16ENCPU', 'R08PCPU', 'FX5UJ', 'L04HCPU'))
def test_association_conditions_latches_and_contacts_observe_previous_outputs(model):
    cpu = machine(model, {'M1': True, 'M2': False, 'M3': False, 'Z0': 0xffff},
                  'LD M1', 'ANI M2', 'MPS', 'AND M1', 'SET L11Z0',
                  'MRD', 'AND M2', 'RST L10', 'MPP', 'AND L10', 'OUT M3',
                  'LD M2', 'LD M3', 'AND M1', 'ORB', 'OUT Y0')
    cpu.scan({})
    assert not cpu.gaps and cpu.memory['L10'] is True and cpu.memory['Y0'] is True
    cpu.scan({'inputs': {'M1': False}})
    assert cpu.memory['L10'] is True and cpu.memory['M3'] is False and cpu.memory['Y0'] is False


@pytest.mark.parametrize('model,last_timer,last_counter', [
    ('FX5S', 1023, 1023), ('FX5UJ', 511, 255), ('FX5UC', 1023, 1023), ('FX5U', 1023, 1023),
    ('R00CPU', 2047, 1023), ('R02CPU', 2047, 1023), ('R04CPU', 1023, 511), ('R04ENCPU', 1023, 511),
    ('R16PCPU', 1023, 511), ('R08PSFCPU', 1023, 511), ('R120SFCPU', 1023, 511),
    ('L04HCPU', 1023, 511), ('MXR500-128', 1023, 511), ('MXF100-8', 1023, 511)])
def test_timer_and_counter_points_follow_default_or_fixed_allocation(model, last_timer, last_counter):
    assert timer_runtime_fact(model, f'T{last_timer}')['unit_ms'] == 100
    assert timer_runtime_fact(model, f'T{last_timer + 1}') is None
    assert timer_runtime_fact(model, 'T0', 'OUTH')['unit_ms'] == 10
    assert (timer_runtime_fact(model, 'T0', 'OUTHS') is not None) == (model in FX)
    assert control_runtime_facts(model)['counter']['last'] == last_counter


@pytest.mark.parametrize('model,op,unit', [
    ('R04CPU', 'OUT', 100), ('R04ENCPU', 'OUTH', 10), ('FX5S', 'OUTHS', 1),
    ('FX5UJ', 'OUT', 100), ('FX5UC', 'OUTH', 10), ('L04HCPU', 'OUT', 100), ('MXR300-32', 'OUTH', 10)])
def test_elapsed_time_is_not_scan_count_and_disable_resets(model, op, unit):
    cpu = machine(model, {'T2': 0, 'T2.contact': False, 'Z0': 2, 'M0': True},
                  'LD M0', f'{op} T0Z0 K2', 'LD T2', 'OUT M10')
    for ms, on, expected in [(0, True, 0), (2*unit-0.1, True, 1), (2*unit, True, 2), (3*unit, False, 0)]:
        cpu.scan({'timestamp_ms': ms, 'inputs': {'M0': on}})
        assert not cpu.gaps and cpu.memory['T2'] == expected
        assert cpu.memory['M10'] is (expected == 2)


def test_timer_units_support_parameter_steps_without_fractional_tick_loss():
    context = normalize_execution_context({'program_type': 'scan', 'simulation': {'timer_units_ms': {'OUTH': 0.1}}})
    cpu = machine('R04CPU', {'M0': True}, 'LD M0', 'OUTH T0 K3', context=context)
    cpu.scan({'timer_elapsed_ms': {'T0': 0.3}})
    assert not cpu.gaps and cpu.memory['T0'] == 3 and cpu.memory['T0.contact'] is True
    assert timer_runtime_fact('FX5U', 'T0', 'OUTH', execution_context=context) is None
    for op, value in [('OUT', 1001), ('OUT', 1.1), ('OUTH', 0.001), ('OUTH', 100.01)]:
        invalid = {'simulation': {'timer_units_ms': {op: value}}}
        assert timer_runtime_fact('R04CPU', 'T0', op, execution_context=invalid) is None


@pytest.mark.parametrize('model,page', [('R04CPU', 390), ('FX5U', 64), ('L04HCPU', 497),
                                        ('MXR300-16', 434), ('MXF100-8', 496), ('MXF100S-0', 437)])
def test_time_up_survives_a_higher_preset_until_disabled_or_reset(model, page):
    assert page in timer_runtime_fact(model, 'T0')['source']['device_source']['pdf_pages']
    cpu = machine(model, {}, 'LD M0', 'OUT T0 D1', 'LD M1', 'RST T0', 'LD T0', 'OUT M2')
    for drive, reset, preset, elapsed, value, done in [
            (True, False, 2, 200, 2, True), (True, False, 7, 300, 2, True),
            (True, True, 7, 400, 0, False), (True, False, 7, 200, 0 if model in FX else 2, False),
            (True, False, 7, 700, 7, True), (False, False, 7, 800, 0, False)]:
        cpu.scan({'inputs': {'M0': drive, 'M1': reset, 'D1': preset}, 'timer_elapsed_ms': {'T0': elapsed}})
        assert not cpu.gaps and cpu.memory['T0'] == value and cpu.memory['M2'] is done


def test_retargeting_a_live_index_cannot_reuse_another_counters_edge():
    cpu = machine('R04CPU', {'C0': 0, 'C1': 0, 'C0.contact': False, 'C1.contact': False},
                  'LD M0', 'OUT C0Z0 K1')
    cpu.scan({'inputs': {'M0': False, 'Z0': 0}})
    cpu.scan({'inputs': {'M0': True, 'Z0': 1}})
    assert [g['reason'] for g in cpu.gaps] in (['counter_edge_history_unverified'], ['previous_counter_enable_required'])
    assert cpu.memory['C0'] == 0 and cpu.memory['C1.contact'] is None and cpu.memory['C1'] is None


@pytest.mark.parametrize('model,immediate', [('FX5U', False), ('R04CPU', True), ('L08HCPU', True)])
def test_zero_timer_preset_follows_cpu_rule(model, immediate):
    cpu = machine(model, {}, 'LD M0', 'OUT T0 K0')
    for on, expected in [(False, False), (True, immediate), (True, True), (False, False)]:
        cpu.scan({'inputs': {'M0': on}})
        assert not cpu.gaps and cpu.memory['T0.contact'] is expected


@pytest.mark.parametrize('model', ['FX5U', 'FX5UJ', 'R04CPU', 'L04HCPU', 'MXR300-16'])
def test_count_only_rises_hold_done_until_reset_even_if_preset_changes(model):
    cpu = machine(model, {'C0': 0, 'C0.contact': False},
                  'LD M0', 'OUT C0 D1', 'LD M1', 'RST C0', 'LD C0', 'OUT M2')
    for drive, reset, limit, value, contact in [
            (False, False, 2, 0, False), (True, False, 2, 1, False), (True, False, 2, 1, False),
            (False, False, 2, 1, False), (True, False, 2, 2, True), (False, False, 5, 2, True),
            (True, False, 5, 2, True), (False, True, 5, 0, False)]:
        cpu.scan({'inputs': {'M0': drive, 'M1': reset, 'D1': limit}})
        assert not cpu.gaps and cpu.memory['C0'] == value and cpu.memory['M2'] is contact


@pytest.mark.parametrize('model', ['R04CPU', 'FX5U', 'L16HCPU'])
def test_zero_count_needs_one_rising_edge(model):
    cpu = machine(model, {'C0': 0, 'C0.contact': False}, 'LD M0', 'OUT C0 K0')
    for drive, done in [(False, False), (True, True)]:
        cpu.scan({'inputs': {'M0': drive}})
        assert not cpu.gaps and cpu.memory['C0.contact'] is done and cpu.memory['C0'] == int(done)


@pytest.mark.parametrize('model', FX)
def test_fx5_ordinary_counter_uses_unsigned_preset_but_timer_stays_at_32767(model):
    facts = control_runtime_facts(model)
    source = facts['counter']['source']
    assert (source['revision'], source['pdf_pages']) == ('AC', [141, 142])
    assert facts['timers']['OUT'][0]['max_preset'] == 32767
    for preset, limit in [('K32768', 32768), ('K65535', 65535), ('D1Z0', 65535)]:
        cpu = machine(model, {'C1': limit - 1, 'C1.contact': False, 'D3': limit, 'Z0': 2},
                      'LD M0', 'OUT C1 ' + preset)
        for state in (False, True, False, True):
            cpu.scan({'inputs': {'M0': state}})
        assert not cpu.gaps and cpu.memory['C1'] == limit and cpu.memory['C1.contact'] is True


@pytest.mark.parametrize('model', ['FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
@pytest.mark.parametrize('target', ['T0', 'C0'])
def test_preset_device_rules_apply_even_when_the_source_is_known(model, target):
    for operand in ('H1', 'T1', 'C1', 'X0', 'D1.0'):
        cpu = machine(model, {target: 0, target + '.contact': False, operand: 1, 'M0': False},
                      'LD M0', f'OUT {target} {operand}')
        cpu.scan({'timer_elapsed_ms': {'T0': 100}})
        assert [gap['reason'] for gap in cpu.gaps] in (
            ['preset_operand_unverified:' + operand], ['preset_operand_outside_local_execution_scope:' + operand])
        assert not any(write['after'] is not None for write in cpu.writes)


@pytest.mark.parametrize('value', [-1, 65535, True])
def test_unfinished_counter_never_wraps_or_increments_a_nonword(value):
    cpu = machine('FX5UJ', {'C0': value, 'C0.contact': False}, 'LD M0', 'OUT C0 K65535')
    for active in (False, True):
        cpu.scan({'inputs': {'M0': active}})
    assert cpu.gaps[0]['reason'] == 'counter_value_out_of_range'
    assert cpu.memory['C0'] is None


@pytest.mark.parametrize('model,op', [
    ('FX5UJ', 'OUT T512 K1'), ('FX5UJ', 'OUT C256 K1'), ('FX5U', 'OUT C0 K65536'),
    ('FX5U', 'OUT C0 K-1'), ('FX5U', 'OUT T0 K32768'),
    ('R04CPU', 'OUT T0 K32768'), ('R04CPU', 'OUT C0 K65536'), ('R04CPU', 'OUTHS T0 K1'),
    ('R04CPU', 'OUT SM400'), ('R04CPU', 'MOV K65536 D0'), ('R04CPU', 'MOV K5 X0'),
    ('R04CPU', 'SET D1'), ('R04CPU', 'RST C512'), ('FX5S', 'OUT M999999'),
    ('R04CPU', 'OUT X0'), ('R04CPU', 'OUT D0'), ('R04CPU', 'OUTH M0'),
    ('L04HCPU', 'MOV K1 K4BOGUS0'), ('MXF100-16', 'PLS X2'),
    ('MXR300-32', 'MPS'), ('MXF100-8', 'OUT C0 K0')])
def test_unverified_forms_do_not_succeed(model, op):
    cpu = machine(model, {'M0': True, 'C0': 0, 'C0.contact': False}, 'LD M0', op)
    cpu.scan({'timer_elapsed_ms': {'T0': 1, 'T512': 1}})
    assert cpu.gaps and not any(w['after'] is not None for w in cpu.writes)


@pytest.mark.parametrize('model,address', [
    ('FX5UJ', 'X8'), ('R04CPU', 'C512'), ('L04HCPU', 'T1024'), ('MXF100S-0', 'D0')])
def test_arbitrary_initial_values_cannot_create_contacts(model, address):
    cpu = machine(model, {address: True, address + '.contact': True}, 'LD ' + address, 'OUT M3')
    cpu.scan({})
    assert cpu.gaps and cpu.memory.get('M3') is None


@pytest.mark.parametrize('model', ['FX5U', 'L04HCPU', 'R04CPU'])
def test_shared_condition_stack_limit_is_on_unmatched_pushes(model):
    cpu = machine(model, {}, 'LD SM400', *(['MPS'] * 16 + ['MPP', 'MPS'] + ['MPP'] * 16), 'OUT M0')
    cpu.scan({})
    assert not cpu.gaps and cpu.memory['M0'] is True
    cpu = machine(model, {}, 'LD SM400', *(['MPS'] * 17))
    cpu.scan({})
    assert any(g['reason'] == 'shared_stack_overflow' for g in cpu.gaps)


@pytest.mark.parametrize('model,op,language,current,owner', [
    ('R04CPU', 'MOV', 'ladder', False, None), ('R04CPU', 'MOV', 'ladder', True, {}),
    ('R04CPU', 'MOV', 'st', True, None), ('R04CPU', 'BMOV', 'ladder', True, None),
    ('R16NCCPU', 'MOV', 'ladder', True, None), ('FX3U', 'MOV', 'ladder', True, None)])
def test_scan_transfers_never_bypass_owner_constraints_or_stale_bundles(
        monkeypatch, model, op, language, current, owner):
    from types import SimpleNamespace
    from plc import instruction_constraints as checks
    from plc.instruction_definition import UnknownInstructionSemantics

    registry = SimpleNamespace(has_selected_owner_store=True, fact_bundle_current=lambda: current,
                               definition_entry=lambda opcode, cpu: owner)
    monkeypatch.setattr(checks, 'check_instruction_constraints',
                        lambda *a, **kw: {'status': 'failed', 'target': op})
    with pytest.raises(UnknownInstructionSemantics, match='constraint_failed'):
        checks.require_simulator_constraints(op, {}, registry=registry, bundled_core=True,
                                             plc_model=model, language=language)


@pytest.mark.parametrize('model', ['RJ72GF15-T2', 'RJ72GF15-T2(SR)', 'R16NCCPU', 'MX-F', 'MX-R', 'MXR-Z500'])
def test_unreviewed_targets_do_not_inherit_standard_scan(model):
    assert not control_runtime_facts(model).get('control')
    assert not first_scan_fact(model, SCAN)['available']


@pytest.mark.parametrize('model', ['R08SFCPU', 'R08PSFCPU', 'MXF100S-8'])
def test_safety_program_not_enabled_by_standard_cpu_device_rules(model):
    context = {'program_type': 'scan', 'program_context': 'safety'}
    assert not first_scan_fact(model, context)['available']
    assert timer_runtime_fact(model, 'T1', execution_context=context) is None
    spec = {'plc_model': model, 'selected_approach': {'construction_plan': {'execution_context': context}}}
    result = check_bounded_traces(ladder('LD SM400', 'SET M0'), spec, [{'initial': {}, 'frames': [{}]}])
    assert result['coverage']['traces_tested'] == 0
    assert result['unsupported_or_missing'][0]['reason'] in {
        'non_standard_program_unverified', 'non_standard_program_outside_local_execution_scope'}


def test_scan_pulse_does_not_cross_program_types_or_acquire_a_clock_phase():
    for cpu in ('R04CPU', 'FX5UC', 'MXF100-8', 'L08HCPU'):
        assert not first_scan_fact(cpu, {'program_type': 'initial'})['available']
        assert not first_scan_fact(cpu, {})['available']
        machine_ = machine(cpu, {}, 'LD SM412', 'OUT M0')
        machine_.scan({'timestamp_ms': 510})
        assert machine_.memory['M0'] is None
    assert not first_scan_fact('FX5UJ', {'program_type': 'scan', 'initial_execution_program': True})['available']
    context = normalize_execution_context({**SCAN, 'clock_phases_ms': {'SM412': 0}})
    cpu = machine('R04CPU', {}, 'LD SM412', 'OUT M0', context=context)
    assert [cpu.scan({'timestamp_ms': ms})['after']['M0'] for ms in (499, 500, 999, 1000)] == [False, True, True, False]


@pytest.mark.parametrize('model', ['Q00J', 'Q02PH', 'Q12PRH', 'Q03UDV', 'L02', *R, *LH, *MX])
@pytest.mark.parametrize('reset_first', [True, False])
def test_reset_clears_the_counter_coil_even_with_the_out_guard_held_on(model, reset_first):
    # QnU SH080807ENG-AF p375, L SH080889ENG-Z p311, R SH081264ENG-AR
    # p395, iQ-L SH082170CHN-H p499, MX-R SH082641ENG-E p439.
    count, reset = ('LD M0', 'OUT C0 K3'), ('LD M1', 'RST C0')
    lines = reset + count if reset_first else count + reset
    cpu = machine(model, {'C0': 0, 'C0.contact': False}, *lines)
    for drive, clear, expected in [(False, False, 0), (True, False, 1),
                                   (True, True, 1 if reset_first else 0), (True, False, 1)]:
        cpu.scan({'inputs': {'M0': drive, 'M1': clear}})
        assert not cpu.gaps and cpu.memory['C0'] == expected
        assert cpu.memory['C0.contact'] is False


@pytest.mark.parametrize('model', FX)
def test_fx5_reset_image_inhibits_pulses_until_reset_executes_off(model):
    # JY997D55401-AH p67, including a rising edge while reset remains ON.
    cpu = machine(model, {'C0': 0, 'C0.contact': False},
                  'LD M1', 'RST C0', 'LD M0', 'OUT C0 K1')
    for drive, clear, expected in [(False, False, 0), (True, False, 1), (False, True, 0),
                                   (True, True, 0), (False, False, 0), (True, False, 1)]:
        cpu.scan({'inputs': {'M0': drive, 'M1': clear}})
        assert not cpu.gaps and cpu.memory['C0'] == expected
        assert cpu.memory['C0.contact'] is bool(expected)


@pytest.mark.parametrize('model', ['Q03UDV', 'L02', 'R04CPU', 'L04HCPU', 'MXR300-16'])
def test_returning_to_a_previous_counter_uses_its_own_coil_state(model):
    cpu = machine(model, {'C0': 0, 'C1': 0, 'C0.contact': False, 'C1.contact': False},
                  'LD M0', 'OUT C0Z0 K2')
    for i, drive, c0, c1 in [(0, False, 0, 0), (1, False, 0, 0), (0, True, 1, 0),
                             (1, True, 1, 1), (0, True, 1, 1)]:
        cpu.scan({'inputs': {'M0': drive, 'Z0': i}})
        assert not cpu.gaps and (cpu.memory['C0'], cpu.memory['C1']) == (c0, c1)


@pytest.mark.parametrize('address, applicable', [
    ('SM8161', FX), ('SM8029', FX), ('SD11140', FX), ('SD10899', FX),
    ('SM8005', ('FX5U', 'FX5UC')), ('SM8007', ('FX5UJ', 'FX5U', 'FX5UC')),
    ('SM5503', ('FX5S', 'FX5U', 'FX5UC')), ('SD5620', ('FX5S', 'FX5U', 'FX5UC')),
    ('SM5502', FX), ('SD5580', FX), ('SD5660', ('FX5UJ', 'FX5U', 'FX5UC')),
    ('SM6020', ('FX5U',)), ('SD6180', ('FX5U',)), ('SM7740', ('FX5S', 'FX5UJ', 'FX5U')),
    ('SD7820', ('FX5S', 'FX5UJ', 'FX5U')), ('SD6302', FX),
    ('SM8571', ('FX5S', 'FX5UJ', 'FX5U')), ('SM8581', FX),
    ('SD9170', ('FX5S', 'FX5UJ', 'FX5U')), ('SD9190', FX),
    ('SD9244', ('FX5S', 'FX5UJ', 'FX5U')), ('SD9264', FX)])
def test_fx5_special_devices_follow_model_columns_and_footnotes(address, applicable):
    from plc.validation import device_address_status
    for cpu in FX:
        assert device_address_status(address, cpu) == ('valid' if cpu in applicable else 'invalid')
        assert (parse_device_address(address, cpu) is not None) == (cpu in applicable)


def test_fx5_writes_separate_user_operands_from_completion_and_clock_state():
    from plc.device_definitions import ladder_device_findings
    from plc.validation import PLCJsonValidationError, _validate_writable_device
    for model in FX + R + LH + MX:
        _validate_writable_device('SM420', '$', model, opcode='DUTY')
        with pytest.raises(PLCJsonValidationError, match='read-only'):
            _validate_writable_device('SM420', '$', model, opcode='OUT')
    for model in FX:
        _validate_writable_device('SM8161', '$', model, opcode='SET')
        _validate_writable_device('SD414', '$', model, opcode='MOV')
        _validate_writable_device('SM8330', '$', model, opcode='DUTY')
        lines = ('LD SM400', 'DUTY K1 K2 SM420', 'MTR X0 Y0 M20 K3')
        assert not ladder_device_findings(ladder(*lines), model)
        actual = ladder_device_findings(ladder(*lines, 'OUT SM420', 'SET SM8029'), model)
        assert [f['device'] for f in actual if f['code'] == 'DEVICE_SYSTEM_WRITE'] == ['SM420', 'SM8029']


def test_special_register_second_word_write_and_write_only_read():
    from plc.device_definitions import ladder_device_findings
    rungs = ladder('LD SM400', 'DMOV D0 SD8861', 'MOV SD9241 D0', 'MOV D1 SD9242')
    findings = ladder_device_findings(rungs, 'FX5U')
    assert [(f['device'], f['code']) for f in findings] == [
        ('SD8862', 'DEVICE_SYSTEM_WRITE'), ('SD9241', 'DEVICE_WRITE_ONLY_READ')]
    assert [f['permission']['source']['pdf_pages'] for f in findings] == [[904], [906, 907]]


def test_fx5_conditional_permission_is_channel_specific():
    from plc.device_definitions import device_access_finding

    def check(address, **facts):
        return device_access_finding(address, 'FX5U', write=True, context=facts)

    assert check('SD8502')['severity'] == 'unverified'
    assert check('SD8502', SD8502_latch_enabled=False)['code'] == 'DEVICE_SYSTEM_WRITE'
    assert check('SD8502', SD8502_latch_enabled=True) is None
    assert check('SD8512', SD8502_latch_enabled=True)['severity'] == 'unverified'
    assert check('SM8047', stl_enabled=False)['code'] == 'DEVICE_NOT_APPLICABLE'
    assert check('SM8047', stl_enabled=True) is None
    assert check('SM8046', stl_enabled=True)['code'] == 'DEVICE_SYSTEM_WRITE'


def test_fx5_access_in_structured_text_matches_device_table():
    from plc.st_validation import inspect_st_program

    for model, source, code in [
            ('FX5UC', 'D0 := SD9170;', 'GX3_DEVICE_UNAVAILABLE'),
            ('FX5UJ', 'SM5503 := TRUE;', 'GX3_DEVICE_UNAVAILABLE'),
            ('FX5S', 'D0 := SD9241;', 'DEVICE_WRITE_ONLY_READ'),
            ('FX5U', 'SD8862 := 3;', 'ST_WRITE_TARGET'),
            ('FX5S', 'SM8029 := FALSE;', 'ST_WRITE_TARGET')]:
        report = inspect_st_program(source, plc_model=model)
        assert any(f['code'] == code and f['severity'] == 'error' for f in report['findings']), report
    for model in FX:
        report = inspect_st_program('SM8161 := TRUE;', plc_model=model)
        assert not [f for f in report['findings'] if f['severity'] == 'error']


@pytest.mark.parametrize('model', FX + R + LH + MX)
def test_gx3_diagnostic_words_and_error_flags_are_distinct(model):
    from plc.gx3_special import diagnostic_meaning as meaning, special_access

    assert meaning(model, 'SM', 0)['includes_annunciator'] is True
    assert meaning(model, 'SM', 1)['includes_annunciator'] is False
    assert meaning(model, 'SM', 50)['rising'] == 'reset_request'
    assert meaning(model, 'SM', 50)['falling'] == 'reset_complete'
    assert meaning(model, 'SD', 0)['meaning'] == 'latest_self_diagnostic_error_code'
    assert meaning(model, 'SD', 0, bit=0) is None
    assert meaning(model, 'SM', 56)['meaning'] == (
        'operation_error' if model in FX else 'instruction_execution_fault')
    for i, field in enumerate(['year', 'month', 'day', 'hour', 'minute', 'second', 'weekday'], 1):
        assert meaning(model, 'SD', i)['field'] == field
    for n in (10, 25, 64, 79):
        details = meaning(model, 'SD', n)
        assert details['first'] == ('SD10' if n < 26 else 'SD64')
        assert details['position'] == (1 if n in (10, 64) else 16)
        assert special_access(model, 'SD', n)['access'] == 'read'
    assert meaning(model, 'SD', 62)['meaning'] == 'first_detected_annunciator_number'
    assert meaning(model, 'SD', 63)['meaning'] == 'detected_annunciator_count'
    if model in FX:
        assert 'rst_f' not in meaning(model, 'SD', 64)
        assert 'display' not in meaning(model, 'SD', 0)
    else:
        assert meaning(model, 'SD', 64)['rst_f'] == 'remove_and_compact'
        assert meaning(model, 'SD', 10)['duplicates'] == 'skip'
        assert meaning(model, 'SD', 7)['sunday'] == 0
    if model in R + LH:
        assert meaning(model, 'SM', 1)['excluded_notifications'] == ['PALERT', 'PABORT']
    else:
        assert 'excluded_notifications' not in meaning(model, 'SM', 1)


def test_distinct_mx_diagnostics_and_non_applicable_signals():
    from plc.gx3_special import diagnostic_meaning as meaning

    assert not meaning('Q03UDV', 'SM', 1)
    assert not meaning('FX5S', 'SM', 51)
    assert not meaning('FX5UJ', 'SM', 52)
    assert meaning('FX5UC', 'SM', 51)['latched']
    assert not meaning('FX5UC', 'SM', 52)['latched']
    assert not meaning('R04CPU', 'SM', 2)
    assert meaning('MXR300-16', 'SM', 2)['excluded_errors'] == ['network', 'motion']
    assert meaning('MXF100-8', 'SM', 2)['excluded_errors'] == ['CC-Link IE TSN', 'motion']
    assert meaning('R04CPU', 'SM', 53)['within_ms_by_supply'] == {'AC': 20, 'DC': 10}
    assert meaning('L04HCPU', 'SM', 53)['within_ms_by_supply'] == {'AC': 10, 'DC': 10}
    assert meaning('MXF100-8', 'SM', 53)['within_ms_by_supply'] == {'DC': 5}
    assert not meaning('MXF100S-8', 'SM', 53)
    assert meaning('MXR300-16', 'SD', 10)['continuation_errors'] == 15
    assert 'continuation_errors' not in meaning('MXF100-8', 'SD', 10)


@pytest.mark.parametrize('model', R + LH + MX)
def test_gx3_system_and_user_setting_sides(model):
    from plc.gx3_special import special_access
    from plc.validation import _is_read_only_special_device
    assert parse_device_address('SD414.F', model) == ('SD', 414)
    assert special_access(model, 'SD', 414)['access'] == 'read_write'
    assert special_access(model, 'SM', 50)['access'] == 'read_write'
    assert _is_read_only_special_device('SD0', model)
    assert _is_read_only_special_device('SM700', model)
    assert special_access(model, 'SM', 420)['instruction_writers'] == ['DUTY']


def test_r_special_relay_requires_specific_cpu_and_firmware():
    from plc.gx3_special import special_access
    from plc.device_definitions import device_access_finding
    assert special_access('R00CPU', 'SM', 772)['access'] == 'read_write'
    assert special_access('R08SFCPU', 'SM', 772)['access'] == 'not_applicable'
    for model in ('R04CPU', 'R04ENCPU'):
        assert special_access(model, 'SM', 772)['access'] == 'conditional'
        for version, tool, expected in [(16, '1.020W', 'not_applicable'), (17, '1.020W', 'read_write'),
                                        (17, '1.019Z', 'not_applicable')]:
            context = {'hardware': {'firmware_version': version}, 'software_version': tool}
            assert special_access(model, 'SM', 772, context=context)['access'] == expected
    for cpu, fw in [('R00CPU', 24), ('R04CPU', 57)]:
        for v, status in [(fw - 1, 'not_applicable'), (fw, 'read_write')]:
            access = special_access(cpu, 'SM', 1184, context={'firmware_version': v})
            assert access['access'] == status and access['firmware_minimum'] == fw
    assert device_access_finding('SM1184', 'R08SFCPU')['code'] == 'DEVICE_NOT_APPLICABLE'


@pytest.mark.parametrize('model', [c for c in MX if c.startswith('MXF')])
def test_mx_axis_speed_in_the_parameter_table_overrides_the_inconsistent_appendix(model):
    from plc.gx3_special import special_access
    from plc.validation import device_address_status
    for axis in range(12):
        for offset in range(7):
            n = 5500 + 40 * axis + offset
            assert parse_device_address('SD' + str(n), model) == ('SD', n)
            access = special_access(model, 'SD', n)
            assert access['access'] == ('read_write' if offset < 4 else 'read')
            if offset in (4, 5):
                expected = [1330, 2388] if model.startswith('MXF100S') else [1654, 3002]
                assert access['source']['pdf_pages'] == expected
    assert device_address_status('SD5587', model) == 'unverified'
    assert device_address_status('SD5745', 'MXR300-16') == 'unverified'


@pytest.mark.parametrize('model', ['MXF100-8', 'MXF100-16-EC', 'MXF100S-0'])
def test_mx_adapter_setting_side_is_per_slot_and_signal(model):
    from plc.gx3_special import special_access
    from plc.device_definitions import device_access_finding
    inputs = {'analog_adapter_1': 'FX5-4AD-ADP'}
    outputs = {'analog_adapter_1': 'FX5-4DA-ADP'}
    assert device_access_finding('SM6300', model, write=True)['severity'] == 'unverified'
    assert device_access_finding('SM6300', model, write=True, context=inputs)['severity'] == 'error'
    assert device_access_finding('SM6300', model, write=True, context=outputs) is None
    assert special_access(model, 'SM', 6660, context=outputs)['requires'] == ['analog_adapter_2']
    for num in (6338, 6339):
        assert special_access(model, 'SM', num, context=inputs)['access'] == 'read'
        assert special_access(model, 'SM', num, context=outputs)['access'] == 'read_write'
    assert special_access(model, 'SD', 6300, context=inputs)['access'] == 'read_write'
    assert special_access(model, 'SD', 6300, context={'analog_adapter_1': 'FX5-4AD-TC-ADP'})['access'] == 'read'
    assert special_access(model, 'SD', 8861)['requires'] == ['SD8861_latch_enabled']


def test_fx5uj_error_word_does_not_grant_all_module_positions():
    from plc.validation import device_address_status
    for token in ['SD8166', 'SD8166.9']:
        assert device_address_status(token, 'FX5UJ') == 'valid'
    for bit in 'ABCDEF':
        token = 'SD8166.' + bit
        assert device_address_status(token, 'FX5UJ') == 'invalid'
        assert device_address_status(token, 'FX5S') == 'invalid'
        assert device_address_status(token, 'FX5U') == 'valid'
        assert device_address_status(token, 'FX5UC') == 'valid'


@pytest.mark.parametrize('model', FX + R + LH + MX)
def test_native_long_coil_preset_width_across_cpu_families(model):
    from plc.ir import analyze_instruction_access
    from plc.scan_operands import tc_finding
    for prefix in (('LC',) if model in FX else ('LC', 'LT', 'LST')):
        target = prefix + '0'
        for value in ('K0', 'K+2147483648', 'K4294967295', 'D8'):
            assert not tc_finding('OUT', [target, value], model)
        for value in ('K-1', 'K4294967296', 'H1', 'E1.0', 'T0', 'C0', 'M0', 'D0.1'):
            finding = tc_finding('OUT', [target, value], model)
            assert finding and finding['operand_index'] == 1 and finding['source']['pdf_pages']
        assert tc_finding('OUT', [target], model)['code'] == 'PLC_TC_PRESET_REQUIRED'
        reads, writes = analyze_instruction_access('OUT', [target, 'D8'], plc_model=model)
        assert set(reads) == {'D8', 'D9'} and set(writes) == {target}
    reads, writes = analyze_instruction_access('OUT', ['C1', 'D8'], plc_model=model)
    assert set(reads) == {'D8'} and set(writes) == {'C1'}


@pytest.mark.parametrize('model,family', [
    ('Q03UDV', 'ST'), ('L02', 'ST'), ('R00CPU', 'LC'), ('R04CPU', 'ST'),
    ('L04HCPU', 'ST'), ('MXR300-16', 'ST'), ('MXF100-8', 'ST'), ('MXF100S-8', 'ST'),
])
def test_default_allocation_and_current_points_are_distinct(model, family):
    from plc.instruction_constraints import check_instruction_constraints
    from plc.device_profiles import timer_counter_allocation

    for points, state in ((None, 'unverified'), (0, 'failed'), (32, None)):
        context = {} if points is None else {'device_points': {family: points}}
        for address in (family + '0', family + 'S0', family + 'N0'):
            issue = timer_counter_allocation(address, model, context=context)
            assert (issue and issue['status']) == state
            if issue:
                assert issue['required_points'] == 1 and issue['sources'][0]['pdf_pages']
        result = check_instruction_constraints('OUT', {'$OPERANDS': [family + '0', 'K1']},
                                               plc_model=model, language='ladder', context=context)
        found = [f['status'] for f in result['findings'] if f.get('code') == 'PLC_TC_ALLOCATION']
        assert found == ([state] if state else [])
        if state:
            assert result['status'] == state


def test_default_allocation_counts_adjacent_words_without_expanding_long_devices():
    from plc.scan_operands import tc_allocations

    issue, = tc_allocations('DMOV', ['C511', 'LC511'], 'R04CPU')
    assert issue['operand'] == 'C511' and issue['required_points'] == 513
    assert not tc_allocations('MOV', ['C511', 'D0'], 'R04CPU')
    assert not tc_allocations('MOV', ['C0', 'D0'], 'FX3U', context={'device_points': {'C': 0}})
    assert not tc_allocations('MOV', ['C0', 'D0'], 'FX5UJ', context={'device_points': {'C': 0}})
    assert not tc_allocations('MOV', ['C0Z0', 'D0'], 'R04CPU', context={'device_points': {'C': 0}})
