# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""SH-080809ENG-X pp.344-350, 448-455, 510-515, 860-869."""
import pytest

from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.scan_flow import _storage


def verify(cpu, command, reads, writes):
    op, *args = command.split()
    expected = set(reads.split()), set(writes.split())
    assert tuple(map(set, analyze_instruction_access(op, args, plc_model=cpu))) == expected
    assert scan_operand_access(op, args, cpu)[:2] == expected
    assert _storage(op, args, cpu)[:2] == expected


@pytest.mark.parametrize('cpu', ['Q02H', 'Q03UDV', 'Q00UJ', 'Q06PH', 'L02', 'L26-BT'])
def test_mixed_word_and_bit_components(cpu):
    verify(cpu, 'ROTC D0 K10 K2 M4', 'D0 D1 D2 M4 M5 M6', 'D0 M7 M8 M9 M10 M11')
    verify(cpu, 'RAMP K1 D9 D5 K6 M2', 'D9 D5 D6 M3', 'D5 D6 M2')
    verify(cpu, 'STMR T0 K20 M2', 'T0', 'T0 M2 M3 M4 M5')
    verify(cpu, 'RAMP K1 K20 D5 K0 M2', '', '')


@pytest.mark.parametrize('cpu', ['Q00J', 'Q02H', 'Q03UDV', 'Q12PRH', 'L02'])
@pytest.mark.parametrize('op', ['SORT', 'DSORT'])
def test_in_place_sort_reads_direction_and_updates_both_work_registers(cpu, op):
    words = 'D0 D1 D2' + (' D3 D4 D5' if op == 'DSORT' else '') + ' D20 D21'
    verify(cpu, op + ' D0 K3 K1 M4 D20', words + ' SM703', words + ' M4')
    symbolic = analyze_instruction_access_regions(op, ['D0', 'D8', 'K1', 'M4', 'D20'], plc_model=cpu)
    assert len(symbolic) == 1 and symbolic[0]['operand_index'] == 0
    assert 'addresses' not in symbolic[0] and symbolic[0]['access'] == 'read_write'


@pytest.mark.parametrize('op', ['MEAN', 'DMEAN', 'MEANP', 'DMEANP'])
@pytest.mark.parametrize('cpu', ['L02', 'Q00U', 'Q03UDV', 'Q03UD'])
def test_mean_reads_n_elements_and_zero_is_no_op(cpu, op):
    verify(cpu, op + ' D0 D10 K3', 'D0 D1 D2 D3 D4 D5' if op.startswith('D') else 'D0 D1 D2',
           'D10 D11' if op.startswith('D') else 'D10')
    verify(cpu, op + ' D0 D10 K0', '', '')


@pytest.mark.parametrize('op', ['FROM', 'FROMP', 'DFRO', 'DFROP', 'TO', 'TOP', 'DTO', 'DTOP'])
@pytest.mark.parametrize('cpu', ['Q00J', 'Q12PH', 'Q03UDV', 'L06'])
def test_table_transfers_and_dynamic_n3(cpu, op):
    read = 'F' in op
    data = 'D20 D21 D22' + (' D23 D24 D25' if op.startswith('D') else '')
    verify(cpu, op + ' H10 K2 D20 K3', '' if read else data, data if read else '')
    if not read:
        verify(cpu, op + ' H10 K2 K42 K3', '', '')
    regions = analyze_instruction_access_regions(op, 'H10 K2 D20 D4'.split(), plc_model=cpu)
    assert len(regions) == 1 and regions[0]['operand_index'] == 2 and 'addresses' not in regions[0]
    assert 'parameter_value:n3' in (s.lower() for s in regions[0]['requires'])


@pytest.mark.parametrize('cpu,line,slot', [
    ('Q03UDV', 'ROTC D0 K1 K0 M0', 1),
    ('L02', 'ROTC D0 K10 K10 M0', 2),
    ('Q02H', 'RAMP K0 K2 K4M0 K2 M100', 2),
    ('Q00U', 'MEANP D0 D10 K32768', 2),
    ('L02', 'DSORT D0 K3 K0 M4 D20', 2),
    ('Q00J', 'SORT D1 K3 K1 M4 D0', 4),
    ('Q12H', 'DSORT D0 K3 K1 M4 D5', 4),
    ('Q00', 'DTO H3E0 K0 D0 K161', 3),
    ('Q03UDV', 'FROMP H3E1 K0 D0 K14337', 3),
    ('Q03UDV', 'DFRO K992 K0 D0 K7169', 3),
])
def test_documented_literal_failures(cpu, line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder',
                                           context={'cpu_serial_first_five': 20211})
    assert result['status'] == 'failed'
    assert result['findings'][0]['code'] == 'QL_DATA_OPERAND'
    assert result['findings'][0]['operand_index'] == slot


def test_model_and_target_limits_do_not_escape_their_panels():
    from plc.ql_data import data_issue
    for cpu, line in [('FX3U', 'SORT D1 K3 K1 M4 D0'), ('L02', 'DSORT D0 K3 K1 M4 D7'),
                      ('Q00', 'DTO H20 K0 D0 K161'), ('Q00', 'DTO H3E0 K0 D0 K160'),
                      ('Q02H', 'RAMP K0 K2 K8M0 K2 M100'), ('Q00U', 'DMEANP D0 D10 K0'),
                      ('Q12PH', 'ROTC D0 K10 K9 M0'), ('Q03UDV', 'DFRO K992 K0 D0 K7168')]:
        op, *args = line.split()
        assert data_issue(op, args, cpu) is None
