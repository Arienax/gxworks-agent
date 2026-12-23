# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read and update recognized RD77GF4 motion records in GX Works3 projects."""

import re

from plc.iut import (create_coordinate_cams, motion_identity, read_motion_iut, replace_coordinate_cam,
                     replace_rd77_axis as _replace_rd77_axis)
from plc.motion_settings import configure_iut

from .container import read_container
from .models import GX3FormatError
from .writer import _rewrite_zip

_RD77 = re.compile(r"[0-9a-f]{16}_(RD77GF4_[0-9a-f]+)\.iut", re.I)


def read_rd77_motion(raw):
    return _read_modules(read_container(raw))


def _read_modules(container):
    modules = {}
    for name, data in container.members.items():
        if _RD77.fullmatch(name):
            try:
                motion = read_motion_iut(data)
                if motion.model != "RD77GF4":
                    raise ValueError("Motion module identity differs from the archive member")
            except ValueError as error:
                raise GX3FormatError(f"{name}: {error}") from error
            modules[name] = motion
    if not modules:
        raise GX3FormatError("No recognized RD77GF4 motion member in the GX3 project. "
                             "Open RD77GF4 extended parameters in GX Works3, close Simple Motion and save the project")
    return modules


def _rewrite_motion(raw, module_member, edit):
    container = read_container(raw)
    if container.kind != "zip":
        raise GX3FormatError("GX3 motion writes require a ZIP project")
    modules = _read_modules(container)
    if module_member is None and len(modules) == 1:
        module_member = next(iter(modules))
    if module_member not in modules:
        raise GX3FormatError(f"Select an RD77GF4 module member from {list(modules)}")
    original = container.members[module_member]
    if motion_identity(original).casefold() != _RD77.fullmatch(module_member)[1].casefold():
        raise GX3FormatError(f"{module_member}: Motion instance differs from the archive member")
    try:
        updated = edit(original, modules[module_member])
    except ValueError as error:
        raise GX3FormatError(f"{module_member}: {error}") from error
    if original == updated:
        return raw
    expected = {**container.members, module_member: updated}
    result = _rewrite_zip(raw, expected)
    if read_container(result).members != expected:
        raise GX3FormatError("GX3 motion rewrite changed an unrelated archive member")
    return result


def rd77_iut(raw, module_member):
    container = read_container(raw)
    if module_member not in _read_modules(container):
        raise GX3FormatError("Select an existing RD77GF4 module")
    return container.members[module_member]


def create_rd77_cams(raw, cams, *, axes=(), module_member=None, append=False, settings=None, system=None):
    """Replace just the selected RD77GF4 member in a new GX3 archive."""
    def edit(data, _):
        if cams or settings is None or axes:
            data = create_coordinate_cams(data, cams, axes=axes, append=append)
        return configure_iut(data, settings, system=system) if settings is not None else data

    return _rewrite_motion(raw, module_member, edit)


def rewrite_rd77_cam(raw, table, *, number=None, module_member=None):
    """Replace an existing coordinate cam and preserve the remaining project data."""
    def edit(data, motion):
        cam = motion.select_cam(number)
        return replace_coordinate_cam(data, cam.number, table)

    return _rewrite_motion(raw, module_member, edit)


def rewrite_rd77_axis(raw, number, *, module_member=None, pulses_per_revolution=None,
                      travel_per_revolution=None, speed_limit=None):
    """Update Pr.2, Pr.3 and Pr.8 in a recognized RD77GF4 axis record."""
    def edit(data, _):
        return _replace_rd77_axis(data, number, pulses_per_revolution=pulses_per_revolution,
                                  travel_per_revolution=travel_per_revolution, speed_limit=speed_limit)

    return _rewrite_motion(raw, module_member, edit)
