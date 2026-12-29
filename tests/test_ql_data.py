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


@pytest.mark.parametrize('cpu', ['Q00J', 'Q02H', 'Q03UDV', 'Q12PRH', 'L02'])
def test_search_sums_clocks_and_controls(cpu):
    verify(cpu, 'DSERP D0 D10 D30 K3', 'D0 D1 D10 D11 D12 D13 D14 D15 SM702', 'D30 D31')
    verify(cpu, 'SER D0 D10 D30 K-1', '', '')
    verify(cpu, 'SER D0 D10 D30 K0', '', '')
    verify(cpu, 'WSUM D0 D20 K3', 'D0 D1 D2', 'D20 D21')
    verify(cpu, 'DWSUMP D0 D20 K3', 'D0 D1 D2 D3 D4 D5', 'D20 D21 D22 D23')
    verify(cpu, 'HOUR D0 D100', 'D0 D1', 'D100 D101 D102')
    verify(cpu, 'DUTY K1 K3 SM420', '', 'SM420')
    verify(cpu, 'LIMIT D0 D10 D12 D14', 'D0 D10 D12', 'D14')
    verify(cpu, 'BAND D0 D10 D12 D14', 'D0 D10 D12', 'D14')
    verify(cpu, 'DZONEP D0 D10 D12 D14', 'D0 D1 D10 D11 D12 D13', 'D14 D15')
    verify(cpu, 'SFL K2M0 K3', 'M0 M1 M2 M3 M4 M5 M6 M7', 'M0 M1 M2 M3 M4 M5 M6 M7 SM700')


@pytest.mark.parametrize('cpu', ['Q00', 'Q03UDV', 'L26-BT'])
def test_nibbles_and_byte_packing(cpu):
    verify(cpu, 'DIS D0 D10 K3', 'D0', 'D10 D11 D12')
    verify(cpu, 'UNIP D0 D10 K4', 'D0 D1 D2 D3', 'D10')
    verify(cpu, 'WTOB D0 D10 K5', 'D0 D1 D2', 'D10 D11 D12 D13 D14')
    verify(cpu, 'BTOWP D0 D10 K5', 'D0 D1 D2 D3 D4', 'D10 D11 D12')
    verify(cpu, 'WTOBP D0 D10 K4', 'D0 D1', 'D10 D11 D12 D13')
    for op in ('WTOB', 'BTOWP', 'UNI', 'DISP'):
        verify(cpu, f'{op} D0 D10 K0', '', '')
    for op in ('WTOB', 'BTOW'):
        regions = analyze_instruction_access_regions(op, ['D0', 'D10', 'D30'], plc_model=cpu)
        assert len(regions) == 2 and all('addresses' not in r for r in regions)
        assert {r['count']['op'] for r in regions} == {'div', 'parameter'}


@pytest.mark.parametrize('cpu', ['Q03UDV', 'Q13UDPV', 'L02'])
def test_operands_with_implicit_flags_and_lengths(cpu):
    verify(cpu, 'SMOV D0 K2 K1 D10 K3', 'D0 D10 SM719', 'D10')
    verify(cpu, 'CCD D0 D10 K3', 'D0 D1 D2 SM772', 'D10 D11')
    verify(cpu, 'LOG10DP D0 D10', 'D0 D1 D2 D3', 'D10 D11 D12 D13')
    verify(cpu, 'DSCL D0 D10 D30', 'D0 D1 D10 D11 SM750', 'D30 D31')
    verify(cpu, 'FDEL D0 D10 K2', 'D10', 'D0 D10')
    verify(cpu, 'FINSP D0 D10 K2', 'D0 D10', 'D10')
    for op in ('FDEL', 'FINS'):
        reg, = analyze_instruction_access_regions(op, ['D0', 'D10', 'K2'], plc_model=cpu)
        assert reg['operand_index'] == 1 and reg['requires'] == ['table_count_at_head', 'position_in_table']
    reg, = analyze_instruction_access_regions('DSCL2P', ['D0', 'D10', 'D30'], plc_model=cpu)
    assert (reg['header_words'], reg['words_per_pair'], reg['coordinate_order']) == (2, 4, 'all_x_then_all_y')


@pytest.mark.parametrize('cpu,count,stride', [('Q00J', 10, 15), ('Q06PH', 16, 18), ('Q12PRH', 16, 18),
                                              ('Q03UDV', 20, 20), ('L02', 20, 20)])
def test_z_stack_saves_only_the_model_registers(cpu, count, stride):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    affected = 'D60 ' + ' '.join(f'Z{i}' for i in range(count))
    for op in ('ZPUSH', 'ZPUSHP', 'ZPOP', 'ZPOPP'):
        saving = op.startswith('ZPUSH')
        spec = registry.resolve(op, cpu=cpu, operand_count=1)
        assert spec.execution_form == ('pulse' if op in ('ZPUSHP', 'ZPOPP') else 'continuous')
        verify(cpu, op + ' D60', affected if saving else 'D60', 'D60' if saving else affected)
        frame, = analyze_instruction_access_regions(op, ['D60'], plc_model=cpu)
        assert frame['stride_words'] == stride and frame['payload_words'] == count
        assert frame['frame_access'] == ('write' if saving else 'read')
        assert 'device_value:save_count_before' in frame['requires']


def test_matrix_uses_one_physical_bank_and_each_rows_own_memory():
    cpu = 'Q03UDV'
    verify(cpu, 'MTR X10 Y20 M32 K3', ' '.join(f'X{i:X}' for i in range(16, 32)),
           'Y20 Y21 Y22 ' + ' '.join(f'M{i}' for i in range(32, 80)))
    verify(cpu, 'MTR X10 Y20 M33 K3', '', '')
    verify(cpu, 'MTR X10 Y20 M32 K1', '', '')


@pytest.mark.parametrize('cpu', ['Q00J', 'Q02H', 'Q03UDV', 'L02'])
def test_eval_supports_device_or_quoted_character_input(cpu):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from plc.validation import _validate_source_operand_types, PLCJsonValidationError
    verify(cpu, 'EVAL D0 D10', 'D0', 'D10 D11')
    spec = registry.resolve('EVAL', cpu=cpu, operand_count=2)
    for src in ('D0', '"1.25"'):
        _validate_source_operand_types(spec, [src, 'D10'], 'EVAL', cpu)
    for src in ('K1', 'M0', 'Z0'):
        with pytest.raises(PLCJsonValidationError):
            _validate_source_operand_types(spec, [src, 'D10'], 'EVAL', cpu)


@pytest.mark.parametrize('line,slot', [
    ('HOUR K86400 D40', 0), ('CCD D0 D4 K0', 2), ('CCDP D0 D4 K257', 2), ('UNI D0 D4 K5', 2),
    ('FDELP D0 D4 K0', 2), ('DUTY K0 K1 SM425', 2), ('DUTY K-1 K1 SM420', 0), ('MTR M0 Y20 M32 K3', 0),
])
def test_operation_specific_operand_rules(line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model='Q03UDV', language='ladder',
                                           context={'cpu_serial_first_five': 20211})
    assert result['status'] == 'failed'
    assert result['findings'][0]['operand_index'] == slot


@pytest.mark.parametrize('line', ['SFL(TRUE,3,D8);', 'WTOB(TRUE,D0,5,D10);',
                                  'SER(TRUE,D0,D20,5,D40);', 'WSUM(TRUE,D0,5,D10);'])
def test_ld_destination_does_not_override_structured_argument_order(line):
    from plc.st_validation import inspect_st_program
    result = inspect_st_program(line, plc_model='Q03UDV')
    codes = {f['code'] for f in result['findings']}
    assert not codes.intersection({'ST_OPERAND', 'ST_WRITE_TARGET'})
    assert result['status'] == 'unverified' and 'ST_CALL_COVERAGE' in codes
