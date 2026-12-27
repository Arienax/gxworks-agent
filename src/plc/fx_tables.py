# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Source-bound checks for native FX block transfers, shifts and table sorts."""
from __future__ import annotations

import re


_MODELS = {'FX3U', 'FX3UC', 'FX3U/FX3UC'}
_FORMS = {'SORT', 'SORT2', 'DSORT2'}
_OLDER_SORT = {
    **dict.fromkeys(('FXU', 'FX2C', 'FXU/FX2C'), ('JY992D48301', 'J', (21, 203))),
    **dict.fromkeys(('FX2N', 'FX2NC', 'FX2N/FX2NC'), ('JY992D88101', 'E', (217,))),
}
_TRANSFERS = {'BMOV', 'BMOVP', 'FMOV', 'FMOVP', 'DFMOV', 'DFMOVP'}
_FX3 = ('FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC')
_SHIFT_PAGES = {'SFTR': 303, 'SFTL': 305, 'WSFR': 308, 'WSFL': 310}
_LD = 'native_ladder_instruction'


def _scope(opcode, model, key, book, rev, *pages):
    return {'scope': {'forms': [opcode], 'models': [model], 'languages': ['ladder']},
            'status': 'source_verified', 'verification': 'source_checked',
            'sources': [{'manual_id': key, 'manual_number': book, 'revision': rev, 'pdf_pages': list(pages)}],
            'conditions': [{'context': 'project_mode', 'equals': _LD}]}


def _shift_relations(opcode, model, page):
    word = opcode.startswith('WS')
    common = _scope(opcode, model, 'fx3_programming_r', 'JY997D16601', 'R', page, page + 1)
    prefix = f'native_shift:{model}:{opcode}:'
    pins = [{'name': name, 'direction': direction} for name, direction in
            [('S', 'input'), ('D', 'in_out'), ('N1', 'input'), ('N2', 'input')]]
    yield dict(common, id=prefix + 'pins', dimension='parameters.typed_operands',
               value={'representation': _LD, 'operand_count': len(pins), 'operands': pins})
    yield dict(common, id=prefix + 'counts', dimension='constraints.operand_relation', value={'ordered_bounds': [
        {'parameter': 'N2', 'minimum': 0, 'maximum_operand': 'N1'},
        {'parameter': 'N1', 'maximum': 512 if word else 1024}]})
    if word:
        yield dict(common, id=prefix + 'alias', dimension='constraints.operand_alias', value={
            'operands': ['S', 'D'], 'digit_specification_requires_same_digit_count': True,
            'when_same_head': {'kind': 'operation_error', 'error_code': 6710}})
        for device, cpus in [('R', _FX3[1:]), ('U_G', _FX3[-2:])]:
            yield dict(common, id=prefix + device, dimension='constraints.device_models', value={
                'device_kinds': [device], 'allowed_models': list(cpus), 'code': 'PLC_DEVICE_CPU',
                'rule': 'device_class_requires_CPU'})
    else:
        yield dict(common, id=prefix + 'heads', dimension='constraints.documented_restriction', value={'rules': [
            {'kind': 'same_head', 'operands': ['S', 'D'], 'models': ['FX3U', 'FX3UC'],
             'result': 'operation_error', 'code': 6710},
            {'kind': 'same_head', 'operands': ['S', 'D'], 'models': ['FX3S', 'FX3G', 'FX3GC'],
             'operation_error': False}]})
        yield dict(common, id=prefix + 'bits', dimension='constraints.documented_restriction', value={'rules': [
            {'kind': 'word_bit_operand', 'operand': 'S', 'index_modification': False, 'models': ['FX3U', 'FX3UC']}]})


def table_facts(opcode, model, existing=()):
    """Keep the count and its operand witness together even with no owner store."""
    if not existing and model in _FX3 and (page := _SHIFT_PAGES.get(opcode.removesuffix('P'))):
        return tuple(_shift_relations(opcode, model, page))
    if opcode not in _TRANSFERS:
        return ()
    from plc.native_scope import native_exclusion
    if native_exclusion(opcode, model):
        return ()
    block = opcode.startswith('B')
    bounds = {'maximum': 512}
    if model in _FX3:
        key, book, rev, page = 'fx3_programming_r', 'JY997D16601', 'R', 258 if block else 262
        if not block:
            bounds = {'encoded_ranges': [{'base': 10, 'minimum': 1, 'maximum': 512},
                                         {'base': 16, 'minimum': 1, 'maximum': 511}],
                      'source_range_disagreement': 'preserved'}
    elif model in ('FX1S', 'FX1N', 'FX1NC', 'FX2N', 'FX2NC'):
        key, book, rev, page = 'jy992d88101e', 'JY992D88101', 'E', 143 if block else 144
    elif model in ('FXU', 'FX2C'):
        key, book, rev, page = 'jy992d48301j', 'JY992D48301', 'J', 146 if block else 147
    elif model == 'FX0N' and block:
        key, book, rev, page = 'jy992d59101c', 'JY992D59101', 'C', 148
    else:
        return ()
    extra = ()
    if block and model in _FX3 and not any(
            f.dimension == 'constraints.operand_relation' and f.value.get('digit_counts') == 'must_match'
            and f.value.get('when') == 'digit_specified_bit_devices'
            and any(c.get('context') == 'project_mode' and c.get('equals') in (_LD, 'native_ladder')
                    for c in f.conditions) for f in existing):
        extra = (dict(_scope(opcode, model, key, book, rev, 259),
                      id=f'native_transfer:{model}:{opcode}:digits', dimension='constraints.operand_relation',
                      value={'operands': ['S', 'D'], 'digit_counts': 'must_match',
                             'when': 'digit_specified_bit_devices'}),)
    if any(f.dimension == 'parameters.3.range' and any(c.get('equals') in (_LD, 'native_ladder')
            and c.get('context') == 'project_mode' for c in f.conditions) for f in existing):
        return extra
    width = 32 if opcode.startswith('D') else 16
    prefix = f'native_transfer:{model}:{opcode}:'
    common = _scope(opcode, model, key, book, rev, page)
    table = dict(common, id=prefix + 'pins', dimension='parameters.typed_operands', value={
        'representation': _LD, 'operand_count': 3, 'operands': [
            {'name': 'S', 'direction': 'input', 'type': {'kind': 'int', 'bits': width, 'signed': False}},
            {'name': 'D', 'direction': 'output', 'type': {'kind': 'int', 'bits': width, 'signed': False}},
            {'name': 'N', 'direction': 'input', 'role': 'transfer_count' if block else 'element_count',
             'type': {'kind': 'int', 'bits': 16, 'signed': True}}]})
    count = dict(common, id=prefix + 'count', dimension='parameters.3.range',
                 value={'position': 3, 'symbol': 'N', 'value': bounds})
    return (table, count) + extra


def _number(value):
    value = str(value).strip().upper()
    if re.fullmatch('K[+-]?[0-9]+', value):
        return int(value[1:])
    if re.fullmatch('H[0-9A-F]+', value):
        return int(value[1:], 16)
    return None


def has_table(opcode, model):
    return ((opcode == 'SORT' and model in _OLDER_SORT)
            or (model in _MODELS and opcode in _FORMS))


def table_issue(opcode, args, model):
    if not has_table(opcode, model) or not isinstance(args, (tuple, list)) or len(args) != 5:
        return None
    rows, cols, key = map(_number, (args[1], args[2], args[4]))

    def issue(i, message):
        book, revision, pages = _OLDER_SORT.get(model, (
            'JY997D16601', 'R', (420, 421, 422) if opcode == 'SORT' else (545, 546, 548)))
        return {'severity': 'error', 'code': 'PLC_SORT_TABLE_RANGE', 'operand_index': i,
                'message': f'{opcode} {message}', 'dimension': 'constraints.operand_range',
                'source': {'manual_number': book, 'revision': revision, 'pdf_pages': list(pages)}}

    if opcode == 'SORT' and re.fullmatch('[DR][0-9]+', str(args[1]), re.I):
        return issue(1, 'row count requires a K or H constant')
    if re.fullmatch('[DR][0-9]+', str(args[2]), re.I):
        return issue(2, 'column count requires a K or H constant')
    for value, high, name, i in ((rows, 32, 'row count', 1), (cols, 6, 'column count', 2),
                                  (key, cols if cols is not None else 6, 'sort column', 4)):
        if value is not None and not 1 <= value <= high:
            return issue(i, f'{name} must be in 1..{high}, got {args[i]}')
    if rows is not None and cols is not None:
        from plc.validation import parse_device_address
        count = rows * cols * (2 if opcode == 'DSORT2' else 1)
        spans = []
        for i in (0, 3):
            match = re.fullmatch(r'([DR])([0-9]+)', str(args[i]).upper().strip())
            if not match:
                continue
            family, first = match[1], int(match[2])
            last = first + count - 1
            if parse_device_address(f'{family}{last}', model) is None:
                return issue(i, f'table occupies {count} words ending outside {model} at {family}{last}')
            if ((model in _OLDER_SORT or opcode != 'SORT') and spans and spans[0][0] == family
                    and 0 < abs(first - spans[0][1]) < count):
                return issue(i, 'source and result tables must not partially overlap')
            spans.append((family, first))
    return None


def table_layout(operand_order, opcode, model):
    if not has_table(opcode, model) or operand_order != ('S', 'M1', 'M2', 'D', 'N'):
        return None
    width = 32 if opcode == 'DSORT2' else 16
    # Use the same symbols as the typed FNC69 record. A valid table is
    # at most 32 * 6 * 2 words and both dimensions are strictly positive.
    integer = {'kind': 'int', 'bits': 16, 'signed': False}
    count = {'op': 'mul', 'type': integer, 'args': [
        {'op': 'parameter', 'name': key, 'type': integer} for key in ('m1', 'm2')]}
    if width == 32:
        count = {'op': 'mul', 'type': integer, 'args': [count, {'op': 'constant', 'value': 2, 'type': integer}]}
    return {'word_count': count, 'element_bits': width, 'device_unit_bits': 16, 'single_scalar': False}
