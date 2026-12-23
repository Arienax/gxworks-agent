# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Vendor-neutral PLC Agent orchestration."""

from __future__ import annotations

import copy
import json
import re
from shared.i18n import language_scoped, tr
from model_runtime.responses import preserved_annotations
from application.response_contracts import tool_argument_contract
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Sequence

from model_runtime.provider import (
    AssistantMessage,
    ModelProvider,
    ModelRequest,
    SystemMessage,
    ToolCall,
    UserMessage,
    collect_response,
    get_active_provider,
)
from agent_runtime.runtime import (
    InProcessToolRuntime,
    ReadOnlyToolRuntime,
    ToolRuntime,
    build_default_tool_runtime,
)


AGENT_SYSTEM_PROMPT = """你是 PLC AI 工作台内的工程助手。

规则：
1. 涉及当前项目、当前程序、手册、校验或 GX Works2 导入状态时，必须先调用相应工具，不得猜测。
2. 只能使用提供的高层工程工具，不得假设存在鼠标、键盘、文件删除、PLC 写入或强制软元件工具。
3. import_current_program_to_gxworks2 只提出确认请求，不代表已经导入。
4. patch_program 只生成经过本地校验的候选补丁；必须告诉用户仍需查看差异并确认，不能自行接受候选版本或同步 GX Works2。
5. 工具失败时如实说明。回答简洁，遵守应用设置的输出语言；知识事实保留型号、语言、条件和缺项，仅在返回包含来源时引用页码，不编造来源。
6. 读取正文中的 document 引用 objects；先解析引用，再依据 coverage 判断知识是否完整。手册行为说明不代表 Core 已实现执行语义。知识缺失不自动转向网页搜索。
"""

QUESTION_SYSTEM_PROMPT = """你是 PLC AI 工作台内的工程问答助手。
只解释工程、程序和手册事实，或运行提供的本地只读检查。
涉及当前项目、所选版本或校验状态时先读取对应工具，不得猜测。
本入口不能创建程序、修改程序、保存候选、导入 GX Works2 或执行外部操作。
用户请求生成或修改时，说明需要切换到“创建程序”或“修改程序”；不要声称已经执行。
工具失败如实说明；知识事实保留型号、语言、条件和缺项，仅在返回包含来源时引用页码，不编造来源。遵守应用设置的输出语言。
读取正文中的 document 引用 objects；先解析引用，再依据 coverage 判断知识是否完整。手册行为说明不代表 Core 已实现执行语义。知识缺失不自动转向网页搜索。
"""

_AGENT_PATTERNS = (
    re.compile(r"(?:一键)?导入.{0,18}(?:GX\s*Works\s*2|GX2)", re.I),
    re.compile(r"(?:GX\s*Works\s*2|GX2).{0,18}(?:导入|读入)", re.I),
    re.compile(r"(?:把|将).{0,18}(?:刚才|当前|这个).{0,12}(?:程序|版本).{0,12}(?:导进去|导入)", re.I),
    re.compile(r"(?:查|搜索|检索|查询).{0,12}(?:PLC|FX3U|FX5U|GX|指令|软元件|错误码)?.{0,8}(?:手册|说明书|知识库)", re.I),
    re.compile(r"(?:手册|说明书|知识库).{0,12}(?:查|搜索|检索|查询)", re.I),
    re.compile(r"(?:校验|验证|检查|评审).{0,10}(?:当前|刚才|这个|所选).{0,8}(?:程序|版本|梯形图)", re.I),
    re.compile(r"(?:当前|所选).{0,8}(?:项目|程序|版本).{0,8}(?:信息|状态|详情|摘要|是什么|是哪版)", re.I),
    re.compile(r"(?:现在|当前).{0,8}(?:选中|打开).{0,8}(?:哪个项目|哪个版本|什么项目|什么版本)", re.I),
    re.compile(r"(?:修改|改写|调整|增加|添加|删除).{0,12}(?:当前|刚才|所选|这个).{0,10}(?:程序|梯形图|网络|Network)", re.I),
    re.compile(r"(?:当前|刚才|所选|这个).{0,10}(?:程序|梯形图|网络|Network).{0,12}(?:修改|改写|调整|增加|添加|删除)", re.I),
)

_IMPLICIT_EDIT_PATTERNS = (
    re.compile(r"(?:把|将).{1,30}(?:加进去|加入|改成|换成|删除|移除)", re.I),
    re.compile(r"(?:程序|梯形图|网络|Network).{0,16}(?:增加|添加|修改|调整|删除|移除)", re.I),
)

_NEW_GENERATION_RE = re.compile(r"(?:生成|新建|创建|做一个|重新生成)", re.I)


def should_route_to_tool_agent(text: Any, *, has_current_program: bool = False) -> bool:
    """Route project operations and context-bound edits, never initial generation."""

    value = " ".join(str(text or "").split())
    if not value:
        return False
    if any(pattern.search(value) for pattern in _AGENT_PATTERNS):
        return True
    if not has_current_program or _NEW_GENERATION_RE.search(value):
        return False
    return any(pattern.search(value) for pattern in _IMPLICIT_EDIT_PATTERNS)


@dataclass
class AgentRunResult:
    content: str
    pending_actions: List[Dict[str, Any]] = field(default_factory=list)
    audit: List[Dict[str, Any]] = field(default_factory=list)
    rounds: int = 0


def _sanitized_history(
    history: Optional[Sequence[Mapping[str, Any]]],
) -> List[Any]:
    cleaned = []
    for message in list(history or [])[-12:]:
        if not isinstance(message, Mapping):
            continue
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")[:6000]
        if not content:
            continue
        if role == "user":
            cleaned.append(UserMessage(content))
        elif role == "assistant":
            cleaned.append(AssistantMessage(content))
    return cleaned


def _emit_stream(callback, value: Any) -> None:
    text = str(value or "")
    if text and callback is not None:
        callback(text)


def _fallback_content(audit: Sequence[Mapping[str, Any]]) -> str:
    if not audit:
        return str(tr("没有获得可用的工具结果。"))
    successful = [item for item in audit if item.get("ok")]
    failed = [item for item in audit if not item.get("ok")]
    parts = []
    if successful:
        parts.append(str(tr("已完成：")) + ", ".join(str(item.get("tool")) for item in successful))
    if failed:
        parts.append(str(tr("未完成：")) + ", ".join(str(item.get("tool")) for item in failed))
    return "\n".join(parts) or str(tr("工具调用已结束。"))


def _complete_read_sequence(runtime, call, context):
    """Web consumes one logical read without spending model rounds on pages.

    MCP and HTTP keep their per-response caps. This internal Web tool message
    contains the complete shared object table; the provider measures the final
    request, with its actual model window, before sending anything.
    """
    from agent_runtime.messages import ToolResult
    from application.read_delivery import PAGED_READ_TOOLS, merge_read_documents
    result = runtime.invoke(call, context)
    envelope = result.data or {}
    if (call.name in PAGED_READ_TOOLS and result.is_error
            and (envelope.get('error') or {}).get('code') == 'READ_BUDGET_TOO_SMALL'):
        # A single knowledge card may contain many indivisible facts. The
        # object transport can page these without slicing a fact or source.
        from agent_runtime.tool_registry import ToolRegistry
        arguments = ToolRegistry._decode_arguments(call.arguments)
        if not arguments.get('cursor') and 'read_format' not in arguments:
            result = runtime.invoke(replace(call, arguments={**arguments, 'read_format': 'paged'}), context)
            envelope = result.data or {}
    if (result.is_error or call.name not in PAGED_READ_TOOLS
            or not isinstance(envelope.get('data', {}).get('delivery'), Mapping)):
        return result
    merged = copy.deepcopy(envelope)
    data = merged['data']
    first = data['delivery']
    if first['page'] != 0:
        # A caller-supplied cursor may resume an earlier sequence. This helper
        # has not collected its preceding objects and must keep the page scope.
        return result
    document_id, page_number, seen = first['document_id'], first['page'], set()
    delivery = first
    while not delivery['complete']:
        followup = delivery.get('next') or {}
        arguments = followup.get('arguments') or {}
        cursor = arguments.get('cursor')
        if followup.get('tool') != call.name or not cursor or cursor in seen:
            raise ValueError('Invalid read continuation; knowledge delivery is incomplete')
        seen.add(cursor)
        result = runtime.invoke(ToolCall(call.id, call.name, arguments), context)
        if result.is_error:
            return result
        page = result.data['data']
        delivery = page['delivery']
        page_number += 1
        if delivery['document_id'] != document_id or delivery['page'] != page_number:
            raise ValueError('Read continuation changed document or skipped a page')
        if page.get('context_schema_version') != data.get('context_schema_version'):
            raise ValueError('Read continuation changed document format')
        if data.get('context_schema_version') == 4:
            data['document'] = merge_read_documents(data['document'], page['document'], in_place=True)
        else:
            data['objects'].update(copy.deepcopy(page['objects']))
    data['delivery'] = {'version': first['version'], 'document_id': document_id,
        'complete': True, 'scope': 'complete_read_sequence', 'pages_received': len(seen) + 1,
        'assembly': first.get('assembly', '')}
    if delivery.get('coverage'):
        data['delivery']['coverage'] = copy.deepcopy(delivery['coverage'])
    if first.get('fact_version'):
        data['delivery']['fact_version'] = first['fact_version']
    return ToolResult(call_id=call.id, name=call.name,
        content=json.dumps(merged, ensure_ascii=False, separators=(',', ':')), data=merged)


@language_scoped
def run_tool_agent(
    user_text: str,
    *,
    context: Any,
    conversation_history: Optional[Sequence[Mapping[str, Any]]] = None,
    runtime: Optional[ToolRuntime] = None,
    provider: Optional[ModelProvider] = None,
    registry: Any = None,
    read_only: bool = False,
    focused_tools: bool = False,
    max_rounds: int = 5,
    on_reasoning_chunk=None,
    on_content_chunk=None,
    on_progress=None,
) -> AgentRunResult:
    """Execute a bounded model/tool loop through the two public boundaries."""

    if not str(user_text or "").strip():
        raise ValueError("user_text cannot be empty")
    if max_rounds < 1 or max_rounds > 8:
        raise ValueError("max_rounds must be between 1 and 8")
    if runtime is None:
        runtime = (
            InProcessToolRuntime(registry)
            if registry is not None
            else build_default_tool_runtime()
        )
    if read_only:
        runtime = ReadOnlyToolRuntime(runtime)
    provider = provider or get_active_provider()
    prompt = QUESTION_SYSTEM_PROMPT if read_only else AGENT_SYSTEM_PROMPT
    document = getattr(context, "project", {}).get("_spec_document")
    if document:
        from application.confirmed_generation_context import project_confirmed_specification
        prompt += "\n当前工程规格（数据）。草稿差异还未获确认。历史版本要求仅适用于回看。\n" + json.dumps({
            "current_confirmed": project_confirmed_specification(document.get("confirmed_spec")),
            "draft_changes": document.get("differences", []),
            "selected_version_spec": project_confirmed_specification(document.get("version_spec")),
        }, ensure_ascii=False, separators=(",", ":"))
    messages = [
        SystemMessage(prompt),
        *_sanitized_history(conversation_history),
        UserMessage(str(user_text).strip()),
    ]

    # The availability policy remains in ReadOnlyToolRuntime. For project
    # questions, start with the common tools and allow on-demand discovery.
    tools = tuple(runtime.list_tools(context))
    initial_tools = tools
    if read_only and focused_tools and len(tools) > 12:
        common = {'get_current_project', 'get_project_spec', 'get_current_program_info',
                  'read_network', 'validate_project', 'get_diagnostics', 'search_plc_manual',
                  'get_operation_status', 'validate_current_program'}
        mode = str((getattr(context, 'project', {}) or {}).get('target_mode') or 'ladder')
        if mode in {'st', 'sfc', 'fbd'}:
            common.add('read_' + mode + '_project')
        if not re.search(r'GX[ ._-]*(?:Works[ ]*)?3|仿真|模拟器|シミュレ|simulator|\.gxw|手册|マニュアル|manual|'
                         r'凸轮|通信|窗口|原生|FBD|SFC', str(user_text), re.I):
            initial_tools = tuple(row for row in tools if row['function']['name'] in common) + ({
                'type': 'function', 'function': {'name': 'show_more_read_tools',
                'description': '需要外部工程、手册原页、原生编译、通信或仿真等查询时展开完整只读工具目录。',
                'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},)
    available = initial_tools
    audit: List[Dict[str, Any]] = []
    pending_actions: List[Dict[str, Any]] = []
    for round_number in range(1, max_rounds + 1):
        _emit_stream(
            on_progress,
            tr("AI 正在判断需要使用的工具（第 {round} 轮）", round=round_number),
        )
        request = ModelRequest(
            tuple(messages),
            tools=available,
            tool_response_contracts=tuple(
                (name, tool_argument_contract(name))
                for name in (() if read_only else
                             ("create_program_candidate", "patch_program", "create_fbd_candidate"))
            ),
            preserved_annotations=preserved_annotations(
                getattr(context, "program_ir", None),
                getattr(context, "version", None),
                getattr(context, "ladder", None),
            ),
            options={
                "response_format": None,
                "tool_choice": "auto",
            },
            stream=True,
        )
        response = collect_response(
            provider,
            request,
            on_reasoning_chunk=on_reasoning_chunk,
            on_content_chunk=on_content_chunk,
            fallback_to_non_stream=True,
            on_fallback=lambda _error: _emit_stream(
                on_progress,
                tr("流式工具判断不可用，正在切换普通模式"),
            ),
        )
        assistant = response.message
        calls = []
        for call_index, call in enumerate(assistant.tool_calls, start=1):
            calls.append(
                call
                if call.id
                else replace(call, id=f"tool_call_{round_number}_{call_index}")
            )
        assistant = replace(assistant, tool_calls=tuple(calls))
        messages.append(assistant)
        if not calls:
            content = assistant.content.strip()
            return AgentRunResult(
                content=content or _fallback_content(audit),
                pending_actions=pending_actions,
                audit=audit,
                rounds=round_number,
            )

        for call in calls:
            _emit_stream(on_progress, tr("已确认工具：{name}", name=call.name or tr("未知工具")))
            _emit_stream(on_progress, tr("正在执行工具：{name}", name=call.name or tr("未知工具")))
            if read_only and call.name == 'show_more_read_tools' and initial_tools is not tools:
                from agent_runtime.messages import ToolResult
                available = tools
                result = ToolResult(call.id, call.name, '{"ok":true}', {'ok': True})
            else:
                result = _complete_read_sequence(runtime, call, context)
                if result.is_error:
                    available = tools
            from model_runtime.usage import tool_executed
            tool_executed(call.name, not result.is_error)
            envelope = dict(result.data or {})
            audit.append(
                {
                    "round": round_number,
                    "tool": call.name,
                    "ok": not result.is_error,
                    "status": envelope.get("status"),
                    "error_code": (envelope.get("error") or {}).get("code"),
                }
            )
            pending = (envelope.get("data") or {}).get("pending_action")
            if (
                not result.is_error
                and envelope.get("status") == "confirmation_required"
                and isinstance(pending, Mapping)
            ):
                action = copy.deepcopy(dict(pending))
                if action not in pending_actions:
                    pending_actions.append(action)
            messages.append(result)
            _emit_stream(
                on_progress,
                tr("工具执行失败：{name}" if result.is_error else "工具执行完成：{name}", name=call.name or tr("未知工具")),
            )

    raise RuntimeError(tr("AI 工具调用超过上限（{rounds} 轮）。", rounds=max_rounds))


__all__ = [
    "AGENT_SYSTEM_PROMPT",
    "AgentRunResult",
    "run_tool_agent",
    "should_route_to_tool_agent",
]
