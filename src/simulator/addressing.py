# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Resolve device operands against the memory at this instruction, never at IR build time."""
from __future__ import annotations

from functools import lru_cache
import re

from plc.device_identity import (INDEXED_BASE_PATTERN, canonical_reference_device,
                                 digit_specified_devices, word_region_addresses)
from plc.instruction_definition import UnknownInstructionSemantics
from plc.target_identity import SERIES_FX, SERIES_IQR, SERIES_L, SERIES_LH, SERIES_MX, SERIES_Q, target_family
from plc.validation import device_address_radix, parse_device_address, parse_indexed_device_address


_INDEXED = re.compile(rf'(K[1-8])?({INDEXED_BASE_PATTERN}|(?:L?Z)\d+)(LZ|ZZ|Z|V)(\d*)', re.I)


def is_indexed(value):
    return (isinstance(value, str) and ('Z' in value or 'V' in value or 'z' in value or 'v' in value)
            and _INDEXED.fullmatch(value.strip()) is not None)


def memory_name(value, model):
    """Canonical physical memory names, including unnumbered classic FX aliases."""
    if isinstance(value, str) and value:
        if len(value) == 1 and value.upper() in ('Z', 'V') and target_family(model) == SERIES_FX:
            if parse_device_address(value, model) is None:
                return value.upper() + '0'
        if value[0] in 'Ll' and re.fullmatch(r'LZ\d+', value, re.I):
            return 'LZ' + (value[2:].lstrip('0') or '0')
    return canonical_reference_device(value)


def _signed_register(memory, name, width=16):
    value = memory.get(name)
    if value is None:
        raise UnknownInstructionSemantics('unknown_memory:' + name)
    sign = 1 << (width - 1)
    if type(value) is not int or not -sign <= value < 2 * sign:
        raise UnknownInstructionSemantics('invalid_index_register_value:' + name)
    return value - 2 * sign if value >= sign else value


@lru_cache(maxsize=1024)
def _index_parts(operand, model, double):
    """Cache the spelling and register layout only. Index values can change mid-scan."""
    group, base, prefix, number = _INDEXED.fullmatch(operand).groups()
    family = target_family(model)
    # JY997D16601-R §§4.11, 5.7. On FX, V/Z are aliases of V0/Z0.
    index = memory_name(prefix + number, model)
    high = None
    if prefix in ('Z', 'V'):
        parts = parse_indexed_device_address(base + index, model)
        if not parts:
            raise UnknownInstructionSemantics('invalid_indexed_device:' + operand)
        device = parts['base']
        if family == SERIES_FX and double:
            if prefix != 'Z':
                raise UnknownInstructionSemantics('double_index_requires_z:' + operand)
            high = 'V' + index[1:]
    else:
        # SH-080809ENG-X §3.3 and SH-081897ENG-B §1. Q/L ZZ is for D, W,
        # ZR on eligible CPUs. Q models needing a serial check are not inferred.
        # FX5 LZ does not index ordinary data registers (JY997D55401-AG §4.5).
        device = parse_device_address(base, model)
        if not device or not number:
            raise UnknownInstructionSemantics('invalid_indexed_device:' + operand)
        q_ethernet = family == SERIES_Q and re.fullmatch(r'Q\d+UD(EH?|P?V)', model, re.I)
        ql = (family == SERIES_L or q_ethernet) and device[0] in {'D', 'W', 'ZR'}
        # SH-081264ENG-AR 403–404, SH-082170CHN-H 507–508 and MX user
        # manuals SH-082641ENG-E 448–449, SH-082634ENG-F 509–510.
        long_index = family in {SERIES_IQR, SERIES_LH, SERIES_MX} and device[0] in {
            'M', 'B', 'SB', 'T', 'ST', 'C', 'D', 'W', 'SW', 'R', 'ZR'}
        if not (long_index or (prefix == 'ZZ' and ql)):
            raise UnknownInstructionSemantics('index_form_unverified:' + operand)
        if prefix == 'ZZ':
            index, high = 'Z' + number, 'Z' + str(int(number) + 1)
        if parse_device_address(index, model) is None:
            raise UnknownInstructionSemantics('invalid_indexed_device:' + operand)
    if high is not None and parse_device_address(high, model) is None:
        raise UnknownInstructionSemantics('invalid_index_pair:' + operand)
    radix = device_address_radix(device[0], model)
    return (group or '', device, {8: 'o', 10: 'd', 16: 'X'}[radix],
            memory_name(index, model), memory_name(high, model))


def effective_device(value, memory, model, *, double=False):
    """Return a concrete, CPU-numbered address or explicitly decline unknown addressing."""
    if not is_indexed(value):
        return memory_name(value, model)
    token = value.strip().upper()
    group, (prefix, start), fmt, index, high = _index_parts(token, model, double)
    offset = _signed_register(memory, index, 32 if index.startswith('LZ') else 16)
    if high:
        offset = (_signed_register(memory, high) << 16) | (offset & 0xffff)
    number = start + offset
    address = prefix + format(number, fmt)
    if number < 0 or parse_device_address(address, model) != (prefix, number):
        raise UnknownInstructionSemantics('indexed_device_out_of_range:' + token)
    if prefix in {'C', 'M'} and target_family(model) == SERIES_FX:
        # A 16-bit counter may not turn into a 32-bit counter through indexing.
        if prefix == 'C' and (start < 200) != (number < 200):
            raise UnknownInstructionSemantics('indexed_counter_width_change:' + token)
        if prefix == 'M' and max(start, number) >= 8000:
            raise UnknownInstructionSemantics('indexed_special_relay_unverified:' + token)
    if group:
        try:
            devices = digit_specified_devices(group + address, model)
        except ValueError as error:
            raise UnknownInstructionSemantics('invalid_indexed_group:' + token) from error
        if not devices:
            raise UnknownInstructionSemantics('indexed_group_unverified:' + token)
    return group + address


def word_targets(address, bits, model):
    """A double word held in FX Zn occupies Zn (low) and Vn (high), not Zn+1."""
    if bits == 32 and re.fullmatch(r'LZ\d+', address) and parse_device_address(address, model):
        return (address,)
    if bits == 32 and re.fullmatch(r'Z\d+', address) and target_family(model) == SERIES_FX:
        high = 'V' + address[1:]
        if parse_device_address(address, model) is None or parse_device_address(high, model) is None:
            raise UnknownInstructionSemantics('invalid_index_pair:' + address)
        return address, high
    return word_region_addresses(address, bits // 16, model)
