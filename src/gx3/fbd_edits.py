# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Build witnessed FBD/LD records and patch only their target XML spans."""
from dataclasses import dataclass, field
import re
from typing import NamedTuple
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape

from plc.fbd_text import text_cells, widest_pin_row
from plc.identifiers import GX3_IDENTIFIER, GX3_NAME, gx3_name

from .fbddb import _canvas_graph, _node, _unknown_records
from .fbd_catalog import fbd_forms
from .models import GX3FormatError


_LABEL_PATH = re.compile(rf"{GX3_NAME}(?:\.(?:{GX3_NAME}|[0-9]+))*")
_START_TAG = re.compile(rb"""<(?:[^>"']|"[^"]*"|'[^']*')*>""")
_SHAPES = {"leftPowerRail", "contact", "coil", "inVariable", "outVariable", "block"}
_EDIT_FIELDS = {
    "add_node": {"key", "kind", "position", "execution_order", "symbol", "negated", "edge", "storage",
                 "type_name", "instance_name", "input_count", "data_type"},
    "connect": {"source", "target", "bends"},
    "disconnect": {"source", "target"},
    "set_symbol": {"node", "symbol"},
    "move_node": {"node", "position"},
}
_NS = ('xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
       'xmlns:xsd="http://www.w3.org/2001/XMLSchema"')
EMPTY_CANVAS = ('<?xml version="1.0" encoding="utf-16"?>'
                f'<body {_NS}><LD></LD><addData><data name="docInformation" handleUnknown="preserve">'
                f'<docInformation {_NS} gridActive="true" showExecNumber="false">'
                '<version>2.1.18.0.1</version></docInformation></data></addData></body>')


@dataclass
class _Span:
    name: str
    attrs: dict
    start: int
    opening_end: int
    empty: bool
    children: list = field(default_factory=list)
    close: int = 0
    end: int = 0

    def child(self, name):
        return next((item for item in self.children if item.name == name), None)

    def descendants(self):
        yield self
        for item in self.children:
            yield from item.descendants()


def _spans(raw):
    parser = expat.ParserCreate("utf-8")
    stack, roots = [], []

    def start(name, attrs):
        begin = parser.CurrentByteIndex
        tag = _START_TAG.match(raw, begin)
        span = _Span(name, attrs, begin, tag.end(), tag[0].endswith(b"/>"))
        (stack[-1].children if stack else roots).append(span)
        stack.append(span)

    def end(_):
        span = stack.pop()
        span.close = parser.CurrentByteIndex
        span.end = span.opening_end if span.empty else _START_TAG.match(raw, span.close).end()

    def reject_doctype(*_):
        raise GX3FormatError("FBD edits require a worksheet without a document type")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.Parse(raw, True)
    return roots[0]


def _put(raw, start, end, value):
    return raw[:start] + value + raw[end:]


def _append(raw, parent, value):
    if parent.empty:
        return _put(raw, parent.opening_end - 2, parent.opening_end,
                    b">" + value + b"</" + parent.name.encode() + b">")
    return _put(raw, parent.close, parent.close, value)


def _encode(node):
    return ET.tostring(node, encoding="utf-8")


def _add(parent, element_name, **attrs):
    return ET.SubElement(parent, element_name, {key: str(value) for key, value in attrs.items()})


def _point(parent, coords, tag="position"):
    _add(parent, tag, x=coords[0], y=coords[1])


def _extension(parent, key, **attrs):
    data = parent.find("addData")
    if data is None:
        data = _add(parent, "addData")
    return _add(_add(data, "data", name=key, handleUnknown="preserve"), key, **attrs)


def _coords(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(type(v) is not int or not 0 <= v <= 32767 for v in value)):
        raise GX3FormatError("FBD coordinates must be two nonnegative grid integers within 0–32767")
    return tuple(value)


def _symbol(value):
    # Devices and simple identifiers share this shape. The compiler checks scope and type.
    if (not isinstance(value, str) or not 1 <= len(value) <= 128
            or not (_LABEL_PATH.fullmatch(value) or re.fullmatch(r"[A-Za-z0-9_#.:+\-]+", value))):
        raise GX3FormatError("Use a simple FBD label, device or literal")
    return value


class _BlockSpec(NamedTuple):
    inputs: tuple
    outputs: tuple
    negatable: set
    needs_instance: bool
    width: int
    input_variants: dict | None = None
    value_types: tuple = ()


def _text_width(cells):
    # A GX3 row is four grid units high. Allow three units for a full-width glyph.
    return (3 * cells + 1) // 2


def operand_width(node):
    symbol = node.get("symbol")
    return max(13, _text_width(text_cells(symbol)) + 2) if isinstance(symbol, str) else 13


def block_spec_for_node(node, specs):
    name = node.get("type_name")
    if not isinstance(name, str) or name.upper() not in specs:
        raise GX3FormatError("Block has no verified FBD pin interface")
    spec = specs[name.upper()]
    instance = node.get("instance_name")
    if spec.needs_instance and isinstance(instance, str):
        spec = spec._replace(width=max(spec.width, _text_width(text_cells(instance)) + 4))
    if "data_type" in node and node["data_type"] not in spec.value_types:
        allowed = ", ".join(spec.value_types) or "none"
        raise GX3FormatError(f"{name} does not have that verified data_type (allowed: {allowed})")
    if "input_count" not in node:
        return spec
    count = node["input_count"]
    variants = spec.input_variants or {}
    if type(count) is not int or str(count) not in variants:
        allowed = ", ".join(variants) or "none"
        raise GX3FormatError(f"{name} does not have that verified input_count (allowed: {allowed})")
    return spec._replace(inputs=variants[str(count)])


def _block_specs(new_pous, *, cpu="FX5U", version=None, saved_pous=()):
    specs = {name: _BlockSpec(tuple(pin for pin, _ in row["inputs"]), tuple(pin for pin, _ in row["outputs"]),
                              set(row["negatable"]), row["requires_instance"], row["width"],
                              {count: tuple(pin for pin, _ in pins) for count, pins in row["input_variants"].items()},
                              row.get("value_types", ()))
             for name, row in fbd_forms(cpu, version).items()}
    for pou in (*saved_pous, *new_pous):
        name = pou["name"]
        if pou.get("pou_type") != "function_block" or not gx3_name(name) or name.upper() in specs:
            raise GX3FormatError("FBD declarations require a uniquely named custom ST function block")
        rows = pou.get("local_labels", ())
        inputs = (*(('EN',) if pou.get("en_eno", True) else ()),
                  *(row["name"] for row in rows if row.get("class") == "VAR_INPUT"))
        outputs = (*(('ENO',) if pou.get("en_eno", True) else ()),
                   *(row["name"] for row in rows if row.get("class") == "VAR_OUTPUT"))
        pins = (*inputs, *outputs)
        if (any(row.get("class") == "VAR_IN_OUT" for row in rows)
                or any(not gx3_name(pin) for pin in pins)
                or len({pin.casefold() for pin in pins}) != len(pins)):
            raise GX3FormatError("Custom FBD blocks require unique input and output pin names")
        negatable = {"EN", "ENO"} | {row["name"] for row in rows if row["data_type"].upper() == "BOOL"}
        row = widest_pin_row((i, pin) for side in (inputs, outputs) for i, pin in enumerate(side))
        # Leave two units at each edge and a clear gap between opposite pins.
        width = max(18, _text_width(text_cells(name)) + 4, _text_width(row) + 6)
        specs[name.upper()] = _BlockSpec(inputs, outputs, negatable, True, width)
    return specs


def _new_node(edit, ident, specs, declarations, forms):
    kind = edit.get("kind")
    if kind not in _SHAPES:
        raise GX3FormatError(f"Unsupported FBD node type {kind!r}")
    order = edit.get("execution_order")
    if type(order) is not int or not 1 <= order <= 32767:
        raise GX3FormatError("FBD execution order must be a positive integer up to 32767")
    width, height = (4 if kind == "leftPowerRail" else operand_width(edit)), 4
    fields = {}
    kind_fields = {"leftPowerRail": set(), "contact": {"symbol", "negated", "edge"}, "coil": {"symbol", "storage"},
                   "inVariable": {"symbol"}, "outVariable": {"symbol"}, "block": {"type_name", "instance_name", "input_count", "data_type"}}
    if edit.keys() - {"op", "key", "kind", "position", "execution_order"} - kind_fields[kind]:
        raise GX3FormatError(f"Unsupported properties for FBD {kind}")
    if kind == "block":
        type_name = edit.get("type_name")
        spec = block_spec_for_node(edit, specs)
        inputs, outputs, width = spec.inputs, spec.outputs, spec.width
        negatable, needs_instance = spec.negatable, spec.needs_instance
        form = forms.get(type_name.upper(), {})
        height = 4 + 4 * max(len(inputs), len(outputs))
        instance = edit.get("instance_name")
        if needs_instance:
            if not gx3_name(instance) or declarations.get(instance.casefold(), "").upper() != type_name.upper():
                raise GX3FormatError("The block needs a matching local instance declaration")
            fields["instanceName"] = instance
        elif instance is not None:
            raise GX3FormatError("This FBD block has no instance")
        fields["typeName"] = form.get("name", type_name)
    if kind == "contact":
        if type(edit.get("negated", False)) is not bool:
            raise GX3FormatError("FBD contact negation must be boolean")
        if edit.get("negated") is True:
            fields["negated"] = "true"
        if "edge" in edit:
            if edit["edge"] not in {"rising", "falling"}:
                raise GX3FormatError("Unknown FBD contact edge")
            fields["edge"] = edit["edge"]
    if kind == "coil" and "storage" in edit:
        if edit["storage"] not in {"set", "reset"}:
            raise GX3FormatError("Unknown FBD coil storage type")
        fields["storage"] = edit["storage"]
    node = ET.Element(kind, dict(localId=str(ident), height=str(height), width=str(width),
                                executionOrderId=str(order), **fields))
    _point(node, _coords(edit.get("position")))
    used = 1
    if kind == "leftPowerRail":
        pin = _add(node, "connectionPointOut", formalParameter=ident + 1)
        _point(pin, (4, 2), "relPosition")
        _extension(pin, "linkInformation", executionOrder=order, localId=ident + 1)
        used += 1
    elif kind == "block":
        in_group, _, out_group = [_add(node, side) for side in ("inputVariables", "inOutVariables", "outputVariables")]
        for names, group, side, x in ((inputs, in_group, "In", 0), (outputs, out_group, "Out", width)):
            for index, name in enumerate(names):
                attrs = {"hidden": "true"} if side == "Out" and name in form.get("hidden_outputs", ()) else {}
                pin = _add(_add(group, "variable", formalParameter=name, **attrs), f"connectionPoint{side}")
                _point(pin, (x, 6 + index * 4), "relPosition")
        image = {"imageWidth": 8, "imageHeight": 0} if form.get("image") else {}
        _extension(node, "blockInformation", canEditLabel=str(needs_instance).lower(),
                   extensible=str(form.get("extensible", False)).lower(), **image)
        params = _extension(node, "parameterInformations")
        for name in (*inputs, *outputs):
            attrs = {"negatable": "true"} if name in negatable else {}
            _add(params, "parameterInformation", formalParameter=name, localId=ident + used,
                 executionOrder=order, **attrs)
            used += 1
    else:
        if kind != "inVariable":
            _add(node, "connectionPointIn")
        tag = "variable" if kind in {"coil", "contact"} else "expression"
        _add(node, tag).text = _symbol(edit.get("symbol"))
    return node, used


def _canvas(raw, index):
    root, spans = ET.fromstring(raw.decode()), _spans(raw)
    pairs = [(root, spans)] if root.tag in {"LD", "FBD"} else [
        (node, span) for node, span in zip(root, spans.children) if node.tag in {"LD", "FBD"}]
    if not 0 <= index < len(pairs):
        raise GX3FormatError("Select one native FBD/LD canvas")
    return pairs[index]


def _node_map(canvas, spans):
    pairs = [(element, span) for element, span in zip(canvas, spans.children) if element.get("localId")]
    by_id = {element.get("localId"): (element, span) for element, span in pairs}
    if len(pairs) != len(by_id):
        raise GX3FormatError("FBD canvas has duplicate node IDs")
    return by_id


def _node_at(nodes, refs, value):
    ident = refs.get(value, value) if isinstance(value, str) else None
    if ident not in nodes:
        raise GX3FormatError(f"Unknown FBD node {value!r}")
    element, span = nodes[ident]
    if element.tag not in _SHAPES:
        raise GX3FormatError("That FBD node type is opaque to the writer")
    return ident, element, span


def _endpoint(nodes, refs, value, direction):
    if not isinstance(value, dict) or set(value) - {"node", "port"}:
        raise GX3FormatError("A connection endpoint needs a node and an optional formal pin")
    ident, element, span = _node_at(nodes, refs, value.get("node"))
    model, _ = _node(element, 0)
    formal = value.get("port")
    ports = [p for p in model["ports"] if p["direction"] == direction
             and (formal is None or p["formal_parameter"] == formal)]
    if len(ports) != 1 or ports[0]["anchor"] is None:
        raise GX3FormatError(f"Unknown or unpositioned FBD {direction} pin {ident}/{formal}")
    port = ports[0]
    formal = port["formal_parameter"]
    if port["declaration_group"]:
        group = span.child(port["declaration_group"])
        span = next(child for child in group.children if child.attrs.get("formalParameter") == formal)
    span = span.child("connectionPointIn") if direction == "input" else None
    return ident, port["anchor"], formal, span, model["execution_order"]


def _edit_wire(raw, nodes, refs, edit):
    sid, source, formal, _, source_order = _endpoint(nodes, refs, edit.get("source"), "output")
    tid, target, _, target_span, target_order = _endpoint(nodes, refs, edit.get("target"), "input")
    if sid == tid or target_span is None:
        raise GX3FormatError("FBD wire requires distinct nodes and a stored receiving pin")
    existing = [c for c in target_span.children if c.name == "connection" and
                c.attrs.get("refLocalId") == sid and c.attrs.get("formalParameter") == formal]
    if edit["op"] == "disconnect":
        if len(existing) != 1:
            raise GX3FormatError("Select exactly one existing FBD wire")
        wire = existing[0]
        original = ET.fromstring(raw[wire.start:wire.end])
        if any(_unknown_records(original)) or any(
               c.name not in {"connection", "position", "addData", "data", "connectionInformation"}
               for c in wire.descendants()) or any(c.name == "connectionInformation" and any(
                   c.attrs.get(flag) == "true" for flag in ("useAutoConnector", "useUserConnector", "invisible",
                                                           "wasExplicitFeedback")) for c in wire.descendants()):
            raise GX3FormatError("Cannot remove an opaque FBD wire")
        return _put(raw, wire.start, wire.end, b""), (sid, tid)
    if existing:
        raise GX3FormatError("Duplicate FBD wire")
    if source_order is None or target_order is None or source_order >= target_order:
        raise GX3FormatError("New FBD wires require increasing execution order")
    bends = edit.get("bends", ())
    if not isinstance(bends, (list, tuple)):
        raise GX3FormatError("Wire bends must be a sequence of grid coordinates")
    points = [target, *(_coords(p) for p in bends), source]
    if any((a[0] == b[0]) == (a[1] == b[1]) for a, b in zip(points, points[1:])):
        raise GX3FormatError("FBD paths require nonzero horizontal or vertical segments")
    if len({tuple(p) for p in points}) != len(points):
        raise GX3FormatError("FBD path repeats a point")
    attrs = {"formalParameter": formal} if formal is not None else {}
    wire = ET.Element("connection", dict(refLocalId=sid, **attrs))
    for p in points:
        _point(wire, p)
    _extension(wire, "connectionInformation", useAutoConnector="false", useUserConnector="false",
               invisible="false", wasExplicitFeedback="false")
    return _append(raw, target_span, _encode(wire)), (sid, tid)


def _overlap(a, b):
    if not all(item["position"] and item["width"] and item["height"] for item in (a, b)):
        return False
    x0, y0 = a["position"]
    x1, y1 = b["position"]
    return (x0 < x1 + b["width"] and x1 < x0 + a["width"]
            and y0 < y1 + b["height"] and y1 < y0 + a["height"])


def edit_canvas(xml, index, edits, local_labels, new_pous, *, cpu, version, saved_pous=(), saved_declarations=()):
    """Apply explicit edits while preserving XML bytes outside edited spans."""
    raw = xml.encode()
    initial_canvas, initial_span = _canvas(raw, index)
    first = _node_map(initial_canvas, initial_span)
    ids = (span.attrs.get("localId", "") for span in initial_span.descendants())
    next_id = max((int(ident) for ident in ids if ident.isascii() and ident.isdecimal()), default=0) + 1
    forms = fbd_forms(cpu, version)
    specs = _block_specs(new_pous, cpu=cpu, version=version, saved_pous=saved_pous)
    declarations = {row["name"].casefold(): row["data_type"] for row in saved_declarations}
    for row in local_labels:
        key = row["name"].casefold()
        if key in declarations:
            raise GX3FormatError("Duplicate local label")
        declarations[key] = row["data_type"]
    refs, moved, wire_nodes = {}, set(), set()
    for edit in edits:
        if not isinstance(edit, dict) or edit.get("op") not in _EDIT_FIELDS:
            raise GX3FormatError("Unsupported FBD edit")
        op = edit["op"]
        if edit.keys() - {"op"} - _EDIT_FIELDS[op]:
            raise GX3FormatError(f"Unrecognized fields in FBD {op}")
        canvas, spans = _canvas(raw, index)
        nodes = _node_map(canvas, spans)
        if op == "add_node":
            key = edit.get("key")
            if not isinstance(key, str) or not GX3_IDENTIFIER.fullmatch(key) or key in refs:
                raise GX3FormatError("New FBD node keys must be unique identifiers")
            node, count = _new_node(edit, next_id, specs, declarations, forms)
            if next_id + count - 1 > 0x7fffffff:
                raise GX3FormatError("FBD local ID space exhausted")
            ident = str(next_id)
            refs[key] = ident
            moved.add(ident)
            next_id += count
            raw = _append(raw, spans, _encode(node))
        elif op in {"connect", "disconnect"}:
            raw, pair = _edit_wire(raw, nodes, refs, edit)
            wire_nodes.update(pair)
        elif op in {"set_symbol", "move_node"}:
            ident, element, span = _node_at(nodes, refs, edit.get("node"))
            if op == "set_symbol":
                tag = "variable" if element.tag in {"contact", "coil"} else "expression"
                child = span.child(tag)
                if child is None or child.children or child.empty:
                    raise GX3FormatError("FBD operand has no simple editable symbol")
                raw = _put(raw, child.opening_end, child.close, escape(_symbol(edit.get("symbol"))).encode())
            else:
                child = span.child("position")
                if child is None or set(child.attrs) != {"x", "y"} or child.children:
                    raise GX3FormatError("FBD node has no simple editable position")
                x, y = _coords(edit.get("position"))
                position = ET.Element("position", x=str(x), y=str(y))
                raw = _put(raw, child.start, child.end, _encode(position))
                moved.add(ident)
    canvas, spans = _canvas(raw, index)
    graph = _canvas_graph(canvas, index)
    by_id = {item["local_id"]: item for item in graph["nodes"]}
    for ident in moved:
        item = by_id[ident]
        if (item["position"][0] + item["width"] > 32767
                or item["position"][1] + item["height"] > 32767):
            raise GX3FormatError(f"FBD node {ident} exceeds the grid range")
        if any(_overlap(item, other) for key, other in by_id.items() if key != ident):
            raise GX3FormatError(f"FBD node {ident} overlaps another node")
    relevant = moved | wire_nodes
    for wire in graph["wires"]:
        if relevant.intersection((wire["source"], wire["target"])):
            positions = wire["positions"]
            if (not wire["resolved"] or not positions or positions[0] != wire["target_anchor"]
                    or positions[-1] != wire["source_anchor"]):
                raise GX3FormatError("FBD wire endpoints changed without a matching route")
    required = {(ident, i) for ident in refs.values() for i, port in enumerate(by_id[ident]["ports"])
                if port["direction"] == "input"}
    connected = {(w["target"], w["target_port_index"]) for w in graph["wires"] if w["resolved"]}
    if required - connected:
        raise GX3FormatError("New FBD nodes have unconnected input pins")
    retained = _node_map(canvas, spans)
    original = xml.encode()
    untouched = [ident for ident, (_, before) in first.items() if
                 original[before.start:before.end] == raw[retained[ident][1].start:retained[ident][1].end]]
    return raw.decode(), refs, tuple(untouched)
