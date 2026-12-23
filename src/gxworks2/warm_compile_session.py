# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Serialize GUI compilation on one thread that owns an isolated GX Works2 process."""
from __future__ import annotations

import atexit
from concurrent.futures import Future
import math
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import tempfile
import threading
import time

from .engineering_driver import NativeEngineeringDriver
from .compile_timings import measure_phase, new_phase_timings
from .engineering_errors import NativeEngineeringDriverError
from .engineering_observations import _compile_summary_counts
from .finder import GXWorks2Finder
from .warm_window import WarmWindowAutomation, read_window_snapshot


_desktop_lock = threading.Lock()


def _elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


def _start_driver(finder, path, cpu, timeout):
    if os.name != 'nt':
        raise NativeEngineeringDriverError('GX Works2 批量编译需要 Windows 交互桌面。')
    import win32gui

    executable = finder.start()
    if executable is None:
        raise NativeEngineeringDriverError('未找到本机 GX Works2。')
    process = finder.started_process
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        frame = finder.find_running(process_id=process.pid)
        if frame is not None and process.poll() is None:
            if (frame.process_id != process.pid or
                    Path(frame.executable).resolve() != Path(executable).resolve()
                    or frame.project_open or not frame.project_state_known):
                raise NativeEngineeringDriverError('新建 GX Works2 进程没有明确的自有空白窗口。')
            driver = NativeEngineeringDriver._bind_started_frame(frame, path, cpu, timeout=timeout,
                finder=finder, automation=WarmWindowAutomation(timeout=timeout))
            if not driver._empty_warm_frame(driver._frame_identity()):
                driver.close()
                raise NativeEngineeringDriverError('新建 GX Works2 窗口的空白工程与已确认语种不一致。')
            driver._warm_compile = True
            win32gui.ShowWindow(frame.window_handle, 3)
            return driver
        time.sleep(.05)
    raise NativeEngineeringDriverError('新建 GX Works2 进程未提供可绑定窗口。')


class WarmCompileSession:
    """A lazy, context-managed GUI compile session for prechecked project bytes.

    Operations, including idle cleanup, run on the driver's owning thread.
    An uncertain live window stays isolated until its original process exits.
    """

    def __init__(self, *, idle_timeout=300, timeout=30):
        self.idle_timeout = float(idle_timeout)
        self.timeout = float(timeout)
        if any(not math.isfinite(value) or value <= 0 for value in (self.timeout, self.idle_timeout)):
            raise ValueError('Timeouts must be finite and positive')
        self._requests = Queue()
        self._lock = threading.Lock()
        self._thread = None
        self._closed = False
        self._directory = self._finder = self._driver = None
        self._revision = 0
        self._quarantined = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc is None:
            self.close()
        else:
            try:
                self.close()
            except NativeEngineeringDriverError as cleanup_error:
                exc.add_note(str(cleanup_error))

    def compile_prechecked(self, data, *, cpu, save_compiled=False, edit_base=None):
        with self._lock:
            if self._closed:
                raise NativeEngineeringDriverError('GX Works2 批量编译会话已关闭。')
            if self._thread is None:
                self._thread = threading.Thread(target=self._serve, name='gxw2-warm-compile', daemon=True)
                self._thread.start()
                atexit.register(self._close_at_exit)
            result = Future()
            self._requests.put((result, (data, cpu, save_compiled, edit_base)))
            return result.result()

    def close(self):
        with self._lock:
            if self._thread is not None:
                result = Future()
                self._requests.put((result, None))
                result.result()
                self._thread.join()
                self._thread = None
                atexit.unregister(self._close_at_exit)
            self._closed = True

    def _close_at_exit(self):
        try:
            self.close()
        except NativeEngineeringDriverError:
            pass  # Preserve the isolated files and an uncertain native operation.

    def _serve(self):
        try:
            self._serve_requests()
        finally:
            if getattr(self, '_com', None) is not None:
                self._com.CoUninitialize()

    def _serve_requests(self):
        while True:
            try:
                timeout = self.idle_timeout if self._directory is not None else None
                result, request = self._requests.get(timeout=timeout)
            except Empty:
                with _desktop_lock:
                    try:
                        self._close_window()
                    except NativeEngineeringDriverError:
                        # Keep tracking the child. A future idle check can reap it.
                        pass
                continue
            with _desktop_lock:
                try:
                    receipt = self._close_window() if request is None else self._compile(*request)
                except Exception as error:
                    result.set_exception(error)
                else:
                    result.set_result(receipt)
                    if request is None:
                        return

    def _process(self):
        return None if self._finder is None else self._finder.started_process

    def _running(self):
        process = self._process()
        return process is not None and process.poll() is None

    def _release(self, *, keep_revisions=False):
        if self._driver is not None:
            self._driver.close()
            self._driver = None
        self._finder = None
        self._quarantined = False
        if self._directory is not None and not keep_revisions:
            shutil.rmtree(self._directory)
            self._directory = None

    def _failure(self, error, stage, reused, **details):
        observation = {**getattr(error, 'observation', {}), **details,
                       'stage': stage, 'reused_warm_window': reused}
        try:
            pid = self._process().pid if self._running() else None
            observation['ui_snapshot'] = read_window_snapshot(pid)
        except Exception as snapshot_error:
            observation['ui_snapshot_error'] = str(snapshot_error)
        return NativeEngineeringDriverError(str(error), observation=observation)

    def _close_window(self):
        try:
            if self._running():
                if self._quarantined or self._driver is None:
                    raise NativeEngineeringDriverError('自有 GX Works2 的状态待确认，工作副本仍保留。')
                self._driver.close_owned_window()
                self._process().wait(timeout=self.timeout)
            self._release()
        except Exception as error:
            self._quarantined = self._running()
            raise self._failure(error, 'close', self._driver is not None,
                                work_directory=str(self._directory)) from error

    def _existing_driver(self):
        if not self._running():
            self._release(keep_revisions=True)
            return None
        if self._quarantined or self._driver is None:
            raise NativeEngineeringDriverError('上一个自有 GX Works2 进程尚未退出，不能重新发送工程命令。')
        try:
            self._driver._frame_identity()
        except Exception:
            if self._running():
                raise
            self._release(keep_revisions=True)
        return self._driver

    def _stage_revision(self, data):
        if self._directory is None:
            self._directory = Path(tempfile.mkdtemp(prefix='gxw2-compile-')).resolve()
        revision = self._directory / f'rev-{self._revision:04d}.gxw'
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=self._directory, suffix='.tmp', delete=False) as stream:
                pending = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == 'nt':
                pending.rename(revision)  # Windows rename fails if the destination exists.
            else:
                os.link(pending, revision)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
        return revision

    def _launch(self, revision, cpu):
        if os.name == 'nt' and getattr(self, '_com', None) is None:
            import pythoncom

            pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
            self._com = pythoncom
        self._finder = GXWorks2Finder()
        driver = _start_driver(self._finder, revision, cpu, self.timeout)
        if not driver.owned or driver.session.process_id != self._process().pid:
            raise NativeEngineeringDriverError('编译窗口与本次启动的 GX Works2 进程不一致。')
        return driver

    def _compile(self, data, cpu, save_compiled, edit_base=None):
        started = time.perf_counter()
        timings = dict(switch_ms=0.0, compile_ms=0.0)
        phases = new_phase_timings()
        stage = 'bind_window'
        reused = self._driver is not None
        revision = None
        compile_receipt = None
        try:
            stage = 'stage_revision'
            self._revision += 1
            with measure_phase(phases, 'stage_revision_ms'):
                revision = self._stage_revision(data)
            stage = 'bind_window'
            with measure_phase(phases, 'pre_switch_check_ms'):
                reused = self._existing_driver() is not None
            if not reused:
                with measure_phase(phases, 'launch_ms'):
                    self._driver = self._launch(revision, cpu)
            stage = 'switch_project'
            self._driver.switch_project(revision, cpu, phase_timings=phases)
            timings['switch_ms'] = _elapsed_ms(started)
            compiling = time.perf_counter()
            stage = 'compile'
            try:
                compile_receipt = self._driver.compile_current({'revision': self._revision}, phase_timings=phases)
            finally:
                timings['compile_ms'] = _elapsed_ms(compiling)
            counts = _compile_summary_counts(compile_receipt.get('output'),
                public_checks_requested=compile_receipt.get('public_checks_requested'),
                native_ui_language=self._driver.native_ui_language)
            if not compile_receipt.get('completed') or counts is None:
                raise NativeEngineeringDriverError('GX Works2 编译未返回可确认的本次摘要。')
            stage = 'save'
            snapshot = None
            from gxw.fb_conversion import has_fb_definitions, verify_fb_conversions
            # Only the private revision is saved. The public snapshot remains opt-in.
            if counts['Error'] == 0 and (save_compiled or has_fb_definitions(data)):
                with measure_phase(phases, 'save_snapshot_ms'):
                    snapshot = self._driver.snapshot()
            conversion = {}
            if snapshot is not None:
                from gxw.models import GXWFormatError
                try:
                    conversion = verify_fb_conversions(data, snapshot, edit_base=edit_base)
                except GXWFormatError as error:
                    return {**timings, 'phase_timings_ms': phases, 'reused_warm_window': reused,
                            'revision_path': str(revision), 'status': 'compile_failed', 'error': str(error),
                            'compile': compile_receipt, 'summary_counts': counts,
                            'diagnostics': compile_receipt['diagnostics'], 'compiled_snapshot': None}
            return {**timings, 'phase_timings_ms': phases, 'reused_warm_window': reused, 'revision_path': str(revision),
                    'status': 'compile_failed' if counts['Error'] else 'compiled',
                    **conversion,
                    'compile': compile_receipt, 'summary_counts': counts,
                    'diagnostics': compile_receipt['diagnostics'], 'compiled_snapshot': snapshot if save_compiled else None}
        except Exception as error:
            if stage in ('bind_window', 'stage_revision', 'switch_project'):
                timings['switch_ms'] = _elapsed_ms(started)
            if stage != 'stage_revision':
                self._quarantined = self._running()
            raise self._failure(error, stage, reused, **timings, phase_timings_ms=phases,
                revision_path=str(revision) if revision is not None else None,
                native_operation_may_have_run=stage in ('switch_project', 'compile', 'save'),
                compile=compile_receipt) from error
