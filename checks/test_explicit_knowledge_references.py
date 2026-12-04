# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

import json

import pytest

from knowledge.fact_corpus import resolve, runtime_index_path
from knowledge.retriever import build_knowledge_context, requested_reference_targets, retrieve_fact_aware_knowledge
from scripts.runtime_knowledge_resources import stage_original_cases


CASE_IDS = {'case:timer_m8000_not_oscillator', 'case:fx3u_timer_clock_oscillator'}
DESIGN_REQUEST = 'Compare bit state machine and register state machine'
EXAMPLE_REQUEST = 'Compare FX3U timer oscillator using M8000 and M8013 clock'


@pytest.mark.parametrize('query', [
    'Do not use latch design; explain LD',
    '不用置位复位/不要锁存',
    'Implement latch design',
    'Ladder input toggles an output',
])
def test_reference_targets_require_explicit_positive_intent(query):
    assert requested_reference_targets(query) == ([], [])
    context = build_knowledge_context(query, plc_model='FX3U', task_type='edit', top_k=1)
    assert all(row.get('fact_kind') not in {'design', 'example'} for row in context.manifest['records'])


def test_explicit_lanes_exclude_design_and_examples_from_exact_and_broad_retrieval():
    for query in (DESIGN_REQUEST, EXAMPLE_REQUEST):
        rows = retrieve_fact_aware_knowledge(query, plc_model='FX3U', task_type='generate', top_k=2,
                                             source_lanes=('fact',))
        assert all(row.get('fact_kind') not in {'design', 'example'} for row in rows)


def test_runtime_design_and_example_identifiers_keep_their_stored_case():
    if runtime_index_path() is None:
        pytest.skip('Requires the installed reviewed PLC fact index')
    known_design = resolve('design', ['BIT_STATE_MACHINE'], plc_model='FX3U')
    known_example = resolve('example', ['BATCH_SUM'], plc_model='FX3U')
    assert known_design and known_example
    assert known_design[0]['fact_target'] == 'bit_state_machine'
    assert known_example[0]['fact_target'] == 'batch_sum'

    expected_id = known_design[0]['id']
    rows = retrieve_fact_aware_knowledge(DESIGN_REQUEST, plc_model='FX3U', task_type='generate',
                                         top_k=0, source_lanes=('design',))
    assert expected_id in {row['id'] for row in rows if row.get('fact_target') == 'bit_state_machine'}
    context = build_knowledge_context(DESIGN_REQUEST, plc_model='FX3U', task_type='generate', top_k=1)
    assert expected_id in {row['id'] for row in context.manifest['records'] if row['role'] == 'design_reference'}


def test_timed_cases_are_delivered_only_for_the_verified_cpu_and_explicit_requests():
    rows = retrieve_fact_aware_knowledge(EXAMPLE_REQUEST, plc_model='FX3U', task_type='generate',
                                         top_k=0, source_lanes=('example',))
    assert {row['id'] for row in rows} == CASE_IDS
    context = build_knowledge_context(EXAMPLE_REQUEST, plc_model='FX3U', task_type='generate', top_k=1)
    assert CASE_IDS <= {row['id'] for row in context.manifest['records']}
    assert {row['fact_target'] for row in retrieve_fact_aware_knowledge(
        'fx3u_timer_clock_oscillator', plc_model='FX3U', task_type='generate',
         top_k=0, source_lanes=('example',))} == {'fx3u_timer_clock_oscillator'}
    assert not retrieve_fact_aware_knowledge(EXAMPLE_REQUEST, plc_model='Q03UDV',
                                            top_k=0, source_lanes=('example',))


def test_release_staging_merges_verified_timed_cases_idempotently(tmp_path):
    staged = tmp_path / 'original_cases.json'
    staged.write_text(json.dumps({'schema_version': 1, 'cases': [{'id': 'existing-case'}]}), encoding='utf-8')
    stage_original_cases(staged)
    first = staged.read_bytes()
    stage_original_cases(staged)
    assert staged.read_bytes() == first
    cases = {case['id']: case for case in json.loads(first)['cases']}
    assert set(cases) == {'existing-case', *(identity.removeprefix('case:') for identity in CASE_IDS)}
    for identity in CASE_IDS:
        case = cases[identity.removeprefix('case:')]
        assert case['verification']['static_ir'] == case['verification']['bounded_scan'] == 'passed'
        assert case['verification']['hardware'] == 'not_performed'
        assert all('expected' in frame and 'timestamp_ms' in frame for frame in case['frames'])
