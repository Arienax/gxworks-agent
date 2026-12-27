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
