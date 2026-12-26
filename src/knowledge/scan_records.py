# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""One model-specific scan contract for authored search and exact process requests."""
from __future__ import annotations

from collections.abc import Mapping
import copy
import json
import re

from plc.device_identity import canonical_device


SCAN_RECORDS = {
    'control': ('process', 'CONTROL'), 'transfers': ('process', 'TRANSFERS'),
    'always_on': ('process', 'ALWAYS_ON'), 'always_off': ('process', 'ALWAYS_OFF'),
    'first_scan': ('process', 'FIRST_SCAN'), 'clock_relays': ('process', 'CLOCK'),
    'timers': ('device_family', 'T'), 'counter': ('device_family', 'C'),
}
_PROCESS = {**{key: name for name, (kind, key) in SCAN_RECORDS.items() if kind == 'process'},
            'TIMER': 'timers', 'COUNTER': 'counter'}


def _sources(*items):
    """Keep operating, numbering, applicability and reset pages with their own revisions."""
    from plc.scan_relays import relay_source
    result = []
    for item in items:
        if not item:
            continue
        if isinstance(item, (list, tuple)):
            nested = _sources(*item)
        else:
            own = {k: v for k, v in item.items() if not k.endswith('_source')}
            nested = [relay_source(own)] if own.get('manual_number') else []
            nested.extend(_sources(*(v for k, v in item.items() if k.endswith('_source'))))
        for source in nested:
            if source not in result:
                result.append(source)
    return result


def _packet(model, kind, target, value, sources, **scope):
    return {
        'content_origin': 'authored_fact', 'distribution_status': 'fact_representation_reviewed',
        'rights_basis': 'factual_representation_review;not_vendor_licence',
        'kind': kind, 'target': target, 'technical_status': 'source_verified',
        'scope': {'models': [model], **scope}, 'value': value, 'sources': sources,
        'gaps': ['bounded_core_subset_not_native_execution_certification'],
    }


def scan_packet(model, dimension, *, facts=None):
    """Source-checked fields within the standard scan subset, never a statement of CPU support beyond it."""
    from plc.runtime_semantics import control_runtime_facts
    if facts is None:
        facts = control_runtime_facts(model)
    fact = facts.get(dimension)
    if dimension not in SCAN_RECORDS or not fact:
        return None
    extra = [facts.get(dimension + '_source')]
    if isinstance(fact, dict):
        value = {k: v for k, v in fact.items() if k not in ('sources', 'source')}
        extra.extend([fact.get('sources'), fact.get('source')])
    else:
        value = fact
    if dimension == 'clock_relays':
        value = {'fixed': value, 'parameter': facts.get('parameter_clocks', {}),
                 'parameter_period': 'twice_toggle_interval'}
        extra.append(facts.get('parameter_clocks_source'))
    sources = _sources(*extra)
    if not sources:
        return None
    return _packet(model, *SCAN_RECORDS[dimension], copy.deepcopy(value), sources,
                   program_type='scan', limitations=facts['scope'])


def relay_packet(model, address):
    """Expose a single contact. A common description of two inverse contacts is ambiguous in typed output."""
    from plc.scan_relays import relay_definition
    relay = relay_definition(model, address)
    if not relay:
        return None
    meaning = relay['semantic_facts']
    role = meaning['function']
    if role == 'first_scan':
        meaning.update(function='initial_pulse', first_scan_on=not meaning['inverse'],
                       next_scan_on=meaning['inverse'], duration='one_scan' if not meaning['inverse'] else 'after_first_scan')
    elif role in ('always_on', 'always_off'):
        meaning.update(function='plc_run_state_monitor', on_in_run=role == 'always_on', inverse=role == 'always_off')
    elif role == 'clock':
        meaning.update(function='clock_pulse')
    elif role == 'parameter_clock':
        meaning.update(period='twice_toggle_interval')
    value = {'access': 'system', 'value_type': 'bit', 'conditions': [], 'devices': [address],
             'semantic_facts': meaning}
    return _packet(model, 'device', address, value, relay['sources'])


def _in_interval(device, prefix, intervals):
    return bool(re.fullmatch(prefix + r'[0-9]{1,6}', device) and
                any(r['first'] <= int(device[1:]) <= r['last'] for r in intervals))


def covers_devices(packet, requested):
    """A family record must cover every requested address. Unknown is not a partial hit."""
    key, value = packet['target'], packet['value']
    if not isinstance(requested, (list, tuple)):
        return False
    for raw in requested:
        if not isinstance(raw, str):
            return False
        device = canonical_device(raw.strip().upper())
        if key == 'T':
            matched = _in_interval(device, 'T', value.get('OUT', []))
        elif key == 'C':
            matched = _in_interval(device, 'C', [value])
        elif key == 'FIRST_SCAN':
            matched = device in value['devices'] or device in value.get('inverse_devices', [])
        elif key == 'CLOCK':
            matched = device in value['fixed'] or device in value['parameter']
        elif key in ('ALWAYS_ON', 'ALWAYS_OFF'):
            matched = device in value
        else:
            matched = False
        if not matched:
            return False
    return True


def _project(row, packet):
    source = packet['sources'][0]
    return {**row, 'fact_kind': packet['kind'], 'fact_target': packet['target'],
            'technical_status': packet['technical_status'],
            'text': json.dumps(packet, ensure_ascii=False, separators=(',', ':')),
            'source_evidence': packet['sources'], 'source_applicability': {
                'basis': 'fact_scope', 'source_evidence': packet['sources'],
                'instruction_support': 'unknown', 'evidence_scope': 'typed_facts_only'},
            'manual_number': source['manual_number'], 'manual_id': source['manual_id'],
            'revision': source['revision'], 'pdf_page': source['pdf_pages'][0],
            'page': source['pdf_pages'][0], 'page_end': source['pdf_pages'][-1],
            'plc_models': '|'.join(packet['scope']['models'])}


def current_scan_record(result, model):
    """Unify stale authored summary rows in both exact and ranked retrieval."""
    dimension = result.get('runtime_dimension')
    if dimension and SCAN_RECORDS.get(dimension) == (result.get('fact_kind'), result.get('fact_target')):
        packet = scan_packet(model, dimension)
        if packet:
            return _project(result, packet)
    if result.get('fact_kind') == 'device' and re.fullmatch(r'(?:M80|SM4|SM80)[01][0-9]', result.get('fact_target', '')):
        packet = relay_packet(model, result['fact_target'])
        if packet:
            # Retain additional source-qualified timing detail from a single contact.
            from knowledge.structured_facts import authored_packet
            existing = authored_packet(result)
            prior = existing.get('value', {})
            if (isinstance(prior, Mapping) and prior.get('devices') == [result['fact_target']]
                    and existing.get('technical_status') == 'source_verified' and
                    existing.get('scope', {}).get('models') == [model]):
                meaning = packet['value']['semantic_facts']
                for k, v in prior.get('semantic_facts', {}).items():
                    if k in ('update_timing', 'initial_on_after_power_on_or_reset', 'initial_on_after_run',
                             'off_transition', 'off_transition_with_initial_execution', 'trigger', 'program_type',
                             'time_basis'):
                        meaning[k] = v
                packet['sources'] = _sources(*packet['sources'], *existing.get('sources', ()))
            return {**_project(result, packet), 'semantic_functions': [packet['value']['semantic_facts']['function']]}
    return result


def process_record(model, need, rows):
    """Project one reviewed process dimension in an authored full-facts runtime."""
    if not isinstance(need, Mapping):
        return None
    target = str(need.get('target', '')).upper()
    dimension = _PROCESS.get(target)
    packet = scan_packet(model, dimension) if dimension else None
    if not packet or not covers_devices(packet, need.get('devices', [])):
        return None
    row = next((r for r in rows if r.get('runtime_dimension') == dimension), None)
    if row is None:
        row = {'id': f'control_runtime:{model}:{dimension}', 'runtime_dimension': dimension,
               'manual_type': 'authored_facts', 'chunk_type': 'source_checked_runtime_fact', 'section': target,
               'source': 'control_runtime', 'content_origin': packet['content_origin'],
               'distribution_status': packet['distribution_status']}
    record = _project(row, packet)
    return {**record, 'fact_kind': 'process', 'structured_fact_kind': 'process',
            'fact_target': target, 'structured_fact_target': target,
            'process_lookup_basis': 'shared_source_checked_runtime', 'process_fact_need': copy.deepcopy(need),
            'fact_dimensions': [need.get('dimension', 'definition')]}
