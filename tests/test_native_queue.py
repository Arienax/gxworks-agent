# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Manual table heads are not interchangeable with the data read into or out of a table."""

import pytest

from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.native_queue import ladder_roles, st_roles
from plc.scan_flow import _storage
from plc.st_validation import inspect_st_program


def access(cpu, line, reads, writes, **state):
    op, *args = line.split()
    expected = set(reads.split()), set(writes.split())
    assert tuple(map(set, analyze_instruction_access(op, args, plc_model=cpu, device_state=state))) == expected
    assert scan_operand_access(op, args, cpu, device_state=state)[:2] == expected
    assert _storage(op, args, cpu, device_state=state)[:2] == expected
    return analyze_instruction_access_regions(op, args, plc_model=cpu, device_state=state)


@pytest.mark.parametrize('cpu', ['FXU', 'FX2C', 'FX1S', 'FX1N', 'FX1NC', 'FX2N', 'FX2NC',
                                 'FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC', 'FX5U'])
def test_fx_pointer_and_shift_flags(cpu):
    z, c = ('', '') if cpu.startswith('FX5') else ('M8020', 'M8022')
    reg, = access(cpu, 'SFWR D0 D10 K5', 'D0 D10', 'D10 ' + c)
    assert reg['length_including_pointer'] == 'K5' and reg['first_data_offset'] == 1
    reg, = access(cpu, 'SFRDP D10 D0 K5', 'D10', 'D0 D10 ' + z)
    assert reg['operand_index'] == 0 and reg['size_delta'] == -1
    assert access(cpu, 'SFWRP D0 D10 K5', 'D0 D10', 'D10 D13 ' + c, D10=2) == []


@pytest.mark.parametrize('cpu', ['FX3U', 'FX3UC', 'FX5S', 'FX5UJ', 'FX5U', 'FX5UC'])
def test_fx_pop_pointer_and_pulse_are_not_q_fpop(cpu):
    zero = 'SM8020' if cpu.startswith('FX5') else 'M8020'
    for op in ('POP', 'POPP'):
        reg, = access(cpu, op + ' D10 D0 K5', 'D10', 'D0 D10 ' + zero)
        assert reg['access'] == 'read'
        assert not access(cpu, op + ' D10 D0 K5', 'D10 D12', 'D0 D10 ' + zero, D10=2)
        spec = registry.resolve_source_form(op, 3, cpu=cpu)
        assert spec.execution_form == ('pulse' if op == 'POPP' else 'continuous')


@pytest.mark.parametrize('cpu', ['Q00J', 'Q03UDV', 'L02', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_table_at_second_operand_for_non_fx(cpu):
    for p in ('', 'P'):
        access(cpu, f'FIFW{p} D0 D10', 'D0 D10', 'D10')
        access(cpu, f'FIFR{p} D0 D10', 'D10', 'D0 D10')
        access(cpu, f'FPOP{p} D0 D10', 'D10', 'D0 D10')
        assert not access(cpu, f'FPOP{p} D0 D10', 'D10 D12', 'D0 D10 D12', D10=2)
        assert not access(cpu, f'FIFW{p} D0 D10', 'D0 D10', 'D10 D13', D10=2)
        assert not access(cpu, f'FIFR{p} D0 D10', 'D10 D11 D12', 'D0 D10 D11 D12', D10=2)


@pytest.mark.parametrize('cpu', ['FX3U', 'FX5U', 'Q03UDV', 'L02', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_deletion_returns_word_in_first_operand_and_insertion_reads_it(cpu):
    for p in ('', 'P'):
        reg, = access(cpu, f'FDEL{p} D0 D10 K2', 'D10', 'D0 D10')
        assert reg['position'] == 'K2' and reg['size_delta'] == -1
        assert not access(cpu, f'FDEL{p} D0 D10 K2', 'D10 D12 D13', 'D0 D10 D12 D13', D10=3)
        assert not access(cpu, f'FINS{p} D0 D10 D20', 'D0 D10 D12 D13 D20', 'D10 D12 D13 D14', D10=3, D20=2)
        pending, = access(cpu, f'FINS{p} D0 D10 D20', 'D0 D10 D20', 'D10', D10=3)
        assert 'position_in_table' in pending['requires']


@pytest.mark.parametrize('cpu,line,slot', [
    ('FX3U', 'SFWR D0 D10 K513', 2), ('FX3U', 'SFRD D8511 D0 K2', 0),
    ('FX5U', 'FDEL K2 D10 K2', 0), ('FX5U', 'POP D10 D0 K1', 2),
    ('R04CPU', 'FIFR K0 D20', 0), ('L04HCPU', 'FINS D0 D100 K0', 2),
    ('R04CPU', 'FINS K0 D20 K3', 0), ('Q03UDV', 'FINSP K2 D20 K3', 0),
    ('MXR300-16', 'FIFW K0 D100', 0),
    ('Q03UDV', 'FPOP D0 K55', 1), ('MXF100-8', 'FDEL D0 D10 K0', 2)])
def test_table_invalid_operands(cpu, line, slot):
    op, *args = line.split()
    result = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=cpu, language='ladder')
    assert result['status'] == 'failed'
    assert result['findings'][0]['operand_index'] == slot


@pytest.mark.parametrize('op,n', [('FDEL', 1), ('FINSP', 1), ('POP', 32768), ('POPP', 32768)])
def test_fx5_disagreement_is_not_a_verified_range(op, n):
    result = check_instruction_constraints(op, {'$OPERANDS': ['D0', 'D10', f'K{n}']},
                                           plc_model='FX5U', language='ladder')
    assert result['status'] == 'unverified'
    assert any(x['code'] == 'PLC_TABLE_LIMIT_CONFLICT' for x in result['findings'])


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_st_order_and_omitted_enable(cpu):
    source = 'M10 := FDEL(M0,D1,2,D100); M11 := FINSP(D2,2,D200);'
    report = inspect_st_program(source, plc_model=cpu, project_context={'software_version': '1.130'})
    assert report['status'] == 'passed', report['findings']
    assert report['calls'][1]['implicit_en'] is True
    assert st_roles(cpu, 'FDEL') == ('read', 'write', 'read', 'read_write')
    assert st_roles(cpu, 'FINSP') == ('read', 'read', 'read', 'read_write')
    assert st_roles(cpu, 'FDEL', {'S': 'VAR_INPUT', 'D': 'VAR_OUTPUT'}) is None
    assert inspect_st_program('M10 := FDEL(M0,1,2,D100);', plc_model=cpu)['status'] == 'failed'
    inserted = inspect_st_program('M10 := FINS(M0,1,2,D100);', plc_model=cpu)
    assert inserted['status'] == ('passed' if cpu == 'FX5U' else 'failed')
    assert inspect_st_program('M10 := FINS(M0,D0,0,D100);', plc_model=cpu)['status'] == 'failed'


def test_fx3_special_registers_are_in_range_but_not_ordinary_table_storage():
    result = check_instruction_constraints('SFRD', {'$OPERANDS': ['D7999', 'D0', 'K2']},
                                           plc_model='FX3U', language='ladder')
    assert result['status'] == 'unverified'
    assert any(i['code'] == 'PLC_TABLE_SPECIAL_REGISTER' for i in result['findings'])


def test_opcodes_ending_in_p_and_mismatched_native_records():
    assert ladder_roles('FX5U','POP','a',['A16']*3) == ('read_write', 'write', 'read')
    assert ladder_roles('R04CPU','FPOPP','p',['A16']*2) == ('write', 'read_write')
    assert ladder_roles('FX5U','POP','p',['A16']*3) is None
    assert ladder_roles('R04CPU','FDEL','a',['A16']*2) is None
    assert ladder_roles('FX5U','FIFR','a',['A16']*2) is None
    assert st_roles('FX3U', 'FDEL') is None
