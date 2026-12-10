# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Read embedded RD77GF4 motion modules from a GX Works3 project."""

import re

from plc.iut import read_motion_iut

from .container import read_container
from .models import GX3FormatError

_RD77 = re.compile(r"[0-9a-f]{16}_RD77GF4_[0-9a-f]+\.iut", re.I)


def read_rd77_motion(raw):
    container = read_container(raw)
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
        raise GX3FormatError("No RD77GF4 motion member in the GX3 project")
    return modules
