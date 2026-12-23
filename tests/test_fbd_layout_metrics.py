# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from gxw.models import NodeKind, Point, PortDescriptor, Rect, StructuredBlock, StructuredNode
from gxw.models import StructuredProgram, StructuredWire
from gxw.topology import layout_metrics


def _node(offset, kind, symbol, bounds, ports=()):
    return StructuredNode(offset, 0, 0, kind, symbol, Rect(*bounds),
                          tuple(PortDescriptor(16, code, x, y, b'') for code, x, y in ports),
                          None, None, b'')


def _wire(offset, start, end, *, record_class=2):
    return StructuredWire(offset, 0, Point(*start), Point(*end), (0, 0, 0, 0, 0), 0, b'',
                          record_class=record_class)


def _program(*networks):
    nodes = tuple(node for network in networks for node in network[0])
    wires = tuple(wire for network in networks for wire in network[1])
    blocks = tuple(StructuredBlock(i, 0, 20, tuple(record.offset for record in (*n, *w)), b'')
                   for i, (n, w) in enumerate(networks))
    return StructuredProgram('MAIN', None, len(nodes) + len(wires), 20, 0, nodes, wires,
                             (), b'', b'', blocks)


def test_layout_metrics_measure_complete_connection_and_legacy_bottom_bus():
    nodes = (
        _node(1, NodeKind.INPUT, 'A', (0, 1, 2, 3), [(2, 2, 1)]),
        _node(2, NodeKind.OUTPUT, 'B', (12, 1, 14, 3), [(3, 0, 1)]),
    )
    wires = (
        _wire(3, (2, 2), (4, 2)),
        _wire(4, (4, 2), (4, 8)),
        _wire(5, (4, 8), (10, 8)),
        _wire(6, (10, 8), (10, 2)),
        _wire(7, (10, 2), (12, 2)),
    )
    metrics, empty = layout_metrics(_program((nodes, wires), ((), ())))
    assert metrics == {
        'network_index': 0, 'crossings': 0, 'same_net_crossings': 0, 'inter_net_crossings': 0,
        'bottom_bus_fallbacks': 1, 'max_wire_length': 22, 'max_bends': 4,
        'node_collisions': 0, 'text_collisions': 0,
    }
    assert empty['network_index'] == 1
    assert all(value == 0 for key, value in empty.items() if key != 'network_index')


def test_layout_metrics_distinguish_interior_crossings_from_junctions_and_measure_large_coordinates():
    x = 1_000_000_000
    cross = (_wire(1, (0, 4), (x, 4)), _wire(2, (9, 0), (9, 8)))
    connected_elsewhere = (*cross, _wire(3, (0, 4), (0, 0)), _wire(4, (0, 0), (9, 0)))
    junction = (*cross, _wire(5, (9, 4), (9, 4), record_class=3))
    diagonal = _wire(6, (1, 1), (x, 3))
    inter, same, joined = layout_metrics(_program(
        ((), (*cross, diagonal)),
        ((), tuple(_wire(w.offset + 10, (w.start.x, w.start.y), (w.end.x, w.end.y))
                   for w in connected_elsewhere)),
        ((), tuple(_wire(w.offset + 20, (w.start.x, w.start.y), (w.end.x, w.end.y), record_class=w.record_class)
                   for w in junction)),
    ))
    assert (inter['crossings'], inter['inter_net_crossings'], inter['max_wire_length']) == (1, 1, x)
    assert (same['crossings'], same['same_net_crossings'], same['max_bends']) == (1, 1, 3)
    assert joined['crossings'] == 0


def test_layout_metrics_uses_visible_terminal_labels_and_body_bounds():
    node = _node(1, NodeKind.INPUT, 'POWER', (0, 0, 2, 2), [(2, 2, 1)])
    adjacent = _node(2, NodeKind.OUTPUT, 'RESULT', (1, 0, 3, 2), [(3, 0, 1)])
    metrics, = layout_metrics(_program(((node, adjacent), ())))
    assert metrics['node_collisions'] == 0
    assert metrics['text_collisions'] == 1
    box = _node(3, NodeKind.FUNCTION, 'A', (5, 1, 10, 5))
    other = _node(4, NodeKind.FUNCTION, 'B', (9, 2, 14, 6))
    metrics, = layout_metrics(_program(((box, other), ())))
    assert metrics['node_collisions'] == 1
    assert metrics['text_collisions'] == 0
