# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Human-readable GXW objects in source order, independent of editor state."""
from .models import GXWFormatError
from .offline_project import read_ordered_program
from .protection import GXWProtectionError


def ordered_records(project, source):
    records = read_ordered_program(project, source)['source_records']
    return [{k: v for k, v in row.items()
             if k not in {'record_index', 'source_offset', 'step', 'operand_details'}}
            for row in records]


def _graph(review, project, source, folder):
    from .connectivity import build_connectivity_graph
    from .object_model import read_project_context

    context = read_project_context(project.raw, source)
    model = context.object_model()
    ids = {node['source_offset']: i for i, node in enumerate(model['nodes'])}
    nodes, positions = [], []
    for index, node in enumerate(model['nodes']):
        ports = [{k: v for k, v in port.items() if k not in ('x', 'y')} for port in node['ports']]
        nodes.append(dict(id=index, block=node.get('block', 0), template=node['template'],
                          symbol=node['symbol'], ports=ports))
        positions.append(dict(id=index, **{key: node[key] for key in ('x', 'y', 'width', 'height')},
                              ports=[[p.get('x'), p.get('y')] for p in node['ports']]))
    nets = []
    for net in build_connectivity_graph(context.program).nets:
        if net.ports:
            nets.append(sorted((ids[port.node_offset], port.port_index) for port in net.ports))
    wires = [{key: val for key, val in wire.items() if key != 'source_offset'} for wire in model['wires']]
    layout = dict(canvas_height=model['canvas_height'], nodes=positions, wires=wires,
                  block_heights=[block['canvas_height'] for block in model.get('blocks', [])])
    review.add(source, 'fbd', folder + '/logic.json', dict(nodes=nodes, nets=sorted(nets)))
    review.add(source, 'layout', folder + '/layout.json', layout)
    for code in sorted({item['code'] for item in model['issues']}):
        review.note(source, 'partial', code)
    if model['unknown_record_count']:
        review.note(source, 'partial', 'unknown_graph_records')


def _tables(review, project, handled):
    from .declarations import parse_declarations, parse_structure_declarations
    from .device_comments import parse_device_comments

    labels, comments = [], []
    functions = {p['source'] for p in review.programs if p['kind'] == 'function'}
    for table in project.declaration_tables():
        source = table['source_name']
        handled.add(source)
        if not table.get('readable', True):
            review.note(source, 'unreadable', 'declaration_table_not_decoded')
            continue
        if table.get('program') in functions:
            document = parse_declarations(project.streams[source], logical_name=source)
            table['return_type'] = document.owner_return_type
        reason = 'unknown_declaration_class' if any(r['class_name'] == 'uncovered' for r in table['rows']) else None
        labels.append((source, source, table, reason))
    for source, payload in project.streams.items():
        try:
            if source.lower().endswith('.qcd'):
                handled.add(source)
                document = parse_device_comments(payload, logical_name=source, plc_model=project.context['cpu'])
                rows = [dict(device=row.address, text=row.text, device_code=row.device_code,
                             index=row.index, bit=row.bit_index) for row in document.rows]
                rows.sort(key=lambda row: (row['device_code'], row['index'], row['bit'] or 0, row['text']))
                reason = 'opaque_comment_records' if any(not r.editable for r in document.rows) else None
                comments.append((source, source, rows, reason))
            elif source.lower().endswith('.str'):
                handled.add(source)
                document = parse_structure_declarations(payload, logical_name=source)
                fields = [dict(name=m.name, data_type=m.data_type, initial=m.initial_value, comment=m.comment)
                          for m in document.members]
                labels.append((source, source, dict(scope='structure', members=fields), None))
        except GXWProtectionError:
            raise
        except GXWFormatError:
            review.note(source, 'unreadable', 'table_not_decoded')
    review.table('labels', labels)
    review.table('comments', comments)


def project_objects(review, project, sources):
    from .text_pou import parse_st_pou

    handled = set()
    for item in sources:
        source, language = item['source_name'], item['language']
        handled.add(source)
        folder = review.program_dir(source)
        if not item['readable']:
            review.note(source, 'unreadable', 'source_not_decoded')
            continue
        try:
            if language == 'st':
                review.add(source, 'st', folder + '/body.st', parse_st_pou(project.streams[source]).text)
            elif language == 'ladder':
                rows = ordered_records(project, source)
                for row in rows:
                    if row.get('kind') != 'opaque':
                        row.pop('raw_hex', None)
                review.add(source, 'ladder', folder + '/ladder.json', rows,
                           partial='opaque_instructions' if item.get('parse_status') == 'partial' else None)
            elif language == 'fbd':
                _graph(review, project, source, folder)
            else:
                review.note(source, 'excluded', 'source_language_outside_review')
        except GXWProtectionError:
            raise
        except GXWFormatError:
            review.note(source, 'unreadable', 'source_projection_unavailable')
    _tables(review, project, handled)
    for source in project.mapping.keys() - handled:
        if source not in project.streams and source not in project.outer:
            review.note(source, 'unreadable', 'missing_project_stream')
        else:
            review.note(source, 'excluded', 'native_project_stream')
