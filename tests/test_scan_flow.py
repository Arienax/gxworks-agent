# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Single-scan data flow is independent of the state-machine recognizer."""
import pytest

from plc.ir import PLCIRValidationError, build_plc_ir, build_scan_view, validate_plc_ir


def _source(*networks, cpu='FX3U', scan=None):
    rungs = []
    for i, text in enumerate(networks):
        instructions = []
        for operation in text.split('|'):
            op, *args = operation.split()
            instructions.append({'op': op, 'args': args})
        rungs.append({'rung_id': 90 - i, 'ordered_instructions': instructions})
    return build_plc_ir({'rungs': rungs, 'device_comments': {}}, plc_model=cpu,
                        analysis_config={'scan': scan})


def test_split_state_transfers_keep_sample_positions_and_shared_accumulator():
    ir = _source('LD M8002 | MOV K0 D1', 'LD M14 | MPS | AND= D1 H1 | RST M14 | MOV K2 D75',
                 'MPP | AND= K2 D1 | MOV K3 D75', 'LD= D1 K3 | OUT Y0')
    assert not ir['logic']['state_machines']
    view = build_scan_view(ir)
    assert not view.unknown
    transfers = [s for s in view.steps if 'D75' in s.writes]
    assert [(s.network, s.instruction_index, s.constant) for s in transfers] == [
        ('N0089', 4, 2), ('N0088', 2, 3)]
    assert transfers[0].path == '$.rungs[1].ordered_instructions[4]'
    assert transfers[0].guard[0][0] == transfers[1].guard[0][0]
    assert transfers[0].guard[0][0].position == 2
    assert [t.key for s in transfers for t in s.guard[0][1:]] == [('D1', '=', 1), ('D1', '=', 2)]
    assert [s.network for s in view.steps if 'D1' in s.reads] == ['N0089', 'N0088', 'N0087']
    assert view.steps[-1].controls == {'D1'}


@pytest.mark.parametrize('condition,action,trigger', [
    ('LDF X0', 'OUT M4', 'falling'), ('LD M4 | ANDP X7', 'SET M5', 'rising'),
    ('LD M4 | MEF', 'OUT Y1', 'falling'), ('LD X0', 'MOVP H1 D55', 'rising'),
    ('LD M2 | ORP X7', 'SET M5', 'mixed'), ('LD M2 | INV', 'MOV D0 D1', 'level'),
])
def test_enable_edges_and_pulse_forms(condition, action, trigger):
    step = build_scan_view(_source(condition + ' | ' + action)).steps[-1]
    assert step.trigger == trigger
    if 'INV' in condition:
        assert step.requires('M2', 'off')


@pytest.mark.parametrize('cpu,operation,reads,writes', [
    ('FX3U', 'MUL D1 K5 D80', {'D1'}, {'D80', 'D81'}),
    ('FX3U', 'DDIV D1 D3 D80', {'D1', 'D2', 'D3', 'D4'}, {'D80', 'D81', 'D82', 'D83'}),
    ('FX5U', 'DMUL D1 D3 D80', {'D1', 'D2', 'D3', 'D4'}, {'D80', 'D81', 'D82', 'D83'}),
    ('Q03UDV', 'D/ D1 D3 D80', {'D1', 'D2', 'D3', 'D4'}, {'D80', 'D81', 'D82', 'D83'}),
    ('FX3U', 'BMOV D5 D80 H3', {'D5', 'D6', 'D7'}, {'D80', 'D81', 'D82'}),
    ('FX5U', 'DFMOV D5 D80 K2', {'D5', 'D6'}, {'D80', 'D81', 'D82', 'D83'}),
    ('Q03UDV', 'FMOV D5 D80 K3', {'D5'}, {'D80', 'D81', 'D82'}),
])
def test_source_bound_word_extents(cpu, operation, reads, writes):
    step = build_scan_view(_source('LD M9 | ' + operation, cpu=cpu)).steps[-1]
    assert reads <= step.reads and writes <= step.writes
    dest = next(r for r in step.regions if r.access == 'write' and r.start == 80)
    assert (dest.space, dest.radix, dest.unit, dest.intervals) == ('D', 10, 'words', ((80, 79 + len(writes)),))


def test_word_bits_radix_and_dynamic_counts_are_distinct():
    step = build_scan_view(_source('LD X17 | OUT Y10')).steps[-1]
    assert (step.regions[0].radix, step.regions[0].start) == (8, 8)
    view = build_scan_view(_source('LD D21.A | OUT YAA', 'LD M4 | BMOV D4 D8 D91', cpu='Q03UDV'))
    assert view.steps[0].regions[0].bit_offset == 10
    assert (view.steps[1].regions[0].radix, view.steps[1].regions[0].start) == (16, 170)
    dest = next(r for r in view.steps[-1].regions if r.access == 'write')
    assert dest.length is None and not dest.intervals and dest.unknown == 'dynamic_length'


@pytest.mark.parametrize('contact,start', [('LD M8024', 1), ('LDI M8024', 10), ('LD M0 | AND M8024', 1),
                                          ('LD M0 | ANI M8024', 10)])
def test_block_copy_selector_uses_the_last_unchanged_contact(contact, start):
    step = build_scan_view(_source(contact + ' | BMOV D1 D10 K3')).steps[-1]
    assert step.writes == {f'D{i}' for i in range(start, start + 3)}
    assert 'M8024' in step.reads and 'bmov_direction' not in step.unknown
    dst, = [r for r in step.regions if r.access == 'write']
    assert dst.start == start and dst.length == 3


@pytest.mark.parametrize('contact,cfg', [
    ('LD M0', {}), ('LD M8024 | OR M10', {}), ('LD M8024 | RST M8024', {}),
    ('LD M8024', {'external_writes': ['M8024']})])
def test_no_false_direction_after_a_write_or_an_alternative_path(contact, cfg):
    step = build_scan_view(_source(contact + ' | BMOV D1 D10 K3', scan=cfg)).steps[-1]
    assert 'bmov_direction' in step.unknown
    assert step.writes == {'D1', 'D2', 'D3', 'D10', 'D11', 'D12'}
    assert {(r.start, r.length) for r in step.regions if r.access == 'write'} == {(1, 3), (10, 3)}


def test_wrapped_pointer_proves_strided_slots_without_filling_the_gaps():
    ir = _source('LD M8002 | LD< D39 K0 | OR>= D39 K16 | ANB | MOV K0 D39',
                 'LD M5 | MUL K4 D39 D100 | MOV D100 Z3',
                 'LD M5 | DMOV D5 D700Z3', 'LD M5 | INC D39 | AND>= D39 K16 | MOV K0 D39')
    store = next(s for s in build_scan_view(ir).steps if 'D700Z3' in s.writes)
    region = next(r for r in store.regions if r.access == 'write')
    assert region.stride == 4 and region.index == 'Z3' and 'Z3' in store.reads
    assert region.intervals == tuple((700 + i * 4, 701 + i * 4) for i in range(16))
    assert 'D700' not in store.writes


@pytest.mark.parametrize('scan,guard,expect', [
    ({'ranges': {'D40': [0, 3]}}, 'LD M0', ((12, 12), (16, 16), (20, 20), (24, 24))),
    ({}, 'LD>= D40 K0 | AND< D40 K3', ((12, 12), (16, 16), (20, 20))),
    ({}, 'LD>= D40 K0', ()), ({}, 'LD< D40 K5', ()),
    ({'ranges': {'D40': [0, 3]}, 'external_writes': ['D40']}, 'LD M0', ()),
    ({'ranges': {'D40': [0, 20000]}}, 'LD M0', ()),
])
def test_unbounded_or_external_input_never_becomes_zero_offset(scan, guard, expect):
    ir = _source(guard + ' | MUL D40 K4 D50 | MOV D50 Z1 | MOV D12Z1 D0', scan=scan)
    validate_plc_ir(ir, validate_ladder=False)
    view = build_scan_view(ir)
    region = next(r for r in view.steps[-1].regions if r.index)
    assert region.intervals == expect
    assert bool(region.unknown) == (not expect)
    if 'external_writes' in scan:
        assert any('external_write_order' in s.unknown for s in view.steps)


def test_guard_mismatch_and_intervening_index_write_invalidate_bounds():
    for prefix in ('LD X1 | MOV K2 Z2', 'LD M8000 | MOV K2 Z2 | LD X1 | MOV D50 Z2'):
        view = build_scan_view(_source(prefix, 'LD X2 | MOV D22 D20Z2'))
        assert next(r for r in view.steps[-1].regions if r.index).unknown == 'index_domain'


def test_no_total_order_across_interrupts_multiple_tasks_jumps_or_non_ladder_sources():
    ir = _source('LD M0 | SET M20', 'LD M20 | RST M0')
    for scan in ({'task_kind': 'interrupt'}, {'unordered_networks': [89]}):
        view = build_scan_view(ir, config={'scan': scan})
        assert 'task_order' in view.unknown and all(s.order is None for s in view.steps)
    ir['networks'][1]['task_id'] = 'other'
    assert 'cross_task' in build_scan_view(ir).unknown
    assert 'control_flow' in build_scan_view(_source('LD M0 | CJ P1')).unknown
    for payload in ({'st_text': 'A := TRUE;'}, {'connections': []}):
        with pytest.raises(PLCIRValidationError):
            build_scan_view(payload)


@pytest.mark.parametrize('cpu,op,kind,unit', [
    ('FX1', 'SFTL', 'M', 'bits'), ('FX3U', 'WSFRP', 'D', 'words'),
    ('FX5U', 'SFTL', 'M', 'bits'), ('Q03UDV', 'WSFL', 'D', 'words'),
    ('R04CPU', 'WSFR', 'D', 'words')])
def test_shift_regions_use_two_point_counts(cpu, op, kind, unit):
    source = _source(f'LD M9 | {op} {kind}1 {kind}20 K5 K2', cpu=cpu)
    step = build_scan_view(source).steps[-1]
    actual = {(r.start, r.access, r.unit, r.length) for r in step.regions if r.space == kind}
    assert {(1, 'read', unit, 2), (20, 'read', unit, 5), (20, 'write', unit, 5)} <= actual


def test_dynamic_fill_length_does_not_collapse_to_the_size_of_one_double_word():
    step = build_scan_view(_source('LD M9 | DFMOV D1 D20 D7', cpu='FX5U')).steps[-1]
    dest = next(r for r in step.regions if r.access == 'write' and r.start == 20)
    assert dest.length is None and dest.unknown == 'dynamic_length'
    assert {'D1', 'D2', 'D7'} <= step.reads


@pytest.mark.parametrize('contact,n', [('LDI M8161', 3), ('LD M8161', 5), ('LDI M8161 | OR M20', 5),
                                        ('LDI M8161 | SET M8161', 5)])
def test_byte_width_is_narrowed_only_by_an_unchanged_mode_contact(contact, n):
    step = build_scan_view(_source(contact + ' | CCD D0 D20 K5')).steps[-1]
    assert step.reads == {'M8161'} | {'D' + str(i) for i in range(n)}
    assert step.writes == {'D20', 'D21'}


@pytest.mark.parametrize('cpu,device,op,extent', [
    ('FX1N/FX1NC', 'T0', 'MOV', 1), ('FX3U', 'C200', 'DMOV', 1),
    ('FX3G', 'C0', 'DMOV', 2), ('L02/L02-P', 'ST0', 'MOV', 1),
    ('Q03UDV', 'ST0', 'DMOV', 2), ('FX5U', 'ST0', 'MOV', 1),
    ('FX5UC', 'LC0', 'DMOV', 1), ('FX5S', 'C0', 'DMOV', 2),
    ('R04CPU', 'LST0', 'DMOV', 1), ('L04HCPU', 'LT0', 'DMOV', 1),
    ('MXR300-16', 'LC0', 'DMOV', 1), ('MXF100-8', 'LT0', 'DMOV', 1)])
def test_dual_view_uses_numeric_storage_for_transfers_and_one_bit_for_contacts(cpu, device, op, extent):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from plc.scan_flow import _storage
    from plc.validation import _validate_source_operand_types

    spec = registry.resolve(op, cpu=cpu, operand_count=2)
    assert 'operand_types' in spec.verified_fields
    if '/' in cpu:
        assert not spec.st_call
    for args, role in (([device, 'D8'], 'read'), (['D8', device], 'write')):
        _validate_source_operand_types(spec, args, '$', cpu)
        reads, writes, regions, _, _ = _storage(op, args, cpu)
        points = reads if role == 'read' else writes
        values = [r for r in regions if r.space == device.rstrip('0123456789')]
        assert len(points) == extent and device in points
        assert [(r.unit, r.access, r.length) for r in values] == [('words', role, extent)]
    contact, = _storage('LD', [device], cpu)[2]
    assert (contact.unit, contact.length, contact.access) == ('bits', 1, 'read')


@pytest.mark.parametrize('cpu,operand', [
    ('FX5U', 'LC0'), ('R04CPU', 'LST0'), ('MXF100-8', 'LT0'), ('L04HCPU', 'LC0'),
    ('FX5U', 'M0'), ('Q03UDV', 'STS0'), ('FX3U', 'D0.A')])
def test_word_move_does_not_narrow_a_long_counter_or_accept_an_ordinary_contact(cpu, operand):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from plc.validation import _validate_source_operand_types, PLCJsonValidationError

    spec = registry.resolve('MOV', cpu=cpu, operand_count=2)
    with pytest.raises(PLCJsonValidationError):
        _validate_source_operand_types(spec, [operand, 'D10'], '$', cpu)


@pytest.mark.parametrize('cpu,head', [
    ('FX5S', 'LC0'), ('L04HCPU', 'LT0'), ('R04CPU', 'LST0'), ('MXR300-16', 'LC0')])
def test_long_timer_and_counter_cannot_be_used_as_a_bit_group_or_an_ordinary_coil(cpu, head):
    from plc.device_identity import digit_specified_operand_devices, digit_specified_operand_reference
    from plc.validation import _validate_element, PLCJsonValidationError
    for func in (digit_specified_operand_devices, digit_specified_operand_reference):
        with pytest.raises(ValueError, match='supported bit device head'):
            func('K4' + head, cpu, maximum_groups=4)
    with pytest.raises(PLCJsonValidationError):
        _validate_element({'type': 'COIL', 'address': head}, '$', ['COIL'], is_output=True, plc_model=cpu)
