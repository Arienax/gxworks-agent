# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Mitsubishi packed-decimal and ASCII fields in native ladder.

A two-byte character field, an eight-digit BCD and a register containing
the head of a string have different storage rules. Keep device selection,
payload length and optional terminator separate, including in source mode
without an installed knowledge store.
"""
from __future__ import annotations

from collections.abc import Mapping

from plc.native_storage import _families, _publication
from plc.ql_data import native_contract


CALC = ('B+', 'B-', 'DB+', 'DB-', 'B*', 'B/', 'DB*', 'DB/')
CONVERT = ('BCD', 'DBCD', 'BIN', 'DBIN')
BLOCK = ('BKBCD', 'BKBIN')
FROM_ASCII = ('DABIN', 'DDABIN', 'HABIN', 'DHABIN', 'DABCD', 'DDABCD')
TO_ASCII = ('BINDA', 'DBINDA', 'BINHA', 'DBINHA', 'BCDDA', 'DBCDDA')
ROOT = ('BSQRT', 'BDSQRT')
DECIMAL = ('DABIN', 'DDABIN', 'BINDA', 'DBINDA')
# Physical PDF pages. The instruction numbers and ST names differ from Q/L.
GX3 = {
    'iqr': (261, 264, 267, 271, 275, 277, 279, 281, 415, 417, 419, 421, 471, 473,
            475, 478, 482, 485, 488, 491, 803, 808, 813, 817, 827, 831, 990, 992),
    'lh': (241, 244, 247, 250, 254, 256, 258, 260, 388, 390, 392, 394, 444, 446,
           448, 451, 455, 457, 460, 463, 740, 744, 749, 753, 763, 767, 917, 919),
    'mx_r': (292, 295, 298, 301, 304, 306, 308, 310, 392, 394, 396, 398, 448, 450,
             452, 455, 459, 461, 464, 467, 754, 759, 764, 768, 778, 782, 944, 946),
    'mx_f': (298, 301, 304, 307, 311, 313, 315, 317, 399, 401, 403, 405, 455, 457,
             459, 462, 466, 469, 472, 475, 761, 765, 770, 774, 784, 788, 953, 955),
    'iqf': (254, 256, 259, 262, 265, 267, 269, 271, 324, 326, 328, 330, 0, 0,
            358, 362, 0, 0, 0, 0, 606, 611, 0, 0, 0, 0, 0, 0),
}
_FX = {
    'fx0': ((152,), (153,)), 'fx1': ((152,), (153,)),
    'fxu': ((148,), (148,)), 'fx1n': ((146,), (147,)), 'fx2n': ((146,), (147,)),
    'fx3': ((266, 267), (269, 270)),
}
_X = dict(zip(CONVERT + BLOCK + FROM_ASCII + TO_ASCII,
              (273, 273, 275, 275, 295, 297, 541, 541, 544, 544, 547, 547, 532, 532, 535, 535, 538, 538),
              strict=True))
_WIDE = frozenset(('DBCD', 'DBIN', 'BDSQRT', 'BDSQR', *FROM_ASCII[1::2], *TO_ASCII[1::2],
                   'DB+', 'DB-', 'DB*', 'DB/'))


def _diagrams():
    for family, (bcd, binary) in _FX.items():
        for base in CONVERT:
            yield family, base, bcd if base.endswith('BCD') else binary
    for base in DECIMAL:
        yield 'fx3', base, (676, 677, 678) if base in FROM_ASCII else (679, 680, 681)
    for base, page in _X.items():
        yield 'ql', base, (page, page + 1)
    for family, starts in GX3.items():
        for base, start, end in zip(CALC + CONVERT + BLOCK + FROM_ASCII + TO_ASCII + ROOT,
                                    starts, (*starts[1:], 0), strict=True):
            if not start:
                continue
            # Do not bridge gaps occupied by other instructions.
            if base == 'DBCDDA':
                length = 6 if family in ('iqr', 'mx_f') else 5
            elif base in ('DB/', 'DBIN', 'DDABCD', 'DBINHA', 'BDSQRT') or not end:
                length = {'DBINDA': 5, 'DBINHA': 4, 'DDABIN': 4, 'DDABCD': 3}.get(base, 2)
            else:
                length = end - start
            yield family, base, tuple(range(start, start + length))


FORMS = {(root + pulse + suffix, group): (root, bool(pulse), pages)
         for group, root, pages in _diagrams()
         for suffix in (('', '_U') if group in GX3 and root in DECIMAL else ('',))
         for pulse in (('',) if group == 'fx0' else ('', 'P'))}
_OPS = frozenset(op for op, _ in FORMS)


def qualified(op, model):
    if op not in _OPS:
        return None
    from plc.native_scope import native_exclusion
    family = _families().get(model)
    form = FORMS.get((op, family))
    if form and not native_exclusion(op, model):
        return family, *form


def layout(root, count):
    width = 2 if root in _WIDE else 1

    def pin(name, words=width, role='read', *, head=False):
        return dict(name=name, role=role, data_type='dword' if words >= 2 else 'word',
                    optional=False, word_count=words, digit_groups_max=0 if head or words > 2 else 4 * words)

    if root in BLOCK:
        return [pin('S', head=True), pin('D', role='write', head=True), pin('N')]
    if root in CALC:
        if count == 2:
            return [pin('S'), pin('D', role='read_write')]
        result = 2 * width if root.endswith(('*', '/')) else width
        return [pin('S1'), pin('S2'), pin('D', result, 'write', head=root.endswith('/'))]
    if root in ROOT:
        return [pin('S'), pin('D', 2, 'write', head=True)]
    return [pin('S', 1 if root in FROM_ASCII else width, head=root in FROM_ASCII),
            pin('D', 1 if root in TO_ASCII else width, 'write', head=root in TO_ASCII)]


def contracts(manuals, declared):
    from plc.native_scope import native_exclusion
    existing = {(entry['instruction']['mnemonic'], cpu) for entry in declared
                for cpu in entry.get('cpus', (entry.get('cpu'),))}
    for (op, family), (root, pulse, pages) in FORMS.items():
        models = sorted(m for m, group in _families().items()
                        if group == family and (op, m) not in existing and not native_exclusion(op, m))
        if not models:
            continue
        multi = root.endswith(('+', '-'))
        first = layout(root, 3 if root in BLOCK or root.endswith(('*', '/')) else 2)
        entry = native_contract(op, first, models, pulse, manuals[family], pages)
        if multi:
            instruction = entry['instruction']
            instruction.pop('operands')
            instruction.update(arity=dict(min=2, max=3), native_overloads=[
                dict(native_order=[p['name'] for p in pins], operands=pins)
                for pins in (first, layout(root, 3))])
            entry['native_order'] = []
        yield entry


def matches(spec, op, model):
    form = qualified(op, model)
    if not form or not spec or not spec.supports_cpu(model):
        return None
    publication = _publication(form[0])
    if ({'operand_order', 'operand_roles', 'operand_types'} <= set(spec.verified_fields)
            and any(source.get('manual') == publication['manual']
                    and source.get('revision') == publication['revision']
                    and source.get('pdf_page') in form[3] for source in spec.contract_sources)):
        return form

def selector(op, model):
    form = qualified(op, model)
    if form and form[1] in TO_ASCII:
        return 'M8091' if form[0] == 'fx3' else 'SM701'


def string_pin(name, root, family):
    output = root in TO_ASCII
    flag = 'M8091' if family == 'fx3' else 'SM701'
    words = (3 if root in DECIMAL else 2) * (2 if root in _WIDE else 1)
    data = dict(name=name, direction='output' if output else 'input', passing='device_reference',
                type='STRING', word_device_layout=dict(device_unit_bits=16, element_bits=8,
                                                      word_count=words, single_scalar=False))
    if family in GX3:
        data['variable_digits'] = dict(selector='SM705', required='CPU_support_for_SM705',
                                       when_unsupported='fixed', maximum_payload_words=words)
    if root == 'DBINDA':
        # The last word is occupied in either mode. Only its high byte
        # changes. Counting another terminator word would corrupt the span.
        data['conditional_byte_write'] = dict(selector=flag, word_offset=5, bit_offset=8, value_bits=8,
                                              OFF=dict(value=0), ON=dict(value=32),
                                              current_selector_value_verified=False)
    elif output:
        tail = dict(selector=flag, OFF=dict(word_count=1, value=0), ON='unchanged',
                    current_selector_value_verified=False)
        if family == 'ql' and root == 'DBINHA':
            # SH-080809ENG-X p.536. Do not silently choose the diagram
            # over the prose or apply the conflict to eight-digit DBCDDA.
            tail.update(word_offset_established=False,
                        source_conflict=dict(printed_prose_word_offset=2, own_diagram_word_offset=4))
        else:
            tail['word_offset'] = words
        data['conditional_tail_write'] = tail
    return data


def parameters(spec, op, args, model):
    form = matches(spec, op, model)
    if not form or len(args) != len(spec.operands) or len(spec.native_operand_order) != len(args):
        return None
    family, root, _, _ = form
    result = [[] for _ in args]
    if root in TO_ASCII or root in FROM_ASCII:
        i = int(root in TO_ASCII)
        result[i].append(string_pin(spec.native_operand_order[i], root, family))
    elif root in BLOCK:
        for i in (0, 1):
            result[i].append(dict(name=spec.native_operand_order[i], word_device_layout=dict(
                word_count=spec.native_operand_order[2], device_unit_bits=16, single_scalar=False)))
    elif root in ROOT or root.endswith(('*', '/')):
        result[-1].append(dict(name=spec.native_operand_order[-1], word_device_layout=dict(
            word_count=spec.operands[-1].word_count, device_unit_bits=16, single_scalar=False)))
    else:
        return None
    return result


def state_access(spec, op, args, model, reads):
    form = matches(spec, op, model)
    if not form or len(args) != len(spec.operands):
        return
    family, root, _, _ = form
    if family == 'fxu' and root in ('DBIN', 'DBCD'):
        # J p.148 distinguishes scientific notation on the FX/FX2C.
        reads.add('M8023')
    if family in GX3 and family != 'iqf' and root in ('BIN', 'DBIN'):
        # Invalid BCD is never converted. SM754 changes error reporting.
        reads.add('SM754')
    if root in TO_ASCII:
        reads.add(selector(op, model))
    if family in GX3 and (root in TO_ASCII or root in FROM_ASCII):
        reads.add('SM705')


def _bit(state, name):
    value = state.get(name) if isinstance(state, Mapping) else None
    if type(value) in (bool, int) and value in (0, 1):
        return bool(value)


def variable_regions(regions, op, model, state):
    """Fixed width is the allocation, not proof that all bytes changed.

    Older CPUs ignore SM705. For a live short field the effective digit
    count and presence of a NULL determine the last accessed byte. Keep
    the maximum footprint as possible, including a full-width terminator.
    """
    form = qualified(op, model)
    if not form or form[0] not in GX3:
        return regions
    root = form[1]
    if root not in TO_ASCII + FROM_ASCII or _bit(state, 'SM705') is False:
        return regions
    if _bit(state, 'sm705_supported') is False:
        return regions
    idx = int(root in TO_ASCII)
    for r in regions:
        if r.get('operand_index') != idx:
            continue
        pending = set(r.get('requires', ()))
        if _bit(state, 'SM705') is None:
            pending.add('device_value:SM705')
        if _bit(state, 'sm705_supported') is None:
            pending.add('cpu_support:SM705')
        pending.add('effective_ASCII_digits')
        r['requires'] = sorted(pending)
        r['dependencies'] = sorted(set(r.get('dependencies', ())) | {'SM705'})
        r['maximum_extent_only'] = True
    return regions


def operand_issue(op, args, model):
    if not isinstance(args, (list, tuple)) or not (found := qualified(op, model)):
        return None
    family, root, _, pages = found
    if root not in BLOCK or len(args) != 3:
        return None
    from plc.fx_tables import _number
    from plc.validation import parse_device_address

    def issue(index, reason):
        source = _publication(family)
        return dict(code='NATIVE_BCD_BLOCK', severity='error', operand_index=index, operand=args[index],
                    dimension='constraints.operand_range', message=f'{op} on {model}: {reason}',
                    source=dict(manual_number=source['manual'], revision=source['revision'], pdf_pages=list(pages)))

    count = _number(args[2])
    if family in GX3 and count is not None and not 0 <= count <= 65535:
        return issue(2, 'the number of 16-bit elements must be 0 to 65535')
    for i in (0, 1):
        if _number(args[i]) is not None:
            return issue(i, 'a block must start at a device, not a literal')
    if count is None or count < 1 or not all(isinstance(x, str) for x in args[:2]):
        return None
    a, b = (parse_device_address(x, model) for x in args[:2])
    if a and b and a[0] == b[0]:
        if family in GX3 and abs(a[1] - b[1]) < count:
            return issue(1, 'source and destination ranges overlap (2821H)')
        if family == 'ql' and a == b:
            return issue(1, 'source and destination start at the same device (4101)')
    return None
