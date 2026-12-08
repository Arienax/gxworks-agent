# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Re-export CPU coverage for the GX Works3 native workflows."""

from plc.gx3_support import (
    CREATE_LD_ST_FBD_CPUS, DECLARATION_CPUS, IQF_LD_CPUS, IQR_LD_CPUS,
    IQR_PLAIN_PULSE_CPUS, LD_M8000_UNAVAILABLE, PROTECTED_DEFAULT_CPUS, SIMULATOR_CPUS,
)

__all__ = (
    "CREATE_LD_ST_FBD_CPUS", "DECLARATION_CPUS", "IQF_LD_CPUS", "IQR_LD_CPUS",
    "IQR_PLAIN_PULSE_CPUS", "LD_M8000_UNAVAILABLE", "PROTECTED_DEFAULT_CPUS", "SIMULATOR_CPUS",
)
