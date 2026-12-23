# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Run the offline project transaction before acquiring a visible compiler."""
from __future__ import annotations

import threading
import time

from gxw.models import GXWFormatError
from gxw.offline_edit import edits_ladder_fb, edit_offline_project, prepare_offline_edit
from gxw.offline_project import read_offline_project
from gxw.project_writer import write_prepared_project
from gxworks2.engineering_errors import NativeEngineeringDriverError
from gxworks2.compile_timings import new_phase_timings
from gxworks2.project_profiles import native_project_profile
from gxworks2.warm_compile_session import WarmCompileSession


_default_lock = threading.Lock()
_default_session = None


def _shared_session():
    global _default_session
    with _default_lock:
        if _default_session is None:
            _default_session = WarmCompileSession()
        return _default_session


def batch_edit_and_compile(baseline, *, edits, declaration_edits=None, cpu, session=None,
                           save_policy='checked', save_compiled=False):
    """Prepare a single revision, then run one GUI rebuild on an owned window.

    Offline checker failures return a receipt without starting a GUI session.
    Unverified offline coverage is retained in the report for the native rebuild.
    A requested successful native Save returns snapshot bytes to the caller.
    """
    started = time.perf_counter()
    offline = {}
    if type(save_compiled) is not bool:
        raise ValueError('save_compiled must be a boolean')
    try:
        expected = native_project_profile(cpu)
        actual = native_project_profile(read_offline_project(baseline).context['cpu'])
        if expected is None or not expected.program_supported or actual != expected:
            raise GXWFormatError('GXW CPU 与本次可见编译目标不一致。')
        data = None
        if edits_ladder_fb(edits):
            registered = edit_offline_project(baseline, edits, declaration_edits=declaration_edits,
                                              save_policy=save_policy, target_model=cpu)
            data, offline = registered.data, registered.report
        else:
            prepared, offline = prepare_offline_edit(baseline, edits, declaration_edits=declaration_edits,
                                                     save_policy=save_policy, target_model=cpu)
        failures = [check for check in offline['source_checks']
                    if 'failed' in (check.get('status'), check.get('syntax'), check.get('semantic'))
                    or any(finding.get('severity') == 'error' for finding in check.get('findings', ()))]
        if failures:
            raise GXWFormatError('GXW 离线源码语法或语义检查失败。')
        if data is None:
            data = write_prepared_project(prepared).data
    except GXWFormatError as error:
        return dict(status='precheck_failed', offline=offline, error=str(error),
                    findings=getattr(error, 'findings', []),
                    offline_ms=(time.perf_counter() - started) * 1000,
                    switch_ms=0.0, compile_ms=0.0, reused_warm_window=False,
                    phase_timings_ms=new_phase_timings(),
                    compile=None, diagnostics=None, compiled_snapshot=None)

    offline_ms = (time.perf_counter() - started) * 1000
    compiler = _shared_session() if session is None else session
    try:
        receipt = compiler.compile_prechecked(data, cpu=expected.cpu, save_compiled=save_compiled,
            **({'edit_base': baseline} if 'ladder_fb_changes' in offline else {}))
    except NativeEngineeringDriverError as error:
        error.observation.update(offline=offline, offline_ms=offline_ms)
        raise
    return {**receipt, 'offline': offline, 'offline_ms': offline_ms}
