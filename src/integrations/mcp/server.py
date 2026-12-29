# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Official MCP SDK server; transport is independent of runtime adaptation."""

from __future__ import annotations

import anyio
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)

from agent_runtime.runtime import ToolRuntime, build_default_tool_runtime
from agent_runtime.tool_policy import CANCELLABLE_LOCAL_TOOLS
from shared.project_info import PROJECT_URL, MCP_SERVER_INFO

from .context_provider import ToolContextProvider
from .tool_adapter import MCPToolAdapter


READ_DELIVERY_EXTENSION = "io.github.arienax.gxworks-agent/read-delivery"


CLIENT_MANAGED_READ_INSTRUCTIONS = (
    "Read data.document directly for v4. For paged reads follow delivery.next and resolve v3 object references. "
)
HOSTED_READ_INSTRUCTIONS = (
    "The host configures the delivery budget and assembles data.document. Narrow the request on HOST_CONTEXT_TOO_LARGE. "
)

WORKFLOW_INSTRUCTIONS = (
    f"GXWorks Agent {PROJECT_URL}. "
    "Inspect .gxw via inspect_gxw_project (read-only source_ref), .gx3 via inspect_gx3_project (gx3_ref). "
    "Use get_generation_context on the intended GX2 project for generation and edits. "
    "Use Direct for specified logic or porting. Ask only for missing facts. "
    "Follow schema, output_contract and next_actions. Check PLC gaps via search_plc_manual. "
    "Use gxworks_read_context_unit for $conversation_ref or optional skipped_summary.detail_ref (id, then next_ref). "
) + CLIENT_MANAGED_READ_INSTRUCTIONS + (
    "Report task, save, compile, cold reopen and behavior results separately. Report native_summary errors, "
    "compiler warnings, program-check warnings and warning_total separately. Null counts are unknown. "
    "Use engineering_delivery.goal_status "
    "and keep pending or unknown outcomes explicit. On error do not start an automatic repeated-submission loop. "
    "GX2 ST projects default to structured with labels. Full PROGRAM ... END_PROGRAM uses visible GX Works2 "
    "for ASC import, compile, save and cold reopen. Check Ladder body coverage separately from fb_calls. "
    "For Ladder in labelled simple or Q/L structured projects use edit_gxw_project with create_ladder_fb, "
    "wire_ladder_fb or rewire_ladder_fb. For structured FBD projects use "
    "create_fbd_candidate with create_st_fb or create_fb. For vendor compilation use CompileInspector in a bound visible "
    "GX Works2 window. Background COM and live plans return CAPABILITY_UNSUPPORTED. "
    "Tool arguments cannot approve proposals, grant permissions or authorize physical PLC writes. "
)

SERVER_INSTRUCTIONS = WORKFLOW_INSTRUCTIONS + (
    "Standalone reads the bound snapshot. confirmation_required leaves the candidate unsaved and imports unexecuted. "
    "locate_native_code_steps returns CAPABILITY_UNSUPPORTED."
)
SERVICE_SERVER_INSTRUCTIONS = WORKFLOW_INSTRUCTIONS + (
    "Service uses the bound workbench project and its approval policy. Check proposal status with get_operation_status. "
    "The agent cannot approve a pending proposal. Leave it for operator review."
)
LOCAL_SERVER_INSTRUCTIONS = (
    "In local mode no Web workbench is required. Use the selected GX2 project directly. On NO_PROJECT_SELECTED use list_projects "
    "and select_project. Create GX2 with create_project. Check get_operation_status for GX2 versions, simulator results and retries. "
    "For Simulator2 use connect_simulator then write_simulator_devices or run_simulator_scenario with target_ref. "
    "For GX3 ST pass the process requirement to get_gx3_st_context before drafting, then validate_gx3_st and create_gx3_project. "
    "Recover GX3 requests with get_gx3_compile_status. Use Design and wait for confirmation for open-ended work. "
    "Respect startup consent. Local edits can save versions. Bind live edits to the actual window and verify readback. "
) + WORKFLOW_INSTRUCTIONS


def create_server(
    context_provider: ToolContextProvider, runtime: ToolRuntime | None = None, *, read_budget_tokens=None,
    tool_mode="direct",
) -> Server:
    adapter = MCPToolAdapter(
        runtime if runtime is not None else build_default_tool_runtime(), context_provider,
        read_budget_tokens=read_budget_tokens,
    )
    return _create_adapter_server(adapter, SERVER_INSTRUCTIONS, mode="standalone", tool_mode=tool_mode)


def create_service_server(client, project_id, version_id=None, *, read_budget_tokens=None, tool_mode="direct") -> Server:
    from .service_client import ServiceMCPToolAdapter

    return _create_adapter_server(ServiceMCPToolAdapter(client, project_id, version_id,
        read_budget_tokens=read_budget_tokens), SERVICE_SERVER_INSTRUCTIONS, mode="service", tool_mode=tool_mode)


def create_local_server(session, *, read_budget_tokens=None, tool_mode="direct") -> Server:
    from .local_adapter import LocalMCPToolAdapter

    return _create_adapter_server(LocalMCPToolAdapter(session, read_budget_tokens=read_budget_tokens),
                                  LOCAL_SERVER_INSTRUCTIONS, mode="local", tool_mode=tool_mode,
                                  cam_cancelled=getattr(session, "cam_cancelled", None))


async def _run_cancellable(operation, limiter, cancelled):
    # The worker keeps the serial slot until it observes cancellation. In dev
    # mode the event is shared with the active engineering subprocess.
    done = anyio.Event()

    async def watch():
        try:
            await done.wait()
        except anyio.get_cancelled_exc_class():
            cancelled.set()
            raise

    async with limiter:
        cancelled.clear()
        async with anyio.create_task_group() as group:
            group.start_soon(watch)
            try:
                return await anyio.to_thread.run_sync(operation)
            finally:
                done.set()


def _exposed_tools(adapter, mode, tool_mode):
    if tool_mode == "direct":
        return adapter
    if tool_mode == "compact":
        from .discovery import DiscoveryAdapter
        return DiscoveryAdapter(adapter, mode=mode)
    raise ValueError("Unknown MCP tool mode")


def _create_adapter_server(adapter, instructions, *, mode, tool_mode="direct", cam_cancelled=None):
    return _tool_server(_exposed_tools(adapter, mode, tool_mode), instructions, tool_mode=tool_mode,
                        cam_cancelled=cam_cancelled)


def _tool_server(adapter, instructions, *, tool_mode, observe_context=None, on_listen=None, cam_cancelled=None):
    if tool_mode == "compact":
        from .discovery import compact_instructions
        instructions = compact_instructions(instructions)
    if adapter.read_budget_tokens is not None:
        instructions = instructions.replace(CLIENT_MANAGED_READ_INSTRUCTIONS, HOSTED_READ_INSTRUCTIONS)
    limiter = anyio.CapacityLimiter(1)
    query_limiter = anyio.CapacityLimiter(4)
    cached_controls = {'gxworks_discover', 'get_operation_status', 'get_gx3_compile_status', 'get_native_engineering_session',
                       'pause_native_engineering_session'}

    def read_budget(ctx):
        if observe_context is not None:
            observe_context(ctx)
        capacities = ctx.session.client_capabilities
        extensions = capacities.extensions if capacities else None
        advertised = ((extensions or {}).get(READ_DELIVERY_EXTENSION) or {}).get("readBudgetTokens")
        configured = adapter.read_budget_tokens
        if type(advertised) is int and 1000 <= advertised <= 128000:
            return advertised if configured is None else min(advertised, configured)
        return configured

    async def list_tools(
        ctx: ServerRequestContext, params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=adapter.list_tools(read_budget_tokens=read_budget(ctx)))

    async def call_tool(
        ctx: ServerRequestContext, params: CallToolRequestParams
    ) -> CallToolResult:
        budget = read_budget(ctx)
        target = params.name
        if tool_mode == "compact" and params.name in {"gxworks_read", "gxworks_apply"}:
            target = (params.arguments or {}).get("name")

        def invoke():
            return adapter.call_tool(params.name, params.arguments, str(ctx.request_id), read_budget_tokens=budget)

        if isinstance(target, str) and target in CANCELLABLE_LOCAL_TOOLS and cam_cancelled is not None:
            return await _run_cancellable(invoke, limiter, cam_cancelled)
        return await anyio.to_thread.run_sync(invoke, limiter=(
            query_limiter if isinstance(target, str) and target in cached_controls else limiter))

    return Server(
        MCP_SERVER_INFO["name"], version=MCP_SERVER_INFO["version"], instructions=instructions,
        title=MCP_SERVER_INFO["title"], website_url=MCP_SERVER_INFO["websiteUrl"],
        description=MCP_SERVER_INFO["description"],
        on_list_tools=list_tools, on_call_tool=call_tool,
        on_subscriptions_listen=on_listen,
    )


async def serve_stdio(context_provider: ToolContextProvider, read_budget_tokens=None, tool_mode="direct") -> None:
    # SDK v2 owns UTF-8 framing and diverts stray Python/native stdout to stderr.
    async with stdio_server() as (read_stream, write_stream):
        server = create_server(context_provider, read_budget_tokens=read_budget_tokens, tool_mode=tool_mode)
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


async def serve_service_stdio(client, project_id, version_id=None, read_budget_tokens=None, tool_mode="direct") -> None:
    async with stdio_server() as (read_stream, write_stream):
        server = create_service_server(client, project_id, version_id, read_budget_tokens=read_budget_tokens,
                                       tool_mode=tool_mode)
        await server.run(read_stream, write_stream, server.create_initialization_options())


async def serve_local_stdio(session, read_budget_tokens=None, tool_mode="direct") -> None:
    async with stdio_server() as (read_stream, write_stream):
        server = create_local_server(session, read_budget_tokens=read_budget_tokens, tool_mode=tool_mode)
        await server.run(read_stream, write_stream, server.create_initialization_options())
