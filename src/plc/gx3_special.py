# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Address-level SM/SD access. Separate a CPU's numbering from control rights."""
from collections.abc import Mapping
from functools import lru_cache
from itertools import groupby
from typing import NamedTuple


class _Row(NamedTuple):
    pages: tuple
    models: str
    permission: str


_IQF = {'FX5S': 'S', 'FX5UJ': 'J', 'FX5U': 'U', 'FX5UC': 'C'}
_MODES = {'R': 'read', 'W': 'write', 'R/W': 'read_write', 'U': 'read_write',
          'B': 'read_write', '?': 'conditional'}


def _decode(table, *, iqf):
    result = {}
    for line in table.splitlines():
        if iqf:
            pages, prefix, models, mode, numbers = line.split()
            group = ''
        else:
            group, prefix, mode, pages, numbers = line.split()
            models = ''
        row = _Row(tuple(map(int, pages.split(','))), models, mode)
        block = result.setdefault(group, {})
        for part in numbers.split(','):
            lo, _, hi = part.partition('-')
            if int(hi or lo) < int(lo):
                raise ValueError(f'Invalid {group} interval {part}')
            for n in range(int(lo), int(hi or lo) + 1):
                if (prefix, n) in block:
                    raise ValueError(f'Duplicate {group} special device {prefix}{n}')
                block[prefix, n] = row
    return result


@lru_cache(maxsize=1)
def _iqf_rows():
    from plc.iqf_permissions import IQF_PERMISSIONS
    return _decode(IQF_PERMISSIONS, iqf=True)['']


@lru_cache(maxsize=1)
def _standard_rows():
    from plc.gx3_setting_sides import STANDARD_PERMISSIONS
    return _decode(STANDARD_PERMISSIONS, iqf=False)


@lru_cache(maxsize=1)
def _standard_models():
    from plc.runtime_semantics import gx3_scan_groups
    from plc.gx3_setting_sides import PUBLICATIONS
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    result = {}
    for group in gx3_scan_groups():
        if group['id'] == 'iqf':
            continue
        for model in group['models']:
            source = SOURCE_DEVICE_PROFILES[model]['sources'][0]
            book = (source['manual'], source['revision'])
            tag = next(label for label, pub in PUBLICATIONS.items() if pub == book)
            if tag == 'RN' and model.endswith('SFCPU'):
                tag = 'SF'
            result[model] = tag
    return result


def add_mx_ranges(profile):
    from plc.gx3_setting_sides import PUBLICATIONS
    source = profile['sources'][0]
    book = (source['manual'], source['revision'])
    tag = next(label for label, pub in PUBLICATIONS.items() if pub == book and label.startswith('MX'))
    rows = _standard_rows()[tag]
    for prefix in ('SM', 'SD'):
        ranges = list(_intervals({n for k, n in rows if k == prefix}))
        profile['device_limits'][prefix] = ranges[-1][1]
        for field in ('special_regions', 'device_regions'):
            profile.setdefault(field, {})[prefix] = ranges
        profile['allocation_rules'][prefix] = {'kind': 'system_device', 'numbering_coverage': 'subset'}


def _intervals(numbers):
    for _, entries in groupby(enumerate(sorted(numbers)), key=lambda entry: entry[1] - entry[0]):
        block = [n for i, n in entries]
        yield [block[0], block[-1]]


def add_iqf_ranges(profile, model):
    for prefix in ('SM', 'SD'):
        numbers = {n for (k, n), row in _iqf_rows().items() if prefix == k and _IQF[model] in row.models}
        if model == 'FX5U':
            # Retain the previously verified numbering windows. They do not
            # grant write permission to additional or reserved addresses.
            for lo, hi in profile['device_regions'][prefix]:
                numbers.update(range(lo, hi + 1))
        ranges = list(_intervals(numbers))
        profile['device_limits'][prefix] = ranges[-1][1]
        for field in ('special_regions', 'device_regions'):
            profile[field][prefix] = ranges


_AD = 'FX5-4AD-ADP'
_DA = 'FX5-4DA-ADP'
_MX_MODULES = {'DA': (_DA,), 'NONAD': ('FX5-4AD-PT-ADP', 'FX5-4AD-TC-ADP', _DA), 'ADDA': (_AD, _DA)}
_SMALL = {'R00CPU', 'R01CPU', 'R02CPU'}


def _footnote(info, mode, condition, model, prefix, index, context):
    """An R-series compatibility note never authorizes an unconditional write."""
    if not condition:
        return mode
    field = {'CARD': 'sd_card_support', 'SRAM': 'extended_sram_support',
             'FUNC': 'device_function_support', 'VERS': 'firmware_and_tool_version'}.get(condition)
    if condition in ('F11', 'F24', 'F28'):
        if condition == 'F28' and model in _SMALL:
            return mode
        minimum = 57 if condition == 'F24' and model not in _SMALL else int(condition[1:])
        info['firmware_minimum'] = minimum
        field = 'firmware_version'
        hardware = context.get('hardware')
        values = [str(src.get(key)) for src in (hardware, context) if isinstance(src, Mapping)
                  for key in ('firmware_version', 'cpu_version') if src.get(key) not in (None, '')]
        if values and all(v.isascii() and v.isdigit() and len(v) <= 3 for v in values):
            observed = set(map(int, values))
            if len(observed) == 1:
                return mode if observed.pop() >= minimum else '-'
    elif condition in ('CARD', 'SRAM'):
        if type(context.get(field)) is bool:
            return mode if context[field] else '-'
    elif condition == 'VERS' and prefix == 'SM' and index == 772:
        # The mode applies to both CCD and CRC. Their CPU limits agree.
        from plc.native_scope import native_requirement
        requirement = native_requirement('CCD', model, context)
        info['instruction_source'] = dict(manual_number='SH081266ENG', revision='AF', pdf_pages=[782, 783])
        if requirement is None:
            return mode
        if requirement['status'] == 'failed':
            return '-'
    if not field:
        raise ValueError(f'Unknown CPU note {condition}')
    info['requires'] = [field]
    return mode if mode == 'R' else '?'


def special_access(model, prefix, index, *, context=None, bit=None):
    """Return only permissions. Absent rows never establish model support."""
    if prefix not in ('SM', 'SD'):
        return None
    if model in _IQF:
        row = _iqf_rows().get((prefix, index))
        manual, revision = 'JY997D55401', 'AH'
    elif tag := _standard_models().get(model):
        from plc.gx3_setting_sides import PUBLICATIONS
        row = _standard_rows()[tag].get((prefix, index))
        manual, revision = PUBLICATIONS[tag]
    else:
        return None
    if not row:
        return None
    source = dict(manual_id=(manual.replace('-', '') + revision).lower(), manual_number=manual,
                  revision=revision, pdf_pages=list(row.pages))
    info = dict(source=source, access='not_applicable')
    if row.models and _IQF[model] not in row.models:
        return info
    if model == 'FX5UJ' and prefix == 'SD' and index == 8166:
        # JY997D55401-AH pp.901-902 *2 limits positions 10..15 to U/UC.
        # The complete word remains readable on UJ.
        info['excluded_bits'] = list(range(10, 16))
        if bit in info['excluded_bits']:
            return info
    context = context if isinstance(context, Mapping) else {}
    side, _, note = row.permission.partition('.')
    mode = _footnote(info, side, note, model, prefix, index, context)
    if mode == '-':
        return info
    if mode in _MX_MODULES:
        # The same numeric address may name an input status on one adapter
        # and an output command on another. Use the adapter in that slot.
        slot = 1 + (index - 6300) // 360
        field = f'analog_adapter_{slot}'
        module = str(context.get(field, '')).strip().upper()
        info['write_modules'] = list(_MX_MODULES[mode])
        if module not in (_AD, *_MX_MODULES['NONAD']):
            return dict(info, access='conditional', requires=[field])
        mode = 'R/W' if module in _MX_MODULES[mode] else 'R'
    if mode == 'L':
        # Each setting is independent. A project-wide boolean cannot stand
        # in for a specific channel and its specific latch parameter.
        field = f'{prefix}{index}_latch_enabled'
        enabled = context.get(field)
        if type(enabled) is not bool:
            return dict(info, access='conditional', requires=[field])
        mode = 'R/W' if enabled else 'R'
    if mode.startswith('STL_'):
        if context.get('stl_enabled') is False:
            return info
        if context.get('stl_enabled') is not True:
            return dict(info, access='conditional', requires=['stl_enabled'])
        mode = mode[4:]
    info['access'] = _MODES[mode]
    if prefix == 'SM' and (420 <= index <= 424 or model in _IQF and 8330 <= index <= 8334):
        info['instruction_writers'] = ['DUTY']
    return info
