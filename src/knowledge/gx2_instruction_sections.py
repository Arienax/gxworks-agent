# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bind GX Works2 mnemonics to their own publication sections, ahead of worked examples."""
from __future__ import annotations

import re

from plc.fx_native import fx1_fnc_forms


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


def _fx1_sections(catalog):
    """Use the Japanese editions named for FX1 in JY997D16901-R p.114."""
    manuals = catalog['manuals']
    english = manuals['jy992d48301j']
    english['plc_models'] = [cpu for cpu in english['plc_models'] if cpu != 'FX1']
    for key, number, version, date, title in (
        ('jy992d59101c', 'JY992D59101', 'C', '1999-12', 'FX0/FX0S/FX0N/FX1/FX2/FX2C Programming Manual'),
        ('jy992d58801b', 'JY992D58801', 'B', '1997-01', 'FX1 Handy Manual'),
    ):
        manuals[key] = dict(manual_number=number, revision=version, title=title,
                            published=date, language='ja', manual_type='programming',
                            plc_models=['FX1'], priority=100, official_url=(
                                'https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/'
                                + number.lower() + '/' + key + '.pdf'))
    manuals['jy992d59101c']['plc_models'].extend(['FX0', 'FX0S', 'FX0N', 'FXU', 'FX2C'])
    # Appendix 2.3 also lists the CPU capability columns. Its last column
    # describes the simulator and must never stand in for CPU support.
    manuals['sh080468engp'] = dict(
        manual_number='SH080468ENG', revision='P', title='GX Simulator Version 7 Operating Manual',
        published='2021-10', language='en', manual_type='simulation',
        plc_models=['FX0', 'FX0S', 'FX0N', 'FX1', 'FXU', 'FX2C', 'FX1S', 'FX1N',
                    'FX1NC', 'FX2N', 'FX2NC', 'FX3G', 'FX3U', 'FX3UC'],
        priority=30, official_url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/'
                                  'sh080468eng/sh080468engp.pdf')
    for opcode, page, models in (
            ('BMOV', 148, ['FX0N']), ('PID', 257, ['FXU', 'FX2C']),
            ('RS', 239, ['FX0N', 'FXU']), ('ASCI', 249, ['FX0N', 'FXU']),
            ('HEX', 251, ['FX0N', 'FXU']), ('CCD', 253, ['FX0N', 'FXU'])):
        title = f'{opcode} / CPU versions'
        catalog['instructions'].append(dict(
            manual_id='jy992d59101c', section=title, section_number='6', title=title,
            outline_path=[title], pdf_pages=[page], plc_models=models, opcode=opcode, fnc_number=''))

    def row(title, number, pages, key='jy992d59101c'):
        return dict(manual_id=key, section=title, section_number=number,
                    outline_path=[title], pdf_pages=list(pages), plc_models=['FX1'])

    for section, ops, pages in (
        ('3-2', 'LD LDI OUT', [62]), ('3-3', 'AND ANI', [63]), ('3-4', 'OR ORI', [64]),
        ('3-5', 'ORB', [65]), ('3-6', 'ANB', [66]), ('3-7', 'MPS MRD MPP', [67, 68, 69]),
        ('3-8', 'MC MCR', [71, 72]), ('3-9', 'PLS PLF', [73]), ('3-10', 'SET RST', [74]),
        ('3-12', 'NOP END', [76]), ('4-1', 'STL RET', [81, 82]),
    ):
        for opcode in ops.split():
            title = 'FX1 / ' + ops
            evidence = [*pages, 75] if opcode in {'OUT', 'RST'} else pages
            catalog['instructions'].append(dict(row(title, section, evidence),
                                                opcode=opcode, title=title, fnc_number=''))
    for opcode, fnc, page, card in fx1_fnc_forms():
        title = f'FX1 / FNC {fnc:02d} {opcode}'
        catalog['instructions'].append(dict(row(title, '6', [page]),
                                            opcode=opcode, title=title, fnc_number=str(fnc)))
        catalog['instructions'].append(dict(row(title, '9', [card], 'jy992d58801b'),
                                            opcode=opcode, title=title, fnc_number=str(fnc)))
    # For absent edge contacts the complete instruction list is the primary
    # evidence. Never point to an implementation for FX2N as an FX1 section.
    for opcode in 'LDP LDF ANDP ANDF ORP ORF INV'.split():
        title = 'FX1 / basic instruction list (applicability)'
        catalog['instructions'].append(dict(row(title, '3-1', [61]), opcode=opcode,
                                            title=title, fnc_number=''))
    for family, pages in {'X': [29, 31], 'Y': [29, 31], 'M': [29], 'S': [29],
                          'D': [29, 55], 'V': [29, 57], 'Z': [29, 57],
                          'T': [29, 37], 'C': [29, 43, 44, 47], 'P': [29, 59]}.items():
        title = 'FX1 / Devices / ' + family
        catalog['devices'].append(dict(row(title, '2', pages), family=family))
        catalog['devices'].append(dict(row('FX1 / Specifications', '1-5', [18], 'jy992d58801b'),
                                       family=family))


def _fx1nc_sections(catalog):
    # JY992D62001-S explicitly names FX1NC. The English E-edition
    # summary for the other FX CPUs does not resolve every FX1NC limit.
    models = ['FX1S', 'FX1N', 'FX2N', 'FX1NC', 'FX2NC']
    key = 'jy992d62001s'
    catalog['manuals'][key] = dict(
        manual_number='JY992D62001', revision='S', published='2015-04', language='ja',
        title='FX1S, FX1N, FX2N, FX1NC, FX2NC Programming Manual', manual_type='programming',
        plc_models=models, priority=91, official_url='https://dl.mitsubishielectric.com/dl/fa/document/'
                                                   'manual/plc_fx/jy992d62001/jy992d62001s.pdf')
    # Page numbers locate the relevant comparison table, including
    # unavailable forms. They do not by themselves admit any instruction.
    for fnc, op, pages in (
            (15, 'BMOV', [189, 190]), (16, 'FMOV', [191]), (38, 'SFWR', [212, 213]),
            (39, 'SFRD', [212, 213]), (88, 'PID', [296, 297]), (169, 'HOUR', [371, 372])):
        title = f'FNC {fnc} {op}'
        catalog['instructions'].append(dict(
            manual_id=key, section=title, section_number='6', title=title, outline_path=[title],
            pdf_pages=pages, plc_models=models, opcode=op, fnc_number=str(fnc)))
    for device in ('M8020', 'M8021', 'M8022', 'M8024', 'M8025', 'M8026', 'M8027', 'M8028', 'M8029'):
        catalog['devices'].append(dict(
            manual_id=key, pdf_pages=[388], section='Special relays', section_number='7',
            outline_path=['Special relays'], family='M', plc_models=models, device=device))


def _redundant_refresh(catalog):
    key = 'sh080486engaa'
    models = ['Q12PRH', 'Q25PRH']
    catalog['manuals'][key] = dict(
        manual_number='SH080486ENG', revision='AA', title="QnPRHCPU User's Manual (Redundant System)",
        published='2024-06', language='en', manual_type='cpu_function', plc_models=models, priority=50,
        official_url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/sh080486eng/sh080486engaa.pdf')
    title = 'Restrictions on Use of COM and ZCOM Instructions'
    row = dict(manual_id=key, pdf_pages=[308, 309], section=title, section_number='7.1 (7)',
               outline_path=['Programming cautions', title], plc_models=models)
    catalog['chapters'].append(row)
    for opcode in ('COM', 'S.ZCOM', 'SP.ZCOM', 'S_ZCOM_J', 'S_ZCOM_U', 'SP_ZCOM_J', 'SP_ZCOM_U'):
        catalog['instructions'].append(dict(row, opcode=opcode, fnc_number='', title=title))



def _shared_memory(catalog):
    from plc.gx2_scan_facts import _BASIC, _QH, _QU
    key = 'sh080485engv'
    models = sorted(m for m in _BASIC | _QH | _QU if '/' not in m and not m.endswith('PRH'))
    catalog['manuals'][key] = dict(
        manual_number='SH080485ENG', revision='V', title="QCPU User's Manual (Multiple CPU System)",
        published='2019-04', language='en', manual_type='cpu_function', plc_models=models, priority=50,
        official_url='https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/sh080485eng/sh080485engv.pdf')
    for label, number, pages, scope in (
        ('Multiple CPU system exclusions', '', [17], ['Q00J', 'Q00UJ']),
        ('I/O numbers of CPU modules', '2.2.2', [34], models),
        ('CPU shared memory read/write instructions', '6.1.3', [156, 162], models),
    ):
        row = dict(manual_id=key, pdf_pages=pages, section=label, section_number=number,
                   outline_path=['Multiple CPU system', label], plc_models=scope)
        catalog['chapters'].append(row)
        if number == '2.2.2':
            continue
        for op in 'FROM FROMP DFRO DFROP TO TOP DTO DTOP S.TO SP.TO S_TO SP_TO'.split():
            catalog['instructions'].append(dict(row, opcode=op, title=label, fnc_number=''))


def _ipd_serial_table(catalog):
    # The older heading on the left in SH080316E-I p.131 ends in "or".
    # The corresponding Chinese edition finishes that comparison, but
    # predates QnUDPV. Do not apply the earlier range to those CPUs.
    from knowledge.gx3_control_manuals import _publication
    key = 'sh080449chnb'
    models = ['Q02PH', 'Q06PH', 'Q12PH', 'Q25PH', 'Q12PRH', 'Q25PRH']
    manual = _publication(key, 'SH-080449CHN', 'B', 'QnPHCPU/QnPRHCPU 编程手册(过程控制指令篇)',
                          '2008-05', models, 'process_instruction', None)
    manual['priority'] = 80
    catalog['manuals'][key] = manual
    title = '9.5 I-PD 控制 (S.IPD)'
    row = dict(manual_id=key, pdf_pages=list(range(121, 129)), section=title, section_number='9.5',
               outline_path=['9 控制运算指令', title])
    catalog['chapters'].append(row)
    catalog['instructions'].append(dict(row, opcode='S.IPD', title=title, fnc_number=''))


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
    if 'jy992d48301j' in editions and 'FX1' in catalog['manuals']['jy992d48301j'].get('plc_models', []):
        _fx1_sections(catalog)
    if 'jy992d88101e' in editions and 'jy992d62001s' not in catalog['manuals']:
        _fx1nc_sections(catalog)
    if 'sh080316ei' in editions:
        _ipd_serial_table(catalog)
    if catalog['manuals'].get('sh080809engx', {}).get('revision') == 'X':
        _shared_memory(catalog)
        if 'sh080486engaa' not in catalog['manuals']:
            _redundant_refresh(catalog)


def select_transfer_pages(candidates, opcodes, query, model, language):
    """Select chapter 9 for an explicit CPU I/O number in a native FROM or TO.

    An unknown address, multiple targets or an ST argument list cannot pick
    one overload. Keep both instruction references in those cases.
    """
    from plc.gx2_scan_facts import _QL, _QH
    from plc.native_scope import shared_memory_target

    if model not in _QL:
        return set()
    transfers = set(opcodes) & set('FROM FROMP DFRO DFROP TO TOP DTO DTOP'.split())
    if language not in ('', 'ladder'):
        return transfers
    for target in transfers:
        tokens = re.findall(r'(?<![\w.])' + target + r'\s+([^\s,;]+)', query, re.I)
        if not tokens or any((n := shared_memory_target(target, model, [token])) is None
                             or not 0x3E0 <= n <= 0x3E3 for token in tokens):
            continue
        key = 'instruction', target
        result = []
        for rank, row, terms, legacy in candidates.get(key, ()):
            book, first = row['manual_id'], row['pdf_pages'][0]
            if book == 'sh080809engx' and first in (860, 865):
                if first == 865 and model in _QH and target in ('FROM', 'FROMP'):
                    row = dict(row, pdf_pages=[865, 868, 869])
                rank = (True, 30, *rank[2:])
            elif book == 'sh080485engv' and first == 17:
                rank = (True, 29, *rank[2:])
            result.append((rank, row, terms, legacy))
        if result:
            candidates[key] = result
    return transfers
