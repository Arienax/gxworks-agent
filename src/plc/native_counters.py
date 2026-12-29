# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Physical operands of Mitsubishi special counters and high-speed transfers.

These are possible software device accesses. A hardware interrupt, measured
pulse width or table comparison cannot be inferred from the current scan.
"""

import re
from collections.abc import Mapping

from plc.native_storage import _families, _publication

UP_DOWN = frozenset(('UDCNT1', 'UDCNT2'))
MEASURE = frozenset(('ICPLSRD1', 'ICPLSRD1P', 'ICPLSRD2', 'ICPLSRD2P'))
MOVE = frozenset(('DHCMOV', 'DHCMOVP'))
FORMS = UP_DOWN | MEASURE | MOVE | {'DHSCT'}
_PHASES = {'ql': ((338, 339), (340, 341)), 'iqr': ((1035, 1036, 1037), (1038, 1039)),
           'lh': ((957, 958), (959, 960)), 'mx_r': ((987, 988), (989, 990)),
           'mx_f': ((998, 999), (1000, 1001))}
_TRANSFER = {'fx3': (598, 599, 600, 601), 'iqf': (1015, 1016, 1017), 'mx_f': (1159, 1160)}
_L_BOOK = dict(manual_id='sh080892engj', manual='SH080892ENG', revision='J',
               url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/sh080892eng/sh080892engj.pdf')


def pages(op, family):
    if op in UP_DOWN and family in _PHASES:
        return _PHASES[family][op == 'UDCNT2']
    if op in MEASURE and family == 'ql':
        return 235, 256, 272
    if op == 'DHSCT' and family == 'fx3':
        return 711, 712, 713, 714, 715
    if op in MOVE and not (family == 'fx3' and op.endswith('P')):
        return _TRANSFER.get(family)


def qualified(op, cpu):
    if op not in FORMS or not (group := _families().get(cpu)) or not pages(op, group):
        return None
    if op in MEASURE:
        from plc.gx2_scan_facts import _L
        return group if cpu in _L else None
    if group == 'fx3' and cpu not in {'FX3U', 'FX3UC'}:
        return None
    from plc.native_scope import native_exclusion
    return None if native_exclusion(op, cpu) else group


def layout(op, group):
    from plc.ql_data import _slot
    if op in UP_DOWN:
        x = _slot('S' if group == 'ql' else 'S1', kind='bit')
        return [dict(x, bit_count=2), _slot('D', 'read_write'), _slot('n' if group == 'ql' else 'S2')]
    if op in MEASURE:
        return [_slot('D', 'write', 'dword')]
    if op == 'DHSCT':
        return [_slot('S1'), _slot('m'), _slot('S2', kind='dword'), dict(_slot('D', 'write', 'bit'), bit_count=1),
                _slot('n')]
    # A transfer can have an additional clear write. Only the selected
    # form and device determine the width, never the leading D on its own.
    kind = 'dword' if group == 'fx3' else 'word'
    return [_slot('S', 'read', kind), _slot('D', 'write', kind), _slot('n')]


def contracts(manuals):
    from plc.ql_data import native_contract
    for op in sorted(FORMS):
        for group in sorted(set(_families().values())):
            if not (refs := pages(op, group)):
                continue
            cpus = sorted(m for m, g in _families().items() if g == group and qualified(op, m))
            if cpus:
                book = _L_BOOK if op in MEASURE else manuals[group]
                yield native_contract(op, layout(op, group), cpus, op.endswith('P'), book, list(refs))


def matches(spec, op, cpu):
    if (op not in FORMS or spec is None or not (group := qualified(op, cpu))
            or not spec.supports_cpu(cpu) or not {'operand_order', 'operand_roles', 'operand_types'} <=
            set(spec.verified_fields)):
        return None
    book = _L_BOOK if op in MEASURE else _publication(group)
    if any(source.get('manual') == book['manual'] and source.get('revision') == book['revision']
           and source.get('pdf_page') in pages(op, group) for source in spec.contract_sources):
        return group


def _count(raw, maximum):
    from plc.fx_tables import _number
    n = _number(raw)
    return n if n is not None and 1 <= n <= maximum else None


def _region(token, cpu, position, access, count, *, bits=False, numeric=False):
    from plc.device_identity import word_value_addresses
    from plc.validation import parse_device_address, parse_indexed_device_address, device_number_format
    head = str(token).strip().upper()
    indexed = parse_indexed_device_address(head, cpu)
    actual = indexed['base_text'] if indexed else head
    base = parse_device_address(actual, cpu)
    if base is None:
        return None
    region = dict(operand_index=position, head=head, unit='bits' if bits else 'words', access=access,
                  dependencies=[indexed['index_text']] if indexed else [])
    if count is None:
        return dict(region, count={'from_operand': position + 1}, requires=['counter_span_unresolved'])
    if numeric:
        try:
            cells = word_value_addresses(actual, count * 16, cpu)
        except ValueError:
            cells = ()
    else:
        prefix, first = base
        fmt = device_number_format(prefix, cpu)
        cells = [prefix + format(first + n, fmt) for n in range(count)] if '.' not in actual else [actual]
    if not cells or not all(parse_device_address(addr, cpu) for addr in cells):
        return dict(region, count=count, requires=['storage_region_exceeds_device_range'])
    region.update(count=len(cells), resolved_count=len(cells))
    if indexed:
        return dict(region, requires=['indexed_effective_address'])
    return dict(region, addresses=list(cells))


def regions(spec, op, args, cpu, state=None):
    if not (group := matches(spec, op, cpu)) or len(args) != len(spec.operands):
        return []
    if op in UP_DOWN:
        # One signed 16-bit present value plus its associated contact. The
        # second input is a direction selector (1) or the other phase (2).
        parts = [_region(args[0], cpu, 0, 'read', 2, bits=True),
                 _region(args[1], cpu, 1, 'read_write', 1)]
        if parts[1]:
            parts[1]['counter_contact'] = True
    elif op in MEASURE:
        parts = [_region(args[0], cpu, 0, 'write', 2)]
    elif op == 'DHSCT':
        m = _count(args[1], 128)
        parts = [_region(args[0], cpu, 0, 'read', 3 * m if m else None),
                 _region(args[2], cpu, 2, 'read', 2, numeric=True),
                 _region(args[3], cpu, 3, 'write', _count(args[4], 16), bits=True)]
    else:
        parts = _transfer(args, cpu, group, state)
    return [p for p in parts if p]


def _transfer(args, cpu, group, state):
    from plc.fx_tables import _number
    from plc.validation import is_bit_device
    s, d, n = (str(a).upper().strip() for a in args)
    clear = _number(n)
    if clear is None and isinstance(state, Mapping) and type(state.get(n)) is int:
        clear = state[n]
    if group == 'fx3':
        # D8099 zero extends. C235..255 are single 32-bit values.
        src = _region(s, cpu, 0, 'read', 1 if s == 'D8099' else 2, numeric=True)
        dst = _region(d, cpu, 1, 'write', 2)
    else:
        def span(token, pos, role):
            bit = is_bit_device(token, cpu) and not re.fullmatch(r'L?(?:ST|T|C)\d+', token)
            return _region(token, cpu, pos, role, 1 if bit else 2, bits=bit, numeric=not bit)
        src, dst = span(s, 0, 'read'), span(d, 1, 'write')
    if src and clear != 0:
        if group == 'iqf':
            # AC p.1016 only clears the current-value SD or a compatible
            # high-speed LC. Configuration is not known from an address.
            if not s.startswith(('SD', 'LC')):
                return src, dst
            src['requires'] = [*src.get('requires', ()), 'high_speed_counter_current_value']
        if clear != 1:
            src['requires'] = [*src.get('requires', ()), 'clear_flag']
        src['access'] = 'read_write'
    return src, dst

def st_roles(cpu, op, signature=None):
    """S1, S2, D in ST. The ladder order is S1, D, S2."""
    if op not in UP_DOWN | MOVE or _families().get(cpu) not in ('iqr', 'mx_r', 'mx_f', 'lh', 'iqf'):
        return None
    if not qualified(op, cpu):
        return None
    a, b = ('S1', 'S2') if op in UP_DOWN else ('S', 'N')
    if signature not in (None, {a: 'VAR_INPUT', b: 'VAR_INPUT', 'D': 'VAR_OUTPUT'}):
        return None
    return 'read', 'read', 'read', ('read_write' if op in UP_DOWN else 'write')


def input_pair(cpu, address):
    if not re.fullmatch(r'X[0-9A-F]+', address):
        return None
    region = _region(address, cpu, 0, 'read', 2, bits=True)
    return region.get('addresses') if region else None


def may_clear(cpu, source, flag):
    """Only an explicit 0 rules out a write to a clearable source."""
    group = _families().get(cpu)
    if group == 'iqf' and not source.startswith(('LC', 'SD')):
        return False
    return group in {'iqf', 'mx_f'} and flag not in ('0', 'K0', 'H0', '16#0', 'WORD#0', 'UINT#0')


def operand_issue(op, args, cpu):
    if (op not in FORMS or not isinstance(args, (tuple, list))
            or not (group := qualified(op, cpu)) or len(args) != len(layout(op, group))):
        return None
    from plc.fx_tables import _number
    from plc.validation import parse_device_address, parse_indexed_device_address
    text = [str(a).strip().upper() for a in args]
    book = _L_BOOK if op in MEASURE else _publication(group)

    def issue(index, reason):
        return dict(code='PLC_COUNTER_OPERAND', severity='error', operand_index=index, operand=text[index],
                    dimension='constraints.operand_range', message=f'{op} on {cpu}: {reason}',
                    sources=[dict(manual_number=book['manual'], revision=book['revision'],
                                  pdf_pages=list(pages(op, group)))])

    def area(i, count, *, bits=False):
        if not count or parse_indexed_device_address(text[i], cpu):
            return None
        part = _region(text[i], cpu, i, 'read', count, bits=bits)
        if part and part.get('requires'):
            return issue(i, f'{count} consecutive device points exceed the device range')

    def counter(i):
        raw = parse_indexed_device_address(text[i], cpu)
        head = raw['base_text'] if raw else text[i]
        match = re.fullmatch('C([0-9]{1,8})', head)
        return match and (raw or 235 <= int(match[1]) <= 255)

    if op in UP_DOWN:
        for i, prefix, detail in ((0, 'X', 'the first of two adjacent inputs'), (1, 'C', 'the counter')):
            token = text[i]
            if (parse_device_address(token, cpu) or _number(token) is not None) and not re.fullmatch(
                    prefix + ('[0-9A-F]+' if prefix == 'X' else '[0-9]+'), token):
                return issue(i, f'{detail} must be a {prefix} device')
        n = _number(text[2])
        if n is not None and not -32768 <= n <= (65535 if text[2].startswith('H') else 32767):
            return issue(2, 'preset requires a signed 16-bit value')
        return area(0, 2, bits=True)
    if op in MEASURE:
        return area(0, 2)
    if op == 'DHSCT':
        for pos, maxval in ((1, 128), (4, 16)):
            if not _count(text[pos], maxval):
                return issue(pos, f'count requires a constant from 1 to {maxval}')
        if not counter(2):
            return issue(2, 'the high-speed counter must resolve to C235 through C255')
        for i, allowed in ((0, ('D', 'R')), (3, ('Y', 'M', 'S'))):
            item = parse_device_address(text[i], cpu)
            if item and (item[0] not in allowed or '.' in text[i]):
                return issue(i, 'head device must be one of ' + ', '.join(allowed))
        if re.fullmatch(r'Y[0-7]+', text[3]) and not text[3].endswith('0'):
            return issue(3, 'Y output must start on an octal byte boundary')
        return area(0, 3 * _number(text[1])) or area(3, _number(text[4]), bits=True)
    flag = _number(text[2])
    if (flag is not None or group == 'fx3') and flag not in (0, 1):
        return issue(2, 'clear flag must be 0 or 1' + (' (K/H constant)' if group == 'fx3' else ''))
    if group == 'fx3':
        if not (counter(0) or text[0] in ('D8099', 'D8398')):
            return issue(0, 'expected C235 to C255, D8099 or D8398')
        if parse_indexed_device_address(text[0], cpu) or parse_indexed_device_address(text[1], cpu):
            return issue(0 if parse_indexed_device_address(text[0], cpu) else 1, 'no index modification')
        if not re.fullmatch(r'[DR][0-9]+', text[1]):
            return issue(1, 'expected the first of two D or R words')
        return area(1, 2)
    return None
