# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Operand constraints for basic ladder indexing and timer/counter coils and contacts."""
from __future__ import annotations

import re

_CONTACT = frozenset('LD LDI LDP LDF AND ANI ANDP ANDF OR ORI ORP ORF LDPI LDFI ANDPI ANDFI ORPI ORFI'.split())
_COIL = frozenset(('OUT', 'OUTH', 'OUTHS'))
_TC = re.compile(r'(?P<family>LST|LT|LC|ST|T|C)(?P<view>S|C)?(?P<number>[0-9]+)(?:(?P<index>Z|V)(?P<register>[0-9]*))?', re.I)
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
    gx3 = facts['control'].get('standard_scan')
    if gx3 and (op not in facts['timers'] or family == 'C' and op != 'OUT'):
        return error('PLC_TC_COIL_FORM', 0, f'{model} has no {op} {family} timer/counter form',
                     facts['timers']['source'])
    minimum = 0
    if family in ('LT', 'LST', 'LC'):
        if match['view'] or not (source := long_coil_source(family, model)):
            return None
        if op != 'OUT':
            return error('PLC_TC_COIL_FORM', 0, f'{model} uses OUT for {args[0]}, not {op}', source)
        fact = {'source': source}
        maximum = 4294967295
    elif family == 'C':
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
            if source := wide_preset_source([args[0], None], model):
                fact = {'source': source}
    else:
        fact = facts['timers']
        rows = fact.get(op)
        if not rows:
            return None
        maximum = max(row['max_preset'] for row in rows)
    if len(args) == 1:
        return error('PLC_TC_PRESET_REQUIRED', 1, f'{op} {args[0]} requires a preset operand', fact['source'])
    if gx3 and len(args) > 2:
        return error('PLC_TC_COIL_FORM', 2, f'{op} {args[0]} accepts only one preset', fact['source'])
    if len(args) != 2 or not isinstance(args[1], str):
        return None
    text = args[1].strip().upper()
    if re.fullmatch(r'K[+-]?[0-9]+', text):
        value = text[1:].lstrip('+-').lstrip('0') or '0'
        if len(value) > 10 or not minimum <= int(value) * (-1 if text.startswith('K-') else 1) <= maximum:
            return error('PLC_TC_PRESET_RANGE', 1, f'{op} {args[0]} preset must be in {minimum}..{maximum}: {text}',
                         fact['source'])
    elif re.fullmatch(r'H[0-9A-F]+|E[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?', text):
        return error('PLC_TC_PRESET_RADIX', 1, f'{op} {args[0]} requires a decimal K constant, not {text}',
                     fact['source'])
    elif gx3 and _invalid_gx3_preset(text, model):
        return error('PLC_TC_PRESET_DEVICE', 1, f'{op} {args[0]} cannot use {text} as preset', fact['source'])
    elif op == 'OUT' and preset_parameters(args, model):
        from plc.validation import device_number_format, parse_device_address
        if head := parse_device_address(text, model):
            prefix, number = head
            end = prefix + format(number + 1, device_number_format(prefix, model))
            if not parse_device_address(end, model):
                return error('PLC_TC_PRESET_RANGE', 1, f'{text} needs a second word at {end}', fact['source'])
    return None


def _invalid_gx3_preset(token, model):
    # Applicable-device footnotes exclude T/ST/C. Do not confuse a typed
    # label with a raw device or reject a supported digit group.
    from plc.validation import is_bit_device, parse_device_address, parse_indexed_device_address
    index = parse_indexed_device_address(token, model)
    head = index['base_text'] if index else token
    address = parse_device_address(head, model)
    return bool(address and (address[0] in ('T', 'ST', 'C') or
                             is_bit_device(head, model) and address[0] not in ('LT', 'LST', 'LC')))


_LONG_PAGES = {
    'iqf': {'LC': 143},
    'iqr': {'LT': 177, 'LST': 177, 'LC': 182},
    'lh': {'LT': 164, 'LST': 164, 'LC': 169},
    'mx_r': {'LT': 224, 'LST': 224, 'LC': 229},
    'mx_f': {'LT': 230, 'LST': 230, 'LC': 235},
}


def long_coil_source(prefix, model):
    """GX3 setting ranges for standard LD only. No scan emulation is inferred."""
    if prefix not in ('LT', 'LST', 'LC'):
        return None
    from plc.runtime_semantics import gx3_scan_groups
    for group in gx3_scan_groups():
        if model in group['models']:
            key = group.get('instruction_group', group['id'])
            if page := _LONG_PAGES.get(key, {}).get(prefix):
                return dict(group['instructions'], pdf_pages=[page])


def wide_preset_source(args, model):
    if not isinstance(args, (list, tuple)) or len(args) != 2 or not isinstance(args[0], str):
        return None
    device = args[0].strip().upper()
    if not re.fullmatch(r'(?:C|LC|LT|LST)[0-9]+', device):
        return None
    from plc.device_profiles import SUPPORTED_PLC_MODELS, native_word_value_bits
    from plc.validation import parse_device_address
    address = parse_device_address(device, model) if model in SUPPORTED_PLC_MODELS else None
    if not address or native_word_value_bits(*address, model) != 32:
        return None
    if address[0] != 'C':
        return long_coil_source(address[0], model)
    if not model.startswith('FX') or model.startswith('FX5'):
        return None
    if model.startswith('FX3'):
        return dict(manual_number='JY997D16601', revision='R', pdf_pages=[107, 108, 122, 188])
    if model.startswith(('FX1N', 'FX1S', 'FX2N')):
        return dict(manual_number='JY992D62001', revision='S', pdf_pages=[60, 65, 85])
    if model in ('FX0', 'FX0S', 'FX0S/FX0', 'FX0N', 'FXU', 'FX2C', 'FXU/FX2C', 'FX1'):
        return dict(manual_number='JY992D59101', revision='C', pdf_pages=[44, 49, 62])


def preset_parameters(args, model):
    """Two ordinary device words supply one long preset. The coil is one device."""
    if not wide_preset_source(args, model) or not isinstance(args[1], str):
        return None
    from plc.validation import parse_device_address, parse_indexed_device_address
    value = args[1].upper().strip()
    index = parse_indexed_device_address(value, model)
    head = index['base_text'] if index else value
    address = parse_device_address(head, model)
    if not address or '.' in head or address[0] not in ('D', 'R', 'W', 'SD', 'SW', 'ZR', 'RD', 'FD'):
        return None
    return [[], [dict(name='preset', word_device_layout={
        'word_count': 2, 'device_unit_bits': 16, 'single_scalar': False})]]


def tc_allocations(opcode, operands, model, *, context=None):
    """Check bound numeric heads. An index needs runtime evaluation."""
    from plc.device_profiles import has_current_value, native_word_value_bits, timer_counter_allocation
    from plc.validation import parse_device_address
    if not isinstance(operands, (list, tuple)):
        return []
    results = []
    for index, value in enumerate(operands):
        if not isinstance(value, str) or not value.strip().upper().startswith(('T', 'C', 'ST', 'LC', 'LT', 'LST')):
            continue
        count = 1
        if opcode in ('DMOV', 'DMOVP'):
            address = parse_device_address(value.upper().strip(), model)
            if address and has_current_value(address[0], model) and native_word_value_bits(*address, model) == 16:
                count = 2
        if issue := timer_counter_allocation(value, model, context=context, count=count):
            results.append(dict(issue, fact_id='allocation:' + issue['device_family'], operand_index=index,
                                cpu=model, target=opcode))
    return results
