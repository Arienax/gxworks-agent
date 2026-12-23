# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-mode stdio gateway. Each generation owns its local engineering session."""
from __future__ import annotations

import logging
import multiprocessing
import os
import sys
import threading
from importlib import machinery
from multiprocessing.managers import BaseManager
from pathlib import Path

import anyio

log = logging.getLogger(__name__)
SOURCE = Path(__file__).resolve().parents[2]


def source_snapshot(root):
    files = {}
    pending = [root]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name != "__pycache__":
                            pending.append(entry.path)
                    elif entry.name.endswith((".py", ".json", ".mjs")):
                        stat = entry.stat()
                        files[entry.path] = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            continue  # Editors may replace files during the walk.
    return files


class _Worker:
    def __init__(self, options, budget, tool_mode, state):
        from application.engineering_session import EngineeringSession
        from .local_adapter import LocalMCPToolAdapter
        from .server import _exposed_tools

        if state:
            options.update(workspace=state["workspace"], state_dir=state["state_dir"],
                           project_id=state["project"], version_id=state["version"])
        self.session = EngineeringSession(**options)
        self.session.cam_cancelled = self.cam_cancelled
        self.adapter = LocalMCPToolAdapter(self.session, read_budget_tokens=budget)
        # Ranking, routing and the cached catalog must belong to the same
        # generation as the operation they dispatch.
        self.tools = _exposed_tools(self.adapter, "local", tool_mode)
        if state:
            self.adapter.read_units.units = state["units"]
            self.adapter._call_ids = state["calls"]
            self.session._manual_reads = state["manuals"]
            self.session._consent_initialized = state["consent"]

    def catalogs(self):
        # Validate both read projections and detect changes to the operations
        # behind compact mode even if its three public tools are unchanged.
        operations = (self.adapter.list_tools(), self.adapter.list_tools(read_budget_tokens=128000))
        public = self.tools.list_tools() if self.tools is not self.adapter else None
        return operations, public

    def call_tool(self, *args, **kwargs):
        return self.tools.call_tool(*args, **kwargs)

    def checkpoint(self):
        from application.simulator_view import simulation_recording
        if simulation_recording():
            return None
        return dict(workspace=self.session.workspace, state_dir=self.session.service.state_dir,
                    project=self.session.project_id, version=self.session.version_id,
                    units=self.adapter.read_units.units, calls=self.adapter._call_ids,
                    manuals=self.session._manual_reads, consent=self.session._consent_initialized)

    def close(self):
        self.session.close()


class _Process(BaseManager):
    pass


_Process.register("worker", _Worker)


class _SourceLoader(machinery.SourceFileLoader):
    def get_code(self, fullname):
        # Timestamp-based pycs can mask same-size edits within one second.
        return self.source_to_code(self.get_data(self.path), self.path)


def _checkout_importer(path):
    if not Path(path).is_relative_to(SOURCE):
        raise ImportError
    return machinery.FileFinder(path, (machinery.ExtensionFileLoader, machinery.EXTENSION_SUFFIXES),
                                (_SourceLoader, machinery.SOURCE_SUFFIXES),
                                (machinery.SourcelessFileLoader, machinery.BYTECODE_SUFFIXES))


def _setup_worker(cam_cancelled):
    _Worker.cam_cancelled = cam_cancelled
    # Only the gateway owns the MCP wire, including during worker imports.
    if sys.stderr is not None:
        os.dup2(sys.stderr.fileno(), 1)
        sys.stdout = sys.stderr
    sys.path_hooks.insert(0, _checkout_importer)
    for path in list(sys.path_importer_cache):
        if Path(path).is_relative_to(SOURCE):
            del sys.path_importer_cache[path]
    # A host may kill a stdio gateway without delivering EOF.
    parent = multiprocessing.parent_process()

    def watch_parent():
        parent.join()
        os._exit(1)

    threading.Thread(target=watch_parent, daemon=True).start()


class RuntimeManager:
    def __init__(self, options, budget, tool_mode):
        self.options = options
        self.read_budget_tokens = budget
        self.tool_mode = tool_mode
        self.lock = threading.Lock()
        self.active = 0
        self.cam_cancelled = multiprocessing.get_context("spawn").Event()
        self.process, self.worker, self.catalogs = self.start(None)

    def start(self, state):
        process = _Process(ctx=multiprocessing.get_context("spawn"))
        process.start(initializer=_setup_worker, initargs=(self.cam_cancelled,))
        try:
            worker = process.worker(self.options, self.read_budget_tokens, self.tool_mode, state)
            return process, worker, worker.catalogs()
        except BaseException:
            process.shutdown()
            raise

    def list_tools(self, *, read_budget_tokens=None):
        operations, public = self.catalogs
        return public if public is not None else operations[int(read_budget_tokens is not None)]

    def call_tool(self, *args, **kwargs):
        with self.lock:
            self.active += 1
            worker = self.worker
        try:
            return worker.call_tool(*args, **kwargs)
        finally:
            with self.lock:
                self.active -= 1

    def replace_when_idle(self):
        with self.lock:
            if self.active:
                return None
            state = self.worker.checkpoint()
            if state is None:
                return None
            # Construction and catalog validation need no workspace writer lock.
            # Keep the old generation available if the edited source fails to load.
            process, worker, catalogs = self.start(state)
            try:
                self.close()
            except Exception:
                # close() always shuts down the old process. Use the validated
                # candidate even when cleanup of an old native resource failed.
                log.exception("Previous runtime reported an error during shutdown")
            changed = catalogs != self.catalogs
            self.process, self.worker, self.catalogs = process, worker, catalogs
            return changed

    def close(self):
        try:
            self.worker.close()  # Drain native jobs before releasing the writer.
        finally:
            self.process.shutdown()


async def _watch(manager, initial, notify):
    applied = observed = initial
    while True:
        await anyio.sleep(1)
        try:
            current = await anyio.to_thread.run_sync(source_snapshot, SOURCE)
        except OSError:
            log.warning("Source scan failed, keeping the current runtime", exc_info=True)
            continue
        if current != observed:  # Wait for consecutive stable snapshots after a save.
            observed = current
            continue
        if current == applied:
            continue
        try:
            changed = await anyio.to_thread.run_sync(manager.replace_when_idle)
        except Exception:
            log.exception("Cannot activate edited source; retrying on the next edit")
            applied = current
            continue
        if changed is not None:
            applied = current
            log.info("Reloaded local MCP runtime (tools changed: %s)", changed)
            if changed:
                await notify()


async def serve_dev_stdio(options, read_budget_tokens=None, tool_mode="direct"):
    from mcp.server import NotificationOptions
    from mcp.server.stdio import stdio_server
    from mcp.server.subscriptions import InMemorySubscriptionBus, ListenHandler, ToolsListChanged
    from mcp_types.version import MODERN_PROTOCOL_VERSIONS
    from .server import LOCAL_SERVER_INSTRUCTIONS, _tool_server

    bus = InMemorySubscriptionBus()
    legacy_session = None

    def observe(ctx):
        nonlocal legacy_session
        if ctx.protocol_version not in MODERN_PROTOCOL_VERSIONS:
            legacy_session = ctx.session

    async def notify():
        await bus.publish(ToolsListChanged())
        if legacy_session is not None:
            await legacy_session.send_tool_list_changed()

    async with stdio_server() as (incoming, outgoing):
        initial = await anyio.to_thread.run_sync(source_snapshot, SOURCE)
        manager = await anyio.to_thread.run_sync(RuntimeManager, options, read_budget_tokens, tool_mode)
        try:
            server = _tool_server(manager, LOCAL_SERVER_INSTRUCTIONS, tool_mode=tool_mode,
                                  observe_context=observe, on_listen=ListenHandler(bus),
                                  cam_cancelled=manager.cam_cancelled)
            init = server.create_initialization_options(NotificationOptions(tools_changed=True))
            async with anyio.create_task_group() as group:
                group.start_soon(_watch, manager, initial, notify)
                try:
                    await server.run(incoming, outgoing, init)
                finally:
                    group.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(manager.close)
