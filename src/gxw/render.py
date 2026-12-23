# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Deterministic SVG preview of the parsed native object graph."""
from html import escape

from plc.fbd_text import text_cells

from .structured_pou import structured_block_text

from .models import COIL_NODE_KINDS, GXWFormatError, NodeKind
from .object_model import _ports
from .semantic import CoilRole, ContactPolarity, LadderEdge, build_semantic_model


# Shared with layout_metrics. The native editor draws the pin names inside
# the connector margins and uses most of a grid row for the glyph height.
_LABEL_FONTS = {'symbol': 15, 'operand': 20, 'block-title': 20, 'formal': 24}
_LABEL_STYLES = ''.join(f'.{name}{{font-size:{size}px}}' for name, size in _LABEL_FONTS.items())


def render_structured_svg(program, *, sources=None):
    if len(program.blocks) > 1:
        import xml.etree.ElementTree as ET
        views = [ET.fromstring(_render_single(view, sources)) for view in program.block_views()]
        dimensions = [list(map(float, view.attrib['viewBox'].split())) for view in views]
        width, height = max(d[2] for d in dimensions), sum(d[3] for d in dimensions)
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="Structured Ladder FBD blocks">']
        y = 0
        for index, (view, dim) in enumerate(zip(views, dimensions)):
            view.set('y', str(y))
            view.set('width', str(dim[2]))
            view.set('height', str(dim[3]))
            view.set('data-block-index', str(index))
            parts.append(ET.tostring(view, encoding='unicode'))
            y += dim[3]
        return ''.join([*parts, '</svg>'])
    return _render_single(program, sources)


def _render_single(program, sources=None):
    model = build_semantic_model(program)
    ladder = {n.node_offset: n for n in (*model.contacts, *model.coils)}
    unit, margin = 34, 42
    right = max([1, *[n.bbox.right for n in program.nodes], *[max(w.start.x, w.end.x) for w in program.wires]])
    bottom = max([program.canvas_height, *[n.bbox.bottom for n in program.nodes]])
    def label_width(text):
        return text_cells(text) * _LABEL_FONTS['operand'] * 0.6

    heading = ''
    if program.blocks:
        try:
            heading = ' '.join(filter(None, structured_block_text(program.blocks[0].raw_header)))
        except GXWFormatError:
            pass  # Legacy blocks can still render their readable geometry.
    left_edge, right_edge = 0, right * unit
    for node in program.nodes:
        if node.kind in (NodeKind.INPUT, NodeKind.OUTPUT) and node.ports:
            pin = node.port_point(0).x * unit
            extent = label_width(node.symbol) + 6
            if node.kind == NodeKind.INPUT:
                left_edge = min(left_edge, pin - extent)
            else:
                right_edge = max(right_edge, pin + extent)
        elif node.kind == NodeKind.FUNCTION_BLOCK:
            center = (node.bbox.left + node.bbox.right) * unit / 2
            extent = label_width(node.symbol) / 2
            left_edge, right_edge = min(left_edge, center - extent), max(right_edge, center + extent)
    extra_y = 24 if heading else 0
    width = max(right_edge - left_edge, label_width(heading)) + 2 * margin
    height = bottom * unit + 2 * margin + extra_y
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="Structured Ladder FBD">',
             '<style>text{font-family:Consolas,"Microsoft YaHei",sans-serif;font-size:13px;fill:#213349}'
             '.wire{stroke:#58748e;stroke-width:2;fill:none}.node{stroke:#254a6e;stroke-width:2;fill:#f4f8fc}'
             f'{_LABEL_STYLES}'
             '.symbol,.operand{fill:#174f7d}.port{fill:#fff;stroke:#254a6e;stroke-width:1.5}</style>',
             f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
             f'<text class="network-heading" x="{margin}" y="{margin}">{escape(heading)}</text>' if heading else '',
             f'<g transform="translate({margin-left_edge} {margin+extra_y})">']
    for w in program.wires:
        if w.is_left_rail:
            parts.append(f'<path class="wire" data-left-rail="true" style="stroke-width:4" '
                         f'd="M{w.start.x*unit},{w.start.y*unit} L{w.end.x*unit},{w.end.y*unit}"/>')
        elif w.record_class==3:
            parts.append(f'<circle data-junction="true" cx="{w.start.x*unit}" cy="{w.start.y*unit}" r="4" fill="#58748e"/>')
        else:
            parts.append(f'<path class="wire" d="M{w.start.x*unit},{w.start.y*unit} L{w.end.x*unit},{w.end.y*unit}"/>')
    for n in program.nodes:
        x, y = n.bbox.left*unit, n.bbox.top*unit
        width, height = (n.bbox.right-n.bbox.left)*unit, (n.bbox.bottom-n.bbox.top)*unit
        parts.append(f'<g data-node-offset="{n.offset}"><title>{escape(n.symbol)}{escape(": "+n.type_name) if n.type_name else ""}</title>')
        element = ladder.get(n.offset)
        if (element is not None and element.execution_in is not None
                and element.edge != LadderEdge.UNKNOWN):
            cy = element.execution_in.point.y * unit
            parts.append(f'<path class="wire" d="M{x},{cy} H{x+width/3} M{x+width*2/3},{cy} H{x+width}"/>')
            if n.kind in COIL_NODE_KINDS:
                parts.append(f'<path class="wire" d="M{x+width*.42},{cy-11} Q{x+width*.15},{cy} {x+width*.42},{cy+11} M{x+width*.58},{cy-11} Q{x+width*.85},{cy} {x+width*.58},{cy+11}"/>')
                negated = element.role == CoilRole.NEGATED
                marker = {CoilRole.SET: "S", CoilRole.RESET: "R"}.get(element.role, "")
            else:
                parts.append(f'<path class="wire" d="M{x+width/3},{cy-11} V{cy+11} M{x+width*2/3},{cy-11} V{cy+11}"/>')
                negated = element.polarity == ContactPolarity.NORMALLY_CLOSED
                marker = ""
            if negated:
                parts.append(f'<path class="wire" d="M{x+width*.27},{cy+12} L{x+width*.73},{cy-12}"/>')
            marker = {LadderEdge.RISING: "↑", LadderEdge.FALLING: "↓"}.get(element.edge, marker)
            if marker:
                parts.append(f'<text x="{x+width/2}" y="{cy+5}" text-anchor="middle">{marker}</text>')
            parts.append(f'<text class="symbol" x="{x+width/2}" y="{cy-18}" text-anchor="middle">{escape(n.symbol)}</text>')
        elif n.kind==NodeKind.UNKNOWN and n.kind_code==0x10:
            parts.append(f'<rect class="node" x="{x}" y="{y}" width="{width}" height="{height}" rx="3"/>')
            parts.append(f'<text xml:space="preserve" x="{x+5}" y="{y+18}">')
            for index,line in enumerate(n.symbol.split('\n')):
                parts.append(f'<tspan x="{x+5}" dy="{0 if index==0 else 18}">{escape(line)}</tspan>')
            parts.append('</text>')
        elif n.kind in (NodeKind.INPUT, NodeKind.OUTPUT):
            point = n.port_point(0)
            source = n.kind == NodeKind.INPUT
            parts.append(f'<text class="operand" x="{point.x*unit+(-6 if source else 6)}" y="{point.y*unit+7}" text-anchor="{"end" if source else "start"}">{escape(n.symbol)}</text>')
        else:
            is_call = n.kind in (NodeKind.FUNCTION, NodeKind.FUNCTION_BLOCK)
            # Keep the top border between the instance and the type name.
            top = unit - 5 if is_call else unit
            parts.append(f'<rect class="node" x="{x}" y="{y+top}" width="{width}" height="{max(unit,height-top)}" rx="3"/>')
            if n.type_name:
                parts.append(f'<text class="operand" x="{x+width/2}" y="{y+unit*.65}" text-anchor="middle">{escape(n.symbol)}</text>')
            label = n.type_name or n.symbol or ('RETURN' if n.kind==NodeKind.RETURN else '')
            title_style = ' class="block-title"' if is_call else ''
            parts.append(f'<text{title_style} x="{x+width/2}" y="{y+unit*1.5}" text-anchor="middle">{escape(label)}</text>')
            inset = 6 + unit // 2 if is_call else 6
            style = ' class="formal"' if is_call else ''
            for index, (formal, port) in enumerate(zip(_ports(n, sources), n.ports)):
                name = formal.get('formal_name') or formal['name']
                px, py = n.port_point(index).x*unit, n.port_point(index).y*unit
                left = port.local_x == 0
                parts.append(f'<text{style} x="{px+(inset if left else -inset)}" y="{py+(8 if is_call else -5)}" '
                             f'text-anchor="{"start" if left else "end"}">{escape(name)}</text>')
        for i in range(len(n.ports)):
            p = n.port_point(i)
            negated = bool(n.ports[i].port_kind_code & 8) and n.kind in (
                NodeKind.FUNCTION, NodeKind.FUNCTION_BLOCK, NodeKind.INPUT, NodeKind.OUTPUT)
            parts.append(f'<circle class="port" data-negated="{str(negated).lower()}" cx="{p.x*unit}" cy="{p.y*unit}" r="{5 if negated else 3}"/>')
        parts.append('</g>')
    parts.extend(['</g>', '</svg>'])
    return "".join(parts)
