# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""FBD quality diagnostics retain source identity and respect draft policy."""
from dataclasses import replace
import struct
from types import SimpleNamespace

import pytest

from gxw.fbd_lint import (blocking_findings, changed_networks, inspect_quality,
                          quality_receipt, require_lint, simple_st_fb)
from gxw.models import (GXWFormatError, NodeKind, Point, PortDescriptor, Rect, StructuredBlock,
                        StructuredNode, StructuredProgram, StructuredWire)
from gxw.structured_pou import edit_structured_block_text


@pytest.mark.parametrize('operation', ['@GE-2', '@ADD-2'])
def test_fbd_numeric_register_warning_disappears_for_a_declared_operand(operation):
    from gxw.object_model import generate_object_project, read_project_context, source_checks
    from gxw.project_templates import blank_fbd_baseline

    raw = blank_fbd_baseline('FX3U')
    context = read_project_context(raw)
    global_table = next(name for name, doc in context.declarations.items() if doc.scope == 'global')
    arguments = {'0': 'D20', '1': '10', '2': 'M0' if operation == '@GE-2' else 'D30'}
    model = dict(networks=[dict(block_comment='Check the part count', nodes=[
        dict(id='calculate', template=f'function:{operation}', symbol=operation, arguments=arguments)])])

    def findings():
        result = generate_object_project(model, baseline=raw)
        quality = source_checks(read_project_context(result.data))['fbd_lint']
        return [row for row in quality['findings'] if row['code'] == 'fbd_untyped_numeric_device']

    warning, = findings()
    assert (warning['severity'], warning['device'], warning['network_numbers']) == ('warning', 'D20', [1])
    arguments['0'] = 'PartCount'
    model['declaration_edits'] = {global_table: {'upserts': [
        dict(name='PartCount', data_type='INT', device='D20', class_name='VAR_GLOBAL')]}}
    assert findings() == []


def _graph(*kinds, heading='Conveyor permissive', offset=200):
    kind_codes = {NodeKind.FUNCTION: 1, NodeKind.FUNCTION_BLOCK: 2, NodeKind.CONTACT: 3,
                  NodeKind.CONTACT_NC: 4, NodeKind.COIL_SET: 7, NodeKind.COIL_RESET: 8,
                  NodeKind.INPUT: 13, NodeKind.OUTPUT: 14}
    nodes = []
    for i, kind in enumerate(kinds):
        is_fb = kind is NodeKind.FUNCTION_BLOCK
        flag = None if is_fb else 0
        nodes.append(StructuredNode(offset + 20 * i, 0, kind_codes[kind], kind, f'N{i}',
                                    Rect(2, 1, 5, 4), (), flag, flag, b'', f'Custom{i}' if is_fb else None))
    header = edit_structured_block_text(struct.pack('<IIHIHII', 24, 1, 0, 1, 0, 12, 1), comment=heading)
    blocks = tuple(StructuredBlock(node.offset - 1, 0, 12, (node.offset,), header) for node in nodes)
    return StructuredProgram('Main.pou', None, len(nodes), len(blocks) * 12, 0, tuple(nodes), (), (), b'', b'', blocks)


def _inspect(graph, calls, monkeypatch, *, endpoints=None, net_ports=None, actuals=None, rail_inputs=(), **geometry):
    from gxw import topology

    def metrics(program, *, sources):
        return [dict(network_index=index, crossings=0, bottom_bus_fallbacks=0, max_wire_length=0,
                     max_bends=0, node_collisions=0, text_collisions=0) | geometry
                for index in range(len(program.blocks))]

    monkeypatch.setattr(topology, 'layout_metrics', metrics)
    return inspect_quality(graph, SimpleNamespace(cpu='FX3U'), calls=calls, endpoints=endpoints or {},
                           net_ports=net_ports or {}, actuals=actuals or {}, rail_inputs=rail_inputs)


def test_simple_st_wrapper_classification():
    ports = [{'name': 'Start', 'class_name': 'VAR_INPUT', 'data_type': 'BOOL'},
             {'name': 'Done', 'class_name': 'VAR_OUTPUT', 'data_type': 'BOOL'}]
    assert simple_st_fb('Done := NOT Start;', ports)
    assert simple_st_fb('Done := NOT Start;', [dict(row, initial_value='FALSE') for row in ports])
    assert not simple_st_fb('Done := NOT Start;', [dict(row, initial_value='TRUE') for row in ports])
    assert not simple_st_fb('Done := NOT Done;', ports)
    assert not simple_st_fb('IF Start THEN Done := TRUE; END_IF;', ports)
    timer = {'name': 'Timer', 'class_name': 'VAR', 'data_type': 'TON'}
    text = 'Timer(IN := Start, PT := T#2s); Done := Timer.Q;'
    assert simple_st_fb(text, [*ports, timer], is_standard_state=lambda name: name == 'TON')
    assert not simple_st_fb(text, [*ports, timer], is_standard_state=lambda name: False)


def test_custom_only_diagnostics_scope_and_checked_policy(monkeypatch):
    graph = _graph(*[NodeKind.FUNCTION_BLOCK] * 3, heading='')
    calls = {node.offset: {'source_stream': f'{node.type_name}.lh'} for node in graph.nodes}
    report = _inspect(graph, calls, monkeypatch, crossings=2)
    assert set(row['code'] for row in report['findings']) == {
        'fbd_no_official_blocks', 'fbd_missing_block_comment', 'fbd_layout_spaghetti'}
    assert report['layout_metrics'][1]['crossings'] == 2
    assert not blocking_findings(quality_receipt(report))  # Imported/read-only view.

    same_graph = _graph(*[NodeKind.FUNCTION_BLOCK] * 3, heading='', offset=400)
    assert changed_networks(same_graph, graph) == set()
    assert not blocking_findings(quality_receipt(report, before=same_graph, after=graph))
    old = _graph(*[NodeKind.FUNCTION_BLOCK] * 2, heading='')
    receipt = quality_receipt(report, before=old, after=graph)
    assert receipt['edited_networks'] == [2]
    finding, = [row for row in receipt['findings'] if row['code'] == 'fbd_no_official_blocks']
    assert finding['severity'] == 'warning'
    require_lint(receipt, save_policy='checked')
    assert finding['network_numbers'] == [1, 2, 3]
    assert finding['locations'][-1]['fb_type'] == 'Custom2'
    assert finding['suggestion']


@pytest.mark.parametrize('kind', [NodeKind.FUNCTION, NodeKind.CONTACT])
def test_explicit_operator_or_relay_keeps_custom_calls_visible(monkeypatch, kind):
    graph = _graph(NodeKind.FUNCTION_BLOCK, NodeKind.FUNCTION_BLOCK, kind)
    calls = {node.offset: {'source_stream': f'{node.type_name}.lh'} for node in graph.nodes[:2]}
    if kind is NodeKind.FUNCTION:
        calls[graph.nodes[-1].offset] = {'binding': 'serialized_operator'}
    assert all(row['code'] != 'fbd_no_official_blocks' for row in _inspect(graph, calls, monkeypatch)['findings'])


def test_complementary_set_reset_has_no_priority_warning(monkeypatch):
    graph = _graph(NodeKind.CONTACT, NodeKind.COIL_SET, NodeKind.CONTACT_NC, NodeKind.COIL_RESET, NodeKind.CONTACT)
    contact, set_, inverse, reset, bypass = [node.offset for node in graph.nodes]
    graph = replace(graph, blocks=(replace(graph.blocks[0], record_offsets=(contact, set_)),
                                   replace(graph.blocks[2], record_offsets=(inverse, reset, bypass))))
    actuals = {offset: dict(kind='label', source_table='Global1.gh', declaration=label)
               for offset, label in ((contact, 'Condition'), (inverse, 'Condition'),
                                     (set_, 'Memory'), (reset, 'Memory'), (bypass, 'OtherCondition'))}
    net_ports = {0: ([(contact, 1)], [(set_, 0)]), 1: ([(inverse, 1)], [(reset, 0)])}
    assert not _inspect(graph, {}, monkeypatch, net_ports=net_ports, actuals=actuals)['findings']

    net_ports[1][0].append((bypass, 1))
    findings = _inspect(graph, {}, monkeypatch, net_ports=net_ports, actuals=actuals)['findings']
    assert [row['code'] for row in findings] == ['fbd_reset_priority']


@pytest.mark.parametrize('bypass, expected', [(False, []), (True, ['fbd_reset_priority'])])
def test_parallel_set_is_exclusive_with_series_reset(monkeypatch, bypass, expected):
    graph = _graph(NodeKind.CONTACT, NodeKind.CONTACT, NodeKind.CONTACT, NodeKind.COIL_SET,
                   NodeKind.CONTACT, NodeKind.CONTACT_NC, NodeKind.CONTACT_NC, NodeKind.COIL_RESET)
    x5, x7, x8, set_, x10, not_x5, not_x7, reset = [node.offset for node in graph.nodes]
    graph = replace(graph, blocks=(replace(graph.blocks[0], record_offsets=(x5, x7, x8, set_)),
                                   replace(graph.blocks[4], record_offsets=(x10, not_x5, not_x7, reset))))
    symbols = ('X5', 'X7', 'X8', 'Alarm', 'X10', 'X5', 'X7', 'Alarm')
    actuals = {node.offset: dict(kind='label', source_table='Global1.gh', declaration=symbol)
               for node, symbol in zip(graph.nodes, symbols)}
    set_sources = [(x5, 1), (x7, 1)]
    if bypass:
        set_sources.append((x8, 1))
    net_ports = {0: (set_sources, [(set_, 0)]), 1: ([(x10, 1)], [(not_x5, 0)]),
                 2: ([(not_x5, 1)], [(not_x7, 0)]), 3: ([(not_x7, 1)], [(reset, 0)])}
    findings = _inspect(graph, {}, monkeypatch, net_ports=net_ports, actuals=actuals)['findings']
    assert [row['code'] for row in findings] == expected


def test_unconditional_reset_reports_without_a_set_coil(monkeypatch):
    graph = _graph(NodeKind.COIL_RESET)
    reset = graph.nodes[0].offset
    report = _inspect(graph, {}, monkeypatch, rail_inputs={(reset, 0)})
    assert [row['code'] for row in report['findings']] == ['fbd_unconditional_reset']


def test_eno_requires_downstream_evaluation_and_conditional_enable(monkeypatch):
    graph = _graph(NodeKind.INPUT, NodeKind.FUNCTION, NodeKind.OUTPUT, NodeKind.FUNCTION)
    source, producer, terminal, consumer = [node.offset for node in graph.nodes]
    en, data, end, next_in = (producer, 0), (producer, 1), (terminal, 0), (consumer, 0)
    endpoints = {en: {'side': 'in', 'formal_name': 'EN'}, data: {'side': 'out', 'formal_name': 'd'},
                 next_in: {'side': 'in', 'formal_name': 'IN'}, end: {'side': 'in'}}
    net_ports = {0: ([(source, 0)], [en]), 1: ([data], [end])}
    assert not _inspect(graph, {}, monkeypatch, endpoints=endpoints, net_ports=net_ports)['findings']
    net_ports[1][1].append(next_in)
    findings = _inspect(graph, {}, monkeypatch, endpoints=endpoints, net_ports=net_ports)['findings']
    assert [row['code'] for row in findings] == ['fbd_eno_result']
    net_ports[0][0].clear()
    assert not _inspect(graph, {}, monkeypatch, endpoints=endpoints,
                        net_ports=net_ports, rail_inputs={en})['findings']


def test_real_crossed_boolean_network_reports_geometry_and_gate_overload():
    graph = _graph(*[NodeKind.FUNCTION] * 7)
    # The first two gates exchange a horizontal wire. The next pair exchange a
    # vertical wire, crossing the first connection without a junction.
    positions = ((2, 6), (20, 6), (10, 1), (13, 9), (24, 2), (24, 6), (24, 10))
    ports = (PortDescriptor(16, 1, 0, 1, b''), PortDescriptor(16, 0, 3, 1, b''))
    nodes = tuple(replace(node, symbol='@AND-2', bbox=Rect(x, y, x + 3, y + 3), ports=ports)
                  for node, (x, y) in zip(graph.nodes, positions))
    wires = tuple(StructuredWire(800 + i * 44, 44, start, end, (0, 1, 0, 1, 0), 0, b'')
                  for i, (start, end) in enumerate(((Point(5, 7), Point(20, 7)), (Point(13, 2), Point(13, 10)))))
    block = replace(graph.blocks[0], record_offsets=tuple(item.offset for item in (*nodes, *wires)))
    graph = replace(graph, nodes=nodes, wires=wires, blocks=(block,), canvas_height=16)
    calls = {node.offset: {'binding': 'serialized_operator'} for node in nodes}
    sources = SimpleNamespace(cpu='FX3U', callable=lambda *_args, **_kwargs: {'ports': [
        {'name': 'IN'}, {'name': 'OUT'}]})
    report = inspect_quality(graph, sources, calls=calls, endpoints={}, net_ports={}, actuals={})
    assert sorted(row['code'] for row in report['findings']) == ['fbd_boolean_soup', 'fbd_layout_spaghetti',
                                                                 'fbd_network_overloaded']
    assert report['layout_metrics'][0]['inter_net_crossings'] == 1
    assert report['layout_metrics'][0]['max_wire_length'] == 15


def test_three_checked_single_use_st_wrappers_report_definition_and_network():
    graph = _graph(*[NodeKind.FUNCTION_BLOCK] * 3)
    text = 'Done := NOT Start;'
    payload = (text + '\0').encode('utf-16le')
    size = len(payload) + 16
    raw = (struct.pack('<IHIH', 1, 0, 1, 0) + bytes(42)
           + struct.pack('<B4I', 0xC1, size, size, 0, len(payload) // 2) + payload + bytes(28))
    declarations = SimpleNamespace(rows=(
        SimpleNamespace(name='Start', class_code=3, initial_value='', data_type='BOOL'),
        SimpleNamespace(name='Done', class_code=4, initial_value='', data_type='BOOL')))

    def callee(node):
        return dict(language='st', source_name=f'{node.type_name}.pou', raw=raw,
                    definition={'declarations': declarations})

    sources = SimpleNamespace(cpu='FX3U', callable=lambda *_args, **_kwargs: {'ports': []}, callee_context=callee)
    bindings = {node.offset: {'source_stream': f'{node.type_name}.lh'} for node in graph.nodes}
    report = inspect_quality(graph, sources, calls=bindings, endpoints={}, net_ports={}, actuals={})
    assert sum(row['code'] == 'fbd_opaque_single_use_st_fb' for row in report['findings']) == 3
    assert sum(row['code'] == 'fbd_no_official_blocks' for row in report['findings']) == 1
    assert not blocking_findings(quality_receipt(report))
    receipt = quality_receipt(report, before=_graph(*[NodeKind.FUNCTION_BLOCK] * 2), after=graph)
    require_lint(receipt, save_policy='draft')
    with pytest.raises(GXWFormatError) as failure:
        require_lint(receipt, save_policy='checked')
    finding, = failure.value.findings
    assert finding['definition'] == 'Custom2.pou'
    assert finding['network_numbers'] == [3]


def test_fbd_explicit_reuse_checks_independent_instances_and_visible_paths(tmp_path):
    from application.fbd import prepare_candidate
    from gxw.object_model import read_project_context
    from tests.test_gxw_offline_authoring import native_project

    raw = native_project()
    program = 'POU_01.Program.pou'
    context = read_project_context(raw, program, target_model='FX3U')
    constraints = [{'fb_type': 'ScaleValue', 'minimum_instances': 3, 'protection_contacts': ['X6'],
                    'standard_timers': ['TON'], 'outputs': ['Y0', 'Y1', 'Y2']}]

    def network(index, reuse=True, guard='X6'):
        nodes = [dict(id='guard', template='contact', symbol=guard),
                 dict(id='output', template='coil', symbol=f'Y{index}'),
                 dict(id='timer', template='function_block:TON', symbol=f'TimerCell{index}',
                      arguments={'PT': 'T#1s'})]
        if reuse:
            nodes += [dict(id='scale', template='function_block:ScaleValue', symbol=f'ScaleCell{index}',
                           arguments={'Enabled': f'X{index}', 'InValue': 'K5'}),
                      dict(id='compare', template='function:@GE-2', symbol='@GE-2', arguments={'1': '0'})]
            edges = [('scale.OutValue', 'compare.0'), ('compare.2', 'timer.IN')]
        else:
            nodes.append(dict(id='permit', template='input', symbol=f'X{index}'))
            edges = [('permit.OUT', 'timer.IN')]
        edges += [('timer.Q', 'guard.IN'), ('guard.OUT', 'output.IN')]
        def endpoint(ref):
            node, port = ref.split('.', 1)
            return f'{node}{index}.{port}'
        return dict(block_comment=f'Protected output for station {index + 1}',
                    nodes=[{**node, 'id': f"{node['id']}{index}"} for node in nodes],
                    wires=[{'from': endpoint(start), 'to': endpoint(end)} for start, end in edges])

    def submit(networks):
        return prepare_candidate(tmp_path, baseline=raw, plc_model='FX3U', reuse_constraints=constraints,
            model={'program': context.program.logical_name, 'networks': networks})

    with pytest.raises(GXWFormatError) as missing:
        submit([network(index, reuse=False) for index in range(3)])
    finding, = missing.value.findings
    assert finding['code'] == 'fbd_explicit_reuse_unsatisfied'
    assert finding['network_numbers'] == [1, 2, 3]
    assert 'ScaleValue' in finding['suggestion']

    with pytest.raises(GXWFormatError) as unguarded:
        submit([network(0), network(1), network(2, guard='X7')])
    assert 'Y2 缺少可见的保护触点 X6' in unguarded.value.findings[0]['missing']

    accepted = submit([network(index) for index in range(3)])
    receipt = accepted['metadata']['validation']['fbd_reuse']
    assert receipt['status'] == 'passed'
    assert receipt['checks'][0]['instances'] == ['ScaleCell0', 'ScaleCell1', 'ScaleCell2']

    named_paths = []
    for index in range(3):
        upstream = network(index)
        guard, output, *logic = upstream['nodes']
        done = f'M{100 + index}'
        upstream['nodes'] = [*logic, dict(id=f'save{index}', template='output', symbol=done)]
        upstream['wires'][-2]['to'] = f'save{index}.IN'
        del upstream['wires'][-1]
        named_paths.extend([upstream, dict(block_comment=f'Guard the delayed output of station {index + 1}',
            nodes=[dict(id=f'rail{index}', kind='left_rail'), dict(id=f'done{index}', template='contact', symbol=done),
                   guard, output], wires=[{'from': f'rail{index}.OUT', 'to': f'done{index}.IN'},
                {'from': f'done{index}.OUT', 'to': f'guard{index}.IN'},
                {'from': f'guard{index}.OUT', 'to': f'output{index}.IN'}])])
    assert submit(named_paths)['metadata']['validation']['fbd_reuse']['status'] == 'passed'
    with pytest.raises(GXWFormatError, match='Y0 缺少来自 ScaleValue'):
        submit([named_paths[1], named_paths[0], *named_paths[2:]])
