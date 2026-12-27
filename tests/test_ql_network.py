# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


import pytest

from plc.instruction_constraints import check_instruction_constraints
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
from plc.ir import analyze_instruction_access
from plc.ql_network import MODELS, OPS, device_table, operand_issue
from plc.validation import PLCJsonValidationError, _validate_instruction_boundaries


def check(op, cpu, token, **context):
    return check_instruction_constraints(op, {'$OPERANDS': [token]}, plc_model=cpu, language='ladder',
                                         context=context)


@pytest.mark.parametrize('op', OPS)
def test_network_selector_is_neither_read_memory_nor_a_count(op):
    for cpu in MODELS:
        form = registry.resolve_source_form(op, 1, cpu=cpu)
        assert form and form.native_operand_order == ('N',)
        assert form.execution_form == ('pulse' if op == 'SP.ZCOM' else 'continuous')
        for arg in ['J6', 'U3', f'U{device_table(cpu)[2]:X}']:
            _validate_instruction_boundaries(form, [arg], 'test', cpu)
            assert analyze_instruction_access(op, [arg], plc_model=cpu) == ([], [])
    for bad in ('J256', 'JA', 'J-1', 'U400', 'D1', 'H3', 'K3', 'J6Z2', r'U3\G0', r'J1\W0'):
        with pytest.raises(PLCJsonValidationError):
            _validate_instruction_boundaries(form, [bad], 'test', cpu)
        assert check(op, cpu, bad)['status'] == 'failed'


@pytest.mark.parametrize('cpu,first_bad', [
    ('Q00J', 'U10'), ('Q00UJ', 'U10'), ('Q00', 'U40'), ('Q01', 'U40'),
    ('Q02', 'U200'), ('Q01U', 'U200'), ('Q03UDV', 'U200'), ('L02', 'U200'), ('L06', 'U200')
])
def test_network_heads_distinguish_program_check_from_assignment(cpu, first_bad):
    for op in OPS:
        assert operand_issue(op, [first_bad], cpu)
        prev = 'U%X' % (int(first_bad[1:], 16) - 1)
        assert not operand_issue(op, [prev], cpu)
        detail = check(op, cpu, prev)
        assert detail['status'] == 'unverified'
        finding = next(f for f in detail['findings'] if f['code'] == 'PLC_NETWORK_MODULE_CONFIGURATION')
        assert ('Outside' in finding['message']) == (int(prev[1:], 16) > device_table(cpu)[2])
        for ext in ['U3E0', 'U3FF']:
            assert bool(operand_issue(op, [ext], cpu)) == (cpu in ('Q00J', 'Q00UJ', 'L02', 'L06'))
        assert operand_issue(op, ['U3E0'], 'Q12PRH')
        assert not operand_issue(op, ['U3E0'], 'Q12PH')


@pytest.mark.parametrize('op', OPS)
def test_only_l_network_number_requires_this_serial(op):
    for cpu in ('L02', 'L26-PBT'):
        assert check(op, cpu, 'J6', cpu_serial_first_five=13011)['status'] == 'failed'
        for token, serial in [('J6', 13012), ('U3', 13011)]:
            report = check(op, cpu, token, cpu_serial_first_five=serial)
            assert report['status'] == 'unverified'
            assert not any(f.get('minimum') == 13012 for f in report['findings'])
        assert any(f.get('minimum') == 13012 for f in check(op, cpu, 'J6')['findings'])
    assert check(op, 'Q00J', 'J6', cpu_serial_first_five=10000)['status'] == 'unverified'
    assert 'X/Y30 ' in next(f['message'] for f in check(op, 'Q02', 'U3')['findings']
                           if f['code'] == 'PLC_NETWORK_MODULE_CONFIGURATION')


@pytest.mark.parametrize('op', (*OPS, 'COM'))
def test_refresh_restrictions_follow_task_and_actual_system_configuration(op):
    def inspect(cpu, **ctx):
        return check_instruction_constraints(op, {'$OPERANDS': [] if op == 'COM' else ['U3']},
                                             plc_model=cpu, language='ladder', context=ctx)

    for cpu in ('Q00', 'Q03UDV', 'Q12PRH', 'L06'):
        for kind in ('interrupt_program', 'fixed_scan', 'fixed_cycle_execution_type_program'):
            assert inspect(cpu, program_type=kind)['status'] == 'failed'
        assert (inspect(cpu, program_type='low_speed')['status'] == 'failed') == (op == 'COM')
    for mode, expected in ((None, 'unverified'), ('single_cpu_debug', None), ('redundant_system',
                               'unverified' if op == 'COM' else 'failed')):
        report = inspect('Q12PRH', hardware={'system_configuration': mode} if mode else {})
        issues = [f['status'] for f in report['findings'] if f['code'] == 'PLC_REDUNDANT_REFRESH']
        assert issues == ([expected] if expected else [])
        if expected:
            assert report['status'] == expected
    assert all(f['code'] != 'PLC_REDUNDANT_REFRESH' for f in inspect('Q12PH')['findings'])
