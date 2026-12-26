# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Standard CPU device tables. Expand only the members of a reviewed publication."""
from typing import NamedTuple


class _Table(NamedTuple):
    devices: int
    limits: int
    word_bits: int
    special_access: int
    clocks: int
    relay: int
    timer: int
    long_timer: int
    long_counter: int
    register: int


# PDF pages (list, parameter range, selectors, SM permissions, clocks),
# then inclusive decimal equivalents of the five independently sized ranges.
# P and PSF use different books, even where edition AR also names those CPUs.
_TABLES = {
    ('SH-081264ENG', 'AR'): _Table(376, 379, 68, 932, 941, 161882111, 8993439, 2529407, 4761215, 10117631),
    ('SH-082493ENG', 'G'): _Table(462, 465, 110, 659, 666, 94773247, 5265151, 1480831, 2787391, 5923327),
    ('SH-082503ENG', 'B'): _Table(288, 291, 117, 481, 484, 94674943, 5259711, 1479295, 2784543, 5917183),
    ('SH-082170CHN', 'H'): _Table(484, 486, 49, 614, 619, 14065663, 781407, 219775, 413695, 879103),
    ('SH-082641ENG', 'E'): _Table(418, 420, 322, 2569, 2573, 167747583, 9319295, 2621055, 4933727, 10484223),
    ('SH-082634ENG', 'F'): _Table(480, 482, 391, 2893, 2896, 67084287, 3726879, 1048191, 1973055, 4192767),
    ('SH-082728ENG', 'A'): _Table(420, 423, 343, 2281, 2284, 67084287, 3726879, 1048191, 1973055, 4192767),
}
_CLOCKS = ((400, 403), (409, 415), (420, 424))
_LONG_VALUES = {'LT': 'long_timer', 'LST': 'long_retentive_timer', 'LC': 'long_counter'}


def _append(profile, field, prefixes):
    profile[field] = list(dict.fromkeys([*profile.get(field, ()), *prefixes.split()]))


def _system_relays(profile, source, page, ranges):
    access = profile.setdefault('special_access', {})
    for lo, hi in ranges:
        for n in range(lo, hi + 1):
            access['SM' + str(n)] = {
                'access': 'read', 'source': {'manual_id': source['manual_id'],
                                             'revision': source['revision'], 'pdf_page': page}}


def _iqf(cpu, profile, group):
    publication = group['system_relays']
    source = dict(manual_id=publication['manual_id'], manual=publication['manual_number'],
                  revision=publication['revision'], pdf_page=843, related_pdf_pages=[861, 862],
                  target_model=cpu, covered_models=[cpu])
    profile['sources'].append(source)
    # The battery and power-failure rows have different model columns.
    last = 8004 if cpu == 'FX5S' else 8008
    ranges = [(8000, 8004 if cpu == 'FX5UJ' else last), (8011, 8014)]
    if cpu == 'FX5UJ':
        ranges.insert(1, (8007, 8008))
    if cpu != 'FX5U':  # FX5U already has a broader, non-contiguous window.
        profile['device_limits']['SM'] = 8014
        for field in ('device_regions', 'special_regions'):
            profile[field]['SM'] = [[0, 1], *map(list, _CLOCKS), *map(list, ranges)]
    _system_relays(profile, source, 843, _CLOCKS)
    for lo, hi in ranges:
        if lo <= 8005:
            _system_relays(profile, source, 861, [(lo, min(8005, hi))])
        if hi > 8005:
            _system_relays(profile, source, 862, [(max(lo, 8006), hi)])


def _standard(cpu, profile, group):
    source = profile['sources'][0]
    t = _TABLES[source['manual'], source['revision']]
    mx = group['id'].startswith('mx')
    iqr = group['id'] == 'iqr'
    pages = {t.devices, t.limits - 1, t.limits, t.word_bits, t.special_access, t.clocks}
    if t.devices != 484:
        pages.add(t.clocks + 1)
    if iqr:
        pages.update((t.devices + 1, 1143) if t.devices == 376 else (t.devices + 1,))
    related = set(source.get('related_pdf_pages', ())) | pages
    source['related_pdf_pages'] = sorted(related - {source['pdf_page']})
    limits = profile['device_limits']
    defaults = profile['default_allocations']
    allocation = profile['allocation_rules']
    constraints = profile.setdefault('allocation_constraints', {})
    constraints.update(program_context='standard', parameter_ranges_independent=False)
    if mx:
        basis = 'before_global_label_allocation'
        constraints['requires'] = ['device_settings', 'global_label_usage']
        limits['SM'] = 424
        for field in ('special_regions', 'device_regions'):
            profile.setdefault(field, {})['SM'] = list(map(list, _CLOCKS))
        allocation['SM'] = {'kind': 'system_device', 'numbering_coverage': 'subset'}
    else:
        basis = 'series_outer_bound' if iqr else 'parameter_setting_range'
        constraints['requires'] = ['device_settings', 'available_device_memory']
        if iqr:
            constraints['requires'] += ['cpu_model', 'extended_sram_configuration']
        for prefix in ('SM', 'SD'):
            limits[prefix], defaults[prefix] = 4095, 4096
            profile.setdefault('special_regions', {})[prefix] = [[0, 4095]]
            allocation[prefix] = {'kind': 'system_device'}
        _append(profile, 'word_bit_prefixes', 'SD')
    _system_relays(profile, source, t.clocks, ((400, 403), (409, 414)))
    second = t.clocks + (t.devices != 484)
    _system_relays(profile, source, t.clocks if t.devices in (462, 288, 484) else second, [(415, 415)])
    _system_relays(profile, source, second, [(420, 424)])

    _append(profile, 'bit_prefixes', 'M B SB F V L T ST LT LST C LC')
    _append(profile, 'dual_view_prefixes', 'T ST LT LST C LC')
    _append(profile, 'word_bit_prefixes', 'D W SW')
    profile['radices'].update(B=16, SB=16, W=16, SW=16)
    small = cpu in ('R00CPU', 'R01CPU', 'R02CPU')  # SH-081264ENG-AR, p.377 *5
    # Each row is (last number, default points, setting increment).
    configurable = {
        'M': (t.relay, 8192 if small else 65536 if mx else 12288, 64),
        'B': (t.relay, 32768 if mx else 8192, 64), 'SB': (t.relay, 2048, 64),
        'V': (32767, 2048, 64), 'F': (32767, 2048, 64), 'L': (32767, 8192, 64),
        'T': (t.timer, 2048 if small else 1024, 32), 'ST': (t.timer, 0, 32),
        'C': (t.timer, 1024 if small else 512, 32), 'LC': (t.long_counter, 0 if small else 512, 32),
        'LT': (t.long_timer, 0 if small else 4096 if mx else 1024, 1), 'LST': (t.long_timer, 0, 1),
        'D': (t.register, 12288 if small else 65536 if mx else 18432, 4),
        'W': (t.register, 32768 if mx else 8192, 4), 'SW': (t.register, 2048, 4),
    }
    if not mx and not cpu.endswith('PSFCPU'):
        configurable['S'] = (16383, 0, 1024)
        _append(profile, 'bit_prefixes', 'S')
    for prefix, (last, count, step) in configurable.items():
        limits[prefix], defaults[prefix] = last, count
        if prefix in profile.get('device_regions', {}):
            profile['device_regions'][prefix] = [[0, last]]
        allocation[prefix] = dict(kind='parameter_allocation', maximum_number_basis=basis,
                                  current_project_points_required=True, setting_unit_points=step)
        if prefix == 'S':
            allocation[prefix]['requires'] = ['sfc_support', 'firmware_and_tool_version'] if iqr else ['sfc_support']
            if cpu.endswith('PCPU'):
                allocation[prefix]['requires'].append('operation_mode')
        if prefix in _LONG_VALUES:
            proof = dict(manual_id=source['manual_id'], manual_number=source['manual'],
                         revision=source['revision'], pdf_pages=[t.devices, t.limits])
            profile['word_value_regions'][prefix] = [
                dict(minimum=0, maximum=last, bits=32, minimum_operand_bits=32,
                     value_kind=_LONG_VALUES[prefix], sources=[proof])]


def apply_gx3_numbering(profiles):
    from plc.runtime_semantics import gx3_scan_groups
    for group in gx3_scan_groups():
        for cpu in group['models']:
            if group['id'] == 'iqf':
                _iqf(cpu, profiles[cpu], group)
            else:
                _standard(cpu, profiles[cpu], group)
