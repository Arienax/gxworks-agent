# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Prepare a new ProgPou and its labels together, before native creation."""

import re
from collections import defaultdict

from gxw.declarations import _type_parts
from plc.identifiers import GX3_IDENTIFIER, GX3_NAME
from plc.st_frontend import STParseError, indexed_target, parse_source
from plc.st_source_edits import apply_edits, fresh_name, nodes

from .labels import ST_LOCAL_NAME_CONFLICTS
from .native_support import DECLARATION_CPUS


def _used_names(text, declarations):
    used = {token.upper() for token in GX3_IDENTIFIER.findall(text)}
    for group in (declarations.get('global_labels', ()), declarations.get('structs', ()),
                  declarations.get('new_pous', ()),
                  *(group['declarations'] for group in declarations.get('local_labels', ()))):
        used.update(row['name'].upper() for row in group)
    return used


def _atom_edit(text, node, replacement):
    # Parenthesized atoms include the parentheses in their source range.
    fragment = text[node.span.start:node.span.end]
    match = re.fullmatch(rf'[\s(]*({GX3_NAME})[\s)]*', fragment)
    if match and match[1].upper() == node[1]:
        return node.span.start + match.start(1), node.span.start + match.end(1), replacement
    return None


def split_local_declarations(text, cpu, declarations, changes):
    """Accept ordinary local VAR blocks. Never combine two declaration owners."""
    if (cpu not in DECLARATION_CPUS or declarations.get('local_labels') or not text
            or len(text) > 512000 or not re.search(r'\bVAR\b', text, re.I)):
        return text, declarations
    try:
        parsed = parse_source(text)
    except (STParseError, RecursionError):
        return text, declarations  # the normal inspector owns syntax diagnostics
    if not parsed.body_only:
        return text, declarations
    unit = parsed.units[0]
    if (not unit.body or not unit.declarations
            or any(d.class_name != 'VAR' or d.address for d in unit.declarations)):
        return text, declarations
    used = _used_names(text, declarations)
    rows, renames, edits = [], {}, []
    for decl in unit.declarations:
        token = decl.name.upper()
        if token in ST_LOCAL_NAME_CONFLICTS and token not in renames:
            renames[token] = fresh_name(ST_LOCAL_NAME_CONFLICTS[token], used)
        row = dict(name=renames.get(token, decl.name), data_type=decl.data_type)
        if decl.initial_text:
            row['initial'] = decl.initial_text
        rows.append(row)
    for node in nodes(unit.body):
        if node.kind == 'atom' and node[1].split('.')[0] in renames:
            edit = _atom_edit(text, node, renames.get(node[1]))
            if not edit:
                return text, declarations
            edits.append(edit)
    for span in unit.declaration_ranges:
        # Keep the original line numbers and explanatory comments for diagnostics.
        block = text[span.start:span.end]
        comments = re.sub(r'\(\*.*?\*\)|/\*.*?\*/|//[^\r\n]*|([^\r\n])',
                          lambda m: '' if m[1] else m[0], block, flags=re.S)
        edits.append((span.start, span.end, comments))
    changes.append(dict(code='GX3_LOCAL_LABELS', message=f'将 {len(rows)} 个局部声明移入 ProgPou 标签表。',
                        renamed=renames))
    return apply_edits(text, edits), dict(declarations, local_labels=[dict(pou='ProgPou', declarations=rows)])


def _write_only_coil(key, body, assignments, refs):
    if not re.fullmatch(r'Y(?:0|[1-9A-F][0-9A-F]*)', key) or len(refs[key]) != len(assignments):
        return False
    if any(other != key and re.fullmatch('Y0*' + key[1:], other) for other in refs):
        return False
    if not all(s[2].kind == 'atom' and s[2][1] in ('TRUE', 'FALSE') for _, s in assignments):
        return False
    # Prove there is a write on every path. A conditional latch must not
    # acquire an unconditional read/write of the previous physical output.
    top, first = assignments[0]
    branch = body[top]
    return (first is branch or
            (branch.kind == 'if' and len(branch[1]) == 1 and branch[1][0][1] and branch[2]
             and first is branch[1][0][1][0] and assignments[1][1] is branch[2][0]))


def _scalar_writes(text, body, locals_, used, edits, extra, changes, *, allow_coils):
    """Accumulate local Boolean state in scan order, then publish at the last statement."""
    writes, refs = defaultdict(list), defaultdict(list)
    unsafe = set()
    for index, statement in enumerate(body):
        for node in nodes(statement):
            if node.kind == 'atom':
                refs[node[1]].append((index, node))
            elif node.kind == 'assign' and node[1].kind == 'atom':
                writes[node[1][1]].append((index, node))
            elif node.kind == 'call':
                # Calls may bind writable actuals, including positional VAR_IN_OUT.
                unsafe.update(n[1] for n in nodes(node[2]) if n.kind == 'atom')
                if node[1] not in ('INT_TO_DINT', 'DINT_TO_INT', 'BOOL_TO_INT'):
                    allow_coils = False
    if any(re.match(r'(?:%Q|K\d+Y|Y[0-9A-F]+[.Z])', key) for key in refs):
        allow_coils = False
    before, after, staged = defaultdict(list), defaultdict(list), []
    for key, assignments in writes.items():
        if key in unsafe or len(assignments) < 2:
            continue
        label = locals_.get(key)
        direct = not label and allow_coils and _write_only_coil(key, body, assignments, refs)
        if not direct and (not label or label['data_type'].upper() != 'BOOL'):
            continue
        original = key if direct else label['name']
        first, last = assignments[0][0], assignments[-1][0]
        targets = {id(s[1]) for _, s in assignments}
        pending = fresh_name('i' + re.sub(r'^b(?=[A-Z])', '', original[:40]) + 'Next', used)
        current = []
        for index, ref in refs[key]:
            if first <= index <= last:
                current.append(_atom_edit(text, ref, pending if id(ref) in targets else f'({pending} <> 0)'))
        if None in current:
            continue
        for _, assignment in assignments:
            value = assignment[2]
            if value.kind == 'atom' and value[1] in ('TRUE', 'FALSE'):
                current.append(_atom_edit(text, value, '1' if value[1] == 'TRUE' else '0'))
            else:
                current.extend([(value.span.start, value.span.start, 'BOOL_TO_INT('),
                                (value.span.end, value.span.end, ')')])
        if None in current:
            continue
        if not direct and (body[first] is not assignments[0][1] or any(
                i == first and id(n) not in targets for i, n in refs[key])):
            before[first].append(f'{pending} := BOOL_TO_INT({original});')
        after[last].append(f'{original} := ({pending} <> 0);')
        staged.append(original)
        edits.extend(current)
        extra.append(dict(name=pending, data_type='INT', comment=f'{original} 本扫描暂存值'))
    if staged:
        for index, statement in enumerate(body):
            lines = after[index - 1] + before[index]
            if lines:
                edits.append((statement.span.start, statement.span.start, '\n'.join(lines) + '\n'))
        if after[len(body) - 1]:
            edits.append((len(text), len(text), '\n' + '\n'.join(after[len(body) - 1])))
        changes.append(dict(code='GX3_SINGLE_BIT_WRITE', count=len(staged), targets=staged[:8],
                            message='用 INT 暂存本扫描的分支结果，按原顺序读写，每个目标位集中赋值一次。'))


def _full_loop(loop):
    if (loop.kind != 'for' or not loop[5] or not all(n.kind == 'atom' for n in loop[1:5])
            or not all(re.fullmatch(r'\d{1,5}', n[1]) for n in loop[2:4]) or loop[4][1] != '1'):
        return None
    control = loop[1][1]
    for n in nodes(loop[5]):
        if n.kind == 'exit' or (n.kind in ('assign', 'for') and n[1][:2] == ('atom', control)):
            return None
    return control, (int(loop[2][1]), int(loop[3][1]))


def _table_writes(text, body, locals_, structs, used, edits, extra, changes):
    """Keep per-element state between two existing complete traversals, without adding loops."""
    fields = {(s['name'].upper(), f['name'].upper()) for s in structs for f in s['fields']
              if f['data_type'].upper() == 'BOOL'}
    loops = [_full_loop(s) for s in body]
    if not any(loops):
        return
    writes = defaultdict(list)
    for i, statement in enumerate(body):
        for n in nodes(statement):
            if n.kind == 'assign' and (key := indexed_target(n[1])):
                writes[key].append((i, n))

    for (table, flag), assignments in writes.items():
        start, first = assignments[0]
        if (len(assignments) < 2 or not loops[start] or table not in locals_
                or any(s[2][:2] not in (('atom', 'FALSE'), ('atom', 'TRUE')) for _, s in assignments)):
            continue
        control, bounds = loops[start]
        base, ranges = _type_parts(locals_[table]['data_type'])
        if ranges != [bounds] or not (base.upper() == 'BOOL' if not flag else (base.upper(), flag) in fields):
            continue
        end = next((i for i in range(assignments[-1][0] + 1, len(body)) if loops[i] == loops[start]), None)
        if end is None:
            continue
        output = text[first[1].span.start:first[1].span.end]
        name = output.rsplit('.', 1)[-1] if flag else locals_[table]['name']
        pending = fresh_name('ai' + re.sub(r'^(?:a?b|a)(?=[A-Z])', '', name[:32]) + 'Next', used)
        targets = {id(s[1]) for _, s in assignments}
        replacements = _element_edits(text, body, start, end, table, flag, control, targets, pending)
        if not replacements:
            continue
        for _, s in assignments:
            replacements.append(_atom_edit(text, s[2], '1' if s[2][1] == 'TRUE' else '0'))
        if None in replacements:
            continue
        idx = body[start][1].span
        stage = f'{pending}[{text[idx.start:idx.end]}]'

        def insert(index, line):
            pos = body[index][5][0].span.start
            indent = re.match(r'[ \t]*', text[text.rfind('\n', 0, pos) + 1:]).group()
            replacements.append((pos, pos, f'{line}\n{indent}'))

        if first is not body[start][5][0]:
            insert(start, f'{stage} := BOOL_TO_INT({output});')
        insert(end, f'{output} := ({stage} <> 0);')
        edits.extend(replacements)
        extra.append(dict(name=pending, data_type=f'ARRAY[{bounds[0]}..{bounds[1]}] OF INT'))
        changes.append(dict(code='GX3_SINGLE_TABLE_WRITE', message=f'{output} 用 {pending} 暂存，在下一次完整遍历中集中写入。'))


def _element_edits(text, body, start, end, table, flag, control, targets, pending):
    """Reject escapes, whole-record access and cross-index reads during either traversal."""
    replacements = []
    for i in range(start, end + 1):
        block = list(nodes(body[i]))
        covered = set()
        for node in block:
            key = indexed_target(node)
            if not key or key[0] != table or bool(key[1]) != bool(flag):
                continue
            array = node[1] if flag else node
            covered.add(id(array[1]))
            if key[1] != flag:
                continue
            idx = array[2][0]
            if idx.kind != 'atom' or (i in (start, end) and idx[1] != control):
                return None
            if i == end:
                continue
            raw = text[node.span.start:node.span.end]
            suffix = '.' + flag if flag else ''
            if raw.upper() != f'{table}[{idx[1]}]{suffix}':
                return None
            value = f'{pending}[{text[idx.span.start:idx.span.end]}]'
            if id(node) not in targets:
                value = f'({value} <> 0)'
            replacements.append((node.span.start, node.span.end, value))
        if any(n.kind == 'call' or (n[:2] == ('atom', table) and id(n) not in covered) for n in block):
            return None
    return replacements


def lower_local_writes(text, cpu, declarations, changes):
    """Applied to a checked, new ST body. Keep existing projects and I/O contracts intact."""
    groups = declarations.get('local_labels', ())
    if cpu not in DECLARATION_CPUS or len(groups) != 1 or not text:
        return text, declarations
    group, = groups
    locals_ = {row['name'].upper(): row for row in group['declarations']
               if row.get('class', 'VAR') == 'VAR' and not row.get('device')}
    body = parse_source(text).units[0].body
    if not body or any(n.kind == 'return' for n in nodes(body)):
        return text, declarations
    used, edits, extra = _used_names(text, declarations), [], []
    _scalar_writes(text, body, locals_, used, edits, extra, changes,
                   allow_coils=not declarations.get('global_labels') and not declarations.get('new_pous'))
    _table_writes(text, body, locals_, declarations.get('structs', ()), used, edits, extra, changes)
    if not edits:
        return text, declarations
    updated = dict(group, declarations=[*group['declarations'], *extra])
    return apply_edits(text, edits), dict(declarations, local_labels=[updated])
