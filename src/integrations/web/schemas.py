# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Explicit HTTP commands; candidates and credentials never occur in read DTOs."""
from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from .program_contracts import DeclarationEdit


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCreate(Command):
    name: str = Field(min_length=1, max_length=160)
    plc_model: str = Field(default="FX3U", max_length=96)
    target_mode: Literal["ladder", "st", "fbd", "sfc"] = "ladder"
    native_project_type: Literal["simple", "structured", "parameter"] | None = None
    use_labels: bool | None = None


class ProjectUpdate(Command):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    plc_model: str | None = Field(default=None, max_length=96)
    target_mode: Literal["ladder", "st", "fbd", "sfc"] | None = None
    native_project_type: Literal["simple", "structured", "parameter"] | None = None
    use_labels: bool | None = None
    effort: Literal["low", "medium", "high"] | None = None  # deprecated, ignored


class ActivateVersion(Command):
    version_id: str
    expected_active_version_id: str | None


class SpecIORowEdit(Command):
    row: dict[str, Any] | None = None
    address: str | None = None


class SpecPresentation(Command):
    spec: dict[str, Any]


class SpecUpdate(Command):
    spec: dict[str, Any]
    expected_hash: str | None


class SpecDocumentChange(Command):
    section: str = Field(min_length=1)
    id: str | None = None
    value: Any = None
    remove: bool = False


class SpecDocumentUpdate(Command):
    changes: list[SpecDocumentChange]
    expected_revision: str


class SpecDocumentConfirm(Command):
    expected_revision: str
    version_id: str | None = None


class ChangeScope(Command):
    network_ids: list[str] | None = Field(default=None, min_length=1, max_length=4096)
    addresses: list[str] | None = Field(default=None, min_length=1, max_length=4096)


class JobCreate(Command):
    kind: Literal["analysis", "generation", "direct_generation", "agent", "review", "test_plan", "debug_plan", "gx_read", "gx_inspect"]
    project_id: str
    version_id: str | None = None
    conversation_id: str | None = Field(default=None, min_length=1, max_length=128)
    start_conversation: bool = False
    program: str | None = Field(default=None, min_length=1, max_length=512)
    clarification_job_id: str | None = None
    clarification_answers: dict[str, str] | None = None
    request_id: str = Field(min_length=1, max_length=128)
    text: str = Field(default="", max_length=64000)
    response_language: Literal["zh-CN", "en", "ja"] = "zh-CN"
    analysis_mode: Literal["direct", "design"] = "direct"
    generation_action: Literal["edit", "regenerate"] | None = None
    attachment_ids: list[str] = Field(default_factory=list, max_length=12)
    run_id: str | None = None
    deep: bool = True
    change_scope: ChangeScope | None = None


class GenerationRepair(Command):
    request_id: str = Field(min_length=1, max_length=128)


class ProposalDecision(Command):
    decision: Literal["accept", "reject"]


class ExecutionProposal(Command):
    action: Literal["gx_import", "simulation", "debug", "native_engineering"]
    project_id: str
    version_id: str
    plan_id: str | None = None
    plan: dict[str, Any] | None = None
    request_id: str = Field(min_length=1, max_length=128)
    project_path: str | None = Field(default=None, min_length=1, max_length=4096,
        description="CSV 导入时当前 GX Works2 打开的 .gxw 完整绝对路径；标题被截断或只有文件名时须提供并核对文件占用，不会打开或切换工程。")
    manual_backup_acknowledged: bool = Field(default=False, strict=True, deprecated=True,
        description="Legacy CSV-send acknowledgement. All CSV imports now back up the existing GXW file automatically; this field does not change backup or execution approval.")


class AgentCall(Command):
    project_id: str
    version_id: str | None = None
    name: str = Field(max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    call_id: str = Field(min_length=1, max_length=128)
    change_scope: ChangeScope | None = None


class AgentReadDelivery(Command):
    project_id: str
    tool: Literal["get_generation_context", "search_plc_manual", "get_design_context"]
    document_id: str = Field(pattern=r"^read-[a-f0-9]{32}$")
    accepted: bool = Field(strict=True)


class ModelProfileUpdate(Command):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    name: str | None = Field(default=None, min_length=1, max_length=256)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)
    contract: dict[str, Any] | None = None
    user_settings: dict[str, Any] | None = None
    capability_overrides: dict[str, Any] | None = None


class ModelProfileCreate(Command):
    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    name: str = Field(min_length=1, max_length=256)
    model: str = Field(min_length=1, max_length=256)
    base_url: str = Field(min_length=1, max_length=2048)
    contract: dict[str, Any] = Field(default_factory=dict)
    user_settings: dict[str, Any] = Field(default_factory=dict)
    capability_overrides: dict[str, Any] = Field(default_factory=dict)
    api_key: str | None = Field(default=None, min_length=1, max_length=8192)


class ModelDiscoveryRequest(Command):
    profile: ModelProfileCreate
    mode: Literal["list", "quick", "resolve", "deep"] = "resolve"
    refresh: bool = Field(default=False, strict=True)


class ModelVerificationRequest(Command):
    profile: ModelProfileCreate
    target: str = Field(min_length=1, max_length=64)
    kind: Literal["parameter", "capability", "chat"]
    value: Any = None
    consent: bool = Field(default=False, strict=True)


class ModelRequestPreview(Command):
    profile: ModelProfileCreate
    scenario: Literal["text", "tools", "structured"]


class ModelKeyUpdate(Command):
    api_key: str = Field(min_length=1, max_length=8192)


class ModelConnectionTest(Command):
    profile: ModelProfileUpdate | None = None
    api_key: str | None = Field(default=None, min_length=1, max_length=8192)


class ApprovalSettingsUpdate(Command):
    mode: Literal["ask", "auto", "full"]
    expected_revision: int = Field(ge=0)
    confirm_full_access: bool = False


class SettingsUpdate(Command):
    language: Literal["zh-CN", "en", "ja"] | None = None
    active_profile_id: str | None = None
    profile: ModelProfileUpdate | None = None
    api_key: str | None = Field(default=None, min_length=1, max_length=8192)


class AttachmentUpload(Command):
    filename: str = Field(min_length=1, max_length=255)
    data_base64: str = Field(max_length=42 * 1024 * 1024)


class GXWInspectionCommand(Command):
    workspace_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    data_base64: str = Field(min_length=1, max_length=42 * 1024 * 1024)
    filename: str | None = Field(default=None, max_length=255)
    program: str | None = Field(default=None, min_length=1, max_length=255)


class GXWImportCommand(GXWInspectionCommand):
    request_id: str = Field(min_length=1, max_length=128)
    project_id: str | None = None
    version_id: str | None = None


class FBDReuseConstraint(Command):
    fb_type: str = Field(min_length=1, max_length=255)
    minimum_instances: int = Field(strict=True, ge=2, le=256)
    protection_contacts: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(default_factory=list, max_length=256)
    standard_timers: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(default_factory=list, max_length=256)
    outputs: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(default_factory=list, max_length=256)


class FBDProposal(Command):
    operation: Literal["generate", "edit", "import", "convert", "create_fb", "create_program", "import_library", "create_structure", "create_st_fb", "edit_st_fb", "edit_st_function", "edit_st_source", "edit_global_labels", "create_global_labels", "edit_pou_labels", "configure_project", "remove_empty_program", "compile"]
    native_save: bool | None = Field(default=None, strict=True)
    save_policy: Literal['draft', 'checked'] | None = None
    options: dict[str, Any] | None = None
    project_id: str
    version_id: str | None = None
    request_id: str = Field(min_length=1, max_length=128)
    model: dict[str, Any] | None = None
    reuse_constraints: list[FBDReuseConstraint] | None = Field(default=None, max_length=32)
    data_base64: str | None = Field(default=None, max_length=42 * 1024 * 1024)
    program: str | None = Field(default=None, max_length=255)
    source_name: str | None = Field(default=None, min_length=1, max_length=255)
    library_name: str | None = Field(default=None, min_length=1, max_length=255)
    st_text: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    members: list[dict[str, str]] | None = Field(default=None, max_length=8192)
    declarations: list[dict[str, Any]] | None = Field(default=None, max_length=8192)
    remove_declarations: list[str] | None = Field(default=None, max_length=8192)
    return_type: str | None = Field(default=None, min_length=1, max_length=255)
    device_comments: dict[str, str | None] | None = None
    comment_table: str | None = Field(default=None, max_length=512)
    resource: str | None = Field(default=None, min_length=1, max_length=255)
    task: str | None = Field(default=None, min_length=1, max_length=255)
    scope_mode: Literal['existing_task', 'new_task', 'new_resource'] | None = None


class SourceOperand(Command):
    text: str = Field(min_length=1, max_length=1024)
    token_codes: list[str] = Field(min_length=1, max_length=16)


class SourceInstruction(Command):
    op: str = Field(min_length=1, max_length=255)
    args: list[str | SourceOperand] = Field(max_length=8192)


class ExpectedSourceInstruction(SourceInstruction):
    raw_hex: str | None = Field(default=None, max_length=16 * 1024 * 1024)


class SourceTextRecord(Command):
    kind: Literal['statement', 'note']
    text: str = Field(max_length=4 * 1024 * 1024)


class ExpectedSourceTextRecord(SourceTextRecord):
    raw_hex: str | None = Field(default=None, max_length=16 * 1024 * 1024)


class SourceEndBoundary(Command):
    kind: Literal['end_boundary']


class SourceInstructionEdit(Command):
    operation: Literal['replace', 'insert_before', 'delete', 'move_before']
    record_index: int = Field(strict=True, ge=0)
    expected: ExpectedSourceInstruction | ExpectedSourceTextRecord | SourceEndBoundary
    instructions: list[SourceInstruction | SourceTextRecord] = Field(default_factory=list, max_length=8192)
    target_record_index: int | None = Field(default=None, strict=True, ge=0)


class SFCActionRegistration(Command):
    qualifier: int = Field(strict=True, ge=0, le=0xffffffff,
        description='Stored action qualifier. Core reports unverified qualifier semantics separately from source writeback.')
    zoom: str = Field(min_length=1, max_length=255)


class SFCChildEdit(Command):
    kind: Literal['zoom', 'transition', 'action']
    name: str = Field(min_length=1, max_length=255)
    operation: Literal['create', 'edit', 'replace', 'delete', 'rename', 'renumber', 'move_before'] | None = None
    records_hex: str | None = Field(default=None, max_length=16 * 1024 * 1024)
    instructions: list[SourceInstruction | SourceTextRecord] | None = Field(default=None, max_length=8192)
    instruction_edits: list[SourceInstructionEdit] | None = Field(default=None, max_length=8192)
    number: int | None = Field(default=None, strict=True, ge=0, le=65535)
    new_number: int | None = Field(default=None, strict=True, ge=0, le=65535)
    new_name: str | None = Field(default=None, min_length=1, max_length=255)
    target_name: str | None = Field(default=None, min_length=1, max_length=255)
    registrations: list[SFCActionRegistration] | None = Field(default=None, max_length=8192)


class SFCGraphEdit(Command):
    step_reference: int = Field(strict=True, ge=0, le=65535)
    action_number: int = Field(strict=True, ge=0, le=65535)


class SFCJumpEdit(Command):
    kind: Literal['jump']
    x: int | None = Field(default=None, strict=True, ge=0, le=65535)
    y: int | None = Field(default=None, strict=True, ge=0, le=65535)
    source_offset: int | None = Field(default=None, strict=True, ge=0)
    before_step_reference: int = Field(strict=True, ge=0, le=65535)
    target_step_reference: int = Field(strict=True, ge=0, le=65535)


class SFCNodeSymbol(Command):
    kind: Literal['initial_step', 'step', 'transition', 'jump']
    x: int = Field(strict=True, ge=0, le=32767)
    y: int = Field(strict=True, ge=0, le=32767)
    number: int = Field(strict=True, ge=0, le=32767)
    action_number: int | None = Field(default=None, strict=True, ge=0, le=32767)


class SFCEndSymbol(Command):
    kind: Literal['end']
    x: int = Field(strict=True, ge=0, le=32767)
    y: int = Field(strict=True, ge=0, le=32767)


class SFCLineSymbol(Command):
    kind: Literal['line']
    x: int = Field(strict=True, ge=0, le=32767)
    start: int = Field(strict=True, ge=0, le=32767)
    end: int = Field(strict=True, ge=0, le=32767)


class SFCBranchSymbol(Command):
    kind: Literal['parallel_branch', 'parallel_coupling', 'selective_branch', 'selective_coupling']
    start: int = Field(strict=True, ge=0, le=32767)
    end: int = Field(strict=True, ge=0, le=32767)
    y: int = Field(strict=True, ge=0, le=32767)


class SFCRebuildEdit(Command):
    kind: Literal['rebuild']
    symbols: list[SFCNodeSymbol | SFCEndSymbol | SFCLineSymbol | SFCBranchSymbol] = Field(min_length=1, max_length=8192)


class SFCStepSwap(Command):
    kind: Literal['swap_steps']
    left_step_reference: int = Field(strict=True, ge=0, le=32767)
    right_step_reference: int = Field(strict=True, ge=0, le=32767)


class SFCRenumberPair(Command):
    before: int = Field(strict=True, ge=0, le=32767)
    after: int = Field(strict=True, ge=0, le=32767)


class SFCRenumberEdit(Command):
    kind: Literal['renumber']
    steps: list[SFCRenumberPair] | None = Field(default=None, min_length=1, max_length=8192)
    transitions: list[SFCRenumberPair] | None = Field(default=None, min_length=1, max_length=8192)
    actions: list[SFCRenumberPair] | None = Field(default=None, min_length=1, max_length=8192)


class SFCProposal(Command):
    operation: Literal['import', 'edit']
    save_policy: Literal['draft', 'checked'] | None = None
    project_id: str
    version_id: str | None = None
    request_id: str = Field(min_length=1, max_length=128)
    data_base64: str | None = Field(default=None, max_length=42 * 1024 * 1024)
    program: str | None = Field(default=None, min_length=1, max_length=255)
    child_edits: list[SFCChildEdit] | None = Field(default=None, min_length=1, max_length=8192)
    graph_edits: list[SFCGraphEdit | SFCJumpEdit | SFCRebuildEdit | SFCStepSwap | SFCRenumberEdit] | None = Field(default=None, min_length=1, max_length=8192)
    declaration_edits: dict[str, DeclarationEdit] | None = None
    device_comments: dict[str, str | None] | None = None
    comment_table: str | None = Field(default=None, max_length=512)


class SFCPreview(Command):
    project_id: str
    version_id: str
    program: str | None = Field(default=None, min_length=1, max_length=255)
    child_edits: list[SFCChildEdit] | None = Field(default=None, min_length=1, max_length=8192)
    graph_edits: list[SFCGraphEdit | SFCJumpEdit | SFCRebuildEdit | SFCStepSwap | SFCRenumberEdit] | None = Field(default=None, min_length=1, max_length=8192)
    declaration_edits: dict[str, DeclarationEdit] | None = None
    save_policy: Literal['draft', 'checked'] | None = None


class GXWLadderEdit(Command):
    operation: Literal['edit'] = 'edit'
    instruction_edits: list[SourceInstructionEdit] = Field(max_length=8192)


class GXWLadderCall(Command):
    instance: str = Field(min_length=1, max_length=255)
    arguments: dict[str, str]


class GXWLadderFBCreate(Command):
    operation: Literal['create_ladder_fb']
    name: str = Field(min_length=1, max_length=255)
    declarations: list[dict[str, Any]] = Field(max_length=8192)
    instructions: list[SourceInstruction] = Field(default_factory=list, max_length=8192)
    calls: list[GXWLadderCall] = Field(default_factory=list, max_length=256)


class GXWLadderFBWire(GXWLadderCall):
    operation: Literal['wire_ladder_fb']
    name: str = Field(min_length=1, max_length=255)
    before_record_index: int = Field(ge=0, strict=True)


class GXWLadderFBRewire(GXWLadderCall):
    operation: Literal['rewire_ladder_fb']
    name: str = Field(min_length=1, max_length=255)
    start_record_index: int = Field(ge=0, strict=True)
    expected_arguments: dict[str, str]


class GXWSTEdit(Command):
    operation: Literal['edit', 'edit_st_source', 'edit_st_program', 'edit_st_fb', 'edit_st_function'] = 'edit'
    st_text: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    declarations: list[dict[str, Any]] | None = Field(default=None, max_length=8192)
    return_type: str | None = Field(default=None, min_length=1, max_length=255)


class GXWFBDEdit(Command):
    operation: Literal['edit'] = 'edit'
    model: dict[str, Any]


class GXWSFCEdit(Command):
    operation: Literal['edit'] = 'edit'
    child_edits: list[SFCChildEdit] | None = Field(default=None, min_length=1, max_length=8192)
    graph_edits: list[SFCGraphEdit | SFCJumpEdit | SFCRebuildEdit | SFCStepSwap | SFCRenumberEdit] | None = Field(default=None, min_length=1, max_length=8192)


class GXWSourceEdit(Command):
    source_name: str = Field(min_length=1, max_length=512)
    command: GXWLadderEdit | GXWLadderFBCreate | GXWLadderFBWire | GXWLadderFBRewire | GXWSTEdit | GXWFBDEdit | GXWSFCEdit


class GXWEditCommand(Command):
    project_id: str
    version_id: str
    request_id: str = Field(min_length=1, max_length=128)
    program: str | None = Field(default=None, min_length=1, max_length=512)
    edits: list[GXWSourceEdit] = Field(default_factory=list, max_length=8192)
    declaration_edits: dict[str, DeclarationEdit] | None = None
    device_comments: dict[str, str | None] | None = None
    comment_table: str | None = Field(default=None, max_length=512)
    save_policy: Literal['draft', 'checked'] = 'draft'
    summary: str = Field(default='编辑 GXW 工程', max_length=512)


class SFCStep(Command):
    name: str = Field(min_length=1, max_length=100)
    action: str = Field(max_length=1000)
    transition: str = Field(default="", max_length=1000)


class SFCInput(Command):
    steps: list[SFCStep] = Field(min_length=1, max_length=100)


class MCPIntegrationCommand(Command):
    project_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class WorkspaceSelection(Command):
    """A fully qualified workspace directory chosen in the browser."""

    path: str = Field(min_length=1, max_length=4096)


class WorkspaceDirectoryCreate(Command):
    parent: str = Field(min_length=1, max_length=4096)
    name: str = Field(min_length=1, max_length=255)
