# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Operand constraints for basic ladder indexing and timer/counter coils and contacts."""
from __future__ import annotations

import re

_CONTACT = frozenset('LD LDI LDP LDF AND ANI ANDP ANDF OR ORI ORP ORF LDPI LDFI ANDPI ANDFI ORPI ORFI'.split())
_COIL = frozenset(('OUT', 'OUTH', 'OUTHS'))
_TC = re.compile(r'(?P<family>ST|T|C)(?P<view>S|C)?(?P<number>[0-9]+)(?:(?P<index>Z|V)(?P<register>[0-9]*))?', re.I)
_BASIC_INDEX = re.compile(r'(?P<family>[XYMSTCDR])(?P<number>[0-9]+)[VZ][0-9]*', re.I)
_LEVEL = frozenset('LD LDI AND ANI OR ORI'.split())


def fx_basic_index_issue(opcode, args, model):
    """SH080782ENG-O p.60. Applied instructions and word reads have separate rules."""
    if (not isinstance(model, str) or not model.startswith('FX') or model.startswith('FX5')
            or not isinstance(args, (list, tuple)) or not args or not isinstance(args[0], str)):
        return None
    op = str(opcode).upper()
    if op not in _CONTACT and op not in ('OUT', 'SET', 'RST', 'PLS', 'PLF'):
        return None
    head = _BASIC_INDEX.fullmatch(args[0].strip())
    base = _TC.fullmatch(args[0].strip())
    preset = (op == 'OUT' and base and len(args) == 2 and isinstance(args[1], str)
              and _BASIC_INDEX.fullmatch(args[1].strip()))
    if not head and not preset:
        return None
    from plc.gx2_scan_facts import gx2_scan
    if not gx2_scan(model):
        return None
    index = 0 if head else 1
    source = {'manual_number': 'SH080782ENG', 'revision': 'O', 'pdf_pages': [60]}
    if model in ('FX3U', 'FX3UC', 'FX3U/FX3UC'):
        source = {'manual_number': 'JY997D16601', 'revision': 'R', 'pdf_pages': [164, 185, 187, 189, 196, 213, 216, 221]}
        restricted = False
        if head:
            family = head['family'].upper()
            restricted = ((op in _CONTACT and op not in _LEVEL) or family in ('D', 'R', 'S')
                          or family == 'M' and int(head['number']) >= 8000
                          or family == 'C' and int(head['number']) >= 200)
        if not restricted:
            if not preset or base['family'].upper() != 'C' or int(base['number']) < 200:
                return None
            index = 1
    return {'code': 'PLC_FX_BASIC_INDEX', 'severity': 'error',
            'message': f'{model} does not support index modification of {args[index]} in basic instruction {op}',
            'operand_index': index, 'dimension': 'constraints.operand_range', 'source': source}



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
    if issue := fx_basic_index_issue(opcode, args, model):
        return issue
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
    minimum = 0
    if family == 'C':
        if op != 'OUT':
            return None
        fact = facts['counter']
        # Legacy FX has a different and possibly sparse 32-bit C area.
        # JY997D16601-R p.164 prohibits crossing the 16/32-bit boundary by indexing.
        maximum = fact['max_preset']
        if model.startswith('FX') and not model.startswith('FX5') and int(match['number']) > fact['last']:
            from plc.validation import parse_device_address
            number = int(match['number'])
            if number < 200 or parse_device_address(f'C{number}', model) is None:
                return None
            minimum, maximum = -2147483648, 2147483647
            # Keep the signed preset distinct from simulated 16-bit counting.
            manual, page = (('JY992D59101-C', 62) if model in ('FX1', 'FXU', 'FX2C', 'FXU/FX2C') else
                            ('JY997D16601-R', 188) if model.startswith('FX3') else
                            ('JY992D62001-S', 85))
            book, revision = manual.rsplit('-', 1)
            fact = {'source': {'manual_number': book, 'revision': revision, 'pdf_pages': [page]}}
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
        if not minimum <= int(text[1:]) <= maximum:
            return error('PLC_TC_PRESET_RANGE', 1, f'{op} {args[0]} preset must be in {minimum}..{maximum}: {text}',
                         fact['source'])
    elif re.fullmatch(r'H[0-9A-F]+|E[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?', text):
        return error('PLC_TC_PRESET_RADIX', 1, f'{op} {args[0]} requires a decimal K constant, not {text}',
                     fact['source'])
    return None
