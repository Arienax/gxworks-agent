# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound offline project transactions on the supplied warehouse sample."""
from copy import deepcopy
import ctypes
from dataclasses import replace
import json
import struct
import subprocess

import pytest
from hypothesis import given, settings, strategies as st

from gxw.integrity import inspect_project_integrity
from gxw.models import GXWFormatError
from gxw.offline_project import (
    edit_ladder_project, inspect_offline_project, read_offline_project, read_ordered_program,
)
from gxw.project_writer import write_project_replacements
from gxw.source_header import source_payload_offset
from gxw.token_encoder import encode_instruction
from gxw.token_pou import frame_token_pou, parse_token_pou
from tests.private_materials import require_private_path
from plc.target_identity import Q_CPUS, PARAMETER_ONLY


def _simple_labelled_copy(cpu='FX3U'):
    """Select the saved label flag for format tests. No native allocation is implied."""
    from gxw.project_templates import blank_ladder_baseline
    raw = blank_ladder_baseline(cpu)
    project = read_offline_project(raw)
    name, = [n for n in project.streams if n.endswith('.pji')]
    old = project.streams[name]
    offset = 0
    for _ in range(2):
        offset += 4 + struct.unpack_from('<I', old, offset)[0] * 2
    new = bytearray(old)
    struct.pack_into('<I', new, offset + 4, 1)
    return write_project_replacements(raw, {name: (project.mapping[name], old, bytes(new))}, invalidate=False).data


def _new_ladder_fb():
    cmd = dict(operation='create_ladder_fb', name='RunCtrl',
        declarations=[dict(name='RequestBit', class_name='VAR_INPUT', data_type='BOOL'),
                      dict(name='RunBit', class_name='VAR_OUTPUT', data_type='BOOL')],
        instructions=[dict(op='LD', args=["'RequestBit"]), dict(op='OUT', args=["'RunBit"])],
        calls=[dict(instance='InstA', arguments=dict(RequestBit='X0', RunBit='Y0')),
               dict(instance='InstB', arguments=dict(RequestBit='X1', RunBit='Y1'))])
    return dict(source_name='MAIN.Program.pou', command=cmd)


def test_ladder_fb_fx_labels_use_project_encoding_and_remain_distinct_from_devices():
    from gxw.token_listing import fx_operand_text
    from gxw.token_pou import LadderToken
    for name in ('运行许可', 'D0'):
        raw = encode_instruction('LD', ["'" + name], profile='fx3u', plc_model='FX3U', text_encoding='cp936')
        token = LadderToken(3, raw[3:])
        assert token.raw[1] == 0xdf
        assert fx_operand_text(token, text_encoding='cp936') == "'" + name
        with pytest.raises(GXWFormatError, match='encoding'):
            fx_operand_text(token)
    with pytest.raises(GXWFormatError, match='undecodable'):
        fx_operand_text(LadderToken(0, bytes.fromhex('04df8104')), text_encoding='cp936')
    with pytest.raises(GXWFormatError, match='label instruction form'):
        encode_instruction('CALL', ["'InstA"], profile='fx3u', plc_model='FX3U', text_encoding='cp936')


def test_ladder_fb_fx_labels_round_trip_contacts_coils_and_latches():
    from gxw.offline_edit import edit_offline_project
    edit = _new_ladder_fb()
    command = edit['command']
    command['declarations'].extend(
        dict(name=name, class_name='VAR', data_type='BOOL') for name in ('StoredBit', 'LatchedBit'))
    sequence = [
        ('LD', 'RequestBit'), ('OR', 'StoredBit'), ('AND', 'RequestBit'),
        ('ANI', 'LatchedBit'), ('OUT', 'StoredBit'),
        ('LDI', 'RequestBit'), ('ORI', 'StoredBit'), ('RST', 'LatchedBit'),
        ('LD', 'StoredBit'), ('SET', 'LatchedBit'),
        ('LD', 'LatchedBit'), ('OUT', 'RunBit'),
    ]
    command['instructions'] = [dict(op=op, args=["'" + name]) for op, name in sequence]
    result = edit_offline_project(_simple_labelled_copy(), [edit], save_policy='checked', target_model='FX3U')
    body = read_ordered_program(read_offline_project(result.data), 'RunCtrl.Program.pou')
    assert body['coverage']['parse_status'] == 'complete'
    assert [(r['op'], r['args']) for r in body['source_records']] == [
        (op, ["'" + name]) for op, name in sequence]


def test_ladder_fb_inline_st_requires_matched_local_and_generated_interface(monkeypatch):
    from types import SimpleNamespace
    from gxw import ladder_fb

    tag = '1234567890abcd01'
    owner, instance = 'I+ST_' + tag, '__IST_' + tag
    source = owner + '.Program.pou'
    value = SimpleNamespace(data_type='REAL', array_marker=0, class_code=1)
    kinds = {instance: ('Caller.lh', SimpleNamespace(data_type=owner)), 'Value': ('Caller.lh', value)}
    entries = [SimpleNamespace(name=name, class_code=cls, data_type=typ, record_id=i,
                               initial_value='', offset=i) for i, (name, cls, typ) in enumerate([
        ('__IST_EN_IN', 3, 'BOOL'), ('__IST_EN_OUT', 4, 'BOOL'), ('Value', 5, 'REAL')])]
    definition = dict(source_kind='project_labels', return_type_raw=None,
                      declarations=SimpleNamespace(rows=entries, owner_pou_status=0))
    sources = SimpleNamespace(label=kinds.get, local_table='Caller.lh',
        definition=lambda *_: ('ST.lh', definition), declaration_kind=lambda _: 'function_block',
        source_groups={source: dict(labels='ST.lh')}, source_streams={source: b'body'})
    monkeypatch.setattr(ladder_fb.ProjectCallableSources, 'from_project', lambda *_: sources)
    body = SimpleNamespace(text='\r\n'.join(ladder_fb._STB_HEADER) + '\r\nValue := Value + 1.0;')
    monkeypatch.setattr(ladder_fb, 'parse_st_pou', lambda _: body)
    rows = [f';FB BLK START {owner}({instance})', ('LD', ['M8000']), ('OUT', ["'___IST_EN_IN"]),
            ('LD', ["'_TRUE"]), ('DEMOV', ["'Value", "'_Value"]), ';FB START', ';FB_NAME ' + owner,
            ';INSTANCE_NAME ' + instance, ';FB IN_B:__IST_EN_IN', ';FB OUT___IST_EN_OUT:B',
            ';FB IN_E:Value', ';FB OUT_Value:E', ';FB END', ';FB BLK END']

    def read():
        records = [dict(record_index=i, kind='statement', text=r) if isinstance(r, str)
                   else dict(record_index=i, op=r[0], args=r[1]) for i, r in enumerate(rows)]
        call, = ladder_fb.ladder_fb_calls(SimpleNamespace(raw=b''), 'Caller', records,
                                         [dict(id='N1', raw_instructions=records)])
        return call

    call = read()
    assert call['binding_status'] == 'bound' and call['inline_st']
    _, eno, incoming, outgoing = call['bindings']
    assert eno['actual'] is None and eno['binding_kind'] == 'unconnected'
    assert outgoing['binding_kind'] == 'shared_in_out' and outgoing['actual'] == incoming['actual']
    assert outgoing['input_record_indices'] == [3, 4] and outgoing['record_indices'] == []
    value.data_type = 'DINT'
    assert read()['binding_status'] == 'partial'
    value.data_type = 'REAL'
    kinds['Value'] = ('Globals.gh', value)
    assert read()['binding_status'] == 'partial'
    kinds['Value'] = ('Caller.lh', value)
    rows.insert(-1, ('LD', ["'_TRUE"]))
    assert read()['binding_status'] == 'partial'
    rows.pop(-2)
    body.text = 'Value := 1.0;'
    assert read()['binding_status'] == 'partial'


def test_ladder_fb_registration_rebinds_two_calls_and_keeps_gaps_separate():
    from gxw.compiler_call_tree import parse_compiler_call_tree
    from gxw.ladder_fb import ladder_fb_calls
    from gxw.offline_edit import edit_offline_project
    from gxw.project_writer import sha256
    raw, edit = _simple_labelled_copy(), _new_ladder_fb()
    result = edit_offline_project(raw, [edit], save_policy='checked', target_model='FX3U')
    assert result.report['baseline_sha256'] == sha256(raw)
    assert result.report['output_sha256'] == sha256(result.data)
    project = read_offline_project(result.data)
    tree = parse_compiler_call_tree(project.streams['CallTree.dat'])
    def targets(index, source):
        node, = [n for n in tree.maps[index] if n.ascii_key == source]
        return {ref.ascii_key for ref in node.references}
    assert {'23, , , MAIN', '23, , , RUNCTRL'} <= targets(0, '5, , , [POU_POOL]')
    refs = {'27, , , RUNCTRL', '28, , RUNCTRL, INSTA', '28, , RUNCTRL, INSTB',
            '33, , , _REQUESTBIT', '33, , , _RUNBIT'}
    assert refs <= targets(1, '23, , , MAIN')
    for target in refs | {'23, , , RUNCTRL'}:
        assert '23, , , MAIN' in targets(2, target)
    for key in ('RunCtrl.Labels.lh', 'RunCtrl.Program.pou'):
        data = project.streams[key]
        assert struct.unpack_from('<I', data, source_payload_offset(data)-4)[0] == 1
    body = read_ordered_program(project, 'RunCtrl.Program.pou')
    assert body['selected']['unit_kind'] == 'function_block'
    assert body['coverage']['parse_status'] == 'complete'
    assert [row['args'] for row in body['source_records']] == [["'RequestBit"], ["'RunBit"]]
    main = inspect_offline_project(result.data, 'MAIN.Program.pou')
    assert main['coverage']['bound_fb_call_count'] == 2
    assert not main['coverage']['runtime_verified']
    assert main['fb_calls'] == result.report['created_fb_calls']
    assert [(c['instance'], [p['actual'] for p in c['bindings']]) for c in main['fb_calls']] == [
        ('InstA', ['X0', 'Y0']), ('InstB', ['X1', 'Y1'])]
    assert not set(main['fb_calls'][0]['network_ids']) & set(main['fb_calls'][1]['network_ids'])
    rows = main['source_records']
    rows[1] = dict(record_index=1, kind='opaque')
    first, second = ladder_fb_calls(project, 'MAIN.Program.pou', rows, main['networks'])
    assert first['binding_status'] == 'partial' and first['bindings'][0]['actual'] is None
    assert second['binding_status'] == 'bound'
    rows[0]['text'] = ';FB BLK START RunCtrl(Other)'
    first, second = ladder_fb_calls(project, 'MAIN.Program.pou', rows, main['networks'])
    assert first['binding_status'] == 'unresolved' and first['issues']
    assert ladder_fb_calls(project, 'MAIN.Program.pou', [dict(op='CALL', args=['P0'])], []) == []
    with pytest.raises(GXWFormatError, match='already exists'):
        edit_offline_project(result.data, [edit])
    with pytest.raises(GXWFormatError, match='binding'):
        edit_offline_project(result.data, [], save_policy='checked',
                             declaration_edits={'MAIN.Labels.lh': {'remove': ['InstB']}})


def test_ladder_fb_call_tree_preserves_other_callers_and_resource_section():
    from gxw.compiler_call_tree import parse_compiler_call_tree, register_call_tree_fb
    from gxw.project_templates import blank_fbd_baseline
    old = read_offline_project(blank_fbd_baseline('FX3U')).streams['CallTree.dat']
    tree = parse_compiler_call_tree(old)
    tail = struct.pack('<I', 3) + b'abc' + b'opaque'
    current = old[:tree.resource_offset] + tail
    for caller, name in [('FBD_MATRIX', 'ControlA'), ('Other', '控制')]:
        args = dict(name=name, encoding='cp936', caller=caller, instances=['InstA'], pins=['Value'])
        current = register_call_tree_fb(current, **args)
        assert register_call_tree_fb(current, **args) == current
    updated = parse_compiler_call_tree(current)
    assert current[updated.resource_offset:] == tail
    alias, = [n for n in updated.maps[2] if n.ascii_key == '33, , , _VALUE']
    assert [r.text() for r in alias.references] == ['23, , , FBD_MATRIX', '23, , , Other']
    assert any(n.kind_code == 28 and n.names[1].text() == '控制' for n in updated.maps[2])
    assert any(n.raw == old_node.raw for n in updated.maps[1] for old_node in tree.maps[1] if n.kind_code == 22)
    with pytest.raises(GXWFormatError):
        register_call_tree_fb(b'broken', **args)


def test_ladder_fb_wiring_rebinds_only_the_requested_site_and_checks_pending():
    from gxw.offline_edit import edit_offline_project
    from gxw.ladder_fb import verify_ladder_conversion
    edit = _new_ladder_fb()
    edit['command']['calls'].pop()
    raw = edit_offline_project(_simple_labelled_copy(), [edit]).data
    caller = edit['source_name']
    records = read_ordered_program(read_offline_project(raw), caller)['source_records']
    args = dict(RequestBit='X1', RunBit='Y1')
    add = dict(operation='wire_ladder_fb', name='RunCtrl', instance='InstB',
               before_record_index=len(records)-1, arguments=args)
    def apply(data, cmd):
        return edit_offline_project(data, [dict(source_name=caller, command=cmd)], save_policy='checked')
    for bad in (dict(add, before_record_index=2), dict(add, instance='InstA'),
                dict(add, before_record_index=len(records)), dict(add, arguments=dict(args, RunBit='X0'))):
        with pytest.raises(GXWFormatError):
            apply(raw, bad)
    for missing in (None, '', ' '):
        with pytest.raises(GXWFormatError, match='explicit'):
            edit_offline_project(raw, [dict(source_name=missing, command=add)])
    wired = apply(raw, add)
    first, second = wired.report['verified_fb_calls']
    assert first['caller'] == second['caller'] == caller
    assert second['start_record_index'] == len(records)-1
    change = dict(operation='rewire_ladder_fb', name='RunCtrl', instance='InstB',
                  start_record_index=second['start_record_index'], expected_arguments=args,
                  arguments=dict(RequestBit='X2', RunBit='Y2'))
    after = apply(wired.data, change)
    a, b = after.report['verified_fb_calls']
    assert a == first and [p['actual'] for p in b['bindings']] == ['X2', 'Y2']
    with pytest.raises(GXWFormatError, match='stale'):
        apply(after.data, change)
    with pytest.raises(GXWFormatError, match='pending'):
        verify_ladder_conversion(wired.data, wired.data)
    with pytest.raises(GXWFormatError, match='pin readback'):
        verify_ladder_conversion(wired.data, after.data)


def test_ladder_fb_uncalled_conversion_reports_origin_and_rejects_changed_body():
    from gxw.offline_edit import edit_offline_project
    from gxw.ladder_fb import verify_ladder_conversion
    original = _simple_labelled_copy()
    edit = _new_ladder_fb()
    edit['command'].pop('calls')
    created = edit_offline_project(original, [edit])
    name = 'RunCtrl.Program.pou'
    old, new = map(read_offline_project, (original, created.data))
    for logical in ['MAIN.Program.pou', 'MAIN.Labels.lh']:
        assert old.streams[logical] == new.streams[logical]
    change = dict(source_name=name, command=dict(instruction_edits=[
        dict(operation='replace', record_index=0, expected=dict(op='LD', args=["'RequestBit"]),
             instructions=[dict(op='LDI', args=["'RequestBit"])])]))
    modified = edit_offline_project(created.data, [change])
    assert created.report['ladder_fb_changes'] == {name: 'created'}
    assert modified.report['ladder_fb_changes'] == {name: 'modified'}
    for base, data, origin in [(original, created.data, 'created'), (created.data, modified.data, 'modified'),
                               (created.data, created.data, 'unchanged'), (None, created.data, 'unknown')]:
        report = verify_ladder_conversion(data, data, edit_base=base)
        row, = report['uncalled']
        assert report['matched_calls'] == 0 and report['converted'] == []
        assert row['source_name'] == name and row['change'] == origin
        assert row['before_body'] == row['body'] == row['before_labels'] == row['labels'] == row['status'] == 'pending'
    with pytest.raises(GXWFormatError, match='body changed'):
        verify_ladder_conversion(created.data, modified.data, edit_base=original)
    local = dict(name='NewState', data_type='BOOL', class_name='VAR')
    changed = edit_offline_project(created.data, [], declaration_edits={'RunCtrl.Labels.lh': {'upserts': [local]}})
    with pytest.raises(GXWFormatError, match='label declarations changed'):
        verify_ladder_conversion(created.data, changed.data)


def test_ladder_fb_unresolved_instance_cannot_turn_into_an_uncalled_definition(monkeypatch):
    from gxw import offline_project
    from gxw.offline_edit import edit_offline_project
    from gxw.ladder_fb import verify_ladder_conversion
    data = edit_offline_project(_simple_labelled_copy(), [_new_ladder_fb()]).data
    read = offline_project.read_ordered_program

    def unresolved(*args, **kwargs):
        result = read(*args, **kwargs)
        for call in result['fb_calls']:
            call.update(source_name=None, binding_status='partial')
        return result

    monkeypatch.setattr(offline_project, 'read_ordered_program', unresolved)
    with pytest.raises(GXWFormatError, match='unresolved'):
        verify_ladder_conversion(data, data)


def test_ladder_fb_two_bound_outputs_swapped_are_rejected(monkeypatch):
    from gxw import offline_edit, offline_project
    cmd = _new_ladder_fb()
    original = offline_project.read_ordered_program
    def swapped(*args, **kwargs):
        body = original(*args, **kwargs)
        if len(body['fb_calls']) == 2:
            a, b = [row['bindings'][-1] for row in body['fb_calls']]
            a['actual'], b['actual'] = b['actual'], a['actual']
        return body
    monkeypatch.setattr(offline_project, 'read_ordered_program', swapped)
    with pytest.raises(GXWFormatError, match='pin binding failed'):
        offline_edit.edit_offline_project(_simple_labelled_copy(), [cmd])


def test_repeated_instance_uses_source_at_each_call_not_final_allocation():
    from gxw.ladder_fb import _assign, binding_signature, call_identity
    sites = {}
    for start, actual in ((1, 'K123'), (3, 'D200')):
        pin = dict(direction='input', formal='iUnitNo', data_type='INT', actual=None, record_indices=[])
        rows = [dict(op='LD', args=["'_TRUE"], record_index=start),
                dict(op='MOV', args=[actual, "'_iUnitNo"], record_index=start+1)]
        assert _assign(rows, {('input', 'iunitno'): pin}, 'input') == []
        site = dict(caller='MAIN.Program.pou', start_record_index=start, instance='Shared',
                    definition='Sample', bindings=[pin])
        sites[call_identity(site)] = binding_signature(site)
    assert [pins[0][-1] for pins in sites.values()] == ['K123', 'D200']


@pytest.mark.parametrize('cpu', ['Q03UDV', 'L02'])
@pytest.mark.parametrize('kind,move,src,marker', [
    ('INT', 'MOV', 'K-3', 'W'), ('DINT', 'DMOV', 'D100', 'D'), ('REAL', 'EMOV', 'D100', 'E')])
def test_ladder_fb_numeric_transfers_use_external_markers(cpu, kind, move, src, marker):
    from gxw.fb_registration import _ladder_call
    from gxw.callable_sources import ProjectCallableSources
    from gxw.project_templates import blank_fbd_baseline
    from gxw.token_encoder import encode_text_record
    from gxw.token_profiles import source_token_profile
    raw = blank_fbd_baseline(cpu)
    source = ProjectCallableSources.from_project(raw, read_offline_project(raw).select()['source_name'])
    formals = [dict(name=n, class_name=cl, data_type=kind)
               for n, cl in [('InValue', 'VAR_INPUT'), ('OutValue', 'VAR_OUTPUT')]]
    rows, pins = _ladder_call('Transfer', 'InstA', formals, dict(InValue=src, OutValue='D200'), source)
    assert pins == (('input', 'InValue', kind, src), ('output', 'OutValue', kind, 'D200'))
    assert [(r['op'], r['args']) for r in rows if 'op' in r] == [
        ('LD', ["'_TRUE"]), (move, [src, "'_InValue"]), ('LD', ["'_TRUE"]), (move, ["'_OutValue", 'D200'])]
    statements = [r for r in rows if 'text' in r]
    assert [r['text'] for r in statements[4:6]] == [f';FB IN_{marker}:InValue', f';FB OUT_OutValue:{marker}']
    for r in statements:
        encoded = encode_text_record('statement', r['text'], text_encoding='cp936',
                                     profile=source_token_profile(cpu), storage_flag=r.get('flag'))
        assert encoded[2] == 1  # Mixed Q/L integrated and external FB markers produce C9506 on rebuild.
    for wrong in (dict(InValue='K32768', OutValue='D200'), dict(InValue=src, OutValue='Y0')):
        with pytest.raises(GXWFormatError):
            _ladder_call('Transfer', 'InstA', formals, wrong, source)


def test_ladder_fb_draft_cannot_orphan_an_existing_instance():
    from gxw.offline_edit import edit_offline_project
    raw = edit_offline_project(_simple_labelled_copy(), [_new_ladder_fb()]).data
    with pytest.raises(GXWFormatError, match='binding'):
        edit_offline_project(raw, [], save_policy='draft',
                             declaration_edits={'MAIN.Labels.lh': {'remove': ['InstB']}})


def test_ladder_fb_same_marker_type_change_requires_affected_caller():
    from gxw.offline_edit import edit_offline_project
    port = dict(name='InValue', class_name='VAR_INPUT', data_type='INT')
    cmd = dict(operation='create_ladder_fb', name='IntBlock',
               declarations=[port, dict(name='OutValue', class_name='VAR_OUTPUT', data_type='INT')],
               instructions=[dict(op='LD', args=['SM400']), dict(op='MOV', args=["'InValue", "'OutValue"])],
               calls=[dict(instance='ValueA', arguments=dict(InValue='D100', OutValue='D101'))])
    raw = edit_offline_project(_simple_labelled_copy('Q03UDV'), [dict(source_name='MAIN.Program.pou', command=cmd)]).data
    # INT and WORD both use W in the statement and MOV in the transfer.
    with pytest.raises(GXWFormatError, match='affected caller'):
        edit_offline_project(raw, [], save_policy='draft',
                             declaration_edits={'IntBlock.Labels.lh': {'upserts': [dict(port, data_type='WORD')]}})


def test_ladder_fb_partial_site_still_belongs_to_changed_definition(monkeypatch):
    from types import SimpleNamespace
    from gxw import offline_project
    from gxw.ladder_fb import check_affected_callers
    owner = dict(source_name='Main.Program.pou', unit_kind='program', language='ladder')
    original = SimpleNamespace(sources=lambda: [owner])
    call = dict(binding_status='partial', definition_table='OldBlock.Labels.lh')
    monkeypatch.setattr(offline_project, 'read_ordered_program', lambda *_: dict(fb_calls=[call]))
    check_affected_callers(original, original, {'Other.Labels.lh'}, set())
    with pytest.raises(GXWFormatError, match='affected caller'):
        check_affected_callers(original, original, {'OldBlock.Labels.lh'}, set())


def test_ladder_fb_transfer_order_is_checked_apart_from_bound_values():
    from gxw.ladder_fb import check_transfer_order

    inputs = [dict(direction='input', formal='Request', record_indices=[1, 2]),
              dict(direction='input', formal='Value', record_indices=[3, 4])]
    out = dict(direction='output', formal='Done', record_indices=[10, 11])
    call = dict(start_record_index=0, end_record_index=12, bindings=[inputs[0], out, inputs[1]])
    check_transfer_order(call)
    inputs[0]['record_indices'], inputs[1]['record_indices'] = [3, 4], [1, 2]
    with pytest.raises(GXWFormatError, match='transfer order'):
        check_transfer_order(call)


def test_ladder_fb_interleaves_interface_rows_without_interleaving_int_transfers():
    from gxw.fb_registration import _ladder_call
    from gxw.callable_sources import ProjectCallableSources
    from gxw.project_templates import blank_fbd_baseline
    raw = blank_fbd_baseline('Q03UDV')
    source = ProjectCallableSources.from_project(raw, read_offline_project(raw).select()['source_name'])
    formals = [dict(name=prefix + suffix, class_name=group, data_type='INT')
               for prefix, group in (('In', 'VAR_INPUT'), ('Out', 'VAR_OUTPUT')) for suffix in ('Left', 'Right')]
    args = dict(InLeft='-3', InRight='D100', OutLeft='D101', OutRight='D102')
    rows, pins = _ladder_call('Transfer', 'FirstInst', formals, args, source)
    assert [r['text'] for r in rows if r.get('text', '').startswith((';FB IN_', ';FB OUT_'))] == [
        ';FB IN_W:InLeft', ';FB OUT_OutLeft:W', ';FB IN_W:InRight', ';FB OUT_OutRight:W']
    assert [r['args'] for r in rows if r.get('op') == 'MOV'] == [
        ['K-3', "'_InLeft"], ['D100', "'_InRight"], ["'_OutLeft", 'D101'], ["'_OutRight", 'D102']]
    assert [p[1] for p in pins] == list(args)
    with pytest.raises(GXWFormatError, match='alias'):
        _ladder_call('Transfer', '_InRight', formals, args, source)


def test_ladder_fb_unrelated_registration_cannot_change_an_earlier_call(monkeypatch):
    from gxw import offline_edit, offline_project
    raw = offline_edit.edit_offline_project(_simple_labelled_copy(), [_new_ladder_fb()]).data
    extra = _new_ladder_fb()
    extra['command'].update(name='ExtraCtrl', calls=[dict(instance='InstC', arguments=dict(RequestBit='X2', RunBit='Y2'))])
    original = offline_project.read_ordered_program
    def swapped(*args, **kwargs):
        body = original(*args, **kwargs)
        if len(body['fb_calls']) == 3:
            body['fb_calls'][0]['bindings'][-1]['actual'] = 'Y1'
        return body
    monkeypatch.setattr(offline_project, 'read_ordered_program', swapped)
    with pytest.raises(GXWFormatError, match='pin binding failed'):
        offline_edit.edit_offline_project(raw, [extra])


def test_ladder_fb_wiring_allows_first_fend_and_rejects_later_end():
    from gxw.offline_edit import edit_offline_project
    cmd = _new_ladder_fb()
    caller = cmd['source_name']
    instance = cmd['command'].pop('calls')[0]
    raw = edit_offline_project(_simple_labelled_copy(), [cmd]).data
    split = edit_ladder_project(raw, caller, [dict(operation='insert_before', record_index=0,
        expected=dict(op='END', args=[]), instructions=[dict(op='FEND', args=[])])]).data
    def connect(index):
        change = dict(operation='wire_ladder_fb', name='RunCtrl', before_record_index=index, **instance)
        return edit_offline_project(split, [dict(source_name=caller, command=change)])
    with pytest.raises(GXWFormatError, match='FEND'):
        connect(1)
    saved = read_ordered_program(read_offline_project(connect(0).data), caller)
    assert [row['op'] for row in saved['source_records'][-2:]] == ['FEND', 'END']
    assert saved['fb_calls'][0]['start_record_index'] == 0


def _dual_fbd_project():
    from gxw.fb_registration import register_fb
    from gxw.object_model import generate_object_project
    from gxw.project_templates import blank_fbd_baseline
    raw = register_fb(blank_fbd_baseline('Q04UDV'), 'LatchFB', 'fbd').data
    body = dict(program='LatchFB.Program.pou', declaration_edits={'LatchFB.Labels.lh': {'upserts': [
        dict(name='SignalBit', class_name='VAR_INPUT', data_type='BOOL'),
        dict(name='StateBit', class_name='VAR_OUTPUT', data_type='BOOL')]}}, networks=[dict(nodes=[
        dict(kind='left_rail', id='rail'), dict(id='start', template='contact', symbol='SignalBit'),
        dict(id='hold', template='coil', symbol='StateBit')], wires=[
        {'from': 'rail.OUT', 'to': 'start.IN'}, {'from': 'start.OUT', 'to': 'hold.IN'}])])
    raw = generate_object_project(body, baseline=raw).data
    return _wire_fbd_instances(raw)


def _dual_st_project(text='StateBit := SignalBit;'):
    from gxw.fb_registration import create_st_fb
    from gxw.project_templates import blank_fbd_baseline

    cmd = dict(operation='create_st_fb', source_name='LatchFB', st_text=text, declarations=[
        dict(name='SignalBit', class_name='VAR_INPUT', data_type='BOOL'),
        dict(name='StateBit', class_name='VAR_OUTPUT', data_type='BOOL')])
    return _wire_fbd_instances(create_st_fb(blank_fbd_baseline('Q04UDV'), cmd, save_policy='checked').data)


def _wire_fbd_instances(raw):
    from gxw.object_model import generate_object_project

    nets = [dict(nodes=[dict(id='src'+k, template='input', symbol=f'X{i}'),
                        dict(id='call'+k, template='function_block:LatchFB', symbol='Inst'+k),
                        dict(id='sink'+k, template='output', symbol=f'Y{i}')], wires=[
        {'from': f'src{k}.OUT', 'to': f'call{k}.SignalBit'}, {'from': f'call{k}.StateBit', 'to': f'sink{k}.IN'}])
        for i, k in enumerate('AB')]
    caller = read_offline_project(raw).select()
    result = generate_object_project(dict(program=caller['source_name'], networks=nets), baseline=raw)
    return result.data


@pytest.mark.parametrize('make', [_dual_fbd_project, _dual_st_project])
def test_fbd_new_instances_join_both_call_tree_maps_without_ld_aliases(make):
    from gxw.compiler_call_tree import parse_compiler_call_tree
    project = read_offline_project(make())
    caller = project.select()
    tree = parse_compiler_call_tree(project.streams['CallTree.dat'])
    refs = [{n.ascii_key: {r.ascii_key for r in n.references} for n in nodes} for nodes in tree.maps]
    key = '23, , , ' + caller['name'].upper()
    expected = {'27, , , LATCHFB', '28, , LATCHFB, INSTA', '28, , LATCHFB, INSTB'}
    assert refs[1][key] == expected
    assert all(key in refs[2][k] for k in expected | {'23, , , LATCHFB'})


def _break_reverse_reference(raw, instance):
    from gxw.compiler_call_tree import parse_compiler_call_tree
    p = read_offline_project(raw)
    name = 'CallTree.dat'
    data = p.streams[name]
    node, = [n for n in parse_compiler_call_tree(data).maps[2]
             if n.kind_code == 28 and n.names[2].ascii_key == instance.upper()]
    ref, = node.references
    changed = bytearray(data)
    changed[ref.offset + len(ref.raw) - 1] ^= 1
    return write_project_replacements(raw, {name: (p.mapping[name], data, bytes(changed))}, invalidate=False).data


def test_structured_fbd_conversion_checks_st_body_caller_and_declarations(monkeypatch):
    from gxw import fb_conversion

    raw = _dual_st_project()
    assert fb_conversion.has_fb_definitions(raw)
    caller = read_offline_project(raw).select()['name']
    names = {owner + suffix for owner in (caller, 'LatchFB') for suffix in ('.Program.pou', '.Labels.lh')}
    for pending in names:
        monkeypatch.setattr(fb_conversion, 'conversion_state',
                            lambda p, name: 'pending' if name == pending else 'converted')
        with pytest.raises(GXWFormatError, match='pending: ' + pending):
            fb_conversion.verify_fb_conversions(raw, raw)
    monkeypatch.setattr(fb_conversion, 'conversion_state', lambda *_: 'converted')
    result = fb_conversion.verify_fb_conversions(raw, raw)
    assert result == {'fbd_fb_conversion': dict(converted=sorted(names), matched_calls=2,
                                                callee_languages=['st'], instance_count=2)}
    with pytest.raises(GXWFormatError, match='CallTree.dat'):
        fb_conversion.verify_fb_conversions(raw, _break_reverse_reference(raw, 'InstB'))
    with pytest.raises(GXWFormatError, match='ST FB body changed'):
        fb_conversion.verify_fb_conversions(raw, _dual_st_project('StateBit := NOT SignalBit;'))


def test_structured_fbd_conversion_compares_graph_and_both_instances(monkeypatch):
    from gxw import fb_conversion
    from gxw.object_model import generate_object_project

    raw = _dual_fbd_project()
    with pytest.raises(GXWFormatError, match='FBD FB.*pending'):
        fb_conversion.verify_fb_conversions(raw, raw)
    # Isolate graph and registration checks without manufacturing a native save.
    monkeypatch.setattr(fb_conversion, 'conversion_state', lambda *_: 'converted')
    result = fb_conversion.verify_fb_conversions(raw, raw)
    assert set(result) == {'fbd_fb_conversion'}
    proof = result['fbd_fb_conversion']
    assert proof['matched_calls'] == proof['instance_count'] == 2 and len(proof['converted']) == 4
    with pytest.raises(GXWFormatError, match='CallTree.dat'):
        fb_conversion.verify_fb_conversions(raw, _break_reverse_reference(raw, 'InstB'))
    different = dict(program='LatchFB.Program.pou', networks=[dict(nodes=[
        dict(kind='left_rail', id='rail'), dict(id='start', template='contact_nc', symbol='SignalBit'),
        dict(id='hold', template='coil', symbol='StateBit')], wires=[
        {'from': 'rail.OUT', 'to': 'start.IN'}, {'from': 'start.OUT', 'to': 'hold.IN'}])])
    changed = generate_object_project(different, baseline=raw).data
    with pytest.raises(GXWFormatError, match='FBD graph changed'):
        fb_conversion.verify_fb_conversions(raw, changed)


@pytest.mark.parametrize('cpu', ['Q04UDV', 'L02'])
def test_structured_ladder_fb_preserves_body_registration_and_pointer_range(cpu, monkeypatch):
    from gxw import fb_conversion
    from gxw.offline_edit import edit_offline_project
    from gxw.project_templates import blank_fbd_baseline, blank_ladder_baseline

    # Synthetic structured container with an empty instruction body. Keep
    # its own POU envelope, CPU parameters, local table and task registration.
    project = read_offline_project(blank_fbd_baseline(cpu))
    name = project.select()['source_name']
    old = project.streams[name]
    empty = read_offline_project(blank_ladder_baseline('Q03UDV')).streams['MAIN.Program.pou']
    token = old[:source_payload_offset(old)] + empty[source_payload_offset(empty):]
    base = write_project_replacements(project.raw, {name: (project.mapping[name], old, token)}, invalidate=False).data
    raw = edit_offline_project(base, [dict(_new_ladder_fb(), source_name=name)]).data
    target = 'RunCtrl.Program.pou'
    edit = dict(operation='replace', record_index=0, expected=dict(op='LD', args=["'RequestBit"]),
                instructions=[dict(op='LDI', args=["'RequestBit"])])
    changed = edit_ladder_project(raw, target, [edit]).data
    saved = read_offline_project(changed)
    for key in ('Param.wpa', next(k for k in project.streams if k.endswith('.prj'))):
        assert saved.streams[key] == project.streams[key]
    assert saved.streams[name] == read_offline_project(raw).streams[name]
    monkeypatch.setattr(fb_conversion, 'conversion_state', lambda *_: 'converted')
    proof = fb_conversion.verify_fb_conversions(changed, changed)
    assert set(proof) == {'ladder_fb_conversion'} and proof['ladder_fb_conversion']['matched_calls'] == 2
    with pytest.raises(GXWFormatError, match='instructions or step widths'):
        fb_conversion.verify_fb_conversions(changed, raw)
    with pytest.raises(GXWFormatError, match='CallTree.dat'):
        fb_conversion.verify_fb_conversions(changed, _break_reverse_reference(changed, 'InstA'))


def test_ladder_fb_rejects_wrong_target_unbound_arguments_and_ambiguous_instances():
    from gxw.offline_edit import edit_offline_project
    from gxw.project_templates import blank_ladder_baseline
    unlabelled = blank_ladder_baseline('FX3U')
    edit = _new_ladder_fb()
    assert not read_offline_project(unlabelled).select()['capabilities']['fb_creation']['operations']
    with pytest.raises(GXWFormatError, match='labels enabled'):
        edit_offline_project(unlabelled, [edit])
    raw = _simple_labelled_copy()
    with pytest.raises(GXWFormatError, match='target CPU'):
        edit_offline_project(raw, [edit], target_model='Q03UDV')
    with pytest.raises(GXWFormatError, match='stale'):
        edit_offline_project(raw, [edit], expected_sources={'MAIN.Program.pou': b'changed'})
    edit['command']['calls'][1]['instance'] = 'insta'
    with pytest.raises(GXWFormatError, match='already in use'):
        edit_offline_project(raw, [edit])
    edit['command']['calls'][0]['arguments'].pop('RunBit')
    with pytest.raises(GXWFormatError, match='one argument'):
        edit_offline_project(raw, [edit])
    edit['command']['calls'] = []
    edit['command']['instructions'][0]['args'] = ["'Missing"]
    with pytest.raises(GXWFormatError, match='binding'):
        edit_offline_project(raw, [edit], save_policy='checked')


def test_ladder_fb_visible_registration_readback_and_plan_scope():
    from gxw.fb_registration import register_fb
    from gxw.visible_engineering import verify_authoring_readback
    from application.native_engineering import normalize_native_plan, native_plan_modes
    raw = _simple_labelled_copy()
    cmd = dict(operation='create_ladder_fb', source_name='VisibleBlock')
    plan = dict(schema_version=1, commands=[cmd, dict(operation='save')])
    assert native_plan_modes(normalize_native_plan(plan, plc_model='FX3U')) == {'ladder'}
    assert normalize_native_plan(plan, plc_model='FX3U/FX3UC') == plan
    with pytest.raises(ValueError, match='mixed'):
        normalize_native_plan(dict(schema_version=1, commands=[cmd, dict(operation='create_st_fb')]))
    registered = register_fb(raw, 'VisibleBlock', 'ladder')
    assert verify_authoring_readback(raw, cmd, registered.data)['status'] == 'matched'
    with pytest.raises(GXWFormatError):
        verify_authoring_readback(raw, cmd, raw)


@pytest.mark.parametrize('prefix,counts', [
    ('030003049c0004032003049d000403fe03030003049c0104032003049d0104', (1, 1, 0)),
    ('03fe03', (0, 0, 1)),
])
def test_ladder_fb_network_counts_preserve_known_circuits_and_unknown_indices(prefix, counts):
    from gxw.project_templates import blank_ladder_baseline
    raw = blank_ladder_baseline('FX3U')
    project = read_offline_project(raw)
    name = 'MAIN.Program.pou'
    old = project.streams[name]
    start = frame_token_pou(old).body_offset
    added = bytes.fromhex(prefix)
    new = bytearray(old[:start] + added + old[start:])
    for offset in (start - 24, start - 20):
        struct.pack_into('<I', new, offset, struct.unpack_from('<I', old, offset)[0] + len(added))
    saved = write_project_replacements(raw, {name: (project.mapping[name], old, bytes(new))}).data
    current = inspect_offline_project(saved, name)
    coverage = current['coverage']
    assert coverage['parse_status'] == 'partial'
    assert tuple(coverage[key + '_network_count'] for key in ('parsed', 'partial', 'unparsed')) == counts
    assert sum(counts) == coverage['network_count']
    gap, = coverage['unknown_instructions']
    assert gap['raw_hex'] == '03fe03'
    assert [i for n in current['networks'] for i in n['unknown_record_indices']] == [gap['record_index']]
    assert [row for n in current['networks'] for row in n['raw_instructions']] == current['source_records']


def q_source_with_opaque_record(cpu):
    from tests.test_gxw_offline_application import q_native_origin_projects
    raw = q_native_origin_projects()[cpu]
    project = read_offline_project(raw)
    ordered = read_ordered_program(project)
    name = ordered['selected']['source_name']
    source = project.streams[name]
    frame = frame_token_pou(source)
    unknown = bytes.fromhex('03fe03')  # Unassigned, framed Q instruction header.
    changed = bytearray(source[:frame.body_offset] + unknown + source[frame.body_offset:])
    for offset in (frame.body_offset - 24, frame.body_offset - 20):
        struct.pack_into('<I', changed, offset, struct.unpack_from('<I', source, offset)[0] + len(unknown))
    return write_project_replacements(raw, {name: (project.mapping[name], source, bytes(changed))}).data, name


@pytest.mark.private_materials
@pytest.mark.parametrize('cpu', ['Q00J', 'Q02/Q02H', 'Q02PH', 'Q00UJ', 'Q03UDV'])
@pytest.mark.parametrize('language', ['ladder', 'sfc'])
def test_q_program_and_sfc_child_report_stack_errors_and_preserve_old_diagnostics(cpu, language):
    from gxw.offline_edit import edit_offline_project
    if language == 'ladder':
        from tests.test_gxw_offline_application import q_native_origin_projects
        raw = q_native_origin_projects()[cpu]
        name = read_ordered_program(read_offline_project(raw))['selected']['source_name']
        def records(data):
            return read_ordered_program(read_offline_project(data), name)['source_records']
        def command(edit):
            return dict(source_name=name, command=dict(instruction_edits=[edit]))
    else:
        import zipfile
        from gxw.sfc_pou import read_sfc_project_context
        from gxw.token_profiles import source_token_profile
        with zipfile.ZipFile(require_private_path('research/' + 'evidence/gxw-sfc-cpu-menus-20261014.zip')) as archive:
            origin = next(row for row in json.loads(archive.read('menu-cases.json'))['cases'] if row['menu'] == cpu)
            raw = archive.read(origin['check'] + '/input.gxw')
        context = read_sfc_project_context(raw)
        name = context.program_name
        child_name = context.source.layout['actions'][0]['registrations'][0]['zoom']
        def records(data):
            model = read_sfc_project_context(data).object_model(token_profile=source_token_profile(cpu, language='sfc'))
            child = next(row for row in model['children'] if row['kind'] == 'zoom' and row['name'] == child_name)
            return [dict(row, record_index=index) for index, row in enumerate(child['records'])]
        def command(edit):
            return dict(source_name=name, command=dict(child_edits=[dict(kind='zoom', name=child_name,
                instruction_edits=[edit])]))
    first = next(row for row in records(raw) if row.get('op') == 'LD') if language == 'ladder' else records(raw)[0]
    invalid = command(edit_for(first, instructions=[dict(op='ORB', args=[])]))
    with pytest.raises(GXWFormatError, match='stack underflow'):
        edit_offline_project(raw, [invalid], save_policy='checked')
    draft = edit_offline_project(raw, [invalid], save_policy='draft')
    assert draft.report['artifact_state'] == 'draft'
    check = next(row for row in draft.report['source_checks'] if row['source'] == name)
    assert check['status'] == 'failed' and check['introduced_errors'][0]['code'] == 'TOKEN_INSTRUCTION'
    assert 'stack underflow' in check['introduced_errors'][0]['message']
    target = next(row for row in records(draft.data) if row.get('op') == 'ORB')
    shifted = edit_offline_project(draft.data, [command(edit_for(target, 'insert_before', [dict(op='NOP', args=[])]))],
                                   save_policy='checked')
    check = next(row for row in shifted.report['source_checks'] if row['source'] == name)
    assert check['status'] == 'failed' and check['introduced_errors'] == []
    assert shifted.report['artifact_state'] == 'draft'
    target = next(row for row in records(shifted.data) if row.get('op') == 'ORB')
    repaired = edit_offline_project(shifted.data, [command(edit_for(target,
        instructions=[dict(op=first['op'], args=first['args'])]))], save_policy='checked')
    assert not any(finding['severity'] == 'error' for check in repaired.report['source_checks']
                   for finding in check.get('findings', []))


@pytest.mark.private_materials
@pytest.mark.parametrize('cpu', [cpu for cpu in Q_CPUS if cpu not in PARAMETER_ONLY])
def test_each_q_preserves_unknown_records_while_editing_known_source(cpu):
    from gxw.diagnostic_sources import bind_native_ladder_candidate
    raw, name = q_source_with_opaque_record(cpu)
    before = read_ordered_program(read_offline_project(raw), name)
    assert before['coverage']['parse_status'] == 'partial'
    first = next(row for row in before['source_records'] if row.get('op') == 'LD')
    result = edit_ladder_project(raw, name, [edit_for(first, instructions=[dict(op='LD', args=['M2'])])],
                                 save_policy='draft')
    after = read_ordered_program(read_offline_project(result.data), name)
    assert after['source_records'][0]['raw_hex'] == before['source_records'][0]['raw_hex'] == '03fe03'
    assert after['coverage']['parse_status'] == 'partial'
    assert [row['raw_hex'] for row in after['source_records'] if row['record_index'] != first['record_index']] == [
        row['raw_hex'] for row in before['source_records'] if row['record_index'] != first['record_index']]
    with pytest.raises(GXWFormatError, match='unsupported source records'):
        bind_native_ladder_candidate(result.data, after['program_ir'], name)


@pytest.mark.private_materials
@settings(max_examples=20, deadline=None, derandomize=True)
@given(cpu=st.sampled_from(['Q00J', 'Q02/Q02H', 'Q02PH', 'Q00UJ', 'Q03UDV']),
       edits=st.lists(st.tuples(st.integers(1, 200), st.integers(1, 3)), min_size=1, max_size=4))
def test_q_edit_sequences_keep_original_record_order_and_unknown_bytes(cpu, edits):
    raw, name = q_source_with_opaque_record(cpu)
    for address, count in edits:
        before = read_ordered_program(read_offline_project(raw), name)
        first = next(row for row in before['source_records'] if row.get('op') == 'LD')
        end = next(row for row in before['source_records'] if row.get('op') == 'END')
        changed = edit_ladder_project(raw, name, [
            edit_for(first, instructions=[dict(op='LD', args=[f'M{address}'])]),
            edit_for(end, 'insert_before', [dict(op='NOP', args=[])] * count)], save_policy='draft').data
        after = read_ordered_program(read_offline_project(changed), name)
        assert next(row for row in after['source_records'] if row.get('op') == 'LD')['args'] == [f'M{address}']
        retained = [row['raw_hex'] for row in before['source_records'] if row['record_index'] != first['record_index']]
        inserted = after['source_records'][end['record_index']:end['record_index'] + count]
        assert [(row['op'], row['args']) for row in inserted] == [('NOP', [])] * count
        assert [row['raw_hex'] for index, row in enumerate(after['source_records'])
                if index != first['record_index'] and not end['record_index'] <= index < end['record_index'] + count] == retained
        raw = changed


@pytest.fixture(scope="module", autouse=True)
def no_external_processes():
    def forbidden(*args, **kwargs):
        raise AssertionError("offline project operations must not start external/native processes")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(ctypes, "CDLL", forbidden)
    monkeypatch.setattr(ctypes, "WinDLL", forbidden)
    monkeypatch.setenv("GXWORKS2_INSTALL_DIR", "Z:/missing-gxworks2-for-offline-tests")
    yield
    monkeypatch.undo()


@pytest.fixture(scope="module")
def warehouse():
    path = require_private_path('research/fixtures/gxw-offline/warehouse/warehouse.gxw')
    raw = path.read_bytes()
    project = read_offline_project(raw)
    ordered = read_ordered_program(project)
    assert len(ordered["listing"].instructions) == 155
    assert len(ordered["raw_networks"]) == 9
    assert len(ordered["device_comments"]) == 22
    return path, raw, project, ordered


def edit_for(record, operation="replace", instructions=None):
    return {"operation": operation, "record_index": record["record_index"],
            "expected": {"op": record["op"], "args": list(record["args"])},
            "instructions": list(instructions or [])}


def raw_records(ordered):
    return [bytes.fromhex(record["raw_hex"]) for record in ordered["source_records"]]


def reread(result):
    project = read_offline_project(result.data)
    return project, read_ordered_program(project)


def assert_other_streams_equal(before, after, changed):
    assert before.mapping == after.mapping
    assert before.streams.keys() == after.streams.keys()
    assert {name: data for name, data in before.streams.items() if name not in changed} == {
        name: data for name, data in after.streams.items() if name not in changed}
    assert {name: data for name, data in before.outer.items() if name not in {"_hdb", "history.xml", "Project.gd2"}} == {
        name: data for name, data in after.outer.items() if name not in {"_hdb", "history.xml", "Project.gd2"}}
    assert inspect_project_integrity(after.outer)["status"] in {"absent", "verified"}


@pytest.mark.private_materials
def test_inspection_keeps_all_source_instructions_networks_comments_and_order(warehouse):
    _, raw, project, ordered = warehouse
    report = inspect_offline_project(raw)
    assert report["write_backend"] == "offline" and report["native_required"] is False
    assert report["native_compile"] == "not_run" and report["runtime_verified"] is False
    assert report["cpu_menu"] == "FX3U/FX3UC" and report["codepage"] == 936
    assert report["selected_source"]["source_name"] == "MAIN.Program.pou"
    assert report["coverage"]["parse_status"] == "complete"
    native = [(record.mnemonic, list(record.args)) for record in ordered["listing"].instructions]
    networks = [(record["op"], record["args"]) for network in report["networks"]
                for record in network["raw_instructions"]]
    assert networks == native and len(networks) == 155
    import json
    from application.project_review import review_bytes
    review = review_bytes(raw)
    instructions = json.loads(review.content['programs/MAIN/ladder.json'])
    assert [(r['op'], r['args']) for r in instructions if 'op' in r] == native
    comments = json.loads(review.content['comments/COMMENT.qcd.json'])
    assert {row['device']: row['text'] for row in comments if row['device'] and row['text']} == project.comments()[0]
    assert [op for op, _ in networks if op in {"MPS", "MRD", "MPP"}] == [
        record.mnemonic for record in ordered["listing"].instructions if record.mnemonic in {"MPS", "MRD", "MPP"}]
    assert ordered["program_ir"] is not None
    assert project.raw == raw


@pytest.mark.private_materials
def test_noop_instruction_and_empty_transaction_return_original_bytes(warehouse):
    _, raw, _, ordered = warehouse
    first = next(record for record in ordered["source_records"] if record.get("op") == "MOV")
    noop = edit_for(first, instructions=[{"op": first["op"], "args": list(first["args"])}])
    for edits in ([], [noop]):
        saved = edit_ladder_project(raw, "MAIN", edits)
        assert saved.data == raw
        assert saved.report["validation"]["compile_state"] == "unchanged"


@pytest.mark.private_materials
def test_move_uses_original_record_coordinates_and_preserves_each_original_byte(warehouse):
    _, raw, original, ordered = warehouse
    records = ordered['source_records']
    first, target = records[1], records[4]
    move = edit_for(first, operation='move_before')
    move['target_record_index'] = target['record_index']
    saved = edit_ladder_project(raw, 'MAIN', [move], save_policy='draft', defer_checks=True)
    project, after = reread(saved)
    expected = raw_records(ordered)
    moved = expected.pop(1)
    expected.insert(3, moved)
    assert raw_records(after) == expected
    assert_other_streams_equal(original, project, {'MAIN.Program.pou'})
    reverse = edit_for(after['source_records'][3], operation='move_before')
    reverse['target_record_index'] = 1
    restored = edit_ladder_project(saved.data, 'MAIN', [reverse], save_policy='draft')
    assert raw_records(reread(restored)[1]) == raw_records(ordered)


@pytest.mark.private_materials
def test_inline_statement_draft_can_grow_shrink_and_delete_without_reencoding_instructions(warehouse):
    _, raw, original, ordered = warehouse
    end = ordered['source_records'][-1]
    inserted = edit_ladder_project(raw, 'MAIN', [edit_for(end, operation='insert_before',
        instructions=[{'kind': 'statement', 'text': 'Draft statement'}])], save_policy='draft')
    _, current = reread(inserted)
    row = current['source_records'][-2]
    assert row['kind'] == 'statement' and row['text'] == 'Draft statement'
    for text in ('Longer draft statement with more content', '短'):
        change = {'operation': 'replace', 'record_index': row['record_index'],
                  'expected': {'kind': row['kind'], 'text': row['text'], 'raw_hex': row['raw_hex']},
                  'instructions': [{'kind': 'statement', 'text': text}]}
        inserted = edit_ladder_project(inserted.data, 'MAIN', [change], save_policy='draft')
        _, current = reread(inserted)
        row = current['source_records'][-2]
        assert row['text'] == text
        assert raw_records(current)[:-2] + raw_records(current)[-1:] == raw_records(ordered)
    removed = edit_ladder_project(inserted.data, 'MAIN', [{
        'operation': 'delete', 'record_index': row['record_index'],
        'expected': {'kind': row['kind'], 'text': row['text']}}], save_policy='draft')
    project, after = reread(removed)
    assert raw_records(after) == raw_records(ordered)
    assert_other_streams_equal(original, project, {'MAIN.Program.pou'})


@pytest.mark.private_materials
@pytest.mark.parametrize('target,expected_hex', [
    ('T0', '03210304c20004'), ('T10Z0', '03210304f0000404c20a04'),
    ('C0', '03210304c50004'), ('C200', '03210304c5c804'),
])
def test_timer_draft_without_preset_can_be_saved_reopened_and_completed(warehouse, target, expected_hex):
    _, raw, original, ordered = warehouse
    terminal = ordered['source_records'][-1]
    change = edit_for(terminal, operation='insert_before', instructions=[{'op': 'OUT', 'args': [target]}])
    with pytest.raises(GXWFormatError, match='preset'):
        edit_ladder_project(raw, 'MAIN', [change])
    draft = edit_ladder_project(raw, 'MAIN', [change], save_policy='draft')
    _, current = reread(draft)
    inserted = current['source_records'][-2]
    assert inserted['op'] == 'OUT' and inserted['args'] == [target]
    # This exact incomplete source fragment is a separate retained native
    # constructor witness, not an ordinary timer OUT with its operand lost.
    assert inserted['raw_hex'] == expected_hex
    check = next(row for row in draft.report['source_checks'] if row['source'] == 'MAIN.Program.pou')
    assert check['status'] == check['syntax'] == 'failed'
    finding, = [row for row in check['findings'] if row['code'] == 'TOKEN_REQUIRED_PRESET']
    assert finding['severity'] == 'error' and finding['operands'] == [target]
    assert current['program_ir']['analysis']['counts']['error']
    assert any(row['code'] == 'SOURCE_REQUIRED_PRESET' and row['severity'] == 'error'
               for row in current['program_ir']['analysis']['findings'])
    completed = edit_ladder_project(draft.data, 'MAIN', [edit_for(inserted,
        instructions=[{'op': 'OUT', 'args': [target, 'K10']}])], save_policy='draft')
    rebuilt, after = reread(completed)
    assert after['source_records'][-2]['args'] == [target, 'K10']
    assert not any(row['severity'] == 'error' for check in completed.report['source_checks']
                   for row in check['findings'])
    assert not any(row['code'] == 'SOURCE_REQUIRED_PRESET'
                   for row in after['program_ir']['analysis']['findings'])
    assert raw_records(after)[:-2] + raw_records(after)[-1:] == raw_records(ordered)
    assert_other_streams_equal(original, rebuilt, {'MAIN.Program.pou'})


@pytest.mark.private_materials
@pytest.mark.parametrize('failure', ['stale_record', 'move_target_deleted', 'move_end'])
def test_move_conflicts_and_stale_record_bytes_are_rejected_before_saving(warehouse, failure):
    _, raw, _, ordered = warehouse
    source, target = ordered['source_records'][1], ordered['source_records'][4]
    move = edit_for(source, operation='move_before')
    move['target_record_index'] = target['record_index']
    changes = [move]
    if failure == 'stale_record':
        move['expected']['raw_hex'] = '00'
    elif failure == 'move_target_deleted':
        changes.append(edit_for(target, operation='delete'))
    else:
        move.update(record_index=ordered['source_records'][-1]['record_index'],
                    expected={'op': 'END', 'args': []})
    with pytest.raises(GXWFormatError):
        edit_ladder_project(raw, 'MAIN', changes, save_policy='draft')


@pytest.mark.private_materials
@pytest.mark.parametrize("args,delta", [(["K2", "D0"], 0), (["K32767", "D1000"], 2)])
def test_replace_same_and_variable_length_preserves_all_other_records_and_streams(warehouse, args, delta):
    path, raw, project, ordered = warehouse
    first = next(record for record in ordered["source_records"] if record.get("op") == "MOV")
    saved = edit_ladder_project(raw, "MAIN", [edit_for(first, instructions=[{"op": "MOV", "args": args}])])
    after, reread_program = reread(saved)
    changed = first["record_index"]
    before_records, after_records = raw_records(ordered), raw_records(reread_program)
    assert len(after_records) == len(before_records) == 155
    assert after_records[:changed] == before_records[:changed]
    assert after_records[changed + 1:] == before_records[changed + 1:]
    assert reread_program["source_records"][changed]["args"] == args
    logical = ordered["selected"]["source_name"]
    assert len(after.streams[logical]) == len(project.streams[logical]) + delta
    assert_other_streams_equal(project, after, {logical})
    assert saved.report["validation"]["compile_state"] == "stale"
    assert saved.report["validation"]["gxworks_compile"] == "not_run"
    assert path.read_bytes() == raw


@pytest.mark.private_materials
@pytest.mark.parametrize("operation,rows,delta", [
    ("insert_before", [{"op": "MOV", "args": ["K2", "D0"]}], 1),
    ("replace", [{"op": "MOV", "args": ["K2", "D0"]}, {"op": "MOV", "args": ["K3", "D1"]}], 1),
    ("delete", [], -1),
])
def test_insert_delete_and_sequence_replacement_keep_original_coordinate_order(warehouse, operation, rows, delta):
    _, raw, project, ordered = warehouse
    first = next(record for record in ordered["source_records"] if record.get("op") == "MOV")
    saved = edit_ladder_project(raw, "MAIN", [edit_for(first, operation, rows)])
    after, current = reread(saved)
    index = first["record_index"]
    old = raw_records(ordered)
    replacement = [encode_instruction(row["op"], row["args"], profile=ordered["listing"].profile,
                                      text_encoding=project.context["text_encoding"], plc_model=project.context["cpu"]) for row in rows]
    expected = old[:index] + replacement + (old[index:] if operation == "insert_before" else old[index + 1:])
    assert raw_records(current) == expected
    assert len(current["listing"].instructions) == 155 + delta
    assert current["listing"].instructions[-1].mnemonic == "END"
    assert_other_streams_equal(project, after, {ordered["selected"]["source_name"]})


@pytest.mark.private_materials
def test_multiple_edits_use_original_record_indices_and_are_order_independent(warehouse):
    _, raw, project, ordered = warehouse
    first, second = [record for record in ordered["source_records"] if record.get("op") == "MOV"][:2]
    plans = [edit_for(first, "insert_before", [{"op": "MOV", "args": ["K22", "D20"]}]),
             edit_for(second, "replace", [{"op": "MOV", "args": ["K33", "D21"]}])]
    a = edit_ladder_project(raw, "MAIN", plans)
    b = edit_ladder_project(raw, "MAIN", list(reversed(plans)))
    assert a.data == b.data
    _, current = reread(a)
    records = current["source_records"]
    assert records[first["record_index"]]["args"] == ["K22", "D20"]
    assert records[second["record_index"] + 1]["args"] == ["K33", "D21"]
    expected = raw_records(ordered)
    expected[second["record_index"]] = encode_instruction("MOV", ["K33", "D21"], profile="fx3u", text_encoding=None, plc_model="FX3U/FX3UC")
    expected.insert(first["record_index"], encode_instruction("MOV", ["K22", "D20"], profile="fx3u", text_encoding=None, plc_model="FX3U/FX3UC"))
    assert raw_records(current) == expected


@pytest.mark.private_materials
def test_instruction_and_long_comment_are_one_lossless_transaction(warehouse):
    _, raw, project, ordered = warehouse
    source = next(record for record in ordered["source_records"] if record.get("op") == "MOV")
    address = next(iter(ordered["device_comments"]))
    text = "离线编辑的完整设备注释，保留超出CSV常见长度的文本。" * 12 + " 🚚"
    saved = edit_ladder_project(raw, "MAIN", [edit_for(source, instructions=[{"op": "MOV", "args": ["K2", "D0"]}])],
                                device_comments={address: text}, comment_table="COMMENT.qcd")
    after, current = reread(saved)
    assert current["source_records"][source["record_index"]]["args"] == ["K2", "D0"]
    assert current["device_comments"] == {**ordered["device_comments"], address: text}
    assert len(current["device_comments"]) == 22
    assert_other_streams_equal(project, after, {ordered["selected"]["source_name"], "COMMENT.qcd"})
    assert set(saved.report["modified_objects"]) == {"MAIN.Program.pou", "COMMENT.qcd"}


@pytest.mark.private_materials
@pytest.mark.parametrize("damage", ["expected_op", "expected_args", "expected_source", "duplicate", "bool_index",
                                   "bad_comment", "missing_table", "replace_end", "delete_end", "embedded_end"])
def test_conflicts_invalid_comments_and_terminal_end_cannot_publish_partial_source(warehouse, damage):
    path, raw, _, ordered = warehouse
    first = next(record for record in ordered["source_records"] if record.get("op") == "MOV")
    edit = edit_for(first, instructions=[{"op": "MOV", "args": ["K2", "D0"]}])
    edits, kwargs = [edit], {}
    if damage == "expected_op":
        edit["expected"]["op"] = "DMOV"
    elif damage == "expected_args":
        edit["expected"]["args"] = ["K99", "D0"]
    elif damage == "expected_source":
        kwargs["expected_source"] = "00"
    elif damage == "duplicate":
        edits.append(deepcopy(edit))
    elif damage == "bool_index":
        edit["record_index"] = True
    elif damage == "bad_comment":
        kwargs["device_comments"] = {"S0": "bad\0comment"}
    elif damage == "missing_table":
        kwargs.update(device_comments={"S0": "changed"}, comment_table="absent.qcd")
    elif damage in {"replace_end", "delete_end"}:
        edits = [edit_for(ordered["source_records"][-1], "replace" if damage == "replace_end" else "delete",
                          [{"op": "MOV", "args": ["K2", "D0"]}] if damage == "replace_end" else [])]
    else:
        edit["instructions"] = [{"op": "end", "args": []}]
    with pytest.raises(GXWFormatError):
        edit_ladder_project(raw, "MAIN", edits, **kwargs)
    assert path.read_bytes() == raw


def project_with_unknown_record(warehouse):
    _, raw, project, ordered = warehouse
    logical = ordered["selected"]["source_name"]
    source = project.streams[logical]
    frame = frame_token_pou(source)
    # A genuinely unknown header is bounded independently; never use the
    # codec under test to create its own expected bytes.
    first = ordered["source_records"][1]["source_offset"]
    changed = bytearray(source[:first] + bytes.fromhex("037f03") + source[first:])
    for offset in (frame.body_offset - 24, frame.body_offset - 20):
        struct.pack_into("<I", changed, offset, struct.unpack_from("<I", source, offset)[0] + 3)
    return write_project_replacements(raw, {logical: (project.mapping[logical], source, bytes(changed))}).data


@pytest.mark.private_materials
def test_unknown_surrounding_record_is_visible_and_preserved_during_safe_edit(warehouse):
    raw = project_with_unknown_record(warehouse)
    project = read_offline_project(raw)
    before = read_ordered_program(project)
    unknown, = [row for row in before["source_records"] if row.get("kind") == "opaque"]
    assert unknown["raw_hex"] == "037f03"
    assert before["coverage"]["parse_status"] == "partial"
    assert before['program_ir']['source']['format'] == 'instruction_sequence_v2'
    rows = [row for network in before['program_ir']['networks'] for row in network['ladder']['ordered_instructions']]
    assert [row['record_index'] for row in rows] == list(range(len(before['source_records'])))
    assert [row['raw_hex'] for row in rows] == [row['raw_hex'] for row in before['source_records']]
    assert any(row['severity'] == 'unverified' for row in before['program_ir']['analysis']['findings'])
    target = next(row for row in before["source_records"] if row.get("op") == "MOV")
    saved = edit_ladder_project(raw, "MAIN", [edit_for(target, instructions=[{"op": "MOV", "args": ["K2", "D0"]}])])
    _, after = reread(saved)
    assert raw_records(after)[:target["record_index"]] == raw_records(before)[:target["record_index"]]
    assert raw_records(after)[target["record_index"] + 1:] == raw_records(before)[target["record_index"] + 1:]
    assert after["coverage"]["parse_status"] == "partial"
    assert after['program_ir']['source']['format'] == 'instruction_sequence_v2'


@pytest.mark.private_materials
def test_unknown_target_is_explicitly_rejected(warehouse):
    raw = project_with_unknown_record(warehouse)
    current = read_ordered_program(read_offline_project(raw))
    unknown, = [row for row in current["source_records"] if row.get("kind") == "opaque"]
    edit = {"operation": "replace", "record_index": unknown["record_index"],
            "expected": {"op": "UNOBSERVED", "args": []}, "instructions": [{"op": "NOP", "args": []}]}
    with pytest.raises(GXWFormatError, match="opaque"):
        edit_ladder_project(raw, "MAIN", [edit])


@pytest.mark.private_materials
def test_source_labels_insert_replace_delete_keep_unknown_records_and_native_bytes(warehouse):
    seed = project_with_unknown_record(warehouse)
    before_project = read_offline_project(seed)
    before = read_ordered_program(before_project)
    terminal = next(row for row in before['source_records'] if row.get('op') == 'END')
    inserted = edit_ladder_project(seed, 'MAIN', [edit_for(terminal, 'insert_before', [
        {'op': 'P256', 'args': []}, {'op': 'I256', 'args': []}])])
    project, program = reread(inserted)
    labels = [row for row in program['source_records'] if row.get('kind') == 'label']
    # Independent native FX converter controls, not an encoder-generated oracle:
    # P256 occupies two steps; I256 still occupies one.
    assert [(row['text'], row['raw_hex']) for row in labels] == [
        ('P256', '043c020405d0000105'), ('I256', '033c0305d1000105')]
    assert raw_records(program)[:-3] == raw_records(before)[:-1]
    assert raw_records(program)[-1] == raw_records(before)[-1]
    assert len(program['listing'].instructions) == 155 and len(program['raw_networks']) == 9
    assert program['program_ir']['source']['format'] == 'instruction_sequence_v2'
    assert_other_streams_equal(before_project, project, {'MAIN.Program.pou'})
    label = labels[0]
    replacement = {'operation': 'replace', 'record_index': label['record_index'],
        'expected': {'op': 'P256', 'args': []}, 'instructions': [{'op': 'P1', 'args': []}]}
    changed = edit_ladder_project(inserted.data, 'MAIN', [replacement])
    _, changed_program = reread(changed)
    changed_label = next(row for row in changed_program['source_records'] if row.get('text') == 'P1')
    assert changed_label['raw_hex'] == '033c0304d00104'
    end = next(row for row in changed_program['source_records'] if row.get('op') == 'END')
    with pytest.raises(GXWFormatError, match='duplicate source label'):
        edit_ladder_project(changed.data, 'MAIN', [edit_for(end, 'insert_before', [{'op': 'P1', 'args': []}])])
    removals = [{'operation': 'delete', 'record_index': row['record_index'],
                 'expected': {'op': row['text'], 'args': []}} for row in changed_program['source_records']
                if row.get('kind') == 'label']
    restored = edit_ladder_project(changed.data, 'MAIN', removals)
    restored_project, restored_program = reread(restored)
    assert raw_records(restored_program) == raw_records(before)
    assert restored_program['device_comments'] == before['device_comments']
    assert_other_streams_equal(before_project, restored_project, {'MAIN.Program.pou'})
    assert warehouse[0].read_bytes() == warehouse[1]


@pytest.mark.private_materials
def test_q_project_allocation_context_controls_inserted_and_replaced_instruction_widths():
    raw = require_private_path('research/experiments/sfc-graph-20260926/public-corpus-discovery/'
        'noeul-native-batch/case-00/input.gxw').read_bytes()
    logical = '기본동작.Program.pou'
    facts = json.loads(require_private_path('tests/fixtures/gxw_q_token_native_20261021.json').read_text('utf-8'))
    group = next(row for row in facts['allocation_contexts']
                 if row['group'] == 'q71' and row['context_name'] == 'bank2-zr64')
    project = read_offline_project(raw)
    parameter = project.streams['Param.wpa']
    records, offset = [], 0
    while offset + 2 <= len(parameter):
        length, = struct.unpack_from('<H', parameter, offset)
        if length == 0xffff:
            records.append(parameter[offset:])
            break
        record = parameter[offset:offset + length]
        records.append(bytes.fromhex(group['parameter_hex']) if record[2:4] == b'\x00\x20' else record)
        offset += length
    seed = write_project_replacements(raw, {'Param.wpa': (project.mapping['Param.wpa'], parameter, b''.join(records))},
                                      invalidate=False).data
    project = read_offline_project(seed)
    context = project.token_storage_context()
    assert context.status == 'available' and context.has_extended_ranges is True
    before = read_ordered_program(project, logical)
    terminal = next(row for row in before['source_records'] if row.get('op') == 'END')
    inserted = edit_ladder_project(seed, logical, [edit_for(terminal, 'insert_before', [{'op': 'MOV', 'args': ['D16', 'D2']}])])
    after = read_ordered_program(read_offline_project(inserted.data), logical)
    target = after['source_records'][terminal['record_index']]
    oracle = next(row for row in group['results'] if row['text'] == 'MOV D16 D2')
    assert target['raw_hex'] == bytes.fromhex(oracle['raw'])[:-group['end_bytes']].hex()
    changed = edit_ladder_project(inserted.data, logical, [edit_for(target, instructions=[{'op': 'MOV', 'args': ['D15', 'D2']}])])
    current = read_ordered_program(read_offline_project(changed.data), logical)
    oracle = next(row for row in group['results'] if row['text'] == 'MOV D15 D2')
    assert current['source_records'][terminal['record_index']]['raw_hex'] == bytes.fromhex(oracle['raw'])[:-group['end_bytes']].hex()
    assert_other_streams_equal(project, read_offline_project(changed.data), {logical})
    # Missing and ambiguous parameters are unknown; neither becomes a default
    # no-extension allocation or a whole-project reading failure.
    missing = replace(project, streams={name: value for name, value in project.streams.items() if name != 'Param.wpa'})
    ambiguous = replace(project, streams={**project.streams, 'param.WPA': parameter})
    for unavailable in (missing, ambiguous):
        storage_context = unavailable.token_storage_context()
        assert storage_context.status == 'unavailable' and storage_context.has_extended_ranges is None
        with pytest.raises(GXWFormatError, match='allocation context'):
            encode_instruction('MOV', ['D16', 'D2'], profile='q03udv', plc_model=project.context['cpu'],
                               text_encoding=project.context['text_encoding'], storage_context=storage_context)
        assert encode_instruction('LD', ['M0'], profile='q03udv', plc_model=project.context['cpu'],
            text_encoding=project.context['text_encoding'], storage_context=storage_context).hex() == '03000304900004'


@pytest.mark.private_materials
@pytest.mark.parametrize('header_name', ['POU_01.Program.pou', 'POU_01.Labels.lh'])
def test_described_ladder_keeps_native_header_and_original_records_when_growing(warehouse, header_name):
    _, raw, project, ordered = warehouse
    control = read_offline_project(require_private_path(
        'research/experiments/offline-sfc-20261021/described-source-pending-v2/described-input.gxw').read_bytes())
    header = control.streams[header_name]
    descriptions = header[:source_payload_offset(header) - 42]
    logical = ordered['selected']['source_name']
    original = project.streams[logical]
    # Independent native descriptions move the existing Ladder body; its
    # opcode bytes and the native common tail remain the original witness.
    described = descriptions + original[source_payload_offset(original) - 42:]
    seed = write_project_replacements(raw,
        {logical: (project.mapping[logical], original, described)}, invalidate=False).data
    before = read_ordered_program(read_offline_project(seed))
    assert raw_records(before) == raw_records(ordered)
    target = next(row for row in before['source_records'] if row.get('op') == 'MOV')
    saved = edit_ladder_project(seed, 'MAIN', [edit_for(target,
        instructions=[{'op': 'MOV', 'args': ['K32767', 'D1000']}])])
    rebuilt, after = reread(saved)
    source = rebuilt.streams[logical]
    payload = source_payload_offset(described)
    assert source[:payload - 4] == described[:payload - 4]
    assert struct.unpack_from('<I', source, payload - 4)[0] == 1
    assert len(source) > len(described)
    index = target['record_index']
    assert raw_records(after)[:index] == raw_records(before)[:index]
    assert raw_records(after)[index + 1:] == raw_records(before)[index + 1:]
    assert len(after['listing'].instructions) == 155 and len(after['raw_networks']) == 9
    assert after['device_comments'] == ordered['device_comments']


@pytest.mark.private_materials
@settings(max_examples=40, deadline=None, derandomize=True)
@given(cut=st.integers(min_value=0, max_value=1000))
def test_described_source_truncation_has_bounded_format_errors(warehouse, cut):
    from gxw.structured_pou import parse_structured_pou
    control = read_offline_project(require_private_path(
        'research/experiments/offline-sfc-20261021/described-source-pending-v2/described-input.gxw').read_bytes())
    fbd = control.streams['POU_01.Program.pou']
    original = warehouse[2].streams['MAIN.Program.pou']
    ladder = fbd[:source_payload_offset(fbd) - 42] + original[source_payload_offset(original) - 42:]
    for raw, parser in ((fbd, parse_structured_pou), (ladder, frame_token_pou), (ladder, parse_token_pou)):
        end = cut * len(raw) // 1001
        with pytest.raises(GXWFormatError):
            parser(raw[:end])
