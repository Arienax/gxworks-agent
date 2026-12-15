# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Source-range lowering for complete GX Works2 ST generation, before approval."""

from __future__ import annotations

import re

from .st_frontend import Node, parse_source
from .st_semantics import bind_arguments, fx_negated_int_quotient


def nodes(value):
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from nodes(item)
    if isinstance(value, Node):
        yield value


def _apply(text, edits):
    chunks = []
    previous = 0
    for start, end, replacement in sorted(edits):
        if start < previous:
            raise ValueError('Overlapping GX2 ST edits. Separate the affected calls into statements.')
        chunks.extend((text[previous:start], replacement))
        previous = end
    return ''.join([*chunks, text[previous:]])


def _note(node, code, message):
    return {'code': code, 'line': node.span.line, 'column': node.span.column, 'message': message}


def _calls(text, parsed, supplied, changes, plc_model):
    definitions = {u.name.upper(): u for u in parsed.units if u.kind != 'program'}
    edits = []
    for unit in parsed.units:
        instances = {d.name.upper(): d.data_type.upper() for d in parsed.declarations}
        for row in supplied:
            if unit.kind == 'program' or row.get('class_name', '').startswith('VAR_GLOBAL'):
                instances[row['name'].upper()] = row['data_type'].upper()
        instances.update({d.name.upper(): d.data_type.upper() for d in unit.declarations})
        statements = {id(n[1]): n for n in nodes(unit.body) if n.kind == 'invoke'}
        # Postorder lets an outer actual reuse the lowered nested expressions.
        for node in nodes(unit.body):
            if fx_negated_int_quotient(node, plc_model, instances.get):
                # Retain the original operator, comments, and both operand ranges.
                end = node[2].span.end
                edits.extend([(node[-1], node[-1], '(0 '), (end, end, ')')])
                changes.append(
                    _note(
                        node,
                        'ST_NEGATED_INT_QUOTIENT',
                        'FX3U 对 INT 商取负改为显式零减，避免目标保留上次结果。',
                    )
                )
                continue
            if node.kind == 'unary' and node[1] == 'NOT':
                operand = node[2].span
                if text[operand.start] != '(' and not text[node[-1] + 3 : operand.start].strip():
                    edits.extend([(node[-1] + 3, operand.start, '('), (operand.end, operand.end, ')')])
                    changes.append(_note(node, 'ST_NOT_GROUP', '按原操作数范围写成 NOT(expr)。'))
                continue
            if node.kind != 'call' or not any(a.kind == 'named' for a in node[2]):
                continue
            name, args = node[1:3]
            definition = definitions.get(instances.get(name, name))
            if not definition:
                continue
            try:
                bound = bind_arguments(definition, args)
            except ValueError as exc:
                raise ValueError(
                    f'{unit.name} {node.span.line}:{node.span.column} ST_CALL_ARGUMENT '
                    f'{name}: {exc}。请核对 {definition.name} 的形参名称、方向和顺序。'
                ) from exc
            outputs = [a for a in args if a.kind == 'named' and a[2] == '=>']
            if definition.kind == 'function_block' and not outputs:
                continue
            start, end = args[0].span.start, args[-1].span.end
            nested = [(a, b, s) for a, b, s in edits if start <= a and b <= end]

            def render(expr, nested=nested):
                lo, hi = expr.span.start, expr.span.end
                return _apply(
                    text[lo:hi], [(a - lo, b - lo, s) for a, b, s in nested if lo <= a and b <= hi]
                )

            if definition.kind == 'function':
                if any(d.class_name == 'VAR_OUTPUT' for d, _, _ in bound.values()):
                    raise ValueError(f'ST_CALL_ARGUMENT {name}：请使用函数返回值，或改用带输出的 FB。')
                inputs = [
                    bound[d.name.upper()][1] for d in definition.declarations if d.name.upper() in bound
                ]
                if inputs != [value for _, value, _ in bound.values()] and any(
                    x.kind == 'call' for x in nodes(inputs)
                ):
                    raise ValueError(
                        f'ST_CALL_ORDER {name}：重排可能改变调用顺序，请先保存中间结果再按形参顺序传值。'
                    )
                replacement = ', '.join(map(render, inputs))
                changes.append(
                    _note(node, 'ST_FUNCTION_POSITIONAL', f'{definition.name} 按声明顺序传入位置实参。')
                )
            else:
                statement = statements.get(id(node))
                if statement is None or name not in instances:
                    raise ValueError(
                        f'ST_FB_OUTPUT_OPTION {name}：先单独调用已声明的 FB 实例，再读取输出成员。'
                    )
                instance = text[node.span.start : node.span.end].split('(', 1)[0].strip()
                indent = re.match(r'[ \t]*', text[text.rfind('\n', 0, node.span.start) + 1 :]).group()
                inputs = [a for a in args if a not in outputs]
                if inputs and args[: len(inputs)] == inputs:
                    # Keep line breaks and comments between inputs of a multiline call.
                    last = inputs[-1].span.end
                    replacement = _apply(
                        text[start:last], [(a - start, b - start, s) for a, b, s in nested if b <= last]
                    )
                else:
                    replacement = ', '.join(render(a) for a in inputs)
                assignments = []
                for arg in outputs:
                    formal, target, _ = bound[arg[1]]
                    if target.kind not in ('atom', 'index', 'member') or any(
                        n.kind == 'call' for n in nodes(target)
                    ):
                        raise ValueError(
                            f'ST_WRITE_TARGET {formal.name}：FB 输出需要可写且无副作用的目标。'
                        )
                    assignments.append(f'{render(target)} := {instance}.{formal.name};')
                tail = statement.span.end
                edits.append((tail, tail, ''.join('\n' + indent + line for line in assignments)))
                changes.append(
                    _note(
                        node, 'ST_FB_OUTPUT_READ', f'{instance} 调用后读取输出成员，避免依赖 => 编译选项。'
                    )
                )
            edits = [edit for edit in edits if edit not in nested]
            edits.append((start, end, replacement))
    return _apply(text, edits)


def _fresh(base, used):
    name = base
    index = 1
    while name.upper() in used:
        index += 1
        name = base + str(index)
    used.add(name.upper())
    return name


def _locals(text, parsed, supplied, changes):
    used = {n.upper() for n in re.findall(r'\w+', text)} | {r['name'].upper() for r in supplied}
    edits = []
    for unit in parsed.units:
        for decl in unit.declarations:
            if decl.name.upper() != 'SUM':
                continue
            if decl.class_name != 'VAR' and not (
                unit.kind == 'function' and decl.class_name == 'VAR_INPUT'
            ):
                raise ValueError(f'{unit.name} ST_RESERVED_NAME：SUM 是 GX2 保留字，请修改接口名及引用。')
            name = _fresh('iSumValue', used)
            if unit.kind == 'program':
                for row in supplied:
                    if row['name'].upper() == 'SUM' and row.get('class_name', 'VAR') == decl.class_name:
                        row['name'] = name
            edits.append((decl.span.start, decl.span.end, name))
            for n in nodes([unit.body, *(d.initial for d in unit.declarations)]):
                if n.kind == 'atom' and n[1].split('.')[0] == 'SUM':
                    match = re.search(r'\bSUM\b', text[n.span.start : n.span.end], re.IGNORECASE)
                    if match:
                        edits.append((n.span.start + match.start(), n.span.start + match.end(), name))
            changes.append(
                _note(decl, 'ST_RESERVED_NAME', f'{unit.name} 内的 GX2 保留字 SUM 已改为 {name}。')
            )
    return _apply(text, edits)


def _single_write(text, parsed, supplied, changes):
    """Combine reset + pulse outputs only for unaliased, write-only Boolean coils."""
    program = next(u for u in parsed.units if u.kind == 'program')
    rows = [*supplied, *(d.native_row() for d in parsed.declarations + program.declarations)]
    other_labels = [d.native_row() for u in parsed.units if u is not program for d in u.declarations]
    if any(
        str(r.get('device') or '').upper().startswith('%Q') or r.get('member_devices')
        for r in rows + other_labels
    ):
        return text

    def device(row):
        return re.sub(r'^Y0+(?=[0-9A-F])', 'Y', (row.get('device') or '').upper())

    coils = {
        r['name'].upper(): r
        for r in rows
        if r.get('class_name') == 'VAR_GLOBAL'
        and r['data_type'].upper() == 'BOOL'
        and re.fullmatch(r'Y[0-9A-F]+', device(r))
    }
    if not coils:
        return text
    all_nodes = list(nodes([u.body for u in parsed.units]))
    body = list(nodes(program.body))
    if any(n.kind in ('return', 'jump') for n in body):
        return text
    used = {n.upper() for n in re.findall(r'\w+', text)} | {r['name'].upper() for r in rows}
    edits, extra, publish = [], [], []
    for name, row in coils.items():
        writes = [s for s in body if s.kind == 'assign' and s[1].kind == 'atom' and s[1][1] == name]
        if len(writes) < 2:
            continue
        targets = {id(s[1]) for s in writes}
        if (
            not any(writes[0] is s for s in program.body)
            or not all(
                s[2].kind == 'atom' and s[2][1].upper() == ('FALSE' if i == 0 else 'TRUE')
                for i, s in enumerate(writes)
            )
            or sum(device(d) == device(row) for d in rows + other_labels) != 1
            or any(d is not row and (d.get('iec_address') or '').upper().startswith('%Q') for d in rows)
            or any(
                n.kind == 'atom'
                and id(n) not in targets
                and (n[1] == name or re.sub(r'^Y0+(?=[0-9A-F])', 'Y', n[1]) == device(row))
                for n in all_nodes
            )
        ):
            continue
        pending = _fresh(row['name'][:20] + 'Next', used)
        for s in writes:
            edits.append((s[1].span.start, s[1].span.end, pending))
        extra.append(f'    {pending} : BOOL;')
        publish.append(f'{row["name"]} := {pending};')
        changes.append(
            _note(
                writes[0],
                'ST_SINGLE_OUTPUT_WRITE',
                f'{row["name"]} ({row["device"]}) 用 {pending} 暂存，程序末尾写一次，避免 C9300。',
            )
        )
    if extra:
        # A compound statement's span ends before its semicolon. Preserve the
        # entire final statement, including its terminator and trailing comments.
        end = program.body_end
        edits.extend(
            [
                (program.header_end, program.header_end, '\nVAR\n' + '\n'.join(extra) + '\nEND_VAR'),
                (end, end, '\n' + '\n'.join(publish) + '\n'),
            ]
        )
    return _apply(text, edits)


def lower_generated(text, parsed, supplied, changes, *, plc_model):
    from functools import partial

    for lower in (partial(_calls, plc_model=plc_model), _locals, _single_write):
        updated = lower(text, parsed, supplied, changes)
        if updated != text:
            text = updated
            parsed = parse_source(text, gx3=False)
    return text, parsed
