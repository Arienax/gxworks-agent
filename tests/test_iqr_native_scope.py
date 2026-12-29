# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


import pytest

from application.compact_bindings import CompactBindings
from plc.instruction_constraints import check_instruction_constraints
from plc.native_scope import native_exclusion, native_limit, native_requirement
from plc.validation import _confirmed_instruction_versions


def applicability(cpu, op, **kwargs):
    return check_instruction_constraints(op, {}, language='ladder', plc_model=cpu, context=kwargs,
                                         root_dimensions={'constraints.cpu_availability'})


@pytest.mark.parametrize('op,page', [
    ('CMPP_U', 224), ('DZCP_U', 230), ('SFTRP', 377), ('WSFL', 389), ('SMOVP', 536), ('DSWAP', 561),
    ('DSERMMP', 735), ('DBONP', 743), ('DSQRT', 779), ('CCDP', 782), ('EDZCP', 878), ('TZCPP', 1130),
    ('HOURM', 1142), ('DHOURM', 1144), ('PID', 1260)])
def test_iqr_firmware_17_has_both_small_cpu_exception_and_versioned_models(op, page):
    for cpu in ('R00CPU', 'R01CPU', 'R02CPU'):
        assert native_limit(op, cpu) is None
    for cpu in ('R04CPU', 'R120ENCPU'):
        assert native_limit(op, cpu).pages == (page,)
        assert native_requirement(op, cpu, {})['status'] == 'unverified'
        assert native_requirement(op, cpu, {'cpu_version': '16'})['status'] == 'failed'
        assert native_requirement(op, cpu, {'software_version': '1.019W'})['status'] == 'failed'
        assert native_requirement(op, cpu, {'cpu_version': '17', 'software_version': '1.020W'}) is None
        assert native_requirement(op, cpu, {'hardware': {'firmware_version': 18},
                                            'software_version': '1.130'}) is None
    for cpu in ('R08PCPU', 'R16PSFCPU', 'R32SFCPU'):
        issue = native_exclusion(op, cpu)
        assert issue['source'] == {'manual_number': 'SH081266ENG', 'revision': 'AF', 'pdf_pages': [page]}


def test_known_failure_wins_over_missing_context_and_never_attaches_to_other_series_or_languages():
    detail = applicability('R04CPU', 'BON', software_version='1.018A')['findings'][0]
    assert detail['status'] == 'failed'
    assert detail['reason'] == 'gx_works3_incompatible'
    assert [c['status'] for c in detail['requirements']] == ['unverified', 'failed']
    missing = applicability('R08CPU', 'DBON', cpu_version='17')
    assert any(c.get('reason') == 'gx_works3_required' for c in missing['findings'])
    assert applicability('R08PCPU', 'DBON')['status'] == 'failed'
    for cpu in ('R16NCCPU', 'R10CPU', 'L08HCPU', 'FX5U', 'MXR300-16'):
        assert native_limit('BON', cpu) is None
    for op in ('PIDP', 'PHASEP', 'HOURMP', 'DCMP_UP', 'SORTTBLP', 'MOV', 'BMOV'):
        assert native_limit(op, 'R08PCPU') is None
    st = check_instruction_constraints('BON', {}, language='st', plc_model='R08PCPU')
    assert not any(c.get('code') == 'PLC_NATIVE_CPU_UNAVAILABLE' for c in st['findings'])


@pytest.mark.parametrize('cpu,op,firmware,tool', [
    ('R02CPU', 'PHASECHG', 24, '1.075D'), ('R04CPU', 'PHASE', 57, '1.075D'),
    ('R02CPU', 'EDSFTLP', 6, '1.047Z'), ('R04ENCPU', 'DDSFRP', 31, '1.040S'),
    ('R00CPU', 'SORTTBL_U', 8, '1.050C'), ('R01CPU', 'SP.FMOVE', 8, '1.050C'),
    ('R04ENCPU', 'DSORTTBL2_U', 40, '1.050C'), ('R08PCPU', 'SEC2DATEP_U', 21, '1.040S'),
    ('R08PCPU', 'SP.SLMPSND', 13, '1.040S'), ('R04CPU', 'SP.FTPGET', 22, '1.025B'),
    ('R04ENCPU', 'M.DDWR', 25, '1.032J'), ('R08SFCPU', 'DP.DDRD', 17, '1.055H'),
    ('R16SFCPU', 'SP.SIDRD', 15, '1.050C'), ('R32SFCPU', 'DATATRG', 23, '1.070Y')])
def test_environment_pairs(cpu, op, firmware, tool):
    need = native_limit(op, cpu).environment
    assert (need.firmware, need.software) == (firmware, tool)
    assert native_requirement(op, cpu, {'cpu_version': str(firmware), 'software_version': tool}) is None
    assert native_requirement(op, cpu, {'cpu_version': str(firmware - 1), 'software_version': tool})[
        'status'] == 'failed'


def test_distributed_rows_and_small_cpu_exceptions():
    for op in ('D.DDWR', 'DP.DDWR'):
        assert native_exclusion(op, 'R08SFCPU')
    for op in ('M.DDWR', 'MP.DDWR', 'M.DDRD', 'MP.DDRD'):
        assert native_limit(op, 'R08SFCPU') is None
    for op in ('SP.FREAD', 'SP.FWRITE', 'LOGTRGR', 'SP.FSTATUS'):
        assert native_exclusion(op, 'R00CPU')
        assert not native_exclusion(op, 'R01CPU')
    assert native_exclusion('DBOPENP', 'R02CPU')
    assert native_limit('DBOPENP', 'R08CPU') is None
    assert native_exclusion('PABORT', 'R04CPU')
    assert native_limit('PABORT', 'R16PSFCPU') is None
    assert native_limit('SP.CONTSW', 'R16PSFCPU') is None
    assert native_exclusion('CONTWR', 'R16PSFCPU')


def test_production_is_neither_serial_nor_firmware_and_propagates_through_compact():
    spec = {'cpu_serial_first_five': 99999, 'software_version': '1.065T',
            'hardware_profile': {'firmware_version': '50'}}
    bindings = CompactBindings('R04ENCPU', spec)
    missing = bindings._applicability('DATATRG', {})
    assert missing['reason'] == 'production_digits_3_4_required'
    assert missing['source']['production']['pdf_pages'] == [1147, 1149]
    spec['hardware_profile']['production_digits_3_4'] = '31'
    assert CompactBindings('R04ENCPU', spec)._applicability('DATATRG', {})['status'] == 'failed'
    assert CompactBindings('R04CPU', spec)._applicability('DATATRG', {})['status'] == 'passed'
    spec['hardware_profile']['production_digits_3_4'] = '32'
    assert CompactBindings('R04ENCPU', spec)._applicability('DATATRG', {})['status'] == 'passed'
    assert native_exclusion('DATATRG', 'R02CPU')
    assert native_exclusion('DATATRG', 'R16PSFCPU')


def test_process_and_redundant_mode_are_separate_and_uncertain_versions_remain_unknown():
    context = _confirmed_instruction_versions({'hardware_profile': {'process_mode': 'process'}})
    for op in ('STMR', 'ROTC', 'RAMPQ', 'MP.DDRD'):
        assert native_requirement(op, 'R16PCPU', context) is None
        assert native_requirement(op, 'R16PCPU', {})['status'] == 'unverified'
        assert native_requirement(op, 'R16PCPU', {'process_mode': 'redundant'})['status'] == 'failed'
    assert native_requirement('SP.CONTSW', 'R16PCPU', context)['status'] == 'failed'
    assert native_requirement('CONTWR', 'R16PCPU', {'cpu_version': '18', 'software_version': '1.050C',
                                                    'process_mode': 'redundant'}) is None
    for fw, tool in [('17', '1.020'), ('17', '1.020A'), ('1.017', '1.020W'), ('17', 'broken')]:
        assert native_requirement('SFTR', 'R16CPU', {'cpu_version': fw, 'software_version': tool})[
            'status'] == 'unverified'
    issue = native_requirement('BON', 'R16CPU', {'cpu_version': '17', 'hardware': {'firmware_version': 16},
                                                'software_version': '1.020W'})
    assert issue['status'] == 'unverified'
