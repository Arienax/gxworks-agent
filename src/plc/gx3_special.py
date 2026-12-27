# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Address-level SM/SD access. Separate a CPU's numbering from control rights."""
from functools import lru_cache
from itertools import groupby
from typing import NamedTuple


class _Row(NamedTuple):
    pages: tuple
    models: str
    permission: str


_IQF = {'FX5S': 'S', 'FX5UJ': 'J', 'FX5U': 'U', 'FX5UC': 'C'}
_MODES = {'R': 'read', 'W': 'write', 'R/W': 'read_write'}


@lru_cache(maxsize=1)
def _iqf_rows():
    from plc.iqf_permissions import IQF_PERMISSIONS
    result = {}
    for line in IQF_PERMISSIONS.splitlines():
        pages, prefix, models, mode, numbers = line.split()
        row = _Row(tuple(map(int, pages.split(','))), models, mode)
        for part in numbers.split(','):
            lo, _, hi = part.partition('-')
            for n in range(int(lo), int(hi or lo) + 1):
                if (prefix, n) in result:
                    raise ValueError(f'Duplicate FX5 special device {prefix}{n}')
                result[prefix, n] = row
    return result


def _intervals(numbers):
    for _, entries in groupby(enumerate(sorted(numbers)), key=lambda entry: entry[1] - entry[0]):
        block = [n for i, n in entries]
        yield [block[0], block[-1]]


def add_iqf_ranges(profile, model):
    for prefix in ('SM', 'SD'):
        numbers = {n for (k, n), row in _iqf_rows().items() if prefix == k and _IQF[model] in row.models}
        if model == 'FX5U':
            # Retain the previously verified numbering windows. They do not
            # grant write permission to additional or reserved addresses.
            for lo, hi in profile['device_regions'][prefix]:
                numbers.update(range(lo, hi + 1))
        ranges = list(_intervals(numbers))
        profile['device_limits'][prefix] = ranges[-1][1]
        for field in ('special_regions', 'device_regions'):
            profile[field][prefix] = ranges


def special_access(model, prefix, index, *, context=None):
    """Return only permissions. Absent rows never establish model support."""
    if model not in _IQF or prefix not in ('SM', 'SD'):
        return None
    row = _iqf_rows().get((prefix, index))
    if not row:
        return None
    source = dict(manual_id='jy997d55401ah', manual_number='JY997D55401',
                  revision='AH', pdf_pages=list(row.pages))
    info = dict(source=source, access='not_applicable')
    if _IQF[model] not in row.models:
        return info
    mode = row.permission
    context = context or {}
    if mode == 'L':
        # Each setting is independent. A project-wide boolean cannot stand
        # in for a specific channel and its specific latch parameter.
        field = f'{prefix}{index}_latch_enabled'
        enabled = context.get(field)
        if type(enabled) is not bool:
            return dict(info, access='conditional', requires=[field])
        mode = 'R/W' if enabled else 'R'
    if mode.startswith('STL_'):
        if context.get('stl_enabled') is False:
            return info
        if context.get('stl_enabled') is not True:
            return dict(info, access='conditional', requires=['stl_enabled'])
        mode = mode[4:]
    info['access'] = _MODES[mode]
    if prefix == 'SM' and (420 <= index <= 424 or 8330 <= index <= 8334):
        info['instruction_writers'] = ['DUTY']
    return info
