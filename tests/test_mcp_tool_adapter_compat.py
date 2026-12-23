# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exercise the Tool wire schema under either installed MCP SDK."""
from jsonschema import Draft202012Validator


def test_installed_mcp_constructs_all_local_tool_wire_schemas(tmp_path):
    from mcp.types import Tool
    from agent_runtime.plc_tools import SAFE_TOOL_NAMES
    from application.context_units import RESTORE_TOOL
    from application.engineering_session import EngineeringSession, SESSION_TOOL_NAMES
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        definitions = LocalMCPToolAdapter(session).list_tools()
    expected = set(SAFE_TOOL_NAMES) | {RESTORE_TOOL} | set(SESSION_TOOL_NAMES)
    assert {item.name for item in definitions} == expected
    assert len(definitions) == len(expected)
    for definition in definitions:
        assert isinstance(definition, Tool)
        wire = definition.model_dump(by_alias=True, exclude_none=True)
        Draft202012Validator.check_schema(wire['inputSchema'])
        if 'outputSchema' in wire:
            Draft202012Validator.check_schema(wire['outputSchema'])
        assert 'input_schema' not in wire and 'output_schema' not in wire
