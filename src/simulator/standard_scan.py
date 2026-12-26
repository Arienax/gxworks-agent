# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Execution conditions for documented ordinary scans."""
from __future__ import annotations

from decimal import Decimal
import re

from plc.instruction_definition import UnknownInstructionSemantics
from plc.validation import is_bit_device, parse_device_address


def _ordinary_tc(prefix, number, facts):
    return (prefix == 'T' and any(t['first'] <= number <= t['last'] for t in facts['timers']['OUT'])
            or prefix == 'C' and number <= facts['counter']['last'])


def indexed_tc(operand, facts):
    """SH080809ENG-X pp.155,158. This limit never applies to the preset."""
    maximum = facts['control'].get('tc_index_max')
    if maximum is not None:
        match = re.fullmatch(r'(?:T|C)\d+Z(\d+)', operand, re.I)
        if match and int(match[1]) > maximum:
            raise UnknownInstructionSemantics('contact_index_unverified:' + operand)


def _check_allocation(parsed, model, device, words=1):
    """The standard scan has no user memory settings. Stay within the default allocation."""
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    profile = SOURCE_DEVICE_PROFILES[model]
    prefix, first = parsed
    count = profile.get('default_allocations', {}).get(prefix)
    if count is None:
        return
    points = 1 if prefix == 'LZ' else words
    if first + points > count:
        raise UnknownInstructionSemantics('device_allocation_unverified:' + device)


def contact(device, model, facts):
    parsed = parse_device_address(device, model)
    if (not parsed or not is_bit_device(device, model)
            or parsed[0] in {'TS', 'TC', 'CS', 'CC', 'ST', 'LT', 'LC', 'LST'}):
        raise UnknownInstructionSemantics('contact_device_unverified:' + device)
    if parsed[0] in {'T', 'C'} and not _ordinary_tc(*parsed, facts):
        raise UnknownInstructionSemantics('contact_allocation_unverified:' + device)
    _check_allocation(parsed, model, device)


def control_target(op, args, model, facts):
    """Validate a resolved coil before writing. RST also accepts whole words."""
    if len(args) != 1:
        raise UnknownInstructionSemantics('control_operand_count_unverified')
    device = args[0]
    parsed = parse_device_address(device, model)
    if not parsed or '.' in device:
        raise UnknownInstructionSemantics('control_device_unverified:' + device)
    prefix, number = parsed
    _check_allocation(parsed, model, device)
    gx2 = facts['control'].get('reviewed_gx2')
    if op == 'RST' and (_ordinary_tc(prefix, number, facts) or prefix in {'D', 'W', 'R', 'ZR', 'Z'}
                        or gx2 and prefix == 'V'):
        return
    if gx2 and prefix == 'S' and op in {'SET', 'RST', 'OUT'} and is_bit_device(device, model):
        return
    if prefix not in {'M', 'L', 'B', 'Y'} or not is_bit_device(device, model):
        raise UnknownInstructionSemantics('control_device_unverified:' + device)


def word_transfer(operands, model, bits):
    """Don't turn a missing owner into permission to write arbitrary device names."""
    if len(operands) != 2:
        raise UnknownInstructionSemantics('transfer_operand_count_unverified')
    for index, operand in enumerate(operands):
        token = str(operand).upper()
        if not index and re.fullmatch(r'K-?\d+|H[0-9A-F]+', token):
            value = int(token[1:], 16 if token[0] == 'H' else 10)
            if not -(1 << (bits - 1)) <= value < 1 << bits:
                raise UnknownInstructionSemantics('transfer_literal_out_of_range')
            continue
        parsed = parse_device_address(token, model)
        if not parsed or '.' in token:
            raise UnknownInstructionSemantics('transfer_device_unverified:' + token)
        prefix, _ = parsed
        _check_allocation(parsed, model, token, bits // 16)
        if (prefix not in {'D', 'W', 'R', 'ZR', 'Z', 'LZ', 'T', 'C', 'SD', 'SW'}
                or index and prefix in {'SD', 'SW'}
                or prefix == 'LZ' and bits != 32
                or prefix in {'T', 'C'} and bits != 16):
            raise UnknownInstructionSemantics('transfer_device_unverified:' + token)


def preset_operand(operand, model, fact, device):
    """Standard OUT T/C accepts decimal K or a supported word, not a T/C current value."""
    if re.fullmatch(r'K-?\d+', operand):
        preset_value(int(operand[1:]), fact, device)
        return
    parsed = parse_device_address(operand, model)
    devices = fact.get('preset_devices', {'D', 'W', 'SD', 'SW', 'R', 'FD', 'ZR', 'RD'})
    if not parsed or '.' in operand or parsed[0] not in devices:
        raise UnknownInstructionSemantics('preset_operand_unverified:' + operand)
    _check_allocation(parsed, model, operand)


def preset_value(value, fact, device):
    if 'max_preset' not in fact:
        return value
    if type(value) is not int or not 0 <= value <= fact['max_preset']:
        raise UnknownInstructionSemantics('preset_out_of_range:' + device)
    return value


def timer_ticks(elapsed, unit):
    # A high-speed unit can be 0.01 ms. Avoid dropping a tick at e.g. 0.3/0.1.
    if type(elapsed) is int and type(unit) is int:
        return elapsed // unit
    return int(Decimal(str(elapsed)) // Decimal(str(unit)))


def count_edge(cpu, device, preset, fact, current, prior, location):
    """Ordinary 16-bit C. A completed counter keeps both state and value until RST."""
    if preset == 0:
        preset = fact['zero_preset']
        if preset is None:
            raise UnknownInstructionSemantics('counter_zero_preset_unverified')
    contact = device + '.contact'
    if cpu.memory.get(contact) is True:
        return
    value = cpu.memory.get(device)
    if current is False or prior is True:
        return
    if current is None or prior is None or value is None:
        raise UnknownInstructionSemantics('counter_edge_history_unverified')
    if type(value) is not int or not 0 <= value < (1 << fact['bits']) - 1:
        raise UnknownInstructionSemantics('counter_value_out_of_range')
    # FX snaps an excessive written value to the preset on the next input.
    # An OFF coil alone never recomputes the done contact from a changed preset.
    value = min(value + 1, preset) if fact.get('clamp_on_count') else value + 1
    cpu.write(device, value, location)
    cpu.memory[contact] = value >= preset
