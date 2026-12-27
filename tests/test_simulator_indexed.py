# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Independent expected addresses for the offline instruction-order simulator."""

import pytest

from plc.instruction_definition import UnknownInstructionSemantics
from simulator.bounded import ScanMachine, _leaf, check_bounded_traces


@pytest.mark.parametrize('cpu,source,destination,reads,writes', [
    ('FX0', 'D0', 'Z', {'D0', 'D1'}, {'Z', 'V'}),
    ('FX1', 'Z', 'D10', {'V', 'Z'}, {'D10', 'D11'}),
    ('FX1N', 'Z1', 'D10', {'V1', 'Z1'}, {'D10', 'D11'}),
    ('FX2N', 'D10', 'Z7', {'D10', 'D11'}, {'Z7', 'V7'}),
    ('FX3U', 'D0', 'C200', {'D0', 'D1'}, {'C200'}),
    ('FX3UC', 'C200', 'D9', {'C200'}, {'D9', 'D10'}),
    ('FX5U', 'W1F', 'LZ0', {'W1F', 'W20'}, {'LZ0'}),
    ('Q03UDV', 'D0', 'WFF', {'D0', 'D1'}, {'WFF', 'W100'}),
    ('Q06UDV', 'WFF', 'Z3', {'WFF', 'W100'}, {'Z3', 'Z4'}),
    ('L06', 'D100', 'W0F', {'D100', 'D101'}, {'WF', 'W10'}),
    ('R04CPU', 'LZ1', 'D8', {'LZ1'}, {'D8', 'D9'}),
    ('L08HCPU', 'D0', 'LZ0', {'D0', 'D1'}, {'LZ0'}),
    ('MXF100-8', 'D0', 'D1', {'D0', 'D1'}, {'D1', 'D2'}),
])
def test_dmov_dependencies_follow_the_numeric_unit_and_cpu(cpu, source, destination, reads, writes):
    from plc.ir import analyze_instruction_access
    actual = analyze_instruction_access('DMOV', [source, destination], plc_model=cpu)
    assert tuple(map(set, actual)) == (reads, writes)


@pytest.mark.parametrize('cpu', ['FX5S', 'R04CPU', 'L04HCPU', 'MXF100-16'])
def test_unknown_source_invalidates_both_dmov_words(cpu):
    m = machine(cpu, {'M0': True, 'D10': 8, 'D11': 9, 'D12': 10}, 'LD M0', 'DMOV D0 D10')
    changes = m.scan({})
    assert m.gaps
    assert {w['device'] for w in changes['writes']} == {'D10', 'D11'}
    assert [m.memory[f'D{i}'] for i in (10, 11, 12)] == [None, None, 10]


def test_fx_32_bit_counter_uses_one_current_value_without_changing_its_contact():
    m = machine('FX3U', {'C200.contact': True, 'C201': 52})
    m.write('C200', 0xCDEF0123, {}, bits=32)
    assert _leaf('C200', m.memory, bits=32, signed=False) == 0xCDEF0123
    assert m.memory['C200.contact'] and m.memory['C201'] == 52
    with pytest.raises((UnknownInstructionSemantics, ValueError)):
        m.write('C199', 0xABCDEF, {}, bits=32)


def test_index_dependencies_keep_the_active_high_word_and_long_register():
    from plc.ir import analyze_instruction_access
    for model, operand, registers in [('FX3U', 'D10Z1', ['Z1', 'V1']),
                                      ('R04CPU', 'D10LZ1', ['LZ1']),
                                      ('Q03UDV', 'D10ZZ1', ['Z1', 'Z2'])]:
        reads, writes = analyze_instruction_access('DMOV', ['K1', operand], plc_model=model)
        assert set(reads) == set(registers)
        assert writes == ['D10']  # symbolic base, never a concrete 2-word write
    assert analyze_instruction_access('MOV', ['K1', 'D10Z1'], plc_model='FX3U') == (['Z1'], ['D10'])


def ladder(*lines):
    return {'rungs': [{'rung_id': 1, 'ordered_instructions': [
        {'op': line.split()[0], 'args': line.split()[1:]} for line in lines]}]}


def machine(model, initial, *lines, **kwargs):
    return ScanMachine(ladder(*lines), plc_model=model, initial=initial,
                       execution_context={'program_type': 'scan'}, **kwargs)


@pytest.mark.parametrize('model', ['FX3U', 'FX5U', 'Q03UDV', 'L02', 'R04CPU'])
def test_indexed_mov_samples_each_instruction_and_never_aliases_the_operand_text(model):
    cpu = machine(model, {'D1000': 90, 'D1007': 0, 'D1008': 0, 'Z0': 0},
                  'LD M0', 'MOV D10 Z0', 'MOV D11 D1000Z0', 'MOV D1000Z0 D12')
    for index, value in [(7, 1), (8, 2)]:
        state = cpu.scan({'inputs': {'M0': True, 'D10': index, 'D11': value}})
        assert not cpu.gaps
        assert state['after']['D12'] == value
        assert [w['device'] for w in state['writes']] == ['Z0', f'D{1000 + index}', 'D12']
        assert state['writes'][1]['location']['operands'] == ['D11', 'D1000Z0']
    assert [cpu.memory[k] for k in ('D1000', 'D1007', 'D1008')] == [90, 1, 2]
    assert 'D1000Z0' not in cpu.memory
    assert cpu.instructions[0][2][0]['args'][1] == 'D1000Z0'


@pytest.mark.parametrize('model', ['FX3U', 'FX5U', 'Q03UDV', 'L02', 'R04CPU'])
def test_word_reads_and_writes_resolve_signed_indices_in_the_shared_memory_layer(model):
    cpu = machine(model, {'Z1': 0xffff, 'D99': 17, 'D100': 88})
    assert _leaf('D100Z1', cpu.memory, plc_model=model) == 17
    cpu.write('D100Z1', 42, {})
    assert cpu.memory['D99'] == 42
    assert cpu.memory['D100'] == 88
    assert cpu.writes[-1]['device'] == 'D99'
    assert 'D100Z1' not in cpu.memory


@pytest.mark.parametrize('model,source,destination', [
    ('FX3U', 'X10', 'Y10'), ('FX5U', 'X10', 'Y10'),
    ('Q03UDV', 'X8', 'Y8'), ('L02', 'X8', 'Y8'), ('R04CPU', 'X8', 'Y8')])
def test_indexed_bits_use_the_numbering_of_the_device_family(model, source, destination):
    cpu = machine(model, {'Z0': 1, source: True, 'X7': False})
    assert cpu.bit('X7Z0') is True
    cpu.write('Y7Z0', True, {}, 'bit')
    assert cpu.memory[destination] is True
    assert 'Y7Z0' not in cpu.memory


def test_fx_v_and_z_can_change_within_one_scan_including_an_indexed_comparison():
    cpu = machine('FX3U', {'M0': True, 'D24': 35, 'Z0': 3, 'V1': 4},
                  'LD M0', 'MOV D20V1 D30Z0', 'MOV K4 Z0', 'MOV K36 D30Z0',
                  'LD= D30V1 K36', 'OUT M5Z0')
    cpu.scan({})
    assert not cpu.gaps
    assert (cpu.memory['D33'], cpu.memory['D34'], cpu.memory['M9']) == (35, 36, True)


@pytest.mark.parametrize('model', ['FX5U', 'Q03UDV', 'L02', 'R04CPU'])
def test_non_fx_index_syntax_cannot_borrow_fx_v_registers(model):
    cpu = machine(model, {'V0': 3, 'D13': 2})
    with pytest.raises(UnknownInstructionSemantics):
        cpu.write('D10V0', 1, {})
    assert cpu.memory['D13'] == 2 and 'D10V0' not in cpu.memory


@pytest.mark.parametrize('model,address,initial', [
    ('FX3U', 'D10Z0', {}), ('FX3U', 'D10Z0', {'Z0': None}),
    ('FX3U', 'D10Z8', {'Z8': 1}), ('FX3U', 'D0Z0', {'Z0': 65535}),
    ('FX5U', 'D7999Z0', {'Z0': 1}), ('Q03UDV', 'D10Z20', {'Z20': 2}),
    ('L02', 'D0Z0', {'Z0': -1}), ('R04CPU', 'D10Z24', {'Z24': 1})])
def test_unresolvable_indices_never_use_an_operand_shaped_key_or_fall_back_to_base(model, address, initial):
    cpu = machine(model, {**initial, address: 123, 'D10': 9})
    with pytest.raises(UnknownInstructionSemantics):
        _leaf(address, cpu.memory, plc_model=model)
    with pytest.raises(UnknownInstructionSemantics):
        cpu.write(address, 55, {})
    assert cpu.memory[address] == 123 and cpu.memory['D10'] == 9
    assert not cpu.writes


def test_disabled_transfer_does_not_evaluate_a_missing_index():
    cpu = machine('FX3U', {'D100': 99}, 'LD M0', 'MOV K1 D100Z0')
    cpu.scan({'inputs': {'M0': False}})
    assert cpu.memory['D100'] == 99 and not cpu.writes and not cpu.gaps
    cpu.scan({'inputs': {'M0': True}})
    assert cpu.gaps and 'D100Z0' not in cpu.memory
    assert not any(w['device'] == 'D100' for w in cpu.writes)


def test_unknown_source_only_invalidates_the_resolved_destination():
    cpu = machine('FX3U', {'M0': True, 'Z1': 3, 'D10': 9, 'D13': 5},
                  'LD M0', 'MOV D20Z0 D10Z1')
    cpu.scan({})
    assert cpu.gaps and cpu.memory['D10'] == 9 and cpu.memory['D13'] is None
    assert [w['device'] for w in cpu.writes] == ['D13']


def test_unknown_indexed_destination_cannot_turn_an_expectation_into_a_false_violation():
    predicate = {'op': 'device', 'type': {'kind': 'bool'}, 'name': 'M13'}
    trace = {'initial': {'M13': False}, 'frames': [{'inputs': {'M0': True}}],
             'expectations': [{'scan': 0, 'requirement_id': 'output', 'predicate': predicate}]}
    report = check_bounded_traces(ladder('LD M0', 'OUT M10Z0'), {'plc_model': 'FX3U'}, [trace])
    assert not report['checker_exceptions'] and not report['violations']
    assert report['status'] in {'unverified', 'insufficient_trace_evidence'}
    assert 'unknown_instruction_write_scope' in {g['reason'] for g in report['unsupported_or_missing']}


def test_indexed_reset_uses_current_endpoints_and_snapshots_the_real_targets():
    cpu = machine('FX3U', {'M0': True, 'Z0': 3, **{f'D{i}': i for i in range(10, 17)}},
                  'LD M0', 'ZRST D10Z0 D12Z0',
                  groups=[{'kind': 'event', 'id': 'changed', 'output': 'D14'}])
    result = cpu.scan({})
    assert not cpu.gaps
    assert result['group_snapshots']['changed']['D14'] == 14
    assert [cpu.memory[f'D{i}'] for i in range(10, 17)] == [10, 11, 12, 0, 0, 0, 16]


def test_fx_double_index_uses_paired_v_high_and_z_low_while_word_indices_remain_independent():
    cpu = machine('FX3U', {'Z2': 0xffff, 'V2': 0xffff, 'D9': 0x5678, 'D10': 0x1234})
    assert _leaf('D10Z2', cpu.memory, bits=32) == 0x12345678
    cpu.write('D10Z2', 0x1234abcd, {}, bits=32)
    assert [cpu.memory['D9'], cpu.memory['D10']] == [0xabcd, 0x1234]
    cpu.memory['V2'] = 0
    assert _leaf('D10Z2', cpu.memory, signed=False) == 0xabcd
    with pytest.raises(UnknownInstructionSemantics):
        _leaf('D10Z2', cpu.memory, bits=32)


@pytest.mark.parametrize('model', ['Q03UDV', 'L02'])
def test_dmov_uses_a_single_standard_z_index_and_checks_both_words(model):
    cpu = machine(model, {'M0': True, 'Z0': 2, 'Z1': 5, 'D12': 0x1234, 'D13': 0xabcd},
                  'LD M0', 'DMOV D10Z0 D20Z1')
    cpu.scan({})
    assert not cpu.gaps
    assert [cpu.memory['D25'], cpu.memory['D26']] == [0x1234, 0xabcd]


@pytest.mark.parametrize('model', ['FX5U', 'Q03UDV', 'L02'])
def test_indexed_latch_uses_the_cpu_bit_family_and_writes_concrete_addresses(model):
    cpu = machine(model, {'Z1': 2, 'L12': False, 'L10': True},
                  'LD M0', 'SET L10Z1', 'LD M1', 'RST L10Z1')
    for start, stop, output in [(True, False, True), (False, False, True), (False, True, False)]:
        cpu.scan({'inputs': {'M0': start, 'M1': stop}})
        assert not cpu.gaps
        assert cpu.memory['L12'] is output and cpu.memory['L10'] is True


def test_unreviewed_cpu_control_does_not_invalidate_static_base_of_indexed_operand():
    cpu = machine('R16NCCPU', {'M0': True, 'Z0': 3, 'M100': True}, 'LD M0', 'OUT M100Z0')
    cpu.scan({})
    assert any(g['reason'].startswith('cpu_control_form_') for g in cpu.gaps)
    assert cpu.memory['M100'] is True and not cpu.writes


def test_unavailable_nc_mov_never_reports_a_write_to_the_literal_base():
    cpu = machine('R16NCCPU', {'M0': True, 'Z0': 3, 'D100': 9}, 'LD M0', 'MOV K5 D100Z0')
    cpu.scan({})
    assert cpu.gaps and not cpu.writes
    if cpu.has_owner_store:
        assert cpu.memory['D100'] == 9
        assert cpu.gaps[0]['reason'] == 'cpu_control_form_unverified:MOV'
    else:
        assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:MOV'
        assert all(value is None for value in cpu.memory.values())


def test_fx_index_pair_write_preserves_the_next_z_register_and_indexed_group_wraps_octal():
    cpu = machine('FX3U', {'M0': True, 'Z1': 91, 'V0': 73}, 'LD M0', 'MOV K9 K1Y7Z0')
    cpu.write('Z0', 1, {}, bits=32)
    assert (cpu.memory['Z0'], cpu.memory['V0'], cpu.memory['Z1']) == (1, 0, 91)
    cpu.scan({})
    assert not cpu.gaps
    assert [cpu.memory[k] for k in ('Y10', 'Y11', 'Y12', 'Y13')] == [True, False, False, True]
    assert _leaf('K1Y7Z0', cpu.memory) == 9


@pytest.mark.parametrize('model', ['FX3U', 'FX5U'])
def test_indexed_timer_contact_and_elapsed_value_share_the_active_timer(model):
    cpu = machine(model, {'M0': True, 'Z0': 2, 'T2': 0, 'T2.contact': False},
                  'LD M0', 'OUT T0Z0 K1', 'LD T0Z0', 'OUT M1')
    cpu.scan({'timestamp_ms': 0})
    cpu.scan({'timestamp_ms': 100})
    assert not cpu.gaps
    assert (cpu.memory['T2'], cpu.memory['T2.contact'], cpu.memory['M1']) == (1, True, True)
    assert not any('T0Z0' in key for key in cpu.memory)


@pytest.mark.parametrize('model', ['Q03UDV', 'Q04UDV', 'L02', 'R04CPU'])
def test_explicit_double_z_address_needs_two_valid_words(model):
    cpu = machine(model, {'Z1': 2, 'Z2': 1})
    cpu.write('D10ZZ1', 17, {})
    assert cpu.memory['D65548'] == 17
    del cpu.memory['Z2']
    with pytest.raises(UnknownInstructionSemantics):
        cpu.write('D10ZZ1', 18, {})
    assert cpu.memory['D65548'] == 17


def test_long_index_uses_the_iqr_32_bit_register_without_enabling_fx5_data_indexing_by_lz():
    cpu = machine('R04CPU', {'LZ1': 41})
    cpu.write('LZ0', 100000, {}, bits=32)
    assert _leaf('LZ0', cpu.memory, bits=32, plc_model='R04CPU') == 100000
    assert cpu.memory['LZ1'] == 41
    cpu.write('D0LZ0', 32, {})
    assert cpu.memory['D100000'] == 32
    with pytest.raises(UnknownInstructionSemantics):
        _leaf('D0LZ0', {'LZ0': 1, 'D1': 2}, plc_model='FX5U')


def test_rejected_indexed_block_transfer_marks_the_effective_span_not_the_static_base():
    cpu = machine('FX3U', {'M0': True, 'M8024': False, 'Z0': 3, 'D10': 2, 'D11': 3, 'D12': 4,
                           **{f'D{i}': i for i in range(100, 107)}},
                  'LD M0', 'BMOV D10 D100Z0 K3')
    cpu.scan({})
    if not cpu.has_owner_store:
        assert [g['reason'] for g in cpu.gaps] == ['LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOV']
        assert not cpu.writes and all(value is None for value in cpu.memory.values())
        return
    assert not cpu.gaps
    assert [cpu.memory[f'D{i}'] for i in range(100, 107)] == [100, 101, 102, 2, 3, 4, 106]


@pytest.mark.parametrize('head', ['D10', 'D8Z0'])
def test_unknown_transfer_state_invalidates_both_candidates_and_can_recover(head):
    cpu = machine('FX3U', {'M0': True, 'Z0': 2, **{f'D{i}': i for i in range(9, 25)}},
                  'LD M0', f'BMOV {head} D20 K3')
    cpu.scan({})
    if not cpu.has_owner_store:
        assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOV'
        return
    assert {g['reason'] for g in cpu.gaps} == {'effect_state_not_established:BMOV'}
    assert {d for d, v in cpu.memory.items() if v is None} == {'D10', 'D11', 'D12', 'D20', 'D21', 'D22'}
    cpu.memory.update(M8024=False, D10=8, D11=7, D12=6)
    cpu.scan({})
    assert [cpu.memory['D' + str(i)] for i in range(20, 23)] == [8, 7, 6]


def test_fx_bare_register_aliases_use_the_same_memory_as_numbered_registers():
    cpu = machine('FX3U', {'M0': True, 'V': 4, 'D14': 7},
                  'LD M0', 'MOV K3 Z', 'MOV D10V D100Z', 'MOV D100Z00 D25')
    cpu.scan({})
    assert not cpu.gaps
    assert [cpu.memory[k] for k in ('Z0', 'V0', 'D103', 'D25')] == [3, 4, 7, 7]


def _inverse_transfer_installed(op):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    form = registry.resolve_form(op, cpu='FX3U')
    return bool(form and any(g.dimension == 'effects.range_copy' and
                             g.value.get('required_state') == {'M8024': True}
                             for g in form.spec.definition_facts))


@pytest.mark.parametrize('source', ['D10', 'D8Z0'])
def test_selector_is_resampled_between_copies_in_one_scan(source):
    cpu = machine('FX3U', {'M0': True, 'M8024': False, 'Z0': 2, 'D1': 3,
                           **{f'D{i}': i for i in range(9, 34)}},
                  'LD M0', 'BMOV D30 D20 K3', 'SET M8024', f'BMOV {source} D20 D1')
    cpu.scan({})
    if not cpu.has_owner_store:
        assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOV'
        return
    assert [cpu.memory[f'D{i}'] for i in range(19, 24)] == [19, 30, 31, 32, 23]
    if not _inverse_transfer_installed('BMOV'):
        assert {g['reason'] for g in cpu.gaps} == {'effect_state_not_established:BMOV'}
        assert all(cpu.memory[f'D{i}'] is None for i in range(10, 13))
        return
    assert not cpu.gaps
    assert [cpu.memory[f'D{i}'] for i in range(9, 14)] == [9, 30, 31, 32, 13]


def test_inverse_pulse_preserves_overlap_and_holds_the_second_scan():
    cpu = machine('FX3U', {'M0': True, 'M8024': True, 'D20': 4, 'Z0': 2,
                           **{f'D{i}': i for i in range(5, 12)}},
                  'LD M0', 'BMOVP D5Z0 D5 D20', previous_enables={'0.1': False})
    cpu.scan({})
    if not cpu.has_owner_store:
        assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOVP'
        return
    if not _inverse_transfer_installed('BMOVP'):
        assert {g['reason'] for g in cpu.gaps} == {'effect_state_not_established:BMOVP'}
        assert [cpu.memory[f'D{i}'] for i in range(5, 12)] == [5, 6, None, None, None, None, 11]
        return
    assert not cpu.gaps
    assert [cpu.memory[f'D{i}'] for i in range(5, 12)] == [5, 6, 5, 6, 7, 8, 11]
    cpu.memory.update(M8024=False, D5=35, D20=None, Z0=None)
    assert not cpu.scan({})['writes']
    assert cpu.memory['D5'] == 35 and not cpu.gaps


def test_ordinary_word_copy_does_not_claim_file_register_execution():
    cpu = machine('FX3U', {'M0': True, 'M8024': False, 'D5': 1, 'D6': 2, 'D999': 4, 'D1000': 9},
                  'LD M0', 'BMOV D5 D999 K2')
    cpu.scan({})
    if not cpu.has_owner_store:
        assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOV'
        return
    assert cpu.gaps[0]['reason'] == 'ordinary_D_region_required'
    assert cpu.memory['D999'] is cpu.memory['D1000'] is None


@pytest.mark.parametrize('address', ['M7999Z0', 'C199Z0', 'Z1Z0', 'D100ZZ0', 'D100LZ0'])
def test_invalid_fx_index_form_or_device_class_does_not_change_memory(address):
    cpu = machine('FX3U', {'Z0': 1, 'Z1': 0, 'LZ0': 1})
    with pytest.raises(UnknownInstructionSemantics):
        cpu.write(address, 1, {})
    assert not cpu.writes and address not in cpu.memory


@pytest.mark.parametrize('model,head,limit', [('FX3U', 'D8510Z0', 'D8511'), ('FX5U', 'D7998Z0', 'D7999')])
def test_double_word_overflow_does_not_partially_commit(model, head, limit):
    cpu = machine(model, {'Z0': 1, 'V0': 0, limit: 41})
    with pytest.raises(ValueError):
        cpu.write(head, 0x12345678, {}, bits=32)
    assert cpu.memory[limit] == 41 and not cpu.writes


def test_rebinding_an_index_does_not_consume_another_contacts_previous_state():
    cpu = machine('Q03UDV', {'Z0': 1, 'X1': True, 'X2': True}, 'LDP X0Z0', 'OUT M0',
                  previous_inputs={'X1': False, 'X2': True})
    assert cpu.scan({})['after']['M0'] is True
    assert cpu.scan({'inputs': {'Z0': 2}})['after']['M0'] is False
    assert not cpu.gaps


@pytest.mark.parametrize('model,op', [('FX3U', 'LDP'), ('FX3UC', 'LDF'), ('FX3G', 'LD'), ('FX2N', 'LD')])
def test_ineligible_basic_index_does_not_simulate_an_accepted_edge(model, op):
    cpu = machine(model, {'Z0': 1, 'X1': True}, op + ' X0Z0', 'OUT M0', previous_inputs={'X1': False})
    cpu.scan({})
    assert cpu.gaps[0]['reason'] == 'unsupported_basic_index:X0Z0'
    assert cpu.memory.get('M0') is not True


@pytest.mark.parametrize('model', ['FX5U', 'FX5S', 'Q03UDV', 'L02', 'L04HCPU', 'R04CPU',
                                   'R08PSFCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'])
@pytest.mark.parametrize('op', ['LDPI', 'LDFI', 'ANDPI', 'ANDFI', 'ORPI', 'ORFI'])
def test_inverted_edge_negates_the_event_before_combining_with_left_contact(model, op):
    prefix = [] if op.startswith('LD') else ['LD X1']
    cpu = machine(model, {'X1': op.startswith('AND')}, *prefix, op + ' X0', 'OUT M0',
                  previous_inputs={'X0': False})
    values = [cpu.scan({'inputs': {'X0': v}})['after']['M0'] for v in (False, True, True, False)]
    assert not cpu.gaps, cpu.gaps
    assert values == ([True, False, True, True] if op.endswith('PI') else [True, True, True, False])
    if prefix:
        assert cpu.scan({'inputs': {'X1': op.startswith('OR')}})['after']['M0'] is op.startswith('OR')


@pytest.mark.parametrize('op', ['LDP', 'LDF', 'LDPI', 'LDFI'])
def test_edge_history_is_local_to_each_contact_when_a_coil_changes_between_reads(op):
    cpu = machine('R04CPU', {'M0': False, 'X0': True}, op + ' M0', 'OUT M1',
                  'LD X0', 'OUT M0', op + ' M0', 'OUT M2', previous_inputs={'M0': False})
    cpu.scan({})
    actual = cpu.scan({'inputs': {'X0': False}})['after']
    assert not cpu.gaps
    assert actual['M1'] is (op in ('LDP', 'LDFI'))
    assert actual['M2'] is (op in ('LDF', 'LDPI'))


@pytest.mark.parametrize('model', ['FX3S', 'FX3G', 'FX3U', 'FX3UC', 'Q00J', 'Q03UDV', 'L02',
                                   'FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
@pytest.mark.parametrize('op', ['MEP', 'MEF'])
def test_result_pulse_tracks_the_combined_result_at_its_own_position(model, op):
    cpu = machine(model, {}, 'LD X0', 'AND X1', op, 'OUT M0', 'LD X1', 'INV', 'OUT M1',
                  previous_enables={'0.2': False})
    sequence = [(False, True), (True, True), (True, True), (True, False)]
    result = [cpu.scan({'inputs': {'X0': x, 'X1': y}})['after'] for x, y in sequence]
    assert not cpu.gaps, cpu.gaps
    assert [row['M0'] for row in result] == ([False, True, False, False] if op == 'MEP'
                                            else [False, False, False, True])
    assert [row['M1'] for row in result] == [False, False, False, True]


def test_edge_prerequisites_do_not_implicitly_complete_missing_evidence():
    for op in ('LDPI', 'LDFI'):
        cpu = machine('FX5U', {'X0': True}, op + ' X0', 'OUT M0')
        assert cpu.scan({})['after']['M0'] is None and cpu.gaps
    for op in ('MEP', 'MEF'):
        cpu = machine('FX3G', {'X0': True}, 'LD X0', op, 'OUT M0')
        assert cpu.scan({})['after']['M0'] is None and cpu.gaps
    for model, operation in [('FX3U', 'LDPI X0'), ('Q00', 'LDPI X0'), ('FX2N', 'MEP'), ('FX1S', 'MEF')]:
        cpu = machine(model, {'X0': True}, 'LD X0', operation, 'OUT M0',
                      previous_inputs={'X0': True}, previous_enables={'0.1': False})
        assert cpu.scan({})['after']['M0'] is None and cpu.gaps
    for settings, expected in (({}, True), ({'check_cpu_version': True}, None),
                               ({'cpu_version': '2.20'}, None), ({'cpu_version': '2.30'}, True)):
        cpu = machine('FX3U', {'X0': True}, 'LD X0', 'MEP', 'OUT M0', previous_enables={'0.1': False})
        cpu.execution_context.update(settings)
        assert cpu.scan({})['after']['M0'] is expected
        assert bool(cpu.constraint_violations) == (settings.get('cpu_version') == '2.20')
    for serial, expected in ((None, None), ('10101', None), ('10102', True)):
        cpu = machine('Q03UD', {'X0': True}, 'LDPI X0', 'OUT M0', previous_inputs={'X0': True})
        cpu.execution_context['cpu_serial_first_five'] = serial
        assert cpu.scan({})['after']['M0'] is expected


@pytest.mark.parametrize('cpu,last,capacity', [
    ('FX3S', 2999, 4), ('FX3G', 7999, 14), ('FX3GC', 7999, 14),
    ('FX3U', 7999, 14), ('FX3UC', 7999, 14),
])
def test_bmov_checks_the_configured_file_area_only_for_the_effective_destination(cpu, last, capacity):
    from plc.instruction_effects import check_point_memory_scope

    def scope(src, dst, blocks, count=1, inverse=False):
        op = {'scope_limits': {'memory': 'ordinary_D_word_regions_with_in_range_addresses'},
              'behavior': 'range_copy', 'source': 'D' if inverse else 'S', 'destination': 'S' if inverse else 'D',
              'required_state': {'M8024': inverse},
              'count': {'name': 'N', 'op': 'parameter', 'type': {'bits': 16, 'kind': 'int', 'signed': False}}}
        return check_point_memory_scope(op, {'S': f'D{src}', 'D': f'D{dst}', 'N': count}, plc_model=cpu,
                                        execution_context={'file_register_blocks': blocks})

    assert scope(1, last, 0) == {'file_register_blocks': 0}
    assert scope(1000, 0, None, count=3) is None
    assert scope(0, 1000, capacity, count=3, inverse=True) is None
    assert scope(1, 1500, 1) == {'file_register_blocks': 1}
    for source, target, n in ((1, 1000, 1), (1, 1499, 2), (1, 999, 2), (1000, 1000, 1)):
        with pytest.raises(UnknownInstructionSemantics, match='file_register_transfer_not_formalized'):
            scope(source, target, 1, count=n)
    with pytest.raises(UnknownInstructionSemantics, match='file_register_transfer_not_formalized'):
        scope(1000, 0, 1, inverse=True)
    for bad in (capacity + 1, False, None, -1, '0'):
        with pytest.raises(UnknownInstructionSemantics, match='ordinary_D_region_required'):
            scope(0, last, bad)
    with pytest.raises(UnknownInstructionSemantics, match='ordinary_D_region_required'):
        scope(0, last, 0, count=2)


def test_bmov_scan_uses_the_declared_ram_image_when_the_file_area_is_smaller():
    from plc.specification.behavior import normalize_execution_context
    from plc.instruction_definition import DefinitionError
    for bad in (-1, 15, True, '0', 0.0):
        with pytest.raises(DefinitionError):
            normalize_execution_context({'file_register_blocks': bad})
    for blocks in (0, 1):
        cpu = machine('FX3U', {'M0': True, 'M8024': False, 'D1000': 42, 'D1001': 45,
                               'D1500': 0, 'D1501': 0}, 'LD M0', 'BMOV D1000 D1500 K2')
        cpu.execution_context.update(normalize_execution_context({'file_register_blocks': blocks}))
        cpu.scan({})
        if not cpu.has_owner_store:
            assert cpu.gaps[0]['reason'] == 'LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED:BMOV'
            continue
        assert not cpu.gaps
        assert [cpu.memory[x] for x in ('D1500', 'D1501')] == [42, 45]
