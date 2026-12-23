# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from contextlib import contextmanager
from time import perf_counter


def new_phase_timings():
    return dict.fromkeys((
        'stage_revision_ms', 'launch_ms', 'pre_switch_check_ms', 'close_inspect_ms',
        'close_project_ms', 'open_dialog_ms', 'open_wait_ms', 'post_open_inspect_ms',
        'codepage_verify_ms', 'rebuild_ms', 'save_snapshot_ms',
    ), 0.0)


@contextmanager
def measure_phase(timings, phase):
    if timings is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        timings[phase] += (perf_counter() - started) * 1000
