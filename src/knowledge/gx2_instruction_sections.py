# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bind GX Works2 mnemonics to their own publication sections, ahead of worked examples."""
from __future__ import annotations

import re


# The older FX manuals use descriptive English headings instead of mnemonics.
# Their two section 2.5 leaves describe one OUT instruction.
_FX_BASIC = {
    '2.4': 'LD LDI', '2.5.1': 'OUT', '2.6': 'AND ANI', '2.7': 'OR ORI',
    '2.8': 'LDP LDF', '2.9': 'ANDP ANDF', '2.10': 'ORP ORF', '2.11': 'ORB',
    '2.12': 'ANB', '2.13': 'MPS MRD MPP', '2.14': 'MC MCR', '2.15': 'SET RST',
    '2.17': 'PLS PLF', '2.18': 'INV', '2.19': 'NOP', '2.20': 'END',
}
_PROCESS_NAMES = {'>': 'GT', '<': 'LT', '=': 'EQ', '>=': 'GE', '<=': 'LE'}
_REVISIONS = {
    'jy992d48301j': ('JY992D48301', 'J'), 'jy992d88101e': ('JY992D88101', 'E'),
    'fx3_programming_r': ('JY997D16601', 'R'), 'sh080316ei': ('SH080316E', 'I'),
}


def bind_gx2_sections(catalog):
    """Use same-edition bookmarks. A location identifies where to check a CPU, not its availability."""
    editions = {key for key, manual in catalog['manuals'].items()
                if key in _REVISIONS and (manual.get('manual_number'), manual.get('revision')) == _REVISIONS[key]}
    sections = {(r['manual_id'], r.get('section_number')): r for r in catalog['chapters']
                if r['manual_id'] in editions}
    bindings = {}
    for (manual, number), row in sections.items():
        title = row.get('section', '')
        if manual in {'jy992d48301j', 'jy992d88101e'}:
            names = _FX_BASIC.get(number, '').split()
            if number == '2.5.1':
                second = sections.get((manual, '2.5.2'))
                if second is None:
                    continue
                pages = sorted(set(row['pdf_pages'] + second['pdf_pages']))
                row = dict(row, section_number='2.5', section='2.5 Out',
                           outline_path=row['outline_path'][:-2] + ['2.5 Out'], pdf_pages=pages)
        elif manual == 'fx3_programming_r':
            if number == '10.1' and re.search(r'\bFNC\s*20\b.*\bADD\b', title):
                # The section 6.1 example has FNC 20 too, but omits the actual operand tables.
                names = ['ADD']
            elif re.fullmatch(r'7\.(?:[1-9]|1[0-5]) [A-Z]+(?:, [A-Z]+)*', title):
                names = title.split(' ', 1)[1].split(', ')
            else:
                continue
        else:
            # Process control instructions have a dot in LD and an underscore in ST.
            match = re.fullmatch(r'\d+\.\d+ S\.\s*(\w+|[<>=]+)', title)
            if not match:
                continue
            suffix = match[1]
            names = ['S.' + suffix, 'S_' + _PROCESS_NAMES.get(suffix, suffix)]
        for opcode in names:
            bindings[manual, opcode] = row

    for instruction in catalog['instructions']:
        key = instruction['manual_id'], instruction.get('opcode')
        if row := bindings.pop(key, None):
            instruction.update(row, title=row['section'])
    for (_, opcode), row in bindings.items():
        catalog['instructions'].append(dict(row, opcode=opcode, fnc_number='', title=row['section']))
