# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Regression cases for exact manual sections, including chapter-name aliases."""
import pytest

from knowledge.manual_locator import locate_manuals, manual_read_workflow


def first(model, query, language='ladder'):
    result = locate_manuals(query, plc_model=model, language=language, top_k=1)
    row, = result['references']
    assert row['reference_kind'] == 'instruction'
    assert row['matched_targets'][0] == query
    return row


@pytest.mark.parametrize('op', ['ADD', 'ADDP', 'DADD', 'DADDP'])
def test_fx3_addition_uses_fnc_body_and_not_the_example_on_reading_instructions(op):
    row = first('FX3U', op)
    assert row['section_number'] == '10.1'
    assert manual_read_workflow([row])['page_requests'] == [
        {'manual_id': 'fx3_programming_r', 'pdf_pages': [273, 274]}]


@pytest.mark.parametrize('cpu,op,book,page', [
    ('FX0N', 'LDP', 'jy992d48301j', 34),
    ('FX1', 'ORP', 'jy992d59101c', 61),
    ('FX1', 'DMOV', 'jy992d58801b', 91),
    ('FX1', 'DHSCR', 'jy992d58801b', 96),
    ('FX1', 'DHSCS', 'jy992d58801b', 96),
    ('FX1', 'DANDP', 'jy992d58801b', 93),
    ('FX1', 'REFF', 'jy992d58801b', 95),
    ('FX1', 'VRRDP', 'jy992d58801b', 96),
    ('FX1', 'SET', 'jy992d59101c', 74),
    ('FX1N', 'ANDP', 'jy992d88101e', 33),
    ('FX2N', 'ORP', 'jy992d88101e', 34),
    ('FX3S', 'LDP', 'fx3_programming_r', 196),
    ('FX3U/FX3UC', 'ORP', 'fx3_programming_r', 196),
    ('Q03UDV', 'ANDP', 'sh080809engx', 137),
    ('L02', 'LDP', 'sh080809engx', 137),
    ('Q00', 'ORP', 'sh080809engx', 137),
    ('L26-BT', 'LD', 'sh080809engx', 134),
])
def test_edge_contact_is_not_a_pulse_variant_of_a_level_contact(cpu, op, book, page):
    row = first(cpu, op)
    assert row['manual_id'] == book and row['pdf_pages'][0] == page


@pytest.mark.parametrize('mnemonic,language,page', [
    ('S_OUT2', 'st', 68), ('S.OUT2', 'ladder', 68), ('S.2PID', 'ladder', 101),
    ('S_2PID', 'st', 101), ('S_SUM', 'st', 215), ('S_GT', 'st', 236), ('S_AT1', 'st', 249),
    ('S.>', 'ladder', 236), ('S.<', 'ladder', 238), ('S.=', 'ladder', 240),
    ('S.>=', 'ladder', 242), ('S.<=', 'ladder', 244), ('S_LE', 'st', 244),
])
def test_process_control_forms_resolve_the_same_cpu_specific_body(mnemonic, language, page):
    row = first('Q02PH', mnemonic, language)
    assert row['manual_id'] == 'sh080316ei' and row['pdf_pages'][0] == page
    other = locate_manuals(mnemonic, plc_model='L02', language=language)['references']
    assert all(r['manual_id'] != 'sh080316ei' for r in other)


def test_legacy_fx_coil_bookmarks_cover_variants_and_double_coils():
    row = first('FX1S', 'OUT')
    assert row['manual_id'] == 'jy992d88101e'
    assert row['section_number'] == '2.5' and row['pdf_pages'] == [28, 29]
