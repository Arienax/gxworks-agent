# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""JY997D16601-R pp.420–422, 545–548. Native table sorts on FX3U/FX3UC."""
from __future__ import annotations

import re


_MODELS = {'FX3U', 'FX3UC', 'FX3U/FX3UC'}
_FORMS = {'SORT', 'SORT2', 'DSORT2'}


def _number(value):
    value = str(value).strip().upper()
    if re.fullmatch('K[+-]?[0-9]+', value):
        return int(value[1:])
    if re.fullmatch('H[0-9A-F]+', value):
        return int(value[1:], 16)
    return None


def table_issue(opcode, args, model):
    if model not in _MODELS or opcode not in _FORMS or not isinstance(args, (tuple, list)) or len(args) != 5:
        return None
    rows, cols, key = map(_number, (args[1], args[2], args[4]))

    def issue(i, message):
        pages = [420, 421, 422] if opcode == 'SORT' else [545, 546, 548]
        return {'severity': 'error', 'code': 'PLC_SORT_TABLE_RANGE', 'operand_index': i,
                'message': f'{opcode} {message}', 'dimension': 'constraints.operand_range',
                'source': {'manual_number': 'JY997D16601', 'revision': 'R', 'pdf_pages': pages}}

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
            if opcode != 'SORT' and spans and spans[0][0] == family and 0 < abs(first - spans[0][1]) < count:
                return issue(i, 'source and result tables must not partially overlap')
            spans.append((family, first))
    return None


def table_layout(operand_order, opcode, model):
    if (model not in _MODELS or opcode not in _FORMS or operand_order != ('S', 'M1', 'M2', 'D', 'N')):
        return None
    width = 32 if opcode == 'DSORT2' else 16
    integer = {'kind': 'int', 'bits': 32, 'signed': True}
    count = {'op': 'mul', 'type': integer, 'args': [
        {'op': 'parameter', 'name': key, 'type': integer} for key in ('M1', 'M2')]}
    if width == 32:
        count = {'op': 'mul', 'type': integer, 'args': [count, {'op': 'constant', 'value': 2, 'type': integer}]}
    return {'word_count': count, 'element_bits': width, 'device_unit_bits': 16, 'single_scalar': False}
