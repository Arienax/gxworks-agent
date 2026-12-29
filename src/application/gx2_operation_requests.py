# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Recover GXW tool submissions without repeating approval, saving or native work."""
from uuid import uuid4

from agent_runtime.tool_errors import ToolPreconditionError
from application.engineering_requests import EngineeringRequests, mcp_call_path
from application.events import utc_now
from application.workspace import atomic_json, canonical_hash, read_json


def _summary(row, *, replayed):
    fields = ("request_key", "task_id", "state", "project_id", "operation", "base_version_id",
              "cpu", "created_at", "updated_at")
    return {key: row[key] for key in fields} | {"replayed": replayed}


def _uncertain(row, *, replayed):
    running = row["state"] == "dispatched"
    return ToolPreconditionError(
        "GX2_REQUEST_IN_PROGRESS" if running else "GX2_REQUEST_OUTCOME_UNKNOWN",
        "工程请求仍在执行。" if running else "工程请求结果待核实，未重新执行。",
        details={"request": _summary(row, replayed=replayed)},
        next_actions=({"tool": "get_operation_status", "arguments": {"request_key": row["request_key"]}},))


def _with_request(response, row, *, replayed):
    field = "data" if response.get("ok") else "error"
    body = {**(response.get(field) or {}), "request": _summary(row, replayed=replayed)}
    if field == "error" and row["state"] == "failed":
        body["retry_guidance"] = "此 request_key 已记录失败结果。修正参数后须换新 request_key，原样重试只返回原回执。"
    return {**response, field: body}


class GX2OperationRequests(EngineeringRequests):
    def __init__(self, service):
        super().__init__(service.projects.workspace, service.state_dir,
                         directory="gx2_operation_requests", platform="GX2")
        self.service = service

    def _agent_response(self, row):
        try:
            saved = read_json(self.service._agent_record(row["project_id"], row["task_id"]))["response"]
        except FileNotFoundError:
            return None
        if saved["call_id"] != row["task_id"] or saved["name"] != row["operation"]:
            raise ToolPreconditionError("GX2_RECEIPT_UNREADABLE", "原调用记录与请求不匹配。")
        return {**saved["data"], **{k: saved[k] for k in ("proposal_id", "execution_job_id", "version_id") if saved.get(k)}}

    def _saved_response(self, row):
        """Reuse the original transport's durable reply, including after a lost final index write."""
        if "response" in row:
            return row["response"]
        if row["command"]["access"] == "service":
            return self._agent_response(row)
        from agent_runtime.messages import ToolResult
        from agent_runtime.runtime import public_tool_result_data
        try:
            saved = read_json(mcp_call_path(self.service.state_dir, row["task_id"]))["response"]
        except FileNotFoundError:
            return None
        if saved.get("tool") != row["operation"]:
            raise ToolPreconditionError("GX2_RECEIPT_UNREADABLE", "原 MCP 回执与请求不匹配。")
        return public_tool_result_data(ToolResult(row["task_id"], row["operation"], "", saved))

    def submit(self, key, *, project_id, version_id, operation, arguments, access, invoke,
               change_scope=None, program=None, direct_input=None, before_dispatch=None):
        # An unpinned selection stays unpinned in the command identity. Its first successful
        # save may itself advance the project's active version before the caller reconnects.
        command = dict(project_id=project_id, version_id=version_id, operation=operation, access=access,
                       program=program, direct_input=canonical_hash(direct_input),
                       change_scope=canonical_hash(change_scope), arguments=canonical_hash(arguments))
        with self.claim(key, command) as (directory, row):
            if row is not None:
                response = self._saved_response(row)
                if response is None:
                    row["state"] = "dispatched" if row["state"] == "dispatched" else "outcome_unknown"
                    raise _uncertain(row, replayed=True)
                row["state"] = self._state(response)
                return _with_request(response, row, replayed=True)

            if before_dispatch is not None:
                before_dispatch()
            project = self.service.projects.raw_project(project_id)
            now = utc_now()
            row = dict(request_key=key, task_id="gx2_" + uuid4().hex, state="dispatched", command=command,
                       project_id=project_id, operation=operation, cpu=project["plc_model"],
                       base_version_id=version_id or project.get("active_version_id"), created_at=now, updated_at=now)
            receipt = directory / "receipt.json"
            atomic_json(receipt, row)
            try:
                # The ordinary tool path still owns validation, proposal creation, consent and execution.
                response = invoke(row["task_id"])
                row.update(updated_at=utc_now(), state=self._state(response))
                # Rejections before a proposal exists may have no application call record.
                if not response.get("proposal_id"):
                    row["response"] = response
                else:
                    row["proposal_id"] = response["proposal_id"]
                atomic_json(receipt, row)
            except Exception as error:
                raise _uncertain(dict(row, state="outcome_unknown"), replayed=False) from error
            return _with_request(response, row, replayed=False)

    @staticmethod
    def _state(response):
        status = response.get("status")
        if status == "interrupted":
            return "outcome_unknown"
        if not response.get("ok"):
            return "failed"
        if response.get("version_id"):
            return "completed"
        if status in {"execution_consent_required", "confirmation_required"}:
            return "submitted" if response.get("execution_job_id") else "pending"
        return "completed"

    def status(self, project_id, key):
        row = self.lookup(key)
        if not row or row["project_id"] != project_id:
            raise ToolPreconditionError("GX2_REQUEST_NOT_FOUND", "当前工程和调用方没有这条请求。")
        response = self._saved_response(row)
        if response is None:
            # A worker can still be running after the original proposal and job IDs were saved.
            response = self._agent_response(row) or {}
        job_id = response.get("execution_job_id")
        proposal_id = response.get("proposal_id") or row.get("proposal_id")
        if not response and not proposal_id and row["state"] == "outcome_unknown":
            request_id = self.service._agent_record(project_id, row["task_id"]).stem
            proposal_id = self.service.operation_receipts.find_proposal_id(project_id, request_id)
        if response and not job_id and not proposal_id:
            row["state"] = self._state(response)
        result = {"project_id": project_id, "status": row["state"], "execution_result": None}
        if job_id or proposal_id:
            selection = {"execution_job_id": job_id} if job_id else {"proposal_id": proposal_id}
            result = self.service.operation_receipts.get(project_id, **selection)
            proposal = result.get("proposal") or {}
            row["base_version_id"] = result.get("base_version_id", row["base_version_id"])
            statuses = {result["status"], proposal.get("status")}
            if "interrupted" in statuses:
                row["state"] = "outcome_unknown"
            elif statuses & {"failed", "rejected", "conflict", "cancelled"}:
                row["state"] = "failed"
            elif proposal.get("status") == "accepted":
                row["state"] = "completed"
            elif proposal.get("status") == "pending" and not job_id:
                row["state"] = "pending"
            elif row["state"] != "outcome_unknown":
                row["state"] = "dispatched" if job_id or "executing" in statuses else "pending"
            if result.get("version_id"):
                version = self.service.projects.raw_version(project_id, result["version_id"])
                validation = version.get("validation") or {}
                result["validation"] = {k: validation[k] for k in ("gx_compile", "native_save", "cold_reopen")
                                        if k in validation}
                result["activation_blocked"] = bool(version.get("activation_blocked"))
        elif response.get("error"):
            result["error_code"] = response["error"].get("code")
            result["error"] = response["error"]
        result["request"] = _summary(row, replayed=True)
        return result
