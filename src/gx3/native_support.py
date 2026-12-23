# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Re-export CPU coverage for the GX Works3 native workflows."""

from plc.gx3_support import (
    CREATE_LD_ST_FBD_CPUS, DECLARATION_CPUS, IQF_LD_CPUS, IQR_LD_CPUS,
    IQR_PLAIN_PULSE_CPUS, LD_M8000_UNAVAILABLE, PROTECTED_DEFAULT_CPUS, SIMULATOR_CPUS,
)

__all__ = (
    "CREATE_LD_ST_FBD_CPUS", "DECLARATION_CPUS", "IQF_LD_CPUS", "IQR_LD_CPUS",
    "IQR_PLAIN_PULSE_CPUS", "LD_M8000_UNAVAILABLE", "PROTECTED_DEFAULT_CPUS", "SIMULATOR_CPUS",
)
