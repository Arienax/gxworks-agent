# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""In-place native reads, writes and the width of the old value."""

import pytest

from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access
from plc.native_inplace import ROOTS, bits, ladder_roles, order, pulse, qualified, st_roles
from plc.scan_flow import _storage
from plc.st_validation import inspect_st_program
from plc.st_references import STAnalysis

GX3 = ['FX5S', 'FX5UJ', 'FX5U', 'FX5UC', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8']
ALL = ['FX0', 'FX0S', 'FX0N', 'FX1', 'FX1S', 'FX1N', 'FX1NC', 'FXU', 'FX2C', 'FX2N', 'FX2NC',
       'FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC', 'Q00J', 'Q03UDV', 'L02', *GX3]


@pytest.mark.parametrize('cpu', ALL)
def test_inplace_operands_are_complete_across_all_three_access_paths(cpu):
    for op in ROOTS:
        ex = 'XCH' in op
        if (op.endswith('_U') and cpu not in GX3
                or op.endswith('P') and cpu in ('FX0','FX0N','FX0S')
                or ex and cpu in ('FX0','FX0N','FX0S','FX1','FX1S','FX1N','FX1NC','FX3S','FX3G','FX3GC')):
            assert not qualified(op, cpu)
            continue
        assert qualified(op, cpu), (op,cpu)
        wide = op.startswith(('DXCH','DINC','DDEC'))
        args = ['D10','D20'] if ex else ['D10']
        expected = set(args) | ({'D11','D21'} if ex and wide else {'D11'} if wide else set())
        reads = expected | ({'M8160'} if ex and cpu in ('FXU','FX2C','FX2N','FX2NC','FX3U','FX3UC') else set())
        assert bits(op)==(32 if wide else 16)
        assert pulse(op) == op.removesuffix('_U').endswith('P')
        assert len(order(op))==len(args)
        spec=registry.resolve_source_form(op,len(args),cpu=cpu)
        assert spec.execution_form==('pulse' if pulse(op) else 'continuous')
        assert tuple(spec.write_indexes)==tuple(range(len(args)))
        assert tuple(map(set,analyze_instruction_access(op,args,plc_model=cpu)))==(reads,expected),op
        assert scan_operand_access(op,args,cpu)[:2]==(reads,expected),op
        assert _storage(op,args,cpu)[:2]==(reads,expected),op


@pytest.mark.parametrize('cpu',['FX3U','FX3UC','FX2N'])
def test_double_update_of_counter_in_32_bit_range_has_no_next_counter(cpu):
    assert tuple(map(set,analyze_instruction_access('DINC',['C200'],plc_model=cpu))) == ({'C200'},{'C200'})
    r,w = map(set, analyze_instruction_access('DXCHP',['C200','D30'],plc_model=cpu))
    assert r == {'C200','D30','D31','M8160'}
    assert w == {'C200','D30','D31'}


def test_fx1_invalid_head_and_unconfirmed_high_word_are_different():
    def check(op, arg):
        return check_instruction_constraints(op, {'$OPERANDS':[arg]}, plc_model='FX1', language='ladder')
    assert check('INC','D128')['status']=='failed'
    assert check('DINC','D127')['status']=='unverified'
    assert any(x['code']=='PLC_IN_PLACE_HIGH_WORD_UNAVAILABLE' for x in check('DINC','D127')['findings'])
    for op,d in [('INC','D127'),('DINC','D126')]:
        assert not any(x.get('code')=='PLC_IN_PLACE_HIGH_WORD_UNAVAILABLE' for x in check(op,d)['findings'])


@pytest.mark.parametrize('cpu', ['FX3U','Q03UDV','L02',*GX3])
def test_inplace_requires_writable_word_or_bit_group(cpu):
    for op,args in [('INC',['M15']),('DDEC',['K2']),('DXCH',['D0','D10.0']),('XCHP',['K4X0','D0'])]:
        assert check_instruction_constraints(op,{'$OPERANDS':args},plc_model=cpu,language='ladder')['status']=='failed'
    for op,args in [('XCH',['K4M10','D0']),('DINC',['K8M20'])]:
        assert check_instruction_constraints(op,{'$OPERANDS':args},plc_model=cpu,language='ladder')['status']!='failed'


@pytest.mark.parametrize('cpu', GX3)
def test_st_bound_output_pins_consume_and_replace_the_original_contents(cpu):
    src = 'M1 := DXCHP(M0,D10,D20); M2 := DINCP_U(D30); M3 := DECP(M0,D40);'
    ctx={'software_version':'1.130'}
    report=inspect_st_program(src,plc_model=cpu,project_context=ctx)
    assert report['status']=='passed', report['findings']
    assert report['calls'][1]['implicit_en']
    assert [row['in_place']['width_bits'] for row in report['calls']]==[32,32,16]
    symbols={'DXCHP':{'D1':'VAR_OUTPUT','D2':'VAR_OUTPUT'}, 'DINCP_U':{'D':'VAR_OUTPUT'}}
    a=STAnalysis(src,cpu,interfaces=symbols)
    refs=[r for r in a.references if r['access']=='read_write']
    assert [r['symbol'] for r in refs]==['D10','D20','D30','D40']
    assert [a.resolve(r).get('occupied_devices') for r in refs]==[
        ['D10','D11'],['D20','D21'],['D30','D31'],None]
    assert not st_roles(cpu,'DXCHP',{'D2':'VAR_OUTPUT','D1':'VAR_OUTPUT'})
    for body in ('INC(M0,3)', 'DXCHP(M0,D0,INT#1)', 'DINC_U(M0,M3)', 'DECP(M0,D1+1)'):
        bad=inspect_st_program('M10 := '+body+';',plc_model=cpu,project_context=ctx)
        assert bad['status']=='failed', (body,bad['findings'])


def test_unknown_edge_or_layout_cannot_be_guessed_from_the_opcode():
    for cpu in ('FX5U','R04CPU','L04HCPU'):
        assert ladder_roles(cpu,'DXCHP','p',['A32','A32'])==('read_write','read_write')
        assert ladder_roles(cpu,'DDECP_U','p',['A32u'])==('read_write',)
        assert not ladder_roles(cpu,'DDECP_U','p',['A32s'])
        assert not ladder_roles(cpu,'XCH','p',['A16','A16'])
    assert not ladder_roles('MXR300-16','DXCHP','p',['A32','A32'])
    assert not st_roles(None, 'DINC')
