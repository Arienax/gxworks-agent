# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Native compare actions and three-bit result ranges.

A time is a run of three 16-bit quantities, unlike a real number.
The output bit order compares the *second* value to the first.
"""

import re

from plc.native_storage import _families, _family
from plc.ql_data import _slot, native_contract

# PDF pages, grouped by diagram. Zero: no form from that book.
_BINARY = ('CMP', 'DCMP', 'ZCP', 'DZCP')
_CLOCK = ('TCMP', 'TZCP')
_CLASSIC_REAL = ('DECMP', 'DEZCP')
_EXTENDED = ('ECMP', 'EDCMP', 'EZCP', 'EDZCP')
_COMPARISONS = {
    'fx0': (143, 143, 144, 144), 'fx1': (143, 143, 144, 144),
    'fxu': (143, 143, 143, 143), 'fx1n': (138, 138, 139, 139, 295, 296),
    'fx2n': (138, 138, 139, 139, 295, 296, 255, 256),
    'fx3': (247, 247, 249, 249, 565, 567, 489, 490),
    'ql': (209, 211, 212, 214, 713, 715, 0, 0, 216, 218, 220, 222),
    'iqf': (200, 202, 204, 206, 923, 926, 667, 669),
    'iqr': (224, 226, 228, 230, 1128, 1130, 0, 0, 872, 874, 876, 878),
    'lh': (204, 206, 208, 210, 1044, 1046, 0, 0, 806, 808, 810, 812),
    'mx_r': (0, 0, 0, 0, 1019), 'mx_f': (0, 0, 0, 0, 1030),
}


def _entries():
    for family, pages in _COMPARISONS.items():
        for base, page in zip(_BINARY + _CLOCK + _CLASSIC_REAL + _EXTENDED, pages):
            if not page:
                continue
            count = 1 if (family.startswith('fx') and family != 'fx3' or
                          family == 'fx3' and base == 'DECMP' or family == 'ql' and base == 'DCMP') else 2
            if family == 'iqf' and base in _CLOCK:
                count = 3
            unsigned = base in _BINARY and family in ('iqf', 'iqr', 'lh')
            for suffix in (('', '_U') if unsigned else ('',)):
                for pulse in (('',) if family == 'fx0' else ('', 'P')):
                    yield (base + pulse + suffix, family), (base, bool(pulse), tuple(range(page, page + count)))


FORMS = dict(_entries())


def layout(root, family, unsigned):
    classic = family.startswith('fx')
    if root == 'TCMP':
        args = [dict(_slot(name), integer_signed=True, digit_groups_max=4) for name in ('S1', 'S2', 'S3')]
        args.append(_slot('S' if classic else 'S4', count=3))
    elif root == 'TZCP':
        args = [_slot(name, count=3) for name in ('S1', 'S2', 'S' if classic else 'S3')]
    else:
        value = 'S' if family == 'fx3' else 'S3'
        names = ('S1', 'S2', value) if 'ZCP' in root else ('S1', 'S2')
        if root in _BINARY:
            double = root.startswith('D')
            args = [dict(_slot(name, kind='dword' if double else 'word'),
                         integer_signed=not unsigned, digit_groups_max=8 if double else 4) for name in names]
        else:
            double = root.startswith('ED')
            args = [_slot(name, kind='lreal' if double else 'real', count=4 if double else 2) for name in names]
    args.append(dict(_slot('D', 'write', 'bit'), bit_count=3))
    return args


def contracts(manuals, existing=()):
    from plc.native_scope import native_exclusion
    declared = {(m, row['instruction']['mnemonic']) for row in existing
                for m in row.get('cpus', [row.get('cpu')]) if 'instruction' in row}
    for (op, family), (root, pulse, pages) in FORMS.items():
        models = sorted(m for m, key in _families().items() if key == family
                        and (m, op) not in declared and not native_exclusion(op, m))
        if not models:
            continue
        slots = layout(root, family, op.endswith('_U'))
        item = native_contract(op, slots, models, pulse, manuals[family], pages, extra=('instruction_width',))
        item['instruction'].update(semantic_kind='comparison')
        item['instruction_width'] = 16 * slots[0]['word_count'] if root not in _CLOCK else 16
        yield item


def _integer(token):
    if not isinstance(token, str) or not re.fullmatch(r'K[+-]?\d{1,10}|H[0-9A-F]{1,8}', token, re.I):
        return None
    return int(token[1:], 16 if token[0].upper() == 'H' else 10)


def operand_issue(op, args, model):
    if not isinstance(args, (tuple, list)) or not model:
        return None
    family = _family(model)
    item = FORMS.get((op, family))
    if not item:
        return None
    root, _, pages = item
    if len(args) != (5 if root == 'TCMP' else 4 if 'ZCP' in root else 3):
        return None

    def finding(i, message):
        from plc.native_storage import _publication
        source = _publication(family)
        return dict(code='NATIVE_COMPARISON_OPERAND', severity='error', operand_index=i, operand=args[i],
                    dimension='constraints.operand_range', message=f'{op} on {model}: {message}',
                    source=dict(manual_number=source['manual'], revision=source['revision'], pdf_pages=list(pages)))

    if root == 'TCMP':
        for i, top in enumerate((23, 59, 59)):
            x = _integer(args[i])
            if x is not None and not 0 <= x <= top:
                return finding(i, f'comparison time component must be in 0..{top}')
    if root in _CLOCK:
        for i in range(3 if root == 'TCMP' else 0, len(args) - 1):
            if _integer(args[i]) is not None:
                return finding(i, 'a time data head must designate three consecutive word devices')
    if family in ('iqf', 'iqr', 'lh', 'mx_r', 'mx_f') and re.fullmatch(
            r'(T|ST|C)[0-9]+(?:\.[0-9A-F]+)?', str(args[-1]), re.I):
        return finding(len(args) - 1, 'T, ST and C cannot store the three comparison result bits')
    return None


def normalized_upper(root, family):
    """Only return the clipping rule where the cited data really specifies it."""
    if root not in ('ZCP', 'DZCP', 'EZCP', 'DEZCP', 'EDZCP', 'TZCP'):
        return False
    if family in ('iqr', 'lh'):
        return True
    if family == 'ql':
        return root != 'TZCP'
    if family == 'fx3':
        return root in ('ZCP', 'DZCP', 'DEZCP')
    return family == 'iqf' and root in ('ZCP', 'DEZCP')


def reversed_integer_band(op, args, model):
    """Report a proven reversal. Interpret H bits at the signedness of the LD form."""
    if not model or len(args) != 4 or 'ZCP' not in op:
        return None
    family = _family(model)
    form = FORMS.get((op, family))
    if not form or form[0] not in ('ZCP', 'DZCP'):
        return None
    from plc.native_scope import native_exclusion
    if native_exclusion(op, model, stored=True):
        return None
    width = 32 if form[0] == 'DZCP' else 16
    unsigned = op.endswith('_U')
    low = 0 if unsigned else -(1 << (width - 1))
    high = (1 << (width if unsigned else width - 1)) - 1
    bounds = []
    for token in args[:2]:
        v = _integer(token)
        if v is None:
            return None
        if not unsigned and (1 << (width - 1)) <= v < (1 << width) and token[0].upper() == 'H':
            v -= 1 << width
        if not low <= v <= high:
            return None
        bounds.append(v)
    lower, upper = bounds
    if lower <= upper:
        return None
    from plc.native_storage import _publication
    book = _publication(family)
    return dict(lower=lower, upper=upper, effective_upper=lower if normalized_upper(form[0], family) else None,
                source=dict(manual_number=book['manual'], revision=book['revision'], pdf_pages=list(form[2])))
