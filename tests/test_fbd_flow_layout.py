# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from xml.etree import ElementTree

import pytest

from gxw.ladder_lowering import fbd_topology_from_context
from gxw.object_model import generate_object_project, read_project_context, source_checks
from gxw.project_templates import blank_fbd_baseline
from gxw.topology import layout_metrics


def connection(source, target):
    return {'from': source, 'to': target}


@pytest.mark.parametrize('sink,port,symbol', [('function:MOV', 'EN', 'MOV'),
                                             ('coil_set', 'IN', 'M2'), ('coil_reset', 'IN', 'M2')])
def test_parallel_left_rail_survives_geometry_reuse_and_cold_read(sink, port, symbol):
    output = dict(id='sink', template=sink, symbol=symbol)
    if sink.startswith('function:'):
        output['arguments'] = dict(s='K1', d='D0')
    model = dict(networks=[dict(block_comment='Enable on a rising edge or hold request',
        nodes=[dict(kind='left_rail', id='rail'), dict(id='edge', template='contact_rising', symbol='X0'),
               dict(id='hold', template='contact', symbol='M0'), dict(id='stop', template='contact_nc', symbol='X1'),
               output], wires=[connection('rail.OUT', 'edge.IN'), connection('rail.OUT', 'hold.IN'),
                               connection('edge.OUT', 'stop.IN'), connection('hold.OUT', 'stop.IN'),
                               connection('stop.OUT', 'sink.' + port)])])
    data = generate_object_project(model, baseline=blank_fbd_baseline('FX3U')).data
    saved = read_project_context(data)
    projected = fbd_topology_from_context(saved)
    assert not projected['preserve_blocks']
    network, = projected['networks']
    rail, = [node for node in network['nodes'] if node.get('kind') == 'left_rail']
    assert sum(w['from'] == rail['id'] + '.OUT' for w in network['wires']) == 2
    assert all(row['code'] != 'fbd_unpowered_contact_input' for row in source_checks(saved)['findings'])
    assert ElementTree.fromstring(saved.svg()).find(".//*[@data-left-rail='true']") is not None
    metric, = layout_metrics(saved.program, sources=saved.sources)
    assert [metric[name] for name in ('crossings', 'bottom_bus_fallbacks', 'node_collisions', 'text_collisions')] == [0] * 4
    edge = next(node for node in network['nodes'] if node.get('symbol') == 'X0')
    edge['symbol'] = 'X3'
    edited = read_project_context(generate_object_project(projected, baseline=data).data)
    assert any(node.symbol == 'X3' for node in edited.program.nodes)
    assert [n.bbox for n in saved.program.nodes] == [n.bbox for n in edited.program.nodes]
    assert [(w.start, w.end) for w in saved.program.wires] == [(w.start, w.end) for w in edited.program.wires]


def test_rail_must_drive_a_real_bool_input():
    nodes = [dict(id='rail', kind='left_rail'),
             dict(id='timer', template='function_block:TON', symbol='Timer0', arguments={'IN': 'M0'})]
    for target in ('timer.PT', 'timer.Q', 'rail.OUT'):
        with pytest.raises(ValueError):
            generate_object_project(dict(networks=[dict(nodes=nodes, wires=[connection('rail.OUT', target)])]),
                                    baseline=blank_fbd_baseline('FX3U'))


def test_fbd_source_block_can_only_be_reused_once():
    raw = blank_fbd_baseline('FX3U')
    context = read_project_context(raw)
    offset = context.program.blocks[0].offset
    model = {'networks': [{'source_block': offset}, {'source_block': offset}]}
    with pytest.raises(ValueError, match='omit source_block on new networks'):
        generate_object_project(model, baseline=raw)
