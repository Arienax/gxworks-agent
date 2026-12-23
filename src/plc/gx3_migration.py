# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-backed ST migration findings for FX3 to FX5 and Q/L to iQ-R."""
from plc.st_validation import inspect_st_program
from plc.target_identity import SERIES_IQF, SERIES_IQR, SERIES_L, SERIES_Q, gx3_target_identity, target_series
from plc.target_support import normalize_target_cpu


_TYPE_CODES = {'GX3_MIXED_WORD_INT', 'GX3_ASSIGNMENT_TYPE', 'GX3_IMPLICIT_INT_REAL'}
_FX5_TYPES = 'JY997D55701-M PDF pp. 51–53, 61–62'
_IQR_TYPES = 'SH-081265ENG-R PDF pp. 55–58, 67–68'
_FX5_MIGRATION = 'SH-082703ENG-C PDF pp. 143, 158, 160, 166'
_IQR_MIGRATION = 'L08510ENG-I PDF pp. 535–536; SH-082488ENG-J PDF pp. 422, 432, 436'


def check_gx3_migration(source, *, source_cpu, target_cpu, language='st', project_context=None):
    """Return only applicable migration findings. Context describes the target project."""
    source_model = normalize_target_cpu(source_cpu)
    target_model = normalize_target_cpu(target_cpu)
    target = gx3_target_identity(target_model)
    source_series, _ = target_series(source_model) or (None, None)
    if target is None:
        return []
    fx_to_fx5 = source_model.startswith('FX3') and target[0] == SERIES_IQF
    ql_to_r = source_series in {SERIES_Q, SERIES_L} and target[0] == SERIES_IQR
    if not (fx_to_fx5 or ql_to_r):
        return []

    report = inspect_st_program(source, plc_model=target_model, language=language, project_context=project_context)
    findings = []
    for item in report['findings']:
        code = item['code']
        fix = item.get('suggested_fix')
        if code in _TYPE_CODES or fx_to_fx5 and code == 'GX3_FB_OUTPUT_ASSOCIATION':
            citation = _FX5_TYPES if fx_to_fx5 else _IQR_TYPES
        elif ql_to_r and code == 'GX3_LST_UNALLOCATED':
            citation = _IQR_MIGRATION
        elif ql_to_r and code == 'GX3_OUTHS_UNAVAILABLE':
            citation = 'SH-081266ENG-AF PDF pp. 174–175; JY997D55801-AB PDF pp. 136–137'
        elif code == 'GX3_DEVICE_UNAVAILABLE':
            address = item['device'].split('.')[0]
            if fx_to_fx5 and address in {'M8000', 'D8000'}:
                citation = _FX5_MIGRATION
                fix = ('Use SM8000 for the FX RUN monitor or SM400 for an always-ON contact.' if address == 'M8000'
                       else 'Check the watchdog setting and use its FX-compatible SD8000 mapping.')
            elif ql_to_r and address in {'SM8000', 'SD8000'}:
                citation = _IQR_MIGRATION
                fix = 'Use the iQ-R special relay or register for the original device function.'
            else:
                continue
        else:
            continue
        findings.append(dict(code=code, severity=item['severity'], message=item['message'],
                             manual_citation=citation, suggested_fix=fix, offset=item['offset']))

    if fx_to_fx5:
        for call in report['calls']:
            if call['name'] == 'ZRN' and call['kind'] == 'instruction':
                findings.append(dict(code='GX3_ZRN_MIGRATION', severity='warning',
                    message=f'{target_model} uses DSZR for the FX3 ZRN zero return',
                    manual_citation='SH-082703ENG-C PDF pp. 142, 146; plc_models.json (FX5 positioning)',
                    suggested_fix='Use DSZR with the same operands and verify the homing parameters.', offset=call['offset']))
    return sorted(findings, key=lambda finding: finding['offset'])
