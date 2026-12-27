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
