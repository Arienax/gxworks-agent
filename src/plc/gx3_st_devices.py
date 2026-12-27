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


# SHL/SHR: JY997D55801-AC pp.1324-1327, SH-081266ENG-AF pp.1483-1486,
# SH-082172CHN-C pp.1377-1380, SH-082644ENG-E pp.1331-1334,
# SH-082691ENG-F pp.1394-1397. These are functions, not ladder shift coils.
def shift_accesses(cpu, name):
    if name not in {'SHL', 'SHR', 'SHL_E', 'SHR_E'} or cpu not in _members():
        return None
    return ('read', 'write', 'read', 'read') if name.endswith('_E') else ('read', 'read')
