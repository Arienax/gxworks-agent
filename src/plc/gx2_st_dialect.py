# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-range lowering for complete GX Works2 ST generation, before approval."""

from __future__ import annotations

import re

from .identifiers import GX2_IDENTIFIER
from .st_frontend import parse_source
from .st_semantics import bind_arguments, fx_negated_int_quotient
from .st_source_edits import apply_edits as _apply, fresh_name as _fresh, nodes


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


def _locals(text, parsed, supplied, changes):
    used = {n.upper() for n in GX2_IDENTIFIER.findall(text)} | {r['name'].upper() for r in supplied}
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
    used = {n.upper() for n in GX2_IDENTIFIER.findall(text)} | {r['name'].upper() for r in rows}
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


def _program_outputs(text, parsed, supplied, changes):
    """Fold complementary branches and discard unobservable literal output resets."""
    program = next(u for u in parsed.units if u.kind == 'program')
    rows = [*supplied, *(d.native_row() for d in parsed.declarations + program.declarations)]
    body = list(nodes(program.body))
    edits = []

    def coil(s):
        if s.kind == 'assign' and s[1].kind == 'atom' and re.fullmatch(r'Y[0-9A-F]+', s[1][1]):
            return s[1][1]

    def literal(s):
        return s[2][1] if s[2].kind == 'atom' and s[2][1] in ('TRUE', 'FALSE') else None

    # This rewrite preserves the write at the branch, even for an output read later.
    for branch in body:
        if branch.kind != 'if' or len(branch[1]) != 1 or len(branch[2]) != 1:
            continue
        condition, yes = branch[1][0]
        no = branch[2][0]
        if len(yes) != 1 or not coil(no) or coil(yes[0]) != coil(no):
            continue
        if {literal(yes[0]), literal(no)} != {'TRUE', 'FALSE'}:
            continue
        start, end = branch.span.start, branch.span.end
        if '(*' in text[start:end] or end >= len(text) or text[end] != ';':
            continue
        value = text[condition.span.start:condition.span.end]
        negate = 'NOT' if literal(no) == 'TRUE' else ''
        edits.append((start, end, f'{coil(no)} := {negate}({value})'))
        changes.append(_note(branch, 'ST_SINGLE_OUTPUT_WRITE', f'{coil(no)} 的互补分支合并为一次输出。'))

    # Skip anything that could observe an intermediate coil value through an alias.
    if (len(parsed.units) == 1 and not any(n.kind in ('call', 'return', 'jump') for n in body)
            and not any(r.get('member_devices') or re.match(r'^(?:%Q|(?:K\d+)?Y)', r.get('device') or '', re.I)
                        for r in rows)
            and not any(n.kind == 'atom' and re.match(r'^(?:%Q|K\d+Y|Y[0-9A-F]+[.Z])', n[1]) for n in body)):
        for last in program.body:
            name = coil(last)
            if not name:
                continue
            aliases = re.compile('Y0*' + (name[1:].lstrip('0') or '0'))
            uses = [n for n in body if n.kind == 'atom' and aliases.fullmatch(n[1])]
            if len(uses) != 2 or uses[-1] is not last[1]:
                continue
            # Do not leave empty branches behind.
            for branch in body:
                if branch.kind != 'if':
                    continue
                for arm in [*(a for _, a in branch[1]), branch[2]]:
                    for s in arm:
                        if len(arm) > 1 and coil(s) == name and s[1] is uses[0] and literal(s):
                            if '(*' in text[s.span.start:s.span.end]:
                                continue
                            edits.append((s.span.start, s.span.end, ''))
                            changes.append(_note(s, 'ST_SINGLE_OUTPUT_WRITE',
                                                 f'{name} 在读取前必定再次赋值，去掉较早的常量写入。'))
    return _apply(text, edits)


def _int_comparisons(text, parsed, supplied, changes):
    """Use GX2's native signed comparison explicitly, at the original evaluation point."""
    program = next(u for u in parsed.units if u.kind == 'program')
    used = {s.upper() for s in GX2_IDENTIFIER.findall(text)} | {r['name'].upper() for r in supplied}
    temps, edits = {}, []
    for branch in nodes(program.body):
        if branch.kind != 'if':
            continue
        cond = branch[1][0][0]
        if cond.kind != 'binary' or cond[1] not in ('<', '<=', '>', '>=', '=', '<>'):
            continue
        for word, limit in (cond[2:4], cond[2:4][::-1]):
            if (word.kind != 'atom' or not re.fullmatch(r'D\d+', word[1])
                    or limit.kind != 'atom' or not re.fullmatch(r'\d{1,5}', limit[1])
                    or int(limit[1]) > 32767 or text[word.span.start:word.span.end].upper() != word[1]):
                continue
            if word[1] not in temps:
                temps[word[1]] = _fresh('iCompare' + word[1], used)
            temp = temps[word[1]]
            start = branch.span.start
            indent = re.match(r'[ \t]*', text[text.rfind('\n', 0, start) + 1:]).group()
            edits.extend([(start, start, f'{temp} := {word[1]};\n{indent}'),
                          (word.span.start, word.span.end, temp)])
            changes.append(_note(word, 'ST_GX2_INT_COMPARISON',
                                 f'{word[1]} 在判断前读入 {temp}，显式保留 GX2 默认的 INT 比较。'))
    if temps:
        block = '\n'.join(f'    {name} : INT;' for name in temps.values())
        edits.append((program.header_end, program.header_end, f'\nVAR\n{block}\nEND_VAR'))
    return _apply(text, edits)


def lower_generated(text, parsed, supplied, changes, *, plc_model):
    from functools import partial

    if parsed.line_comments:
        edits = []
        for span in parsed.line_comments:
            content = text[span.start + 2 : span.end].rstrip('\r\n')
            # Never let embedded delimiters open or end a native comment.
            safe = re.sub(r'\((?=\*)|\*(?=\))', r'\g<0> ', content)
            edits.append((span.start, span.start + 2 + len(content), f'(*{safe} *)'))
        first = parsed.line_comments[0]
        changes.append(dict(code='ST_GX2_LINE_COMMENT', line=first.line, column=first.column,
                            message=f'GX Works2 ASC 将 {len(edits)} 处 // 行注释改为 (* … *)。'))
        text = _apply(text, edits)
        parsed = parse_source(text, gx3=False)
    for lower in (partial(_calls, plc_model=plc_model), _locals, _int_comparisons, _program_outputs, _single_write):
        updated = lower(text, parsed, supplied, changes)
        if updated != text:
            text = updated
            parsed = parse_source(text, gx3=False)
    return text, parsed
