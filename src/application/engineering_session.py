# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Headless engineering sessions using the shared application transactions.

Session tools manage selection and receipts; PLC tools retain their existing
registry, validation, artifact bindings and native execution coordinator.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from agent_runtime.messages import ToolCall, ToolResult
from agent_runtime.plc_tools import (SAFE_TOOL_NAMES, READ_ONLY_TOOL_NAMES, DISCOVERY_TOOL_NAMES,
                                     ToolDefinition, ToolRegistry, build_tool_context)
from agent_runtime.tool_errors import ToolPreconditionError, PROJECT_ACTIONS
from agent_runtime.tool_policy import (CANCELLABLE_LOCAL_TOOLS, GX2_REQUEST_TOOLS, GX3_COMPILE_STATUS_TOOL,
                                       LIVE_EDITOR_TOOL_NAMES, LOCAL_TOOL_NAMES, SIMULATOR2_WRITE_TOOLS)
from agent_runtime.runtime import public_tool_result_data
from application.workbench import WorkbenchService
from application.design_session import DesignSession
from application.engineering_requests import mcp_call_path
from application.instruction_research import new_candidate
from application.workspace import (
    ConflictError, WorkspaceBusyError, WorkspaceWriterLock, atomic_json, canonical_hash, directory_writable,
    default_state_dir, read_json, record_id,
)
from storage.session import default_workspace_dir
from application.offline_project import PROTECTION_ERRORS


SESSION_TOOL_NAMES = (
    "list_projects", "create_project", "select_project", "import_gxw_project",
    "export_project_review",
    "get_project_artifacts", "get_operation_status", "get_design_context", "propose_design_plan", "confirm_design_plan",
)

_SESSION_READS = frozenset({"list_projects", "select_project", "get_project_artifacts", "export_project_review"})
_WRITER_BUSY = ("另一个正在运行的 MCP 进程持有工作区写入锁。可继续只读查询，"
                "写入前请关闭持锁会话或使用独立的 --workspace。")


def default_mcp_workspace() -> Path:
    override = os.environ.get("GXWORKS_MCP_WORKSPACE_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else default_workspace_dir("mcp-workspace")


class _ExternalClientSettings:
    def model_snapshot(self):
        raise RuntimeError("The external MCP client owns model planning; no application model request is available")


class EngineeringSession:
    """A local client owns its selection and one persistent application service.

    Writers share a workspace only after explicit close releases ownership.
    Native work finishes before its worker and writer lock are released.
    Startup consent comes from operator CLI/configuration, not tool arguments.
    """

    def __init__(self, workspace=None, *, project_id=None, version_id=None,
                 state_dir=None, approval_mode=None, confirm_full_access=False):
        if approval_mode == "full" and confirm_full_access is not True:
            raise PermissionError("--approval-mode full requires --confirm-full-access")
        if approval_mode is not None and approval_mode not in {"ask", "auto", "full"}:
            raise ValueError("Unknown approval mode")
        self.workspace = Path(workspace or default_mcp_workspace()).expanduser().resolve()
        state_dir = Path(state_dir or default_state_dir(self.workspace)).expanduser().resolve()
        if state_dir.is_relative_to(self.workspace):
            raise ValueError("Application state must be outside the engineering workspace")
        self.service = WorkbenchService(self.workspace, state_dir, exclusive_workspace=True,
                                        settings=_ExternalClientSettings())
        self.receipt_subject = 'local:' + self.service.gx2_requests.caller_scope
        self.design = DesignSession(self.service, separate_tasks=True)
        self.project_id = record_id(project_id, "project") if project_id else None
        self.version_id = record_id(version_id, "version") if version_id else None
        if self.version_id and not self.project_id:
            raise ValueError("--version requires --project")
        if self.project_id:
            self.service.projects.tool_context(self.project_id, self.version_id, requirement='model')
        self.approval_mode = approval_mode
        self.confirm_full_access = confirm_full_access
        self._consent_initialized = False
        self._call_lock = threading.RLock()
        self.cam_cancelled = threading.Event()
        self._closed = False
        self.registry = self._session_registry()
        self._manual_reads = {}
        self.inspection = self.service.projects.inspection
        from application.gx3_compile_requests import GX3CompileRequests
        self.inspection.gx3_authoring.compile_requests = GX3CompileRequests(self.workspace, state_dir)

    @classmethod
    def attach(cls, service, *, project_id, version_id=None, change_scope=None, program=None, before_write=None,
               design_job_id=None, direct_input=None, receipt_subject='workbench'):
        """Bind host-owned tools to the Web service without creating another workspace."""
        session = cls.__new__(cls)
        session.service = service
        session.receipt_subject = receipt_subject
        session.workspace = service.projects.workspace
        session.project_id = record_id(project_id, 'project')
        session.version_id = record_id(version_id, 'version') if version_id else None
        session.design = DesignSession(service, job_id=design_job_id)
        session.approval_mode = None
        session.confirm_full_access = False
        session._consent_initialized = True
        session._call_lock = threading.RLock()
        session._closed = False
        session._host_owned = True
        session.change_scope = change_scope
        session.program = program
        session.before_write = before_write
        session.direct_input = direct_input
        session.registry = session._session_registry()
        session._manual_reads = {}
        session.inspection = service.projects.inspection
        return session

    def _session_registry(self):
        registry = ToolRegistry()
        if self.service.receipt_store is not None:
            from application.read_delivery import ReadDeliveryStore
            registry._read_delivery = ReadDeliveryStore(receipt_store=self.service.receipt_store)
        definitions = (
            ("list_projects", "List saved PLC projects and this MCP session's explicit selection.", {}, (), self._list_projects),
            ("create_project", "创建并选择 GX Works2 工程。target_mode 默认 ladder。新建 ST 传 target_mode=st，默认结构化工程并启用标签，通常省略 native_project_type 和 use_labels。GX3 用 create_gx3_project。",
             {"name": {"type": "string", "minLength": 1, "maxLength": 200},
              "plc_model": {"type": "string", "minLength": 1, "maxLength": 100,
                            "description": "GX Works2 新建菜单中的 CPU 型号，如 FX1N、L02、Q03UDV。不要追加 CPU 或点数后缀。"},
              "target_mode": {"type": "string", "enum": ["ladder", "st", "fbd", "sfc"]},
              "generation_mode": {"type": "string", "enum": ["design", "direct"],
                                  "description": "Select by specification completeness: use direct for cross-vendor/cross-language program porting or translation, complete logic/step/timing/algorithm specifications, deterministic FB/FUNCTION authoring, or explicit direct requests; use design for open-ended process/machine requirements that benefit from comparing 1-3 approaches before human approval."},
              "native_project_type": {"type": "string", "enum": ["simple", "structured", "parameter"],
                                      "description": "工程类型，非软件名称。ST、FBD 默认 structured，参数专用 CPU 使用 parameter。"},
              "use_labels": {"type": "boolean", "description": "ST 或 structured 必须启用标签，留空自动启用。"}},
             ("name", "plc_model"), self._create_project),
            ("get_design_context", "Start Design with the complete human requirement. To recover a pending task, omit user_requirement; the host selects a unique task or accepts analysis_id or repair_id. Use the context to compare 1-3 approaches before generation. Use Direct for porting or an already complete specification.",
             {"user_requirement": {"type": "string", "minLength": 1}, "instruction_details": {"type": "boolean"},
              "analysis_id": {"type": "string", "minLength": 1}, "repair_id": {"type": "string", "minLength": 1}}, (), self._design_context),
            ("propose_design_plan", "Submit the external model's Web Design analysis JSON, including 1-3 approaches. If repair_required, submit only the listed path/value repairs for that repair_id. Empty arguments recall the draft or repair targets. Resolve required facts with the user before confirmation.",
             {"analysis_id": {"type": "string"}, "analysis": {"type": "object"}, "repair_id": {"type": "string"},
              "repairs": {"type": "array", "items": {"type": "object", "required": ["path", "value"],
                  "properties": {"path": {"type": "string"}, "value": {}}, "additionalProperties": False}}}, (), self._design_proposal),
            ("confirm_design_plan", "Persist the user-approved approach and the user's parameter answers for this exact draft. Follow next_actions to generate from the confirmed specification.",
             {"draft_id": {"type": "string"}, "approach_id": {"type": "string"},
              "parameter_answers": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1},
                                    "description": "Map parameter or open-question IDs from the current review to answers supplied by the user."}},
             ("draft_id", "approach_id"), self._design_confirmation),
            ("select_project", "Select an existing project for this MCP session. Optional version_id pins a saved baseline; it does not activate a version.",
             {"project_id": {"type": "string", "minLength": 1, "maxLength": 128},
              "version_id": {"type": "string", "minLength": 1, "maxLength": 128}},
             ("project_id",), self._select_project),
            ("get_project_artifacts", "按保存回执的 version_id 查看当前工程产物，包括未激活的诊断版本。省略时使用已选版本、活动版本或唯一保存版本。不会切换或激活版本。",
             {"version_id": {"type": "string", "minLength": 1, "maxLength": 128}}, (), self._artifacts),
            ("export_project_review", "导出稳定的 Git 审阅目录。指定 .gxw 或 .gx3 的绝对 path，或使用当前 GX2 项目的保存版本。"
             "可用 base_path 或 base_version_id 比较读写变化并更新与原工程一致的目录。不会改原工程或操作 Git。",
             {**{key: {"type": "string", "minLength": 1, "maxLength": 32767}
                 for key in ("path", "output_dir", "base_path")},
              **{key: {"type": "string", "minLength": 1, "maxLength": 128}
                 for key in ("version_id", "base_version_id")}}, ("output_dir",), self._export_review),
            ('import_gxw_project', 'Import a local GXW path or data_base64 and follow the active version. CPU and source language come from the file. program is required for a multi-program file. project_id/version_id specify the import base. Use select_project with version_id to pin a saved version.',
             {'data_base64': {'type': 'string', 'minLength': 1, 'maxLength': 41943040},
              'path': {'type': 'string', 'minLength': 1, 'maxLength': 32767},
              'filename': {'type': 'string', 'maxLength': 255},
              'program': {'type': 'string', 'minLength': 1, 'maxLength': 512},
              'project_id': {'type': 'string', 'maxLength': 128},
              'version_id': {'type': 'string', 'maxLength': 128},
              'request_id': {'type': 'string', 'maxLength': 128}}, (), self._import_gxw),
        )
        for name, description, properties, required, handler in definitions:
            if name == "export_project_review" and getattr(self, "_host_owned", False):
                continue
            registry.register(ToolDefinition(name, description,
                {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}, handler))
        shared = self.service.projects.runtime.registry._tools['get_operation_status']
        registry.register(replace(shared, handler=self._operation_status))
        return registry

    def list_tools(self, context=None):
        tools = self.service.projects.runtime.list_tools() if getattr(self, '_host_owned', False) else self.service.agent_tools()
        for tool in tools:
            if tool['function']['name'] == 'read_st_project':
                tool['function']['parameters']['properties']['version_id'] = {
                    'type': 'string', 'minLength': 1, 'maxLength': 128,
                    'description': '当前工程保存回执中的版本，可只读查看未激活的 ST 源码。不能与上传或 source_ref 混用。'}
        return self.registry.schemas() + [tool for tool in tools
            if tool['function']['name'] not in self.registry.names
            and not (getattr(self, '_host_owned', False) and tool['function']['name'] in LOCAL_TOOL_NAMES)]

    def check(self):
        """Read-only setup diagnostics; do not create state or inspect credentials."""
        writable = directory_writable(self.workspace)
        state_writable = directory_writable(self.service.state_dir)
        owned = getattr(self.service.lock, "acquired", False)
        status = "owned" if owned else WorkspaceWriterLock.probe(self.workspace)
        warnings = []
        if not writable:
            warnings.append("工作区不存在且无法创建，或目录不可写。请检查 --workspace。")
        if not state_writable:
            warnings.append("状态目录不可写，请检查 --state-dir。")
        if status == "busy":
            warnings.append(_WRITER_BUSY)
        elif status not in {"owned", "available"}:
            warnings.append("工作区锁文件不可用，请检查临时目录的权限和锁文件状态。")
        if not writable and status == "available":
            status = "unwritable"
        return {"ok": not warnings, "mode": "local", "project_id": self.project_id,
                "workspace_exists": self.workspace.is_dir(), "workspace_writable": writable,
                "state_writable": state_writable, "writer_lock_status": status,
                "ready_for_writes": not warnings, "warnings": warnings,
                "tool_count": len(self.list_tools()), "local_autosave": True,
                "approval_mode": self.approval_mode or self.service.approval.read()["mode"]}

    def _require_project(self):
        if not self.project_id:
            raise ToolPreconditionError("NO_PROJECT_SELECTED", "No project selected; discover a native source or select/create an Agent project.",
                                        next_actions=PROJECT_ACTIONS)
        return self.project_id

    def _list_projects(self, _context, _arguments):
        return {"projects": self.service.projects.list_projects(),
                "selected_project_id": self.project_id, "pinned_version_id": self.version_id}

    def _create_project(self, _context, arguments):
        options = dict(arguments)
        mode = options.pop('generation_mode', os.environ.get('GXWORKS_MCP_NEW_PROJECT_MODE', 'direct'))
        try:
            project = self.service.create_project(**{"target_mode": "ladder", **options})
        except ValueError as error:
            from plc.project_capabilities import normalize_project_selection
            actions = []
            try:
                defaults = normalize_project_selection(options["plc_model"], options.get("target_mode", "ladder"))
            except ValueError:
                pass
            else:
                if any(key in options and options[key] != defaults[key] for key in ("native_project_type", "use_labels")):
                    actions.append({"tool": "create_project", "arguments": {**arguments, **defaults}})
            raise ToolPreconditionError("INVALID_ARGUMENTS", str(error), next_actions=actions) from error
        self.project_id, self.version_id = project["id"], None
        result = {"status": "created", "project": project, "selected_project_id": self.project_id}
        if mode == 'design':
            self.design.start(self.project_id)
            result['next_actions'] = [{'tool': 'get_design_context'}]
        elif mode == 'direct':
            result['next_actions'] = [{'tool': 'get_generation_context'}]
        return result

    def _new_design_project(self):
        project_id = self._require_project()
        context = self.service.projects.tool_context(project_id, self.version_id, requirement='model')
        if context.version_id and not getattr(self, '_host_owned', False):
            raise ValueError('Design 新建程序需要尚无程序版本的工程。已有版本请使用当前版本的编辑流程。')
        return project_id

    def _design_context(self, _context, arguments):
        project_id = self._new_design_project()
        if not arguments.get('user_requirement'):
            return self.design.resume_context(project_id, analysis_id=arguments.get('analysis_id'),
                                              repair_id=arguments.get('repair_id'))
        if arguments.get('analysis_id') or arguments.get('repair_id'):
            raise ValueError('新任务传入用户原文，恢复已有任务只需任务引用。')
        return self.design.context(project_id, arguments['user_requirement'],
                                   manual_context=_context if arguments.get('instruction_details') else None,
                                   defer_read=_context.defer_read)

    def finish_host_read(self, tool, document_id, accepted):
        with self._call_lock:
            # Read-only manual lookup doesn't start the workspace writer, even
            # with a selected project. The session and read store still lock it.
            manual = tool == 'search_plc_manual'
            project_id = (self.project_id or '') if manual else self._require_project()
            workspace_lock = (nullcontext() if self.service.lock is None or (manual and not project_id)
                              else self.service.lock.thread_lock)
            with workspace_lock:
                registry = self.registry if tool == 'get_design_context' else self.service.projects.runtime.registry
                store = registry._read_delivery
                if store is None:
                    return False
                completed = store.finish_host_read(tool, document_id, project_id, accepted=accepted)
                if completed is None:
                    return False
                if accepted and tool == 'get_design_context':
                    analysis_id = completed['receipt']
                    self.design.mark_read_complete(project_id, analysis_id, citations=store.design_citations(analysis_id))
                if accepted and manual and project_id:
                    self._manual_reads.setdefault(project_id, set()).add(document_id)
                return True

    def _design_proposal(self, _context, arguments):
        project_id = self._new_design_project()
        citations = {}
        if 'analysis' in arguments or 'repairs' in arguments:
            state, _, _ = self.design._pending(project_id, analysis_id=arguments.get('analysis_id'),
                                               repair_id=arguments.get('repair_id'))
            expected = state['analysis_id']
            if not state.get('read_complete'):
                if self.registry._read_delivery is None:
                    raise ToolPreconditionError('DESIGN_CONTEXT_REQUIRED', '请先读取当前工程的 Design 上下文。',
                                                next_actions=[{'tool': 'get_design_context'}])
                self.registry._read_delivery.check_design_read(expected)
            arguments = dict(arguments)
            arguments.setdefault('analysis_id', expected)
            if 'repairs' in arguments and state.get('repair_id'):
                arguments.setdefault('repair_id', state['repair_id'])
            if not state.get('read_complete'):
                self.design.mark_read_complete(project_id, expected)
            if self.registry._read_delivery is not None:
                citations.update(self.registry._read_delivery.design_citations(expected))
            store = self.service.projects.runtime.registry._read_delivery
            manual_documents = self._manual_reads.get(project_id)
            if store is not None:
                from application.read_delivery import manual_binding
                from plc.specification.fact_citations import referenced_fact_ids
                context = self.service.projects.tool_context(project_id, self.version_id, requirement='model')
                scope = manual_binding(context)
                if manual_documents:
                    citations.update(store.design_citations(manual_scope=scope, manual_documents=manual_documents))
                references = referenced_fact_ids(arguments.get('analysis') or arguments.get('repairs'))
                if 'repairs' in arguments:
                    references.update(referenced_fact_ids((state.get('repair') or {}).get('base')))
                citations.update(store.referenced_citations(project_id, scope, references - citations.keys()))
        return self.design.propose(project_id, arguments, citations=citations)

    def _design_confirmation(self, _context, arguments):
        return self.design.confirm(self._new_design_project(), **arguments)

    def _select_project(self, _context, arguments):
        project_id = record_id(arguments["project_id"], "project")
        version_id = record_id(arguments["version_id"], "version") if arguments.get("version_id") else None
        self.service.projects.tool_context(project_id, version_id, requirement='model')
        self.project_id, self.version_id = project_id, version_id
        return {"status": "selected", "project": self.service.projects.project(project_id),
                "selected_project_id": project_id, "pinned_version_id": version_id}

    def _import_gxw(self, _context, arguments):
        result = self.service.gxw_files.import_project(**arguments)
        # The import base belongs to the transaction. Only an explicit
        # selection (or --version) pins later calls to a historical version.
        self.project_id, self.version_id = result['project_id'], None
        data = {**result, 'selected_project_id': self.project_id, 'pinned_version_id': None}
        if result.get('version_id'):
            saved = self.service.projects.raw_version(self.project_id, result['version_id'])
            data['activation_blocked'] = bool(saved.get('activation_blocked'))
            self._saved_selection(data)
        return data

    def _saved_selection(self, data):
        saved_id = data['version_id']
        pinned = self.version_id is not None and self.version_id != saved_id
        if not (pinned or data['activation_blocked']):
            return
        data['pinned_version_id'] = self.version_id
        if data['activation_blocked']:
            action = {'tool': 'get_project_artifacts', 'arguments': {'version_id': saved_id}}
            message = '该版本未激活。请先查看诊断产物，继续编辑此版本需显式选择。'
        else:
            action = {'tool': 'select_project', 'arguments': {'project_id': self.project_id, 'version_id': saved_id}}
            message = (f'会话仍固定在 {self.version_id}。继续编辑 {saved_id} 请先选择该版本，'
                       '或调用 select_project 仅指定 project_id 以跟随活动版本。')
        data['next_actions'] = [action]
        data['message'] = (data.get('message', '') + ' ' + message).strip()
        if 'continuation' in data:
            data['continuation'] = {**action, 'version_id': saved_id, 'instructions': message,
                                    'pinned_version_id': self.version_id}

    def _export_review(self, _context, arguments):
        from application.project_review import review_path, review_version
        from application.review_export import export_review

        for field in ('path', 'base_path', 'output_dir'):
            if field in arguments and not Path(arguments[field]).is_absolute():
                raise ValueError(f'{field} 必须使用绝对路径。')
        output = Path(arguments['output_dir']).resolve()
        if output.is_relative_to(Path(self.workspace).resolve()):
            raise ValueError('请将审阅目录放在受管工程工作区外。')
        if output.is_relative_to(Path(self.service.state_dir).resolve()):
            raise ValueError('请将审阅目录放在应用状态目录外。')
        before = None
        selected = {}
        try:
            if 'path' in arguments:
                if 'version_id' in arguments or 'base_version_id' in arguments:
                    raise ValueError('文件比较请使用 path 和 base_path，不能混用保存版本。')
                review = review_path(arguments['path'])
                if 'base_path' in arguments:
                    before = review_path(arguments['base_path'])
            else:
                if 'base_path' in arguments:
                    raise ValueError('指定 base_path 时需要 path。')
                project_id = self._require_project()
                projects = self.service.projects
                version_id = arguments.get('version_id') or projects.tool_context(
                    project_id, self.version_id, requirement='model').version_id
                if not version_id:
                    raise ValueError('当前工程没有保存版本。')
                selected = dict(project_id=project_id, version_id=version_id)
                review = review_version(projects, project_id, version_id)
                if 'base_version_id' in arguments:
                    before = review_version(projects, project_id, arguments['base_version_id'])
                    selected['base_version_id'] = arguments['base_version_id']
            return {**selected, **export_review(review, arguments['output_dir'], before=before)}
        except OSError as error:
            raise ToolPreconditionError('REVIEW_IO_ERROR', str(error)) from error

    def _read_version_id(self, arguments, tool):
        project_id = self._require_project()
        project = self.service.projects.raw_project(project_id)
        version_id = arguments.get("version_id") or self.version_id or project.get("active_version_id")
        versions = [row["id"] for row in project["versions"]]
        if not version_id and len(versions) == 1:
            version_id = versions[0]
        if not versions:
            raise ToolPreconditionError("NO_SAVED_VERSION", "当前工程尚未保存版本。")
        if version_id not in versions:
            raise ToolPreconditionError(
                "VERSION_NOT_FOUND" if version_id else "VERSION_REQUIRED",
                "请指定当前工程保存回执中的 version_id。以下为最近保存的版本。",
                next_actions=[{"tool": tool, "arguments": {"version_id": item}}
                              for item in reversed(versions[-5:])])
        return version_id

    def _artifacts(self, _context, arguments):
        return self._version_artifacts(self._require_project(), self._read_version_id(arguments, "get_project_artifacts"))

    def _version_artifacts(self, project_id, version_id):
        from application.engineering_delivery import evaluate_gx2_version
        version = self.service.projects.raw_version(project_id, version_id)
        checks = {}
        if version.get('target_mode') == 'st' and version.get('semantic_validation'):
            from plc.st_feedback import st_check_summary
            checks['st_check'] = st_check_summary(version['semantic_validation'])
        artifacts = self.service.projects.artifacts(project_id, version_id)
        for artifact in artifacts:
            if artifact["available"]:
                artifact["path"] = str(self.service.projects.artifact(project_id, version_id, artifact["id"]))
        return {"project_id": project_id, "version_id": version_id, "artifacts": artifacts,
                "activation_blocked": bool(version.get("activation_blocked")),
                "engineering_delivery": evaluate_gx2_version(self.service.projects, project_id, version),
                "delivery": version.get('delivery'), "validation": version.get('validation'), **checks}

    def _operation_status(self, _context, arguments):
        context = build_tool_context(self.service.projects.raw_project(self._require_project()),
                                     operation_status=self.service.operation_status)
        shared = self.service.projects.runtime.registry._tools['get_operation_status']
        return shared.handler(context, arguments)

    @staticmethod
    def _error(call, code, message):
        envelope = {"ok": False, "tool": call.name, "error": {"code": code, "message": message, "next_actions": []}}
        return ToolResult(call.id, call.name, json.dumps(envelope, ensure_ascii=False), envelope, is_error=True)

    def restore_detail(self, arguments):
        with self._call_lock:
            if self._closed:
                raise ToolPreconditionError('SESSION_CLOSED', 'The engineering session is closed')
            return self.service.restore_normalization(arguments, subject=self.receipt_subject,
                project_id=self.project_id, version_id=self.version_id,
                inspection=None if getattr(self, '_host_owned', False) else self.inspection)

    def _public_result(self, call, envelope):
        if envelope.get('proposal_id') and (envelope.get('data') or {}).get('normalization'):
            envelope = self.service.candidate_receipt(envelope, project_id=self._require_project(),
                                                      subject=self.receipt_subject)
        public = public_tool_result_data(ToolResult(call.id, call.name, "", envelope, is_error=not envelope.get('ok')))
        return ToolResult(call.id, call.name, json.dumps(public, ensure_ascii=False), public, is_error=not bool(public.get("ok")))

    def invoke(self, call: ToolCall, context=None) -> ToolResult:
        if self._closed:
            return self._error(call, 'SESSION_CLOSED', 'The engineering session is closed')
        from application.context_units import RESTORE_TOOL, restore_detail
        if call.name == RESTORE_TOOL:
            return self._public_result(call, restore_detail(call.arguments, self.restore_detail))
        if call.name not in (*SESSION_TOOL_NAMES, *SAFE_TOOL_NAMES):
            return self._error(call, "UNKNOWN_TOOL", "Tool is not in the engineering tool registry")
        if call.name == 'export_project_review' and getattr(self, '_host_owned', False):
            return self._error(call, 'PERMISSION_DENIED', 'Review directory export requires local MCP.')
        try:
            arguments = ToolRegistry._decode_arguments(call.arguments)
            if call.name == 'create_program_candidate':
                from application.candidate_edits import candidate_arguments
                arguments = candidate_arguments(arguments)
            if call.name == 'create_st_candidate' and 'st_code' in arguments:
                if 'st_text' in arguments:
                    raise ValueError('Provide st_text (do not pass both st_text and st_code)')
                arguments['st_text'] = arguments.pop('st_code')
            digest = canonical_hash({"name": call.name, "arguments": arguments,
                                     **({'defer_read': True} if call.defer_read else {})})
        except ValueError as error:
            return self._error(call, "INVALID_ARGUMENTS", str(error))
        try:
            if call.name in {'get_operation_status', 'get_native_engineering_session',
                             'pause_native_engineering_session'}:
                definition = self.service.projects.runtime.registry._tools[call.name]
                try:
                    ToolRegistry._validate_arguments(definition.parameters, arguments)
                except ValueError as error:
                    return self._error(call, 'INVALID_ARGUMENTS', str(error))
                # The in-flight engineering call holds _call_lock while waiting
                # for its real job. These callbacks read caches or set an Event.
                # Capture selection once so a later selection cannot redirect it.
                project_id = self.project_id
                project = self.service.projects.raw_project(project_id) if project_id else {}
                context = build_tool_context(project,
                    operation_status=lambda _project, **query: self.service.operation_status(project_id, **query),
                    native_session_status=lambda _project, session_id=None:
                        self.service.native_session_status(project_id, session_id),
                    native_session_pause=lambda _project, session_id:
                        self.service.native_session_pause(project_id, session_id))
                return self.service.projects.runtime.invoke(call, context)
            # A status read never touches the native adapter or mutable project selection.
            with nullcontext() if call.name == GX3_COMPILE_STATUS_TOOL else self._call_lock:
                if self._closed:
                    return self._error(call, 'SESSION_CLOSED', 'The engineering session is closed')
                if call.name in _SESSION_READS:
                    # Selection is session-local. Review files go to their own
                    # destination. Neither operation changes workspace history.
                    return self._public_result(call, self.registry.call(call.name, arguments, None))
                if (call.name in GX2_REQUEST_TOOLS and "request_key" in arguments
                        and not getattr(self, "_host_owned", False)):
                    key = arguments.pop("request_key")
                    def dispatch(task_id):
                        return self.invoke(replace(call, id=task_id, arguments=arguments)).data
                    envelope = self.service.gx2_requests.submit(key, project_id=self._require_project(),
                        version_id=self.version_id, operation=call.name, arguments=arguments,
                        change_scope=getattr(self, "change_scope", None), program=getattr(self, "program", None),
                        direct_input=getattr(self, "direct_input", None),
                        access="local", invoke=dispatch, before_dispatch=self.service.start)
                    return self._public_result(call, envelope)
                if call.name in {'configure_native_environment', 'save_gxworks2_ui_profile'}:
                    context = replace(build_tool_context({}), inspection=self.inspection)
                    return self.service.projects.runtime.invoke(call, context)
                if call.name in LOCAL_TOOL_NAMES:
                    if getattr(self, '_host_owned', False):
                        return self._error(call, 'PERMISSION_DENIED', 'This operation requires MCP --mode local.')
                    live_editor = call.name in LIVE_EDITOR_TOOL_NAMES
                    context = replace(build_tool_context({}), inspection=self.inspection, allow_live_editor=live_editor,
                                      normalization_receipts=self.service.normalization_receipts,
                                      receipt_subject=self.receipt_subject,
                                      allow_simulator2_write=call.name in SIMULATOR2_WRITE_TOOLS,
                                      cancelled=self.cam_cancelled.is_set if call.name in CANCELLABLE_LOCAL_TOOLS else None,
                                      allow_gx3_file_output=not live_editor, allow_gx3_scenario=not live_editor)
                    return self.service.projects.runtime.invoke(call, context)
                if (self.project_id and not getattr(self, 'host_direct', False)
                        and (call.name == 'get_generation_context' or new_candidate(call.name, arguments))):
                    self.design.guard_generation(self.project_id, arguments, tool_name=call.name)
                # Inspection never initializes a writer, migrates projects, or
                # inherits an execution approval merely to read a source.
                generation_read = (call.name == 'get_generation_context' and self.service.lock is None
                                   and not getattr(self, '_host_owned', False))
                if generation_read:
                    self._require_project()
                if generation_read or (call.name in READ_ONLY_TOOL_NAMES and not arguments.get("native")):
                    version_id = self.version_id
                    if call.name == "read_st_project":
                        if "data_base64" in arguments or "source_ref" in arguments:
                            if "version_id" in arguments:
                                return self._error(call, "INVALID_ARGUMENTS", "version_id 不能与 data_base64 或 source_ref 混用。")
                        elif self.project_id:
                            if "version_id" in arguments:
                                try:
                                    record_id(arguments["version_id"], "version")
                                except ValueError as error:
                                    return self._error(call, "INVALID_ARGUMENTS", str(error))
                            version_id = self._read_version_id(arguments, call.name)
                            arguments.pop("version_id", None)
                            call = replace(call, arguments=arguments)
                    independent = (call.name in DISCOVERY_TOOL_NAMES - {"get_current_project"}
                                   or bool(arguments.get("source_ref")))
                    context = (build_tool_context({}) if independent or not self.project_id else
                               self.service.projects.invocation_context(self.project_id, version_id, call.name))
                    if not independent and getattr(self, 'program', None) and context.native_snapshot is not None:
                        from application.gxw_files import source_context
                        context = source_context(context, self.program)
                    context = replace(context, inspection=self.inspection,
                                      read_revision=self.service.projects.read_revision,
                                      operation_status=self.service.operation_status,
                                      native_session_status=self.service.native_session_status,
                                      native_session_pause=self.service.native_session_pause)
                    if generation_read:
                        # Generation and pagination own their version-bound
                        # receipts. No job recovery, consent or writer is needed.
                        from application.fbd import in_process_artifacts
                        with in_process_artifacts():
                            return self.service.projects.runtime.invoke(call, context)
                    return self.service.projects.runtime.invoke(call, context)
                if call.name in SAFE_TOOL_NAMES:
                    definition = self.service.projects.runtime.registry._tools[call.name]
                    try:
                        ToolRegistry._validate_arguments(definition.parameters, arguments)
                    except ValueError as error:
                        return self._error(call, "INVALID_ARGUMENTS", str(error))
                    self._require_project()
                if not getattr(self, '_host_owned', False):
                    self.service.start()
                if not self._consent_initialized:
                    if self.approval_mode is not None:
                        self.service.update_approval_settings(mode=self.approval_mode,
                            expected_revision=self.service.approval.read()["revision"],
                            confirm_full_access=self.confirm_full_access)
                    self._consent_initialized = True
                path = mcp_call_path(self.service.state_dir, call.id)
                is_cursor_read = bool(arguments.get('cursor'))
                if not is_cursor_read and path.is_file():
                    saved = read_json(path)
                    if saved["input_hash"] != digest:
                        raise ConflictError("MCP call ID was already used with other arguments")
                    envelope = (self.service.saved_read(saved["read_project"], call.id, call.name)
                                if "read_project" in saved else saved["response"])
                elif call.name in SESSION_TOOL_NAMES:
                    with self.service.lock.thread_lock:
                        if getattr(self, 'before_write', None):
                            self.before_write()
                        selected = (self.service.projects.tool_context(self._require_project(), self.version_id, requirement='model')
                                    if call.name == 'get_design_context' else None)
                        if call.defer_read and selected is not None:
                            selected = replace(selected, defer_read=True)
                        envelope = self.registry.call(call.name, arguments, selected, defer_read=call.defer_read)
                        if not is_cursor_read:
                            atomic_json(path, {"input_hash": digest, "response": envelope})
                else:
                    response = self.service.agent_call({"project_id": self._require_project(),
                        "version_id": self.version_id, "name": call.name,
                        "arguments": arguments, "call_id": call.id,
                        **({'defer_read': True} if call.defer_read else {}),
                        **({'change_scope': self.change_scope} if getattr(self, 'change_scope', None) else {}),
                        **({'program': self.program} if getattr(self, 'program', None) else {})},
                        direct_request=True, observe_client=False, before_write=getattr(self, 'before_write', None),
                        **({'direct_input': self.direct_input} if getattr(self, 'direct_input', None) is not None else {}))
                    # Wait only for this operation's real job; retain its worker
                    # and apartment-bound native sessions for the next call.
                    if response.get('execution_job_id'):
                        self.service.jobs.wait(response['execution_job_id'])
                    envelope = self._completed_response(response)
                    if not is_cursor_read:
                        # These immutable read results already have a durable agent record.
                        if call.name in {"get_generation_context", "search_plc_manual"} and envelope.get("ok"):
                            atomic_json(path, {"input_hash": digest, "read_project": self.project_id})
                        else:
                            atomic_json(path, {"input_hash": digest, "response": envelope})
                if not call.defer_read and call.name == 'get_design_context' and envelope.get('ok') and self.design.separate_tasks:
                    delivery = (envelope.get('data') or {}).get('delivery') or {}
                    store = self.registry._read_delivery
                    if store is not None and delivery.get('complete'):
                        analysis_id = store.completed_design(delivery['document_id'])
                        if analysis_id:
                            with self.service.lock.thread_lock:
                                self.design.mark_read_complete(self.project_id, analysis_id,
                                    citations=store.design_citations(analysis_id))
                if not call.defer_read and call.name == 'search_plc_manual' and envelope.get('ok'):
                    delivery = (envelope.get('data') or {}).get('delivery') or {}
                    if delivery.get('complete') and delivery.get('document_id'):
                        self._manual_reads.setdefault(self.project_id, set()).add(delivery['document_id'])
            # JSON replay loses the marker that prevents a second projection
            # from stripping delivery IDs and engineering object keys.
            if call.name in {'get_design_context', 'get_generation_context', 'search_plc_manual'} and envelope.get('ok'):
                from application.read_delivery import PreparedReadEnvelope
                envelope = PreparedReadEnvelope(envelope)
            return self._public_result(call, envelope)
        except WorkspaceBusyError:
            return self._error(call, "WORKSPACE_BUSY", _WRITER_BUSY)
        except ConflictError:
            return self._error(call, "CONFLICT", "The call or saved engineering inputs changed; reload the selected context")
        except ToolPreconditionError as error:
            envelope = {"ok": False, "tool": call.name, "error": error.payload()}
            return ToolResult(call.id, call.name, json.dumps(envelope, ensure_ascii=False), envelope, is_error=True)
        except PermissionError as error:
            return self._error(call, "PERMISSION_DENIED", str(error))
        except KeyError as error:
            return self._error(call, "RESOURCE_NOT_FOUND", str(error))
        except PROTECTION_ERRORS as error:
            return self._error(call, error.code, str(error))
        except ValueError as error:
            return self._error(call, "CONTEXT_UNAVAILABLE", str(error))

    def close(self):
        with self._call_lock:
            if not self._closed:
                self._closed = True
                if not getattr(self, '_host_owned', False):
                    self.service.close()

    shutdown = close

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def _completed_response(self, response):
        envelope = copy.deepcopy(response["data"])
        proposal_id = response.get("proposal_id")
        if not proposal_id:
            return envelope
        proposal = self.service.proposals.get(proposal_id)
        envelope["proposal_id"] = proposal_id
        for key in ('execution_job_id', 'version_id'):
            if response.get(key) is not None:
                envelope[key] = response[key]
        data = envelope.setdefault("data", {})
        data.update(proposal_id=proposal_id, proposal_status=proposal["status"])
        result = proposal.get("result") or {}
        if result.get('version_id') is not None:
            envelope['version_id'] = result['version_id']
        if proposal['action'] in {'spec_update', 'spec_confirm'}:
            envelope['status'] = 'saved' if proposal['status'] == 'accepted' else proposal['status']
            if proposal['status'] == 'accepted':
                data.clear()
                data.update(self.service.project_commands.get_spec_document(self._require_project(), self.version_id))
                data.update(proposal_id=proposal_id, proposal_status='accepted', requires_confirmation=False)
            elif proposal['status'] == 'pending':
                data['message'] = 'Specification change awaits approval in the workbench.'
            else:
                envelope['ok'] = False
            return envelope
        if proposal["action"] == "accept_local" and proposal["status"] == "accepted":
            from application.normalization_receipts import apply_saved_version
            saved = self.service.projects.raw_version(self.project_id, result['version_id'])
            apply_saved_version(envelope, result, saved)
            manifest = self._version_artifacts(self.project_id, result['version_id'])
            data.update(artifacts=manifest["artifacts"], engineering_delivery=manifest["engineering_delivery"])
            if 'st_check' in manifest:
                data['st_check'] = manifest['st_check']
            if saved.get('target_mode') == 'st':
                data["next_actions"] = [{"tool": "get_project_artifacts", "arguments": {"version_id": result["version_id"]}}]
                if 'gxw' in saved.get('artifacts', {}):
                    data['continuation'] = {
                        'version_id': result['version_id'], 'tool': 'get_generation_context', 'arguments': {},
                        'instructions': '修改已有 GXW 时核对选中版本，读取编辑合同，按实际来源用 edit_st_program 等操作。'
                                        '不要重复 generate 或复用生成回执。'}
                elif data['activation_blocked']:
                    data["message"] += (" 本版本没有可编辑的 GXW。环境问题先恢复原生环境，编译错误先修正源码。"
                                        "确认需要重试后，用新 request_key 和 operation=generate 提交完整源码。")
            if saved.get('target_mode') == 'ladder':
                data['continuation'] = {
                    'version_id': result['version_id'],
                    'tool': 'get_generation_context', 'arguments': {},
                    'instructions': 'For a correction, read the saved version edit context with only the change request. '
                                    'Reuse previously read manuals; do not resubmit the original generation receipt. '
                                    'Canonical ladder edits retain compact syntax and accept partial rungs.'}
            self._saved_selection(data)
        elif proposal["status"] == "pending":
            envelope["status"] = "execution_consent_required"
            data["message"] = "This native engineering operation requires operator startup consent: --approval-mode full --confirm-full-access. Submit a new operation call after configuration; existing pending actions are not executed automatically."
        else:
            envelope["status"] = proposal["status"]
            data.update(requires_confirmation=False, execution_result=result)
            data.pop("pending_action", None)
            if proposal["status"] != "accepted":
                envelope["ok"] = False
                envelope["error"] = {"code": proposal.get("error_code") or "EXECUTION_FAILED",
                                     "message": "The native operation did not complete successfully; inspect execution_result."}
        return envelope
