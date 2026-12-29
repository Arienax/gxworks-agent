# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import pytest

from plc.gx3_migration import check_gx3_migration


def test_fx3_to_fx5_migration_reports_devices_calls_and_types():
    source = '''VAR bits : WORD; speed : INT; flag : BOOL; TimerInstance : TON; END_VAR
    M30 := M8000;
    D40 := D8000;
    ZRN(TRUE, K3000, K200, X0, Y0);
    bits := bits + speed;
    speed := bits;
    D90:E := speed;
    TimerInstance(IN := X1, PT := T#5s, Q := flag);'''
    findings = check_gx3_migration(source, source_cpu='FX3U', target_cpu='FX5U')
    assert [(f['code'], f['severity']) for f in findings] == [
        ('GX3_DEVICE_UNAVAILABLE', 'error'), ('GX3_DEVICE_UNAVAILABLE', 'error'),
        ('GX3_ZRN_MIGRATION', 'warning'), ('GX3_MIXED_WORD_INT', 'error'), ('GX3_ASSIGNMENT_TYPE', 'error'),
        ('GX3_IMPLICIT_INT_REAL', 'warning'), ('GX3_FB_OUTPUT_ASSOCIATION', 'warning'),
    ]
    for finding, replacement in zip(findings, ('SM400', 'SD8000', 'DSZR', 'WORD_TO_INT',
                                                'WORD_TO_INT', 'INT_TO_REAL', '=>')):
        assert finding['message'] and finding['manual_citation']
        assert replacement in finding['suggested_fix']
    assert 'SH-082703ENG-C' in findings[2]['manual_citation']


@pytest.mark.parametrize('cpu', ['Q03UDV', 'L02'])
def test_ql_to_r04_migration_uses_r04_rules(cpu):
    source = '''M30 := M8000;
    D40 := D8000;
    M31 := SM8000;
    D41 := SD8000;
    OUTHS(X1, TC0, 25);
    D42 := D0:U + INT#2;
    M34 := LSTS0;'''
    findings = check_gx3_migration(source, source_cpu=cpu, target_cpu='R04', language='inline_st')
    assert [f['code'] for f in findings] == [
        'GX3_DEVICE_UNAVAILABLE', 'GX3_DEVICE_UNAVAILABLE', 'GX3_OUTHS_UNAVAILABLE',
        'GX3_MIXED_WORD_INT', 'GX3_LST_UNALLOCATED',
    ]
    assert 'L08510ENG-I' in findings[0]['manual_citation']
    assert 'SH-082488ENG-J' in findings[-1]['manual_citation']
    configured = check_gx3_migration(source, source_cpu=cpu, target_cpu='R04CPU',
                                    project_context={'device_points': {'LST': 64}})
    assert [f['code'] for f in configured] == [f['code'] for f in findings[:-1]]


@pytest.mark.parametrize('source_cpu, target_cpu', [('FX3U', 'FX5U'), ('Q03UDV', 'R04CPU'), ('L02', 'R08CPU')])
def test_migration_skips_unverified_constructs_and_inactive_text(source_cpu, target_cpu):
    source = '''VAR wide : WSTRING; END_VAR
    wide := "SM8000 D8000 ZRN(TRUE)";
    /* M8000 OUTHS(X1, TC0, 20); */
    D43 := ADD(INT#3);'''
    assert check_gx3_migration(source, source_cpu=source_cpu, target_cpu=target_cpu) == []


def test_migration_skips_unrelated_targets_and_declared_shadows():
    assert check_gx3_migration('M10 := M8000;', source_cpu='Q03UDV', target_cpu='FX5U') == []
    assert check_gx3_migration('M10 := M8000;', source_cpu='FX3U', target_cpu='Q03UDV') == []
    assert check_gx3_migration('VAR M8000 : BOOL; END_VAR M10 := M8000;', source_cpu='FX3U', target_cpu='FX5U') == []
    # SH-081266ENG-AF pp.174–175. GX Works3 1.130 also rejects OUTHS on R08CPU.
    items = check_gx3_migration('M10 := SM8000; OUTHS(X1, TC0, 25);', source_cpu='Q03UDV', target_cpu='R08CPU')
    assert [x['code'] for x in items] == ['GX3_OUTHS_UNAVAILABLE']
