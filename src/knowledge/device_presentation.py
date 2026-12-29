# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Device facts for a single model request. Source records keep their original scope."""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping


def _device_view(unit, model):
    scope, value = unit.get('scope', {}), unit.get('value', {})
    models = scope.get('models', [])
    if not isinstance(value, dict) or not isinstance(models, list):
        return None
    if model and model in models and value.get('cpu', model) == model:
        scope['models'] = models = [model]
    if unit['kind'] != 'device_family' or len(models) > 1:
        return None
    cpu = value.get('cpu') or (models[0] if models else None)
    family = unit.get('target')
    if not cpu or not family or (models and cpu not in models) or value.get('family', family) != family:
        return None
    # Keep scan-only limits on the operation they qualify. In particular
    # C0..C199 being 16 bit must never qualify the rest of a CPU's C area.
    if (family in ('T', 'C') and scope.get('program_type') == 'scan' and scope.get('limitations')
            and (family == 'T' and 'OUT' in value or family == 'C' and 'trigger' in value)):
        operation = {k: scope.pop(k) for k in ('program_type', 'limitations')}
        if family == 'C':
            unit['value'] = {'scan_counter': {**value, 'scope': operation}}
        else:
            value['timer_operation_scope'] = operation
    # JY997D26001-L §2.1: the combined point count belongs to the X/Y rows.
    limits = value.get('allocation_constraints')
    if (cpu in ('FX3U', 'FX3UC') and family not in ('X', 'Y') and isinstance(limits, dict)
            and value.get('range_basis') == 'model_address_numbering'):
        limits.pop('io_combined_maximum_points', None)
        if not limits:
            value.pop('allocation_constraints')
    return cpu, family


def _merge_family(target, incoming):
    """Unite compatible facts. A different status or constraint stays with its own addresses."""
    left, right = dict(target), dict(incoming)
    plural = 'addresses' in left or 'addresses' in right
    addresses = []
    for part in (left, right):
        if 'address' in part:
            addresses.append(part.pop('address'))
        addresses.extend(part.pop('addresses', []))
    if left.get('range_basis') != right.get('range_basis'):
        for a, b in ((left, right), (right, left)):
            if ('ranges' in a and a.get('range_basis') == 'model_reference_device_number_ranges'
                    and b.get('range_basis') == 'model_address_numbering'):
                a['ranges_basis'] = a.pop('range_basis')
    if any(left[k] != right[k] for k in left.keys() & right.keys()):
        variants = target.setdefault('additional_records', [])
        if incoming not in variants:
            variants.append(incoming)
        return
    target.clear()
    target.update(left | right)
    unique = list(dict.fromkeys(addresses))
    if len(unique) == 1 and not plural:
        target['address'] = unique[0]
    elif unique:
        target['addresses'] = unique


def _counter_intervals(value):
    for record in (value, *value.get('additional_records', ())):
        for address in (record.get('address'), *record.get('addresses', ())):
            if isinstance(address, str) and re.fullmatch(r'C[0-9]+', address, re.I):
                number = int(address[1:])
                yield number, number
        # An up/down request can select a reviewed range without selecting
        # any particular counter number.
        bounds = record.get('direction_control', {}).get('counter_range', {})
        if type(bounds.get('first')) is int and type(bounds.get('last')) is int:
            yield bounds['first'], bounds['last']


def merge_device_units(units, *, plc_model=None, origins=None):
    """Compose already copied model units and carry every contributing citation."""
    result, families, counter_ranges = [], {}, {}
    # Range facts can precede the address-numbering record. Determine the
    # requested C numbers before promoting any fields to the family level.
    views = []
    for unit in units:
        key = (_device_view(unit, plc_model) if isinstance(unit, Mapping)
               and unit.get('kind') in {'device', 'device_family'} else None)
        views.append((unit, key))
        if key and key[1] == 'C':
            counter_ranges.setdefault(key, set()).update(_counter_intervals(unit['value']))
    for unit, key in views:
        if key is not None:
            if intervals := counter_ranges.get(key):
                value = unit['value']
                first, last = value.get('first'), value.get('last')
                if type(first) is int and type(last) is int:
                    if not any(lo <= last and hi >= first for lo, hi in intervals):
                        if origins is not None:
                            origins.pop(id(unit), None)
                        continue
                    if not all(first <= lo and hi <= last for lo, hi in intervals):
                        # Keep a relevant range separate in mixed-width queries.
                        result.append(unit)
                        continue
            # Conditions and qualifiers on the envelope cannot be promoted to
            # the entire family. Preserve distinctly qualified records.
            qualifier = json.dumps({k: v for k, v in unit.items() if k != 'value'}, sort_keys=True)
            prior = families.setdefault((key, qualifier), unit)
            if prior is not unit:
                _merge_family(prior['value'], unit['value'])
                if origins is not None:
                    origins[id(prior)].extend(origins.pop(id(unit), []))
                continue
        result.append(unit)
    return result


def device_unit_covered(expected, delivered):
    """A complete source unit must add nothing to the delivered model-specific view."""
    if expected.get('kind') not in ('device', 'device_family'):
        return False
    for unit in delivered:
        if (unit.get('kind'), unit.get('target')) != (expected['kind'], expected.get('target')):
            continue
        models = unit.get('scope', {}).get('models', [])
        if len(models) != 1:
            continue
        actual, source = copy.deepcopy((unit, expected))
        if merge_device_units([actual, source], plc_model=models[0]) == [unit] or source == unit:
            return True
    return False


_CLOCK = re.compile(r'闪烁|闪灯|闪光|时钟|周期(?:性)?脉冲|脉冲周期|每(?:隔)?\s*\d*\s*(?:毫秒|秒|分钟)[^。\n]*脉冲|'
                    r'blink|flashing|clock|periodic\s+pulse', re.I)
_FIRST = re.compile(r'首(?:次|个)?扫描?|初始(?:化)?脉冲|上电.{0,4}初始化|first[ _-]?scan|initial\s+pulse', re.I)
_RUN = re.compile(r'常通|常时\s*ON|运行监视|always[ _-]?on|run\s+monitor', re.I)
_HSC = re.compile(r'高速(?:计数|输入)|high[ -]?speed\s+counter|\b(?:HSC|D?HSCS|D?HSCR|D?HSZ|HSCT|HCMOV)\b|'
                  r'(?<![A-Z])C(?:23[5-9]|24\d|25[0-5])(?!\d)', re.I)
_SPECIAL = re.compile(r'(?<![A-Z0-9])(?P<family>S?[MD])(?P<number>[0-9]+)(?![0-9])', re.I)


def _requested_devices(text, plc_model):
    # These are lookup aliases, never definitions. The mounted, CPU-scoped
    # facts below must independently establish the requested function.
    from plc.runtime_semantics import control_runtime_facts
    facts = control_runtime_facts(plc_model)
    if not facts:
        return {}
    requested = {}
    if _FIRST.search(text):
        requested.update(dict.fromkeys(facts.get('first_scan', {}).get('devices', ()), 'initial_pulse'))
    if _RUN.search(text):
        requested.update(dict.fromkeys(facts.get('always_on', ()), 'plc_run_state_monitor'))
    if _CLOCK.search(text):
        requested.update(dict.fromkeys(facts.get('clock_relays', {}), 'clock_pulse'))
        requested.update(dict.fromkeys(facts.get('parameter_clocks', {}), 'parameter_clock'))
    if explicit := {m[0].upper() for m in _SPECIAL.finditer(text)}:
        return {key: value for key, value in requested.items() if key in explicit}
    return requested


# Match the function declared by a device fact, never a list of addresses to
# suppress. Unclassified functions and general completion/status flags stay.
_TOPICS = (
    (r'clock(?:_pulse)?$|parameter_clock|duty_timing_clock_', _CLOCK),
    (r'initial_pulse|initial_scan', _FIRST),
    (r'plc_run_state_monitor|always_on', _RUN),
    (r'high_speed_counter|hsc_|hsct_|hsz_|hcmov_', _HSC),
    (r'bmov_', re.compile(r'BMOV|块传送|批量复制|连续寄存器|block\s+(?:move|copy)', re.I)),
    (r'smov_', re.compile(r'SMOV|移位传送|数位传送|digit\s+transfer', re.I)),
    (r'bfm_|special_block_|interrupt_permission_during_transfer',
     re.compile(r'缓冲存储|特殊模块|特殊功能|模块访问|中断|BFM|\b(?:FROM|TO)\b|buffer\s+memory|interrupt', re.I)),
    (r'positioning_|pulse_output_|plsv_|speed_pattern_|y\d{3}_',
     re.compile(r'定位|脉冲输出|伺服|步进电机|回零|限位|positioning|pulse\s+output|servo|DRVA|DRVI|ZRN|PLS[RVY]|DVIT', re.I)),
    (r'serial_|communication_|modbus|rs(?:_|2|232|485)|computer_link|enet_adp|n_n_network|nn_network|inverter|ivbwr|extr',
     re.compile(r'串口|串行|通[信讯]|无协议|网络|变频|以太网|serial|\bRS2?\b|RS[ -]?(?:232|485)|modbus|network|'
                r'communication|inverter|IVBWR|EXTR|ENET', re.I)),
    (r'sd_card_|sd_forced_|cf_adp', re.compile(r'(?:SD|CF)\s*卡|存储卡|(?:SD|CF)[ -]?(?:card|adp)', re.I)),
    (r'ring_counter_', re.compile(r'环形计数|循环计数|ring\s+counter', re.I)),
    (r'device_comment_', re.compile(r'注释|comment', re.I)),
    (r'forcible_stop_at_extension_bus_error', re.compile(r'扩展总线|扩展模块|extension\s+bus', re.I)),
)


def _specialty_matches(meaning, text):
    functions = [meaning.get('function')] if meaning.get('function') else meaning.get('functions')
    if not functions or not isinstance(functions, (list, Mapping)):
        return True
    for function in functions:
        if not isinstance(function, str):
            return True
        request = next((pattern for prefix, pattern in _TOPICS if re.match(prefix, function, re.I)), None)
        if request is None or request.search(text):
            return True
    return False


def select_device_evidence(records, *, query, plc_model, task_type, confirmed_spec=None):
    """Filter fuzzy supplementary hits after selecting the actual instruction bodies."""
    from knowledge.structured_facts import authored_packet
    from knowledge.scope import query_is_out_of_scope
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    from plc.specification.provenance import retrieval_projection
    text = str(query or '')
    if confirmed_spec:
        text += '\n' + json.dumps(retrieval_projection(confirmed_spec), ensure_ascii=False, default=str)
    records = list(records)
    requested = _requested_devices(text, plc_model)
    devices = {r['fact_target'] for r in records if r.get('fact_kind') == 'device' and r.get('fact_target')}
    missing = [name for name in requested if name not in devices]
    # An already selected system clock satisfies an unqualified pulse
    # request. Do not expand that reply to every clock on the CPU.
    if (not re.search(r'[0-9]|可设|可调|全部|所有|parameter|adjustable|all clocks', text, re.I)
            and any(requested.get(key) == 'clock_pulse' for key in devices)):
        missing = [key for key in missing if requested[key] not in ('clock_pulse', 'parameter_clock')]
    if missing and not query_is_out_of_scope(query, plc_model):
        from knowledge.fact_corpus import resolve
        for row in resolve('device', missing, plc_model=plc_model, task_type=task_type) or ():
            packet = authored_packet(row)
            function = packet.get('value', {}).get('semantic_facts', {}).get('function')
            if function and function == requested.get(row.get('fact_target')) and packet.get('technical_status') == 'source_verified':
                records.append({**row, '_origin': 'required_dependency'})
    if not devices:
        return records
    # Search selected semantics (including keys such as required_state.M8024),
    # not the fuzzy hits themselves or vocabulary added by the retriever.
    instructions = [r for r in records if r.get('fact_kind') == 'instruction' or r.get('instruction_opcode')]
    facts = '\n'.join(str(r.get('model_text') or r.get('text') or '') for r in instructions)
    named = json.dumps(confirmed_spec, ensure_ascii=False, default=str) if confirmed_spec else ''
    protected = {m[0].upper() for m in _SPECIAL.finditer('\n'.join((text, named, facts)))}
    text += '\n' + ' '.join(str(r.get('instruction_opcode') or r.get('fact_target')) for r in instructions)
    regions = SOURCE_DEVICE_PROFILES.get(plc_model, {}).get('special_regions', {})

    def keep(record):
        name = str(record.get('fact_target') or '').upper()
        if (record.get('fact_kind') != 'device' or record.get('_origin') not in ('residual', 'supporting')
                or name in protected or name in requested):
            return True
        match = _SPECIAL.fullmatch(name)
        if not match or not any(lo <= int(match['number']) <= hi for lo, hi in regions.get(match['family'], ())):
            return True
        if record.get('model_text'):
            from shared.model_context import technical_context_units
            packets = technical_context_units(record['model_text'])
        else:
            packets = [authored_packet(record)]
        for packet in packets:
            value = packet.get('value')
            if not isinstance(value, Mapping) or set(value.get('devices', ())) & protected:
                return True
            meaning = value.get('semantic_facts', {})
            if not isinstance(meaning, Mapping) or _specialty_matches(meaning, text):
                return True
        return not packets

    return [row for row in records if keep(row)]
