# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""MCP projection for the independent application session; no PLC operations."""
from __future__ import annotations

import logging
import uuid

from mcp.types import Tool

from agent_runtime.messages import ToolCall, ToolResult
from .tool_adapter import _error, to_mcp_result, mcp_tool, restore_context_units, invoke_host_read
from application.context_units import ContextUnits, RESTORE_TOOL, restore_tool_schema


logger = logging.getLogger(__name__)


class LocalMCPToolAdapter:
    def __init__(self, session, *, read_budget_tokens=None):
        self.session = session
        self.read_units = ContextUnits()
        self.read_budget_tokens = read_budget_tokens
        self._session_id = uuid.uuid4().hex
        self._call_ids = {}
        self._available_names = None

    def list_tools(self, *, read_budget_tokens=None):
        budget = self.read_budget_tokens if read_budget_tokens is None else read_budget_tokens
        tools = [mcp_tool(schema, read_budget_tokens=budget) for schema in self.session.list_tools()
                 if schema['function']['name'] != RESTORE_TOOL]
        tools.append(mcp_tool(restore_tool_schema(), read_budget_tokens=budget))
        self._available_names = frozenset(tool.name for tool in tools)
        return tools

    def call_tool(self, name, arguments, call_id, *, read_budget_tokens=None):
        budget = self.read_budget_tokens if read_budget_tokens is None else read_budget_tokens
        call = ToolCall(call_id, name, arguments)
        if name == RESTORE_TOOL:
            return restore_context_units(self.read_units, call, budget,
                                         detail_reader=getattr(self.session, 'restore_detail', None))
        try:
            logical_id = self._call_ids.setdefault(str(call_id), self._session_id + "_" + uuid.uuid4().hex)

            def render(result):
                if self._available_names is None:
                    self._available_names = frozenset(schema['function']['name'] for schema in self.session.list_tools()) | {RESTORE_TOOL}
                return to_mcp_result(ToolResult(call_id, name, result.content, result.data, result.is_error),
                                     available_tools=self._available_names)

            return invoke_host_read(ToolCall(logical_id, name, arguments), self.session.invoke,
                                    budget, read_units=self.read_units, render=render,
                                    finish_read=getattr(self.session, 'finish_host_read', None))
        except Exception:
            logger.exception("Independent MCP call failed: tool=%s call_id=%s", name, call_id)
            return _error(call, "TOOL_FAILED", "Engineering operation failed; check the MCP server logs and saved receipt before retrying.")
