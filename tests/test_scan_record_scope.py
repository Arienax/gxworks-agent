# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


import copy
import json

import pytest

from knowledge.scan_records import SCAN_RECORDS, current_scan_record, process_record, scan_packet
from plc.semantics import generation_process_fact_needs


@pytest.mark.parametrize('model, target, addresses, accepted', [
    ('FX3U', 'COUNTER', ['C0', 'C199'], True),
    ('FX3U', 'COUNTER', ['C199', 'C200'], False),
    ('FX3U', 'COUNTER', ['C235'], False),
    ('FX1', 'COUNTER', ['C099'], True),
    ('FX1', 'COUNTER', ['C136'], False),
    ('FX3U', 'TIMER', ['T250'], True),
    ('FX3U', 'TIMER', ['T255', 'T256', 'T511'], True),
    ('FX3U', 'TIMER', ['T511', 'T512'], False),
    ('FX3U', 'TIMER', ['ST10'], False),
    ('FX3U', 'TIMER', ['T10Z0'], False),
    ('FX5U', 'FIRST_SCAN', ['M8002'], False),
    ('FX5U', 'FIRST_SCAN', ['SM8002', 'SM402'], True),
    ('FX5U', 'CLOCK', ['SM414', 'SM8014'], True),
    ('Q00J', 'CLOCK', ['SM409'], False),
    ('Q03UDV', 'CLOCK', ['SM409'], True),
    ('L02', 'CLOCK', ['M8013'], False),
    ('UNKNOWN_CPU', 'FIRST_SCAN', [], False),
])
def test_requested_addresses_must_share_the_covered_scope(model, target, addresses, accepted):
    need = {'target': target, 'devices': addresses}
    result = process_record(model, need, [])
    assert bool(result) is accepted
    if result:
        assert result['source_evidence'][0]['manual_id'] and result['pdf_page']
        packet = json.loads(result['text'])
        assert packet['scope']['models'] == [model]
        assert packet['scope']['program_type'] == 'scan'
        assert result['process_fact_need'] == need


def test_clock_rows_separate_fixed_periods_from_parameter_intervals():
    value = scan_packet('FX5U', 'clock_relays')['value']
    assert value['parameter']['SM414'] == {'register': 'SD414', 'unit_ms': 1000}
    assert value['fixed']['SM8014']['on_ms'] == 30000
    assert 'SM414' not in value['fixed']
    assert 'SM415' not in scan_packet('Q00J', 'clock_relays')['value']['parameter']


@pytest.mark.parametrize('model', ['FX0', 'FX1', 'FX2NC', 'FX3U/FX3UC', 'FX5S', 'Q00J', 'L02', 'R04CPU'])
def test_scan_packet_carries_cpu_specific_pages_and_bounds(model):
    for dimension, (kind, target) in SCAN_RECORDS.items():
        packet = scan_packet(model, dimension)
        assert (packet['kind'], packet['target']) == (kind, target)
        assert packet['scope']['limitations']
        assert all(src['manual_id'] and src['revision'] and src['pdf_pages'] for src in packet['sources'])
        assert not any('device_source' in src or 'reset_source' in src for src in packet['sources'])


def test_retrieval_does_not_pair_the_polarity_of_adjacent_contacts():
    from plc.device_definitions import resolve_device_definition
    for device, key, expected in [('M8000', 'on_in_run', True), ('M8001', 'on_in_run', False),
                                  ('M8002', 'first_scan_on', True), ('M8003', 'first_scan_on', False)]:
        row = {'fact_kind': 'device', 'fact_target': device, 'text': '{}'}
        before = copy.deepcopy(row)
        result = current_scan_record(row, 'FX3U')
        assert row == before
        value = json.loads(result['text'])['value']
        assert value['devices'] == [device]
        assert value['semantic_facts'][key] is expected
        definition, = resolve_device_definition(device, 'FX3U')['definitions']
        assert definition['devices'] == [device]
        assert definition['semantic_facts'][key] is expected
        assert current_scan_record(row, 'FX5U') == before


def test_mixed_relay_questions_keep_their_addresses():
    needs = generation_process_fact_needs({}, plc_model='FX5U', requirement='M8002首次扫描，SM412时钟')
    assert [(n['target'], n['devices']) for n in needs] == [('FIRST_SCAN', ['M8002']), ('CLOCK', ['SM412'])]
    assert not process_record('FX5U', needs[0], [])
    assert process_record('FX5U', needs[1], [])


def test_process_lookup_does_not_trust_stale_authored_counter_summary(monkeypatch):
    from knowledge import fact_corpus, structured_facts
    stale = {'id': 'legacy', 'runtime_dimension': 'counter', 'text': '{"value":{"first":0,"last":99}}'}
    monkeypatch.setattr(structured_facts, '_runtime', lambda: (
        None, None, object(), None, {'corpus_kind': 'authored_plc_facts_v1'}))
    monkeypatch.setattr(fact_corpus, 'resolve', lambda *a, **kw: [stale])
    rows = structured_facts.resolve_process_records([{'target': 'COUNTER', 'devices': ['C199']},
                                                     {'target': 'COUNTER', 'devices': ['C200']}], plc_model='FX3U')
    row, = rows
    assert row['id'] == 'legacy'
    assert json.loads(row['text'])['value']['last'] == 199


def test_scan_conditions_stay_on_their_own_subrange_in_the_family_view():
    from knowledge.device_presentation import merge_device_units
    ordinary = scan_packet('FX3U', 'counter')
    scan = {k: v for k, v in ordinary.items() if k in ('kind', 'target', 'value', 'scope')}
    addresses = {'kind': 'device_family', 'target': 'C', 'scope': {'models': ['FX3U']},
                 'value': {'maximum_number': 255, 'addresses': ['C251']}}
    result, = merge_device_units([scan, addresses], plc_model='FX3U')
    family = result['value']
    assert family['maximum_number'] == 255 and 'bits' not in family
    assert family['scan_counter']['bits'] == 16 and family['scan_counter']['last'] == 199
    assert family['scan_counter']['scope']['limitations']
    assert result['scope'] == {'models': ['FX3U']}
