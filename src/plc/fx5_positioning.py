# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).



"""MELSEC iQ-F positioning operand selection (native LD only).

JY997D55801-AC gives the ladder order and alternative data tables.
JY997D55401-AH ch.32 gives device assignments for a running operation.
A literal Y terminal drives an output. A word in the very same slot
selects an axis, and its contents are never a pulse destination.
"""
from __future__ import annotations

from dataclasses import replace
import re


MODELS = ('FX5S', 'FX5UJ', 'FX5U', 'FX5UC')
# AC PDF page for FX3 compatible terminals (0 if absent), FX5 axes
# or the sole supported form, then AH PDF page for the assignment.
PAGES = {
    'PLSY': (799, 803, 416), 'DPLSY': (807, 811, 417),
    'DSZR': (1019, 1021, 427), 'DDSZR': (0, 1023, 427),
    'DVIT': (1025, 1027, 455), 'DDVIT': (1029, 1031, 455),
    'TBL': (1033, 1034, 469), 'DRVTBL': (0, 1035, 480),
    'DRVMUL': (0, 1037, 489), 'DABS': (0, 1039, 494),
    'PLSV': (1041, 1043, 465), 'DPLSV': (1045, 1047, 465),
    'DRVI': (1049, 1051, 437), 'DDRVI': (1053, 1055, 437),
    'DRVA': (1057, 1059, 447), 'DDRVA': (1061, 1063, 447),
}
_DOUBLE = {'DPLSY', 'DDSZR', 'DDVIT', 'DPLSV', 'DDRVI', 'DDRVA'}
_PULSE = {'PLSY', 'DPLSY'}
_SPEED = {'PLSV', 'DPLSV'}
_TABLE = {'TBL', 'DRVTBL', 'DRVMUL'}
_APP = dict(manual_id='jy997d55401ah', manual='JY997D55401', revision='AH',
            url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plcf/jy997d55401/jy997d55401ah.pdf')


def _constant(token):
    if re.fullmatch(r'K[+-]?[0-9]{1,10}', token):
        return int(token[1:])
    if re.fullmatch(r'H[0-9A-F]{1,8}', token):
        return int(token[1:], 16)
    return None


def _selector(op):
    return 0 if op in _TABLE else 1 if op in _SPEED else 2


def _terminal(token):
    return bool(re.fullmatch(r'Y[0-7]+(?:Z[0-9]+)?', token))


def layout(op, *, terminal=False, cpu='', start=None):
    """Return LD slots, with the region occupied by each supplied head."""
    def slot(name, kind='word', output=False, points=1):
        return dict(name=name, role='write' if output else 'read', data_type=kind, optional=False,
                    bit_count=points if kind == 'bit' else 1,
                    word_count=2 if kind == 'dword' else points if kind == 'word' else 1)

    def axis(name):
        return slot(name, 'bit', True) if terminal else slot(name)

    if op == 'DABS':
        return [slot('S', 'bit', False, 3), slot('D1', 'bit', True, 3), slot('D2', 'dword', True)]
    if op == 'DRVMUL':
        # AH pp.487-489: each indirect table selector stores first AND last.
        # A module has two active pairs. A variable head can also select the
        # CPU. Retain all possibly assigned flags, including FX5S axis 4.
        count = 4 if start in (5, 7, 9, 11) else 6 if cpu == 'FX5UJ' else 8
        return [slot('N1'), *(slot(f'N{i}', points=2) for i in range(2, 6)), slot('D', 'bit', True, count)]
    if op == 'TBL':
        return [axis('D'), slot('N')]
    if op == 'DRVTBL':
        return [slot('D1'), slot('N1'), slot('N2'), slot('N3'), slot('D2', 'bit', True, 2)]
    data = 'dword' if op in _DOUBLE else 'bit' if op == 'DSZR' and terminal else 'word'
    if op in _PULSE:
        return [slot('S', data), slot('N', data), axis('D')]
    src = [slot('S', data)] if op in _SPEED else [slot('S1', data), slot('S2', data)]
    return [*src, axis('D1'), slot('D2', 'bit', True, 1 if terminal else 2)]


def sources(op, programming):
    y, axis, application = PAGES[op]
    for page in (y, axis):
        if page:
            yield dict(programming, pdf_page=page)
            if op != 'TBL':
                yield dict(programming, pdf_page=page + 1)
    pages = {application}
    if op == 'DRVMUL':
        pages.update((410, 411, 487, 488, 490))
    if op in _SPEED:
        pages.add(466)
    for page in sorted(pages):
        yield dict(_APP, pdf_page=page)


def positioning_contracts(programming):
    """Register common order and arity. No default form for alternative roles."""
    models = list(MODELS)
    for op, (y, _, _) in PAGES.items():
        slots = layout(op)
        fields = ['arity', 'operand_order', 'form_identity', 'execution_form']
        if y:
            slots[_selector(op)]['data_type'] = 'any'
            if op == 'DSZR':
                for slot in slots[:2]:
                    slot['data_type'] = 'any'
            if op not in _PULSE | {'TBL'}:
                slots[-1]['bit_count'] = 1
        else:
            fields.append('operand_roles')
            if op == 'DRVMUL':
                slots[-1]['bit_count'] = 4
        size = len(slots)
        canonical = {'DRVMUL': 'DRIVE_MULTIPLE', 'DRVTBL': 'DRIVE_TABLE'}.get(op, op)
        yield dict(method='reviewed-manual-contract-v1', cpus=models,
                   instruction=dict(mnemonic=op, category='action', semantic_kind='function',
                                    canonical_op=canonical, cpu_support=models, contract_level='signature',
                                    arity=dict(min=size, max=size), operands=slots),
                   native_order=[item['name'] for item in slots],
                   execution_form='continuous', verified_fields=fields,
                   sources=[dict(item, models=models) for item in sources(op, programming)])


def specialize(spec, op, args, model):
    """Specialize a reviewed order for a concrete saved LD instruction."""
    if (op not in PAGES or model not in MODELS or not spec or not spec.contract_sources
            or len(spec.native_operand_order) != len(args)
            or not any(s.get('manual_id') == 'jy997d55801ac' for s in spec.contract_sources)):
        return spec
    from plc.instructions import OperandSpec
    tokens = [str(t).strip().upper() for t in args]
    terminal = bool(PAGES[op][0]) and _terminal(tokens[_selector(op)])
    slots = layout(op, terminal=terminal, cpu=model, start=_constant(tokens[0]))
    if tuple(s['name'] for s in slots) != spec.native_operand_order:
        return spec
    return replace(spec, operands=tuple(OperandSpec.from_mapping(s, i) for i, s in enumerate(slots)),
                   verified_fields=tuple(dict.fromkeys((*spec.verified_fields, 'operand_roles', 'operand_types'))))


def parameters(spec, op, args, model):
    selected = specialize(spec, op, args, model)
    if selected is spec:
        return None
    result = []
    for slot in selected.operands:
        item = {'name': slot.name}
        if slot.data_type == 'bit':
            item['occupied_bit_count'] = slot.bit_count
        else:
            item['word_device_layout'] = dict(word_count=slot.word_count, device_unit_bits=16, single_scalar=False)
        result.append([item])
    return result


def positioning_issue(op, args, model, context):
    """Check literal LD fields only. Report manual disagreements separately."""
    if (op not in PAGES or model not in MODELS or not isinstance(args, (list, tuple))
            or len(args) != len(layout(op)) or op == 'DABS'):
        return None
    tokens = [str(t).strip().upper() for t in args]
    constants = [_constant(t) for t in tokens]
    index = _selector(op)
    token = tokens[index]
    y, axis, app = PAGES[op]
    terminal = _terminal(token)
    page = y if y and terminal else axis
    sources = [{'manual_number': 'JY997D55801', 'revision': 'AC',
                'pdf_pages': [page] if op == 'TBL' else [page, page + 1]},
               {'manual_number': 'JY997D55401', 'revision': 'AH',
                'pdf_pages': [487, 488, 489] if op == 'DRVMUL' else [app, app + 1]}]

    def finding(i, label, *, pending=False):
        code = 'FX5_POSITIONING_CONDITION' if pending else 'FX5_POSITIONING_OPERAND'
        return dict(target=op, cpu=model, dimension='constraints.operand_range',
                    fact_id='native_ld:' + op + ':' + code, sources=sources, operand_index=i, operand=args[i],
                    status='unverified' if pending else 'failed', severity='unverified' if pending else 'error',
                    code=code, message=f'{op} on {model}: {label}')

    # A Y literal specifies a terminal number (octal). A word selects
    # a one-based axis. Table operation TBL cannot select expansion axes.
    pending = None
    built_in = 3 if model == 'FX5UJ' else 4
    has_module_form = op not in _PULSE | {'TBL'}
    number = constants[index]
    if terminal:
        if not y:
            return finding(index, 'the axis selector requires a word, not a Y terminal')
        if 'Z' not in token:
            number = int(token[1:], 8) + 1
    elif re.fullmatch(r'K[1-8][XYMBS][0-9A-F]+(?:Z[0-9]+)?', token) and op not in {'DRVMUL', 'DRVTBL'}:
        return finding(index, 'the axis selector does not accept a digit-specified bit group')
    elif re.fullmatch(r'(?:X|M|B|SM|L|SB|S|F)[0-9A-F]+(?:Z[0-9]+)?', token):
        return finding(index, 'a plain bit cannot supply an axis number')
    if number is not None:
        if op == 'DRVMUL' and number not in {1, 5, 7, 9, 11}:
            return finding(index, 'the first axis must be 1, 5, 7, 9 or 11')
        if 1 <= number <= built_in:
            if model == 'FX5S' and number == 4 and op not in _PULSE:
                pending = finding(index, 'AC and AH disagree about FX5S axis 4', pending=True)
        elif not terminal and has_module_form and 5 <= number <= 12:
            if model == 'FX5S':
                pending = finding(index, 'AH lists only built-in axes on FX5S, check AC and module support',
                                  pending=True)
            else:
                pending = finding(index, 'verify the selected high-speed pulse I/O module and parameters',
                                  pending=True)
        else:
            return finding(index, f'unsupported {"Y terminal" if terminal else "axis number"} {token}')
    else:
        pending = finding(index, 'resolve the effective axis before checking its assignment', pending=True)

    if op in _TABLE:
        table_end = {'DRVTBL': 3, 'TBL': 2, 'DRVMUL': 5}[op]
        for i in range(1, table_end):
            n = constants[i]
            lower = 0 if op == 'DRVMUL' else 1
            if n is None:
                continue
            if not lower <= n <= 100:
                return finding(i, f'table number must be in {lower}..100')
            if op == 'DRVMUL' and n:
                if ((i >= 3 and number in {5, 7, 9, 11}) or (i == 4 and model == 'FX5UJ')):
                    return finding(i, 'unused table selectors must be zero')
                if i == 4 and model == 'FX5S':
                    pending = finding(i, 'AC and AH disagree about FX5S axis 4', pending=True)
            if n > 32 and (number is None or number <= 4):
                used = context.get('positioning_table_uses_devices')
                if used is False and number is not None:
                    return finding(i, 'built-in table numbers stop at 32 without device storage')
                if used is not True and pending is None:
                    pending = finding(i, 'check device storage for built-in table numbers over 32', pending=True)
        if op == 'DRVTBL' and constants[3] not in {0, 1, None}:
            return finding(3, 'execution method must be 0 or 1')
        if op == 'DRVMUL' and model == 'FX5S' and number == 1 and not pending:
            pending = finding(5, 'verify six versus eight occupied flag points in AC and AH', pending=True)
        return pending

    if op == 'DSZR' and terminal:
        if any(k is not None for k in constants[:2]):
            return finding(0 if constants[0] is not None else 1, 'dog and zero-phase inputs must be bits')
        return pending
    maximum = 2147483647 if op in _DOUBLE else 65535
    signed = 2147483647 if op in _DOUBLE else 32767
    for i in range(index):
        n = constants[i]
        if n is None:
            continue
        if op in _PULSE:
            low, high = 0, maximum
        elif i == 1 or op in {'DSZR', 'DDSZR'}:
            low, high = 1, maximum
        else:
            low, high = -signed - 1, signed
            # An H pattern of the declared width can represent a negative.
            if tokens[i].startswith('H') and signed < n <= 2 * signed + 1:
                n -= 2 * (signed + 1)
        if not low <= n <= high:
            return finding(i, f'constant must be in {low}..{high}')
        if op in _SPEED and n == 0:
            pending = finding(i, 'zero at start is an error, zero during operation decelerates', pending=True)
    if op in _SPEED and not terminal and pending is None:
        pending = finding(2, 'reserve two bits, verify normal completion in AC versus AH p.466', pending=True)
    return pending
