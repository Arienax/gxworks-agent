# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Mitsubishi drum sequence and scanned keypad instructions (native ladder)."""

import re

from plc.native_storage import _families, _family, _publication
from plc.ql_data import _slot, native_contract


DRUM = {'ABSD': 2, 'DABSD': 4, 'INCD': 1}  # 16-bit table words per output
KEYS = ('TKY', 'DTKY', 'HKY', 'DHKY')
_PAGES = {
    'fxu': ((196,), (196,), (197,), (207,), (208, 209)),
    'fx1n': ((208,), (208,), (209,)),
    'fx2n': ((208,), (208,), (209,), (221,), (222, 223)),
    'fx3': ((404, 405, 406), (404, 405, 406), (407, 408), (424, 425, 426), (427, 428, 429, 430)),
    'iqf': ((844, 845), (846, 847), (848, 849, 850)),
}
PAGES = {(op, family): pages
         for family, groups in _PAGES.items()
         for forms, pages in zip((('ABSD',), ('DABSD',), ('INCD',), KEYS[:2], KEYS[2:]), groups)
         for op in forms}


def qualified(op, model):
    if not model or op not in DRUM and op not in KEYS:
        return None
    from plc.native_scope import native_exclusion
    family = _family(model)
    if (op, family) in PAGES and not native_exclusion(op, model):
        return family


def layout(op, family):
    double = op.startswith('D')
    number = 'dword' if double else 'word'
    if op in DRUM:
        counter = (_slot('S2', 'read_write', count=2) if op == 'INCD' else _slot('S2', kind=number))
        counter['device_prefixes'] = ['C', 'LC'] if family == 'iqf' and double else ['C']
        rows = dict(_slot('N'), integer_signed=False)
        if family != 'iqf':
            # GX Works2 stores DABSD literals as E9/EB even for 1..64.
            # This does not change the logical type of n or FX5 storage.
            rows['integer_literal_widths'] = dict.fromkeys(('K', 'H'), 32 if double else 16)
        return [dict(_slot('S1', kind=number), digit_groups_max=8 if double else 4),
                counter, _slot('D', 'write', 'bit'), rows]
    if op.endswith('TKY'):
        return [dict(_slot('S', 'read', 'bit'), bit_count=10),
                dict(_slot('D1', 'read_write', number), digit_groups_max=8 if double else 4),
                dict(_slot('D2', 'write', 'bit'), bit_count=11)]
    return [dict(_slot('S', 'read', 'bit'), device_prefixes=['X'], bit_count=4),
            dict(_slot('D1', 'write', 'bit'), device_prefixes=['Y'], bit_count=4),
            _slot('D2', 'read_write', number), dict(_slot('D3', 'write', 'bit'), bit_count=8)]


def contracts(manuals):
    for (op, family), pages in PAGES.items():
        if family == 'fx3' and op == 'DABSD':
            continue  # Individual contract already supplies the native n storage width.
        models = sorted(m for m, key in _families().items() if key == family and qualified(op, m))
        if not models:
            continue
        item = native_contract(op, layout(op, family), models, False, manuals[family], pages,
                               extra=('instruction_width',))
        item['instruction_width'] = 32 if op.startswith('D') else 16
        yield item


def matches(spec, op, model):
    if not (family := qualified(op, model)) or not spec or not spec.supports_cpu(model):
        return False
    if not {'operand_order', 'operand_roles', 'operand_types'} <= set(spec.verified_fields):
        return False
    book = _publication(family)
    return any(source.get('manual') == book['manual'] and source.get('revision') == book['revision']
               and source.get('pdf_page') in PAGES[op, family] for source in spec.contract_sources)


def parameters(spec, op, args, model):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return None
    slots = [[] for _ in args]
    names = spec.native_operand_order
    if op in DRUM:
        slots[0].append(dict(name=names[0], word_device_layout=dict(
            word_count=f'{DRUM[op]}*{names[3]}', device_unit_bits=16, single_scalar=False)))
        if op == 'INCD':
            slots[1].append(dict(name=names[1], word_device_layout=dict(
                word_count=2, device_unit_bits=16, single_scalar=False)))
        slots[2].append(dict(name=names[2], occupied_bit_count=names[3]))
    else:
        for i, operand in enumerate(spec.operands):
            if operand.bit_count > 1:
                slots[i].append(dict(name=names[i], occupied_bit_count=operand.bit_count))
    # R p.163 and AC p.30 specify the order within the selected word.
    # These pages do not say that a sequence wraps to the next word.
    if _family(model) in ('fx3', 'iqf'):
        for descriptions in slots:
            for p in descriptions:
                if 'occupied_bit_count' in p:
                    p['bit_sequence_layout'] = dict(word_bits=16, bit_order='ascending', cross_word='not_stated')
    return slots


def grouped_bits(spec, op, model, index, groups):
    if not matches(spec, op, model):
        return None
    if op in KEYS:
        return groups * 4 if index == 1 and op.endswith('TKY') else None
    if index or groups != (8 if op == 'DABSD' else 4):
        return None
    tp = dict(kind='int', bits=64, signed=True)
    return dict(op='mul', type=tp, args=[
        dict(op='constant', type=tp, value=16 * DRUM[op]),
        dict(op='parameter', type=tp, name=spec.native_operand_order[-1])])


def state_access(spec, op, args, model, reads, writes):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return
    if op == 'INCD':
        writes.add('SM8029' if _family(model) == 'iqf' else 'M8029')
    elif op in ('HKY', 'DHKY'):
        reads.add('M8167')
        writes.add('M8029')


def operand_issue(op, args, model):
    from plc.fx_tables import _number
    from plc.device_profiles import has_current_value, native_word_value_bits
    from plc.validation import is_bit_device, parse_device_address, parse_indexed_device_address
    family = qualified(op, model)
    if not family or not isinstance(args, (list, tuple)) or len(args) != len(layout(op, family)):
        return None
    source = _publication(family)

    def problem(i, message):
        return dict(code='FX_DRUM_KEY_OPERAND', severity='error', operand_index=i, operand=args[i],
                    dimension='constraints.operand_range', message=f'{op} on {model}: {message}',
                    sources=[dict(manual_number=source['manual'], revision=source['revision'],
                                  pdf_pages=list(PAGES[op, family]))]
                            + ([legacy] if (legacy := legacy_publication(family, op)) else []))

    tokens = [str(a).strip().upper() for a in args]
    indexed = [parse_indexed_device_address(s, model) for s in tokens]
    points = [parse_device_address(idx['base_text'] if idx else s, model)
              for idx, s in zip(indexed, tokens)]
    for i, (slot, point) in enumerate(zip(layout(op, family), points)):
        if not point:
            continue
        base = indexed[i]['base_text'] if indexed[i] else tokens[i]
        bit = is_bit_device(base, model)
        dual = has_current_value(point[0], model)
        if slot['data_type'] == 'bit':
            if not bit or dual:
                return problem(i, 'the operand requires bit devices, excluding timers and counters')
        elif bit and not dual:
            return problem(i, 'the operand requires a numeric value or a supported digit group')
    if op in DRUM:
        count = _number(tokens[3])
        if count is not None and not 1 <= count <= 64:
            return problem(3, 'the table row count must be in 1..64')
        if count is None and family != 'iqf' and points[3]:
            return problem(3, 'the row count requires a K or H constant')
        counter = points[1]
        if counter:
            if counter[0] not in layout(op, family)[1]['device_prefixes'] or '.' in tokens[1]:
                return problem(1, 'the monitor must be a counter current value')
            if op == 'INCD' and not indexed[1]:
                tail = parse_device_address('C' + str(counter[1] + 1), model)
                if not tail or any(native_word_value_bits(*p, model) != 16 for p in (counter, tail)):
                    return problem(1, 'INCD needs two consecutive 16-bit counters')
            if op == 'ABSD' and not indexed[1] and native_word_value_bits(*counter, model) == 32:
                return problem(1, 'ABSD requires a 16-bit counter')
        elif _number(tokens[1]) is not None:
            return problem(1, 'a literal is not a counter')
        if _number(tokens[0]) is not None:
            return problem(0, 'a literal is not a drum table head')
        digit = re.fullmatch(r'K([1-8])([XYMSBLF][0-9A-F]+)', tokens[0])
        if digit:
            point = parse_device_address(digit[2], model)
            older = family in ('fxu', 'fx1n', 'fx2n')
            alignment = 8 if older else 16
            if point and point[1] % alignment:
                return problem(0, f'the grouped table must start at a multiple of {alignment}')
            digits = 8 if op == 'DABSD' else 4
            if (op != 'INCD' or older) and int(digit[1]) != digits:
                return problem(0, f'use K{digits} for the table head')
        output = 2
    else:
        numeric = 1 if op.endswith('TKY') else 2
        if _number(tokens[numeric]) is not None:
            return problem(numeric, 'the entered number needs writable storage')
        if op.endswith('HKY'):
            if re.fullmatch(r'K[1-8][A-Z].*', tokens[2]):
                return problem(2, 'the entered number cannot be a digit group')
            for i, required in enumerate(('X', 'Y')):
                if points[i] and points[i][0] != required:
                    return problem(i, f'the multiplexed port must start with {required}')
        elif re.fullmatch(r'K[1-8]X.*', tokens[1]):
            return problem(1, 'the entered number cannot use input relays')
        output = len(args) - 1
    if points[output]:
        kind = points[output][0]
        selected = kind == 'D' and '.' in tokens[output] and model in ('FX3U', 'FX3UC', 'FX3U/FX3UC')
        if kind == 'X' or (family != 'iqf' and kind not in ('Y', 'M', 'S') and not selected):
            return problem(output, 'the output must address writable bits')
    elif re.fullmatch(r'K[1-8][A-Z].*', tokens[output]) or _number(tokens[output]) is not None:
        return problem(output, 'the output needs a bit device head')
    return None


def legacy_publication(family, op):
    """Companion Japanese tables have a separate edition and operand columns."""
    if family not in ('fxu', 'fx1n', 'fx2n') or op not in DRUM:
        return None
    manual, revision, page = ('JY992D59101', 'C', 212) if family == 'fxu' else ('JY992D62001', 'S', 259)
    return dict(manual_number=manual, revision=revision, pdf_pages=[page + (op == 'INCD')])


def drum_cautions(op, args, model):
    """Keep conflicting editions conditional, including legal old projects."""
    if op not in DRUM or not isinstance(args, (list, tuple)) or len(args) != 4:
        return []
    family = qualified(op, model)
    jp = legacy_publication(family, op)
    if not jp:
        return []
    from plc.validation import parse_device_address
    source = _publication(family)
    en = dict(manual_number=source['manual'], revision=source['revision'], pdf_pages=list(PAGES[op, family]))
    notes = []

    def flag(index, code, text):
        notes.append(dict(code=code, severity='unverified', status='unverified', target=op, cpu=model,
                          operand_index=index, operand=args[index], dimension='constraints.operand_range',
                          fact_id='native:' + code, message=text, sources=[en, jp]))

    if family in ('fx1n', 'fx2n'):
        digit = re.fullmatch(r'K[1-8]([XYMS][0-9]+)', str(args[0]).strip().upper())
        address = parse_device_address(digit[1], model) if digit else None
        if address and address[1] % 16 == 8:
            flag(0, 'PLC_DRUM_TABLE_ALIGNMENT', '英文 E 版按 8 点分组，日文 S 版要求 16 点对齐。请核对 CPU 版本。')
    counter = parse_device_address(args[1], model)
    if op == 'DABSD' and counter and counter[0] == 'C' and counter[1] >= 235:
        flag(1, 'PLC_DRUM_COUNTER_EDITION', '英文版排除高速计数器，日文版允许并提示扫描响应延迟。请核对 CPU 版本。')
    return notes
