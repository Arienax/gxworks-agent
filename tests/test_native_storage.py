# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


import pytest

from plc.instruction_constraints import check_instruction_constraints, literal_operand_values
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.native_scope import native_exclusion
from plc.native_storage import rotation_issue, shift_issue


def points(head, count, kind='D'):
    return {kind + str(i) for i in range(head, head + count)}


@pytest.mark.parametrize('op', ['ANR', 'ANRP'])
def test_annunciator_possible_targets_are_not_a_hard_coded_fx5_range(op):
    targets = points(900, 100, 'S')
    for cpu in ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'):
        assert_access(cpu, op, '', targets, targets)
    for cpu in ('FX0N', 'FX1S', 'FX1N', 'FX3S', 'R00CPU'):
        assert_access(cpu, op, '', set(), set())
    for cpu in ('FX5S', 'FX5UJ', 'FX5U', 'FX5UC'):
        assert_access(cpu, op, '', set(), set())
        region, = analyze_instruction_access_regions(op, [], plc_model=cpu)
        assert region['device_prefix'] == 'F' and region['requires'] == ['annunciator_allocation']
        assert region['selection'] == 'lowest_active' and region['maximum_writes'] == 1


def assert_access(cpu, op, operands, reads, writes):
    actual = analyze_instruction_access(op, operands.split(), plc_model=cpu)
    assert tuple(map(set, actual)) == (reads, writes)


@pytest.mark.parametrize('cpu,form', [
    ('FX0', 'DMUL'), ('FX0N', 'DDIV'), ('FX1', 'DDIVP'), ('FX1S', 'DMUL'), ('FX2NC', 'DDIVP'),
    ('FX3G', 'DMULP'), ('FX3U', 'DMUL'), ('FX3U/FX3UC', 'DDIV'), ('FX5UJ', 'D*P_U'),
    ('FX5U', 'DDIVP_U'), ('FX5UC', 'DMUL'), ('Q00J', 'D*'), ('Q03UDV', 'D/P'),
    ('L26-BT', 'D*P'), ('R04CPU', 'D/P_U'), ('R16PCPU', 'D*'), ('R08PSFCPU', 'D/P'),
    ('L04HCPU', 'D*P'), ('MXR500-128', 'D/'), ('MXF100-16-EC', 'D*P'), ('MXF100S-8', 'D*')])
def test_products_and_division_pairs_keep_the_high_word_on_both_access_paths(cpu, form):
    assert_access(cpu, form, 'D1 D10 D20', points(1, 2) | points(10, 2), points(20, 4))
    assert_access(cpu, form[1:], 'D1 D10 D20', {'D1', 'D10'}, points(20, 2))


@pytest.mark.parametrize('cpu', ['FXU', 'FX2C'])
@pytest.mark.parametrize('op', ['DMUL', 'DMULP', 'DDIV', 'DDIVP'])
def test_floating_selector_keeps_the_first_pair_and_marks_the_conditional_pair(cpu, op):
    args = ['D1', 'K3', 'D20']
    reads, writes = analyze_instruction_access(op, args, plc_model=cpu)
    assert {'M8023', 'D1', 'D2'} <= set(reads)
    assert set(writes) == points(20, 2)
    tail, = [r for r in analyze_instruction_access_regions(op, args, plc_model=cpu) if r.get('condition')]
    assert tail['condition'] == {'device': 'M8023', 'equals': False}
    assert (tail['head'], tail['offset'], tail['count']) == ('D20', 2, 2)


@pytest.mark.parametrize('cpu', ['FX2C', 'FX2N', 'FX3U', 'FX5S', 'Q03UDV', 'L02', 'R04CPU',
                                 'L16HCPU', 'MXR300-16', 'MXF100S-8'])
def test_transfer_counts_mean_words_or_double_words_as_documented(cpu):
    assert_access(cpu, 'BMOVP', 'D1 D20 K3', points(1, 3), points(20, 3))
    assert_access(cpu, 'FMOV', 'D1 D20 H3', {'D1'}, points(20, 3))
    assert_access(cpu, 'DFMOVP', 'D1 D20 K3', points(1, 2), points(20, 6))
    assert_access(cpu, 'DFMOV', 'K2 D20 K3', set(), points(20, 6))
    for op in ('BMOV', 'DFMOV'):
        args = ['D1', 'D20', 'D90']
        spans = analyze_instruction_access_regions(op, args, plc_model=cpu)
        assert any(r['operand_index'] == 1 and not r.get('addresses') and r.get('requires') for r in spans)
        reads, writes = analyze_instruction_access(op, args, plc_model=cpu)
        assert 'D90' in reads and set(writes) == {'D20'}


@pytest.mark.parametrize('cpu', ['FX0N', 'FX1', 'FX1N', 'FX3G'])
def test_short_bit_shifts_read_all_incoming_points(cpu):
    assert_access(cpu, 'SFTL', 'M1 M20 K5 K2', points(1, 2, 'M') | points(20, 5, 'M'), points(20, 5, 'M'))


@pytest.mark.parametrize('cpu', ['FXU', 'FX2NC', 'FX3U', 'FX5U', 'Q04UDV', 'L02', 'R00CPU', 'L08HCPU'])
def test_shift_lengths_and_rotations_have_independent_source_and_destination_sizes(cpu):
    for op, prefix in (('SFTL', 'M'), ('SFTRP', 'M'), ('WSFL', 'D'), ('WSFRP', 'D')):
        destination = points(20, 5, prefix)
        assert_access(cpu, op, prefix + '1 ' + prefix + '20 K5 H2', points(1, 2, prefix) | destination, destination)
        assert shift_issue(op, [prefix+'1', prefix+'20', 'K3', 'H4'], cpu)['operand_index'] == 3

@pytest.mark.parametrize('cpu', ['FXU', 'FX2NC', 'FX3U', 'FX5S', 'Q04UDV', 'L02', 'R00CPU', 'L08HCPU',
                                 'MXR300-16', 'MXF100S-8'])
def test_rotation_flags_and_register_widths(cpu):
    flags = {'M8022'} if cpu in ('FXU', 'FX2NC', 'FX3U') else {'SM700', 'SM8022'} if cpu == 'FX5S' else {'SM700'}
    for op in ('ROR', 'DROLP', 'RCRP', 'DRCL'):
        target = points(1, 2 if op.startswith('D') else 1)
        arg = 'K2' if cpu in ('FXU', 'FX2NC') else 'D20'
        count = set() if arg == 'K2' else points(20, len(target) if cpu == 'FX3U' else 1)
        prior = flags if 'RC' in op else set()
        assert_access(cpu, op, 'D1 ' + arg, target | count | prior, target | flags)


@pytest.mark.parametrize('cpu', ['FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3U', 'FX3UC', 'FX3G'])
def test_fx_rotation_limits_are_specific_to_native_ladder(cpu):
    for op, w in [('ROR', 16), ('DROLP', 32)]:
        for n in ('K0', 'K' + str(w), 'H' + format(w, 'X')):
            assert not rotation_issue(op, [f'K{w // 4}Y0', n], cpu)
        assert rotation_issue(op, ['K2M20', 'K2'], cpu)['operand_index'] == 0
        assert rotation_issue(op, ['D1', 'K' + str(w + 1)], cpu)['operand_index'] == 1
        assert rotation_issue(op, ['D1', 'K-1'], cpu)['operand_index'] == 1
        result = check_instruction_constraints(op, {'$OPERANDS': ['D1', 'D20']}, plc_model=cpu,
                                               language='ladder')
        assert any(f['code'] == 'PLC_ROTATION_OPERAND' for f in result['findings']) == (not cpu.startswith('FX3'))
    assert not rotation_issue('ROR', ['D1', 'K18'], 'Q03UDV')
    assert not rotation_issue('DROL', ['D1', 'K34'], 'R04CPU')
    assert not rotation_issue('ROR', ['D1', 'CONST_1'], cpu)


@pytest.mark.parametrize('cpu,op,limit', [
    ('FX0N', 'SFTR', 512), ('FX1', 'SFTLP', 1024), ('FX3U', 'WSFL', 512), ('FX3G', 'SFTL', 1024),
    ('L02', 'WSFRP', 512), ('Q03UDV', 'SFTL', 1024), ('FX5U', 'WSFR', 65535),
    ('R00CPU', 'SFTL', 65535), ('L08HCPU', 'WSFL', 65535)])
def test_shift_limits_are_model_specific_and_reach_the_public_constraint_path(cpu, op, limit):
    args = ['D1', 'D20'] if op.startswith('W') else ['M1', 'M20']
    assert shift_issue(op, [*args, 'K' + str(limit), 'K1'], cpu) is None
    assert shift_issue(op, [*args, 'K0', 'K0'], cpu) is None
    spec = registry.resolve(op, cpu=cpu)
    for n1, n2, index in [(limit+1, 1, 2), (-1, 0, 2), (1, -1, 3), (2, 3, 3)]:
        actual = [*args, f'K{n1}', f'K{n2}']
        result = check_instruction_constraints(op, literal_operand_values(spec, actual), plc_model=cpu,
                                               language='ladder')
        assert result['status'] == 'failed'
        assert result['findings'][0]['operand_index'] == index


def test_q_and_gx3_overlap_intersection_and_excluded_spellings():
    for cpu in ('Q03UDV', 'L02', 'FX5U', 'R00CPU', 'L08HCPU'):
        assert shift_issue('SFTL', ['M19', 'M20', 'K5', 'K2'], cpu)['operand_index'] == 1
        assert shift_issue('SFTL', ['M18', 'M20', 'K5', 'K2'], cpu) is None
        assert shift_issue('WSFR', ['D24', 'D20', 'K5', 'K2'], cpu)['operand_index'] == 1
        assert shift_issue('WSFR', ['D24Z0', 'D20', 'K5', 'K2'], cpu) is None
    assert not shift_issue('SFTL', ['M20', 'M20', 'K5', 'K2'], 'FX3G')
    assert not shift_issue('SFTL', ['K1', 'M20', 'K5', 'K2'], 'FX5U')
    assert shift_issue('SFTL', ['H2', 'M20', 'K5', 'K2'], 'FX5U')['operand_index'] == 0
    for cpu in ('Q03UDV', 'L02'):
        for op in ('MUL', 'DIVP', 'DMULP', 'DDIV'):
            assert native_exclusion(op, cpu)
        assert not native_exclusion('D*P', cpu)
    assert not native_exclusion('DMULP', 'FX5U')
