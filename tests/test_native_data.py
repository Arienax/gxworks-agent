# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Check the same LD syntax against independently reviewed series rules."""

import pytest

from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.scan_flow import _storage


GX3 = ('FX5U', 'FX5S', 'R00CPU', 'R16PCPU', 'R08PSFCPU', 'L04HCPU', 'MXR300-16', 'MXF100S-8')


def verify(cpu, line, reads, writes):
    op, *args = line.split()
    expected = set(reads.split()), set(writes.split())
    assert tuple(map(set, analyze_instruction_access(op, args, plc_model=cpu))) == expected
    assert scan_operand_access(op, args, cpu)[:2] == expected
    assert _storage(op, args, cpu)[:2] == expected


@pytest.mark.parametrize('cpu', ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3G', 'FX3U', 'FX3UC'))
def test_fx_search_keyword_follows_table_and_result_has_five_fields(cpu):
    verify(cpu, 'SER D0 D10 D20 K2', 'D0 D1 D10', 'D20 D21 D22 D23 D24')
    verify(cpu, 'DSERP D0 D10 D20 K2', 'D0 D1 D2 D3 D10 D11', 'D20 D21 D22 D23 D24 D25 D26 D27 D28 D29')
    verify(cpu, 'DMEANP D0 D10 K3', 'D0 D1 D2 D3 D4 D5', 'D10 D11')


def test_q_search_uses_second_operand_as_table_and_writes_two_words():
    verify('Q03UDV', 'DSERP D0 D10 D20 K2', 'D0 D1 D10 D11 D12 D13 SM702', 'D20 D21')


@pytest.mark.parametrize('cpu', ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3U'))
@pytest.mark.parametrize('op', ('SER', 'DSERP'))
def test_fx_search_result_digit_groups_follow_the_five_result_fields(cpu, op):
    verify(cpu, op + ' K1M10 K3 K1Y0 K2', ' '.join('M' + str(i) for i in range(10, 18)),
           ' '.join('Y' + format(i, 'o') for i in range(20)))


@pytest.mark.parametrize('cpu', ['FX3U', 'FX3UC'])
def test_fx_binary_sum_stores_all_64_bits(cpu):
    verify(cpu, 'DWSUM D0 D20 K3', 'D0 D1 D2 D3 D4 D5', 'D20 D21 D22 D23')
    verify(cpu, 'DWSUMP D0 D20 K3', 'D0 D1 D2 D3 D4 D5', 'D20 D21 D22 D23')


@pytest.mark.parametrize('op,args', [('DSER', 'D0 D10 D20 D30'), ('DWSUMP', 'D0 D20 D30'),
                                      ('DMEAN', 'D0 D20 D30')])
def test_fx3_double_count_uses_both_registers(op, args):
    reads, writes = analyze_instruction_access(op, args.split(), plc_model='FX3U')
    assert {'D30', 'D31'} <= set(reads)
    assert 'D32' not in reads
    sections = analyze_instruction_access_regions(op, args.split(), plc_model='FX3U')
    assert any(s.get('operand_index') == 0 and 'addresses' not in s for s in sections)


@pytest.mark.parametrize('cpu', GX3)
def test_gx3_unsigned_forms_and_zero_average(cpu):
    verify(cpu, 'DMEANP_U D0 D10 K3', 'D0 D1 D2 D3 D4 D5', 'D10 D11')
    verify(cpu, 'DWSUM_U D0 D10 K2', 'D0 D1 D2 D3', 'D10 D11 D12 D13')
    if not cpu.startswith('FX'):
        verify(cpu, 'DMEAN D0 D10 K0', '', '')


@pytest.mark.parametrize('cpu', ('FX3U', 'FX3UC', *GX3))
def test_packed_bytes_and_nibbles(cpu):
    verify(cpu, 'WTOBP D0 D10 K5', 'D0 D1 D2', 'D10 D11 D12 D13 D14')
    verify(cpu, 'BTOW D0 D10 K5', 'D0 D1 D2 D3 D4', 'D10 D11 D12')
    verify(cpu, 'DIS D0 D10 K3', 'D0', 'D10 D11 D12')
    verify(cpu, 'UNIP D0 D10 K3', 'D0 D1 D2', 'D10')
    for op in ('BTOWP', 'WTOB', 'DISP', 'UNI'):
        verify(cpu, op + ' D0 D10 K0', '', '')
    if cpu in ('R16PCPU', 'R08PSFCPU'):
        # SH-081266ENG-AF pp.560-561. The symbol row differs from SWAP.
        from plc.native_scope import native_exclusion
        from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
        for op in ('DSWAP', 'DSWAPP'):
            assert native_exclusion(op, cpu)['source']['pdf_pages'] == [561]
            assert registry.resolve_source_form(op, 1, cpu=cpu) is None
            assert not analyze_instruction_access(op, ['D0'], plc_model=cpu)[1]
    else:
        verify(cpu, 'DSWAP D0', 'D0 D1', 'D0 D1')
    verify(cpu, 'SWAPP D0', 'D0', 'D0')
    flags = 'M8022' if cpu.startswith('FX3') else 'SM700 SM8022' if cpu.startswith('FX5') else 'SM700'
    verify(cpu, 'SFL D0 K18', 'D0', 'D0 ' + flags)
    verify(cpu, 'SFRP D1 D2', 'D1 D2', 'D1 ' + flags)


@pytest.mark.parametrize('cpu,line', [
    ('FX2N', 'MEAN D0 D1 D2'), ('FX2C', 'DMEANP D0 D2 D4'),
    ('FXU', 'MEAN D0 D4 K65'), ('FX3G', 'DSER D0 D1 D8 K129'), ('FX3U', 'DWSUM D0 D2 K0'),
    ('FX5S', 'DMEANP_U D0 D2 K0'), ('FX5U', 'WSUM D0 D2 K0'), ('R04CPU', 'DIS D0 D2 K5'),
    ('L04HCPU', 'UNIP D0 D2 K5'), ('MXR300-16', 'UNI D0 D2 K5'), ('MXF100S-8', 'DIS D0 D2 K5')])
def test_documented_count_limits_do_not_depend_on_runtime_database(cpu, line):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed'
    assert result['findings'][0]['code'] == 'NATIVE_DATA_COUNT'
    assert result['findings'][0]['operand_index'] == len(args) - 1


@pytest.mark.parametrize('cpu', ('FXU', 'FX2C', 'FX2N', 'FX3U', 'FX3UC', 'FX5S', 'FX5U', 'R04CPU', 'L04HCPU'))
def test_turntable_counts_and_drive_contacts_are_not_all_outputs(cpu):
    verify(cpu, 'ROTC D0 K8 K2 M10', 'D0 D1 D2 M10 M11 M12', 'D0 M13 M14 M15 M16 M17')
    verify(cpu, 'STMR T0 K8 M10', 'T0', 'T0 M10 M11 M12 M13')


@pytest.mark.parametrize('cpu', ('FX0', 'FX0S', 'FX0N', 'FXU', 'FX2C', 'FX1S', 'FX1N', 'FX1NC', 'FX2N', 'FX2NC',
                                 'FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC', 'FX5UJ', 'FX5UC'))
def test_ramp_mode_and_scan_memory(cpu):
    newer = cpu.startswith('FX5')
    flag = ' SM8026' if newer else ' M8026' if cpu in ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3U', 'FX3UC') else ''
    verify(cpu, ('RAMPF' if newer else 'RAMP') + ' D1 D2 D10 K7',
           'D1 D2 D10 D11' + flag, 'D10 D11 ' + ('SM8029' if newer else 'M8029'))


@pytest.mark.parametrize('cpu', ('R04CPU', 'L04HCPU'))
def test_rampq_control_and_completion_share_an_operand(cpu):
    verify(cpu, 'RAMPQ D0 K9 D10 K3 M10', 'D0 D10 D11 M11', 'D10 D11 M10')
    verify(cpu, 'MTR X1 Y0 M0 K2', '', '')
    verify(cpu, 'STMR T0 K0 M2', 'T0', 'T0 M2 M3 M4 M5')


@pytest.mark.parametrize('cpu', ('FX2C', 'FX1N', 'FX2NC', 'FX3S', 'FX3UC', 'FX5UJ', 'R04CPU', 'L16HCPU'))
def test_input_matrix_reuses_physical_inputs_and_writes_all_columns(cpu):
    width = 8 if cpu.startswith('FX') else 16
    flags = ('SM8029' if cpu.startswith('FX5') else 'M8029') if width == 8 else ''
    verify(cpu, 'MTR X0 Y0 M0 K3', ' '.join('X' + format(i, 'o' if width == 8 else 'X') for i in range(width)),
           'Y0 Y1 Y2 ' + ' '.join('M' + str(i) for i in range(3 * width)) + ' ' + flags)


@pytest.mark.parametrize('cpu', ('FX1N', 'FX1S', 'FX2N', 'FX3G', 'FX3UC'))
def test_hour_meter_has_a_separate_seconds_word(cpu):
    verify(cpu, 'HOUR D1 D10 M6', 'D1 D10 D11', 'D10 D11 M6')
    verify(cpu, 'DHOUR D1 D10 M6', 'D1 D2 D10 D11 D12', 'D10 D11 D12 M6')


def test_clock_aliases_and_annunciators():
    verify('FX3U', 'DUTY K1 K3 M8334', 'D8334', 'M8334 D8334')
    verify('FX5S', 'DUTY K1 K3 SM421', 'SD8331', 'SM421 SM8331 SD8331')
    verify('FX5UC', 'DUTY K1 K3 SM8332', 'SD8332', 'SM422 SM8332 SD8332')
    verify('MXF100-8', 'DUTY K1 K3 SM420', '', 'SM420')
    verify('FX3UC', 'ANS T1 K3 S900', 'T1', 'T1 S900')
    verify('FX5U', 'ANS T1 K3 F90', 'T1', 'T1 F90')


@pytest.mark.parametrize('cpu,line,slot', [
    ('FX5U', 'ANS T10 K5 S900', 2), ('FX3U', 'ANS T0 K3 S810', 2), ('FX2C', 'STMR T200 K3 M2', 0),
    ('FX5U', 'STMR T10 K0 M0', 1), ('FX2N', 'RAMP D0 D1 D10 K0', 3), ('R04CPU', 'ROTC D0 K2 K2 M0', 2),
    ('L04HCPU', 'ROTC D0 K1 K1 M0', 1), ('FX5S', 'MTR X0 Y0 M1 K3', 2), ('FX3G', 'MTR X0 Y0 Y0 K4', 2),
    ('FX3UC', 'DUTY K1 K3 M8335', 2), ('MXR300-16', 'DUTY K1 K3 SM430', 2)])
def test_timing_operand_validation(cpu, line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed'
    assert result['findings'][0]['operand_index'] == slot


@pytest.mark.parametrize('cpu', ('FX5U', 'FX5UC', 'R04CPU', 'L04HCPU', 'Q03UDV', 'L02'))
def test_double_hour_meter_stops_before_fourth_word(cpu):
    verify(cpu, 'HOURM D0 D10 M7', 'D0 D10 D11', 'D10 D11 M7')
    verify(cpu, 'DHOURM D0 D10 M7', 'D0 D1 D10 D11 D12', 'D10 D11 D12 M7')


@pytest.mark.parametrize('cpu', ('FXU', 'FX2N', 'FX3U', 'FX5UJ', 'FX5UC', 'Q03UDV', 'Q02H', 'L02',
                                 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100S-8'))
def test_teaching_timer_uses_neighbour_for_measurement(cpu):
    verify(cpu, 'TTMR D10 K2', 'D11', 'D10 D11')
    if not cpu.startswith('FX'):
        verify(cpu, 'TTMR D10 K3', '', '')


@pytest.mark.parametrize('cpu', ('FX5S', 'FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100S-8'))
def test_search_extrema_differs_from_q_ser(cpu):
    verify(cpu, 'SERMM D0 D10 D20 K2', 'D0 D1 D10', 'D20 D21 D22 D23 D24')
    verify(cpu, 'DSERMMP D0 D10 D20 K2', 'D0 D1 D2 D3 D10 D11', 'D20 D21 D22 D23 D24 D25 D26 D27 D28 D29')
    if not cpu.startswith('FX'):
        verify(cpu, 'SERMM D0 D10 D20 K0', '', '')
    else:
        result = check_instruction_constraints('SERMM', {'$OPERANDS': ['D0', 'D10', 'D20', 'K0']},
                                               plc_model=cpu, language='ladder')
        assert result['status'] == 'failed'


@pytest.mark.parametrize('cpu', ['R04CPU', 'L04HCPU'])
def test_native_bit_test_destination_precedes_index(cpu):
    verify(cpu, 'DBON D0 M0 D5', 'D0 D1 D5', 'M0')
    verify(cpu, 'BONP D0 M0 D5', 'D0 D5', 'M0')
    result = check_instruction_constraints('DBON', {'$OPERANDS': ['D0', 'M0', 'K32']},
                                           plc_model=cpu, language='ladder',
                                           context={'cpu_version': 17, 'software_version': '1.020W'})
    assert result['status'] == 'failed'


@pytest.mark.parametrize('cpu,flag', [
    ('FX0N', 'M8161'), ('FX2C', 'M8161'), ('FX1N', 'M8161'), ('FX2NC', 'M8161'),
    ('FX3U', 'M8161'), ('FX5S', 'SM8161'), ('Q03UDV', 'SM772'), ('L02', 'SM772'),
    ('R04CPU', 'SM772'), ('L04HCPU', 'SM772')])
def test_checksum_uses_bytes_and_the_documented_selector(cpu, flag):
    args = ['D0', 'D20', 'K5']
    for mode in (0, 1, None):
        state = {flag: mode}
        read = {flag, 'D0', 'D1', 'D2'} | ({'D3', 'D4'} if mode != 0 else set())
        expect = read, {'D20', 'D21'}
        assert tuple(map(set, analyze_instruction_access('CCD', args, plc_model=cpu, device_state=state))) == expect
        assert _storage('CCD', args, cpu, device_state=state)[:2] == expect
    spans = analyze_instruction_access_regions('CCD', args, plc_model=cpu)
    assert {(s['condition']['equals'], s['resolved_count']) for s in spans if s.get('condition')} == {
        (False, 3), (True, 5)}


@pytest.mark.parametrize('cpu', ('FX0N', 'FXU', 'FX2C', 'FX1N', 'FX2N', 'FX3G', 'FX3U'))
def test_rs_controls_send_and_receive_storage_independently(cpu):
    args = 'D0 K5 D20 K3'.split()
    for state in (False, True):
        read = {'D0', 'D1', 'D2', 'M8161'} | ({'D3', 'D4'} if state else set())
        written = {'D20', 'D21'} | ({'D22'} if state else set())
        assert _storage('RS', args, cpu, device_state={'M8161': state})[:2] == (read, written)


def test_rs2_fx3_fixed_packing_fx5_port_configuration():
    args = 'D0 K5 D20 K3 K1'.split()
    verify('FX3U', 'RS2 ' + ' '.join(args), 'D0 D1 D2', 'D20 D21')
    verify('FX5U', 'RS2 ' + ' '.join(args), 'D0 D1 D2 D3 D4', 'D20 D21 D22')
    regions = analyze_instruction_access_regions('RS2', args, plc_model='FX5U', device_state={'SM8161': 0})
    variants = {(r['operand_index'], r['condition']['equals']): r['resolved_count'] for r in regions}
    assert variants == {(0, 16): 3, (0, 8): 5, (2, 16): 2, (2, 8): 3}
    assert all(r['requires'] == ['serial_data_bits:K1'] for r in regions)
    assert _storage('RS2', 'D0 K0 D20 K3 K1'.split(), 'FX3U')[:2] == (set(), {'D20', 'D21'})


@pytest.mark.parametrize('cpu,line,slot', [
    ('FX3S', 'RS2 D0 K3 D4 K5 K2', 4), ('FX3U', 'RS2 D0 K3 D4 K5 K0', 4),
    ('FX5S', 'RS2 D0 K3 D4 K5 K1', 4), ('FX5UC', 'RS2 D0 K3 D4 K5 K2', 4),
    ('FX3U', 'CCD D0 D4 K257', 2), ('FX5S', 'CCDP D0 D4 K0', 2),
    ('FX2NC', 'RS D10 K4096 D4010 K3905', 3), ('FX1N', 'RS D0 K257 D900 K10', 1)])
def test_native_serial_and_checksum_bounds(cpu, line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed'
    assert result['findings'][0]['operand_index'] == slot


def test_serial_lengths_are_not_borrowed_from_adjoining_family():
    from plc.native_bytes import operand_issue
    for cpu in ('FX2N', 'FX2NC', 'FX3U', 'FX3GC'):
        assert operand_issue('RS', 'D10 K4096 D4010 K3904'.split(), cpu) is None
        found = operand_issue('RS', 'D10 K4096 D4010 K3905'.split(), cpu)
        assert bool(found) == cpu.startswith('FX2')
    assert operand_issue('RS2', 'D0 K3 D10 K3 K2'.split(), 'FX5U') is None
    assert operand_issue('RS2', 'D0 K3 D10 K3 K0'.split(), 'FX3GC') is None
    verify('L04HCPU', 'CCD D0 D3 K0', '', '')


@pytest.mark.parametrize('points, expected', [('14', 'failed'), ('24', 'failed'), ('40', None), ('60', None),
                                               ('', 'unverified'), ('42', 'unverified')])
def test_fx3g_rs2_channel_two_depends_on_main_unit(points, expected):
    hardware = {'cpu_full_model': f'FX3G-{points}MT/ES'} if points else {}
    result = check_instruction_constraints('RS2', {'$OPERANDS': 'D1 K8 D20 K4 K2'.split()},
        plc_model='FX3G', language='ladder', context={'hardware_profile': hardware})
    limits = [f for f in result['findings'] if f.get('code') == 'RS2_MAIN_UNIT_POINTS']
    assert [f['status'] for f in limits] == ([expected] if expected else [])


def test_serial_port_control_and_illegal_operands():
    from plc.native_bytes import operand_issue
    for line, index in [('T0 K1 D0 K1 K1', 0), ('D20 K1 ST10 K4 K1', 2),
                        ('D20 K1 C100 K3 K2', 2), ('D0 K3 D4 K1 D30', 4)]:
        assert operand_issue('RS2', line.split(), 'FX5U')['operand_index'] == index
    args = 'D1 K5 D10 K3 K1'.split()
    for key, width, count in [('K1', 16, 3), ('K1', 8, 5), ('K2', 16, 5), ('K1', '16', 5)]:
        state = {'serial_data_bits': {key: width}}
        reads, writes = analyze_instruction_access('RS2', args, plc_model='FX5U', device_state=state)
        assert len(reads) == count and len(writes) == (2 if count == 3 else 3)
        assert _storage('RS2', args, 'FX5U', device_state=state)[:2] == (set(reads), set(writes))


@pytest.mark.parametrize('cpu', ('Q00J', 'Q02H', 'Q03UDV', 'L02'))
@pytest.mark.parametrize('op', ('E+', 'E-', 'E*', 'E/', 'E+P', 'E-P', 'E*P', 'E/P'))
def test_ql_saved_float_arithmetic_includes_high_words(cpu, op):
    verify(cpu, op + ' D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31')
    if op[1] in '+-':
        verify(cpu, op + ' D10 D20', 'D10 D11 D20 D21', 'D20 D21')


def test_ql_source_refinement_preserves_control_and_rotation_order():
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    for cpu in ('Q00J', 'Q03UDV', 'L02'):
        assert registry.resolve_source_form('CJ', 1, cpu=cpu).operands[0].role.value == 'control'
        assert registry.resolve_source_form('RORP', 2, cpu=cpu).native_operand_order == ('D', 'N')


@pytest.mark.parametrize('cpu', ('FX0', 'FX0N', 'FX1', 'FXU', 'FX2C', 'FX1N', 'FX2N', 'FX3S', 'FX3U', 'FX3UC'))
def test_classic_add_subtract_reads_the_mode_only_where_documented(cpu):
    flags = ' M8020 M8021 M8022'
    mode = ' M8023' if cpu in ('FXU', 'FX2C') else ''
    for op in ('ADD', 'SUB'):
        verify(cpu, op + ' D10 D20 D30', 'D10 D20', 'D30' + flags)
        verify(cpu, 'D' + op + ' D10 D20 D30', 'D10 D11 D20 D21' + mode, 'D30 D31' + flags)


@pytest.mark.parametrize('cpu', GX3)
def test_gx3_integer_and_real_storage_by_form(cpu):
    from plc.instruction_constraints import numeric_operand_type
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    fx = cpu.startswith('FX5')
    flags = ' SM700 SM8020 SM8021 SM8022' if fx else ''
    verify(cpu, '+ D10 D20', 'D10 D20', 'D20')
    verify(cpu, 'D-P_U D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31')
    verify(cpu, 'E+P D10 D20', 'D10 D11 D20 D21', 'D20 D21' + flags)
    verify(cpu, 'E/ D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31' + flags)
    verify(cpu, 'EMOVP D10 D20', 'D10 D11', 'D20 D21')
    if fx:
        verify(cpu, 'DEMOV D10 D20', 'D10 D11', 'D20 D21')
        verify(cpu, 'DESUBP D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31' + flags)
        verify(cpu, 'ADD D10 D20 D30', 'D10 D20', 'D30' + flags)
    else:
        verify(cpu, 'EDMOVP D10 D20', 'D10 D11 D12 D13', 'D20 D21 D22 D23')
        verify(cpu, 'ED- D10 D20', 'D10 D11 D12 D13 D20 D21 D22 D23', 'D20 D21 D22 D23')
        verify(cpu, 'ED*P D10 D20 D30', 'D10 D11 D12 D13 D20 D21 D22 D23', 'D30 D31 D32 D33')
    for op, bits in [('+_U', 16), ('D-P_U', 32)]:
        for n in (2, 3):
            scalar = numeric_operand_type(registry.resolve(op, cpu=cpu, operand_count=n), 0)
            assert scalar.bounds == (0, 2 ** bits - 1)


@pytest.mark.parametrize('cpu', ('FX2N', 'FX2NC', 'FX3G', 'FX3U'))
def test_classic_real_operands_and_result_are_register_pairs(cpu):
    for op in ('DEADD', 'DESUBP', 'DEMUL', 'DEDIVP'):
        flags = '' if cpu.startswith('FX2') and op in ('DEMUL', 'DEDIVP') else ' M8020 M8021 M8022'
        verify(cpu, op + ' D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31' + flags)


@pytest.mark.parametrize('cpu', ('L02', 'Q03UDV', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100S-8'))
def test_native_real_numeric_type_and_access_width_agree(cpu):
    from plc.instruction_constraints import numeric_operand_type
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    for form in ('E+', 'E-P', 'E*P', 'E/', 'EMOV'):
        for op, bits in [(form, 32), ('ED' + form[1:], 64)]:
            spec = registry.resolve(op, cpu=cpu, operand_count=2 if 'MOV' in op else 3)
            for i, p in enumerate(spec.operands):
                scalar = numeric_operand_type(spec, i)
                assert scalar.kind == 'real' and scalar.bits == p.word_count * 16 == bits


@pytest.mark.parametrize('cpu', GX3)
def test_gx3_literals_and_unsigned_limits_are_native_and_model_scoped(cpu):
    from plc.instruction_constraints import literal_operand_values
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from plc.ordered_source import build_instruction_ir
    from plc.core import PLCCore

    def check(line, reason=None):
        op, *args = line.split()
        result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
        if reason:
            assert result['status'] == 'failed' and result['findings'][0]['code'] == reason, result
            assert result['findings'][0]['operand_index'] == 0
        else:
            assert result['status'] != 'failed', result
        rows = [dict(op='LD', args=['M80']), dict(op=op, args=args)]
        ir = build_instruction_ir([dict(instructions=rows)], plc_model=cpu)
        valid = PLCCore().validate_project(ir)
        assert valid['valid'] is (reason is None), (line, valid)

    check('+_U K65535 D10')
    check('D+P_U K4294967295 D0 D10')
    check('+_U K-1 D10', 'NATIVE_INTEGER_RANGE')
    check('D+P_U K4294967296 D0 D10', 'NATIVE_INTEGER_RANGE')
    check('+ HFFFF D10')
    check('+ K32768 D10', 'NATIVE_INTEGER_RANGE')
    check('E+ E1.5 D10 D20')
    check('E+ K1 D10 D20', 'NATIVE_REAL_FORM')
    check('EMOV H10 D0', 'NATIVE_REAL_FORM')
    check('EMOV E1.5+60 D0', 'NATIVE_REAL_RANGE')
    check('EMOV E-0 D0', 'NATIVE_REAL_RANGE')
    spec = registry.resolve('EMOV', cpu=cpu)
    # The manual rounds the input to 2147484000, then it is represented in binary32.
    from struct import pack, unpack
    expected, = unpack('<f', pack('<f', 2147484000))
    assert literal_operand_values(spec, ['E2147483647', 'D0'], plc_model=cpu)['$0'] == expected
    if cpu.startswith('FX5'):
        check('DEADD K1 D0 D10')
        check('DEMOV K1 D0', 'NATIVE_REAL_FORM')
    else:
        check('EDMOV E1.5+60 D0')
        check('EDMOV E1.0+309 D0', 'NATIVE_REAL_RANGE')
        check('EDMOV E1000000000000000000000 D0', 'NATIVE_REAL_RANGE')
        check('EDMOV E1.0+21 D0')


@pytest.mark.parametrize('cpu', ('L02', 'Q03UDV'))
def test_ql_decimal_exponent_selection_and_real_only_operands(cpu):
    from plc.core import PLCCore
    from plc.ordered_source import build_instruction_ir
    for op, value, ok in [('EMOV', 'E1.5', True), ('EMOV', 'E1.5+60', False), ('E+', 'K1', False),
                          ('EDMOV', 'E1.5+60', True), ('ED*', 'HFFFF', False)]:
        args = [value, 'D0'] if op.endswith('MOV') else [value, 'D0', 'D10']
        rows = [dict(op='LD', args=['M80']), dict(op=op, args=args)]
        project = build_instruction_ir([dict(instructions=rows)], plc_model=cpu)
        result = PLCCore().validate_project(project)
        assert result['valid'] is ok, (op, value, result)



@pytest.mark.parametrize('cpu', ('FX1N', 'FX2N', 'FX3U', 'Q00J', 'Q03UDV', 'L02', *GX3))
@pytest.mark.parametrize('prefix', ('LD', 'AND', 'OR'))
def test_contact_storage_has_no_output_and_preserves_all_digits(cpu, prefix):
    verify(cpu, prefix + '<> D10 D20', 'D10 D20', '')
    verify(cpu, prefix + 'D>= D10 D20', 'D10 D11 D20 D21', '')
    verify(cpu, prefix + 'D= K2M0 D20', 'M0 M1 M2 M3 M4 M5 M6 M7 D20 D21', '')
    if cpu in GX3:
        verify(cpu, prefix + 'D<=_U D10 D20', 'D10 D11 D20 D21', '')
        from plc.instructions import condition_connector
        assert condition_connector(prefix + 'D<=_U') == prefix
        assert condition_connector(prefix + 'ED=_U') is None
    if cpu not in ('FX1N', 'FX2N', 'FX3U'):
        verify(cpu, prefix + 'E< D10 D20', 'D10 D11 D20 D21', '')
        if cpu != 'Q00J' and not cpu.startswith('FX5'):
            verify(cpu, prefix + 'ED= D10 D20', 'D10 D11 D12 D13 D20 D21 D22 D23', '')


def test_inapplicable_comparison_does_not_inherit_a_different_cpu_storage_contract():
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    for cpu, op in [('FX3U', 'LDED='), ('Q00J', 'ORED>'), ('FX5U', 'ANDED<>'), ('L02', 'LD>=_U')]:
        assert registry.resolve_source_form(op, 2, cpu=cpu) is None


def test_reading_a_saved_comparison_does_not_grant_a_call_in_a_new_language():
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    cpu, op = 'Q03UDV', 'ANDED='
    owner = registry.definition_header(op, cpu=cpu) or {}
    saved = registry.resolve_source_form(op, 2, cpu=cpu)
    assert [a.word_count for a in saved.operands] == [4, 4]
    if owner.get('call_admission_details', {}).get('interfaces') == ['fbd']:
        assert registry.resolve(op, cpu=cpu, operand_count=2) is None


@pytest.mark.parametrize('cpu,wrong,accepted', [
    ('Q03UDV', 'ADD', '+'), ('Q00J', 'DADDP', 'D+P'), ('L02', 'DEMOVP', 'EDMOVP'),
    ('FX5U', 'EDMOV', 'DEMOV'), ('FX5S', 'ECMP', 'DECMP'), ('FX5UJ', 'EADD', 'DEADD'),
    ('R04CPU', 'DADDP_U', 'D+P_U'), ('R08ENCPU', 'DEMOV', 'EDMOV'),
    ('L04HCPU', 'DEADD', 'E+'), ('L08HCPU', 'DECMPP', 'ECMPP'),
    ('MXR300-16', 'EDCMP', 'ED+'), ('MXF100-8', 'ECMP', 'E+'), ('MXF100S-8', 'DEADD', 'E+')])
def test_native_instruction_symbol_is_not_a_translated_heading(cpu, wrong, accepted):
    from plc.native_scope import native_exclusion
    assert native_exclusion(wrong, cpu)['code'] == 'PLC_NATIVE_CPU_UNAVAILABLE'
    assert native_exclusion(accepted, cpu) is None
    check = check_instruction_constraints(wrong, {'$OPERANDS': ['D10', 'D20', 'D30']},
                                          plc_model=cpu, language='ladder')
    assert check['status'] == 'failed'
    assert check['findings'][0]['source']['pdf_pages']


@pytest.mark.parametrize('cpu', ('FX1N', 'FX2NC', 'FX3S', 'FX3U', 'Q03UDV', 'L02',
                                 'FX5UJ', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8'))
def test_native_time_comparisons_read_hours_minutes_and_seconds_and_write_three_bits(cpu):
    verify(cpu, 'TCMP D0 D1 D2 D10 M20', 'D0 D1 D2 D10 D11 D12', 'M20 M21 M22')
    verify(cpu, 'TCMPP K23 K59 K59 D10 M20', 'D10 D11 D12', 'M20 M21 M22')
    if not cpu.startswith('MX'):
        verify(cpu, 'TZCPP D0 D10 D20 M30', 'D0 D1 D2 D10 D11 D12 D20 D21 D22', 'M30 M31 M32')
    for i, value in enumerate(('K24', 'K60', 'H3C', 'K12')):
        args = ['K23', 'K59', 'K59', 'D10', 'M20']
        args[i] = value
        result = check_instruction_constraints('TCMP', {'$OPERANDS': args}, plc_model=cpu, language='ladder')
        assert result['status'] == 'failed'
        problem = result['findings'][0]
        assert problem['code'] == 'NATIVE_COMPARISON_OPERAND'
        assert problem['operand_index'] == i and problem['source']['pdf_pages']


@pytest.mark.parametrize('cpu', ('FX2N', 'FX3G', 'FX3U', 'FX5U', 'Q03UDV', 'L02', 'R04CPU', 'L04HCPU'))
def test_real_comparison_writes_all_three_results_in_native_order(cpu):
    classic = cpu.startswith('FX')
    op = 'DECMP' if classic else 'ECMP'
    verify(cpu, op + ' D20 D0 M18', 'D20 D21 D0 D1', 'M18 M19 M20')
    if not classic:
        verify(cpu, 'EDZCPP D0 D10 D20 M15', 'D0 D1 D2 D3 D10 D11 D12 D13 D20 D21 D22 D23', 'M15 M16 M17')
    elif cpu != 'FX3G':
        verify(cpu, 'DEZCPP D0 D10 D20 M15', 'D0 D1 D10 D11 D20 D21', 'M15 M16 M17')
    result = check_instruction_constraints(op, {'$OPERANDS': ['D0', 'K10', 'M20']},
                                           plc_model=cpu, language='ladder')
    if classic:
        assert result['status'] != 'failed'
    else:
        assert result['findings'][0]['code'] == 'NATIVE_REAL_FORM'


@pytest.mark.parametrize('cpu', ('FX5U', 'R04CPU', 'L04HCPU'))
def test_gx3_unsigned_comparison_variants_stay_distinct_from_pulse_and_contacts(cpu):
    verify(cpu, 'DCMPP_U D10 D20 M10', 'D10 D11 D20 D21', 'M10 M11 M12')
    verify(cpu, 'ZCP_U D0 D10 D20 M15', 'D0 D10 D20', 'M15 M16 M17')
    for op, args in [('CMP_U', ['K-1', 'D20', 'M0']), ('ZCP', ['D0', 'D10', 'D20', 'C1'])]:
        result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
        assert result['status'] == 'failed' and result['findings'][0]['code'] in (
            'NATIVE_INTEGER_RANGE', 'NATIVE_COMPARISON_OPERAND')


@pytest.mark.parametrize('cpu', ('MXR300-16', 'MXF100-8', 'MXF100S-8'))
def test_mx_can_compare_contacts_and_clock_but_has_no_direct_binary_three_coil_form(cpu):
    from plc.native_scope import native_exclusion
    for op in ('CMP', 'DCMPP_U', 'DZCP', 'ZCPP_U', 'TZCPP'):
        assert native_exclusion(op, cpu)
    for op in ('LD=', 'LDD<_U', 'TCMPP', 'BKCMP='):
        assert native_exclusion(op, cpu) is None


@pytest.mark.parametrize('cpu,clamps', [('FX1N', False), ('FX2N', False), ('FX3U', True),
                                        ('Q03UDV', True), ('L02', True), ('FX5U', True),
                                        ('R04CPU', True), ('L04HCPU', True)])
def test_inverted_zcp_does_not_reorder_saved_limits_or_approve_new_source(cpu, clamps):
    from plc.ordered_source import build_instruction_ir, validate_ordered_rung
    from plc.core import PLCCore
    from plc.native_comparison import reversed_integer_band
    rows = [dict(op='LD', args=['M20']), dict(op='ZCP', args=['K120', 'K100', 'D4', 'M0'])]
    program = build_instruction_ir([dict(instructions=rows)], plc_model=cpu)
    assert PLCCore().validate_project(program)['valid']
    issue, = [f for f in program['analysis']['findings'] if f['code'] == 'SOURCE_REVERSED_COMPARISON_LIMITS']
    assert issue['severity'] == 'warning' and issue['source']['pdf_pages']
    assert (issue['lower'], issue['upper'], issue['effective_upper']) == (120, 100, 120 if clamps else None)
    with pytest.raises(ValueError, match='[Uu]pper bound|[Uu]nverified|not supported|unsupported'):
        validate_ordered_rung(dict(rung_id=1, ordered_instructions=rows), plc_model=cpu)
    assert reversed_integer_band('ZCP', ['HFFFF', 'K0', 'D4', 'M0'], cpu) is None
    if cpu in ('FX5U', 'R04CPU', 'L04HCPU'):
        assert reversed_integer_band('ZCP_U', ['HFFFF', 'K0', 'D4', 'M0'], cpu)['lower'] == 65535


@pytest.mark.parametrize('cpu', ('FX0N', 'FX1', 'FX1S', 'FXU', 'FX2C', 'FX2N', 'FX3U', 'Q03UDV', 'L02', *GX3))
def test_packed_decimal_conversion_read_and_write_two_words_per_double(cpu):
    mode = ' M8023' if cpu in ('FXU', 'FX2C') else ''
    status = ' SM754' if cpu in GX3 and not cpu.startswith('FX5') else ''
    verify(cpu, 'DBCD D10 D20', 'D10 D11' + mode, 'D20 D21')
    verify(cpu, 'DBIN D10 D20', 'D10 D11' + mode + status, 'D20 D21')
    verify(cpu, 'BIN D10 D20', 'D10' + status, 'D20')


@pytest.mark.parametrize('cpu', GX3)
def test_gx3_bcd_arithmetic_coincident_result_and_wide_result(cpu):
    verify(cpu, 'DB+P D10 D20', 'D10 D11 D20 D21', 'D20 D21')
    verify(cpu, 'DB- D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31')
    verify(cpu, 'B*P D10 D20 D30', 'D10 D20', 'D30 D31')
    verify(cpu, 'DB/ D10 D20 D30', 'D10 D11 D20 D21', 'D30 D31 D32 D33')


@pytest.mark.parametrize('cpu', ('Q03UDV', 'L02', *GX3[2:]))
def test_bcd_ascii_does_not_drop_last_characters_or_terminator(cpu):
    mode = '' if cpu in ('Q03UDV', 'L02') else ' SM705'
    verify(cpu, 'DDABCD D0 D20', 'D0 D1 D2 D3' + mode, 'D20 D21')
    verify(cpu, 'DHABINP D0 D20', 'D0 D1 D2 D3' + mode, 'D20 D21')
    verify(cpu, 'BCDDA D0 D20', 'D0 SM701' + mode, 'D20 D21 D22')
    verify(cpu, 'DBCDDAP D0 D20', 'D0 D1 SM701' + mode, 'D20 D21 D22 D23 D24')
    for state in (True, False):
        args = dict(plc_model=cpu, device_state={'SM705': False, 'SM701': state})
        _, writes = analyze_instruction_access('DBCDDA', ['D0', 'D20'], **args)
        assert set(writes) == {'D20', 'D21', 'D22', 'D23'} | (set() if state else {'D24'})
        assert scan_operand_access('DBCDDA', ['D0', 'D20'], cpu, device_state=args['device_state'])[1] == set(writes)


@pytest.mark.parametrize('cpu', ('FX3U', 'FX3UC', 'Q03UDV', 'L02', *GX3))
def test_decimal_ascii_sign_digits_and_last_high_byte(cpu):
    flag = 'M8091' if cpu.startswith('FX3') else 'SM701'
    variable = ' SM705' if cpu in GX3 else ''
    verify(cpu, 'DDABIN D0 D20', 'D0 D1 D2 D3 D4 D5' + variable, 'D20 D21')
    verify(cpu, 'DBINDA D0 D20', 'D0 D1 ' + flag + variable, 'D20 D21 D22 D23 D24 D25')
    verify(cpu, 'BINDA D0 D20', 'D0 ' + flag + variable, 'D20 D21 D22 D23')
    args = dict(plc_model=cpu, device_state={'SM705': False, flag: True})
    assert set(analyze_instruction_access('BINDA', ['D0', 'D20'], **args)[1]) == {'D20', 'D21', 'D22'}
    # The symbolic view contains just the unresolved branches.
    regions = analyze_instruction_access_regions('DBINDA', ['D0', 'D20'], plc_model=cpu,
                                                 device_state={'SM705': False})
    assert {(r['condition']['equals'], r['offset'], r['value_when_condition'])
            for r in regions if r.get('bit_offset') == 8} == {(True, 5, 32), (False, 5, 0)}
    assert not any(r.get('bit_offset') == 8 for r in
                   analyze_instruction_access_regions('DBINDA', ['D0', 'D20'], **args))
    if cpu in GX3:
        result = analyze_instruction_access_regions(
            'BINDA_U', ['D0', 'D20'], plc_model=cpu, device_state={'SM705': True})
        assert any(r.get('maximum_extent_only') and 'effective_ASCII_digits' in r['requires'] for r in result)


def test_ql_ascii_hex_conflicting_tail_stays_separate_from_decimal_tail():
    rows = analyze_instruction_access_regions('DBINHA', ['W0', 'W1F'], plc_model='L02')
    tails = [r for r in rows if r.get('candidate')]
    assert {r['offset'] for r in tails} == {2, 4}
    assert all('source_tail_offset_conflict' in r['requires'] for r in tails)
    assert {a for r in tails for a in r['addresses']} == {'W21', 'W23'}
    _, writes = analyze_instruction_access('DBINHA', ['W0', 'W1F'], plc_model='L02', device_state={'SM701': 1})
    assert set(writes) == {'W1F', 'W20', 'W21', 'W22'}


@pytest.mark.parametrize('cpu', ('Q03UDV', 'L02', *GX3[2:]))
def test_block_bcd_sizing_and_overlaps(cpu):
    verify(cpu, 'BKBIN D10 D20 K3', 'D10 D11 D12', 'D20 D21 D22')
    from plc.native_bcd import operand_issue
    assert operand_issue('BKBCDP', ['D10', 'D13', 'K3'], cpu) is None
    assert operand_issue('BKBCD', ['D10', 'D20', 'D50'], cpu) is None
    same = ['D10', 'D10', 'K3']
    result = check_instruction_constraints('BKBCD', {'$OPERANDS': same}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed' and 'NATIVE_BCD_BLOCK' in str(result)
    if cpu in GX3:
        assert operand_issue('BKBIN', ['D10', 'D12', 'K3'], cpu)['operand_index'] == 1
        assert operand_issue('BKBIN', ['D10', 'D12', 'K65536'], cpu)['operand_index'] == 2
        verify(cpu, 'BDSQRT D2 D4', 'D2 D3', 'D4 D5')


@pytest.mark.parametrize('cpu,op', [('FX1', 'BCDP'), ('FXU', 'BCDP'), ('Q03UDV', 'BCDDA'), ('L02', 'BCDDAP')])
def test_ld_call_visibility_does_not_strip_saved_physical_access(monkeypatch, cpu, op):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    original = registry.definition_header

    def header(mnemonic, **kwargs):
        if mnemonic == op and kwargs.get('cpu') == cpu:
            return {'call_admission_details': {'interfaces': ['st', 'fbd']}}
        return original(mnemonic, **kwargs)

    monkeypatch.setattr(registry, 'definition_header', header)
    assert registry.resolve(op, cpu=cpu, operand_count=2) is None
    assert registry.resolve_source_form(op, 3, cpu=cpu) is None
    assert registry.resolve_source_form(op, 2, cpu=cpu).write_indexes == (1,)
    if cpu.startswith('FX'):
        verify(cpu, op + ' D10 D20', 'D10', 'D20')
    else:
        verify(cpu, op + ' D10 D20', 'D10 SM701', 'D20 D21 D22')
        regions = analyze_instruction_access_regions(op, ['D10', 'D20'], plc_model=cpu)
        assert any(r.get('addresses') == ['D22'] and r['condition']['device'] == 'SM701' for r in regions)
    assert registry.resolve(op, cpu=cpu, operand_count=2) is None


@pytest.mark.parametrize('cpu', GX3)
def test_integer_and_real_conversions_are_asymmetric(cpu):
    verify(cpu, 'UINT2FLT D0 D20', 'D0', 'D20 D21')
    verify(cpu, 'INT2UDINTP D0 D20', 'D0', 'D20 D21')
    verify(cpu, 'UDINT2INT D0 D20', 'D0 D1', 'D20')
    flags = ' SM700 SM8020 SM8021 SM8022' if cpu.startswith('FX5') else ''
    verify(cpu, 'FLT2UINTP D0 D20', 'D0 D1', 'D20' + flags)
    verify(cpu, 'FLT2UDINT D0 D20', 'D0 D1', 'D20 D21' + flags)
    if not cpu.startswith('FX5'):
        verify(cpu, 'UINT2DBLP D0 D20', 'D0', 'D20 D21 D22 D23')
        verify(cpu, 'DBL2FLT D0 D20', 'D0 D1 D2 D3', 'D20 D21')
        verify(cpu, 'DBL2INTP D0 D20', 'D0 D1 D2 D3', 'D20')


def test_conversion_contracts_do_not_extrapolate_to_gx2_or_fx5_double():
    from plc.gx3_conversion import qualified
    for model in ('Q03UDV', 'L02', 'FX3U', 'R99UNKNOWN'):
        assert not qualified('UINT2FLT', model)
    assert not qualified('DBL2INT', 'FX5U')
    assert not qualified('INT2INT', 'R04CPU')
    assert not qualified('INT2FLTPP', 'R04CPU')


@pytest.mark.parametrize('cpu', ['Q03UD', 'L02', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_up_down_both_phases_and_counter_storage(cpu):
    for op in ('UDCNT1', 'UDCNT2'):
        verify(cpu, f'{op} XF C4 D24', 'XF X10 C4 D24', 'C4')
        verify(cpu, f'{op} X0 C5 K-32768', 'X0 X1 C5', 'C5')


def test_measurement_current_value_and_ring_counter_are_not_one_layout():
    from plc.native_scope import native_requirement
    for op in ('ICPLSRD1', 'ICPLSRD1P', 'ICPLSRD2', 'ICPLSRD2P'):
        verify('L02', f'{op} D20', '', 'D20 D21')
    for cpu in ('FX3U', 'FX3UC'):
        verify(cpu, 'DHCMOV C235 D10 K1', 'C235', 'C235 D10 D11')
        verify(cpu, 'DHCMOV C255 R10 K0', 'C255', 'R10 R11')
        verify(cpu, 'DHCMOV D8099 D40 H1', 'D8099', 'D8099 D40 D41')
        verify(cpu, 'DHCMOV D8398 D50 K1', 'D8398 D8399', 'D8398 D8399 D50 D51')
        verify(cpu, 'DHSCT D20 K2 C235 Y10 K3', 'D20 D21 D22 D23 D24 D25 C235 D8138',
               'Y10 Y11 Y12 D8138 M8138')
        verify(cpu, 'DHSCT R0 K1 C236 M20 K2', 'R0 R1 R2 C236 D8138', 'M20 M21 D8138 M8138')
    for device in ('C235', 'D8099', 'D8398'):
        args = [device, 'D20', 'K1']
        assert not native_requirement('DHCMOV', 'FX3UC', {}, operands=args)
        for version in ('2.10', '2.20'):
            issue = native_requirement('DHCMOV', 'FX3UC', {'cpu_version': version}, operands=args)
            assert bool(issue) == (device != 'C235' and version == '2.10')


def test_high_speed_move_selector_has_a_model_specific_clear_scope():
    verify('FX5U', 'DHCMOV D0 D10 K1', 'D0 D1', 'D10 D11')
    verify('MXF100-8', 'DHCMOVP D0 D10 K1', 'D0 D1', 'D0 D1 D10 D11')
    for cpu in ('FX5UC', 'MXF100-8'):
        verify(cpu, 'DHCMOVP M0 M3 K0', 'M0', 'M3')
        verify(cpu, 'DHCMOV D0 D2 K0', 'D0 D1', 'D2 D3')
    parts = analyze_instruction_access_regions('DHCMOV', ['SD4500', 'D0', 'D20'], plc_model='FX5U')
    assert set(parts[0]['requires']) == {'high_speed_counter_current_value', 'clear_flag'}


@pytest.mark.parametrize('cpu,line,slot', [
    ('FX3U', 'DHSCT D0 K129 C235 Y10 K2', 1), ('FX3UC', 'DHSCT D0 K2 C234 M10 K2', 2),
    ('FX3U', 'DHSCT D0 K2 C255 Y13 K2', 3), ('FX3U', 'DHSCT R32767 K2 C255 Y10 K2', 0),
    ('FX3U', 'DHCMOV D0 D20 K0', 0), ('FX3UC', 'DHCMOV D8099 D20 D1', 2),
    ('Q03UD', 'UDCNT1 M0 C0 D0', 0), ('L04HCPU', 'UDCNT1 X0 D1 K0', 1),
    ('R04CPU', 'UDCNT2 X0 C1 K32768', 2), ('MXF100-8', 'DHCMOV D4 D2 K2', 2)])
def test_counter_operands_and_table_extent(cpu, line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed'
    assert any(f['operand_index'] == slot for f in result['findings'] if 'operand_index' in f)
