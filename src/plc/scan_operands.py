# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Operand constraints of ordinary ladder timer/counter coils and contacts."""
from __future__ import annotations

import re

_CONTACT = frozenset('LD LDI LDP LDF AND ANI ANDP ANDF OR ORI ORP ORF LDPI LDFI ANDPI ANDFI ORPI ORFI'.split())
_COIL = frozenset(('OUT', 'OUTH', 'OUTHS'))
_TC = re.compile(r'(?P<family>ST|T|C)(?P<view>S|C)?(?P<number>[0-9]+)(?:(?P<index>Z|V)(?P<register>[0-9]*))?', re.I)


def restricted_index(operand, control):
    """SH080809ENG-X 96/155/158 and SH080782ENG-O 60, including the two Q exceptions."""
    maximum = control.get('tc_index_max')
    if maximum is None or not isinstance(operand, str):
        return False
    match = _TC.fullmatch(operand.strip())
    return bool(match and match['index'] and match['index'].upper() == 'Z'
                and int(match['register'] or '0') > maximum)


def tc_finding(opcode, args, model):
    """Check only a known native ladder operand use, never a bare device number or a word transfer."""
    op = str(opcode).upper()
    if (op not in _CONTACT and op not in _COIL and op != 'RST' or
            not isinstance(args, (list, tuple)) or not args or not isinstance(args[0], str)):
        return None
    match = _TC.fullmatch(args[0].strip())
    if not match:
        return None
    from plc.runtime_semantics import control_runtime_facts
    facts = control_runtime_facts(model)
    if not facts.get('control'):
        return None

    def error(code, index, message, source):
        return {'code': code, 'severity': 'error', 'message': message, 'operand_index': index,
                'dimension': 'constraints.operand_range', 'source': source}

    if restricted_index(args[0], facts['control']):
        return error('PLC_TC_INDEX', 0, f'{model} timer and counter contacts and coils require Z0 or Z1: {args[0]}',
                     {'manual_number': 'SH080809ENG', 'revision': 'X', 'pdf_pages': [96, 155, 158]})
    if op not in _COIL:
        return None
    family = match['family'].upper()
    if family == 'C':
        if op != 'OUT':
            return None
        fact = facts['counter']
        # Legacy FX has a different and possibly sparse 32-bit C area.
        # An index may move a statically 16-bit head into that area.
        if model.startswith('FX') and not model.startswith('FX5') and (
                match['index'] or int(match['number']) > fact['last']):
            return None
        maximum = fact['max_preset']
    else:
        fact = facts['timers']
        rows = fact.get(op)
        if not rows:
            return None
        maximum = max(row['max_preset'] for row in rows)
    if len(args) == 1:
        return error('PLC_TC_PRESET_REQUIRED', 1, f'{op} {args[0]} requires a preset operand', fact['source'])
    if len(args) != 2 or not isinstance(args[1], str):
        return None
    text = args[1].strip().upper()
    if re.fullmatch(r'K[+-]?[0-9]+', text):
        if not 0 <= int(text[1:]) <= maximum:
            return error('PLC_TC_PRESET_RANGE', 1, f'{op} {args[0]} preset must be in 0..{maximum}: {text}',
                         fact['source'])
    elif re.fullmatch(r'H[0-9A-F]+|E[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?', text):
        # GX2 FX literals are separately selected by that CPU's storage form.
        if not model.startswith('FX') or model.startswith('FX5'):
            return error('PLC_TC_PRESET_RADIX', 1, f'{op} {args[0]} requires a decimal K constant, not {text}',
                         fact['source'])
    return None
