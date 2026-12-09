# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Layer a structured network and connect its ports in the gaps between nodes."""
from collections import defaultdict
from math import ceil
from unicodedata import east_asian_width

from .models import GXWFormatError
from .topology import _cells, _route


def flow_geometry(nodes, ports, templates, members, levels, nets, top):
    rail = next((n for n in members if nodes[n]['template'] == 'left_rail'), None)
    physical = [n for n in members if n != rail]
    width = {n: templates[n].bbox.right - templates[n].bbox.left for n in physical}
    height = {n: templates[n].bbox.bottom - templates[n].bbox.top for n in physical}
    ends = {n + '.' + key: (n, p) for n in members for key, p in ports[n].items()}
    terminals = {n for n in physical if nodes[n]['template'] in ('input', 'output')}
    attached, inputs = {}, defaultdict(list)
    for net in nets:
        endpoints = [ends[e] for e in net]
        for n, p in endpoints:
            if n in terminals and len(net) == 2:
                owner, pin = next(other for other in endpoints if other != (n, p))
                if owner not in terminals and owner != rail:
                    attached[n] = (owner, pin, p)
            if n != rail and p['x'] == 0:
                inputs[n].extend((source, out, p) for source, out in endpoints
                                 if source != rail and out['x'] != 0)
    core = [n for n in physical if n not in attached]
    positions = {}
    left_pad, right_pad = defaultdict(int), defaultdict(int)
    for n in core:
        if n not in terminals:
            # Contacts, coils and FB instance names are centred on the symbol.
            label_px = sum(18 if east_asian_width(c) in ('F', 'W') else 9 for c in nodes[n]['symbol'])
            overhang = max(0, ceil((label_px / 34 - width[n]) / 2))
            left_pad[n] = right_pad[n] = overhang
    for n in terminals:
        owner = attached[n][0] if n in attached else n
        padding = ceil(len(nodes[n]['symbol']) / 2) + (4 if n in attached else 1)
        side = left_pad if nodes[n]['template'] == 'input' else right_pad
        side[owner] = max(side[owner], padding)
    cursor = 5
    # Native execution order is top-to-bottom then left-to-right. Keep later
    # callables from moving above a preceding callable when aligning data pins.
    last_call_y = top
    last_call_index = -1
    for level in sorted({levels[n] for n in core}):
        column = [n for n in core if levels[n] == level]
        x = cursor + max(left_pad[n] for n in column)
        next_y = top
        for n in column:
            align = [positions[s][1] + out['y'] - pin['y'] for s, out, pin in inputs[n]
                     if s in positions]
            y = max(next_y, align[0] if align else top)
            if nodes[n]['template'].startswith(('function:', 'function_block:')):
                index = members.index(n)
                y = max(y, last_call_y + int(index < last_call_index))
                last_call_y, last_call_index = y, index
            positions[n] = x, y
            next_y = y + height[n] + 3
        cursor = x + max(width[n] + right_pad[n] for n in column) + 6
    for n, (owner, pin, port) in attached.items():
        x, y = positions[owner]
        direction = -1 if nodes[n]['template'] == 'input' else 1
        positions[n] = x + pin['x'] + 2 * direction - port['x'], y + pin['y'] - port['y']
    bottom = max(positions[n][1] + height[n] for n in physical)
    right = max(positions[n][0] + width[n] + right_pad[n] for n in physical)
    obstacles = set()
    for n, (x, y) in positions.items():
        if n in terminals:
            p = next(iter(ports[n].values()))
            px, py = x + p['x'], y + p['y']
            label = max(2, ceil(len(nodes[n]['symbol']) / 2))
            far = px + (-label if nodes[n]['template'] == 'input' else label)
            obstacles.update(_cells((far, py), (px, py)))
        else:
            obstacles.update((cx, cy) for cx in range(x, x + width[n] + 1)
                             for cy in range(y, y + height[n] + 1))
    obstacles.update((x, y) for x in (0, 1) for y in range(bottom + len(nets) + 8))
    obstacles.update((x, top - 1) for x in range(right + 9))
    # Reserve horizontal entry/exit cells even for pins on nets routed later.
    escapes = {}
    for text, (n, p) in ends.items():
        if n == rail:
            continue
        x, y = positions[n]
        point = (x + p['x'], y + p['y'])
        lead = (point[0] + (1 if p['x'] else -1), point[1])
        escapes[text] = point, lead
    reserved = {lead for point, lead in escapes.values()}
    occupied, corners, all_segments = defaultdict(set), set(), []
    if rail:
        all_segments.append(((1, 0), (1, bottom + 2)))

    def route_net(net):
        nonlocal bottom
        powered = rail is not None and rail + '.OUT' in net
        pins = [escapes[e] for e in net if e in escapes]
        blocked = obstacles | corners | (reserved - {lead for _, lead in pins})
        lines = []
        def line(a, b):
            if a != b:
                lines.append(tuple(sorted((a, b))))
        if powered:
            # Individual taps on the native rail keep parallel branches horizontal.
            for point, lead in pins:
                start = (1, point[1])
                path = _route(start, lead, blocked, maximum_x=right+8, maximum_y=bottom+6,
                              crossings=occupied, bend_cost=3)
                for a, b in zip(path, path[1:]):
                    line(a, b)
                line(lead, point)
        else:
            # First try a straight line or a common vertical trunk in the gap.
            sources = [lead[0] for point, lead in pins if lead[0] > point[0]]
            sinks = [lead[0] for point, lead in pins if lead[0] < point[0]]
            direct = False
            if sources and sinks and max(sources) <= min(sinks):
                lo, hi = max(sources), min(sinks)
                for x in sorted(range(lo, hi+1), key=lambda col: abs(2*col-lo-hi)):
                    ys = [point[1] for point, _ in pins]
                    branches = [(lead, (x, lead[1])) for _, lead in pins]
                    branches.append(((x, min(ys)), (x, max(ys))))
                    if any(_cells(a, b).intersection(blocked | occupied.keys()) for a, b in branches):
                        continue
                    for a, b in branches:
                        line(a, b)
                    direct = True
                    break
            if not direct:
                # Connect each remaining pin to the nearest routed conductor.
                # Crossing an existing different net is legal only in its interior.
                tree = {pins[0][1]}
                pending = [lead for _, lead in pins[1:]]
                while pending:
                    dist, target, start = min((abs(p[0]-q[0])+abs(p[1]-q[1]), p, q)
                                              for p in pending for q in tree)
                    pending.remove(target)
                    if dist:
                        path = _route(start, target, blocked, maximum_x=right+8,
                                      maximum_y=bottom+len(nets)+6, crossings=occupied, bend_cost=3)
                        for a, b in zip(path, path[1:]):
                            line(a, b)
                            tree.update(_cells(a, b) - occupied.keys())
            for point, lead in pins:
                line(point, lead)
        # A continuous run must remain one wire across interior crossings.
        groups = defaultdict(list)
        for a, b in lines:
            axis = 0 if a[1] == b[1] else 1
            groups[axis, a[1-axis]].append((a[axis], b[axis]))
        for (axis, fixed), intervals in groups.items():
            merged = []
            for lo, hi in sorted(intervals):
                if merged and lo <= merged[-1][1]:
                    merged[-1] = merged[-1][0], max(hi, merged[-1][1])
                else:
                    merged.append((lo, hi))
            for lo, hi in merged:
                a, b = ((lo, fixed), (hi, fixed)) if axis == 0 else ((fixed, lo), (fixed, hi))
                for point in _cells(a, b):
                    occupied[point].add('h' if axis == 0 else 'v')
                corners.update((a, b))
                all_segments.append((a, b))
                bottom = max(bottom, a[1], b[1])
    for net in nets:
        route_net(net)
    return positions, all_segments, bottom + 3
