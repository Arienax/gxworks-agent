# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Arrange symbolic GX Works3 FBD networks and generate explicit worksheet edits."""

from collections import defaultdict
from heapq import heappop, heappush
from statistics import median, median_low

from plc.identifiers import GX3_IDENTIFIER

from .fbd_edits import block_spec_for_node, operand_width
from .fbddb import _IMPLICIT_PORTS
from .models import GX3FormatError


_GRID_MAX = 32767
_ROW_GAP = 4
_COLUMN_GAP = 14
_NETWORK_GAP = 12


def _shape(node, specs):
    kind = node.get("kind")
    if kind == "block":
        spec = block_spec_for_node(node, specs)
        inputs, outputs, width = spec.inputs, spec.outputs, spec.width
        sides = {"input": inputs, "output": outputs}
        ports = {side: {pin: (0 if side == "input" else width, 6 + index * 4)
                        for index, pin in enumerate(pins)} for side, pins in sides.items()}
        return width, 4 + 4 * max(len(inputs), len(outputs)), ports
    if kind == "leftPowerRail":
        return 4, 4, {"output": {None: (4, 2)}}
    if kind not in ("inVariable", "outVariable", "contact", "coil"):
        raise GX3FormatError(f"Unsupported FBD node type {kind!r}")
    width = operand_width(node)
    return width, 4, {side: {None: (0 if side == "input" else width, 2)}
                      for side in _IMPLICIT_PORTS[kind]}


def _endpoint(value, direction, shapes):
    if not isinstance(value, dict) or set(value) - {"node", "port"}:
        raise GX3FormatError("A connection endpoint needs a node and an optional formal pin")
    key, pin = value.get("node"), value.get("port")
    if not isinstance(key, str) or key not in shapes:
        raise GX3FormatError("FBD connections must reference nodes in the same network")
    ports = shapes[key][2].get(direction, {})
    if pin is None and len(ports) == 1:
        pin = next(iter(ports))
    if (pin is not None and not isinstance(pin, str)) or pin not in ports:
        raise GX3FormatError(f"Unknown or ambiguous FBD {direction} pin {key}/{pin}")
    return key, pin


def _network(model, specs, seen):
    if (not isinstance(model, dict) or set(model) != {"nodes", "connections"}
            or not isinstance(model["nodes"], (list, tuple)) or not model["nodes"]
            or not isinstance(model["connections"], (list, tuple))):
        raise GX3FormatError("An FBD network requires nodes and a connections sequence")
    nodes, shapes = {}, {}
    for node in model["nodes"]:
        key = node.get("key") if isinstance(node, dict) else None
        if not isinstance(key, str) or not GX3_IDENTIFIER.fullmatch(key) or key in seen:
            raise GX3FormatError("New FBD node keys must be unique identifiers")
        if node.keys() & {"op", "position", "execution_order"}:
            raise GX3FormatError("Symbolic FBD nodes are assigned coordinates and execution order by the layout")
        nodes[key], shapes[key] = node, _shape(node, specs)
        seen.add(key)
    links = []
    for link in model["connections"]:
        if not isinstance(link, dict) or set(link) != {"source", "target"}:
            raise GX3FormatError("An FBD connection needs source and target endpoints")
        links.append((_endpoint(link["source"], "output", shapes), _endpoint(link["target"], "input", shapes)))
    if len(set(links)) != len(links):
        raise GX3FormatError("Duplicate FBD wire")
    required = {(key, pin) for key, (_, _, ports) in shapes.items() for pin in ports.get("input", {})}
    missing = required - {target for _, target in links}
    if missing:
        shows = sorted(f"{key}/{pin or 'input'}" for key, pin in missing)
        raise GX3FormatError("Unconnected FBD inputs: " + ", ".join(shows))
    return nodes, shapes, links


def _columns(nodes, shapes, links, *, spread_fanout=False):
    inputs, outputs = defaultdict(list), defaultdict(list)
    for source, target in links:
        inputs[target[0]].append((source, target[1]))
        outputs[source[0]].append((target, source[1]))
    ordinal = {key: index for index, key in enumerate(nodes)}
    levels = dict.fromkeys(nodes, 0)
    pending = {key: len(inputs[key]) for key in nodes}
    ready = [index for key, index in ordinal.items() if pending[key] == 0]
    keys = list(nodes)
    ordered = []
    while ready:
        node = keys[heappop(ready)]
        ordered.append(node)
        for (target, _), _ in outputs[node]:
            levels[target] = max(levels[target], levels[node] + 1)
            pending[target] -= 1
            if not pending[target]:
                heappush(ready, ordinal[target])
    if len(ordered) != len(nodes):
        raise GX3FormatError("FBD layout requires an acyclic network")
    columns = defaultdict(list)
    for node in ordered:
        # Draw an independent operand beside its first consumer. A long incoming
        # data wire would otherwise have to cross the preceding control branches.
        if nodes[node]["kind"] == "inVariable" and outputs[node]:
            destinations = [levels[target] for (target, _), _ in outputs[node]]
            levels[node] = min(destinations) - 1
            if spread_fanout and min(destinations) != max(destinations):
                levels[node] -= 1
        columns[levels[node]].append(node)
    column_levels = sorted(columns)
    layers = [columns[level] for level in column_levels]
    indices = {level: index for index, level in enumerate(column_levels)}
    levels = {node: indices[level] for node, level in levels.items()}
    for reverse, adjacent, side in ((False, inputs, "output"), (True, outputs, "input"), (False, inputs, "output")):
        rows = {key: row for column in layers for row, key in enumerate(column)}
        for column in reversed(layers) if reverse else layers:
            def rank(key):
                # Use the position of the neighbor and the order of pins on that side.
                neighbors = [rows[other] + shapes[other][2][side][pin][1] / (shapes[other][1] + 4)
                             for (other, pin), _ in adjacent[key]]
                return (median(neighbors) if neighbors else rows[key] + 0.5, rows[key])

            column.sort(key=rank)
            rows.update({key: row for row, key in enumerate(column)})
    return layers, inputs, outputs, levels


def _place(layers, shapes, inputs, outputs, top):
    positions, x = {}, 5
    for column in layers:
        row = top
        for node in column:
            _, height, ports = shapes[node]
            preferences = [positions[source][1] + shapes[source][2]["output"][pin][1] - ports["input"][own][1]
                           for (source, pin), own in inputs[node]]
            y = max(row, median_low(preferences) if preferences else row)
            positions[node] = (x, y)
            row = y + height + _ROW_GAP
        # Dense input banks need room for independent vertical wire segments.
        routes = sum(len(outputs[node]) for node in column)
        x += max(shapes[node][0] for node in column) + max(_COLUMN_GAP, routes + 1)
    # Move upstream inputs towards their downstream pins in otherwise unused space.
    for column in reversed(layers):
        lower = None
        for node in reversed(column):
            x, y = positions[node]
            _, height, ports = shapes[node]
            preferences = [positions[target][1] + shapes[target][2]["input"][pin][1] - ports["output"][own][1]
                           for (target, pin), own in outputs[node]]
            if preferences and not inputs[node]:
                preferred = max(y, median_low(preferences))
                positions[node] = (x, min(lower - height, preferred) if lower is not None else preferred)
            lower = positions[node][1] - _ROW_GAP
    return positions


def _rect(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def _touch(a, b):
    return max(a[0], b[0]) <= min(a[2], b[2]) and max(a[1], b[1]) <= min(a[3], b[3])


def _crossing(a, b):
    if a[1] != a[3]:
        a, b = b, a
    if a[1] == a[3] and b[0] == b[2] and a[0] < b[0] < a[2] and b[1] < a[1] < b[3]:
        return b[0], a[1]
    return None


def _path(*points):
    path = []
    for point in points:
        if path and path[-1] == point:
            continue
        if len(path) > 1 and (path[-2][0] == path[-1][0] == point[0]
                              or path[-2][1] == path[-1][1] == point[1]):
            path[-1] = point
        else:
            path.append(point)
    return path


def _net_ids(links):
    parents = list(range(len(links)))
    port_nets = {}

    def root(index):
        while parents[index] != index:
            index = parents[index]
        return index

    for index, link in enumerate(links):
        for side, endpoint in enumerate(link):
            previous = port_nets.setdefault((side, endpoint), index)
            parents[root(index)] = root(previous)
    return [root(index) for index in range(len(links))]


def _route(start, end, obstacles, occupied, net, lanes, left_gap, right_gap):
    """Try a straight or one-channel route, then detour through a free row."""
    sx, sy = start
    tx, ty = end
    middle = (sx + tx) // 2

    def score(path):
        segments = [_rect(a, b) for a, b in zip(path, path[1:])]
        if any(_touch(segment, box) for segment in segments for box in obstacles):
            return None
        crossings = set()
        for segment in segments:
            for other, owner in occupied:
                if net == owner or not _touch(segment, other):
                    continue
                point = _crossing(segment, other)
                if point is None:
                    return None
                crossings.add(point)
        length = sum(rect[2] - rect[0] + rect[3] - rect[1] for rect in segments)
        return len(crossings), length, len(path)

    candidates = [_path(start, end)] if sy == ty else []
    channel_edges = {sx + 1, tx - 1, middle}
    channel_edges.update(box[edge] + step for box in obstacles for edge, step in ((0, -1), (2, 1)))
    channel_edges.update(box[edge] + step for box, _ in occupied for edge, step in ((0, -1), (2, 1)))
    channels = sorted((col for col in channel_edges if sx < col < tx), key=lambda col: (abs(col - middle), col))
    candidates.extend(_path(start, (col, sy), (col, ty), end) for col in channels)

    best_path, best_score = None, None
    for path in candidates:
        result = score(path)
        if result is not None and (best_score is None or result < best_score):
            best_path, best_score = path, result
            if not result[0]:
                return best_path, best_score

    rows = sorted(lanes, key=lambda y: (abs(y - sy) + abs(y - ty), y))
    origins = range(left_gap[1], left_gap[0] - 1, -1)
    destinations = range(right_gap[0], right_gap[1] + 1)
    for row in rows:
        possible_length = tx - sx + abs(row - sy) + abs(row - ty)
        if best_score is not None and best_score[0] == 0 and possible_length > best_score[1]:
            break
        for left in origins:
            for right in destinations:
                if left >= right:
                    continue
                path = _path(start, (left, sy), (left, row), (right, row), (right, ty), end)
                result = score(path)
                if result is not None and (best_score is None or result < best_score):
                    best_path, best_score = path, result
                    if not result[0]:
                        break
            else:
                continue
            break
    return best_path, best_score


def _route_links(links, layers, shapes, levels, positions, boxes, *, try_lower_channel=False):
    nets = _net_ids(links)
    occupied, routed = [], {}
    bottom = max(box[3] for box in boxes.values())
    lanes = {box[edge] + step for box in boxes.values() for edge, step in ((1, -1), (3, 1))
             if 0 <= box[edge] + step <= bottom}
    lefts = [positions[layer[0]][0] for layer in layers]
    rights = [max(boxes[node][2] for node in layer) for layer in layers]
    counts = dict(crossings=0, bottom_bus_fallbacks=0, total_wire_length=0, bends=0)
    for index in sorted(range(len(links)), key=lambda i: (levels[links[i][1][0]] - levels[links[i][0][0]], i)):
        ((source, out_pin), (target, in_pin)) = links[index]
        start = tuple(a + b for a, b in zip(positions[source], shapes[source][2]["output"][out_pin]))
        end = tuple(a + b for a, b in zip(positions[target], shapes[target][2]["input"][in_pin]))
        source_level, target_level = levels[source], levels[target]
        left_gap = (rights[source_level] + 1, lefts[source_level + 1] - 1)
        right_gap = (rights[target_level - 1] + 1, lefts[target_level] - 1)
        obstacles = [box for node, box in boxes.items() if node not in (source, target)
                     and box[0] <= end[0] and box[2] >= start[0]]
        path, score = _route(start, end, obstacles, occupied, nets[index], lanes, left_gap, right_gap)
        if path is None:
            last_lanes = range(bottom + 1, min(_GRID_MAX, bottom + 2 * len(links) + 1) + 1)
            path, score = _route(start, end, obstacles, occupied, nets[index], last_lanes, left_gap, right_gap)
            if path is None:
                raise GX3FormatError(f"No isolated orthogonal FBD route between {source} and {target}")
            counts["bottom_bus_fallbacks"] += 1
        elif try_lower_channel and score[0] and bottom < _GRID_MAX:
            detour, detour_score = _route(start, end, obstacles, occupied, nets[index],
                                         (bottom + 1,), left_gap, right_gap)
            if detour is not None and detour_score[0] < score[0]:
                path, score = detour, detour_score
                counts["bottom_bus_fallbacks"] += 1
        crossings, length, points = score
        counts["crossings"] += crossings
        counts["total_wire_length"] += length
        counts["bends"] += points - 2
        occupied.extend((_rect(a, b), nets[index]) for a, b in zip(path, path[1:]))
        routed[index] = dict(source=source, source_port=out_pin, source_anchor=start, target=target,
                             target_port=in_pin, target_anchor=end, positions=list(reversed(path)))
    return [routed[index] for index in range(len(links))], counts


def _existing_extents(existing):
    nodes, wires = existing.get("nodes", ()), existing.get("wires", ())
    rows = [node["position"][1] + max(0, node.get("height") or 0)
            for node in nodes if node.get("position") is not None]
    rows.extend(point[1] for wire in wires
                for point in (*wire.get("positions", ()), wire.get("source_anchor"), wire.get("target_anchor"))
                if point is not None)
    order = max((node.get("execution_order") or 0 for node in nodes), default=0)
    return (max(8, max(rows) + _NETWORK_GAP) if rows else 8), max(0, order)


def _network_geometry(nodes, shapes, links, top, *, spread_fanout=False):
    layers, inputs, outputs, levels = _columns(nodes, shapes, links, spread_fanout=spread_fanout)
    positions = _place(layers, shapes, inputs, outputs, top)
    boxes = {node: (x, y, x + shapes[node][0], y + shapes[node][1]) for node, (x, y) in positions.items()}
    if any(max(box) > _GRID_MAX for box in boxes.values()):
        raise GX3FormatError("FBD layout exceeds the coordinate range")
    wires, counts = _route_links(links, layers, shapes, levels, positions, boxes, try_lower_channel=spread_fanout)
    return layers, positions, boxes, wires, counts


def layout_fbddb(networks, *, specs, existing=None):
    """Place each independent network and return geometry plus ordered worksheet edits."""
    if not isinstance(networks, (list, tuple)) or not networks:
        raise GX3FormatError("Supply at least one symbolic FBD network")
    edits, nodes, wires, seen = [], [], [], set()
    metrics = dict(networks=len(networks), crossings=0, bottom_bus_fallbacks=0, total_wire_length=0,
                   bends=0, node_overlaps=0, wire_node_collisions=0)
    top, order = _existing_extents(existing or {})
    for model in networks:
        declarations, shapes, links = _network(model, specs, seen)
        if order + len(declarations) > _GRID_MAX:
            raise GX3FormatError("FBD layout exceeds the execution order range")
        geometry = _network_geometry(declarations, shapes, links, top)
        execution_columns = geometry[0]
        if geometry[-1]["crossings"]:
            # A long branch from a shared operand may need room before the
            # first consumer's neighbors and below the last consumer's inputs.
            try:
                alternate = _network_geometry(declarations, shapes, links, top, spread_fanout=True)
            except GX3FormatError:
                pass
            else:
                if alternate[-1]["crossings"] < geometry[-1]["crossings"]:
                    geometry = alternate
        _, positions, boxes, network_wires, counts = geometry
        for column in execution_columns:
            for node in column:
                order += 1
                position = positions[node]
                width, height, ports = shapes[node]
                edits.append(dict(declarations[node], op="add_node", position=position, execution_order=order))
                anchors = [dict(direction=side, formal_parameter=pin, relative_position=relative,
                                anchor=tuple(a + b for a, b in zip(position, relative)))
                           for side, pins in ports.items() for pin, relative in pins.items()]
                nodes.append(dict(declarations[node], position=position, width=width, height=height,
                                  execution_order=order, ports=anchors))
        for wire in network_wires:
            source, target = {"node": wire["source"]}, {"node": wire["target"]}
            if wire["source_port"] is not None:
                source["port"] = wire["source_port"]
            if wire["target_port"] is not None:
                target["port"] = wire["target_port"]
            edits.append(dict(op="connect", source=source, target=target, bends=wire["positions"][1:-1]))
        wires.extend(network_wires)
        for metric, count in counts.items():
            metrics[metric] += count
        top = max(max(box[3] for box in boxes.values()),
                  max((point[1] for wire in network_wires for point in wire["positions"]), default=0)) + _NETWORK_GAP
    return dict(edits=edits, nodes=nodes, wires=wires,
                metrics=dict(metrics, nodes=len(nodes), wires=len(wires)))
