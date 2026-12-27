# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""CPU-specific operands of exchange and increment/decrement instructions.

Both forms fetch the old value before writing back. A VAR_OUTPUT pin in
an ST or FBD diagram still names storage that is read by this instruction.
"""
import re

from plc.native_storage import _family, _families, _publication
from plc.ql_data import _slot, native_contract

GX3 = ('iqf', 'iqr', 'lh', 'mx_r', 'mx_f')
EXCHANGE = ('XCH', 'DXCH')
STEPS = ('INC', 'DEC', 'DINC', 'DDEC')
ROOTS = {base + ending: base for base in EXCHANGE + STEPS
         for ending in (('', 'P') if base in EXCHANGE else ('', 'P', '_U', 'P_U'))}
# Columns are XCH, DXCH, INC, DEC, DINC, DDEC. Page numbers are PDF indices, one-based.
_PAGES = {
    'fx0': (0, 0, 159, 159, 159, 159),
    'fx1': (0, 0, 159, 159, 159, 159),
    'fxu': (147, 147, 155, 155, 155, 155),
    'fx1n': (0, 0, 154, 155, 154, 155),
    'fx2n': (145, 145, 154, 155, 154, 155),
    'fx3': (264, 264, 283, 285, 283, 285),
    'ql': (318, 318, 269, 269, 271, 271),
    'iqf': (419, 421, 281, 283, 284, 285),
    'iqr': (554, 556, 293, 295, 297, 299),
    'lh': (520, 522, 272, 273, 274, 275),
    'mx_r': (525, 527, 322, 323, 324, 325),
    'mx_f': (531, 532, 329, 330, 331, 332),
}


def bits(op):
    return 32 if ROOTS[op] in ('DXCH', 'DINC', 'DDEC') else 16


def pulse(op):
    return op.removesuffix('_U').endswith('P')


def pages(op, group):
    if op not in ROOTS or group not in _PAGES or op.endswith('_U') and group not in GX3:
        return ()
    base = ROOTS[op]
    first = _PAGES[group][(EXCHANGE + STEPS).index(base)]
    if not first:
        return ()
    if (group in ('iqr', 'ql') or group in ('fx3', 'lh', 'mx_r', 'iqf') and base in EXCHANGE
            or (group, base) in {('iqf', 'INC'), ('fx3', 'INC'), ('fx3', 'DINC')}):
        return first, first + 1
    return (first,)


def qualified(op, cpu):
    if op not in ROOTS or not pages(op, group := _family(cpu)):
        return None
    from plc.native_scope import native_exclusion
    return None if native_exclusion(op, cpu) else group


def order(op):
    return ('D1', 'D2') if ROOTS[op] in EXCHANGE else ('D',)


def contracts(manuals):
    for group in _PAGES:
        for op in ROOTS:
            if group == 'ql' and ROOTS[op] in STEPS:
                continue  # Q/L already have their own device classes for these.
            if not (refs := pages(op, group)):
                continue
            models = sorted(m for m, g in _families().items() if group == g and qualified(op, m))
            if not models:
                continue
            size = bits(op)
            slots = [dict(_slot(key, 'read_write', 'dword' if size == 32 else 'word'),
                          digit_groups_max=size // 4) for key in order(op)]
            item = native_contract(op, slots, models, pulse(op), manuals[group], refs, extra=('instruction_width',))
            item['instruction_width'] = size
            yield item


def mode_read(spec, op, operands, cpu):
    if (ROOTS.get(op) not in EXCHANGE or len(operands) != 2 or not spec or not spec.supports_cpu(cpu)
            or (family := qualified(op, cpu)) not in ('fxu', 'fx2n', 'fx3')):
        return False
    # A possible input. FXU before or at 2.30 does not have this extension.
    book = _publication(family)
    return any(s.get('manual') == book['manual'] and s.get('revision') == book['revision']
               and s.get('pdf_page') in pages(op, family) for s in spec.contract_sources)


def operand_issue(op, args, cpu):
    if (op not in ROOTS or not isinstance(args, (list, tuple)) or len(args) != len(order(op))
            or not (group := qualified(op, cpu))):
        return None
    from plc.device_profiles import has_current_value
    from plc.validation import parse_device_address, is_bit_device, parse_indexed_device_address
    from plc.fx_tables import _number
    from plc.validation import DEVICE_ADDRESS_RE, device_address_status
    for i, raw in enumerate(args):
        text = str(raw).strip().upper()
        indexed = parse_indexed_device_address(text, cpu)
        base = indexed['base_text'] if indexed else text
        device = parse_device_address(base, cpu)
        group_ref = re.fullmatch(r'K(\d{1,2})([A-Z]+)[0-9A-F]+', base)
        if (len(text) <= 25 and _number(text) is not None
                or not indexed and DEVICE_ADDRESS_RE.fullmatch(base) and device_address_status(base, cpu) == 'invalid'
                or (device and ('.' in base or is_bit_device(base, cpu) and not has_current_value(device[0], cpu)))
                or (group_ref and (group_ref[2] in ('X', 'DX') or not 1 <= int(group_ref[1]) <= bits(op) // 4))):
            book = _publication(group)
            return dict(code='PLC_IN_PLACE_OPERAND', severity='error', operand_index=i, operand=text,
                        message=f'{op} requires a readable and writable device for a {bits(op)}-bit value, got {text!r}',
                        dimension='constraints.operand_range', sources=[dict(manual_number=book['manual'],
                        revision=book['revision'], pdf_pages=list(pages(op, group)))])
    return None


def ladder_roles(cpu, op, flag, types):
    """Recover in-place directions only from native grid types and edge codes."""
    if op not in ROOTS or cpu not in ('FX5U', 'R04CPU', 'L04HCPU') or qualified(op, cpu) not in GX3:
        return None
    suffix = '' if ROOTS[op] in EXCHANGE else 'u' if op.endswith('_U') else 's'
    if flag == ('p' if pulse(op) else 'a') and tuple(types) == (f'A{bits(op)}{suffix}',) * len(order(op)):
        return ('read_write',) * len(order(op))


def st_roles(cpu, name, parameters=None):
    if name not in ROOTS or qualified(name, cpu) not in GX3:
        return None
    if parameters is not None and tuple(parameters.items()) != tuple((key, 'VAR_OUTPUT') for key in order(name)):
        return None
    return ('read',) + ('read_write',) * len(order(name))


def double_words(op, cpu, base):
    """Return the storage of one direct GX3 operand, preserving native long devices."""
    if op not in ROOTS or bits(op) != 32 or qualified(op, cpu) not in GX3:
        return None
    from plc.device_identity import word_value_addresses
    try:
        return word_value_addresses(base, 32, cpu)
    except ValueError:
        return None


def span_cautions(op, args, cpu):
    """A valid first address is insufficient evidence for the next word."""
    from plc.validation import parse_device_address, device_number_format, device_address_status
    from plc.device_profiles import native_word_value_bits
    if (op not in ROOTS or bits(op) != 32 or not isinstance(args, (list, tuple))
            or len(args) != len(order(op)) or not (group := qualified(op, cpu))):
        return ()
    result = []
    for i, text in enumerate(args):
        token = str(text).upper().strip()
        addr = parse_device_address(token, cpu)
        if not addr or addr[0] in ('V', 'Z') or '.' in token or native_word_value_bits(*addr, cpu) != 16:
            continue
        second = addr[0] + format(addr[1] + 1, device_number_format(addr[0], cpu))
        if device_address_status(second, cpu) != 'invalid':
            continue
        book = _publication(group)
        result.append(dict(status='unverified', code='PLC_IN_PLACE_HIGH_WORD_UNAVAILABLE',
                           fact_id=f'inplace:high_word:{op}:{i}', target=op, cpu=cpu,
                           severity='unverified', operand_index=i, operand=token,
                           dimension='constraints.operand_range',
                           message=f'{op} at {token} requires a second word. {second} is outside the {cpu} allocation.',
                           sources=[dict(manual_number=book['manual'], revision=book['revision'],
                                         pdf_pages=list(pages(op, group)))]))
    return tuple(result)
