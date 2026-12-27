# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""GX Works3 signed, unsigned and floating-point conversions, including pulse forms."""

from plc.native_storage import _families

# PDF starts in JY997D55801-AC, SH-081266ENG-AF, SH-082172CHN-C,
# SH-082644ENG-E and SH-082691ENG-F. No DBL family in the FX5 table.
_ROOTS = (
    'FLT2INT', 'FLT2UINT', 'FLT2DINT', 'FLT2UDINT', 'DBL2INT', 'DBL2UINT', 'DBL2DINT', 'DBL2UDINT',
    'INT2UINT', 'INT2DINT', 'INT2UDINT', 'UINT2INT', 'UINT2DINT', 'UINT2UDINT',
    'DINT2INT', 'DINT2UINT', 'DINT2UDINT', 'UDINT2INT', 'UDINT2UINT', 'UDINT2DINT',
    'INT2FLT', 'UINT2FLT', 'DINT2FLT', 'UDINT2FLT', 'DBL2FLT',
    'INT2DBL', 'UINT2DBL', 'DINT2DBL', 'UDINT2DBL', 'FLT2DBL',
)
_STARTS = {
    'iqf': (*range(332, 340, 2), 0, 0, 0, 0, *range(340, 352), 691, 692, 693, 694, 0, 0, 0, 0, 0, 0),
    'iqr': (*range(423, 463, 2), *range(904, 924, 2)),
    'lh': (*range(396, 436, 2), 838, 839, 840, 842, 844, 846, 847, 848, 849, 850),
    'mx_r': (*range(400, 440, 2), 864, 865, 866, 868, 870, 872, 873, 874, 875, 876),
    'mx_f': (*range(407, 447, 2), 871, 872, 873, 875, 877, 879, 880, 881, 882, 883),
}
# GX Works3 1.130.0.1 accepts D0:U and rejects D0:UD for UINT2FLT
# on FX5U. AC p.692 and AB p.690 print ANY32_U beside the 16-bit
# unsigned input. The range, device width and instruction name agree.
TYPES = {
    'INT': ('word', 1, True, 'INT'), 'UINT': ('word', 1, False, 'WORD'),
    'DINT': ('dword', 2, True, 'DINT'), 'UDINT': ('dword', 2, False, 'DWORD'),
    'FLT': ('real', 2, None, 'REAL'), 'DBL': ('lreal', 4, None, 'LREAL'),
}


def _pages(family, root, page):
    if family == 'iqf':
        two = root.startswith('FLT2')
    else:
        two = (family == 'iqr' or root.split('2')[1] not in ('FLT', 'DBL')
               or root in ('DINT2FLT', 'UDINT2FLT', 'DBL2FLT')
               or root == 'FLT2DBL' and family.startswith('mx_'))
    return (page, page + 1) if two else (page,)


FORMS = {(op, family): (root, _pages(family, root, page))
         for family, pages in _STARTS.items()
         for root, page in zip(_ROOTS, pages, strict=True) if page
         for op in (root, root + 'P')}
OPCODES = frozenset(op for op, _ in FORMS)


def qualified(op, model):
    if op in OPCODES:
        family = _families().get(model)
        if form := FORMS.get((op, family)):
            return family, *form


def layout(root):
    def slot(name, role, kind):
        data_type, words, signed, _ = TYPES[kind]
        return dict(name=name, role=role, optional=False, data_type=data_type, word_count=words,
                    digit_groups_max=words * 4 if signed is not None else 0, integer_signed=signed)
    source, target = root.split('2')
    return [slot('S', 'read', source), slot('D', 'write', target)]


def contracts(manuals):
    from plc.ql_data import native_contract
    for (op, family), (root, pages) in FORMS.items():
        cpus = sorted(m for m, group in _families().items() if group == family)
        yield native_contract(op, layout(root), cpus, op != root, manuals[family], pages)


def flag_writes(spec, op, args, model):
    # AC pp.333/335/337/339. These are possible writes. Out-of-range
    # input leaves the destination unchanged. Other series have different
    # rounding/error rules, including for their single-precision inputs.
    if (len(args) == 2 and op.startswith('FLT2') and (form := qualified(op, model))
            and form[0] == 'iqf' and spec and spec.supports_cpu(model)
            and any(s.get('manual') == 'JY997D55801' and s.get('revision') == 'AC'
                    and s.get('pdf_page') in form[2] for s in spec.contract_sources)):
        return ('SM700', 'SM8020', 'SM8021', 'SM8022')
    return ()
