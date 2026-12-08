# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Geometry measurements for native FBD records and their SVG preview."""

from collections import defaultdict
from dataclasses import replace
from heapq import heappop, heappush
from itertools import combinations
from unicodedata import category, east_asian_width
from xml.etree import ElementTree

from .connectivity import _point_on_wire, build_connectivity_graph
from .models import NodeKind, Point
from .render import _render_single

_SVG = '{http://www.w3.org/2000/svg}'
_GRID_PIXELS = 34


def layout_metrics(program, *, sources=None):
    """Measure each physical network in its block-local coordinate space.

    Strict interior crossings exclude any explicit junction, wire end or port.
    Same-net and different-net crossings are reported separately. Length and
    bends measure whole shortest connections in editor grid units. Node and
    text collisions count pairs with positive overlap in the preview. Text
    bounds use the SVG positions, anchors and sizes with deterministic glyph
    advances, independent of locally installed fonts.
    """
    views = program.block_views() if program.blocks else ()
    return [_measure_block(index, view, sources) for index, view in enumerate(views)]


def _measure_block(index, view, sources):
    # Diagonal records have no verified electrical meaning. Keep measurable
    # orthogonal fragments, including those with missing terminals.
    wires = tuple(wire for wire in view.wires
                  if wire.start.x == wire.end.x or wire.start.y == wire.end.y)
    view = replace(view, wires=wires)
    graph = build_connectivity_graph(view)
    wire_by_offset = {wire.offset: wire for wire in wires}
    wire_owners = {offset: net.index for net in graph.nets for offset in net.wire_offsets}
    junctions = {point for wire in wires for point in (wire.start, wire.end)}
    junctions.update(node.port_point(i) for node in view.nodes for i in range(len(node.ports)))
    horizontal = [wire for wire in wires if wire.start.y == wire.end.y and wire.start.x != wire.end.x]
    vertical = [wire for wire in wires if wire.start.x == wire.end.x and wire.start.y != wire.end.y]
    crossings = _crossings(horizontal, vertical, junctions, wire_owners)
    bottom = max((node.bbox.bottom for node in view.nodes), default=None)
    fallback_count = _bottom_tracks(horizontal, vertical, bottom)
    lengths, bends = 0, 0
    for net in graph.nets:
        edges = [wire_by_offset[offset] for offset in net.wire_offsets]
        net_length, net_bends = _path_metrics(net.ports, edges)
        lengths, bends = max(lengths, net_length), max(bends, net_bends)
    nodes, text = _preview_boxes(view, sources)
    return {
        'network_index': index,
        'crossings': sum(crossings),
        'same_net_crossings': crossings[0],
        'inter_net_crossings': crossings[1],
        'bottom_bus_fallbacks': fallback_count,
        'max_wire_length': lengths,
        'max_bends': bends,
        'node_collisions': _overlap_count(nodes),
        'text_collisions': _overlap_count(text),
    }


def _crossings(horizontal, vertical, junctions, wire_owners):
    same_net, inter_net = set(), set()
    for across in horizontal:
        left, right = sorted((across.start.x, across.end.x))
        for upright in vertical:
            top, bottom = sorted((upright.start.y, upright.end.y))
            point = Point(upright.start.x, across.start.y)
            if point in junctions or not (left < point.x < right and top < point.y < bottom):
                continue
            target = same_net if wire_owners.get(across.offset) == wire_owners.get(upright.offset) else inter_net
            target.add(point)
    return len(same_net), len(inter_net)


def _bottom_tracks(horizontal, vertical, bottom):
    """Count legacy bottom tracks with two straight return legs to node level."""
    if bottom is None:
        return 0
    returning_columns = defaultdict(set)
    for wire in vertical:
        top, end = sorted((wire.start.y, wire.end.y))
        if top <= bottom < end:
            returning_columns[end].add(wire.start.x)
    tracks = set()
    for wire in horizontal:
        row = wire.start.y
        left, right = sorted((wire.start.x, wire.end.x))
        if row >= bottom + 3 and left in returning_columns[row] and right in returning_columns[row]:
            tracks.add((row, left, right))
    return len(tracks)


def _path_metrics(ports, wires):
    cuts = {port.point for port in ports}
    cuts.update(point for wire in wires for point in (wire.start, wire.end))
    adjacent = defaultdict(set)
    for wire in wires:
        along = sorted((point for point in cuts if _point_on_wire(point, wire)), key=lambda p: (p.x, p.y))
        for start, end in zip(along, along[1:]):
            direction = 'h' if start.y == end.y else 'v'
            length = abs(start.x - end.x) + abs(start.y - end.y)
            adjacent[start].add((end, direction, length))
            adjacent[end].add((start, direction, length))
    if not adjacent:
        return 0, 0
    # Native direction is the low bit for both regular and negated formals.
    drivers = {port.point for port in ports if not port.port_kind_code & 1}
    sinks = {port.point for port in ports if port.port_kind_code & 1}
    tips = {point for point, neighbors in adjacent.items() if len(neighbors) == 1}
    open_tips = tips - drivers - sinks
    starts = drivers or open_tips or sinks
    goals = (sinks | open_tips) or drivers
    return _connection_maxima(adjacent, starts, goals)


def _connection_maxima(adjacent, starts, goals):
    max_length, max_bends = 0, 0
    for start in starts:
        initial = (start.x, start.y, '')
        pending = [(0, 0, initial)]
        best = {initial: (0, 0)}
        remaining = goals - {start}
        while pending and remaining:
            length, bends, state = heappop(pending)
            if best[state] != (length, bends):
                continue
            point, incoming = Point(*state[:2]), state[2]
            if point in remaining:
                remaining.remove(point)
                max_length, max_bends = max(max_length, length), max(max_bends, bends)
            for neighbor, direction, step in adjacent.get(point, ()):
                next_state = (neighbor.x, neighbor.y, direction)
                cost = (length + step, bends + int(bool(incoming) and incoming != direction))
                if next_state not in best or cost < best[next_state]:
                    best[next_state] = cost
                    heappush(pending, (*cost, next_state))
    return max_length, max_bends


def _preview_boxes(view, sources):
    # An opaque legacy terminal can lack a usable port. There is no label
    # anchor in that case, but the rest of the network is still measurable.
    view = replace(view, nodes=tuple(node for node in view.nodes
                                    if node.ports or node.kind not in {NodeKind.INPUT, NodeKind.OUTPUT}))
    try:
        svg = ElementTree.fromstring(_render_single(view, sources))
    except ElementTree.ParseError:
        # A legacy label can contain a code point invalid in XML. Electrical
        # metrics still work for that network.
        return [], []
    nodes, text = [], []
    by_offset = {str(node.offset): node for node in view.nodes}
    for group in svg.iter(_SVG + 'g'):
        node = by_offset.get(group.get('data-node-offset'))
        if node is None:
            continue
        body = group.find(_SVG + 'rect')
        if body is not None:
            x, y, width, height = (float(body.get(key)) for key in ('x', 'y', 'width', 'height'))
            nodes.append((x, y, x + width, y + height))
        elif node.ports and group.find(_SVG + 'path') is not None:
            # The renderer draws a contact/coil band around the execution row.
            y = node.port_point(0).y * _GRID_PIXELS
            nodes.append((node.bbox.left * _GRID_PIXELS, y - 12, node.bbox.right * _GRID_PIXELS, y + 12))
        for label in group.findall(_SVG + 'text'):
            text.extend(_text_boxes(label))
    return nodes, text


def _text_boxes(label):
    x, y = float(label.get('x')), float(label.get('y'))
    font = 15 if label.get('class') == 'symbol' else 13
    anchor = label.get('text-anchor')
    spans = label.findall(_SVG + 'tspan')
    for line in spans or [label]:
        y += float(line.get('dy', '0'))
        line_x = float(line.get('x', x))
        value = line.text or ''
        if label.get('{http://www.w3.org/XML/1998/namespace}space') != 'preserve':
            value = ' '.join(value.split())
        cells = sum(2 if east_asian_width(char) in {'W', 'F'} else 1
                    for char in value if category(char) not in {'Cf', 'Mn', 'Me'})
        width = cells * font * 0.60
        if width:
            left = line_x - width * (1 if anchor == 'end' else .5 if anchor == 'middle' else 0)
            yield left, y - font * .80, left + width, y + font * .20


def _overlap_count(boxes):
    return sum(max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])
               for a, b in combinations(boxes, 2))
