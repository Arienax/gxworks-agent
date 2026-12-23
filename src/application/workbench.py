# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Application commands shared by the HTTP operator and connected MCP agents."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from application.candidate_views import CandidateViews
from application.projects import ProjectService, record_id
from application.workspace import (
    WorkspaceTransactions,
    WorkspaceWriterLock,
    ConflictError,
    atomic_json,
    canonical_hash,
    read_json,
)
from agent_runtime.messages import ToolCall, ToolResult
from application.context_units import RESTORE_TOOL, restore_detail, restore_tool_schema
from agent_runtime.runtime import public_tool_result_data
from agent_runtime.tool_errors import ToolPreconditionError
from agent_runtime.tool_policy import GX2_REQUEST_TOOLS, REQUEST_KEY_SCHEMA


from application.attachments import AttachmentService
from application.project_commands import ProjectCommands
from application.generation_runtime import DSH, GENERATION_RUNTIMES, PYTHON_WORKFLOW, canonical_runtime_name
from application.job_submission import JobSubmission
from application.job_execution import JobExecution
from application.proposal_workflow import ProposalWorkflow
from application.native_completion import NativeCompletion
from application.operation_status import OperationStatus
from application.projects import public_spec_hash
from plc.change_scope import ChangeScopeError

__all__ = ["WorkbenchService", "sfc_requirement", "ChangeScopeError", "public_spec_hash"]


class WorkbenchService:
    def __init__(self, workspace, state_dir, *, read_only=False, exclusive_workspace=False,
                 settings=None, model_factory=None, generation_runtime=None, dsh_runtime_factory=None):
        self.state_dir = Path(state_dir).resolve()
        from application.generation_receipts import NormalizationReceipts, ToolReceiptStore
        self.receipt_store = None if read_only else ToolReceiptStore(self.state_dir / "tool_receipts")
        self.normalization_receipts = NormalizationReceipts(self.receipt_store)
        self.projects = ProjectService(workspace, receipt_store=self.receipt_store)
        self.store = self.projects.store
        from application.gx2_operation_requests import GX2OperationRequests
        self.gx2_requests = GX2OperationRequests(self)
        self.read_only = read_only
        self.exclusive_workspace = exclusive_workspace
        if settings is None:
            from application.settings import SettingsService
            settings = SettingsService()
        self.settings = settings
        self.model_factory = model_factory or self.settings.model_snapshot
        # Injected model factories retain their existing offline/test contract.
        runtime = generation_runtime or (
            PYTHON_WORKFLOW if model_factory is not None else os.environ.get('GXWORKS_GENERATION_RUNTIME', DSH))
        self.generation_runtime = canonical_runtime_name(runtime)
        if self.generation_runtime not in GENERATION_RUNTIMES:
            raise ValueError('GXWORKS_GENERATION_RUNTIME must be ' + ' or '.join(GENERATION_RUNTIMES))
        self._dsh_jobs = None
        self._dsh_runtime_factory = dsh_runtime_factory
        self.lock = None
        self.jobs = None
        self.proposals = None
        self.execution = None
        self._lifecycle_lock = threading.RLock()
        self._started = False
        self._closing = False
        self._mcp_activity = {}
        from application.approval import ApprovalPolicy
        self.approval = ApprovalPolicy(self.state_dir)
        from application.fbd import FBDService
        self.fbd = FBDService(self)
        from application.sfc import SFCService
        self.sfc = SFCService(self)

    @property
    def attachments(self):
        return AttachmentService(
            projects=self.projects,
            state_dir=self.state_dir,
            lock=self.lock,
            require_writable=self.writable,
        )

    @property
    def project_commands(self):
        return ProjectCommands(
            projects=self.projects,
            state_dir=self.state_dir,
            lock=self.lock,
            jobs=self.jobs,
            proposals=self.proposals,
            require_writable=self.writable,
        )

    @property
    def job_submission(self):
        return JobSubmission(
            projects=self.projects,
            state_dir=self.state_dir,
            lock=self.lock,
            model_factory=self.model_factory,
            approval=self.approval,
            jobs=self.jobs,
            attachments=self.attachments,
            previews=self.previews,
            run_job=self._run_job,
            read_gx=self._read_gx,
            validate_snapshot=self._check_snapshot,
            require_writable=self.writable,
            generation_runtime=self.generation_runtime,
        )

    @property
    def job_execution(self):
        return JobExecution(
            project_commands=self.project_commands,
            projects=self.projects,
            state_dir=self.state_dir,
            lock=self.lock,
            proposals=self.proposals,
            execution=self.execution,
            previews=self.previews,
            pending_proposal=self._pending_proposal,
            save_local_proposal=self._save_local_proposal,
        )

    @property
    def proposal_workflow(self):
        return ProposalWorkflow(
            projects=self.projects,
            state_dir=self.state_dir,
            lock=self.lock,
            proposals=self.proposals,
            jobs=self.jobs,
            execution=self.execution,
            approval=self.approval,
            previews=self.previews,
            require_writable=self.writable,
            complete_native=self._complete_native_engineering,
            project_commands=self.project_commands,
        )

    @property
    def native_completion(self):
        return NativeCompletion(
            projects=self.projects,
            state_dir=self.state_dir,
            proposals=self.proposals,
            execution=self.execution,
        )

    @property
    def operation_receipts(self):
        return OperationStatus(
            projects=self.projects,
            state_dir=self.state_dir,
        )

    @property
    def previews(self):
        return CandidateViews(self.projects, self.state_dir, self.jobs, self.proposals, self.lock)

    def start(self):
        with self._lifecycle_lock:
            if self._closing:
                raise RuntimeError('Workbench service is closing')
            if self._started:
                return self
            if not self.read_only:
                from application.jobs import JobManager
                from application.proposals import ProposalService
                from application.execution import GXExecutionCoordinator
                self.lock = (WorkspaceWriterLock(self.store.base_dir).acquire() if self.exclusive_workspace
                             else WorkspaceTransactions(self.store.base_dir))
                try:
                    with self.lock.thread_lock:
                        self.spec_migration = self.store.migrate_confirmed_specs()
                        self.jobs = JobManager(self.state_dir, self.lock)
                        self.proposals = ProposalService(self.store, self.state_dir, self.lock)
                    self.execution = GXExecutionCoordinator(self.store)
                except Exception:
                    self.close()
                    raise
            self._started = True
            return self

    def close(self):
        with self._lifecycle_lock:
            self._closing = True
        # Workers can need the lifecycle lock to finish/decline startup. Never
        # hold it while waiting for them or for their native operation.
        try:
            if self._dsh_jobs:
                self._dsh_jobs.close()
            try:
                if getattr(self, 'hardware', None):
                    hardware, self.hardware = self.hardware, None
                    hardware.close()
            finally:
                try:
                    if self.jobs:
                        self.jobs.shutdown(wait=True)
                finally:
                    try:
                        if self.execution:
                            self.execution.close(wait=True)
                    finally:
                        if self.lock:
                            self.lock.close()
                        self.jobs = self.proposals = self.execution = self.lock = None
                        self._dsh_jobs = None
                        self._started = False
        finally:
            with self._lifecycle_lock:
                self._closing = False

    def writable(self):
        if self.read_only:
            raise PermissionError("工作台以只读模式打开。")
        if not self.lock:
            raise RuntimeError("Workspace service is not running")
        self.lock.require_open()

    def approval_settings(self):
        return {**self.approval.read(), "local_autosave": True, "read_only": self.read_only}

    def update_approval_settings(self, **values):
        self.writable()
        with self.lock.thread_lock:
            self.approval.update(**values)
            return self.approval_settings()

    def _save_local_proposal(self, proposal):
        return self.proposal_workflow.save_local(proposal)

    def _apply_execution_policy(self, proposal, consent=None):
        return self.proposal_workflow.apply_execution_policy(proposal, consent)

    def create_project(self, **values):
        return self.project_commands.create_project(**values)

    def update_project(self, project_id, **values):
        return self.project_commands.update_project(project_id, **values)

    def delete_project(self, project_id):
        return self.project_commands.delete_project(project_id)

    def activate_version(self, project_id, version_id, expected_active_version_id):
        return self.project_commands.activate_version(project_id, version_id, expected_active_version_id)

    @staticmethod
    def spec_presentation(spec):
        from rendering.specification import describe_specification
        return describe_specification(spec)

    @staticmethod
    def edit_spec_io_row(row=None, address=None):
        from plc.specification.confirmed import edit_io_row
        return edit_io_row(row, address)

    def set_spec(self, project_id, spec, expected_hash):
        return self.project_commands.set_spec(project_id, spec, expected_hash)

    def upload_attachment(self, project_id, filename, data_base64):
        return self.attachments.upload(project_id, filename, data_base64)

    @property
    def gxw_files(self):
        from application.gxw_files import GXWFileService
        return GXWFileService(self)

    def _attachments(self, project_id, ids):
        return self.attachments.load(project_id, ids)

    def _check_snapshot(self, snapshot):
        return self.job_execution.validate_snapshot(snapshot)

    def output(self, job_id):
        return self.previews.output(job_id)

    def _render_ladder_preview(self, program, *, theme=None, confirmed_spec=None, validation_profile='strict'):
        return self.previews.render_ladder_preview(program, theme=theme, confirmed_spec=confirmed_spec, validation_profile=validation_profile)

    def version_preview(self, project_id, version_id, *, theme=None):
        return self.previews.version_preview(project_id, version_id, theme=theme)

    def generation_preview(self, job_id, *, theme=None):
        return self.previews.generation_preview(job_id, theme=theme)

    def repair_generation(self, job_id, request_id):
        from application.generation_repair_workflow import repair_generation
        return repair_generation(self, job_id, request_id)

    def validate_snapshot(self, snapshot):
        self._check_snapshot(snapshot)

    def direct_user_fact_text(self, snapshot):
        return self._direct_user_fact_text(snapshot)

    def submit(self, command):
        return self.job_submission.submit(command)

    def _direct_user_fact_text(self, snapshot):
        return self.job_submission.direct_user_fact_text(snapshot)

    @staticmethod
    def _direct_answer_rows(questions, answers):
        return JobSubmission._direct_answer_rows(questions, answers)

    def _direct_snapshot_facts(self, snapshot):
        return self.job_submission._direct_snapshot_facts(snapshot)

    def _submit_job(self, command):
        return self.job_submission.submit_job(command)

    def _read_gx(self, ctx, snapshot):
        return self.job_execution.read_gx(ctx, snapshot)

    def _run_job(self, ctx, snapshot, context, images, provider):
        use_dsh = snapshot.get('generation_runtime') == DSH
        if snapshot['kind'] in {'analysis', 'generation', 'direct_generation'}:
            # Record the actual dispatch, including jobs that fail before producing output.
            ctx.emit('generation_runtime', {'name': DSH if use_dsh else PYTHON_WORKFLOW})
        if use_dsh:
            with self._lifecycle_lock:
                if self._closing:
                    raise RuntimeError('Workbench service is closing')
                if self._dsh_jobs is None:
                    from application.dsh_jobs import DshJobs
                    self._dsh_jobs = DshJobs(self, self._dsh_runtime_factory)
            return self._dsh_jobs.run(ctx, snapshot, context, images, provider)
        return self.job_execution.run(ctx, snapshot, context, images, provider)

    def _plan_or_review(self, ctx, snapshot, provider):
        return self.job_execution.plan_or_review(ctx, snapshot, provider)

    def _pending_proposal(self, pending, request_id, *, base_version_id=None, consent=None, direct_request=False, change_scope=None):
        return self.proposal_workflow.pending_proposal(pending, request_id, base_version_id=base_version_id, consent=consent, direct_request=direct_request, change_scope=change_scope)

    def mcp_activity(self, project_id):
        """Report successful client calls seen by this service instance only.

        A launcher check only lists tools and never advances this state. Keep
        summaries in memory: old receipts must not imply a restarted client has
        loaded this service. Do not retain arguments, prompts or credentials.
        """
        return dict(self._mcp_activity.get(project_id, {
            "client_observed": False, "last_tool": None, "last_call_at": None,
            "generation_context_observed": False, "candidate_proposal_id": None,
        }))

    def _observe_mcp_call(self, command, response):
        if response.get("is_error"):
            return
        project_id, name = command["project_id"], command["name"]
        current = self.mcp_activity(project_id)
        current.update(client_observed=True, last_tool=name,
                       last_call_at=datetime.now(timezone.utc).isoformat())
        if name == "get_generation_context":
            current["generation_context_observed"] = True
        if name in {"create_program_candidate", "patch_program", "create_fbd_candidate", "create_sfc_candidate", "create_st_candidate", "edit_gxw_project"} and response.get("proposal_id"):
            current["candidate_proposal_id"] = response["proposal_id"]
        self._mcp_activity[project_id] = current

    def _agent_record(self, project_id, call_id):
        request_key = hashlib.sha256((project_id + ":" + call_id).encode()).hexdigest()
        return self.state_dir / "agent_calls" / (request_key + ".json")

    def saved_read(self, project_id, call_id, name):
        try:
            response = read_json(self._agent_record(project_id, call_id))["response"]
        except FileNotFoundError as error:
            raise ConflictError("Missing saved read for this call") from error
        if response["call_id"] != call_id or response["name"] != name or response.get("proposal_id"):
            raise ConflictError("Saved read does not match this call")
        return response["data"]

    def agent_tools(self):
        """Advertise request recovery on application-backed tools, outside model input schemas."""
        tools = self.projects.runtime.list_tools()
        for schema in tools:
            tool = schema["function"]
            if tool["name"] in GX2_REQUEST_TOOLS:
                parameters = tool["parameters"]
                parameters["properties"]["request_key"] = dict(REQUEST_KEY_SCHEMA)
                for variant in parameters.get("oneOf", ()):
                    if variant.get("additionalProperties") is False:
                        variant["properties"]["request_key"] = dict(REQUEST_KEY_SCHEMA)
                tool["description"] += " 可用 request_key 重试并通过 get_operation_status 查询原请求。"
        return [*tools, restore_tool_schema()]

    def _requested_agent_call(self, command, *, observe_client, before_write, direct_input):
        arguments = dict(command["arguments"])
        key = arguments.pop("request_key")
        identifiers = ("proposal_id", "execution_job_id", "version_id")

        def dispatch(task_id):
            result = self._raw_agent_call(dict(command, call_id=task_id, arguments=arguments),
                                          observe_client=observe_client, before_write=before_write, direct_input=direct_input)
            return {**result["data"], **{k: result[k] for k in identifiers if result.get(k)}}

        try:
            envelope = self.gx2_requests.submit(key, project_id=command["project_id"],
                version_id=command.get("version_id"), operation=command["name"], arguments=arguments,
                change_scope=command.get("change_scope"), direct_input=direct_input, program=command.get("program"),
                access="service", invoke=dispatch)
        except ToolPreconditionError as error:
            envelope = {"ok": False, "tool": command["name"], "error": error.payload()}
        return {"data": envelope, "content": json.dumps(envelope, ensure_ascii=False),
                "is_error": not envelope["ok"], "call_id": command["call_id"], "name": command["name"],
                **{k: envelope[k] for k in identifiers if envelope.get(k)}}

    def restore_normalization(self, arguments, *, subject, project_id, version_id=None, inspection=None):
        def authorized(binding, result):
            receipt = self.operation_receipts.get(project_id, proposal_id=binding['operation_id'])
            proposal = receipt['proposal']
            return (proposal['action'] == 'accept_local' and proposal['status'] == 'accepted'
                    and (proposal.get('result') or {}).get('status') == 'accepted'
                    and receipt.get('base_version_id') == binding.get('base_version_id')
                    and receipt.get('version_id') == result['version_id'])

        active = self.projects.raw_project(project_id).get('active_version_id') if project_id else None
        return self.normalization_receipts.restore(arguments, subject=subject, project_id=project_id or '',
            version_id=version_id or active, active_version_id=active, inspection=inspection,
            verify_operation=authorized)

    def candidate_receipt(self, envelope, *, project_id, subject, proposal_id=None):
        """Resolve the proposal on both first delivery and replay, without repeating acceptance."""
        from application.normalization_receipts import apply_saved_version, bind_normalization
        from application.engineering_delivery import evaluate_gx2_version
        data = envelope.get('data')
        proposal_id = proposal_id or envelope.get('proposal_id')
        if (not proposal_id or not isinstance(data, dict) or not data.get('normalization')
                or 'skipped_summary' in data['normalization']):
            return envelope
        proposal = self.operation_receipts.get(project_id, proposal_id=proposal_id)['proposal']
        if proposal['action'] != 'accept_local':
            return envelope
        envelope = copy.deepcopy(envelope)
        envelope['proposal_id'] = proposal_id
        data = envelope['data']
        data.update(proposal_id=proposal_id, proposal_status=proposal['status'])
        result = proposal.get('result') or {}
        if proposal['status'] == 'accepted' and result.get('version_id') and data.get('requires_confirmation'):
            saved = self.projects.raw_version(project_id, result['version_id'])
            apply_saved_version(envelope, result, saved)
            data['engineering_delivery'] = evaluate_gx2_version(self.projects, project_id, saved)
        elif proposal['status'] not in ('pending', 'accepted'):
            envelope.update(status=proposal['status'], ok=False)
            data['requires_confirmation'] = False
            envelope['error'] = {'code': proposal.get('error_code') or 'PROPOSAL_NOT_ACCEPTED',
                                 'message': 'The candidate was not accepted.'}
        return bind_normalization(self.normalization_receipts, envelope, subject=subject,
            project_id=project_id, base_version_id=proposal.get('base_version_id'), operation_id=proposal_id)

    def agent_call(self, command, *, observe_client=True, direct_request=False, before_write=None,
                   direct_input=None, receipt_subject='workbench'):
        if command['name'] == RESTORE_TOOL:
            envelope = restore_detail(command.get('arguments'), lambda args: self.restore_normalization(
                args, subject=receipt_subject, project_id=command['project_id'], version_id=command.get('version_id')))
            return {'data': envelope, 'content': json.dumps(envelope, ensure_ascii=False),
                    'is_error': not envelope['ok'], 'call_id': command['call_id'], 'name': RESTORE_TOOL}
        response = self._raw_agent_call(command, observe_client=observe_client, direct_request=direct_request,
                                       before_write=before_write, direct_input=direct_input)
        # The local session adds artifacts and the final job outcome before projection.
        if direct_request or not response.get('proposal_id'):
            return response
        envelope = self.candidate_receipt(response['data'], project_id=command['project_id'],
                                          subject=receipt_subject, proposal_id=response['proposal_id'])
        if envelope is response['data']:
            return response
        public = public_tool_result_data(ToolResult(command['call_id'], command['name'], '', envelope,
                                                   is_error=not envelope['ok']))
        return {**response, 'data': public, 'content': json.dumps(public, ensure_ascii=False),
                'is_error': not public['ok'], **({'version_id': public['version_id']} if public.get('version_id') else {})}

    def _raw_agent_call(self, command, *, observe_client=True, direct_request=False, before_write=None, direct_input=None):
        self.writable()
        if (not direct_request and command.get("name") in GX2_REQUEST_TOOLS
                and "request_key" in (command.get("arguments") or {})):
            return self._requested_agent_call(command, observe_client=observe_client,
                                              before_write=before_write, direct_input=direct_input)
        if command.get('name') in {'get_operation_status', 'get_native_engineering_session', 'pause_native_engineering_session'}:
            # Execution workers may hold the workspace writer lock while GX
            # runs. Read atomic public receipts without waiting for that write
            # transaction or replaying a cached observation from an old query.
            from agent_runtime.plc_tools import build_tool_context
            context = build_tool_context(self.projects.raw_project(command['project_id']),
                                         operation_status=self.operation_status,
                                         native_session_status=self.native_session_status,
                                         native_session_pause=self.native_session_pause)
            result = self.projects.runtime.invoke(ToolCall(command['call_id'], command['name'],
                command.get('arguments', {})), context)
            envelope = public_tool_result_data(result)
            return {'data': envelope, 'content': json.dumps(envelope, ensure_ascii=False),
                    'is_error': result.is_error, 'call_id': command['call_id'], 'name': command['name']}
        path = self._agent_record(command["project_id"], command["call_id"])
        request_key = path.stem
        # This is an application invocation option, never an Agent argument.
        digest = canonical_hash({"command": command, "direct_request": direct_request,
                                 **({'direct_input': direct_input} if direct_input is not None else {})}
                                if direct_request or direct_input is not None else command)
        with self.lock.thread_lock:
            if before_write:
                before_write()
            if path.exists():
                saved = read_json(path)
                if saved["input_hash"] != digest:
                    raise ConflictError("Agent call ID was already used with other arguments")
                if "content" not in saved["response"]:
                    saved["response"]["content"] = json.dumps(saved["response"]["data"], ensure_ascii=False)
                if observe_client:
                    self._observe_mcp_call(command, saved["response"])
                return saved["response"]
            context = self.projects.invocation_context(command["project_id"], command.get("version_id"), command["name"])
            if command.get('program') and context.native_snapshot is not None:
                from application.gxw_files import source_context
                context = source_context(context, command['program'])
            from dataclasses import replace
            context = replace(context, operation_status=self.operation_status,
                              native_session_status=self.native_session_status,
                              native_session_pause=self.native_session_pause, direct_input=direct_input)
            scope = self._command_scope(command, context)
            from application.fbd import in_process_artifacts
            with in_process_artifacts():
                result = self.projects.runtime.invoke(ToolCall(command["call_id"], command["name"], command.get("arguments", {}),
                    defer_read=command.get('defer_read') is True), context)
            envelope = public_tool_result_data(result)
            response = {"data": envelope, "content": json.dumps(envelope, ensure_ascii=False), "is_error": result.is_error,
                        "call_id": command["call_id"], "name": command["name"]}
            pending = (result.data.get("data") or {}).get("pending_action")
            if not result.is_error and result.data.get("status") == "confirmation_required" and pending:
                if before_write:
                    before_write()
                proposal = self._pending_proposal(pending, request_key, base_version_id=context.version_id or None,
                                                  change_scope=scope, direct_request=direct_request)
                response["proposal_id"] = proposal["id"]
                if (proposal.get("result") or {}).get("version_id"):
                    response["version_id"] = proposal["result"]["version_id"]
                if proposal.get("execution_job_id"):
                    response["execution_job_id"] = proposal["execution_job_id"]
            # content is the JSON encoding of data. Recreate it on replay.
            atomic_json(path, {"input_hash": digest, "response": {
                key: value for key, value in response.items() if key != "content"}})
            if observe_client:
                self._observe_mcp_call(command, response)
            return response

    def finish_host_read(self, project_id, tool, document_id, accepted):
        self.projects.raw_project(project_id)
        with self.lock.thread_lock:
            store = self.projects.runtime.registry._read_delivery
            return store is not None and store.finish_host_read(tool, document_id, project_id, accepted=accepted) is not None

    def native_session_status(self, project_id, session_id=None):
        project_id = record_id(project_id)
        self.projects.raw_project(project_id)
        if self.execution is None:
            if session_id is not None:
                raise KeyError('No native session is owned by this application process')
            return {'mode': 'background', 'status': 'not_started', 'project_id': project_id}
        from application.live_engineering import live_engineering_summary
        return live_engineering_summary(self.execution.live_session_status(project_id, session_id))

    def native_session_pause(self, project_id, session_id):
        project_id = record_id(project_id)
        self.projects.raw_project(project_id)
        if self.execution is None:
            raise KeyError('No native session is owned by this application process')
        return self.execution.request_live_session_pause(project_id, session_id)

    def operation_status(self, project_id, *, proposal_id=None, execution_job_id=None, request_key=None,
                         version_id=None, run_ids=None, required_checks=None):
        from application.engineering_delivery import evaluate_gx2_version
        if sum(v is not None for v in (proposal_id, execution_job_id, request_key, version_id)) != 1:
            raise ValueError("Provide exactly one operation or version identifier")
        if version_id is not None:
            result = {"project_id": project_id, "version_id": version_id, "status": "saved"}
        elif request_key is not None:
            result = self.gx2_requests.status(project_id, request_key)
        else:
            result = self.operation_receipts.get(project_id, proposal_id=proposal_id, execution_job_id=execution_job_id)
        if result.get("version_id"):
            version = self.projects.raw_version(project_id, result["version_id"])
            result["activation_blocked"] = bool(version.get("activation_blocked"))
            if version.get("target_mode") == "st":
                validation = version.get("validation") or {}
                result["validation"] = {key: validation[key] for key in (
                    "asc_export", "asc_import", "gx_compile", "native_save", "cold_reopen",
                    "native_phase", "native_compile_message", "native_counts", "native_summary") if key in validation}
            result["engineering_delivery"] = evaluate_gx2_version(
                self.projects, project_id, version, run_ids=run_ids, required_checks=required_checks)
        elif run_ids or required_checks:
            raise ToolPreconditionError("GX2_VERSION_REQUIRED", "该操作还没有保存版本，不能关联仿真结果。")
        return result

    @staticmethod
    def _command_scope(command, context):
        return JobSubmission.command_scope(command, context)

    def execution_proposal(self, command):
        return self.proposal_workflow.create_execution(command)

    def decide(self, proposal_id, decision, *, policy=None):
        return self.proposal_workflow.decide(proposal_id, decision, policy=policy)

    def _complete_native_engineering(self, payload, approved_id, result):
        return self.native_completion.complete(payload, approved_id, result)

    def _complete_live_engineering(self, payload, approved_id, result):
        return self.native_completion.complete_live(payload, approved_id, result)

    def _candidate_diff(self, project_id, base_version_id, payload):
        return self.previews.candidate_diff(project_id, base_version_id, payload)

    @staticmethod
    def _diff_summary(diff):
        return CandidateViews.diff_summary(diff)

    def _with_candidate_diff(self, project_id, base_version_id, payload):
        return self.previews.with_candidate_diff(project_id, base_version_id, payload)

    def proposal_preview(self, proposal_id, *, theme=None):
        return self.previews.proposal_preview(proposal_id, theme=theme)


def sfc_requirement(steps):
    from plc.sfc import linear_requirement
    return linear_requirement(steps)
