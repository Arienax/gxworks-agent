# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""CPU-owned RUN, initial pulse and clock contacts for ordinary scan programs."""
from __future__ import annotations

import copy
from functools import lru_cache


def relay_source(source):
    """Normalize a scan source without changing its original manual edition."""
    source = copy.deepcopy(source)
    if 'pdf_pages' not in source:
        source['pdf_pages'] = [source.pop('pdf_page')]
    key = source['manual_number'].replace('-', '').lower() + source['revision'].lower()
    source.setdefault('manual_id', {'jy997d16601r': 'fx3_programming_r',
                                    'jy997d26001l': 'fxcpu_device_common_l',
                                    'jy997d34701m': 'fxcpu_basic_applied_m'}.get(key, key))
    return source


@lru_cache(maxsize=144)
def _contacts(model):
    # Resolve the exact member before deriving any aliases or human labels.
    from plc.runtime_semantics import control_runtime_facts
    facts = control_runtime_facts(model)
    if not facts.get('first_scan'):
        return {}
    rows = {}

    def add(device, role, description, source, **fields):
        source = relay_source(source)
        rows[device] = {
            'id': f'scan_relay:{model}:{device}', 'devices': [device], 'canonical_devices': [device],
            'models': [model], 'status': 'source_verified', 'description': description,
            'access': 'system', 'value_type': 'bit', 'conditions': [], 'notes': [], 'search_terms': [],
            'semantic_facts': {'function': role, 'read_only': True, **fields}, 'sources': [source]}

    for name, description in [('always_on', 'RUN监控常开触点（PLC运行时ON，只读）'),
                              ('always_off', 'RUN监控常闭触点（PLC运行时OFF，只读）')]:
        for device in facts.get(name, []):
            add(device, name, description, facts[name + '_source'])
    first = facts['first_scan']
    for field, description in [('devices', '进入RUN后的首扫描脉冲（只读）'),
                               ('inverse_devices', '进入RUN后的首扫描反向脉冲（只读）')]:
        for device in first.get(field, []):
            add(device, 'first_scan', description, first['source'], inverse=field == 'inverse_devices',
                execution_conditions=first['conditions'])
    for device, clock in facts.get('clock_relays', {}).items():
        ms = clock['off_ms'] + clock['on_ms']
        period = {1000: '1s', 2000: '2s', 60000: '1min'}.get(ms, f'{ms}ms')
        label = f"{period}周期时钟（ON {clock['on_ms']}ms/OFF {clock['off_ms']}ms，只读）"
        add(device, 'clock', label, facts['clock_relays_source'], period_ms=ms, **clock)
    for device, clock in facts.get('parameter_clocks', {}).items():
        unit = '秒' if clock['unit_ms'] == 1000 else '毫秒'
        label = f"可设时钟（{clock['register']} 指定每次切换间隔，单位为{unit}，周期为间隔的两倍，只读）"
        add(device, 'parameter_clock', label, facts['parameter_clocks_source'], **clock)
    return rows


def relay_definition(model, address):
    if not address.startswith(('SM4', 'SM8', 'M80')):
        return None
    return copy.deepcopy(_contacts(model).get(address))


def relay_label(model, address):
    entry = _contacts(model).get(address)
    if not entry:
        return ''
    prefix = model + ' ' if address.startswith('SM') else ''
    return prefix + entry['description']
