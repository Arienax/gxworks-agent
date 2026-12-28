# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Workspace ownership and small durable storage primitives (no desktop imports)."""

from __future__ import annotations

from shared.privacy import redact_paths

import copy
import errno
import hashlib
import json
import math
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

from shared.records import contained, record_id as checked_record_id


class WorkspaceBusyError(RuntimeError):
    """Another writer owns this workspace."""


class ConflictError(ValueError):
    """An idempotency key or frozen engineering input no longer matches."""


_guard = threading.Lock()
_locks = {}
_owners = set()


def directory_writable(path: Path) -> bool:
    """Check create permissions on the nearest existing parent without writing a file."""
    path = Path(path)
    try:
        while not path.exists():
            if path.parent == path or path.is_symlink():
                return False
            path = path.parent
        if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
            return False
        if os.name != "nt":
            return bool(path.stat().st_mode & 0o222)
        # Windows os.access alone ignores directory ACLs. Request ADD_FILE
        # and ADD_SUBDIRECTORY on an existing directory, without creating it.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_directory = kernel.CreateFileW
        open_directory.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        open_directory.restype = wintypes.HANDLE
        handle = open_directory(str(path), 0x0002 | 0x0004, 7, None, 3, 0x02000000, None)
        if handle == wintypes.HANDLE(-1).value:
            return False
        kernel.CloseHandle(wintypes.HANDLE(handle))
        return True
    except OSError:
        return False


def record_id(value: str, label: str = "record") -> str:
    return checked_record_id(value, message="Invalid " + label + " ID")


def artifact_relative_path(value: str) -> Path:
    """Validate manifest paths before resolving or opening any artifact.

    Check both separators on every platform; Windows ADS and drive-relative
    paths must not become an alternative way to address a managed file.
    """
    if not isinstance(value, str) or not value:
        raise ValueError("Invalid artifact manifest")
    relative = value.replace("\\", "/")
    if ":" in relative or relative.startswith("/") or ".." in relative.split("/"):
        raise ValueError("Invalid artifact manifest")
    return Path(relative)


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    from storage.session import SessionStore

    SessionStore._write_json(path, value)
    if os.name != "nt":
        Path(path).chmod(0o600)


def read_json(path: Path) -> dict:
    from storage.session import SessionStore

    missing = object()
    value = SessionStore._read_json(path, missing)
    if value is missing:
        raise FileNotFoundError(path)
    if not isinstance(value, dict):
        raise ValueError("Invalid durable record")
    return value


def default_state_dir(workspace: Path) -> Path:
    """Use the same workspace-bound state for every application transport."""
    workspace = Path(workspace).expanduser().resolve()
    key = hashlib.sha256(os.path.normcase(str(workspace)).encode()).hexdigest()[:20]
    return workspace.parent / ".gxworks-state" / key


def private_state_dir(path: Path, workspace: Path) -> Path:
    path, workspace = Path(path).resolve(), Path(workspace).resolve()
    if path == workspace or workspace in path.parents:
        raise ValueError("Application state must be outside the engineering workspace")
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.chmod(0o700)
    return path


def bind_workspace_state(path: Path, workspace: Path, *, read_only=False) -> Path:
    """Bind application records to exactly one workspace, without storing its path.

    This is intentionally separate from private_state_dir: the OS lock directory
    is shared by many workspaces, whereas job/proposal state must never be shared.
    """
    if read_only:
        path, workspace = Path(path).resolve(), Path(workspace).resolve()
        if path == workspace or workspace in path.parents:
            raise ValueError('Application state must be outside the engineering workspace')
    else:
        path = private_state_dir(path, workspace)
    marker = contained(path / ".workspace.json", path)
    key = os.path.normcase(str(Path(workspace).expanduser().resolve()))
    expected = {"schema_version": 1, "workspace_sha256": hashlib.sha256(key.encode("utf-8")).hexdigest()}
    if read_only:
        if not marker.is_file():
            raise KeyError('No durable application receipts exist for this workspace')
        if read_json(marker) != expected:
            raise ConflictError('Application state belongs to another workspace')
        return path
    try:
        descriptor = os.open(str(marker), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if read_json(marker) != expected:
            raise ConflictError("Application state belongs to another workspace")
    else:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(expected, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
    return path


# Only these fields may cross a transport boundary from jobs/proposals. In
# particular, snapshots, model configuration and arbitrary artifact paths cannot.
_PUBLIC_FIELDS = frozenset({
    "id", "job_id", "proposal_id", "project_id", "version_id", "base_version_id",
    "candidate_id", "status", "summary", "message", "progress", "stage", "kind",
    "action", "target_mode", "plc_model", "valid", "counts", "error", "warning",
    "info", "network_count", "instruction_count", "device_count", "result",
    "proposal", "version", "diagnostics", "error_code", "completed", "total",
    "request_id", "created_at", "updated_at", "sequence", "type", "data",
    "cancel_requested", "last_sequence", "name", "label", "accepted", "reason",
    "event_type", "payload", "diff", "validation", "findings", "rules_checked",
    "added", "deleted", "modified", "changes", "marker", "network", "comment",
    "device_comments_changed", "before_network_count", "after_network_count",
    "rule", "severity", "code", "description", "messages", "network_id", "step",
    "text", "report_id", "plan_id", "run_id", "proposal_ids", "analysis_id",
    "outcome", "passed", "environment", "reasoning",
    "gx_compile_status", "simulation_status", "operation", "approval_id",
    "success", "attempt_id", "candidate_version_id", "source_run_id",
    "change_scope", "impact", "network_ids", "addresses", "device_comments",
    "metadata_fields", "network_order_changed", "normalization", "skipped",
    # Explicit model activity/preview fields; no provider configuration or
    # tool-call arguments are included in these presentation events.
    "phase", "received_characters", "request_number", "provisional", "truncated", "content",
    # One-line conversation label derived from the request the operator typed.
    "title",
})


def public_payload(value: Any, *, native_live: bool = False) -> Any:
    if isinstance(value, dict):
        if native_live and value.get('mode') == 'live':
            # Only trusted native-engineering/execution owners enable this
            # typed receipt. Ordinary job payloads keep the generic allowlist.
            from .live_engineering import is_live_engineering_receipt, live_engineering_summary
            if is_live_engineering_receipt(value):
                return live_engineering_summary(value)
        result = {key: public_payload(item, native_live=native_live)
                  for key, item in value.items() if key in _PUBLIC_FIELDS}
        if value.get('operation') == 'native_engineering' and value.get('mode') == 'background':
            result['mode'] = 'background'
        if "error_details" in value:
            # Diagnostic JSON paths are schema locations, not arbitrary file
            # paths. Reproject this one typed resource without widening the
            # general job/proposal field whitelist.
            from .job_errors import public_error_details
            result["error_details"] = public_error_details(value["error_details"])
        if "model_usage" in value:
            from model_runtime.usage import public_usage
            result["model_usage"] = public_usage(value["model_usage"])
        if isinstance(value.get("gx_import_summary"), dict):
            # Keep timing evidence without exposing the importer's private paths
            # or expanding the generic payload whitelist to arbitrary details.
            summary = value["gx_import_summary"]
            projected = {}
            if isinstance(summary.get("pre_import_policy"), str) and summary["pre_import_policy"] in {"project_file", "protected", "manual_backup"}:
                projected["pre_import_policy"] = summary["pre_import_policy"]
            if type(summary.get("backup_performed")) is bool:
                projected["backup_performed"] = summary["backup_performed"]
            stages = {"validate_csv", "validate_comments", "check_project", "backup", "backup_comments",
                      "start_gxworks2", "prepare_project",
                      "prepare_import", "compare_baseline", "import", "import_comments", "verify_roundtrip",
                      "record_baseline", "save_project", "verify", "total"}
            timings = summary.get("timings_ms")
            if isinstance(timings, dict):
                projected["timings_ms"] = {key: duration for key, duration in timings.items()
                    if key in stages and type(duration) in (int, float) and math.isfinite(duration) and duration >= 0}
            result["gx_import_summary"] = projected
        return result
    if isinstance(value, (list, tuple)):
        return [public_payload(item, native_live=native_live) for item in value]
    if isinstance(value, str):
        # Paths belong in managed artifact URLs, never in raw service responses.
        return redact_paths(value, whole=True)
    if value is None or isinstance(value, (bool, int, float)):
        return copy.deepcopy(value)
    return None


class WorkspaceTransactions:
    """Serialize workspace transactions across services only while they run."""

    def __init__(self, workspace: Path):
        from filelock import FileLock

        self.workspace = Path(workspace).expanduser().resolve()
        self.key = os.path.normcase(str(self.workspace))
        self._closed = False
        root = private_state_dir(Path(tempfile.gettempdir()) / "gxworks-agent-locks", self.workspace)
        digest = hashlib.sha256(self.key.encode("utf-8")).hexdigest()
        with _guard:
            self.thread_lock = _locks.setdefault(self.key, FileLock(root / (digest + ".transaction.lock")))

    def require_open(self) -> None:
        if self._closed:
            raise RuntimeError("Workspace service is closed")

    def close(self) -> None:
        self._closed = True


class WorkspaceWriterLock(WorkspaceTransactions):
    """Exclusive workspace ownership for an independent local MCP session."""

    @staticmethod
    def _path(key, lock_dir):
        root = Path(lock_dir) if lock_dir is not None else Path(tempfile.gettempdir()) / "gxworks-agent-locks"
        return root / (hashlib.sha256(key.encode("utf-8")).hexdigest() + ".lock")

    def __init__(self, workspace: Path, lock_dir: Path | None = None):
        super().__init__(workspace)
        path = self._path(self.key, lock_dir)
        self.lock_dir = private_state_dir(path.parent, self.workspace)
        self.lock_path = self.lock_dir / path.name
        self._stream = None

    @staticmethod
    def _lock_stream(stream, *, unlock=False):
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)

    @classmethod
    def probe(cls, workspace: Path, lock_dir: Path | None = None) -> str:
        """Observe the same OS lock without creating a directory, file or owner."""
        workspace = Path(workspace).expanduser().resolve()
        key = os.path.normcase(str(workspace))
        path = cls._path(key, lock_dir)
        with _guard:
            if key in _owners:
                return "busy"
            if path.parent.resolve().is_relative_to(workspace) or not directory_writable(path.parent):
                return "unwritable"
            try:
                with path.open("r+b") as stream:
                    try:
                        cls._lock_stream(stream)
                    except OSError as error:
                        return "busy" if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) else "error"
                    cls._lock_stream(stream, unlock=True)
            except FileNotFoundError:
                return "available"
            except PermissionError:
                return "unwritable"
            except OSError:
                return "error"
        return "available"

    @property
    def acquired(self) -> bool:
        return self._stream is not None

    def acquire(self):
        with _guard:
            if self.acquired:
                return self
            if self.key in _owners:
                raise WorkspaceBusyError("This workspace already has an active writer")
            stream = self.lock_path.open("a+b")
            try:
                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"0")
                    stream.flush()
                self._lock_stream(stream)
            except (OSError, IOError) as exc:
                stream.close()
                raise WorkspaceBusyError("This workspace already has an active writer") from exc
            self._stream = stream
            _owners.add(self.key)
        return self

    def require_acquired(self) -> None:
        if not self.acquired:
            raise WorkspaceBusyError("Workspace writer ownership is required")

    def require_open(self) -> None:
        self.require_acquired()

    def close(self) -> None:
        self.release()

    def release(self):
        with _guard:
            if not self.acquired:
                return
            stream, self._stream = self._stream, None
            try:
                self._lock_stream(stream, unlock=True)
            finally:
                stream.close()
                _owners.discard(self.key)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()
