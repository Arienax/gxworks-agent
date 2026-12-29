# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""MELSEC Q/L native network refresh. SH-080809ENG-X, section 8.1."""
from __future__ import annotations

from collections.abc import Mapping
import re

from plc.gx2_scan_facts import _BASIC, _L, _QH, _QL
from plc.ql_data import _slot, native_contract

OPS = ('S.ZCOM', 'SP.ZCOM')
MODELS = tuple(sorted(cpu for cpu in _QL if '/' not in cpu))
PAGES = (829, 830, 831, 832, 833)


def contracts(source):
    for op in OPS:
        yield native_contract(op, [_slot('N', 'control')], list(MODELS), op == 'SP.ZCOM', source, PAGES)


def device_table(cpu):
    """Ordinary I/O heads in each CPU manual, separate from GX Works2 syntax."""
    if cpu in _BASIC:
        return 'SH080808ENG-M', (379, 470, 471), 0xF if cpu == 'Q00J' else 0x3F
    if cpu in _QH:
        return 'SH080808ENG-M', (381, 470, 471), 0xFF
    if cpu in _L:
        return 'SH080889ENG-Z', (291, 342), 0x3F if cpu.startswith('L02') else 0xFF
    if cpu in ('Q00UJ', 'Q00U', 'Q01U', 'Q02U'):
        high = {'Q00UJ': 0xF, 'Q00U': 0x3F, 'Q01U': 0x3F, 'Q02U': 0x7F}
        return 'SH080807ENG-AF', (341, 342, 419, 420), high[cpu]
    return 'SH080807ENG-AF', (344, 347, 419, 420), 0x1FF


def pin(cpu):
    return dict(name='N', type='WORD', direction='input', role='network_or_module_selector',
                passing='selector', alternatives=[
                    dict(prefix='J', radix=10, meaning='host_network_number'),
                    dict(prefix='U', radix=16, meaning='module_start_io_divided_by_16',
                         ordinary_io_last=device_table(cpu)[2])])


def parameters(spec, op, args, cpu):
    if (op in OPS and cpu in _QL and spec is not None and spec.supports_cpu(cpu) and len(args) == 1
            and tuple(spec.native_operand_order) == ('N',)
            and any(s.get('manual') == 'SH080809ENG' and s.get('revision') == 'X'
                    and s.get('pdf_page') == 829 for s in spec.contract_sources)):
        return [[pin(cpu)]]


def selector(token):
    token = str(token).strip().upper()
    if re.fullmatch(r'J[0-9]+|U[0-9A-F]+', token):
        # Ignore leading zeros but bound the conversion of an untrusted string.
        return token[0], int((token[1:].lstrip('0') or '0')[:4], 10 if token[0] == 'J' else 16)
    return None


def _issue(op, cpu, token, message):
    manual, pages, _ = device_table(cpu)
    book, edition = manual.split('-')
    return dict(code='QL_NETWORK_SELECTOR', severity='error', operand_index=0, operand=token,
                message=f'{op} {message}', dimension='constraints.operand_range',
                sources=[dict(manual_number='SH080809ENG', revision='X', pdf_pages=[829, 830, 833]),
                         dict(manual_number=book, revision=edition, pdf_pages=list(pages))])


def operand_issue(op, args, cpu):
    if op not in OPS or cpu not in _QL or not isinstance(args, (list, tuple)) or len(args) != 1:
        return None
    token = args[0]
    parsed = selector(token)
    if not parsed:
        return _issue(op, cpu, token, 'requires a decimal J network number or a hexadecimal U module selector')
    kind, n = parsed
    if kind == 'J':
        if n > 255:
            return _issue(op, cpu, token, 'network selector exceeds J255')
        return None
    # GX Works2 Program Check 0x050C9327 is narrower than a 16-bit token
    # and can be wider than the CPU device table. A syntactically valid
    # special U address does not prove it is a network or intelligent module.
    limit = device_table(cpu)[2] if cpu in _BASIC or cpu == 'Q00UJ' else 0x1FF
    special = cpu not in _L and cpu not in ('Q00J', 'Q00UJ') and not cpu.endswith('PRH')
    if n > limit and not (special and 0x3E0 <= n <= 0x3FF):
        return _issue(op, cpu, token, f'{token} is outside the module selector range for {cpu}')
    return None


def _program_restrictions(op, cpu, context):
    if (op != 'COM' and op not in OPS) or cpu not in _QL:
        return ()
    tasks = ('interrupt', 'interrupt_program', 'fixed_cycle', 'fixed_scan',
             'fixed_cycle_execution_type_program', 'fixed_scan_execution_type_program')
    if op == 'COM':
        tasks += ('low_speed', 'low_speed_execution_type_program')
    for field in ('program_type', 'program_context'):
        task = str(context.get(field, '')).lower()
        if task in tasks:
            return (dict(code='PLC_REFRESH_PROGRAM_CONTEXT', severity='error', status='failed',
                         fact_id='refresh_task:' + op, target=op, cpu=cpu,
                         dimension='constraints.operand_range', message=f'{op} cannot run in {task}',
                         sources=[dict(manual_number='SH080809ENG', revision='X',
                                       pdf_pages=[492, 495] if op == 'COM' else [832])]),)
    if not cpu.endswith('PRH'):
        return ()
    # The hardware table lists the instruction. Table 7.4 restricts its
    # individual refresh items when the CPU runs in a redundant system.
    hardware = context.get('hardware')
    config = hardware.get('system_configuration') if isinstance(hardware, Mapping) else None
    if config == 'single_cpu_debug':
        return ()
    failed = op in OPS and config == 'redundant_system'
    message = ('Only I/O refresh and general data processing can be selected by COM in a redundant system.'
               if op == 'COM' else 'Neither ZCOM refresh item is selectable in a redundant system.')
    return (dict(code='PLC_REDUNDANT_REFRESH', severity='error' if failed else 'unverified',
                 status='failed' if failed else 'unverified', fact_id='redundant_refresh:' + op,
                 target=op, cpu=cpu, dimension='constraints.operand_range',
                 message=message + ' A system switch before tracking may restore previous outputs.',
                 sources=[dict(manual_number='SH080486ENG', revision='AA', pdf_pages=[308, 391, 392])]),)


def cautions(op, args, cpu, context):
    restrictions = _program_restrictions(op, cpu, context)
    if (op not in OPS or cpu not in _QL or not isinstance(args, (list, tuple)) or len(args) != 1
            or operand_issue(op, args, cpu)):
        return restrictions
    kind, n = selector(args[0])
    if kind == 'J':
        message = 'Verify that this network is connected to the host and has refresh parameters.'
        if n == 0 or (cpu in _BASIC and n > 239):
            message = 'Outside ordinary network numbers. ' + message
    else:
        high = device_table(cpu)[2]
        message = f'Check the network or intelligent module at X/Y{n << 4:X} and its refresh settings.'
        if n > high:
            message = f'Outside the ordinary I/O range U0..U{high:X}. ' + message
    detail = _issue(op, cpu, args[0], message)
    detail.update(code='PLC_NETWORK_MODULE_CONFIGURATION', status='unverified', severity='unverified',
                  fact_id='native_network:' + op, target=op, cpu=cpu)
    return (*restrictions, detail)
