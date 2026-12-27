# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Q/L LD forms with names also used by other families or by IEC functions.

Only literal SH-080809ENG-X forms are handled here. For example, the 'P' in
ZPOP is part of the mnemonic and ZPOPP is its edge-triggered variant.
"""
from __future__ import annotations

import re

from plc.ql_data import _slot, native_contract

_GROUPS = (
    (323, 324, 'SMOV'), (395, 397, 'SFL SFR'), (422, 424, 'SER DSER'),
    (433, 434, 'DIS'), (435, 436, 'UNI'), (441, 443, 'WTOB BTOW'),
    (452, 452, 'WSUM'), (453, 453, 'DWSUM'), (456, 458, 'CCD'),
    (508, 509, 'FDEL FINS'), (572, 575, 'EVAL'),
    (646, 647, 'LOG10'), (648, 649, 'LOG10D'),
    (666, 668, 'LIMIT DLIMIT'), (669, 671, 'BAND DBAND'), (672, 673, 'ZONE DZONE'),
    (674, 677, 'SCL DSCL'), (678, 680, 'SCL2 DSCL2'),
    (697, 698, 'HOUR'), (774, 776, 'ZPUSH ZPOP'),
)
PAGES = {op + p: tuple(range(start, end + 1)) for start, end, ops in _GROUPS
         for op in ops.split() for p in ('', 'P')}
PAGES.update(MTR=(357, 358), DUTY=(762, 763))
PULSE = {op + 'P' for _, _, ops in _GROUPS for op in ops.split()}
_SEARCH = ('SER', 'DSER')
_SCALE = ('SCL', 'DSCL', 'SCL2', 'DSCL2')
_BYTES = ('WTOB', 'BTOW')
_STACK = ('ZPUSH', 'ZPOP')
_CLOCKS = [f'SM{i}' for i in (*range(420, 425), *range(430, 435))]


def root(op):
    return op[:-1] if op in PULSE else op


def layout(op):
    base = root(op)
    width = 'dword' if base.startswith('D') else 'word'

    def scalar(name, role='read'):
        return _slot(name, role, width)

    if base in ('LIMIT', 'DLIMIT', 'BAND', 'DBAND', 'ZONE', 'DZONE'):
        return [scalar('S1'), scalar('S2'), scalar('S3'), scalar('D', 'write')]
    if base in _SEARCH:
        return [scalar('S1'), scalar('S2'), _slot('D', 'write', count=2), _slot('N')]
    if base in _SCALE:
        return [scalar('S1'), scalar('S2'), scalar('D', 'write')]
    if base in ('SFL', 'SFR'):
        return [dict(_slot('D', 'read_write'), digit_groups_max=4), _slot('N')]
    if base in ('WSUM', 'DWSUM'):
        result = _slot('D', 'write', 'dword') if base == 'WSUM' else _slot('D', 'write', count=4)
        return [scalar('S'), result, _slot('N')]
    if base in ('DIS', 'UNI', 'CCD', *_BYTES):
        return [_slot('S'), _slot('D', 'write', count=2 if base == 'CCD' else 1), _slot('N')]
    if base in ('FDEL', 'FINS'):
        return [_slot('S', 'write' if base == 'FDEL' else 'read'), _slot('D', 'read_write'), _slot('N')]
    if base == 'HOUR':
        return [_slot('S', kind='dword'), _slot('D', 'write', count=3)]
    if base in ('LOG10', 'LOG10D', 'EVAL'):
        kind, count = ('lreal', 4) if base == 'LOG10D' else ('real', 2)
        src = _slot('S', kind='string') if base == 'EVAL' else _slot('S', kind=kind, count=count)
        return [src, _slot('D', 'write', kind, count=count)]
    if base == 'DUTY':
        return [_slot('N1'), _slot('N2'), dict(_slot('D', 'write', 'bit'),
                                               device_prefixes=['SM'], allowed_devices=_CLOCKS)]
    if base == 'SMOV':
        return [_slot('S'), _slot('N1'), _slot('N2'), _slot('D', 'read_write'), _slot('N3')]
    if base in _STACK:
        return [_slot('D', 'read_write')]
    if base == 'MTR':
        return [dict(_slot('S', kind='bit'), bit_count=16, device_prefixes=['X']),
                dict(_slot('D1', 'write', 'bit'), device_prefixes=['Y']),
                _slot('D2', 'write', 'bit'), _slot('N')]
    raise KeyError(op)


def contracts(source):
    from plc.gx2_scan_facts import _QL
    from plc.native_scope import native_exclusion
    for op, pages in PAGES.items():
        # Keep the separate device tables and the Q00J structured contract.
        if op in ('BANDP', 'DBAND', 'DBANDP', 'BTOW', 'BTOWP'):
            continue
        cpus = sorted(cpu for cpu in _QL if '/' not in cpu and not native_exclusion(op, cpu)
                      and not (cpu == 'Q00J' and op == 'DUTY'))
        extra = ('device_classes',) if root(op) == 'EVAL' else ()
        yield native_contract(op, layout(op), cpus, op in PULSE, source, pages, extra)


def matches(spec, op, model):
    if op not in PAGES or spec is None or not spec.supports_cpu(model):
        return False
    from plc.gx2_scan_facts import _QL
    return (model in _QL and {'operand_order', 'operand_types', 'operand_roles'} <= set(spec.verified_fields)
            and any(s.get('manual') == 'SH080809ENG' and s.get('revision') == 'X'
                    and s.get('pdf_page') == PAGES[op][0] for s in spec.contract_sources))


def _packed(name):
    """One byte in the low half of the last word still occupies the whole word."""
    tp = dict(kind='int', bits=64, signed=True)
    return dict(op='div', type=tp, args=[
        dict(op='add', type=tp, args=[dict(op='parameter', name=name, type=tp),
                                      dict(op='constant', type=tp, value=1)]),
        dict(op='constant', type=tp, value=2)])


def parameters(spec, op, args, model):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return None
    base = root(op)
    name = spec.native_operand_order
    result = [[] for _ in args]

    def span(i, count):
        result[i].append(dict(name=name[i], word_device_layout=dict(
            word_count=count, device_unit_bits=16, single_scalar=False)))

    if base in _SEARCH:
        span(1, '2*N' if base == 'DSER' else 'N')
        span(2, 2)
    elif base in _BYTES:
        packed = int(base == 'BTOW')
        span(packed, _packed(name[2]))
        span(1 - packed, name[2])
    elif base in ('WSUM', 'DWSUM', 'CCD'):
        span(0, '2*N' if base == 'DWSUM' else 'N')
    elif base in ('DIS', 'UNI'):
        span(int(base == 'DIS'), name[2])
    elif base in _STACK:
        # The storage envelope includes the header and reserved words,
        # while only the active frame is transferred to or from Z.
        _, stride = stack_layout(model)
        tp = dict(kind='int', bits=32, signed=False)
        one = dict(op='constant', type=tp, value=1)
        depth = dict(op='state', type=tp, name='save_count_before')
        if base == 'ZPUSH':
            depth = dict(op='add', type=tp, args=[depth, one])
        extent = dict(op='mul', type=tp, args=[dict(op='constant', type=tp, value=stride), depth])
        span(0, dict(op='add', type=tp, args=[one, extent]))
    elif base == 'MTR':
        for i, bits in enumerate((16, 'N', '16*N')):
            result[i].append(dict(name=name[i], occupied_bit_count=bits))
    for i, slot in enumerate(spec.operands):
        if slot.word_count > 1 and not result[i]:
            span(i, slot.word_count)
    if base == 'EVAL':
        # X p.572: S accepts either a character constant or the *head*
        # of a string in local word storage. Only D admits J and (on
        # Universal Q and L) Zn. The J models have no file registers.
        from plc.gx2_scan_facts import _QU, _L
        words = ['C', 'D', 'SD', 'ST', 'SW', 'T', 'W']
        if model not in ('Q00J', 'Q00UJ'):
            words.extend(['R', 'ZR'])
        result[0].append(dict(name=name[0], type='STRING', passing='device_reference', direction='input',
                              range=dict(device_prefixes=words, address_forms=[], literal_prefixes=['$'])))
        result[1][0].update(type='REAL', passing='device_reference', direction='output',
                            range=dict(device_prefixes=words + (['Z'] if model in _QU or model in _L else []),
                                       address_forms=['link_direct'], literal_prefixes=[]))
    return result


def stack_layout(model):
    from plc.gx2_scan_facts import _BASIC, _QH
    # (register count, stride per nesting level including reserved words).
    return (10, 15) if model in _BASIC else (16, 18) if model in _QH else (20, 20)


def state_access(spec, op, args, model, reads, writes, unresolved):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return
    base = root(op)
    if base in _SEARCH:
        reads.add('SM702')
    elif base == 'SMOV':
        reads.add('SM719')
    elif base == 'CCD':
        reads.add('SM772')
    elif base in ('SFL', 'SFR'):
        writes.add('SM700')
    elif base in _SCALE:
        reads.add('SM750')
    elif base in _STACK:
        count, stride = stack_layout(model)
        target = reads if base == 'ZPUSH' else writes
        target.update(f'Z{i}' for i in range(count))

    if unresolved is None:
        return

    def tail(i, access, needs, **extra):
        unresolved.append(dict(operand_index=i, head=str(args[i]), access=access, unit='words',
                               requires=needs, **extra))

    if base in _STACK:
        for region in unresolved:
            if region.get('operand_index') == 0 and region.get('unit') == 'words':
                region.update(frame_access='write' if base == 'ZPUSH' else 'read', payload_words=count,
                              stride_words=stride, depth_delta=1 if base == 'ZPUSH' else -1)
    elif base in _SCALE:
        width = 2 if base.startswith('D') else 1
        tail(1, 'read', ['coordinate_count_at_head'], header_words=width, words_per_pair=2 * width,
             coordinate_order='all_x_then_all_y' if base.endswith('2') else 'paired_xy')
    elif base in ('FINS', 'FDEL'):
        tail(1, 'read_write', ['table_count_at_head', 'position_in_table'], position=args[2],
             size_delta=1 if base == 'FINS' else -1)
    elif base == 'EVAL' and not str(args[0]).startswith(('"', "'")):
        tail(0, 'read', ['string_length'])


def applicable(op, args, model):
    if op not in PAGES or not isinstance(args, (list, tuple)):
        return False
    from plc.gx2_scan_facts import _QL
    from plc.native_scope import native_exclusion
    return model in _QL and len(args) == len(layout(op)) and not native_exclusion(op, model)


def no_operation(op, args, model):
    from plc.fx_tables import _number
    if not applicable(op, args, model):
        return False
    base = root(op)
    n = _number(args[-1])
    if base in _SEARCH:
        return n is not None and (n <= 0 or 32768 <= n <= 65535)
    if base in ('DIS', 'UNI', *_BYTES):
        return n == 0
    if base == 'MTR':
        if n is not None and not 2 <= n <= 8:
            return True
        from plc.validation import parse_device_address
        for arg in args[:3]:
            point = parse_device_address(str(arg), model)
            if point is not None and point[1] % 16:
                return True
    return False


def operand_issue(op, args, model):
    if not applicable(op, args, model):
        return None
    from plc.fx_tables import _number

    def issue(i, message):
        return dict(code='QL_DATA_OPERAND', severity='error', message=f'{op} on {model}: {message}',
                    dimension='constraints.operand_range', operand_index=i, operand=args[i],
                    sources=[dict(manual_number='SH080809ENG', revision='X', pdf_pages=list(PAGES[op]))])

    base = root(op)
    if base == 'DUTY':
        for i, token in enumerate(args[:2]):
            value = _number(token)
            if value is not None and not 0 <= value <= 32767:
                return issue(i, 'scan counts are nonnegative 16-bit BIN values')
        dest = str(args[2]).upper()
        if re.fullmatch(r'[A-Z]+\d+', dest) and dest not in _CLOCKS:
            return issue(2, 'user clocks are SM420..SM424 and SM430..SM434')
    elif base == 'MTR':
        from plc.validation import parse_device_address
        for i, prefix in enumerate(('X', 'Y')):
            point = parse_device_address(str(args[i]), model)
            if point is not None and point[0] != prefix:
                return issue(i, f'the matrix requires a physical {prefix} device')
        # Alignment and row counts inhibit the instruction. Do not report
        # those as operation error 4101, which refers to the X/Y classes.
    elif base == 'HOUR':
        seconds = _number(args[0])
        if seconds is not None and not 0 <= seconds <= 86399:
            return issue(0, 'seconds of the day must be in 0..86399')
    elif base in ('DIS', 'UNI', 'CCD', 'FDEL', 'FINS'):
        n = _number(args[2])
        if n is None:
            return None
        if base in ('DIS', 'UNI') and not 0 <= n <= 4:
            return issue(2, 'use one to four digits, or zero to skip')
        if base == 'CCD' and not 1 <= n <= 256:
            return issue(2, 'check code block length must be in 1..256')
        if base in ('FDEL', 'FINS') and n == 0:
            return issue(2, 'table positions start at 1')
    return None
