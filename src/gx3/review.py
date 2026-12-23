# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Review GX3 members without serializing SQLite storage or native compile results."""
from collections import defaultdict
import json

from .labels import label_group_names


def _fields(row, *keys):
    return {key: row[key] for key in keys if key in row}


def _sorted(rows):
    return sorted(rows, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))


def _labels(review, labels):
    groups = labels.get('groups', {})
    owners = label_group_names(groups)
    tables = []
    for key, group in groups.items():
        rows = []
        unknown = group['scope'] == 'unknown'
        for row in group['rows']:
            data = _fields(row, 'RowID', 'class', 'name', 'type', 'initial', 'device', 'comment', 'dimensions')
            data['related_labels'] = sorted(row['related_labels'])
            if row['RowID'] > 0 and row['name'] and (not row['type'] or row['type'].startswith('unknown_type:')):
                unknown = True
            rows.append(data)
        table = dict(group=key, scope=group['scope'], owner=owners.get(key), rows=rows)
        tables.append((f'LabelData.db::{key}', f"{group['scope']}-{owners.get(key) or key}", table,
                       'unknown_label_scope_or_type' if unknown else None))
    review.table('labels', tables)
    if labels.get('allocations'):
        fields = ('LabelID', 'RowID', 'RelatedLabelID', 'RelatedRowID', 'MELSECDevice')
        allocations = _sorted(_fields(item, *fields) for item in labels['allocations'])
        review.add('LabelData.db', 'allocations', 'labels/device-assignments.json', allocations)
    if labels.get('instances') or labels.get('structure_layers'):
        review.note('LabelData.db', 'partial', 'instance_or_structure_layer_metadata_not_exported')


def _comments(review, project):
    groups = defaultdict(list)
    for row in project['comments']:
        fields = ('device', 'text', 'CmtNo', 'DevCode', 'DevNoHigh', 'DevNoLow', 'BitNo', 'ExtCode', 'ExtNo', 'IsLocal')
        groups[row['member']].append(_fields(row, *fields))
    tables = []
    for member in project['container'].with_suffix('_DC.db'):
        state = project['section_states'].get(member)
        if state and state.status == 'unreadable':
            continue
        rows = groups[member]
        reason = 'unresolved_device' if any(not r['device'] or r['device'].startswith('unknown_devcode:')
                                            for r in rows) else None
        tables.append((member, member.removesuffix('_DC.db'), _sorted(rows), reason))
    review.table('comments', tables)


def _rung(block):
    row = _fields(block, 'id', 'kind', 'blocktype', 'rowsize', 'comment', 'statement_storage',
                  'dimensions', 'verticals', 'pointer_labels')
    row['cells'] = []
    for cell in block['cells']:
        item = {k: v for k, v in cell.items() if k not in {'raw', 'operands'} and not k.endswith('_span')}
        item['operands'] = [{k: v for k, v in operand.items() if k != 'raw' and not k.endswith('_span')}
                            for operand in cell['operands']]
        row['cells'].append(item)
    if block['analysis_state'].status != 'checked':
        row['coverage'] = block['analysis_state'].status
        if isinstance(block.get('data'), str):
            row['source'] = block['data']
    return row


def _sheet(review, source, folder, key, sheet):
    nodes, positions = [], []
    for node in sheet['nodes']:
        identity = _fields(node, 'canvas_index', 'local_id')
        logic = _fields(node, 'kind', 'execution_order', 'type_name', 'instance_name', 'symbol', 'negated',
                        'edge', 'storage')
        if 'content' in node:
            logic['content'] = node['content']['text']
        if 'parameters' in node:
            logic['parameters'] = [_fields(p, 'id', 'name', 'execution_order') for p in node['parameters']]
        logic['ports'] = [_fields(p, 'direction', 'formal_parameter', 'declaration_group') for p in node['ports']]
        nodes.append({**identity, **logic})
        positions.append(dict(identity, **_fields(node, 'position', 'width', 'height'),
                              ports=[_fields(p, 'relative_position', 'anchor') for p in node['ports']]))
    links = [_fields(w, 'canvas_index', 'source', 'target', 'source_port', 'target_port',
                     'source_port_index', 'target_port_index', 'resolved') for w in sheet['wires']]
    wires = [dict(link, positions=wire['positions']) for link, wire in zip(links, sheet['wires'])]
    logic = dict(canvases=sheet['canvases'], nodes=nodes, connections=_sorted(links))
    partial = sheet['unknown_records'] or sheet['duplicate_ids'] or sheet['unresolved_edges']
    review.add(source, 'fbd', folder + '/logic.json', logic, part=key,
               partial='unresolved_canvas_records' if partial else None)
    review.add(source, 'layout', folder + '/layout.json', dict(nodes=positions, wires=_sorted(wires)), part=key)


def project_objects(review, project):
    handled = {'LabelData.db', *project['container'].with_suffix('_DC.db')}
    for item in project['sources']:
        source, language = item['member'], item['language']
        folder = review.program_dir(source)
        handled.add(source)
        if item['analysis_state'].status in ('unreadable', 'unsupported'):
            review.note(source, item['analysis_state'].status, 'source_not_decoded')
            continue
        if language in ('LD', 'ST'):
            inline = language == 'LD'
            if inline:
                review.add(source, 'ladder', folder + '/ladder.json', [_rung(b) for b in item['blocks']])
            blocks = list(item.get('inline_st', {}).values()) if inline else item['blocks']
            if not inline and len(blocks) > 1:
                review.add(source, 'order', folder + '/order.json', [b['id'] for b in blocks])
            for key, name, block in review.blocks(source, blocks):
                path = f'inline/{name}.st' if inline else 'body.st' if len(blocks) == 1 else f'blocks/{name}.st'
                review.add(source, 'inline_st' if inline else 'st', folder + '/' + path, block['source'], part=key,
                           partial='inline_block_without_rung' if inline and not block['rung_ids'] else None)
            if not blocks and not inline:
                review.note(source, 'empty', 'no_st_blocks')
        elif language == 'FBD':
            for key, name, sheet in review.blocks(source, item['worksheets']):
                _sheet(review, source, folder + '/' + name, key, sheet)
        else:
            review.note(source, 'excluded', 'source_language_outside_review')
    _labels(review, project['labels'])
    _comments(review, project)
    for member, state in project['section_states'].items():
        if state.status != 'checked':
            for reason in state.reasons or ('section_not_fully_decoded',):
                review.note(member, state.status, reason)
    for member in project['container'].members.keys() - handled:
        review.note(member, 'excluded', 'native_project_member')
