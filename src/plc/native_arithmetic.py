# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exact native spelling, arity and storage of integer and real arithmetic.

A D in a mnemonic is not a storage width. FX5 DEMOV is a single-precision
transfer, while R, LH and MX distinguish EMOV from the 64-bit EDMOV.
"""

from plc.native_storage import _families, _family


# Pages are PDF positions. The two-column integer and real +/- headings
# each have a separate three-operand diagram two pages later.
_SYMBOLS = ('+', '-', 'D+', 'D-', 'E+', 'E-', 'ED+', 'ED-', 'E*', 'E/', 'ED*', 'ED/', 'EMOV', 'EDMOV')
_PAGES = {
    'iqf':  (214, 220, 226, 232, 671, 675,   0,   0, 683, 685,   0,   0, 706,   0),
    'iqr':  (237, 241, 245, 249, 880, 884, 888, 892, 896, 898, 900, 902, 932, 933),
    'lh':   (217, 221, 225, 229, 814, 818, 822, 826, 830, 832, 834, 836, 859, 860),
    'mx_r': (268, 272, 276, 280, 840, 844, 848, 852, 856, 858, 860, 862, 886, 887),
    'mx_f': (274, 278, 282, 286, 847, 851, 855, 859, 863, 865, 867, 869, 895, 896),
}

_WORDS = ('ADD', 'SUB', 'DADD', 'DSUB', 'DEADD', 'DESUB', 'DEMUL', 'DEDIV', 'DEMOV')
_FX = {
    'fx0': (155, 156, 155, 156), 'fx1': (155, 156, 155, 156),
    'fxu': (151, 152, 151, 152), 'fx1n': (150, 151, 150, 151),
    # Classic DEADD/DEADDP already have individually bound CPU contracts.
    'fx2n': (150, 151, 150, 151, 0, 260, 261, 262),
    'fx3':  (273, 275, 273, 275, 0, 508, 509, 510, 492),
    'iqf':  (218, 224, 230, 236, 679, 681, 687, 689, 706),
}


def _formats():
    for forms, table in [(_SYMBOLS, _PAGES), (_WORDS, _FX)]:
        for family, pages in table.items():
            for root, page in zip(forms, pages):
                if not page:
                    continue
                variants = root.endswith(('+', '-'))
                if family in _PAGES:
                    refs = (page,) if root.endswith('MOV') else tuple(range(page, page + (4 if variants else 2)))
                elif family == 'fxu':
                    refs = (151, 152) if root.endswith('ADD') else (152,)
                elif family == 'fx3' and root in _WORDS[:4]:
                    refs = (page, page + 1)
                else:
                    refs = (page,)
                if family == 'fx3' and root.startswith('DE') and root != 'DEMOV':
                    refs += (158, 178)
                unsigned = family in _PAGES and root in (*_SYMBOLS[:4], *_WORDS[:4])
                for suffix in (('', '_U') if unsigned else ('',)):
                    for pulse in (('',) if family == 'fx0' else ('', 'P')):
                        yield (root + pulse + suffix, family), (root, bool(pulse), refs)


FORMS = dict(_formats())


def layout(root, n, unsigned=False):
    floating = root.startswith(('E', 'DE'))
    width = 64 if root.startswith('ED') else 32 if floating or root.startswith('D') else 16
    kind = 'lreal' if width == 64 else 'real' if floating else 'dword' if width == 32 else 'word'

    def arg(name, role):
        return dict(name=name, role=role, data_type=kind, optional=False,
                    word_count=width // 16, digit_groups_max=0 if floating else width // 4,
                    integer_signed=None if floating else not unsigned)

    if n == 3:
        args = [arg('S1', 'read'), arg('S2', 'read'), arg('D', 'write')]
    else:
        args = [arg('S', 'read'), arg('D', 'write' if root.endswith('MOV') else 'read_write')]
    return width, dict(native_order=[a['name'] for a in args], operands=args)


def contracts(manuals):
    from plc.native_scope import native_exclusion
    for (op, family), (root, pulse, pages) in FORMS.items():
        models = sorted(m for m, group in _families().items() if group == family and not native_exclusion(op, m))
        if not models:
            continue
        arity = (2, 3) if root.endswith(('+', '-')) else (2,) if root.endswith('MOV') else (3,)
        unsigned = op.endswith('_U')
        width, first = layout(root, arity[0], unsigned)
        if len(arity) == 1:
            form = dict(operands=first['operands'])
            order = first['native_order']
        else:
            form = dict(native_overloads=[first, layout(root, 3, unsigned)[1]])
            order = []
        yield dict(method='reviewed-manual-contract-v1', cpus=models,
                   instruction=dict(mnemonic=op, category='action', semantic_kind='vendor',
                                    cpu_support=models, contract_level='signature',
                                    arity=dict(min=min(arity), max=max(arity)), **form),
                   native_order=order, instruction_width=width,
                   verified_fields=['arity', 'operand_order', 'operand_roles', 'operand_types',
                                    'form_identity', 'execution_form', 'instruction_width'],
                   execution_form='pulse' if pulse else 'continuous',
                   sources=[dict(manuals[family], pdf_page=p, models=models) for p in pages])


_CLASSIC_FLAGS = ('M8020', 'M8021', 'M8022')
_FX5_FLAGS = ('SM700', 'SM8020', 'SM8021', 'SM8022')


def state_access(op, model, args, reads, writes):
    """Record possible CPU status changes, separate from explicit output operands."""
    family = _family(model) if model else None
    spelling = FORMS.get((op, family))
    if spelling is None:
        if op in ('DEADD', 'DEADDP') and family in ('fx2n', 'fx3') and len(args) == 3:
            writes.update(_CLASSIC_FLAGS)
        return
    root = spelling[0]
    if (root.endswith('MOV') or len(args) not in ((2, 3) if root.endswith(('+', '-')) else (3,))):
        return
    if family == 'iqf' and (root in _WORDS or root.startswith('E')):
        # AC pp.215,219: '+' and 'ADD' have different flag behavior.
        writes.update(_FX5_FLAGS)
    elif family in _FX and family != 'iqf':
        if family == 'fxu' and root in ('DADD', 'DSUB'):
            reads.add('M8023')
        if family == 'fx2n' and root in ('DEMUL', 'DEDIV'):
            return  # E pp.261-262 don't list the flags shown for + and -.
        writes.update(_CLASSIC_FLAGS)


# SH-081266ENG-AF p.50, SH-082172CHN-C p.43, SH-082644ENG-E p.44,
# SH-082691ENG-F pp.42-43. The decimal and exponent input ranges differ.
# JY997D55801-AC pp.36-37 gives the FX5 single precision range and rounding.
def gx3_real_input(model, bits):
    if not model:
        return False
    family = _family(model)
    return family in _PAGES and (bits == 32 or (bits == 64 and family != 'iqf'))


def gx3_real_value(text, model, bits):
    """Resolve an E literal at the precision of its native source operand.

    Never use the Q/L storage token tables for GX Works3. Unknown CPUs and
    out-of-range numbers have no inferred value.
    """
    from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext
    from math import isfinite
    from struct import pack, unpack
    from plc.ordered_source import native_real_literal

    match = native_real_literal(text) if isinstance(text, str) and len(text) <= 512 else None
    if match is None or not gx3_real_input(model, bits):
        return None
    try:
        value = Decimal(match[1] + ('e' + match[2] if match[2] else ''))
        if not value:
            return None if value.is_signed() else 0.0
        magnitude = value.copy_abs()
        if _family(model) == 'iqf':
            low, high = Decimal.from_float(2.0 ** -126), Decimal.from_float(2.0 ** 128)
            if not low <= magnitude < high:
                return None
        else:
            if bits == 32:
                bounds = ('1.175494351E-38', '3.402823466E+38') if match[2] else ('1E-10', '999999900000')
            else:
                bounds = ('2.22507385850721E-308', '1.79769313486231E+308') if match[2] else ('1E-20', '999999999999999000000')
            if not Decimal(bounds[0]) <= magnitude <= Decimal(bounds[1]):
                return None
        with localcontext() as ctx:
            ctx.prec = 7 if bits == 32 else 15
            ctx.rounding = ROUND_HALF_UP
            number = float(+value)
        if bits == 32:
            number = unpack('<f', pack('<f', number))[0]
    except (DecimalException, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number else None


def _ql_real_in_range(match, bits):
    # SH-080809ENG-X pp.90-93. A CPU without a storage encoder still
    # has a known normal range. Never grant a storage mode from this check.
    from decimal import Decimal, DecimalException
    try:
        value = Decimal(match[1] + ('e' + match[2] if match[2] else ''))
        if not value:
            return not value.is_signed()
        exponent = 128 if bits == 32 else 1024
        return Decimal.from_float(2.0 ** (2 - exponent)) <= value.copy_abs() < Decimal(1 << exponent)
    except (DecimalException, ValueError, OverflowError):
        return False


def operand_issue(spec, args, model):
    """Check literal inputs of an exact native signature, never a structured alias."""
    import re
    from plc.ordered_source import native_real_literal
    if (not spec or not spec.contract_sources or 'operand_types' not in spec.verified_fields
            or not isinstance(args, (tuple, list)) or len(spec.operands) != len(args)):
        return None
    family = _family(model) if model else None
    op = spec.mnemonic
    # SH-080809ENG-X pp.195,197,248-258,304-305. AC pp.665,671-690,706.
    # K/H are converted by the FX5 DEADD family. The E operators and
    # EMOV/DEMOV use column E. Do not extend this to every real conversion.
    e_only = (family in (*_PAGES, 'ql')
              and re.fullmatch(r'(?:ED?(?:[+*/-]|MOV|CMP|ZCP)P?|(?:LD|AND|OR)ED?[<>=]{1,2})', op)
              or family == 'iqf' and op in ('DEMOV', 'DEMOVP'))
    for i, (operand, arg) in enumerate(zip(spec.operands, args)):
        if not isinstance(arg, str) or operand.role.value != 'read':
            continue
        text = arg.strip().upper()
        integer = re.fullmatch(r'K[+-]?[0-9]+|H[0-9A-F]+', text)
        reason = code = None
        if operand.data_type in ('real', 'lreal'):
            bits = 32 if operand.data_type == 'real' else 64
            if integer and e_only:
                code, reason = 'NATIVE_REAL_FORM', 'use an E constant for this real source'
            elif ((match := native_real_literal(text))
                  and ((gx3_real_input(model, bits) and gx3_real_value(text, model, bits) is None)
                       or (family == 'ql' and not _ql_real_in_range(match, bits)))):
                code, reason = 'NATIVE_REAL_RANGE', f'invalid {bits}-bit real input or notation range'
        elif integer and operand.integer_signed is not None:
            width = 32 if operand.data_type == 'dword' else 16
            signed = operand.integer_signed and text[0] == 'K'
            low = -(1 << (width - 1)) if signed else 0
            high = (1 << (width - int(signed))) - 1
            try:
                in_range = low <= int(text[1:], 10 if text[0] == 'K' else 16) <= high
            except ValueError:
                in_range = False
            if not in_range:
                code, reason = 'NATIVE_INTEGER_RANGE', f'{text[0]} input must be in {low}..{high}'
        if reason:
            return dict(code=code, severity='error', message=f'{op} on {model}: {reason}',
                        dimension='constraints.operand_range', operand_index=i, operand=arg,
                        sources=list(spec.contract_sources))
    return None
