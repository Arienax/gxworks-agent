# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Read exact publication IDs cited by facts without adding new search hits.

The manuals cover particular modules or programming environments. A reference
to one of their pages must not by itself claim support for an entire CPU family.
"""

# Historical fact IDs and their exact counterparts in the search catalogue.
_ALIASES = {
    'sh080782engo': ('structured_fundamentals_o', 'SH080782ENG', 'O'),
    'jy997d34701m': ('fxcpu_basic_applied_m', 'JY997D34701', 'M'),
    'jy997d55401ag': ('fx5_application_ag', 'JY997D55401', 'AG'),
    'sh080781engag': ('gxworks2_structured_ag', 'SH080781ENG', 'AG'),
}

# Mitsubishi manual catalogue. Keys and filenames are case-sensitive on the
# download server. Limit resolution to these specific published revisions.
_PDFS = {
    'sh080049t': ('plc', '2023-11', 'MELSECNET/H, PLC to PLC network'),
    'ib0300202f': ('ssc', '2025-03', 'QD77GF Simple Motion Module, Positioning Control'),
    'ib0300203g': ('ssc', '2025-03', 'QD77GF Simple Motion Module, Network'),
    'sh080904chna': ('plc', '2010-04', 'MELSEC-Q/L 结构体编程手册（公共指令篇）'),
    'jy997d35401e': ('plc_fx', '2015-04', 'FX3U-CF-ADP User’s Manual'),
    'sh080169i': ('plc', '2004-06', 'SW6D5C-LLT-E Operating Manual'),
    'sh081167enge': ('plc', '2018-02', 'MELSEC-L Analog Input/Output Module'),
    'jy997d26101b': ('plc_fx', '2015-06', 'Discovering Control'),
    'sh080984engr': ('plc', '2024-11', 'GX Works2 Simple Project, Function Block'),
    'jy992d96401d': ('plc_fx', '2015-04', 'FX1N-1DA-BD'),
    'jy992d96201d': ('plc_fx', '2015-04', 'FX1N-2AD-BD'),
    'sh082625engh': ('plcf', '2025-10', 'MELSEC iQ-F FX5 Communication'),
    'jy992d47501p': ('plc_fx', '2000-10', 'FX0/FX0N Hardware Manual'),
    'sh080572engf': ('plc', '2018-09', 'PROFIBUS-DP Master Module'),
    'jy992d83901p': ('plc_fx', '2015-04', 'FX1S Hardware Manual'),
    'jy992d49001f': ('plc_fx', '2015-04', 'FX0N-3A User’s Guide'),
    'jy992d55301h': ('plc_fx', '2000-10', 'FX0S Hardware Manual'),
    'jy992d69901e': ('plc_fx', '2003-04', 'FX Communication, RS-232C/RS-485'),
}
_NEWS = {
    'plcd454': ('PLC-D-454', '2003-05', '2003-05', 'ja', 'plc/plc-d-454', 'QJ71E71 ラインナップ変更'),
    't090009': ('T09-0009', '2002-05', '2002-05', 'en', 'plc/t09-0009', 'QJ71E71-100 upgrade'),
    'fam_a_0025a': ('FAM-A-0025-A', 'A', '2021-09', 'en', 'plc_fx/fam-a-0025', 'FX1 to FX3G replacement'),
}


def bulletin_url(key):
    if key in _NEWS:
        return ('https://www.mitsubishielectric.com/fa/document/technews/'
                + _NEWS[key][4] + '/' + key.replace('_', '') + '.pdf')


def cited_publication(key, manuals):
    if key in _ALIASES:
        primary, number, version = _ALIASES[key]
        doc = manuals.get(primary, {})
        if (doc.get('manual_number', '').replace('-', '') == number and doc.get('revision') == version):
            return doc
        return None
    if key in _PDFS:
        section, date, title = _PDFS[key]
        stem = key[:-1]
        return dict(manual_number=stem.upper(), revision=key[-1].upper(), published=date,
                    language='zh' if stem.endswith('chn') else 'en', manual_type='reference', title=title,
                    plc_models=[], official_url='https://dl.mitsubishielectric.com/dl/fa/document/manual/'
                    f'{section}/{stem}/{key}.pdf')
    if key in _NEWS:
        number, version, date, lang, _, title = _NEWS[key]
        return dict(manual_number=number, revision=version, published=date, language=lang, title=title,
                    plc_models=[], manual_type='technical_bulletin', official_url=bulletin_url(key))
    if key == 'fx3_programming_zh_p':
        from knowledge.gx3_control_manuals import CHINA_CARDS
        return dict(manual_number='JY997D19401', revision='P', published='2016-07', language='zh',
                    title='FX3S、FX3G、FX3GC、FX3U、FX3UC 编程手册', manual_type='programming', cache_only=True,
                    plc_models=['FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC'], official_url=(
                        'https://www.mitsubishielectric-fa.cn/site/download?class_name=WFPSourceManualModel&id='
                        + str(CHINA_CARDS[key])))
    return None
