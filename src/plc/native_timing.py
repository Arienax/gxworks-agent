# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Native timers, ramp, shortest-path control and matrix I/O.

A device named in a function block input may stand for a timer that
the instruction updates. Named output regions can include control bits.
"""

import re

from plc.native_storage import _family, _families, _publication
from plc.ql_data import _slot, _mixed, native_contract

_COLUMNS = ('ANS', 'STMR', 'ROTC', 'RAMP', 'RAMPF', 'RAMPQ', 'MTR', 'HOUR', 'DHOUR', 'DUTY')
_BOOKS = {
    'fx0':  (0, 0, 0, 218, 0, 0, 0, 0, 0, 0),
    'fxu':  (173, 198, 201, 199, 0, 0, 180, 0, 0, 0),
    'fx1n': (0, 0, 0, 213, 0, 0, 190, 301, 301, 0),
    'fx2n': (181, 211, 215, 213, 0, 0, 190, 301, 301, 0),
    'fx3':  (334, 411, 417, 415, 0, 0, 348, 580, 580, 592),
    'iqf':  (155, 778, 782, 0, 785, 0, 829, 0, 0, 929),
    'iqr':  (0, 1042, 1051, 0, 0, 1054, 1057, 0, 0, 1138),
    'lh':   (0, 963, 971, 0, 0, 974, 976, 0, 0, 1054),
    'mx_r': (0, 993, 0, 0, 0, 0, 0, 0, 0, 1027),
    'mx_f': (0, 1004, 0, 0, 0, 0, 0, 0, 0, 1038),
}
_WIDE = ('iqr', 'lh', 'mx_r', 'mx_f')
_MODE = ('FXU', 'FX2C', 'FX2N', 'FX2NC', 'FX3U', 'FX3UC')


def _pages(family, op, page):
    if family in ('fxu', 'fx1n', 'fx2n'):
        n = 2 if op in ('RAMP', 'ROTC') else 1
    elif family == 'fx0':
        n = 1
    elif op == 'MTR':
        n = 4 if family == 'iqf' else 2 if family == 'fx3' else 3
    else:
        n = 3 if op in ('ROTC', 'RAMPF') or (op == 'DUTY' and family == 'iqf') else 2
    return tuple(range(page, page + n))


PAGES = {(op, family): _pages(family, op, page) for family, pages in _BOOKS.items()
         for op, page in zip(_COLUMNS, pages) if page}
for _group, _p in {'fxu': 198, 'fx2n': 210, 'fx3': 409, 'ql': 342, 'iqf': 775,
                   'iqr': 1040, 'lh': 961, 'mx_r': 991, 'mx_f': 1002}.items():
    PAGES['TTMR', _group] = tuple(range(_p, _p + (1 if _group in ('fxu', 'fx2n') else 3 if _group == 'iqf' else 2)))
for _group, _p in {'iqf': 932, 'iqr': 1142, 'lh': 1058, 'ql': 703}.items():
    for _op in ('HOURM', 'DHOURM'):
        _start = _p + (1 if _group == 'ql' else 2) * int(_op == 'DHOURM')
        PAGES[_op, _group] = (_start,) if _group == 'ql' else (_start, _start + 1)
_NAMES = {op for op, _ in PAGES}
_METERS = ('HOUR', 'DHOUR', 'HOURM', 'DHOURM')


def _clocks(family):
    starts = {'fx3': (8330,), 'iqf': (420, 8330)}.get(family, (420,))
    return [('M' if family == 'fx3' else 'SM') + str(i) for start in starts for i in range(start, start + 5)]


def layout(op, family):
    if op in ('ANS', 'STMR'):
        s, n = ('S1', 'S2') if op == 'STMR' and not family.startswith('fx') else ('S', 'M' if family == 'fx3' else 'N')
        return [dict(_slot(s, 'read_write'), device_prefixes=['T']), _slot(n), _slot('D', 'write', 'bit')]
    if op == 'ROTC':
        n = 'M' if family.startswith('fx') else 'N'
        return [_slot('S', 'read_write', count=3), _slot(n + '1'), _slot(n + '2'), _slot('D', 'read_write', 'bit')]
    if op in ('RAMP', 'RAMPF'):
        return [_slot('S1'), _slot('S2'), _slot('D', 'read_write', count=2), _slot('N')]
    if op == 'RAMPQ':
        return [_slot('S1'), _slot('S2'), dict(_slot('D1', 'read_write', count=2), digit_groups_max=8),
                _slot('N'), _slot('D2', 'read_write', 'bit')]
    if op == 'MTR':
        return [dict(_slot('S', kind='bit'), device_prefixes=['X'], bit_count=16 if family in _WIDE else 8),
                dict(_slot('D1', 'write', 'bit'), device_prefixes=['Y']), _slot('D2', 'write', 'bit'), _slot('N')]
    if op in _METERS:
        double = op.startswith('D')
        return [_slot('S', kind='dword' if double else 'word'),
                _slot('D1', 'read_write', count=3 if double else 2), _slot('D2', 'write', 'bit')]
    if op == 'TTMR':
        return [_slot('D', 'write', count=2), _slot('N' if family.startswith('fx') else 'S')]
    if op == 'DUTY':
        return [_slot('N1'), _slot('N2'), dict(_slot('D', 'write', 'bit'),
                device_prefixes=['M' if family == 'fx3' else 'SM'], allowed_devices=_clocks(family))]
    raise KeyError(op)


def contracts(manuals):
    from plc.native_scope import native_exclusion
    for (op, family), pages in PAGES.items():
        if op == 'TTMR' and family in ('fx3', 'ql'):
            continue
        if op == 'DHOUR' or (family == 'fx3' and op in ('RAMP', 'ROTC', 'ANS', 'STMR')):
            continue  # Individual contracts also record device classes.
        cpus = sorted(m for m, key in _families().items() if key == family and not native_exclusion(op, m))
        if cpus:
            yield native_contract(op, layout(op, family), cpus, False, manuals[family], pages)


def _qualified(op, model):
    if op not in _NAMES or not model or (family := _family(model)) is None or (op, family) not in PAGES:
        return None
    from plc.native_scope import native_exclusion
    return family if not native_exclusion(op, model) else None


def matches(spec, op, model):
    if not (family := _qualified(op, model)) or not spec or not spec.supports_cpu(model):
        return False
    if not {'operand_types', 'operand_roles', 'operand_order'} <= set(spec.verified_fields):
        return False
    source = _publication(family)
    if op == 'DHOUR':
        return any(s.get('manual') == 'JY997D34701' and s.get('revision') == 'M'
                   and s.get('pdf_page') == 565 for s in spec.contract_sources)
    return any(s.get('manual') == source['manual'] and s.get('revision') == source['revision']
               and s.get('pdf_page') in PAGES[op, family] for s in spec.contract_sources)


def parameters(spec, op, args, model):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return None
    names, family = spec.native_operand_order, _family(model)
    result = [[] for _ in args]
    if op == 'TTMR':
        result[0].append(_mixed(names[0], False, ['write', 'read_write']))
    elif op == 'STMR':
        result[2].append(dict(name=names[2], occupied_bit_count=4))
    elif op == 'MTR':
        width = 16 if family in _WIDE else 8
        for i, bits in enumerate((width, names[3], f'{width}*{names[3]}')):
            result[i].append(dict(name=names[i], occupied_bit_count=bits))
    elif op == 'ROTC':
        result[0].append(_mixed(names[0], False, ['read_write', 'read', 'read']))
        result[3].append(_mixed(names[3], True, ['read'] * 3 + ['write'] * 5))
    elif op in ('RAMP', 'RAMPF', 'RAMPQ', *_METERS):
        pos = 1 if op in _METERS else 2
        result[pos].append(dict(name=names[pos], word_device_layout=dict(
            word_count=3 if op in ('DHOUR', 'DHOURM') else 2, device_unit_bits=16, single_scalar=False)))
        if op == 'RAMPQ':
            result[4].append(_mixed(names[4], True, ['write', 'read']))
    return result


def state_access(spec, op, args, model, reads, writes):
    if not matches(spec, op, model) or len(spec.operands) != len(args):
        return
    family = _family(model)
    if op in ('MTR', 'RAMP', 'RAMPF') and family not in _WIDE:
        prefix = 'SM' if family == 'iqf' else 'M'
        writes.add(prefix + '8029')
        if op == 'RAMPF' or (op == 'RAMP' and model in _MODE):
            reads.add(prefix + '8026')
    if op == 'DUTY' and family in ('fx3', 'iqf'):
        clocks = _clocks(family)
        token = str(args[2]).upper()
        if token in clocks:
            i = clocks.index(token) % 5
            word = ('D' if family == 'fx3' else 'SD') + str(8330 + i)
            reads.add(word)
            writes.add(word)
            if family == 'iqf':
                writes.update((clocks[i], clocks[i + 5]))


def no_operation(op, args, model):
    if op not in ('RAMPQ', 'STMR', 'MTR', 'TTMR') or not isinstance(args, (list, tuple)):
        return False
    family = _qualified(op, model)
    if op == 'TTMR' and family in (*_WIDE, 'ql') and len(args) == 2:
        from plc.fx_tables import _number
        n = _number(args[1])
        return n is not None and not 0 <= n <= 2
    if family not in _WIDE or len(args) != len(layout(op, family)):
        return False
    from plc.fx_tables import _number
    if op == 'STMR':
        n = _number(args[1])
        return n is not None and not 0 <= n <= 32767
    n = _number(args[3])
    if op == 'RAMPQ':
        return n is not None and not 1 <= n <= 32767
    from plc.validation import parse_device_address
    return (n is not None and not 2 <= n <= 8 or any(
        p and p[1] % 16 for a in args[:3] if (p := parse_device_address(str(a), model))))


def operand_issue(op, args, model):
    if not isinstance(args, (list, tuple)) or not (family := _qualified(op, model)) or len(args) != len(layout(op, family)):
        return None
    from plc.fx_tables import _number
    from plc.validation import parse_device_address

    def issue(i, reason):
        source = _publication(family)
        return dict(code='NATIVE_TIMING_OPERAND', severity='error', message=f'{op} on {model}: {reason}',
                    dimension='constraints.operand_range', operand_index=i, operand=args[i],
                    sources=[dict(manual_number=source['manual'], revision=source['revision'],
                                  pdf_pages=list(PAGES[op, family]))])

    if op == 'TTMR':
        n = _number(args[1])
        if family not in (*_WIDE, 'ql') and n is not None and not 0 <= n <= 2:
            return issue(1, 'multiplier selector is 0, 1 or 2')
    elif op in ('ANS', 'STMR'):
        timer = parse_device_address(str(args[0]), model)
        if timer is not None and (timer[0] != 'T' or family.startswith('fx') and timer[1] > 199):
            return issue(0, 'expected T0..T199' if family.startswith('fx') else 'expected a T timer')
        n = _number(args[1])
        if family not in _WIDE and n is not None and not 1 <= n <= 32767:
            return issue(1, 'the timer setting must be in 1..32767')
        if op == 'ANS':
            d = parse_device_address(str(args[2]), model)
            if d and family == 'iqf' and d[0] != 'F':
                return issue(2, 'the annunciator is an F device')
            if d and family != 'iqf' and not (d[0] == 'S' and 900 <= d[1] <= 999):
                return issue(2, 'the annunciator is S900..S999')
    elif op in ('RAMP', 'RAMPF'):
        n = _number(args[3])
        if n is not None and not 1 <= n <= 32767:
            return issue(3, 'the transfer takes 1..32767 scans')
    elif op == 'RAMPQ':
        if (g := re.fullmatch(r'K([1-8])[A-Z].*', str(args[2]), re.I)) and g[1] != '8':
            return issue(2, 'the digit-specified work area must be K8')
    elif op == 'ROTC' and family != 'fx3':
        n1, n2 = map(_number, args[1:3])
        high = 65535 if family in _WIDE else 32767
        if n1 is not None and not 2 <= n1 <= high:
            return issue(1, f'the division count must be in 2..{high}')
        if n2 is not None and (not 0 <= n2 <= high or n1 is not None and n2 > n1 - int(family in _WIDE)):
            return issue(2, 'the slow-speed section count is outside its allowed range')
    elif op == 'DUTY':
        high = 65535 if family in _WIDE else 32767
        for i, a in enumerate(args[:2]):
            n = _number(a)
            if n is not None and not 0 <= n <= high:
                return issue(i, f'the scan count must be in 0..{high}')
        output = str(args[2]).upper()
        if re.fullmatch(r'[A-Z]+[0-9]+', output) and output not in _clocks(family):
            return issue(2, 'the clock must be one of ' + ', '.join(_clocks(family)))
    elif op == 'MTR':
        pts = [parse_device_address(str(a), model) for a in args[:3]]
        for i, p in enumerate(pts):
            if not p:
                continue
            if i < 2 and p[0] != ('X', 'Y')[i]:
                return issue(i, 'expected a physical ' + ('X', 'Y')[i] + ' device')
            if family not in _WIDE and str(args[i])[-1] != '0':
                return issue(i, 'the matrix head device number must end in 0')
        n = _number(args[3])
        if family not in _WIDE and n is not None:
            if not 2 <= n <= 8:
                return issue(3, 'the matrix requires 2..8 columns')
            if pts[1] and pts[2] and pts[2][0] == 'Y' and pts[2][1] < pts[1][1] + n and pts[1][1] < pts[2][1] + 8*n:
                return issue(2, 'the output selector overlaps the matrix data')
    return None
