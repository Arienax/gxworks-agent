# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX Works2 ordinary scans. Page numbers refer to the named PDF revisions.

The reviewed sets include only the indicated GX Works2 selections. A slash
selection gets the common subset of its members, never a guessed family.
"""
from __future__ import annotations

from functools import lru_cache


_FX = frozenset((
    'FX0 FX0S FX0S/FX0 FX0N FX1 FXU FX2C FXU/FX2C FX1S FX1N FX1NC FX1N/FX1NC '
    'FX2N FX2NC FX2N/FX2NC FX3S FX3G FX3GC FX3G/FX3GC FX3U FX3UC FX3U/FX3UC'
).split())
_BASIC = {'Q00J', 'Q00', 'Q01'}
_QH = set('Q02 Q02H Q02/Q02H Q06H Q12H Q25H Q02PH Q06PH Q12PH Q25PH Q12PRH Q25PRH'.split())
_QV = set('Q03UDV Q04UDV Q04UDPV Q06UDV Q06UDPV Q13UDV Q13UDPV Q26UDV Q26UDPV'.split())
_QU = _QV | set((
    'Q00UJ Q00U Q01U Q02U Q03UD Q03UDE Q04UDH Q04UDEH Q06UDH Q06UDEH Q10UDH Q10UDEH '
    'Q13UDH Q13UDEH Q20UDH Q20UDEH Q26UDH Q26UDEH Q50UDEH Q100UDEH'
).split())
_L = {label for n in ('02', '02S', '06', '26') for label in (f'L{n}', f'L{n}-P', f'L{n}/L{n}-P')}
_L.update(('L26-BT', 'L26-PBT', 'L26-BT/L26-PBT'))
_QL = _BASIC | _QH | _QU | _L
_EARLY = {'FX0', 'FX0S', 'FX0S/FX0', 'FX0N', 'FX1', 'FXU', 'FX2C', 'FXU/FX2C'}
_EDGE = ['LDP', 'LDF', 'ANDP', 'ANDF', 'ORP', 'ORF']


def _source(book, *pages):
    number, revision = book.rsplit('-', 1)
    return {'manual_number': number, 'revision': revision, 'pdf_pages': list(pages)}


def _relays(fx, source, clocks, basic=False):
    prefix = 'M800' if fx else 'SM40'
    periods = ((8011, 5), (8012, 50), (8013, 500), (8014, 30000)) if fx else (
        (409, 5), (410, 50), (411, 100), (412, 500), (413, 1000))
    return {
        'always_on': [prefix + '0'], 'always_on_source': source,
        'always_off': [prefix + '1'], 'always_off_source': source,
        'first_scan': {'devices': [prefix + '2'], 'inverse_devices': [prefix + '3'],
                       'execution_type': 'scan', 'conditions': {'program_type': 'scan'}, 'source': source},
        'clock_relays': {('M' if fx else 'SM') + str(n): {'off_ms': half, 'on_ms': half}
                         for n, half in periods if n != 409 or not basic},
        'clock_relays_source': clocks,
    }


def _fx_timer_ranges(model):
    """Intervals are inclusive. A negative unit here denotes a retentive timer."""
    if model in {'FX0', 'FX0S', 'FX0S/FX0', 'FX0N', 'FX1S', 'FX3S'}:
        end = 55 if model in {'FX0', 'FX0S', 'FX0S/FX0'} else 62
        switch = {'selector': 'M8028', 'alternate_unit_ms': 10}
        if model in {'FX0', 'FX0S/FX0'}:
            switch['selector_since'] = '1.01'
        yield 0, 31, 100, {}
        yield 32, end, 100, switch
        if model == 'FX3S':
            yield 63, 127, 1, {}
            yield 128, 131, -1, {}
            yield 132, 137, -100, {}
        elif end == 62:
            yield 63, 63, 1, {}
        return
    yield 0, 199, 100, {}
    yield 200, 245, 10, {}
    if model != 'FX1':
        yield 246, 249, -1, {}
        yield 250, 255, -100, {}
    if model.startswith(('FX3U', 'FX3G')):
        yield 256, 511 if model.startswith('FX3U') else 319, 1, {}


def _fx(model):
    legacy = 'JY992D59101-C'
    common = 'JY997D26001-L'
    fx3 = 'JY997D16601-R'
    basic = 'JY997D34701-M'
    if model == 'FX1':
        control = _source(legacy, 61, 62, 63, 64, 65, 67, 68, 71, 73, 75, 145, 175, 338)
        transfer = _source(legacy, 145)
        timer = _source(legacy, 37, 38, 39)
        counter = _source(legacy, 43, 44)
        relay, clock = _source(legacy, 285), _source(legacy, 287, 308)
    elif model.startswith('FX3'):
        control = _source(fx3, 73, 185, 187, 188, 190, 193, 196, 197, 202, 203, 204, 205, 210, 211, 212, 213, 214,
                          216, 217, 218, 228, 232, 233, 251, 252, 318, 319, 321)
        transfer = _source(fx3, 251, 252, 253)
        timer = _source(fx3, 100, 101, 102)
        counter = _source(fx3, 105, 106)
        relay, clock = _source(fx3, 867), _source(fx3, 869)
    else:
        control = _source(basic, 55, 57, 59, 62, 65, 66, 71, 72, 75, 76, 79, 80, 85, 86, 87, 88, 111, 116,
                          117, 141, 142, 227, 228, 229, 230)
        transfer = _source(basic, 141, 142, 143)
        timer = _source(common, 51, 52, 54, 55)
        counter = _source(common, 57, 58, 59)
        relay, clock = _source(common, 218), _source(common, 221)
    last = (15 if model in {'FX0', 'FX0S', 'FX0S/FX0'} else
            31 if model in {'FX0N', 'FX1S', 'FX3S'} else 135 if model == 'FX1' else 199)
    # JY997D16601-R pp.187-188, ordinary ladder. Structured instructions differ.
    presets = ['D', 'R'] if model.startswith(('FX3U', 'FX3G')) else ['D']
    timers = [{'first': start, 'last': end, 'unit_ms': abs(ms), 'reset_on_disable': ms > 0,
               'zero_preset': 'next_cycle', 'adjustable': False, 'max_preset': 32767,
               'preset_devices': list(presets), **options}
              for start, end, ms, options in _fx_timer_ranges(model)]
    return {
        **_relays(True, relay, clock),
        'transfers_source': transfer,
        'timers': {'OUT': timers, 'source': {**timer, 'reset_source': control}},
        'counter': {'last': last, 'clamp_on_count': True, 'preset_devices': presets,
                    'reset': 'inhibit_until_off', 'source': {**counter, 'reset_source': control}},
    }, control


def _ql(model):
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    from plc.runtime_semantics import parameter_clock_facts
    allocation = SOURCE_DEVICE_PROFILES[model]['default_allocations']
    basic = model in _BASIC
    book = 'SH080809ENG-X'
    if model in _L:
        relay, clock = _source('SH080890ENG-AJ', 316), _source('SH080890ENG-AJ', 317)
        timer = _source('SH080889ENG-Z', 303, 304, 309, 356)
        counter = _source('SH080889ENG-Z', 310, 311)
    else:
        relay, clock = _source('SH080483ENG-BC', 490), _source('SH080483ENG-BC', 491)
        if model in _QU:
            timer = _source('SH080807ENG-AF', 364, 365, 371, 443)
            counter = _source('SH080807ENG-AF', 373, 374, 375)
        else:
            timer = _source('SH080808ENG-M', 346 if basic else 358, 402, 403, 409)
            counter = _source('SH080808ENG-M', 411, 412, 413)
    settings = {'first': 0, 'last': allocation['T'] - 1, 'reset_on_disable': True, 'zero_preset': 'immediate',
                'adjustable': True, 'max_preset': 32767, 'preset_devices': ['D', 'W', 'R', 'ZR']}
    return {
        **_relays(False, relay, clock, basic),
        **parameter_clock_facts(clock, milliseconds=not basic),
        'transfers_source': _source(book, 301, 302),
        'timers': {
            'OUT': [{**settings, 'unit_ms': 100, 'unit_step_ms': 1, 'max_unit_ms': 1000}],
            'OUTH': [{**settings, 'unit_ms': 10, 'unit_step_ms': 0.1 if basic else 0.01, 'max_unit_ms': 100}],
            'source': {**_source(book, 154, 155), 'device_source': timer}},
        'counter': {'last': allocation['C'] - 1, 'reset': 'clear_coil',
                    'preset_devices': settings['preset_devices'],
                    'source': {**_source(book, 158, 159), 'device_source': counter}},
    }, _source(book, 4, 96, 134, 135, 136, 137, 138, 139, 140, 143, 144, 145, 146, 147, 148, 149,
               152, 154, 155, 158, 162, 164, 168, 301, 302)


@lru_cache(maxsize=96)
def gx2_scan(model):
    """Internal cached table. Consumers receive independent copies."""
    if model not in _FX and model not in _QL:
        return {}
    fx = model in _FX
    facts, source = _fx(model) if fx else _ql(model)
    forms = ['LD', 'LDI', 'AND', 'ANI', 'OR', 'ORI', 'ORB', 'ANB', 'MPS', 'MRD', 'MPP',
             'OUT', 'SET', 'RST', 'PLS', 'PLF', 'MOV', 'DMOV']
    if model not in _EARLY:
        forms.extend(_EDGE)
        forms.append('INV')
    if not fx or model.startswith('FX3'):
        forms.extend(['MEP', 'MEF'])
    if model in _QU or model in _L:
        from plc.native_sequence import INVERTED
        forms.extend(sorted(INVERTED))
    forms.append('ZRST' if fx else 'OUTH')
    facts.update(
        scope=('Ordinary scan, explicit state and elapsed time, fixed or default device allocation. '
               'No high-speed counters, interrupt timing or native simulator certification.'),
        control={'forms': forms, 'reviewed_gx2': True, 'immediate_memory_writes': True,
                 'disabled_coil': False, 'disabled_set_reset': 'retain', 'shared_condition': 'saved_accumulator',
                 'max_stack_depth': 11 if fx else 16, 'sources': [source]},
        transfers={'MOV': 16, 'DMOV': 32})
    facts['counter'].update(first=0, bits=16, trigger='rising', holds_on_disable=True,
                            stops_at_preset=True, zero_preset=1, max_preset=32767)
    if not fx and model not in _QV:
        facts['control']['tc_index_max'] = 1
    if fx and model != 'FX1':
        facts['control']['zrst_clears_coil'] = True
    return facts
