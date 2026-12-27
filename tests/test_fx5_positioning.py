# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""AC ch.13 ladder diagrams and AH ch.32 device assignments."""
import pytest

from plc.device_identity import instruction_operand_regions
from plc.fx5_positioning import MODELS, PAGES, positioning_issue
from plc.instruction_binding import scan_operand_access
from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access, analyze_instruction_access_regions


@pytest.mark.parametrize('model', MODELS)
@pytest.mark.parametrize('line,reads,writes', [
    ('PLSY D0 D10 D6', 'D0 D10 D6', ''),
    ('DPLSY D0 D10 Y2', 'D0 D1 D10 D11', 'Y2'),
    ('DSZR X1 X2 Y1 M4', 'X1 X2', 'Y1 M4'),
    ('DSZR D0 D2 K1 M4', 'D0 D2', 'M4 M5'),
    ('DDSZR D0 D2 D10 M4', 'D0 D1 D2 D3 D10', 'M4 M5'),
    ('DVIT D0 D2 K2 M4', 'D0 D2', 'M4 M5'),
    ('DDVIT D0 D10 Y0 M20', 'D0 D1 D10 D11', 'Y0 M20'),
    ('TBL Y2 D0', 'D0', 'Y2'),
    ('TBL D6 D0', 'D6 D0', ''),
    ('DRVTBL D10 D0 D2 K1 M4', 'D10 D0 D2', 'M4 M5'),
    ('DABS X7 Y7 D20', 'X7 X10 X11', 'Y7 Y10 Y11 D20 D21'),
    ('PLSV D0 Y2 M20', 'D0', 'Y2 M20'),
    ('DPLSV D0 D10 M20', 'D0 D1 D10', 'M20 M21'),
    ('DRVI D0 D2 K1 M20', 'D0 D2', 'M20 M21'),
    ('DDRVI D0 D10 D6 M20', 'D0 D1 D6 D10 D11', 'M20 M21'),
    ('DRVA D0 D10 Y0 M20', 'D0 D10', 'Y0 M20'),
    ('DDRVA D0 D10 Y2 M20', 'D0 D1 D10 D11', 'Y2 M20'),
    ('DDRVA D0 D10 D6 M20', 'D0 D1 D6 D10 D11', 'M20 M21'),
])
def test_positioning_access(model, line, reads, writes):
    op, *args = line.split()
    expected = set(reads.split()), set(writes.split())
    assert tuple(map(set, analyze_instruction_access(op, args, plc_model=model))) == expected
    read, write, sizes, spec = scan_operand_access(op, args, model)
    assert (read, write) == expected
    assert spec.supports_cpu(model)
    assert any(s['pdf_page'] == PAGES[op][1] and s['revision'] == 'AC' for s in spec.contract_sources)
    assert all(s['target_model'] == model for s in spec.contract_sources)
    if op == 'DDRVA':
        assert sizes.get(3, 1) == (1 if args[2] == 'Y2' else 2)
        assert spec.write_indexes == ((2, 3) if args[2] == 'Y2' else (3,))


@pytest.mark.parametrize('model', MODELS)
def test_multiple_axis_indirect_table_pairs_and_flags(model):
    assert registry.resolve('DRVMUL', cpu=model).completion is None
    if model == 'FX5U':
        assert registry.resolve('DRVTBL', cpu=model).completion.device == 'SM8029'
    args = 'K1 D0 D10 D20 K0 M10'.split()
    read, write, counts, _ = scan_operand_access('DRVMUL', args, model)
    assert read == {'D0', 'D1', 'D10', 'D11', 'D20', 'D21'}
    assert counts[5] == (6 if model == 'FX5UJ' else 8)
    assert write == {f'M{i+10}' for i in range(counts[5])}
    if model != 'FX5S':
        args = 'K7 D0 D10 K0 K0 M10'.split()
        read, write, counts, _ = scan_operand_access('DRVMUL', args, model)
        assert write == {'M10', 'M11', 'M12', 'M13'}
        assert counts[5] == 4


def test_indexed_storage_does_not_assert_a_literal_next_address():
    args = 'D0Z2 K99 D8Z1 M20Z0'.split()
    regions = analyze_instruction_access_regions('DDRVA', args, plc_model='FX5UC')
    assert [(r['operand_index'], r['access'], r['count']) for r in regions] == [
        (0, 'read', 2), (2, 'read', 1), (3, 'write', 2)]
    assert all('indexed_effective_address' in r['requires'] and 'addresses' not in r for r in regions)
    raw = registry.resolve('DDRVA', cpu='FX5UC')
    y = instruction_operand_regions(raw, 'DDRVA', 'D0 D10 Y2 M20'.split(), 'FX5UC')
    assert [(r['head'], r['access'], r['count']) for r in y][-2:] == [('Y2', 'write', 1), ('M20', 'write', 1)]
    assert not any(s.get('revision') == 'AC' for s in registry.resolve('DDRVA', cpu='FX3U').contract_sources)


@pytest.mark.parametrize('model,bad,good', [
    ('FX5UJ', 'DPLSY D0 D2 K4', 'DPLSY D0 D2 K3'),
    ('FX5UJ', 'DPLSY D0 D2 Y3', 'DPLSY D0 D2 Y2'),
    ('FX5UJ', 'DDRVA D0 D2 K4 M0', 'DDRVA D0 D2 K3 M0'),
    ('FX5U', 'DDRVA D0 D2 K13 M0', 'DDRVA D0 D2 K4 M0'),
    ('FX5U', 'TBL K5 K1', 'TBL K4 K1'),
    ('FX5S', 'PLSY K65536 K0 K1', 'PLSY K65535 K0 K1'),
    ('FX5U', 'DDRVA K-1 K0 Y3 M1', 'DDRVA K-1 K1 Y3 M1'),
    ('FX5UC', 'DRVI K32768 K5 K2 M20', 'DRVI K-32768 K65535 K2 M20'),
    ('FX5UC', 'DRVI K0 K65536 K2 M0', 'DRVI HFFFF K65535 K2 M0'),
    ('FX5U', 'DDSZR D0 D2 Y2 M0', 'DDSZR D0 D2 K3 M0'),
    ('FX5U', 'DRVTBL K1 K0 K32 K1 M20', 'DRVTBL K1 K1 K32 K1 M20'),
    ('FX5U', 'DRVTBL K1 K1 K32 K2 M20', 'DRVTBL K1 K1 K32 K0 M20'),
    ('FX5U', 'DRVMUL K5 K1 K1 K1 K0 M0', 'DRVMUL K1 K1 K1 K1 K0 M0'),
    ('FX5UJ', 'DRVMUL K1 K1 K1 K0 K1 M0', 'DRVMUL K1 K1 K1 K0 K0 M0'),
])
def test_positioning_limits_only_for_native(model, bad, good):
    op, *args = bad.split()
    report = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=model, language='ladder')
    assert report['status'] == 'failed' and report['findings'][0]['code'] == 'FX5_POSITIONING_OPERAND'
    assert positioning_issue(op, good.split()[1:], model, {}) is None
    assert positioning_issue(op, args, 'FX3U', {}) is None
    st = check_instruction_constraints(op, {'$OPERANDS': args}, plc_model=model, language='st')
    assert not any(x.get('code', '').startswith('FX5_POSITIONING') for x in st['findings'])


def test_parameter_and_manual_disagreements_remain_open():
    assert positioning_issue('DRVTBL', 'K1 K8 K4 K1 M20'.split(), 'FX5U', {}) is None
    for line in ('DDRVA D0 D10 K4 M20', 'DRVMUL K1 D0 D2 K0 K0 M0', 'PLSV D2 K2 M40', 'DSZR D0 D2 K5 M4'):
        op, *args = line.split()
        r = positioning_issue(op, args, 'FX5S', {})
        assert r['status'] == 'unverified' and {s['revision'] for s in r['sources']} == {'AC', 'AH'}
    args = ['K4', 'K100']
    assert positioning_issue('TBL', args, 'FX5UC', {})['status'] == 'unverified'
    assert positioning_issue('TBL', args, 'FX5UC', {'positioning_table_uses_devices': False})['status'] == 'failed'
    assert positioning_issue('TBL', args, 'FX5UC', {'positioning_table_uses_devices': True}) is None


@pytest.mark.parametrize('value,terminal', [('Y0', True), ('Y1Z0', True), ('D6', False),
                                            ('K2', False), ('H0001', False), ('D6Z2', False)])
def test_select_only_the_matching_native_diagram(value, terminal):
    from plc.instruction_constraints import _condition
    ctx = {'$PLC_MODEL': 'FX5U', '$LANGUAGE': 'ladder', 'project_mode': 'native_ladder',
           '$OPERAND_ROLES': ('S1', 'S2', 'D1', 'D2')}
    for kind, match in (('Y', terminal), ('axis_number_word_or_literal', not terminal)):
        assert _condition({'device_kind': [kind], 'operand': 'd1'},
                          {'$OPERANDS': ['D0', 'D2', value, 'M4']}, ctx) == match
