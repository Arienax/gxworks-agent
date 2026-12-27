# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Regression cases for exact manual sections, including chapter-name aliases."""
import pytest

from knowledge.manual_locator import locate_manuals, manual_read_workflow


@pytest.mark.parametrize('cpu,device,book,page', [
    ('FX3U', 'CN200', 'structured_fundamentals_o', 57),
    ('L02', 'TS0', 'structured_fundamentals_o', 56),
    ('Q03UDV', 'STC0', 'structured_fundamentals_o', 56),
    ('FX5S', 'LCN0', 'jy997d55401ah', 58),
    ('R08PCPU', 'LSTN10', 'sh082493engg', 512),
    ('MXR300-16', 'LCC0', 'sh082641enge', 475),
])
def test_timer_and_counter_names_locate_the_members_device_table(cpu, device, book, page):
    reply = locate_manuals(device, plc_model=cpu, language='st', top_k=1)
    row, = reply['references']
    assert row['reference_kind'] == 'device' and row['matched_targets'] == [device]
    assert (row['manual_id'], row['pdf_pages']) == (book, [page])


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


def test_ipd_serial_breakpoint_supplement_is_limited_to_its_cpu_families():
    from knowledge.manual_locator import official_manual

    book = official_manual('sh080449chnb')
    assert book['cache_only'] and book['official_url'].endswith('&id=969')
    for cpu in ('Q02PH', 'Q06PH', 'Q12PH', 'Q25PH', 'Q12PRH', 'Q25PRH', 'Q04UDPV', 'Q26UDPV'):
        rows = locate_manuals('S.IPD', plc_model=cpu, language='ladder', top_k=5)['references']
        assert rows[0]['manual_id'] == 'sh080316ei' and 131 in rows[0]['pdf_pages']
        assert any(r['manual_id'] == 'sh080449chnb' and 127 in r['pdf_pages']
                   for r in rows) == (not cpu.endswith('UDPV'))


def test_legacy_fx_coil_bookmarks_cover_variants_and_double_coils():
    row = first('FX1S', 'OUT')
    assert row['manual_id'] == 'jy992d88101e'
    assert row['section_number'] == '2.5' and row['pdf_pages'] == [28, 29]


def test_legacy_model_revision_pages_stay_separate_from_the_fx1_section_and_simulator_column():
    from knowledge.manual_locator import official_manual

    assert official_manual('sh080468engp')['revision'] == 'P'
    for cpu, op, page in [('FXU', 'PID', 257), ('FX0N', 'BMOV', 148), ('FX0N', 'ASCI', 249)]:
        rows = locate_manuals(op, plc_model=cpu, language='ladder', top_k=10)['references']
        assert any(r['manual_id'] == 'jy992d59101c' and page in r['pdf_pages'] for r in rows)
        assert not any(r['manual_id'] == 'jy992d58801b' for r in rows)


@pytest.mark.parametrize('cpu,query,first_page', [
    ('Q03UDV', 'FROM H3E1 K0 D10 K1', 865), ('Q00', 'TO K992 K0 D20 K3', 860),
    ('Q02H', 'FROM H003E2 K0 D10 K1', 865), ('Q12PH', 'FROMP H3E2 K0 D0 K1', 865),
    ('Q00UJ', 'FROM H0 K0 D10 K1', 510), ('Q00J', 'TOP K0 K0 D20 K3', 513),
    ('Q03UD', 'FROM H3E1Z1 K0 D20 K1', 510), ('Q00UJ', 'FROM H3E1 K0 D10 K1', 865),
])
def test_buffer_module_and_cpu_shared_memory_have_separate_read_and_write_chapters(cpu, query, first_page):
    refs = locate_manuals(query, plc_model=cpu, language='ladder', top_k=7)['references']
    assert refs[0]['manual_id'] == 'sh080809engx' and refs[0]['pdf_pages'][0] == first_page
    other = (513, 860) if 'FROM' in query else (510, 865)
    assert not any(r['pdf_pages'][0] in other for r in refs if r['manual_id'] == 'sh080809engx')
    if cpu in ('Q02H', 'Q12PH'):
        assert refs[0]['pdf_pages'] == [865, 868, 869]
    if cpu == 'Q00UJ' and first_page == 865:
        assert any(r['manual_id'] == 'sh080485engv' and r['pdf_pages'] == [17] for r in refs[:3])


def test_fx1nc_table_references_have_a_registered_manual_and_select_the_exact_relay():
    from knowledge.official_manual_pages import _registered_publication

    key = 'jy992d62001s'
    manual = _registered_publication(key)
    assert (manual['manual_number'], manual['revision'], manual['language']) == ('JY992D62001', 'S', 'ja')
    for query, page in [('SFRD', 212), ('SFWR', 212), ('BMOV', 190), ('M8024', 388), ('M8022', 388)]:
        rows = locate_manuals(query, plc_model='FX1NC', language='ladder', top_k=10)['references']
        assert any(r['manual_id'] == key and page in r['pdf_pages'] for r in rows)
    for cpu, query in [('FX1NC', 'M30'), ('FX3U', 'SFRD'), ('FX1', 'BMOV')]:
        rows = locate_manuals(query, plc_model=cpu, language='ladder', top_k=10)['references']
        assert all(r['manual_id'] != key for r in rows)
