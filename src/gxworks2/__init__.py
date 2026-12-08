# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Stable public API for working with GX Works2 programs."""

from .api import (
    apply_live_ladder_diff,
    configure,
    edit_st_selection,
    import_current_program,
    inspect_current_sync,
    read_current_snapshot,
    read_live_ladder,
    record_sync_snapshot,
)
from .diagnostics import describe_exception
from .live_ladder import LiveLadderDiffError
from .models import (
    GXSyncErrorCode,
    ImportErrorCode,
    ImportResult,
    SyncResult,
    SyncStatus,
)
from .simulation import GXSimulator2PreparationService, SimulatorPreparationResult

__all__ = [
    "ImportErrorCode",
    "GXSyncErrorCode",
    "ImportResult",
    "SyncResult",
    "SyncStatus",
    "GXSimulator2PreparationService",
    "SimulatorPreparationResult",
    "LiveLadderDiffError",
    "apply_live_ladder_diff",
    "configure",
    "edit_st_selection",
    "import_current_program",
    "inspect_current_sync",
    "read_current_snapshot",
    "read_live_ladder",
    "record_sync_snapshot",
    "describe_exception",
]
