# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""FIFO, last-out and table edits, including their externally maintained counts.

The serialized ST S pin is a VAR_INPUT even for FDEL. The removed value
is written there, and the count at D is both read and modified.
"""
from collections.abc import Mapping

from plc.native_storage import _families, _publication

_FX = ('SFRD', 'POP', 'SFWR', 'FINS', 'FDEL')
_OTHER = ('FIFR', 'FPOP', 'FIFW', 'FINS', 'FDEL')
ROOTS = {base + p: base for base in _FX + _OTHER for p in ('', 'P')}
GX3 = {'iqf', 'iqr', 'lh', 'mx_r', 'mx_f'}
_OLD = {'fxu': 165, 'fx1n': 171, 'fx2n': 171}
_FIRST = {'iqr': 631, 'lh': 593, 'mx_r': 601, 'mx_f': 607}
_FX3 = ((315, 316), (647, 648), (312, 313, 314), (645, 646), (643, 644))
_FX5 = ((474, 475, 476), (477, 478, 479), (480, 481), (482, 483), (484, 485))


def pages(op, group):
    base = ROOTS.get(op)
    if group in _OLD and base in ('SFWR', 'SFRD'):
        return (_OLD[group] + (base == 'SFRD'),)
    if group in ('fx3', 'iqf') and base in _FX:
        return (_FX3 if group == 'fx3' else _FX5)[_FX.index(base)]
    if base not in _OTHER:
        return None
    if group == 'ql':
        first = (504, 506, 502, 508, 508)[_OTHER.index(base)]
    elif group in _FIRST:
        first = _FIRST[group] + 2 * _OTHER.index(base)
    else:
        return None
    return first, first + 1


def qualified(op, cpu):
    if op not in ROOTS or not (group := _families().get(cpu)) or not pages(op, group):
        return None
    from plc.native_scope import native_exclusion
    return None if native_exclusion(op, cpu) else group


def roles(op):
    base = ROOTS[op]
    if base in ('POP', 'SFRD'):
        return ('read_write', 'write', 'read')
    data = 'read' if base in ('FIFW', 'SFWR', 'FINS') else 'write'
    return (data, 'read_write') + (('read',) if base in ('SFWR', 'FDEL', 'FINS') else ())


def layout(op):
    from plc.ql_data import _slot
    return [_slot(name, access) for name, access in zip(('S', 'D', 'n'), roles(op))]


def contracts(manuals):
    from plc.ql_data import native_contract
    for op, base in sorted(ROOTS.items()):
        for family in sorted(set(_families().values())):
            if family == 'ql' and base in ('FINS', 'FDEL'):
                continue  # SH-080809ENG-X pp. 508–509 are registered by ql_operations.
            if refs := pages(op, family):
                cpus = sorted(m for m, g in _families().items() if g == family and qualified(op, m))
                if cpus:
                    yield native_contract(op, layout(op), cpus, op != base, manuals[family], list(refs))


def matches(spec, op, args, cpu):
    if (op not in ROOTS or not spec or len(args) != len(roles(op)) or not (group := qualified(op, cpu))
            or not spec.supports_cpu(cpu) or not {'operand_roles', 'operand_types', 'operand_order'}
            <= set(spec.verified_fields)):
        return None
    book = _publication(group)
    if any(s.get('manual') == book['manual'] and s.get('revision') == book['revision']
           and s.get('pdf_page') in pages(op, group) for s in spec.contract_sources):
        return group


def st_roles(cpu, op, parameters=None):
    if op not in ROOTS or qualified(op, cpu) not in GX3:
        return None
    src, dst, *n = roles(op)
    pins = {'S': 'VAR_INPUT'}
    if n:
        pins['N'] = 'VAR_INPUT'
    pins['D'] = 'VAR_OUTPUT'
    if parameters is not None and tuple(parameters.items()) != tuple(pins.items()):
        return None
    return ('read', src, *n, dst)


def ladder_roles(cpu, op, flag, types):
    # GX Works3 1.130, re-saved native instruction records. A different
    # flag or type sequence must not inherit directions by name alone.
    if (op in ROOTS and cpu in ('FX5U', 'R04CPU', 'L04HCPU') and qualified(op, cpu) in GX3
            and flag == ('a' if op == ROOTS[op] else 'p') and tuple(types) == ('A16',) * len(roles(op))):
        return roles(op)


def flag_writes(spec, op, args, cpu):
    if not (group := matches(spec, op, args, cpu)):
        return ()
    base = ROOTS[op]
    if group in (*_OLD, 'fx3'):
        if base in ('SFRD', 'POP'):
            return ('M8020',)
        if base == 'SFWR':
            return ('M8022',)
    elif group == 'iqf' and base == 'POP':
        return ('SM8020',)
    return ()


def _numeric(value):
    from plc.fx_tables import _number
    return _number(value) if len(str(value)) <= 16 else None


def limits(op, group):
    if ROOTS[op] in ('FDEL', 'FINS'):
        return (1, 65535 if group in _FIRST or group == 'ql' else 32767)
    if len(roles(op)) == 3:
        return 2, 32768 if group == 'iqf' else 512


def disputed(op, group, n):
    # JY997D55801-AC: the operand table and the processing/error
    # paragraphs disagree here. Do not certify or reject these boundaries.
    return group == 'iqf' and ((ROOTS[op] == 'POP' and n == 32768)
                               or (ROOTS[op] in ('FINS', 'FDEL') and n == 1))


def operand_issue(op, args, cpu):
    if (op not in ROOTS or not isinstance(args, (list, tuple)) or not (group := qualified(op, cpu))
            or len(args) != len(roles(op))):
        return None
    from plc.validation import parse_device_address, device_number_format
    text = [str(x).upper().strip() for x in args]

    def issue(pos, reason):
        book = _publication(group)
        return dict(code='PLC_TABLE_OPERAND', severity='error', operand_index=pos, operand=text[pos],
                    dimension='constraints.operand_range', message=f'{op} on {cpu}: {reason}',
                    sources=[dict(manual_number=book['manual'], revision=book['revision'],
                                  pdf_pages=list(pages(op, group)))])

    for i, role in enumerate(roles(op)):
        if role != 'read' and _numeric(text[i]) is not None:
            return issue(i, 'table and result require a writable word device')
    # SH-080809ENG-X 502 vs 508. The GX3 non-FX tables omit K/H for
    # both sources, whereas the FX5 series explicitly permits them.
    if (_numeric(text[0]) is not None and
            (group in _FIRST and ROOTS[op] in ('FIFW', 'FINS') or group == 'ql' and ROOTS[op] == 'FINS')):
        return issue(0, 'the data source must be a device on this CPU')
    if len(text) != 3 or (n := _numeric(text[2])) is None:
        return None
    lo, hi = limits(op, group)
    if not lo <= n <= hi:
        return issue(2, f'table {"position" if lo == 1 else "length including count"} outside {lo}..{hi}')
    if disputed(op, group, n):
        return None
    pos = roles(op).index('read_write')
    ref = parse_device_address(text[pos], cpu)
    if ref and '.' not in text[pos] and ref[0] in ('D', 'R', 'W', 'ZR', 'RD'):
        prefix, start = ref
        # For an edit the nth cell follows the count. For a bounded
        # FIFO the count itself belongs to the n-word area.
        last = start + n - int(lo == 2)
        if not parse_device_address(prefix + format(last, device_number_format(prefix, cpu)), cpu):
            return issue(pos, 'table extends past the device range')
    return None


def cautions(op, args, cpu):
    if op not in ROOTS or not isinstance(args, (tuple, list)) or len(args) != 3:
        return []
    group = qualified(op, cpu)
    n = _numeric(args[2])
    if group == 'fx3' and n is not None and cpu in ('FX3U', 'FX3UC', 'FX3G', 'FX3GC'):
        from plc.validation import parse_device_address
        i = roles(op).index('read_write')
        head = parse_device_address(str(args[i]), cpu)
        if head and head[0] == 'D' and head[1] < 8000 <= head[1] + n - int(limits(op, group)[0] == 2):
            return [dict(fact_id='table:special_registers:' + op, status='unverified', severity='unverified',
                         code='PLC_TABLE_SPECIAL_REGISTER', dimension='constraints.operand_range',
                         target=op, cpu=cpu, operand_index=i, operand=args[i],
                         message=f'{op} on {cpu}: table extends into special registers starting at D8000',
                         sources=[dict(manual_number='JY997D16601', revision='R', pdf_pages=[133])])]
    if not disputed(op, group, n):
        return []
    return [dict(fact_id='table:conflicting_limits:' + op, status='unverified', severity='unverified',
                 code='PLC_TABLE_LIMIT_CONFLICT', dimension='constraints.operand_range',
                 target=op, cpu=cpu, operand_index=2, operand=args[2],
                 message=f'{op} on {cpu}: the operand table and processing or error text disagree at {args[2]}',
                 sources=[dict(manual_number='JY997D55801', revision='AC', pdf_pages=list(pages(op, 'iqf')))])]


def table_access(spec, op, args, cpu, state, reads, writes, *, unresolved=None):
    """Keep a symbolic table until its head and selector have known values.

    Only the pointer is unconditional storage at the table operand. The
    caller already accounts for it and for the individual word at S or D.
    """
    if not (group := matches(spec, op, args, cpu)):
        return
    from plc.validation import parse_device_address, device_number_format, parse_indexed_device_address
    base = ROOTS[op]
    i = roles(op).index('read_write')
    head = str(args[i]).strip().upper()
    tail = 'read' if base == 'POP' else 'write' if base in ('SFWR', 'FIFW') else 'read_write'
    delta = 1 if base in ('FINS', 'SFWR', 'FIFW') else -1
    edit = base in ('FDEL', 'FINS')
    required = ['table_count_at_head']
    info = dict(operand_index=i, head=head, access=tail, unit='words', size_delta=delta,
                first_data_offset=1, count={'kind': 'table_data', 'pointer': head})
    if edit:
        info['position'] = args[2]
        required.append('position_in_table')
    elif len(args) == 3:
        info['length_including_pointer'] = args[2]

    def pending(needs):
        if unresolved is not None:
            unresolved.append(dict(info, requires=needs))

    def number(key):
        value = _numeric(key)
        if value is not None:
            return value
        if isinstance(state, Mapping):
            value = state.get(str(key).upper())
            if type(value) is int:
                return value

    if parse_indexed_device_address(head, cpu):
        return pending(['indexed_effective_address', *required])
    ref = parse_device_address(head, cpu)
    if not ref or '.' in head or ref[0] not in ('D', 'R', 'W', 'ZR', 'RD'):
        return pending(required)
    count = number(head)
    n = number(args[2]) if len(args) == 3 else None
    if count is None or len(args) == 3 and n is None:
        return pending(required)
    if n is not None:
        lo, hi = limits(op, group)
        if not lo <= n <= hi or disputed(op, group, n):
            return pending(['table_parameter_range'])
    if not 0 <= count <= 65535 or count + delta not in range(65536):
        return pending(['table_count_out_of_range'])
    if edit and n > count + int(delta > 0):
        return pending(['position_outside_stored_data'])
    if not edit and n is not None and max(count, count + delta) >= n:
        return pending(['table_capacity'])
    # The last word of the FX shift area is not a separately documented
    # zero fill. Leave that tail open even when the live count is known.
    if base == 'SFRD':
        pending(['fifo_shift_extent'])
    if base in ('FIFW', 'SFWR'):
        first = last = count + 1
    elif base in ('FPOP', 'POP'):
        first = last = count
    else:
        first = n if edit else 1
        last = count + int(delta > 0)
    info.update(first_offset=first, last_offset=last)
    # Use the same-sized explicit storage window as scan_flow.
    if last - first >= 1024:
        return pending(['table_span_not_materialized'])
    prefix, start = ref
    radix = device_number_format(prefix, cpu)
    cells = [prefix + format(start + idx, radix) for idx in range(first, last + 1)]
    if not all(parse_device_address(x, cpu) for x in cells):
        return pending(['storage_region_exceeds_device_range'])
    if tail != 'write':
        reads.update(cells[:-1] if base == 'FINS' else cells)
    if tail != 'read':
        writes.update(cells[:-1] if base == 'SFRD' else cells)
