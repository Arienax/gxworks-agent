# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Connection-independent request ownership shared by GX2 and GX3."""
from contextlib import contextmanager
import getpass
import hashlib
import os
from pathlib import Path

from filelock import FileLock, Timeout

from agent_runtime.tool_errors import ToolPreconditionError
from application.workspace import canonical_hash, private_state_dir, read_json
from shared.records import contained


_ACTIVE = {"accepted", "dispatched", "returned", "verifying"}


def mcp_call_path(state_dir, call_id):
    return Path(state_dir) / "mcp_calls" / (hashlib.sha256(call_id.encode()).hexdigest() + ".json")


class EngineeringRequests:
    """One OS lock per request. A status read never waits for a native operation."""

    def __init__(self, workspace, state_dir, *, directory, platform):
        self.workspace = Path(workspace).resolve()
        self.platform = platform
        account = (os.getuid() if hasattr(os, "getuid") else
                   [os.environ.get("USERDOMAIN", "").casefold(), getpass.getuser().casefold()])
        self.caller_scope = canonical_hash([os.path.normcase(str(self.workspace)), account,
                                            os.environ.get("GXWORKS_MCP_CALLER_SCOPE", "")])
        self.root = contained(Path(state_dir) / directory / self.caller_scope[:32], state_dir)

    def _directory(self, key):
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "请提供 1 到 128 个字符的非空 request_key。")
        return contained(self.root / canonical_hash(key)[:32], self.root)

    def _read(self, directory, key):
        try:
            row = read_json(contained(directory / "receipt.json", directory))
            if row.get("request_key") != key or not row.get("task_id") or not row.get("state"):
                raise ValueError("Invalid request record")
            return row
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise ToolPreconditionError(self.platform + "_RECEIPT_UNREADABLE", "无法读取原请求回执，未重新执行。") from error

    @staticmethod
    def _lock(directory):
        return FileLock(directory / "owner.lock", timeout=0)

    @staticmethod
    def _interrupted(record):
        if record["state"] in _ACTIVE:
            record["state"] = "interrupted" if record["state"] == "accepted" else "outcome_unknown"
        return record

    def lookup(self, key):
        directory = self._directory(key)
        record = self._read(directory, key)
        if record and record["state"] in _ACTIVE:
            try:
                with self._lock(directory):
                    # The owner may have finished between the first read and acquiring its lock.
                    record = self._interrupted(self._read(directory, key) or record)
            except Timeout:
                pass
        return record

    @contextmanager
    def claim(self, key, command):
        """Yield an existing request or exclusive permission to submit a new one."""
        directory = self._directory(key)
        private_state_dir(directory, self.workspace)
        lock = self._lock(directory)
        try:
            lock.acquire()
        except Timeout:
            pass
        try:
            record = self._read(directory, key)
            if record is not None:
                prior = record["command"]
                changed = sorted(k for k in prior.keys() | command.keys()
                                 if k not in prior or k not in command or prior[k] != command[k])
                if changed:
                    details = {"changed_fields": changed}
                    actions = []
                    if "project_id" not in changed:
                        details["task_id"] = record["task_id"]
                        tool = "get_gx3_compile_status" if self.platform == "GX3" else "get_operation_status"
                        actions.append({"tool": tool, "arguments": {"request_key": key}})
                    raise ToolPreconditionError(self.platform + "_REQUEST_CONFLICT",
                        "同一 request_key 已用于不同的操作或参数，本次未执行。先查询原请求，"
                        "确认结果后，修改参数或提交新操作须换新 request_key。", details=details, next_actions=actions)
                if lock.is_locked:
                    self._interrupted(record)
            elif not lock.is_locked:
                code = "GX3_COMPILE_IN_PROGRESS" if self.platform == "GX3" else "GX2_REQUEST_IN_PROGRESS"
                raise ToolPreconditionError(code, "正在受理该请求，请稍后查询。")
            yield directory, record
        finally:
            if lock.is_locked:
                lock.release()
