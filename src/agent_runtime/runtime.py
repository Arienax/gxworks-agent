# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Shared deterministic tool boundary for desktop and external agents."""

from __future__ import annotations

import copy
import json
from typing import Any, List, Mapping, Protocol

from agent_runtime.messages import ToolCall, ToolResult
from agent_runtime.tool_policy import (
    BUS_MOTION_TOOLS, GX2_REQUEST_TOOLS, GX3_FILE_TOOL_NAMES, GX3_TOOL_NAMES, LIVE_EDITOR_TOOL_NAMES,
    SIMULATOR2_WRITE_TOOLS,
)
from shared.i18n import tr
from shared.public_results import public_result_field


class ToolRuntime(Protocol):
    def list_tools(self, context: Any = None) -> List[Mapping[str, Any]]: ...

    def invoke(self, tool_call: ToolCall, context: Any) -> ToolResult: ...


def _public_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        if value.get('mode') == 'live':
            from application.live_engineering import is_live_engineering_receipt, live_engineering_summary
            if is_live_engineering_receipt(value):
                return live_engineering_summary(value)
        from application.capability_context import public_discovery
        return {
            key: public_discovery(item) if key == "capability_discovery" else _public_value(item)
            for key, item in value.items()
            if public_result_field(key)
        }
    if isinstance(value, (list, tuple)):
        return [_public_value(item) for item in value]
    return copy.deepcopy(value)


_DEBUG_TOOLS = frozenset({
    'get_diagnostics', 'validate_current_program', 'validate_project',
    'get_operation_status',
    'compare_native_compiled_code', 'get_simulator_trace',
    'read_native_device_assignments', 'locate_native_code_steps',
})


def _model_tool_value(name, value):
    from shared.model_context import model_review_view
    from application.read_delivery import PreparedReadEnvelope
    if name in {"read_official_manual_pages", "gxworks_read_context_unit"}:
        # This tool returns an explicit public publication and its page data.
        return _public_value(value)
    if name in (*GX3_TOOL_NAMES, *LIVE_EDITOR_TOOL_NAMES, *BUS_MOTION_TOOLS, *SIMULATOR2_WRITE_TOOLS):
        # These application views already project and size only source evidence.
        # Here sources and source_id refer to the supplied program, not citations.
        # Simulator verification_status is an execution result, not citation metadata.
        return _public_value(value)
    projected = _model_tool_document(name, value)
    # The measured paged document was projected before pagination. Preserve
    # its transport type and do not change the object table after delivery.
    if isinstance(projected, PreparedReadEnvelope) or name in {
            'get_project_spec', 'update_project_spec', 'confirm_project_spec'}:
        return projected
    if name == "get_native_engineering_session":
        from application.live_engineering import is_live_engineering_receipt
        # The public live status receipt is already projected by its owner.
        # An unverified operation capability is part of the runtime contract.
        if is_live_engineering_receipt(projected.get("data")):
            return projected
    reviewed = model_review_view(projected)
    if name in {"get_diagnostics", "validate_project", "validate_current_program"}:
        # Missing installation facts are an operational result. Preserve the
        # public status and count even when knowledge review labels are hidden.
        source = projected.get("data", projected)
        target = reviewed.get("data", reviewed)
        if isinstance(source, Mapping) and source.get("motion_diagnostics") and isinstance(target, dict):
            if source.get("status") == "unverified":
                target["status"] = "unverified"
            if "unverified" in source.get("counts", {}):
                target["counts"]["unverified"] = source["counts"]["unverified"]
    if name == "read_st_project" and isinstance(value, Mapping) and isinstance(reviewed, dict):
        # This snapshot has a scalar outcome, not the debug compilation report.
        source = value.get("data", value)
        target = reviewed.get("data", reviewed)
        if (isinstance(source, Mapping) and isinstance(target, dict)
                and source.get("compilation") in ("passed", "not_run")):
            target["compilation"] = source["compilation"]
    if name == "get_operation_status":
        # An unmet delivery requirement is a real operation result. The generic
        # review filter drops *_status=unverified from knowledge descriptions.
        delivery = (projected.get("data") or {}).get("engineering_delivery")
        if delivery:
            reviewed["data"]["engineering_delivery"] = delivery
    return reviewed


def _model_tool_document(name, value):
    from application.read_delivery import PAGED_READ_TOOLS, PreparedReadEnvelope
    if (name in PAGED_READ_TOOLS and isinstance(value, PreparedReadEnvelope)
            and value.get('tool') == name):
        # Produced only by the registry after the ordinary public projection.
        # A second generic projection would corrupt engineering map keys in
        # the object table and invalidate the measured final envelope.
        return copy.deepcopy(value)
    public = _public_value(value)
    if name in {"get_project_spec", "update_project_spec", "confirm_project_spec"}:
        # Specification fields are engineering content, including user parameter names.
        return public
    # Selection belongs to the registered tool owner, never to a payload flag.
    document = {"get_current_program_info": "program", "read_network": "program",
                "get_diagnostics": "diagnostics", "read_sfc_project": "source_snapshot",
                "read_fbd_project": "source_snapshot", "read_fbd_definition": "source_snapshot",
                "create_fbd_candidate": "source_snapshot", "create_sfc_candidate": "source_snapshot",
                "get_generation_context": "generation_context",
                "get_fbd_catalog": "catalog"}.get(name)
    enveloped = isinstance(value, Mapping) and value.get("tool") == name and "data" in value
    if name in {'create_program_candidate', 'patch_program'}:
        data = public.get('data') if enveloped else public
        if isinstance(data, dict) and isinstance(data.get('diagnostics'), Mapping):
            from plc.scan_diagnostics import scan_warnings
            # The generation model can act on confirmed violations. Keep
            # configuration questions in the saved report and read-only tools.
            errors = [row for row in data['diagnostics'].get('motion_diagnostics', [])
                      if row['severity'] == 'error']
            if errors:
                data['motion_diagnostics'] = errors
            warnings = scan_warnings(data['diagnostics'].get('findings') or ())
            if warnings['total_count']:
                data['scan_warnings'] = warnings
    if document:
        from shared.engineering_documents import project_document
        source = value["data"] if enveloped else value
        projected_document = project_document(source, kind=document, field_allowed=public_result_field)
        if enveloped:
            public["data"] = projected_document
        else:
            public = projected_document
    # Search owns its explicit debug switch. Deterministic debug tools retain
    # their reports, while ordinary engineering tools omit attached audits.
    if name in _DEBUG_TOOLS or name == 'search_plc_manual':
        return public
    from shared.model_context import technical_value
    projected = technical_value(public)
    if document:
        from shared.engineering_documents import restore_document_data
        if enveloped:
            projected["data"] = restore_document_data(projected["data"], public["data"],
                kind=document, project_metadata=technical_value)
        else:
            projected = restore_document_data(projected, public, kind=document, project_metadata=technical_value)
    def live_receipts(original, current):
        if isinstance(original, Mapping) and original.get('mode') == 'live':
            # Live step verification and native diagnostics are operational
            # receipts, already bounded by their application projection.
            from application.live_engineering import is_live_engineering_receipt, live_engineering_summary
            if is_live_engineering_receipt(original):
                return live_engineering_summary(original)
        if isinstance(current, Mapping) and isinstance(original, Mapping):
            restored = {key: live_receipts(original[key], item) if key in original else item
                        for key, item in current.items()}
            if (isinstance(original.get('delivery'), Mapping)
                    and original['delivery'].get('preferred_format') == 'gxw'
                    and isinstance(original.get('validation'), Mapping)):
                # File delivery outcomes are operational results, not attached
                # knowledge-review labels. Keep the bounded compilation result.
                restored['validation'] = {key: original['validation'][key] for key in (
                    'asc_export', 'asc_import', 'gx_compile', 'native_save', 'cold_reopen', 'public_check',
                    'native_counts', 'native_summary', 'task_path', 'execution_type',
                    'native_compile_message', 'native_compile_reason', 'native_phase') if key in original['validation']}
                reuse = original['validation'].get('fbd_reuse')
                if name == 'create_fbd_candidate' and isinstance(reuse, Mapping):
                    restored['validation']['fbd_reuse'] = copy.deepcopy(reuse)
                findings = original['validation'].get('native_compile_findings')
                if isinstance(findings, list):
                    fields = ('code', 'category', 'severity', 'native_severity', 'native_row', 'device', 'occurrences', 'steps',
                              'rung_ids', 'message', 'fixable', 'source_name', 'suggested_fix')
                    restored['validation']['native_compile_findings'] = [
                        {key: row[key] for key in fields if key in row}
                        for row in findings[:32] if isinstance(row, Mapping)]
            return restored
        if isinstance(current, list) and isinstance(original, (list, tuple)):
            return [live_receipts(before, after) for before, after in zip(original, current)]
        return current
    return live_receipts(public, projected)


def public_tool_result_data(result: ToolResult) -> Mapping[str, Any]:
    """Return the untruncated public projection, never UI-only candidate data.

    ``ToolResult.data`` deliberately retains private fields for the desktop's
    confirmation flow. Transport adapters must use this projection instead.
    """

    public = _model_tool_value(result.name, result.data)
    if (result.name not in GX2_REQUEST_TOOLS and result.name not in GX3_FILE_TOOL_NAMES
            or not isinstance(result.data, Mapping) or result.name != result.data.get('tool')):
        return public
    data = result.data.get('data')
    if isinstance(data, Mapping) and isinstance(data.get('normalization'), Mapping):
        from application.normalization_receipts import project_normalization, public_normalization
        # These are operation records, not knowledge-review annotations.
        public['data']['normalization'] = public_normalization(data['normalization'])
        if not result.is_error:
            return project_normalization(result.data, public)
    return public


class InProcessToolRuntime:
    """Adapt the existing deterministic registry to the ToolRuntime contract."""

    def __init__(self, registry: Any):
        self.registry = registry

    def list_tools(self, context: Any = None) -> List[Mapping[str, Any]]:
        del context
        return self.registry.schemas()

    def invoke(self, tool_call: ToolCall, context: Any) -> ToolResult:
        receipts = getattr(context, 'normalization_receipts', None)
        if receipts is not None and tool_call.name == 'gxworks_read_context_unit':
            from application.context_units import restore_detail
            envelope = restore_detail(tool_call.arguments, lambda args: receipts.restore(
                args, subject=context.receipt_subject, project_id=context.project_id,
                version_id=context.version_id, inspection=context.inspection))
        else:
            envelope = self.registry.call(
                tool_call.name,
                tool_call.arguments,
                context,
                **({'defer_read': True} if tool_call.defer_read else {}),
            )
            if (receipts is not None and isinstance(envelope.get('data'), Mapping)
                    and envelope['data'].get('normalization')):
                from agent_runtime.tool_registry import ToolRegistry
                from application.normalization_receipts import bind_normalization
                envelope = bind_normalization(receipts, envelope, subject=context.receipt_subject,
                    project_id=context.project_id, base_version_id=context.version_id,
                    operation_id=tool_call.id, arguments=ToolRegistry._decode_arguments(tool_call.arguments),
                    inspection=context.inspection)
        public = public_tool_result_data(ToolResult(tool_call.id, tool_call.name, '', envelope,
                                                   is_error=not bool(envelope.get('ok'))))
        return ToolResult(
            call_id=tool_call.id,
            name=tool_call.name,
            content=json.dumps(
                public,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            data=envelope,
            is_error=not bool(envelope.get("ok")),
        )


class ReadOnlyToolRuntime:
    """Enforce the question tool set during discovery and invocation."""

    def __init__(self, runtime: ToolRuntime):
        from agent_runtime.plc_tools import READ_ONLY_TOOL_NAMES
        self.runtime = runtime
        self.allowed_names = READ_ONLY_TOOL_NAMES

    def list_tools(self, context: Any = None) -> List[Mapping[str, Any]]:
        schemas = [copy.deepcopy(schema) for schema in self.runtime.list_tools(context)
                   if schema.get("function", {}).get("name") in self.allowed_names]
        for schema in schemas:
            if schema['function']['name'] == 'validate_project':
                schema['function']['description'] = '通过 PLC Core 校验当前 PLC IR 与梯形图。'
                schema['function']['parameters'] = {
                    'type': 'object', 'properties': {key: value for key, value in
                        schema['function']['parameters'].get('properties', {}).items() if key == 'source_ref'},
                    'additionalProperties': False}
        return schemas

    def invoke(self, tool_call: ToolCall, context: Any) -> ToolResult:
        from agent_runtime.plc_tools import ToolRegistry
        native_check = False
        if tool_call.name == 'validate_project':
            try:
                arguments = ToolRegistry._decode_arguments(tool_call.arguments)
                native_check = arguments.get('native', False) is not False or 'program' in arguments
            except ValueError:
                native_check = True
        if tool_call.name in self.allowed_names and not native_check:
            result = self.runtime.invoke(tool_call, context)
            # A read-only tool must not smuggle an engineering proposal through
            # a custom runtime, even when its name is permitted.
            if not (result.data.get("data") or {}).get("pending_action"):
                return result
        envelope = {"ok": False, "tool": tool_call.name, "error": {
            "code": "READ_ONLY_TOOL",
            "message": str(tr("工程问答只允许查询；请切换到创建程序或修改程序。")),
        }}
        return ToolResult(tool_call.id, tool_call.name,
                          json.dumps(envelope, ensure_ascii=False), envelope, is_error=True)


def build_default_tool_runtime(*, receipt_store=None) -> InProcessToolRuntime:
    from agent_runtime.plc_tools import build_default_tool_registry

    return InProcessToolRuntime(build_default_tool_registry(receipt_store=receipt_store))


__all__ = [
    "InProcessToolRuntime",
    "ReadOnlyToolRuntime",
    "ToolRuntime",
    "build_default_tool_runtime",
    "public_tool_result_data",
]
