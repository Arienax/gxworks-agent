# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Immutable engineering snapshots and explicit context preconditions."""
from __future__ import annotations
import copy
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from agent_runtime.tool_errors import ToolPreconditionError, PROJECT_ACTIONS, SOURCE_ACTIONS
from agent_runtime.tool_policy import (
    SOURCE_TOOL_NAMES,
)


@dataclass(frozen=True)
class ToolContext:
    """Read-only project snapshot used for one agent turn."""

    project: Mapping[str, Any]
    version: Optional[Mapping[str, Any]] = None
    ladder: Optional[Mapping[str, Any]] = None
    program_ir: Optional[Mapping[str, Any]] = None
    fbd_baseline: Optional[bytes] = None
    native_snapshot: Optional[bytes] = None
    st_text: Optional[str] = None
    sfc_graph: Optional[Mapping[str, Any]] = None
    read_revision: str = field(default_factory=lambda: uuid.uuid4().hex)
    inspection: Any = None
    analysis_source: Optional[Mapping[str, Any]] = None
    operation_status: Any = None
    native_session_status: Any = None
    native_session_pause: Any = None
    direct_input: Optional[Mapping[str, Any]] = None
    defer_read: bool = False
    allow_gx3_file_output: bool = False
    allow_gx3_scenario: bool = False
    allow_simulator2_write: bool = False
    allow_live_editor: bool = False
    cancelled: Optional[Callable[[], bool]] = None
    st_declarations: Optional[Sequence[Mapping[str, Any]]] = None
    # Assigned by the host, never derived from model arguments.
    normalization_receipts: Any = None
    receipt_subject: Optional[str] = None
    manual_fact_gap: Optional[Mapping[str, Any]] = None

    @property
    def project_id(self) -> str:
        return str(self.project.get("id") or "")

    @property
    def version_id(self) -> str:
        return str((self.version or {}).get("id") or "")

    @property
    def plc_model(self) -> str:
        version_model = str((self.version or {}).get("plc_model") or "").upper()
        project_model = str(self.project.get("plc_model") or "").upper()
        mode = (self.version or {}).get("target_mode") or self.project.get("target_mode")
        if mode == 'fbd' and '/' in version_model and project_model and '/' not in project_model:
            from gxworks2.project_profiles import native_project_profile
            profile = native_project_profile(project_model)
            if profile is not None and profile == native_project_profile(version_model):
                # Older imported versions recorded the shared native menu.
                # The project's selected concrete member still owns FBD admission.
                return project_model
        return version_model or project_model or 'FX3U'


def build_tool_context(
    project: Mapping[str, Any],
    *,
    version: Optional[Mapping[str, Any]] = None,
    ladder: Optional[Mapping[str, Any]] = None,
    program_ir: Optional[Mapping[str, Any]] = None,
    fbd_baseline: Optional[bytes] = None,
    native_snapshot: Optional[bytes] = None,
    st_text: Optional[str] = None,
    st_declarations: Optional[Sequence[Mapping[str, Any]]] = None,
    sfc_graph: Optional[Mapping[str, Any]] = None,
    read_revision=None,
    inspection=None,
    analysis_source=None,
    operation_status=None,
    native_session_status=None,
    native_session_pause=None,
) -> ToolContext:
    """Copy mutable UI/session state before handing it to a worker thread."""

    if not isinstance(project, Mapping):
        raise TypeError("project must be an object")
    return ToolContext(
        project=copy.deepcopy(dict(project)),
        version=copy.deepcopy(dict(version)) if isinstance(version, Mapping) else None,
        ladder=copy.deepcopy(dict(ladder)) if isinstance(ladder, Mapping) else None,
        program_ir=(
            copy.deepcopy(dict(program_ir))
            if isinstance(program_ir, Mapping)
            else None
        ),
        fbd_baseline=bytes(fbd_baseline) if fbd_baseline is not None else None,
        native_snapshot=bytes(native_snapshot) if native_snapshot is not None else None,
        st_text=st_text,
        st_declarations=copy.deepcopy(st_declarations),
        sfc_graph=copy.deepcopy(dict(sfc_graph)) if isinstance(sfc_graph, Mapping) else None,
        read_revision=read_revision if read_revision is not None else uuid.uuid4().hex,
        inspection=inspection,
        analysis_source=copy.deepcopy(analysis_source),
        operation_status=operation_status,
        native_session_status=native_session_status,
        native_session_pause=native_session_pause,
    )


def resolve_tool_context(definition, context, arguments):
    """Resolve only the context this operation needs, never infer a project."""
    from dataclasses import replace
    context = context or build_tool_context({})
    if arguments.get("source_ref"):
        if definition.name not in SOURCE_TOOL_NAMES or arguments.get("native"):
            raise ToolPreconditionError("PERMISSION_DENIED", "分析快照仅允许程序读取和静态检查。")
        if context.inspection is None:
            raise ToolPreconditionError("STALE_SOURCE_REF", "分析快照不属于当前会话。", next_actions=PROJECT_ACTIONS)
        context = context.inspection.source_context(arguments["source_ref"])
        if arguments.get('data_base64') is not None:
            raise ToolPreconditionError('INVALID_ARGUMENTS', 'source_ref 与上传字节不能混合作为同一次来源。')
        selected = (context.analysis_source or {}).get('program_name')
        if arguments.get('program') is not None and arguments['program'] != selected:
            raise ToolPreconditionError('SOURCE_MISMATCH', 'program 与当前分析快照的所选源码不同，请重新检查该程序。')
    requirement = definition.context_requirement
    if arguments.get('source_ref') and definition.name == 'read_fbd_definition':
        requirement = 'project'
    if (definition.name == "validate_project" and arguments.get("native")) or (
            definition.name in {"create_fbd_candidate", "create_sfc_candidate"}
            and arguments.get("operation") in {"edit", "compile", "create_fb", "create_program", "import_library", "create_structure", "create_st_fb", "edit_st_fb", "edit_global_labels", "create_global_labels", "edit_pou_labels", "configure_project"}):
        requirement = "version"
    if definition.name == 'create_st_candidate':
        operation = arguments.get('operation')
        if operation == 'generate' and context.version_id and 'gxw' in (context.version or {}).get('artifacts', {}):
            raise ToolPreconditionError("ST_EDIT_REQUIRED",
                "当前版本已有 GXW。请读取现有程序和编辑合同，用 edit_st_program 提交正文，"
                "不要重复 generate 或复用保存前的生成回执。",
                next_actions=({"tool": "read_st_project", "arguments": {}},
                              {"tool": "get_generation_context", "arguments": {}}))
        if operation in {'create_st_program', 'edit_st_program', 'edit_st_fb', 'edit_st_function', 'edit_st_source'}:
            requirement = 'version'
    if (definition.name == 'create_fbd_candidate' and arguments.get('operation') == 'create_st_fb'
            and not context.version_id and context.project.get('target_mode') == 'fbd'):
        requirement = 'project'
    if requirement == "none":
        return context
    if requirement == "model":
        context = replace(context, manual_fact_gap=None)
        from plc.target_identity import reference_target_identity
        from knowledge.fact_corpus import model_corpus_status
        supplied = arguments.get("plc_model")
        actual = (context.version or {}).get("plc_model") or context.project.get("plc_model")
        if not (supplied or actual):
            raise ToolPreconditionError("PLC_MODEL_REQUIRED", "手册检索需要明确 CPU 型号。",
                next_actions=({"tool": "search_plc_manual", "required_arguments": ["query", "plc_model"]},))
        normalized = {}
        for key, value in (("supplied", supplied), ("project", actual)):
            if value:
                normalized[key] = reference_target_identity(value)
                if normalized[key] is None:
                    raise ToolPreconditionError("UNKNOWN_PLC_MODEL", f"无法识别手册查询型号 {value}。",
                        details={"plc_model": value, "model_namespace": "manual_reference"},
                        next_actions=({"tool": "search_plc_manual", "required_arguments": ["query", "plc_model"]},))
        if supplied and actual and normalized["supplied"] != normalized["project"]:
            raise ToolPreconditionError("MODEL_MISMATCH", "检索型号与当前工程不一致。", details=normalized)
        model = normalized.get("supplied") or normalized["project"]
        from knowledge.mode import is_references_only
        if is_references_only():
            from knowledge.manual_locator import catalog_status
            status = catalog_status()
            if status['status'] != 'available':
                raise ToolPreconditionError("MANUAL_CATALOG_UNAVAILABLE", "官方手册目录不可用。",
                                            details={"plc_model": model, **status})
        else:
            status = model_corpus_status(model)
            if (status["status"] == "no_facts_for_model" and definition.name == "search_plc_manual"
                    and str(arguments.get('query') or '').strip()):
                from plc.target_identity import gx3_target_identity, is_parameter_only
                if gx3_target_identity(model) and not is_parameter_only(model):
                    context = replace(context, manual_fact_gap=status)
            if status["status"] != "facts_available" and context.manual_fact_gap is None:
                unavailable = status["status"] == "index_unavailable"
                raise ToolPreconditionError("KNOWLEDGE_INDEX_UNAVAILABLE" if unavailable else "KNOWLEDGE_UNAVAILABLE",
                    "知识索引不可用，无法完成手册检索。" if unavailable else f"当前资料未覆盖请求的型号 {model}。",
                    details={**status, "language": arguments.get("language") or (context.version or {}).get("target_mode")
                             or context.project.get("target_mode")})
        return replace(context, project={**context.project, "plc_model": model},
                       version={**context.version, "plc_model": model} if context.version is not None else None)
    if not context.project_id and context.analysis_source is None:
        raise ToolPreconditionError("NO_PROJECT_SELECTED", "未选中 Agent 工程；可先发现原生工程并读取分析快照。",
                                    next_actions=PROJECT_ACTIONS)
    if requirement == "version" and not context.version_id:
        if definition.name in {"create_fbd_candidate", "create_st_candidate", "create_sfc_candidate"}:
            extra = '（如需先建 ST 功能块也可使用 operation="create_st_fb"）' if definition.name == "create_fbd_candidate" else ''
            raise ToolPreconditionError(
                "NO_PROGRAM_SOURCE",
                f'此操作需要已保存的工程版本；全新空工程请使用 {definition.name}(operation="generate"){extra}。',
                next_actions=({"tool": definition.name, "arguments": {"operation": "generate"}}, *SOURCE_ACTIONS),
            )
        raise ToolPreconditionError("NO_PROGRAM_SOURCE", "此操作需要已保存的工程版本。", next_actions=SOURCE_ACTIONS)
    if requirement == "program" and not any((context.program_ir, context.ladder, context.native_snapshot,
                                             context.fbd_baseline, context.st_text, context.analysis_source)):
        # Program-info queries report absence as state, rather than an error.
        if definition.name != "get_current_program_info":
            raise ToolPreconditionError("NO_PROGRAM_SOURCE", "当前工程没有可分析的程序来源。", next_actions=SOURCE_ACTIONS)
    source_reads = {'get_current_program_info', 'read_network', 'read_fbd_project', 'read_st_project',
                    'read_sfc_project', 'read_fbd_definition'}
    if ((context.analysis_source or {}).get('target_mode') in {'fbd', 'sfc'}
            and context.native_snapshot is not None):
        source_reads |= {'validate_current_program', 'validate_project', 'get_diagnostics'}
    if context.analysis_source and context.program_ir is None and context.st_text is None and definition.name not in source_reads:
        raise ToolPreconditionError("SOURCE_NOT_PARSEABLE", "快照保留原始指令，但不能进行完整静态检查。",
            next_actions=({"tool": "get_current_program_info", "arguments": {"source_ref": arguments.get("source_ref")}},),
            details={"analysis_source": {key: copy.deepcopy(value) for key, value in context.analysis_source.items()
                                         if key != "raw_networks"}})
    return context


def _require_program_ir(context: ToolContext) -> Mapping[str, Any]:
    if not isinstance(context.program_ir, Mapping):
        raise ValueError("当前没有可供 PLC Core 读取的程序 IR。")
    return context.program_ir


def _decision_receipt_id(context: ToolContext):
    if context.project.get("confirmed_spec"):
        return context.project.get("confirmed_decision_receipt_id")
    # The same binding as _confirmed_spec: a historical version must never
    # acquire the current project's newer decision merely because it lacks one.
    if (context.version or {}).get("confirmed_spec_snapshot"):
        handoff = (context.version or {}).get("generation_handoff") or {}
        return handoff.get("decision_receipt_id") if isinstance(handoff, Mapping) else None
    return context.project.get("confirmed_decision_receipt_id")


def _confirmed_spec(context: ToolContext):
    if context.version and ("confirmed_spec_snapshot" in context.version or "_spec_document" in context.project):
        return context.version.get("confirmed_spec_snapshot")
    return context.project.get("confirmed_spec")


def _generation_spec(context: ToolContext):
    """Edits use current requirements; inspection still describes the selected version."""
    if "confirmed_spec" in context.project or "_spec_document" in context.project:
        return context.project.get("confirmed_spec")
    return _confirmed_spec(context)


def _ladder_user_facts(context: ToolContext):
    """Facts bound by the host, or recorded with the source being edited."""
    if isinstance(facts := (context.direct_input or {}).get('facts'), Mapping):
        return facts
    spec = _generation_spec(context)
    if spec is not None:
        return spec
    handoff = (context.version or {}).get('generation_handoff') or {}
    facts = handoff.get('direct_user_facts')
    return facts if isinstance(facts, Mapping) else None


def _require_generation_plan(context: ToolContext, arguments, *, generation_handoff=None):
    """Keep managed first-generation drafts out of candidate implementation.

    Existing saved sources retain their maintenance path. Embedders without a
    specification document keep their original read-only candidate contract.
    """
    document = context.project.get('_spec_document')
    if not isinstance(document, Mapping) or context.version_id or _generation_spec(context):
        return
    if (not document.get('differences') and arguments.get('workflow') is None
            and (generation_handoff or {}).get('mode') != 'plan_review'):
        return  # A new empty document retains the public direct-generation path.
    if arguments.get('workflow') == 'direct_generation' or (
            arguments.get('workflow') is None and isinstance(generation_handoff, Mapping)
            and generation_handoff.get('mode') == 'direct_generation'):
        return
    raise ToolPreconditionError('SPEC_CONFIRMATION_REQUIRED',
        '新工程方案尚未确认，请先读取并局部更新规格，展示方案后由用户明确确认。'
        '只有用户明确要求直接生成时才选择 workflow=direct_generation。',
        next_actions=({'tool': 'get_project_spec'}, {'tool': 'update_project_spec',
            'required_arguments': ['changes', 'expected_revision']}, {'tool': 'confirm_project_spec',
            'required_arguments': ['expected_revision', 'user_confirmed']}))
