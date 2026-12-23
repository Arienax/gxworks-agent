# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Durable, synchronous local GX3 compile requests, independent of MCP connections."""
from __future__ import annotations

import os
from uuid import uuid4

from agent_runtime.tool_errors import ToolPreconditionError
from application.engineering_requests import EngineeringRequests
from application.events import utc_now
from application.gx3_delivery import interrupted_delivery, validate_scenarios, verify_published
from application.workspace import atomic_json


_UNCERTAIN = {"timeout", "incomplete_worker_result", "invalid_worker_result", "worker_failed"}


def _summary(record, *, replayed):
    fields = ("request_key", "task_id", "state", "cpu", "save_output_path", "created_at", "updated_at",
              "native_status", "native_code")
    return {key: record[key] for key in fields if key in record} | {"replayed": replayed}


def _pending(record, *, replayed=True):
    state = record["state"]
    code, message = {
        "interrupted": ("GX3_COMPILE_INTERRUPTED", "编译在分派前中断，未执行。请用新 request_key 提交。"),
        "outcome_unknown": ("GX3_COMPILE_OUTCOME_UNKNOWN", "编译、发布或场景执行结果待核实，未重新执行。"),
    }.get(state, ("GX3_COMPILE_IN_PROGRESS", "编译请求正在处理中。"))
    return ToolPreconditionError(code, message, details={"request": _summary(record, replayed=replayed)},
        next_actions=({"tool": "get_gx3_compile_status", "arguments": {"request_key": record["request_key"]}},))


class GX3CompileRequests(EngineeringRequests):
    def __init__(self, workspace, state_dir):
        super().__init__(workspace, state_dir, directory="gx3_compile_requests", platform="GX3")

    def status(self, request_key, *, scenario_id=None):
        record = self.lookup(request_key)
        if record is None:
            raise ToolPreconditionError("GX3_REQUEST_NOT_FOUND", "当前工作区和调用方没有这条编译请求。")
        data = {"request": _summary(record, replayed=True), "result": record.get("result")}
        if data["result"] and record["state"] == "outcome_unknown" and self._plans(record):
            interrupted_delivery(data["result"])
        if scenario_id is not None:
            plan = next((item for item in self._plans(record) if item["id"] == scenario_id), None)
            if not plan:
                raise ToolPreconditionError("GX3_SCENARIO_NOT_FOUND", "本次编译请求没有该场景。")
            data["scenario"] = {"plan": plan, "observation": record.get("scenario_results", {}).get(scenario_id)}
        if "error" in record:
            data["error"] = record["error"]
        return data

    @staticmethod
    def _plans(record):
        return record.get("recheck_scenarios") or record["command"].get("scenarios", [])

    def submit(self, request_key, authoring, *, path, gx3_ref, save_output_path, scenarios=None, recheck_of=None,
               **options):
        if save_output_path is None:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "使用 request_key 时必须指定 save_output_path。")
        command = dict(operation="compile_gx3_project", path=path, gx3_ref=gx3_ref,
                       save_output_path=save_output_path, **options)
        if scenarios is not None:
            command["scenarios"] = scenarios
        if recheck_of is not None:
            if scenarios is not None or recheck_of == request_key:
                raise ToolPreconditionError("INVALID_ARGUMENTS",
                    "recheck_of 和 scenarios 不能同时提交。原场景复测保留 recheck_of 并删除 scenarios，"
                    "更改场景则保留 scenarios 并删除 recheck_of。均须使用新 request_key 和新 save_output_path。",
                    next_actions=({"tool": "get_gx3_compile_status", "arguments": {"request_key": recheck_of}},))
            command["recheck_of"] = recheck_of
        with self.claim(request_key, command) as (directory, record):
            if record is not None:
                return self._replay(record)
            return self._execute(directory, request_key, command, authoring, options)

    def _execute(self, directory, request_key, command, authoring, options):
        # Only a new request resolves source handles and checks the destination.
        entry, raw, output = authoring.prepare_compile(command["gx3_ref"], command["path"], command["save_output_path"])
        record = dict(request_key=request_key, task_id="gx3_" + uuid4().hex, command=command,
                      cpu=entry.project["cpu"], save_output_path=str(output), created_at=utc_now())
        if "recheck_of" in command:
            prior = self.lookup(command["recheck_of"])
            if not prior or prior["state"] != "completed" or not self._plans(prior):
                raise ToolPreconditionError("GX3_RECHECK_UNAVAILABLE", "请指定已发布且有场景记录的原编译请求。")
            if prior["cpu"] != record["cpu"]:
                raise ToolPreconditionError("GX3_RECHECK_CPU_MISMATCH", "复测工程与原场景的 CPU 不一致。")
            # Copy inputs only. The new task must remain self-contained and run every group afresh.
            record["recheck_scenarios"] = self._plans(prior)
            record["prior_artifact_id"] = prior["result"]["engineering_delivery"]["artifact"]["artifact_id"]
        plans = self._plans(record)
        if "scenarios" in command or "recheck_of" in command:
            validate_scenarios(record["cpu"], plans)

        def persist(state, **fields):
            updated = dict(record, state=state, updated_at=utc_now(), **fields)
            atomic_json(directory / "receipt.json", updated)
            record.update(updated)

        def returned(compiled):
            persist("returned", native_status=compiled["status"], native_code=compiled.get("code"))

        persist("accepted")
        try:
            with (directory / "input.gx3").open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            persist("dispatched")
        except OSError as error:
            raise _pending(dict(record, state="interrupted"), replayed=False) from error

        try:
            result = authoring.compile_prepared(entry, raw, output, on_return=returned, **options)
            result["engineering_delivery"]["artifact"]["task_id"] = record["task_id"]
            if "recheck_of" in command:
                result["engineering_delivery"]["artifact"]["recheck_of"] = record["prior_artifact_id"]
            # Session references expire. Historical results refer to the published path.
            def snapshot():
                return dict(result, gx3_ref=None, next_actions=[item for item in result["next_actions"]
                            if "gx3_ref" not in item.get("arguments", {})])

            def checkpoint(observations):
                persist("verifying", result=snapshot(), scenario_results=observations)

            if plans:
                record["scenario_results"] = verify_published(authoring, result, plans, checkpoint)
                if result["output_path"] and result["engineering_delivery"]["goal_status"] != "passed":
                    failed = [row for row in result["engineering_delivery"]["scenarios"]
                              if row["status"] in ("failed", "blocked")]
                    result["next_actions"][:0] = [
                        {"tool": "get_gx3_compile_status", "arguments": {
                            "request_key": request_key, "scenario_id": row["scenario_id"]}} for row in failed]
                    result["evidence_boundary"].append(
                        "编译与场景验证分别判定。请核对原场景的激励、时序、断言与程序。"
                        "修正程序后用 recheck_of 复测原场景。改变场景时只传 scenarios，不计作原场景通过。"
                        "两者均用新 request_key 和新的 save_output_path，保留已发布文件。")
            state = ("outcome_unknown" if result.get("code") in _UNCERTAIN else
                     "completed" if result["status"] == "passed" and result["output_path"] else "failed")
            persist(state, result=snapshot())
        except ToolPreconditionError as error:
            if error.code != "GX3_OUTPUT_EXISTS":
                raise _pending(dict(record, state="outcome_unknown"), replayed=False) from error
            persist("failed", error=error.payload())
            error.details["request"] = _summary(record, replayed=False)
            raise
        except Exception as error:
            # Keep the last durable phase and any observations, even if publication succeeded.
            raise _pending(dict(record, state="outcome_unknown"), replayed=False) from error
        return dict(result, request=_summary(record, replayed=False))

    def _replay(self, record):
        if "error" in record:
            error = record["error"]
            details = {k: v for k, v in error.items() if k not in {"code", "message", "next_actions"}}
            raise ToolPreconditionError(error["code"], error["message"], next_actions=error.get("next_actions", ()),
                                        details={**details, "request": _summary(record, replayed=True)})
        if "result" not in record or record["state"] == "verifying" or (
                record["state"] == "outcome_unknown" and self._plans(record)):
            raise _pending(record)
        return dict(record["result"], request=_summary(record, replayed=True))
