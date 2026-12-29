# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native LD comparison contacts. Source operands never include a result coil."""

from plc.native_storage import _families

_CONNECTORS = ('LD', 'AND', 'OR')
_SIGNS = {'=': 'EQ', '<>': 'NE', '>': 'GT', '<': 'LT', '>=': 'GE', '<=': 'LE'}
_WIDTH = {'': 16, 'D': 32, 'E': 32, 'ED': 64}
# PDF, not printed page numbers, for LD/AND/OR comparisons of increasing precision.
_PAGES = {
    'ql': (191, 193, 195, 197), 'iqf': (195, 198, 665),
    'iqr': (220, 222, 867, 869), 'lh': (200, 202, 801, 803),
    'mx_r': (258, 260, 835, 837), 'mx_f': (264, 266, 841, 844),
}


def forms():
    for i, connector in enumerate(_CONNECTORS):
        for symbol, comparison in _SIGNS.items():
            for family, table in _PAGES.items():
                for modifier, page in zip(_WIDTH, table):
                    unsigned = family != 'ql' and modifier in ('', 'D')
                    for suffix in (('', '_U') if unsigned else ('',)):
                        # Include the double precision caution about the
                        # fifteenth significant digit on the following page.
                        extra = modifier == 'ED' or (family == 'mx_f' and modifier == 'E')
                        pages = tuple(range(page, page + 2 + int(extra)))
                        yield connector + modifier + symbol + suffix, family, comparison, modifier, pages
            # R pp.83-84 lists the applicable FNC numbers and ten CPU
            # columns. Both native widths share each instruction diagram.
            for name in ('fx1n', 'fx2n', 'fx3'):
                page = 656 + 2 * i
                for modifier in ('', 'D'):
                    yield connector + modifier + symbol, name, comparison, modifier, (83, 84, page, page + 1)


def contracts(manuals, existing):
    from plc.native_scope import native_exclusion
    declared = {(m, row['instruction']['mnemonic']) for row in existing
                for m in row.get('cpus', [row.get('cpu')]) if 'instruction' in row}
    for op, group, comparison, modifier, pages in forms():
        models = sorted(m for m, key in _families().items()
                        if key == group and (m, op) not in declared and not native_exclusion(op, m))
        if not models:
            continue
        width = _WIDTH[modifier]
        floating = 'E' in modifier
        kind = {'': 'word', 'D': 'dword', 'E': 'real', 'ED': 'lreal'}[modifier]
        pins = [dict(name=name, data_type=kind, role='read', optional=False,
                     word_count=width // 16, digit_groups_max=0 if floating else width // 4,
                     integer_signed=None if floating else not op.endswith('_U')) for name in ('S1', 'S2')]
        book = manuals['fx3' if group in ('fx1n', 'fx2n') else group]
        yield dict(method='reviewed-manual-contract-v1', cpus=models,
                   instruction=dict(mnemonic=op, category='condition', semantic_kind='comparison',
                                    canonical_op='COMPARE_' + comparison, cpu_support=models,
                                    contract_level='signature', arity=dict(min=2, max=2), operands=pins),
                   native_order=['S1', 'S2'], instruction_width=width,
                   verified_fields=['arity', 'operand_order', 'operand_roles', 'operand_types',
                                    'form_identity', 'execution_form', 'instruction_width'],
                   execution_form='continuous',
                   sources=[dict(book, pdf_page=p, models=models) for p in pages])
