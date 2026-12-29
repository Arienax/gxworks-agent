# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""A fixed MCP surface over the current adapter. It owns no engineering handlers."""
from __future__ import annotations

import json
from functools import lru_cache

from mcp.types import CallToolResult, TextContent, Tool

from agent_runtime.messages import ToolCall
from agent_runtime.tool_discovery import category, effect, next_tools, platform, requirements, search_terms, search_tools
from agent_runtime.tool_policy import FORBIDDEN_TOOL_NAMES, LOCAL_TOOL_NAMES
from agent_runtime.tool_schema import validate_schema

from .tool_adapter import MCP_READ_ONLY_TOOL_NAMES, _error, _sdk_field, compact_route


DISCOVER = "gxworks_discover"
READ = "gxworks_read"
APPLY = "gxworks_apply"
_NAME = {"type": "string", "minLength": 1, "maxLength": 64, "pattern": "[A-Za-z0-9_-]+"}
_SEARCH = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 512,
                  "description": "操作意图、工具名、文件扩展名或 CPU。支持中文、日本語、English。"},
        "name": {**_NAME, "description": "Use name alone for full details. Omit query, platform and all other fields."},
        "platform": {"enum": ["gx2", "gx3"], "type": "string"},
        "category": {"type": "string", "enum": ["project", "program", "generation", "manual", "validation",
                                                 "native", "editor", "delivery", "simulation", "motion"]},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 12,
                  "description": "Defaults to 2 search results or 5 entries when browsing a category."},
    },
    "anyOf": [{"required": ["query"]}, {"required": ["name"]}, {"required": ["category"]}],
    "dependentSchemas": {"name": {"maxProperties": 1}},
}
_INVOKE = {"type": "object", "additionalProperties": False, "required": ["name", "arguments"],
           "properties": {"name": _NAME, "arguments": {"type": "object",
               "description": "The original operation's arguments, following its discovered inputSchema."}}}
_ENTRIES = {
    DISCOVER: ("Search available GX2/GX3 operations with query or category, or describe one with name. "
               "Describe ordered steps in one query. Small linked reads can include both input schemas. "
               "Use name when a schema is missing. "
               "Returns the correct invocation tool, requirements and next operations. No PLC manual search.", _SEARCH),
    READ: ("Call an operation marked via=gxworks_read. Pass its exact name and arguments. "
           "For GX2 version results use get_operation_status. For GX3 compile or scenario results use "
           "get_gx3_compile_status with request_key and, for named observations, scenario_id.", _INVOKE),
    APPLY: ("Call an operation marked via=gxworks_apply. May select, create, save, change an editor, "
            "compile or run a simulation. Existing permissions and approval rules apply.", _INVOKE),
}


def compact_instructions(instructions):
    return ("Only gxworks_discover, gxworks_read and gxworks_apply are callable. Other tool names denote operations. "
            "Search linked reads together, e.g. gxworks_discover(query='inspect .gx3 then trace Y3'). "
            "Use each result's via with {name, arguments}. Reuse inline inputSchema without another lookup. "
            "For a GX3 build use compile_gx3_project with path, save_output_path for publishing, and request_key "
            "for recovery. Omit scenarios unless requested. "
            "Follow next_actions the same way. Use actions already routed to gxworks_read as given. "
            "Never route a change through the read tool. " + instructions)


def _via(tool):
    # An unexpected adapter annotation cannot promote a write to a read.
    return READ if (tool.name in MCP_READ_ONLY_TOOL_NAMES and tool.annotations and tool.annotations.read_only_hint
                    and not tool.annotations.destructive_hint) else APPLY


def _summary(tool, visible, mode, target=None):
    name, via = tool.name, _via(tool)
    return dict(name=name, via=via, platform=platform(name), category=category(name),
                requires=requirements(name), effect=effect(name, via == READ, mode),
                required_arguments=tool.input_schema.get("required", []),
                next_tools=next_tools(name, visible, target))


def _result(data):
    payload = {"ok": True, "tool": DISCOVER, "data": data}
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False,
                          separators=(",", ":")))], structured_content=payload)


class DiscoveryAdapter:
    def __init__(self, adapter, *, mode):
        self.adapter = adapter
        self.mode = mode
        self.read_budget_tokens = adapter.read_budget_tokens
        # Local and standalone registries are immutable for the session. The service
        # can replace its catalog while the transport stays connected.
        if mode in {"local", "standalone"}:
            self._catalog = lru_cache(maxsize=2)(self._catalog)

    def list_tools(self, *, read_budget_tokens=None):
        return [Tool(name=name, description=text,
                     **{_sdk_field(Tool, "input_schema", "inputSchema"): schema},
                     annotations={"readOnlyHint": name != APPLY, "destructiveHint": name == APPLY,
                                  "openWorldHint": name != DISCOVER})
                for name, (text, schema) in _ENTRIES.items()]

    def _catalog(self, budget):
        return {tool.name: tool for tool in self.adapter.list_tools(read_budget_tokens=budget)
                if tool.name not in FORBIDDEN_TOOL_NAMES and tool.name not in _ENTRIES
                and (self.mode == "local" or tool.name not in LOCAL_TOOL_NAMES)}

    def call_tool(self, name, arguments, call_id, *, read_budget_tokens=None):
        call = ToolCall(call_id, name, arguments)
        if name not in _ENTRIES:
            return _error(call, "UNKNOWN_TOOL", "Use gxworks_discover, gxworks_read or gxworks_apply.")
        try:
            validate_schema(_ENTRIES[name][1], arguments)
            if name == DISCOVER and "name" in arguments and len(arguments) > 1:
                raise ValueError("Use name alone to describe one operation.")
        except ValueError as exc:
            return _error(call, "INVALID_ARGUMENTS", str(exc))
        try:
            tools = self._catalog(read_budget_tokens or self.read_budget_tokens)
        except (OSError, RuntimeError, ValueError):
            return _error(call, "CATALOG_UNAVAILABLE", "Cannot read this session's operation catalog.")
        target = arguments.get("name")
        if target is not None and target not in tools:
            return _error(call, "UNKNOWN_TOOL", "Operation unavailable in this session.")
        if name != DISCOVER:
            via = _via(tools[target])
            if via != name:
                return _error(call, "WRONG_TOOL_ROUTE", f"Use {via} for this operation.")
            token = compact_route.set(True)
            try:
                return self.adapter.call_tool(target, arguments["arguments"], call_id,
                                              read_budget_tokens=read_budget_tokens)
            finally:
                compact_route.reset(token)
        if target is not None:
            tool = tools[target]
            data = _summary(tool, tools, self.mode)
            data["search_terms"] = search_terms(target)
            data.update(tool.model_dump(by_alias=True, exclude_none=True, mode="json"))
            return _result(data)
        query = arguments.get("query", "").strip()
        if not query and "category" not in arguments:
            return _error(call, "INVALID_ARGUMENTS", "Provide an operation query, name or category.")
        names, follow, family = search_tools(tools, query=query, platform_hint=arguments.get("platform"),
                                             category_hint=arguments.get("category"))
        offset = arguments.get("offset", 0)
        end = offset + arguments.get("limit", 2 if query else 5)
        matches = []
        remaining = 3200
        for key in names[offset:end]:
            tool = tools[key]
            row = _summary(tool, tools, self.mode, family)
            description = tool.description or ""
            linked_read = (key == follow and len(matches) == 1 and "inputSchema" in matches[0]
                           and row["via"] == matches[0]["via"] == READ)
            size = (len(json.dumps(tool.input_schema, ensure_ascii=False).encode())
                    if query and (not matches or linked_read) else None)
            if size is not None and size <= remaining:
                # Keep conditional instructions with an inline schema (for example, the
                # difference between a saved test and actual Simulator2 execution).
                row.update(inputSchema=tool.input_schema, summary=description)
                remaining -= size
            else:
                row["summary"] = description if len(description) <= 115 else description[:114] + "…"
            matches.append(row)
        return _result(dict(matches=matches, total=len(names), next_offset=end if end < len(names) else None))
