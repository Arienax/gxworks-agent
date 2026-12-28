# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Small programs for scan diagnostics, independent of archived projects."""
import copy

import pytest

from inspection.engine import run_local_inspection
from plc.core import PLCCore
from plc.ir import PLCIRValidationError, build_plc_ir, ir_to_ladder, validate_plc_ir
from plc.review import review_ladder
from plc.scan_diagnostics import OVERLAP, REPEAT, SCAN_RULES, SNAPSHOT, STEP
from plc.static_analysis import previous_scan_analysis
from tests.test_scan_flow import _source


def _findings(program):
    return [f for f in program['analysis']['findings'] if f['code'] in SCAN_RULES]


def _one(program, code):
    finding, = _findings(program)
    assert finding['code'] == code and finding['severity'] == 'warning'
    assert finding['addresses'] and finding['network_refs'] and finding['json_paths']
    assert all(any(e.startswith(key) for e in finding['evidence']) for key in ('trigger=', 'unknown='))
    return finding


_STATE = ('LD= D14 K3 | MOV K4 D80', 'LD= K4 D14 | MOV H3 D80')


def test_mismatched_counter_direction_is_advisory_and_program_wide():
    from plc.scan_diagnostics import COUNTER_DIRECTION, scan_warnings
    from plc.validation import validate_ladder_full
    rows = ('LD X0 | OUT M8234', 'LD X1 | OUT C200 K10')
    source = _source(*rows)
    validate_ladder_full(ir_to_ladder(source))
    warning = _one(source, COUNTER_DIRECTION)
    assert set(warning['addresses']) == {'M8234', 'C234', 'C200', 'M8200'}
    assert scan_warnings([warning])['total_count'] == 1
    for additional in ('LD C234 | OUT Y1', 'LD X2 | OUT C234 K10', 'LD X3 | SET M8200',
                       'LD X4 | OUT C201 K10', 'LD X5 | OUT M8200Z0', 'LD X6 | SET M8233',
                       'LD X7 | ZRST C230 C240'):
        assert not _findings(_source(*rows, additional))
    assert not _findings(_source('LD M8234 | OUT C200 K10'))
    assert not _findings(_source('LD X0 | SET M8234', 'LD C200 | OUT Y1'))
    assert not _findings(_source(*rows, cpu='FX5U'))


@pytest.mark.parametrize('model', ['FX3S', 'FX3G', 'FX3GC', 'FX3G/FX3GC', 'FX3U', 'FX3UC', 'FX3U/FX3UC'])
def test_direction_mapping_covers_high_speed_control_but_not_monitor_relays(model):
    from plc.scan_diagnostics import COUNTER_DIRECTION
    for orphan, active in ((234, 200), (245, 235), (235, 245)):
        relay, expected = f'M{8000 + orphan}', f'M{8000 + active}'
        rows = (f'LD X0 | OUT {relay}', f'LD X1 | OUT C{active} K10')
        warning = _one(_source(*rows, cpu=model), COUNTER_DIRECTION)
        assert set(warning['addresses']) == {relay, f'C{orphan}', f'C{active}', expected}
        for extra in (f'LD C{orphan} | OUT Y1', f'LD X2 | SET {expected}', 'LD X2 | OUT C201 K10',
                      'LD X2 | OUT M8200Z0', 'LD X2 | ZRST C230 C245', 'LD X2 | ZRST M8199 M8245'):
            assert not _findings(_source(*rows, extra, cpu=model))
        _one(_source(*rows, 'LD X2 | ZRST C210 C220', cpu=model), COUNTER_DIRECTION)
    assert not _findings(_source('LD X0 | OUT M8245', 'LD X1 | OUT C246 K10', cpu=model))
    assert not _findings(_source('LD X0 | OUT M8246', 'LD X1 | OUT C235 K10', cpu=model))


def test_menu_control_facts_and_exact_legacy_reconstruction():
    from plc.runtime_semantics import control_runtime_facts, _scan_revision
    menu = 'FX3U/FX3UC'
    for key in ('always_on', 'first_scan', 'timers'):
        assert control_runtime_facts(menu)[key] == control_runtime_facts('FX3U')[key]
    for unknown in ('FX3U/FX1S', 'FX3U/', 'FX3U/FX3UC/FX5U', 'FX2N/FX1NC', 'FX5U/FX5UC', 'UNKNOWN', None):
        assert not control_runtime_facts(unknown)
    token = _scan_revision.set('before_menu_facts')
    try:
        old = _source('LD M8002 | MOV K0 D14', *_STATE, cpu=menu)
    finally:
        _scan_revision.reset(token)
    unchanged = copy.deepcopy(old)
    assert not old['timing']['first_scan_networks']
    assert validate_plc_ir(old, validate_ladder=False) is old
    assert old == unchanged
    old['timing']['first_scan_networks'] = ['N0090']
    with pytest.raises(PLCIRValidationError):
        validate_plc_ir(old, validate_ladder=False)


@pytest.mark.parametrize('model', ['FX3U', 'FX3U/FX3UC'])
def test_ordered_contacts_and_writes_count_as_references_without_bypassing_catalog(model):
    from plc.validation import validate_ladder_full
    ladder = ir_to_ladder(_source('LD X7 | AND M501 | AND= D255 K1 | SET M506 | OUT Y3', cpu=model))
    ladder['device_comments'] = {k: '故障' for k in ('X7', 'Y3', 'M501', 'M506', 'D255', 'X11')}
    validate_ladder_full(ladder, plc_model=model)
    assert [f.address for f in review_ladder(ladder, plc_model=model) if f.category == 'alarm_logic'] == ['X11']
    for op, operands in (('AND', ['X28']), ('AND', []), ('UNKNOWNAPP', ['M0']), ('D/', ['D0', 'D2', 'D4'])):
        ladder['rungs'][0]['ordered_instructions'][1] = {'op': op, 'args': operands}
        with pytest.raises(ValueError):
            validate_ladder_full(ladder, plc_model=model)


@pytest.mark.parametrize('prefix,suffix', [
    ((), ()), (('LD M8002 | MOV K0 D14',), ()), (('LD X6 | MOV D80 D14',), ()),
    (('LD M8000 | MOV D80 D14 | MOV K0 D14',), ()),
    ((), ('LD M8000 | MOV D80 D14',)),
])
def test_snapshot_requires_reaching_definition_before_sample(prefix, suffix):
    data = _source(*prefix, *_STATE, *suffix)
    finding = _one(data, SNAPSHOT)
    assert 'flow=D80->D14' in finding['evidence']
    assert not data['logic']['state_machines']
    assert [getattr(row, 'code', '') for row in review_ladder(ir_to_ladder(data))
            if getattr(row, 'code', None) in SCAN_RULES] == [SNAPSHOT]


@pytest.mark.parametrize('prefix,suffix,scan', [
    (('LD M8000 | MOV D80 D14',), (), {}),
    (('LD M8000 | MOV D80 D7 | ADD D7 K0 D14',), (), {}),
    (('LD M8002 | MOV K3 D14', 'LD M8000 | MOV D14 D80'), ('LD M8000 | MOV D80 D14',), {}),
    ((), (), {'external_writes': ['D014']}),
    ((), (), {'task_kind': 'interrupt'}),
])
def test_synchronized_external_and_double_buffered_states(prefix, suffix, scan):
    assert not _findings(_source(*prefix, *_STATE, *suffix, scan=scan))


def test_graphical_review_reports_each_warning_once_and_keeps_hard_errors():
    data = {'device_comments': {}, 'rungs': [
        {'rung_id': i, 'header_element': {'type': 'COMPARE', 'expression': f'= D44 K{i}'},
         'branches': [{'branch_id': 1, 'inputs': [], 'outputs': [
             {'type': 'APP_INSTR', 'opcode': 'MOV', 'operands': [f'K{i+1}', 'D90']}]}]}
        for i in (1, 2)]}
    report = run_local_inspection(data)
    rows = [r for r in report['findings'] if r.get('code') == SNAPSHOT]
    assert len(rows) == 1 and rows[0]['network_refs'] == ['N0001', 'N0002'], report
    assert rows[0]['addresses'] == ['D44', 'D90'] and 'flow=D90->D44' in rows[0]['evidence']
    data['rungs'][0]['branches'][0]['outputs'][0]['operands'].pop()
    assert any(f['severity'] == 'error' for f in run_local_inspection(data)['findings'])


def test_historical_ir_recomputes_advisories_without_rewriting_or_hiding_stale_checks():
    old = _source(*_STATE)
    old['analysis'] = previous_scan_analysis(old['analysis'])
    original = copy.deepcopy(old)
    validate_plc_ir(old, validate_ladder=False)
    assert SNAPSHOT in {f['code'] for f in PLCCore().get_diagnostics(old)['findings']}
    assert old == original
    old['analysis']['counts']['error'] += 1
    with pytest.raises(PLCIRValidationError, match='analysis'):
        validate_plc_ir(old, validate_ladder=False)


@pytest.mark.parametrize('cpu,top,op', [('FX3U', 'M8000', 'DDIV'), ('FX5U', 'SM400', 'DDIV'),
                                         ('Q03UDV', 'SM400', 'D/')])
def test_overlap_uses_sparse_slots_and_full_quotient_remainder(cpu, top, op):
    ir = _source(f'LD {top} | MOV D12 Z1', 'LD X1 | MOV D1 D40Z1',
                 f'LD X2 | {op} D6 D8 D41', cpu=cpu, scan={'ranges': {'D12': [0, 3]}})
    hit = _one(ir, OVERLAP)
    assert 'intersection=D41–D43' in hit['evidence']
    assert 'points=3' in hit['evidence']


def test_stride_holes_touching_endpoints_and_unknown_extent_are_not_interchangeable():
    slot = 'LD M8000 | MUL D15 K4 D28 | MOV D28 Z3 | MOV D6 D100Z3'
    cfg = {'ranges': {'D15': [0, 2]}}
    assert not _findings(_source(slot, 'LD M2 | MUL D1 K3 D101', scan=cfg))
    hit = _one(_source(slot, 'LD M2 | MUL D1 K3 D103', scan=cfg), OVERLAP)
    assert 'intersection=D104' in hit['evidence']
    unknown = _one(_source(slot, 'LD M2 | MUL D1 K3 D103'), OVERLAP)
    assert 'intersection=unknown' in unknown['evidence'] and 'risk=possible' in unknown['evidence']


def test_declared_retention_and_mutually_exclusive_scratch_reuse():
    ir = _source('LD X2 | MUL D2 K5 D11', scan={'persistent_ranges': [['D8', 'D11']]})
    assert 'risk=high' in _one(ir, OVERLAP)['evidence']
    scratch = _source('LD X1 | MOV D6 D70Z1', 'LDI X1 | MUL D1 K7 D72',
                      'LD M8000 | BMOV D2 D3 K4', scan={'ranges': {'Z1': [0, 5]}})
    assert not _findings(scratch)
    assert {r['reason'] for r in scratch['analysis']['storage_reuse']} == {
        'exclusive_scratch_enables', 'block_copy_internal_overlap'}


def test_held_record_step_late_completion_and_delayed_exit():
    ir = _source('LD M8000 | RST M12', 'LD M20 | ANI M12 | SET M21 | RST M20 | SET M12',
                 'LD M21 | SET M82 | INC D7 | INC D8 | MOV D6 D80Z1',
                 'LD M21 | AND M82 | ANI M12 | RST M21')
    row = _one(ir, REPEAT)
    assert {'M21', 'M12', 'M82', 'D7', 'D8', 'D80Z1'} <= set(row['addresses'])
    assert 'exit_delayed_by=M12' in row['evidence'] and 'completion_read_on_exit=M82' in row['evidence']


def test_batch_threshold_or_partial_guard_cannot_protect_all_side_effects():
    ir = _source('LD M3 | ANI M4 | OUT M5', 'LD M5 | ANI M90 | INC D9 | SET M90',
                 'LD M5 | AND>= D9 K12 | SET M4', 'LD M5 | MOV D7 D80Z2 | INC D8')
    assert 'unguarded=N0087' in _one(ir, REPEAT)['evidence']


@pytest.mark.parametrize('gates', [
    ('LD M21 | ANI M82 | INC D7 | INC D8 | MOV D6 D80Z1 | SET M82',),
    ('LD M21 | ANI M82 | OUT M22', 'LD M22 | INC D7 | MOV D6 D80Z1', 'LD M22 | INC D8 | SET M82'),
    ('LD M21 | INC D7 | INC D8 | MOV D6 D80Z1 | SET M82', 'LD M21 | AND M82 | RST M21'),
    ('LDP X3 | OUT M21', 'LD M21 | INC D7 | INC D8 | MOV D6 D80Z1'),
])
def test_one_shot_and_certain_exit_protect_the_group(gates):
    assert not _findings(_source(*gates))


def test_independent_departures_may_carry_the_same_business_number():
    ir = _source('LDP X3 | MOV K32 D7 | INC D11 | MOV D7 D80Z1 | INC D12',
                 'LDP X4 | MOV K32 D7 | INC D11 | MOV D7 D80Z1 | INC D12')
    assert not _findings(ir)


@pytest.mark.parametrize('lock,edge,expected', [
    (False, False, 'advance=next_scan,same_scan'), (True, False, 'advance=next_scan'),
    (False, True, 'advance=same_scan'), (True, True, ''),
])
def test_single_step_permission_is_consumed_once_even_with_scan_lock(lock, edge, expected):
    gate = ' | ANI M41' if lock else ''
    latch = ' | SET M41' if lock else ''
    button = ' | ANDP X6' if edge else ''
    ir = _source('LD M8000 | RST M41', f'LD M31 | ANDP X6{gate} | SET M32 | RST M31{latch}',
                 f'LD M32{gate}{button} | SET M33 | RST M32{latch}', scan={'step_buttons': ['X6']})
    if expected:
        assert expected in _one(ir, STEP)['evidence']
    else:
        assert not _findings(ir)


def test_single_step_mode_and_auto_start_are_distinct_even_with_the_same_edge():
    rows = ('LD M9 | LDP X5 | AND M7 | OR M8 | ANB | SET M10 | RST M9',
            'LD M10 | SET M11 | RST M10')
    data = ir_to_ladder(_source(*rows))
    assert not _findings(build_plc_ir(data))
    data['device_comments'] = {'M7': '单步模式', 'M8': '自动模式'}
    assert 'path=M10->M11' in _one(build_plc_ir(data), STEP)['evidence']
    assert not _findings(build_plc_ir(data, confirmed_spec={
        'logic_contracts': {'scan': {'step_mode': 'automatic'}}}))


def test_word_state_chain_can_also_reuse_a_button():
    ir = _source('LD= D3 K7 | ANDP X6 | MOV K8 D3', 'LD= D3 K8 | MOV K9 D3',
                 scan={'step_buttons': ['X6']})
    assert 'path=D3=8->D3=9' in _one(ir, STEP)['evidence']


def test_output_before_snapshot_and_resampled_enable_count_as_stale_reads():
    ir = _source('LD= D14 K3 | OUT Y2', 'LD M8000 | MOV D80 D14', *_STATE)
    assert 'N0090' in _one(ir, SNAPSHOT)['network_refs']
    branches = ('LD M17 | AND= D14 K3 | MOV K4 D80', 'LD M17 | AND= D14 K4 | MOV K3 D80')
    sync = 'LD M17 | MOV D80 D14'
    assert not _findings(_source(sync, *branches))
    _one(_source(sync, 'LD X4 | SET M17', *branches), SNAPSHOT)
    assert not _findings(_source('LDI M8002 | MOV D80 D14', 'LD M8002 | MOV K0 D14', *_STATE))


def test_quality_grades_are_not_an_additional_state_register():
    ir = _source(*_STATE, 'LD= D14 K3 | MOV K1 D30', 'LD= D14 K4 | MOV K2 D30')
    assert _one(ir, SNAPSHOT)['addresses'] == ['D14', 'D80']


def test_mutually_exclusive_contacts_must_sample_the_same_value():
    ir = _source('LD M31 | MOV D1 D70Z1', 'LD M31 | RST M31', 'LDI M31 | MUL D7 K2 D72',
                 scan={'ranges': {'Z1': [0, 5]}})
    hit = _one(ir, OVERLAP)
    assert 'intersection=D72–D73' in hit['evidence']
    assert any('off(M31)' in e for e in hit['evidence'])


def test_record_flag_cannot_be_reset_each_scan_or_reread_mid_group():
    held = 'LD M21 | ANI M82 | INC D7 | INC D8 | MOV D6 D80Z1 | SET M82'
    _one(_source('LD M8000 | RST M82', held), REPEAT)
    split = _source('LD M21 | ANI M82 | INC D7 | SET M82',
                    'LD M21 | ANI M82 | INC D8 | MOV D6 D80Z1')
    assert 'reread_after_set=M82' in _one(split, REPEAT)['evidence']


def test_latched_step_permission_must_be_consumed_and_split_resets_can_be_equivalent():
    prefix = ('LDP X6 | SET M70', 'LD M31 | AND M70 | SET M32', 'LD M31 | AND M70 | RST M31')
    tail = 'LD M32 | AND M70 | SET M33 | RST M32 | RST M70'
    scan = {'step_buttons': ['X6']}
    assert not _findings(_source(*prefix[:-1], prefix[-1] + ' | RST M70', tail, scan=scan))
    assert 'advance=next_scan,same_scan' in _one(_source(*prefix, tail, scan=scan), STEP)['evidence']


def test_one_gated_or_path_does_not_authorize_the_other_in_single_step():
    ir = _source('LD M31 | ANDP X6 | SET M32 | RST M31 | SET M41',
                 'LD M32 | ANI M41 | LDP X6 | OR M22 | ANB | SET M33 | RST M32',
                 scan={'step_buttons': ['X6']})
    assert 'advance=next_scan' in _one(ir, STEP)['evidence']
    data = ir_to_ladder(ir)
    data['device_comments'] = {'X6': '单步按钮', 'M22': '自动模式'}
    assert not _findings(build_plc_ir(data))


_DECODE = ('LD= D9 K0 | OUT M30', 'LD= K1 D9 | OUT M31', 'LD= D9 K2 | OUT M32')
_ADVANCE = ('LD M30 | AND M40 | MOV K1 D9', 'LD M31 | AND M40 | MOV K2 D9')
_BUTTON = {'step_buttons': ['X6'], 'step_mode': 'single_step'}


def test_previous_decoder_report_is_checked_and_recomputed_without_mutation():
    from plc.runtime_semantics import _scan_revision
    token = _scan_revision.set('before_decoders')
    try:
        old = _source('LDP X6 | SET M70', 'LD M70 | OUT M40', *_DECODE, *_ADVANCE, scan=_BUTTON)
    finally:
        _scan_revision.reset(token)
    assert not _findings(old)
    assert [f['code'] for f in PLCCore().get_diagnostics(old)['findings'] if f['code'] in SCAN_RULES] == [STEP]
    assert not _findings(old)
    old['analysis']['counts']['warning'] += 1
    with pytest.raises(PLCIRValidationError, match='analysis'):
        validate_plc_ir(old, validate_ladder=False)


@pytest.mark.parametrize('hops', [2, 3, 4])
def test_step_latch_behind_decoded_states_preserves_the_sample_time(hops):
    path = ['M70', *['M' + str(i) for i in range(71, 69+hops)], 'M40']
    gates = [f'LD {a} | OR X0 | OUT {b}' for a, b in zip(path, path[1:])]
    prefix = ['LD M8002 | RST M70', 'LDP X4 | RST M70', 'LDP X6 | SET M70', *gates]
    sample = _source(*prefix, *_DECODE, *_ADVANCE, scan=_BUTTON)
    hit = _one(sample, STEP)
    assert 'advance=next_scan' in hit['evidence']
    assert 'permit=X6->' + '->'.join(path) in hit['evidence']
    assert 'path=D9=1->D9=2' in hit['evidence']
    data = ir_to_ladder(sample)
    assert not _findings(build_plc_ir(data))
    data['device_comments'] = {'X6': '启动/单步按钮', 'X0': '自动模式选择'}
    _one(build_plc_ir(data), STEP)
    assert not _findings(build_plc_ir(data, analysis_config={'scan': {'step_mode': 'automatic'}}))
    # Consuming a latch after OUT is sufficient for the next scan's sample.
    consumed = [row + ' | RST M70' for row in _ADVANCE]
    assert not _findings(_source(*prefix, *_DECODE, *consumed, scan=_BUTTON))
    early = [row.replace(' | MOV', ' | RST M70 | MOV') for row in _ADVANCE]
    assert not _findings(_source(*prefix, *_DECODE, *early, scan=_BUTTON))
    # An interleaved decoder can still sample a second state this scan.
    interleaved = _source(*prefix, _DECODE[0], consumed[0], _DECODE[1], consumed[1], scan=_BUTTON)
    assert 'advance=same_scan' in _one(interleaved, STEP)['evidence']


@pytest.mark.parametrize('prefix', [
    ['LDP X6 | OUT M70', 'LD M70 | OUT M40'],
    ['LD X6 | PLS M70', 'LD M70 | OUT M40'],
    ['LD M8000 | RST M70', 'LDP X6 | SET M70', 'LD M70 | OUT M40'],
    ['LD M40 | OUT M70', 'LD M70 | OUT M40'],
    ['LDP X6 | SET M70', 'LD M70 | OUT M71', 'LD M71 | OUT M72',
     'LD M72 | OUT M73', 'LD M73 | OUT M40'],
    ['LDP X6 | SET M70', 'LD M70 | OUT M40', 'LD X0 | OUT M40'],
])
def test_no_step_claim_for_pulses_cycles_or_unresolved_permission_sources(prefix):
    assert not _findings(_source(*prefix, *_DECODE, *_ADVANCE, scan=_BUTTON))


def test_acknowledgement_and_startup_are_not_automatic_advances():
    prefix = ('LDP X6 | SET M70', 'LD M70 | OUT M40', 'LD= D9 K0 | AND M40 | MOV K5 D9')
    assert not _findings(_source(*prefix, 'LDP X7 | AND= D9 K5 | MOV K0 D9',
                                 'LD M8002 | AND= D9 K5 | MOV K0 D9', scan=_BUTTON))
    # A different state bit writer or a mixed comparator loses the proof.
    for decode in (('LD= D9 K0 | OR X3 | OUT M30',), (_DECODE[0], 'LD X3 | RST M30')):
        assert not _findings(_source(*prefix[:2], *decode, *_DECODE[1:], *_ADVANCE, scan=_BUTTON))
    assert not _findings(_source(*prefix[:2], *_DECODE, *_ADVANCE,
                                 scan={**_BUTTON, 'external_writes': ['D9']}))
    mixed = 'LD M30 | AND M31 | AND M40 | MOV K1 D9'
    assert not _findings(_source(*prefix[:2], *_DECODE, mixed, _ADVANCE[1], scan=_BUTTON))


_RECORD = 'LD M31 | AND X1 | INC D7 | INC D8 | MOV D7 D80Z1'


@pytest.mark.parametrize('suffix', [
    (), ('LD M31 | AND X2 | MOV K2 D9',), ('LD M31 | MOV K1 D9',),
    ('LD M31 | MOV K2 D9', 'LD X2 | MOV K1 D9'),
    ('LD M31 | MOV K2 D9', 'LD X2 | MOV D4 D9'),
    ('LD M31 | MOV K2 D9', 'LD X2 | MOV D4 D9Z2'),
    ('LD M31 | MOVP K2 D9',), ('LD M31 | SET M12', 'LD M31 | ANI M12 | MOV K2 D9'),
    ('LD M31 | INC D11', 'LD M31 | AND X1 | MOV K2 D9'),
    ('LD M31 | AND X1 | MOV K2 D9', 'LD X5 | SET M31'),
])
def test_decoded_record_requires_unconditional_departure_for_all_effects(suffix):
    assert 'M31' in _one(_source(*_DECODE, _RECORD, *suffix), REPEAT)['addresses']


def test_decoded_record_distinguishes_saved_enable_from_delayed_exit():
    prefix = ('LD M8000 | RST M12', *_DECODE)
    effects = 'LD M31 | ANI M12 | INC D7 | INC D8 | MOV D7 D80Z1 | SET M12'
    _one(_source(*prefix, effects, 'LD M31 | ANI M12 | MOV K2 D9'), REPEAT)
    assert not _findings(_source(*prefix, effects + ' | MOV H2 D9'))
    assert not _findings(_source(*_DECODE, _RECORD, 'LD M31 | AND X1 | MOV K2 D9'))
    _one(_source('LD X2 | MOV K1 D9', *_DECODE, _RECORD, 'LD M31 | MOV K2 D9'), REPEAT)
    _one(_source(*_DECODE, _RECORD, 'LD M31 | MOV K2 D9', scan={'external_writes': ['D9']}), REPEAT)
