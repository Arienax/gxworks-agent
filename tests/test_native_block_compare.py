# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""Check both interface orders, active widths and block result regions."""

import re
import pytest

from plc.generation_contract import APP_INSTR_OPCODE_PATTERN
from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.native_block_compare import NAMES, ST_NAMES, qualified, st_roles
from plc.native_scope import native_limit
from plc.scan_flow import _storage
from plc.st_validation import inspect_st_program

GX3 = ['FX5S', 'FX5UJ', 'FX5U', 'FX5UC', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8', 'MXF100S-8']
BOTH = ['FX3U', 'FX3UC', 'Q03UDV', 'L02', *GX3]


def access(cpu, line, reads, writes):
    op, *args = line.split()
    expected = set(reads.split()), set(writes.split())
    observed = tuple(map(set, analyze_instruction_access(op, args, plc_model=cpu)))
    assert observed == expected
    assert scan_operand_access(op, args, cpu)[:2] == expected
    assert _storage(op, args, cpu)[:2] == expected
    return analyze_instruction_access_regions(op, args, plc_model=cpu)


def flags(cpu):
    if cpu.startswith('FX3'):
        return 'M8090'
    return 'SM704 SM8090' if cpu.startswith('FX5') else 'SM704'


@pytest.mark.parametrize('cpu', BOTH)
def test_result_is_one_bit_per_pair_and_s1_constant_occupies_no_device(cpu):
    access(cpu, 'BKCMP<> K1000 D10 M6 K4', 'D10 D11 D12 D13', 'M6 M7 M8 M9 ' + flags(cpu))
    access(cpu, 'BKCMP=P D100 D200 M10 K2', 'D100 D101 D200 D201', 'M10 M11 ' + flags(cpu))
    regions = access(cpu, 'DBKCMP>=P D10 D20 M50 K3',
                     'D10 D11 D12 D13 D14 D15 D20 D21 D22 D23 D24 D25', 'M50 M51 M52 ' + flags(cpu))
    contexts = [r for r in regions if r.get('state_parameter') == 'block_comparison_result']
    if cpu in ('Q03UDV', 'L02'):
        context, = contexts
        assert context['maximum_writes'] == 1 and set(context['choices'].values()) == {'SM716','SM717','SM718'}
    else:
        assert not contexts


@pytest.mark.parametrize('cpu', ['FX3U', 'FX3UC', 'Q03UDV', 'L02', 'FX5U', 'R04CPU', 'L04HCPU'])
def test_word_bit_output_limits_and_indexed_source_stay_distinct(cpu):
    access(cpu, 'BKCMP<> K1000 D10 D0.4 K4', 'D10 D11 D12 D13', 'D0.4 D0.5 D0.6 D0.7 ' + flags(cpu))
    regions = analyze_instruction_access_regions('DBKCMP=', ['D10Z0', 'D30', 'M0', 'K3'], plc_model=cpu)
    source, = [r for r in regions if r.get('operand_index') == 0]
    assert 'addresses' not in source and 'indexed_effective_address' in source['requires']
    assert 'Z0' in source['dependencies']


@pytest.mark.parametrize('cpu', BOTH)
def test_unresolved_n_and_exact_width_of_the_count_operand(cpu):
    op, *args = 'DBKCMP> D100 D200 M10 D50'.split()
    spec = registry.resolve_source_form(op, 4, cpu=cpu)
    assert tuple(spec.native_operand_order) == ('S1', 'S2', 'D', 'n')
    assert spec.operands[3].word_count == (2 if cpu.startswith('FX3') else 1)
    reads, writes = analyze_instruction_access(op, args, plc_model=cpu)
    assert ('D51' in reads) == cpu.startswith('FX3')
    assert 'D50' in reads and 'D202' not in reads and 'M11' not in writes
    regions = analyze_instruction_access_regions(op, args, plc_model=cpu)
    assert {r.get('operand_index') for r in regions if 'requires' in r} >= {0, 1, 2}


@pytest.mark.parametrize('cpu', ['FX3U', 'FX3UC'])
def test_native_double_counters_are_not_adjacent_pairs_of_16_bit_counters(cpu):
    access(cpu, 'DBKCMP< C200 D10 M0 K2', 'C200 C201 D10 D11 D12 D13', 'M0 M1 M8090')


@pytest.mark.parametrize('cpu', ['Q03UDV', 'L02', 'R04CPU', 'L04HCPU', 'MXR300-16', 'MXF100-8'])
def test_explicit_zero_count_does_not_set_flags_on_the_documented_double_forms(cpu):
    assert not access(cpu, 'DBKCMP= D10 D20 M10 K0', '', '')


@pytest.mark.parametrize('cpu,line,index', [
    ('FX3UC','BKCMP> C200 D20 M10 K2',0), ('FX3U','BKCMP<= D10 C255 M10 K3',1),
    ('FX3U','DBKCMP= D20 D40 M10 D12Z0',3), ('FX3U','DBKCMP< D100 D200 D105.3 K3',2),
    ('FX3U','DBKCMP=P R32766 D20 M10 K2',0), ('Q03UDV','DBKCMP> K0 D30 M0 K-1',3),
    ('L02','BKCMP= D10 K1 M20 K4',1), ('FX5U','BKCMP= D10 D30 C1 K3',2),
    ('FX5U','DBKCMP<> D100 D200 D205.2 K3',2), ('R04CPU','BKCMP>=P_U D0 D20 M10 K65536',3),
    ('L04HCPU','BKCMP<> D3 K0 M1 K5',1), ('MXR300-16','BKCMP< D3 D20 D10 K3',2),
    ('MXF100-8','DBKCMP=P_U D4 D10 M10 K-1',3)])
def test_reject_overlap_overrun_and_invalid_operands(cpu, line, index):
    op, *args = line.split()
    report = check_instruction_constraints(op, {'$OPERANDS':args}, plc_model=cpu, language='ladder')
    assert report['status'] == 'failed', report
    assert any(r.get('operand_index') == index for r in report['findings']), report['findings']


@pytest.mark.parametrize('cpu', ['FX3U','FX3UC','Q00J','L02','Q03UDV',*GX3])
def test_all_six_relations_signed_unsigned_and_trigger(cpu):
    assert len(ST_NAMES) == len(NAMES) == 48
    covered = 0
    for name, form in ST_NAMES.items():
        assert re.fullmatch(APP_INSTR_OPCODE_PATTERN, form)
        if (form.endswith('_U') and cpu not in GX3) or (cpu == 'Q00J' and form.startswith('D')):
            assert qualified(form,cpu) is None
            continue
        spec = registry.resolve_source_form(form, 4, cpu=cpu)
        assert spec and spec.supports_cpu(cpu), (cpu, name, form)
        assert spec.execution_form == ('pulse' if form.removesuffix('_U').endswith('P') else 'continuous')
        assert tuple(spec.write_indexes) == (2,)
        assert bool(st_roles(cpu,name)) == (cpu in GX3)
        covered += 1
    assert covered == (48 if cpu in GX3 else 12 if cpu == 'Q00J' else 24)


def test_no_inheritance_from_nearby_cpu_or_other_order():
    for cpu in ('FX2N','FX3S','FX3G','FX3GC'):
        assert qualified('BKCMP=',cpu) is None
    assert native_limit('BKCMP=P','FX3UC').version == '2.20'
    assert native_limit('DBKCMP>=P','Q03UD').serial == 10102
    assert not st_roles('R04CPU','BKCMP_EQ',{'S1':'VAR_INPUT','D':'VAR_OUTPUT','S2':'VAR_INPUT','N':'VAR_INPUT'})
    assert st_roles('R04CPU','DBKCMP_GEP_U') == ('read','read','read','read','write')


@pytest.mark.parametrize('cpu', GX3)
def test_gx3_takes_n_before_the_output_and_returns_eno(cpu):
    context = {'software_version':'1.130'}
    text = 'M10 := BKCMP_EQ(M0,1,D100,3,M20); M11 := DBKCMP_GEP_U(D0,D10,3,M30);'
    r = inspect_st_program(text, plc_model=cpu, project_context=context)
    assert r['status'] == 'passed', r['findings']
    assert r['calls'][1]['implicit_en'] and r['calls'][1]['block_comparison']['element_bits'] == 32
    for args in ('1,D100,M20,3', '1,2,3,M20', 'D10,D20,65536,M20', 'D10,D20,3,D20',
                 '1,INT#3,2,M0', '1,D10,INT#-1,M0', '1,D10,3,TRUE', 'D2,M3,2,M0'):
        bad = inspect_st_program('M10 := BKCMP_EQ(M0,' + args + ');', plc_model=cpu, project_context=context)
        assert bad['status'] == 'failed', (args,bad['findings'])


@pytest.mark.parametrize('cpu', ['R04CPU','FX5U'])
def test_gx3_st_supported_from_tool_release_1035m(cpu):
    for version, expected in [('1.034L','failed'),('1.035M','passed')]:
        report = inspect_st_program('M10 := BKCMP_EQ(M0,1,D100,3,M20);', plc_model=cpu,
                                    project_context={'software_version':version})
        assert report['status'] == expected, report['findings']


@pytest.mark.parametrize('cpu,manual,first,second', [
    ('FX5U','jy997d55801ac',208,211), ('R04CPU','sh081266engaf',232,234),
    ('L04HCPU','sh082172chnc',212,214), ('MXR300-16','sh082644enge',262,265), ('MXF100-8','sh082691engf',268,271)])
def test_both_mnemonics_reach_the_exact_comparison_diagram(cpu,manual,first,second):
    from knowledge.manual_locator import locate_manuals
    for name, lang, start in [('BKCMP>=P_U','ladder',first), ('BKCMP_GEP_U','st',first),
                              ('DBKCMP_EQ','fbd',second), ('DBKCMP_LTP_U','st',second)]:
        row, = locate_manuals(name, plc_model=cpu, language=lang, top_k=1)['references']
        # The FX5 LD catalog retains the equivalent, more detailed AB entry.
        expected = ('fx5_programming_ab', start - 2) if cpu == 'FX5U' and lang == 'ladder' else (manual, start)
        assert (row['manual_id'],row['pdf_pages'][0]) == expected
        assert row['matched_targets'] == [name]


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU', 'L04HCPU'])
def test_ld_and_st_consume_same_direct_device_blocks(cpu):
    from gx3.analysis import build_gx3_xref
    from gx3.lddb import parse_ladder
    from gx3.models import AnalysisState
    from gx3.stdb import parse_st
    from plc.native_block_compare import ladder_roles
    source = 'M70 := DBKCMP_GEP_U(M2,D10,D20,3,M30);'
    # Reading a source without a CPU must still preserve its parsed tree.
    assert parse_st(source)['parsed'] is not None
    st = dict(source=source, **parse_st(source, cpu=cpu))
    assert not st['analysis_state'].reasons
    raw = ('V1:5:1:1:1:1:1:DBKCMP>=P_U:D:D:M:K_1:cb{fg=fg{dim=5x1:es=['
           'e{s=ce{op=cl{op=#:ct=p:as=[as{vt=A32u}:as{vt=A32u}:as{vt=Abl}:as{vt=A16}]}:'
           'args=[d{s=#:a=10:vt=nn}:d{s=#:a=20:vt=nn}:d{s=#:a=30:vt=nn}:c{s=#:v=3:si=s}]}:pos=0,0}]}}')
    ld = parse_ladder(raw, cpu)
    cell, = ld['cells']
    assert cell['kind'] == 'instruction'
    assert not ladder_roles(cpu, 'DBKCMP>=P_U', 'a', cell['arg_types'])
    assert not ladder_roles(cpu, 'BKCMP>=P_U', 'p', cell['arg_types'])
    for lang, block in [('LD', ld), ('ST', st)]:
        project = dict(cpu=cpu, labels={'groups':{}}, comments=[], memory=[], analysis_state=AnalysisState(),
                       sources=[dict(name='Main', language=lang, member='Main', blocks=[dict(block, id=1)])])
        xref = build_gx3_xref(project)['devices']
        read = {name for name, rows in xref.items() if any(r['access'] == 'read' for r in rows)}
        write = {name for name, rows in xref.items() if any(r['access'] == 'write' for r in rows)}
        assert read == {f'D{i+j}' for i in (10,20) for j in range(6)} | ({'M2'} if lang == 'ST' else set())
        assert write == {'M30','M31','M32'} | ({'M70'} if lang == 'ST' else set())
        assert xref['M32'][0]['bit_offset'] == 2
        assert xref['D25'][0]['word_offset'] == 5


def test_unbound_count_and_indirect_bit_sequence_do_not_look_fixed():
    from plc.native_block_compare import comparison_addresses, ladder_roles
    from plc.st_references import STAnalysis
    a = STAnalysis('M0 := BKCMP_EQ(M10,1,D20,D30,M40);', 'FX5U')
    output, = [r for r in a.references if r['symbol']=='M40']
    assert a.resolve(output)['block_extent'] == 'unresolved'
    assert comparison_addresses('FX5U', 'DBKCMP=', 2, 'D2.D', 3) == ('D2.D','D2.E','D2.F')
    assert not comparison_addresses('FX5U', 'DBKCMP=', 2, 'D2.E', 3)
    assert not comparison_addresses('R04CPU', 'BKCMP=', 0, 'D10Z0', 4)
    assert not ladder_roles('MXF100-8', 'BKCMP=', 'a', ['A16s','A16s','Abl','A16'])


@pytest.mark.parametrize('cpu', ['FX5U', 'R04CPU'])
def test_ld_draft_rejects_missing_count_and_source_overlap(cpu):
    from gx3.ld_mld import plan_ladder_rungs
    for operands, status in [(['D10','D30','M2',3],'passed'), (['D10','D30','M2'],'failed'),
                             (['D10','D30','D15.2',3],'failed'), (['D10','M2','M20',3],'failed')]:
        rung = dict(conditions=dict(kind='no',device='M0'),outputs=[dict(op='DBKCMP>=P_U',args=operands)])
        result, _ = plan_ladder_rungs([rung],plc_model=cpu)
        assert result['status'] == status
