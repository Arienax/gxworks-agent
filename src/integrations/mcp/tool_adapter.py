# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Translate schemas/calls/results without implementing any PLC operations."""

from __future__ import annotations

import copy
import json
import logging
import uuid
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

from agent_runtime.messages import ToolCall, ToolResult
from agent_runtime.plc_tools import FORBIDDEN_TOOL_NAMES, SAFE_TOOL_NAMES
from agent_runtime.runtime import ToolRuntime, public_tool_result_data
from agent_runtime.tool_policy import (
    GX3_AUTHORING_TOOL_NAMES, GX3_INSPECTION_TOOL_NAMES, LIVE_EDITOR_READ_TOOL_NAMES,
    LIVE_EDITOR_WRITE_TOOL_NAMES, LOCAL_TOOL_NAMES, READ_ONLY_TOOL_NAMES, SIMULATOR2_WRITE_TOOLS,
)
from application.context_units import ContextUnits, RESTORE_TOOL, detail_action, restore_tool_schema
from application.generation_receipts import DETAIL_REF, NormalizationReceipts
from application.offline_project import PROTECTION_ERRORS

from .context_provider import ToolContextProvider
from agent_runtime.inspection_tools import output_schema


# Keep the existing per-tool MCP action hints for project validation and compilation.
# Session and context reads are provided by the adapter outside the PLC registry.
MCP_READ_ONLY_TOOL_NAMES = (READ_ONLY_TOOL_NAMES - {"validate_project", "compile_project"}) | {
    RESTORE_TOOL, *LIVE_EDITOR_READ_TOOL_NAMES, "list_projects", "get_project_artifacts", "get_generation_context",
}


def _sdk_field(model, snake_case, camel_case):
    for field in (snake_case, camel_case):
        if field in model.model_fields:
            return field
    raise TypeError(f'{model.__name__} has no supported field for {snake_case}')


def mcp_tool(schema, *, read_budget_tokens=None):
    function = schema["function"]
    name = function["name"]
    description = function.get("description", "")
    parameters = copy.deepcopy(dict(function["parameters"]))
    from application.read_delivery import PAGED_READ_TOOLS
    if read_budget_tokens is not None and name in {*PAGED_READ_TOOLS, RESTORE_TOOL}:
        parameters["properties"].pop("read_budget_tokens", None)
        description = description.split(" 默认直接读取 data.document")[0]
        description += " 宿主负责交付预算和正文组装。默认直接读取完整结果。"
    schemas = {
        _sdk_field(Tool, 'input_schema', 'inputSchema'): parameters,
        _sdk_field(Tool, 'output_schema', 'outputSchema'):
            None if name in {"search_plc_manual", "get_generation_context", "get_fbd_catalog",
                             "get_design_context", RESTORE_TOOL, *LIVE_EDITOR_READ_TOOL_NAMES}
            else output_schema(name),
    }
    return Tool(name=name, description=description, **schemas,
                annotations={"readOnlyHint": name in MCP_READ_ONLY_TOOL_NAMES,
                    **({"openWorldHint": True} if name == "read_official_manual_pages" else {}),
                    "destructiveHint": name in {
                        "export_project_review", "import_current_program_to_gxworks2", "execute_native_engineering",
                        *LIVE_EDITOR_WRITE_TOOL_NAMES, *SIMULATOR2_WRITE_TOOLS}})


logger = logging.getLogger(__name__)
compact_route = ContextVar('gxworks_compact_route', default=False)


def _receipt_actions(public):
    """Route receipt actions before serializing and measuring the final MCP result."""
    data = public.get('data') if isinstance(public, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get('next_actions'), list):
        return []
    for index, action in enumerate(data['next_actions']):
        if not isinstance(action, dict) or action.get('tool') != RESTORE_TOOL:
            continue
        args = action.get('arguments')
        ref = args.get('id') if isinstance(args, dict) else None
        if isinstance(ref, str) and DETAIL_REF.fullmatch(ref):
            # A receipt or page has a single continuation. On overflow keep
            # just that bounded read action, never the original payload.
            routed = detail_action(ref, compact=compact_route.get())
            data['next_actions'][index] = routed
            return [routed]
    return []


def _read_result(public, *, is_error=False):
    from shared.project_info import MCP_SERVER_INFO
    return CallToolResult(
        content=[TextContent(type='text', text=json.dumps(public, ensure_ascii=False, separators=(',', ':')))],
        is_error=is_error, meta={'io.modelcontextprotocol/serverInfo': copy.deepcopy(MCP_SERVER_INFO)})


def _read_result_fits(public, response=None):
    from application.read_delivery import read_limits, serialized_size
    wire = (response if response is not None else _read_result(public)).model_dump(by_alias=True, exclude_none=True)
    size = serialized_size(wire)
    tokens, byte_limit = read_limits(public)
    return size['estimated_tokens'] <= tokens and size['utf8_bytes'] <= byte_limit


def to_mcp_result(result: ToolResult, *, context=None, available_tools=None, read_units=None) -> CallToolResult:
    public = public_tool_result_data(result)
    if available_tools is not None:
        def available_action(action):
            return isinstance(action, dict) and (
                action.get("tool") in available_tools
                or (result.name == "read_gx3_simulator_devices" and action.get("tool") == "compile_gx3_project"
                    and action.get("mode") == "local")
            )

        def filter_actions(value):
            if isinstance(value, dict):
                return {key: [action for action in item if available_action(action)]
                        if key == "next_actions" and isinstance(item, list) else filter_actions(item)
                        for key, item in value.items()}
            if isinstance(value, list):
                return [filter_actions(item) for item in value]
            return value
        public = filter_actions(public)
    receipt_actions = _receipt_actions(public)
    from application.read_delivery import PAGED_READ_TOOLS
    if (read_units is not None and result.name in PAGED_READ_TOOLS and not result.is_error
            and 'conversation_unit_ids' not in (public.get('data') or {})):
        public = read_units.project(public, fits=_read_result_fits)
    if result.name in PAGED_READ_TOOLS or result.name == RESTORE_TOOL or result.name in LIVE_EDITOR_READ_TOOL_NAMES:
        # Model hosts consume one JSON text body. Measure the actual serialized
        # MCP wrapper, including escaping, before returning the complete body.
        response = _read_result(public, is_error=result.is_error)
        if not _read_result_fits(public, response):
            failure = {'ok': False, 'tool': result.name, 'error': {
                'code': 'READ_OBJECT_TOO_LARGE', 'message': '最终 MCP 返回超过读取上限；未截断对象。'}}
            return CallToolResult(content=[TextContent(type='text', text=json.dumps(failure, ensure_ascii=False))], is_error=True)
        return response
    text = (
        json.dumps(public, ensure_ascii=False, separators=(",", ":"))
        if result.data
        else result.content
    )
    audit = {"call_id": result.call_id, "tool": result.name}
    if context is not None:
        audit.update(project_id=context.project_id, version_id=context.version_id)
    response = CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=public if result.data else None,
        is_error=result.is_error,
        meta={"gxworks": audit},
    )
    if result.name in GX3_AUTHORING_TOOL_NAMES and len(text.encode("utf-8")) >= 8000:
        return _error(ToolCall(result.call_id, result.name, {}), "GX3_RESULT_TOO_LARGE",
                      "GX3 回执达到 8,000 B。写入可能已完成，请先核对原操作和输出，勿自动重写。",
                      next_actions=receipt_actions)
    if result.name in GX3_INSPECTION_TOOL_NAMES and len(
        response.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
    ) >= 16000:
        return _error(ToolCall(result.call_id, result.name, {}), "GX3_RESULT_TOO_LARGE",
                      "GX3 回执超出 16 KB。可缩小查询范围或选择其他来源。")
    return response


def _error(call: ToolCall, code: str, message: str, *, next_actions=None) -> CallToolResult:
    data = {
        "ok": False,
        "tool": call.name,
        "error": {"code": code, "message": message, "next_actions": next_actions or []},
    }
    return to_mcp_result(ToolResult(call.id, call.name, "", data, is_error=True))


def restore_context_units(units, call, read_budget_tokens=None, *, detail_reader=None):
    from agent_runtime.tool_errors import ToolPreconditionError
    from agent_runtime.tool_registry import ToolRegistry
    try:
        args = ToolRegistry._decode_arguments(call.arguments)
        if read_budget_tokens is not None:
            args = {**args, 'read_budget_tokens': read_budget_tokens}
        data = units.restore(args, hosted=read_budget_tokens is not None, detail_reader=detail_reader)
        if read_budget_tokens is not None and not _read_result_fits(data):
            return _error(call, 'HOST_CONTEXT_TOO_LARGE', '完整资料超过宿主交付容量。可按具体缺项查询。')
    except ToolPreconditionError as error:
        data = {'ok': False, 'tool': call.name, 'error': error.payload()}
    except ValueError as error:
        return _error(call, 'INVALID_ARGUMENTS', str(error))
    return to_mcp_result(ToolResult(call.id, call.name, '', data, is_error=not data['ok']))


def invoke_host_read(call, invoke, read_budget_tokens, *, read_units=None, finish_read=None, render=None):
    """Deliver a page or an assembled read. Publish only after rendering the actual host response."""
    from application.read_delivery import (MAX_RESOLVED_BYTES, MAX_RESOLVED_TOKENS, PAGED_READ_TOOLS,
                                           REVIEWED_READ_TOOLS, collect_host_read)
    def deliver(result):
        return render(result) if render is not None else result

    args = {} if call.arguments in (None, "") else call.arguments
    hosted = (read_budget_tokens is not None and isinstance(args, dict)
              and not args.get("cursor") and args.get("read_format") != "paged")
    if call.name not in PAGED_READ_TOOLS or (not hosted and render is None):
        return deliver(invoke(call))

    deferred = finish_read is not None and call.name in REVIEWED_READ_TOOLS
    if hosted:
        request = {**args, "read_format": "resolved",
                   "read_budget_tokens": max(read_budget_tokens, MAX_RESOLVED_TOKENS)}
        envelope = collect_host_read(call.name, request, call.id,
            lambda read_id, args: invoke(ToolCall(read_id, call.name, args, defer_read=deferred)).data)
        if not envelope.get("ok"):
            if (envelope.get("error") or {}).get("code") in {"READ_BUDGET_TOO_SMALL", "READ_OBJECT_TOO_LARGE"}:
                return deliver(_host_overflow(call))
            return deliver(ToolResult(call.id, call.name, "", envelope, is_error=True))
        envelope['data']['delivery']['limits'] = {'estimated_tokens': read_budget_tokens,
            'utf8_bytes': max(MAX_RESOLVED_BYTES, read_budget_tokens * 8)}
        result = ToolResult(call.id, call.name, "", envelope)
    else:
        result = invoke(replace(call, defer_read=deferred))
        if result.is_error:
            return deliver(result)
        envelope = result.data

    delivery = envelope['data']['delivery']
    response = None

    def accept(value):
        nonlocal response
        # Optional conversation IDs can make the projection larger than the
        # original page. Try the undecorated page only if this estimate fails.
        if (hosted or value is not envelope) and not _read_result_fits(value):
            return False
        response = deliver(replace(result, data=value))
        if response.is_error:
            return False
        if deferred and delivery['complete'] and not finish_read(call.name, delivery['document_id'], True):
            raise ValueError('Host could not register complete read delivery.')
        return True

    # project() remembers facts only when its callback accepts them. Return
    # that very response, without a second serialization after publication.
    try:
        if read_units is not None and 'conversation_unit_ids' not in envelope['data']:
            read_units.project(envelope, fits=accept)
        if response is None:
            accept(envelope)
    finally:
        # resume() has already advanced the cursor. A failed serialization
        # must not let the caller skip the page that never reached the host.
        if deferred and (response is None or response.is_error):
            finish_read(call.name, delivery['document_id'], False)
    return response if response is not None else deliver(_host_overflow(call))


def _host_overflow(call):
    return ToolResult(call.id, call.name, "", {"ok": False, "tool": call.name, "error": {
        "code": "HOST_CONTEXT_TOO_LARGE",
        "message": "完整资料超过宿主交付容量。可按具体缺项查询；完整交付需宿主提供足够容量。",
    }}, is_error=True)


class MCPToolAdapter:
    def __init__(self, runtime: ToolRuntime, context_provider: ToolContextProvider, *, read_budget_tokens=None):
        self.runtime = runtime
        self.context_provider = context_provider
        self.read_units = ContextUnits()
        self.receipts = NormalizationReceipts(None)
        self.receipt_subject = 'standalone:' + uuid.uuid4().hex
        self.read_budget_tokens = read_budget_tokens
        from application.program_inspection import ProgramInspectionService
        self.inspection = ProgramInspectionService()

    def list_tools(self, *, read_budget_tokens=None) -> list[Tool]:
        budget = self.read_budget_tokens if read_budget_tokens is None else read_budget_tokens
        tools = []
        for schema in self.runtime.list_tools():
            function = schema["function"]
            name = function["name"]
            if name not in SAFE_TOOL_NAMES or name in FORBIDDEN_TOOL_NAMES or name in LOCAL_TOOL_NAMES:
                continue
            tools.append(mcp_tool(schema, read_budget_tokens=budget))
        return [*tools, mcp_tool(restore_tool_schema(), read_budget_tokens=budget)]

    def call_tool(self, name: str, arguments: Any, call_id: str, *, read_budget_tokens=None) -> CallToolResult:
        budget = self.read_budget_tokens if read_budget_tokens is None else read_budget_tokens
        call = ToolCall(id=call_id, name=name, arguments=arguments)
        if name == RESTORE_TOOL:
            def read_detail(args):
                context = getattr(self.context_provider, 'get_model_context', self.context_provider.get_context)()
                return self.receipts.restore(args, subject=self.receipt_subject, project_id=context.project_id,
                                             version_id=context.version_id, inspection=self.inspection)
            return restore_context_units(self.read_units, call, budget, detail_reader=read_detail)
        if name not in {tool.name for tool in self.list_tools()}:
            return _error(call, "UNKNOWN_TOOL", "Tool is not in the runtime's safe tool list.")
        from agent_runtime.plc_tools import DISCOVERY_TOOL_NAMES, ToolRegistry, build_tool_context
        try:
            decoded = ToolRegistry._decode_arguments(arguments)
        except ValueError as error:
            return _error(call, "INVALID_ARGUMENTS", str(error))
        try:
            independent = name in DISCOVERY_TOOL_NAMES - {"get_current_project"} or bool(decoded.get("source_ref"))
            definition = self.runtime.registry._tools[name]
            get_context = (getattr(self.context_provider, 'get_model_context', self.context_provider.get_context)
                           if definition.context_requirement == 'model' else self.context_provider.get_context)
            context = build_tool_context({}) if independent else get_context()
            context = replace(context, inspection=self.inspection, normalization_receipts=self.receipts,
                              receipt_subject=self.receipt_subject)
        except PROTECTION_ERRORS as error:
            return _error(call, error.code, str(error))
        except Exception:
            logger.exception("Unable to load context for call_id=%s tool=%s", call_id, name)
            return _error(
                call, "CONTEXT_UNAVAILABLE",
                "Unable to load the configured project/version; check server logs.",
            )
        try:
            def finish_read(tool, document_id, accepted):
                return self.runtime.registry._read_delivery.finish_host_read(
                    tool, document_id, context.project_id, accepted=accepted)

            translated = invoke_host_read(ToolCall(call_id, name, decoded),
                lambda request: self.runtime.invoke(request, context), budget,
                read_units=self.read_units, finish_read=finish_read,
                render=lambda result: to_mcp_result(result, context=context,
                    available_tools={tool.name for tool in self.list_tools()}))
        except Exception:
            logger.exception("Runtime failed for call_id=%s tool=%s", call_id, name)
            return _error(call, "TOOL_FAILED", "Tool execution failed; check server logs.")
        logger.info(
            "call_id=%s tool=%s project_id=%s version_id=%s is_error=%s",
            call_id, name, context.project_id, context.version_id, translated.is_error,
        )
        return translated
