# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Target runtime/special-device semantics for instructions.

Completion relays, pulse-output ownership and other target runtime facts live
here rather than in operand semantics or construction routing.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
import copy
import json
import re
from functools import lru_cache


# Confined to exact reconstruction of older IR inside validate_plc_ir.
_scan_revision = ContextVar('scan_revision', default='current')


@lru_cache(maxsize=1)
def _control_facts():
    from shared.paths import resource_path
    return json.loads(resource_path('instructions/control_runtime.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def gx3_scan_groups():
    """The same publication and page bindings drive lookup and execution."""
    groups = {g['id']: g for g in _control_facts()['gx3_standard']['groups']}
    # MX-F and MX-F with safety functions share the programming manual.
    # Device allocation and standard-system relays have separate publications.
    return tuple({**g, 'instructions': groups[parent]['instructions'], 'forms': groups[parent]['forms']}
                 if (parent := g.get('instruction_group')) else g for g in groups.values())


def standard_scan_issue(facts, context):
    """Do not apply standard scan evidence to a safety, event or initial program."""
    control = facts.get('control', {})
    if not (control.get('standard_scan') or control.get('reviewed_gx2')):
        return None
    if context.get('program_type', 'scan') != 'scan':
        return 'non_scan_program_unverified'
    if str(context.get('program_context', 'standard')).lower() not in {
            'standard', 'normal', 'scan', 'ladder', 'main', 'standard_program', 'st'}:
        return 'non_standard_program_unverified'
    return None


def parameter_clock_facts(source, *, milliseconds=True):
    """Do not infer any fixed period from the SM414/SM415 numbers."""
    parameters = {'SM414': {'register': 'SD414', 'unit_ms': 1000}}
    if milliseconds:
        parameters['SM415'] = {'register': 'SD415', 'unit_ms': 1}
    return {'parameter_clocks': parameters, 'parameter_clocks_source': source}


@lru_cache(maxsize=64)
def _standard_scan(model):
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    group = next(row for row in gx3_scan_groups() if model in row['models'])
    profile = SOURCE_DEVICE_PROFILES[model]
    defaults = profile.get('default_allocations', {})
    limits = profile['device_limits']
    # Parameter-addressable CPUs can have a much larger address envelope
    # than the actual number of timers/counters reserved in a new project.
    def last(prefix):
        return min(limits[prefix], defaults.get(prefix, limits[prefix] + 1) - 1)

    iqf = group['id'] == 'iqf'
    instruction = group['instructions']
    pages = {op: row['pdf_pages'] for row in group['forms'] for op in row['names']}

    def source(*ops):
        selected = sorted({page for op in ops for page in pages[op]})
        return {**instruction, 'pdf_pages': selected, 'applicability_pages': instruction['pdf_pages'],
                'reviewed_models': group['models']}

    control = {'forms': [op for op in pages if op not in ('OUT_C', 'OUT_T')],
               'immediate_memory_writes': True, 'disabled_coil': False, 'disabled_set_reset': 'retain',
               'sources': [source(*pages)], 'standard_scan': True}
    if 'MPS' in pages:
        control.update(shared_condition='saved_accumulator', max_stack_depth=16)
    relay = group['system_relays']
    parameters = {**relay, 'pdf_pages': {'iqf': [150, 843], 'iqr': [941, 942], 'lh': [619],
                                         'mx_r': [2573, 2574], 'mx_f': [2896, 2897],
                                         'mx_fs': [2284, 2285]}[group['id']]}
    conditions = {'program_type': 'scan'}
    if iqf:
        conditions['initial_execution_program'] = False
    clock = {f'SM{n}': {'off_ms': ms, 'on_ms': ms}
             for n, ms in ((410, 50), (411, 100), (412, 500), (413, 1000))}
    clock['SM409'] = {'off_ms': 5, 'on_ms': 5}
    if iqf:
        clock.update({f'SM{n}': {'off_ms': ms, 'on_ms': ms}
                      for n, ms in ((8011, 5), (8012, 50), (8013, 500), (8014, 30000))})
    timer = group['timer']
    timers = {op: [{'first': 0, 'last': last('T'), 'reset_on_disable': True, 'unit_ms': unit,
                    'adjustable': timer['adjustable'], 'max_preset': timer['max_preset'],
                    'max_unit_ms': (10000 if group['id'].startswith('mx') else 1000) if op == 'OUT' else 100,
                    'zero_preset': timer['zero_preset']}]
              for op, unit in timer['units_ms'].items()}
    def device_source(kind):
        return {**group['devices'], 'pdf_pages': group[kind]['device_pages'],
                'allocation_pages': group['devices']['pdf_pages']}

    timers['source'] = {**source('OUT_T'), 'device_source': device_source('timer'),
                        'conditions': ['ordinary T', 'one execution per scan', 'explicit elapsed time',
                                       'default timer units unless configured']}
    if iqf:
        timers['source']['reset_source'] = {**source('RST'), 'pdf_pages': [149, 150, 468]}
    counter_source = {**source('OUT_C'), 'device_source': device_source('counter')}
    if model.endswith('PCPU'):
        counter_source['reset_source'] = {'manual_number': 'SH-082493ENG', 'revision': 'G',
                                          'pdf_pages': [479, 480, 481]}
    elif model.endswith('PSFCPU'):
        counter_source['reset_source'] = {'manual_number': 'SH-082503ENG', 'revision': 'B',
                                          'pdf_pages': [304, 305, 306]}
    return {
        'scope': _control_facts()['gx3_standard']['scope'],
        'control': control, 'transfers': {'MOV': 16, 'DMOV': 32},
        'transfers_source': source('MOV', 'DMOV'),
        'always_on': ['SM400', 'SM8000'] if iqf else ['SM400'],
        'always_off': ['SM401', 'SM8001'] if iqf else ['SM401'],
        'always_on_source': relay, 'always_off_source': relay,
        'first_scan': {'devices': ['SM402', 'SM8002'] if iqf else ['SM402'],
                       'inverse_devices': ['SM403', 'SM8003'] if iqf else ['SM403'],
                       'execution_type': 'scan', 'conditions': conditions, 'source': relay},
        'clock_relays': clock, 'clock_relays_source': relay, 'timers': timers,
        **parameter_clock_facts(parameters),
        'counter': {'first': 0, 'last': last('C'), 'bits': 16, 'trigger': 'rising',
                    'holds_on_disable': True, 'stops_at_preset': True, **group['counter'],
                    'source': counter_source},
    }


def control_runtime_facts(plc_model):
    """Only exact CPU entries; an unknown family never inherits another CPU."""
    model = str(plc_model).strip().upper()
    data = _control_facts()
    for group in gx3_scan_groups():
        if model in group['models']:
            return copy.deepcopy(_standard_scan(model))
    if _scan_revision.get() == 'current':
        from plc.gx2_scan_facts import gx2_scan
        return copy.deepcopy(gx2_scan(model))
    # Rebuild a complete IR from a previous release only. These records
    # predate the CPU-specific scan review and never drive current execution.
    facts = {}
    for group in data.get('reviewed_groups', []):
        if model in group['models']:
            facts.update(copy.deepcopy(group['facts']))
    facts.update(copy.deepcopy(data.get(model, {})))
    # GX2 menu identity, JY997D16601 R §37.2.1. Share just the RUN
    # monitor and initial pulse, not model-specific control capabilities.
    if model == 'FX3U/FX3UC' and _scan_revision.get() != 'before_menu_facts':
        for key in ('always_on', 'always_on_source', 'first_scan'):
            facts[key] = copy.deepcopy(data['FX3U'][key])
    return facts


def first_scan_fact(plc_model, execution_context=None):
    facts = control_runtime_facts(plc_model)
    fact = facts.get('first_scan')
    if not fact:
        return {'available': False, 'reason': 'missing_cpu_fact', 'target_model': plc_model}
    context = execution_context or {}
    missing = [key for key, value in fact['conditions'].items() if context.get(key) != value]
    if standard_scan_issue(facts, context) == 'non_standard_program_unverified':
        missing.append('program_context')
    return {**fact, 'target_model': plc_model, 'available': not missing,
            'reason': 'execution_condition_unverified' if missing else None,
            'unverified_conditions': missing}


def timer_runtime_fact(plc_model, address, opcode='OUT', *, execution_context=None, devices=None):
    control = control_runtime_facts(plc_model)
    context = execution_context or {}
    if standard_scan_issue(control, context):
        return None
    facts = control.get('timers', {})
    match = re.fullmatch(r'T(\d+)', str(address).upper())
    if match:
        form = str(opcode).upper()
        for interval in facts.get(form, []):
            if interval['first'] <= int(match[1]) <= interval['last']:
                result = {**interval, 'target_model': plc_model, 'form': form,
                          'device': str(address).upper(), 'source': copy.deepcopy(facts['source'])}
                if selector := result.get('selector'):
                    values = devices if devices is not None else context.get('devices', {})
                    selected = values.get(selector) if isinstance(values, Mapping) else None
                    if minimum := result.get('selector_since'):
                        version = str(context.get('cpu_version', ''))
                        if not re.fullmatch(r'[0-9]+\.[0-9]{2}', version):
                            if selected is not False:
                                return None
                        elif tuple(map(int, version.split('.'))) < tuple(map(int, minimum.split('.'))):
                            if str(plc_model).upper() != 'FX0' and selected is not False:
                                return None
                            selected = False
                    if type(selected) is not bool:
                        return None
                    if selected:
                        result['unit_ms'] = result['alternate_unit_ms']
                    result['selector_value'] = selected
                simulation = context.get('simulation', {})
                settings = simulation.get('timer_units_ms', {}) if isinstance(simulation, Mapping) else None
                if not isinstance(settings, Mapping):
                    return None
                if form in settings:
                    from decimal import Decimal
                    value = settings[form]
                    if type(value) not in (int, float) or not 0 < value <= result.get('max_unit_ms', 0):
                        return None
                    if not result.get('adjustable') and value != result['unit_ms']:
                        return None
                    step = Decimal(str(result.get('unit_step_ms', 1 if form == 'OUT' else 0.01)))
                    if Decimal(str(value)) % step:
                        return None
                    result.update(unit_ms=value, configured=True)
                return result
    return None


def _opcode(target):
    if isinstance(target, Mapping):
        return str(target.get("opcode") or target.get("base_opcode") or "").strip().upper()
    return str(target or "").strip().upper()


def resolve_instruction_runtime_semantics(target, plc_model):
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY

    opcode = _opcode(target)
    model = str(plc_model or "").strip().upper()
    form = DEFAULT_INSTRUCTION_REGISTRY.resolve_form(opcode, cpu=model)
    if form is None or not form.spec.supports_cpu(model):
        return {
            "target_model": model,
            "opcode": opcode,
            "available": False,
            "special_devices": [],
        }

    spec = form.spec
    coverage = spec.contract_coverage()
    completion = None
    special_devices = []
    if spec.completion is not None:
        completion = {
            "device": spec.completion.device,
            "placement": spec.completion.placement,
            "status": coverage.get("completion_ownership", "unresolved"),
        }
        special_devices.append(spec.completion.device)

    pulse_output = None
    if spec.pulse_output is not None:
        pulse_output = {
            "frequency_operand_indexes": list(spec.pulse_output.frequency_operand_indexes),
            "pulse_output_operand_index": spec.pulse_output.pulse_output_operand_index,
            "direction_output_operand_index": spec.pulse_output.direction_output_operand_index,
            "status": coverage.get("hardware_applicability", "unresolved"),
        }

    return {
        "target_model": model,
        "opcode": form.opcode,
        "available": True,
        "completion": completion,
        "pulse_output": pulse_output,
        "special_devices": special_devices,
    }


__all__ = ['resolve_instruction_runtime_semantics', 'control_runtime_facts', 'first_scan_fact', 'timer_runtime_fact']
