# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Native FX and GX Works3 data instructions, independent of structured call order.

The page columns follow the original LD diagrams. A common mnemonic can
change meaning on Q/L. In particular, its SER search table is operand 2.
"""

from plc.native_storage import _families, _family, _publication
from plc.ql_data import _slot, native_contract
from plc.ql_operations import _packed


_REDUCE = ('WSUM', 'DWSUM', 'MEAN', 'DMEAN')
_BYTES = ('WTOB', 'BTOW')
_NIBBLES = ('DIS', 'UNI')
_SWAP = ('SWAP', 'DSWAP')
_SHIFTS = ('SFR', 'SFL')
_SEARCH = ('SER', 'DSER')
_MIN_MAX = ('SERMM', 'DSERMM')
_BIT = ('BON', 'DBON')
_GX3 = ('iqf', 'iqr', 'lh', 'mx_r', 'mx_f')
_ORDER = _REDUCE + _BYTES + _NIBBLES + _SWAP + _SHIFTS + _SEARCH
_PAGES = {
    'fxu':  (0, 0, 172, 172, 0, 0, 0, 0, 0, 0, 0, 0, 195, 195),
    'fx2n': (0, 0, 180, 180, 0, 0, 0, 0, 272, 272, 0, 0, 207, 207),
    'fx3':  (534, 534, 332, 332, 536, 538, 542, 540, 544, 544, 650, 652, 401, 401),
    'iqf':  (882, 884, 886, 888, 396, 398, 388, 390, 423, 424, 167, 169),
    'iqr':  (769, 771, 773, 775, 524, 526, 515, 517, 560, 561, 351, 353),
    'lh':   (712, 714, 716, 718, 492, 494, 484, 486, 526, 527, 324, 326),
    'mx_r': (729, 731, 733, 735, 497, 499, 489, 491, 531, 532, 372, 374),
    'mx_f': (736, 738, 740, 742, 505, 507, 497, 499, 535, 536, 379, 381),
}


def _forms():
    for family, first in zip(_GX3, (854, 733, 678, 711, 718)):
        for ops, page in [(_MIN_MAX, first), (_BIT, {'iqr': 741, 'lh': 684}.get(family))]:
            if page:
                for index, op in enumerate(ops):
                    for suffix in ('', 'P'):
                        start = page + 2 * index
                        yield (op + suffix, family), (op, (start, start + 1))
    for family, pages in _PAGES.items():
        for base, page in zip(_ORDER, pages):
            if not page:
                continue
            count = 1 if family in ('fxu', 'fx2n') or base in _SWAP else 2
            if base in _SEARCH and family == 'fx3':
                count = 3
            unsigned = family in _GX3 and base in _REDUCE
            for ending in (('', '_U') if unsigned else ('',)):
                for pulse in ('', 'P'):
                    yield (base + pulse + ending, family), (base, tuple(range(page, page + count)))


FORMS = dict(_forms())
_NAMES = {op for op, _ in FORMS}


def layout(base, family):
    double = base in ('DSER', 'DMEAN', 'DWSUM', 'DSWAP', 'DSERMM', 'DBON')
    word = 'dword' if double else 'word'
    # R pp.333,403,535 specify [n+1,n] even though n counts elements.
    n = _slot('N', kind=word if family == 'fx3' else 'word')
    if base in _BIT:
        return [_slot('S', kind=word), _slot('D', 'write', 'bit'), n]
    if base in _MIN_MAX:
        return [_slot('S1', kind=word), _slot('S2', kind=word),
                _slot('D', 'write', count=10 if double else 5), n]
    if base in _SEARCH:
        slots = [_slot('S1', kind=word), _slot('S2', kind=word), _slot('D', 'write', count=10 if double else 5)]
        return [dict(s, digit_groups_max=8 if double else 4) for s in slots] + [n]
    if base in _SWAP:
        return [_slot('D' if family in _GX3 else 'S', 'read_write', word)]
    if base in _SHIFTS:
        return [dict(_slot('D', 'read_write'), digit_groups_max=4), n]
    if base in ('WSUM', 'DWSUM'):
        dest = _slot('D', 'write', count=4 if double else 2)
    else:
        dest = _slot('D', 'write', word)
    return [_slot('S', kind=word), dest, n]


def contracts(manuals):
    from plc.native_scope import native_exclusion
    for (op, family), (base, pages) in FORMS.items():
        if family == 'fx3' and base == 'BTOW':
            continue  # Already in common.json.
        cpus = sorted(cpu for cpu, key in _families().items() if key == family and not native_exclusion(op, cpu))
        if cpus:
            yield native_contract(op, layout(base, family), cpus, op.removesuffix('_U') == base + 'P',
                                  manuals[family], pages)


def qualified(op, model):
    if op not in _NAMES or not model:
        return None
    family = _family(model)
    if (form := FORMS.get((op, family))) is None:
        return None
    from plc.native_scope import native_exclusion
    if not native_exclusion(op, model):
        return (family, *form)
    return None


def matches(spec, op, model):
    found = qualified(op, model)
    if not found or not spec or not spec.supports_cpu(model):
        return False
    family, _, pages = found
    source = _publication(family)
    return ({'operand_order', 'operand_types', 'operand_roles'} <= set(spec.verified_fields)
            and any(s.get('manual') == source['manual'] and s.get('revision') == source['revision']
                    and s.get('pdf_page') in pages for s in spec.contract_sources))


def grouped_bit_count(spec, op, model, index, groups):
    """A Kn result uses five groups, including for DSER (J p.195, E p.207)."""
    if op not in ('SER', 'DSER', 'SERP', 'DSERP', 'SFL', 'SFLP', 'SFR', 'SFRP'):
        return None
    if not matches(spec, op, model):
        return None
    _, base, _ = qualified(op, model)
    bits = groups * 4
    if base in _SHIFTS:
        return bits if index == 0 else None
    if index == 1:
        return bits
    if index == 2:
        return 5 * bits
    if index == 0:
        tp = dict(kind='int', bits=64, signed=True)
        return dict(op='mul', type=tp, args=[
            dict(op='constant', type=tp, value=bits),
            dict(op='parameter', type=tp, name=spec.native_operand_order[-1])])
    return None


def parameters(spec, op, args, model):
    if not matches(spec, op, model) or len(args) != len(spec.operands):
        return None
    family, base, _ = qualified(op, model)
    names = spec.native_operand_order
    result = [[] for _ in args]

    def span(i, count):
        result[i].append(dict(name=names[i], word_device_layout=dict(
            word_count=count, device_unit_bits=16, single_scalar=False, head_storage_only=False)))

    if base in _REDUCE + _SEARCH + _MIN_MAX:
        double = base.startswith('D')
        span(0, ('2*' if double else '') + names[-1])
        if base in _SEARCH + _MIN_MAX:
            span(2, 10 if double else 5)
        elif base in ('WSUM', 'DWSUM'):
            span(1, 4 if double else 2)
        if family == 'fx3' and double:
            span(len(args) - 1, 2)
    elif base in _BYTES:
        packed = int(base == 'BTOW')
        span(packed, _packed(names[2]))
        span(1 - packed, names[2])
    elif base in _NIBBLES:
        span(int(base == 'DIS'), names[2])
    return result


def state_access(spec, op, args, model, writes):
    if op in ('SFL', 'SFR', 'SFLP', 'SFRP') and len(args) == 2 and matches(spec, op, model):
        family = _family(model)
        writes.add('M8022' if family == 'fx3' else 'SM700')
        if family == 'iqf':
            writes.add('SM8022')


def no_operation(op, args, model):
    from plc.ql_data import no_operation as ql_inactive
    from plc.native_timing import no_operation as timer_inactive
    from plc.native_bytes import no_operation as bytes_inactive
    from plc.native_block_compare import no_operation as block_inactive
    if (ql_inactive(op, args, model) or timer_inactive(op, args, model)
            or bytes_inactive(op, args, model) or block_inactive(op, args, model)):
        return True
    if not isinstance(args, (list, tuple)) or not (found := qualified(op, model)):
        return False
    from plc.fx_tables import _number
    family, base, _ = found
    if base in _MIN_MAX:
        return family in _GX3[1:] and len(args) == 4 and _number(args[3]) == 0
    if len(args) != 3:
        return False
    inactive = base in _BYTES + _NIBBLES or (family in _GX3[1:] and base in ('MEAN', 'DMEAN'))
    return inactive and _number(args[2]) == 0


def operand_issue(op, args, model):
    from plc.fx_tables import _number
    if not isinstance(args, (list, tuple)) or not (found := qualified(op, model)):
        return None
    family, base, pages = found
    if len(args) != len(layout(base, family)) or base in _SWAP:
        return None
    value = _number(args[-1])
    source = _publication(family)

    def issue(reason):
        return dict(code='NATIVE_DATA_COUNT', severity='error', message=f'{op} on {model}: {reason}',
                    dimension='constraints.operand_range', operand_index=len(args) - 1, operand=args[-1],
                    sources=[dict(manual_number=source['manual'], revision=source['revision'], pdf_pages=list(pages))])

    minimum, maximum = 0, 65535
    if base in _SEARCH:
        minimum, maximum = 1, 128 if base == 'DSER' else 256
    elif base in _MIN_MAX and family == 'iqf':
        minimum = 1
    elif base in _BIT:
        maximum = 31 if base == 'DBON' else 15
    elif base in _REDUCE:
        if family in ('fxu', 'fx2n', 'fx3') and base in ('MEAN', 'DMEAN'):
            minimum, maximum = 1, 64
            if family != 'fx3' and value is None:
                from plc.validation import parse_device_address
                if parse_device_address(str(args[-1]), model) is not None:
                    return issue('n requires a K or H constant')
        elif family in ('fx3', 'iqf'):
            minimum = 1
            if family == 'fx3':
                maximum = 2147483647 if base == 'DWSUM' else 32767
    elif base in _NIBBLES:
        maximum = 4
    elif family == 'fx3':
        maximum = 32767
    if value is None or minimum <= value <= maximum:
        return None
    return issue(f'count {minimum}..{maximum}')
