# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Standard ladder result operators and inverted edge contacts."""

from plc.ql_data import native_contract


INVERTED = frozenset(('LDPI', 'LDFI', 'ANDPI', 'ANDFI', 'ORPI', 'ORFI'))
RESULT = frozenset(('INV', 'MEP', 'MEF'))


def _declaration(op, cpus, book, pages):
    contact = op in INVERTED
    operand = dict(name='S', role='read', data_type='bit', bit_count=1, word_count=1, optional=False)
    entry = native_contract(op, [operand] if contact else [], sorted(cpus), False, book, pages)
    entry['instruction'].update(category='condition', semantic_kind='contact' if contact else 'control')
    return entry


def contracts(manuals):
    from plc.gx2_scan_facts import _QL
    from plc.runtime_semantics import gx3_scan_groups
    for group in gx3_scan_groups():
        book = manuals[group.get('instruction_group', group['id'])]
        for row in group['forms']:
            for op in row['names']:
                if op in INVERTED or op in RESULT:
                    yield _declaration(op, group['models'], book, row['pdf_pages'])
    for op in sorted(RESULT):
        yield _declaration(op, [m for m in _QL if '/' not in m], manuals['ql'],
                           [146, 147] if op == 'INV' else [148, 149])
        yield _declaration(op, ['FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'], manuals['fx3'],
                           [73, 210] if op == 'INV' else [73, 211, 212])
