# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exact-target page locations shared with the GX3 standard scan profiles."""
from __future__ import annotations

from plc.runtime_semantics import gx3_scan_groups

# The China portal uses publication cards, not the direct PDF download service.
# These entries can be read from an existing official PDF, never via a redirect.
CHINA_CARDS = {
    'sh082160chne': 1196, 'sh082170chnh': 1199, 'sh082171chnc': 1200, 'sh082172chnc': 1201,
}


def _publication(key, number, revision, title, date, models, kind, directory):
    if key in CHINA_CARDS:
        url = ('https://www.mitsubishielectric-fa.cn/site/download?class_name=WFPSourceManualModel&id='
               + str(CHINA_CARDS[key]))
    else:
        stem = number.lower().replace('-', '').replace('(eng)', '')
        url = f'https://dl.mitsubishielectric.com/dl/fa/document/manual/{directory}/{stem}/{key}.pdf'
    return dict(manual_number=number, revision=revision, title=title, published=date,
                language='zh' if key in CHINA_CARDS else 'en', manual_type=kind,
                plc_models=list(models), priority=100, official_url=url,
                **({'cache_only': True} if key in CHINA_CARDS else {}))


def _register(catalog, groups):
    manuals = catalog['manuals']
    models = groups['lh']['models']
    for key, number, rev, title, date, kind in (
        ('sh082160chne', 'SH-082160CHN', 'E', 'CPU模块用户手册(入门篇)', '2024-03', 'cpu_function'),
        ('sh082170chnh', 'SH-082170CHN', 'H', 'CPU模块用户手册(应用篇)', '2024-03', 'cpu_function'),
        ('sh082171chnc', 'SH-082171CHN', 'C', '编程手册(程序设计篇)', '2022-10', 'programming'),
        ('sh082172chnc', 'SH-082172CHN', 'C', '编程手册(CPU模块用指令/通用FUN/通用FB篇)', '2023-04', 'programming'),
    ):
        manuals[key] = _publication(key, number, rev, 'MELSEC iQ-L ' + title, date, models, kind, None)
    for family in ('mx_r', 'mx_f', 'mx_fs'):
        group = groups[family]
        for role, kind, title in (('instructions', 'programming', 'Programming Manual'),
                                  ('devices', 'cpu_function', "User's Manual")):
            source = group[role]
            key = source['manual_id']
            models = list(group['models'])
            if role == 'instructions' and group.get('instruction_group'):
                manuals[key]['plc_models'].extend(models)
                continue
            label = 'MX-R Model' if family == 'mx_r' else 'MX-F Model'
            if family == 'mx_fs':
                label += ' (with Safety Functions)'
            manuals[key] = _publication(key, source['manual_number'], source['revision'],
                                        f'MELSEC MX Controller {label} {title}',
                                        '2026-07' if family == 'mx_fs' else '2026-10', models, kind, 'mxc')
    manuals['ib1501452engg'] = _publication(
        'ib1501452engg', 'IB-1501452', 'G', 'C80 Series Connection and Setup Manual',
        '2022-12', ['R16NCCPU'], 'cpu_function', 'cnc')


def extend_control_catalog(catalog):
    """Add table-of-contents metadata, without including any manual text."""
    groups = {group['id']: group for group in gx3_scan_groups()}
    _register(catalog, groups)
    existing = {(row['manual_id'], row['opcode']) for row in catalog['instructions']}
    # FX5 p.843 contains two adjacent tables. System clock is the first;
    # the scan-information table starts at SM522.
    catalog['devices'][:] = [row for row in catalog['devices']
                             if not (row['manual_id'] == 'fx5_application_ag'
                                     and row.get('device') in {'SM409', 'SM410', 'SM411', 'SM412', 'SM413'}
                                     and row['pdf_pages'] == [843])]

    def location(key, title, pages, parent):
        return dict(manual_id=key, section=title, section_number='', outline_path=[parent, title],
                    pdf_pages=list(pages))

    for key, title, pages in (
        ('sh082160chne', '编程规格', [34]), ('sh082160chne', '程序的执行', [58]),
        ('sh082171chnc', '梯形图语言', [41, 42]), ('sh082171chnc', 'ST语言', [47]),
        ('sh082170chnh', '扫描执行类型程序', [43]), ('sh082170chnh', '变址寄存器设置', [507, 508]),
        ('ib1501452engg', 'R16NCCPU-S1 and PLC CPU', [29]),
        ('ib1501452engg', 'PLC CPU Initial Setup', [158, 159]),
    ):
        catalog['chapters'].append(location(key, title, pages, catalog['manuals'][key]['title']))
    for family, group in groups.items():
        prog = group['instructions']['manual_id']
        app = group['devices']['manual_id']
        catalog['devices'].append(dict(location(app, 'Index Register (Z/LZ)', group['index_pages'], 'Devices'),
                                       family='INDEXED'))
        for kind, prefix in (('timer', 'T'), ('counter', 'C')):
            row = location(app, kind.title() + ' operating conditions', group[kind]['device_pages'], 'Devices')
            catalog['devices'].append(dict(row, family=prefix, control_device=True))
        for source in (group['instructions'], group['devices']):
            manual = catalog['manuals'].get(source['manual_id'])
            if not manual or (manual['manual_number'], manual['revision']) != (
                    source['manual_number'], source['revision']):
                raise ValueError('GX3 control page and catalog revision disagree')
        chapter = {'iqf': 6, 'iqr': 5, 'lh': 5, 'mx_r': 11, 'mx_f': 11, 'mx_fs': 11}[family]
        for entry in (() if group.get('instruction_group') else group['forms']):
            section = entry['section']
            if section in {'Timer', 'Counter'}:
                parent = f'{chapter}.3 Output Instructions'
            elif 'MOV' in entry['names'] or 'DMOV' in entry['names']:
                parent = f'{chapter + 1} BASIC INSTRUCTIONS'
            else:
                parent = f'{chapter} SEQUENCE INSTRUCTIONS'
            row = location(prog, section, entry['pdf_pages'], parent)
            if family in {'lh', 'mx_r', 'mx_f'}:
                catalog['chapters'].append(row)
            for op in entry['names']:
                if (prog, op) not in existing and op not in {'OUT_C', 'OUT_T'}:
                    catalog['instructions'].append(dict(row, title=section, opcode=op, fnc_number=''))
        clock = group['system_relays']['pdf_pages'][-1]
        for number in (400, 401, 402, 403, 409, 410, 411, 412, 413):
            page = 843 if family == 'iqf' else clock
            title = 'RUN monitor and initial pulse' if number < 409 else 'System clock'
            row = location(app, 'Special relays – ' + title, [page], 'Special relays')
            catalog['devices'].append(dict(row, family='SM', device=f'SM{number}'))
        if family == 'iqf':
            for number in (8000, 8001, 8002, 8003):
                row = location(app, 'RUN monitor and initial pulse', [861], 'Special relays')
                catalog['devices'].append(dict(row, family='SM', device=f'SM{number}'))
            for number in (8011, 8012, 8013, 8014):
                row = location(app, 'Clock pulses', [150, 862], 'Special relays')
                catalog['devices'].append(dict(row, family='SM', device=f'SM{number}'))
        if family in {'lh', 'mx_r', 'mx_f', 'mx_fs'}:
            device_list = group['devices']['pdf_pages'][-2]
            for prefix in ('X', 'Y', 'M', 'B', 'L', 'W', 'D', 'SM'):
                row = location(app, f'Device list ({prefix})', [device_list], 'Devices')
                catalog['devices'].append(dict(row, family=prefix))
