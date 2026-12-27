# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX3 ST type specifiers and the addressed words of one direct device."""

from functools import lru_cache
import re

# Program design: JY997D55701-M p.61, SH-081265ENG-R pp.67-68,
# SH-082171CHN-C p.60, SH-082644ENG-E pp.109-110, SH-082691ENG-F pp.110-111.
# Direct devices only. Module buffers and link-direct syntax need separate binding.
TYPED_DEVICE = re.compile(r'((?:D|R|ZR|RD)[0-9]+|W[0-9A-F]+):(UD|ED|D|E|U)', re.I | re.ASCII)
TYPES = {'U': ('WORD', 1), 'D': ('DINT', 2), 'UD': ('DWORD', 2), 'E': ('REAL', 2), 'ED': ('LREAL', 4)}


@lru_cache(maxsize=1)
def _members():
    from plc.runtime_semantics import gx3_scan_groups
    return {m: group.get('instruction_group', group['id']) for group in gx3_scan_groups() for m in group['models']}


def typed_words(model, base, suffix):
    """Return the physical words. None is uncovered, () means an excluded form or invalid range."""
    from plc.validation import device_number_format, parse_device_address
    if model not in _members() or suffix not in TYPES:
        return None
    if _members()[model] == 'iqf' and (suffix == 'ED' or base.startswith(('ZR', 'RD'))):
        return ()
    address = parse_device_address(base, model)
    if not address:
        return None
    prefix, first = address
    if prefix not in {'D', 'W', 'R', 'ZR', 'RD'}:
        return None
    fmt = device_number_format(prefix, model)
    words = tuple(prefix + format(first + k, fmt) for k in range(TYPES[suffix][1]))
    if any(not parse_device_address(w, model) for w in words[1:]):
        return ()
    return words


# Bit shifts, rotations and Boolean functions: JY997D55801-AC 1324–1334,
# SH-081266ENG-AF 1483–1494, SH-082172CHN-C 1377–1388,
# SH-082644ENG-E 1331–1342, SH-082691ENG-F 1394–1405.
# ROL/ROR as functions return a value. Their LD names also denote instructions.
SHIFTS = frozenset({'SHL', 'SHR', 'ROL', 'ROR'})
BOOLEAN_EN = frozenset({'AND_E', 'OR_E', 'XOR_E', 'NOT_E'})


def bit_function_pins(name):
    """The saved declaration holds all 28 inputs even for a binary call."""
    if name.removesuffix('_E') in SHIFTS:
        return ('IN', 'N')
    if name in BOOLEAN_EN:
        return ('IN',) if name == 'NOT_E' else tuple(f'IN{k}' for k in range(1, 29))
    return ()


def bit_function_accesses(cpu, name, arity, parameters=None):
    pins = bit_function_pins(name)
    if not pins:
        return None
    enabled = name.endswith('_E')
    if parameters is None:
        if cpu not in _members():
            return None
    else:
        signature = {'EN': 'VAR_INPUT', 'ENO': 'VAR_OUTPUT'} if enabled else {}
        signature.update(dict.fromkeys(pins, 'VAR_INPUT'))
        if tuple(parameters.items()) != tuple(signature.items()):
            return None
    prefix = ('read', 'write') if enabled else ()
    n = len(pins) if arity is None else arity - len(prefix)
    minimum = 2 if len(pins) == 28 else len(pins)
    if minimum <= n <= len(pins):
        return prefix + ('read',) * n
    return ()


# OUT_T, OUTH, OUT_C in the five programming manuals. Only the FX5
# table also lists OUTHS. In the native interface the Coil is passed
# as a VAR_INPUT, but the instruction operates on that coil.
# JY997D55801-AC 138–144, SH-081266ENG-AF 174–183, SH-082172CHN-C
# 161–170, SH-082644ENG-E 221–230, SH-082691ENG-F 227–236.
TC_FUNCTIONS = frozenset(('OUT_T', 'OUTH', 'OUTHS', 'OUT_C'))
_COIL_VIEW = re.compile(r'(L?ST|L?T|L?C)(C?)([0-9]+)', re.ASCII)


def tc_base(token):
    match = _COIL_VIEW.fullmatch(token)
    return match[1] + match[3] if match else None


def tc_support(cpu, name):
    if name not in TC_FUNCTIONS or cpu not in _members():
        return None
    return name != 'OUTHS' or _members()[cpu] == 'iqf'


# The EN pin is absent from the re-saved builtin declarations. See the
# sequence diagrams in the per-model control groups, GX Works3 1.130 and
# SH-082644ENG-E / SH-082691ENG-F p.98 for the implicit TRUE form.
START_EDGES = frozenset(('LDP', 'LDF', 'LDPI', 'LDFI'))
_EDGES = START_EDGES | {'ANDP', 'ANDF', 'ANDPI', 'ANDFI', 'ORP', 'ORF', 'ORPI', 'ORFI'}
_BIT_OUTPUT = frozenset(('OUT', 'SET', 'RST', 'PLS', 'PLF'))
_STACK = frozenset(('MPS', 'MRD', 'MPP'))


def sequence_accesses(cpu, name, parameters=None):
    if cpu not in _members():
        return None
    if name in _EDGES and parameters in (None, {'S': 'VAR_INPUT'}):
        return ('read', 'read')
    if name in _BIT_OUTPUT and parameters in (None, {'D': 'VAR_OUTPUT'}):
        return ('read', 'write')
    stack = name in _STACK and _members()[cpu] in {'iqf', 'iqr', 'lh'}
    if (stack or name in {'INV', 'MEP', 'MEF'}) and parameters in (None, {}):
        return ('read',)
    return None


def instruction_accesses(cpu, name, parameters=None):
    """Full positional instruction roles, with EN, without the ENO result."""
    from plc.gx3_conversion import qualified as conversion
    if roles := sequence_accesses(cpu, name, parameters):
        return roles
    from plc.native_counters import st_roles
    if roles := st_roles(cpu, name, parameters):
        return roles
    from plc.native_queue import st_roles as queue_roles
    if roles := queue_roles(cpu, name, parameters):
        return roles
    from plc.native_block_compare import st_roles as block_roles
    if roles := block_roles(cpu, name, parameters):
        return roles
    from plc.native_inplace import st_roles as update_roles
    if roles := update_roles(cpu, name, parameters):
        return roles
    if (conversion(name, cpu) or name == 'MOV' and cpu in _members()) and parameters in (
            None, {'S': 'VAR_INPUT', 'D': 'VAR_OUTPUT'}):
        return ('read', 'read', 'write')
    if (tc_support(cpu, name) and parameters in (None, {'COIL': 'VAR_INPUT', 'VALUE': 'VAR_INPUT'})):
        return ('read', 'write', 'read')
    if name == 'PID':
        from plc.native_pid import st_support
        if st_support(cpu) and parameters in (
                None, {'S1': 'VAR_INPUT', 'S2': 'VAR_INPUT', 'S3': 'VAR_INPUT', 'D': 'VAR_OUTPUT'}):
            return ('read', 'read', 'read', 'read', 'read_write')
    return None


def positional_accesses(cpu, name, parameters, arity=None):
    """Use only built-in positions or matching, re-saved builtin declarations."""
    if roles := instruction_accesses(cpu, name, parameters):
        # GX Works3 1.105K, new ST editor functions, entry 35. EN omission
        # applies only to instructions, never to standard functions with EN.
        return roles[1:] if arity == len(roles) - 1 else roles
    return bit_function_accesses(cpu, name, arity, parameters)
