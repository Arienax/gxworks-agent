# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Discovery uses the actual adapter, project and consent boundaries."""
import json
from pathlib import Path
import sys

import anyio
import pytest

pytest.importorskip("mcp", reason="Install requirements/mcp.txt for MCP integration tests")

from jsonschema import Draft202012Validator

from agent_runtime.plc_tools import build_tool_context
from agent_runtime.runtime import build_default_tool_runtime
from agent_runtime.tool_policy import FORBIDDEN_TOOL_NAMES, LOCAL_TOOL_NAMES
from application.engineering_session import EngineeringSession
from integrations.mcp.context_provider import StaticToolContextProvider
from integrations.mcp.discovery import APPLY, DISCOVER, READ, DiscoveryAdapter
from integrations.mcp.local_adapter import LocalMCPToolAdapter
from integrations.mcp.service_client import ApplicationServiceClient, ServiceMCPToolAdapter
from integrations.mcp.tool_adapter import MCPToolAdapter
from tests.test_mcp_service import service_server


def body(reply):
    return json.loads(reply.content[0].text)


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    root = tmp_path_factory.mktemp("catalog")
    with EngineeringSession(root / "workspace", state_dir=root / "state") as session:
        yield DiscoveryAdapter(LocalMCPToolAdapter(session), mode="local")


@pytest.mark.parametrize("query,expected", [
    ("GX2 查一下这个工程有哪些线圈被重复写入", "get_diagnostics"),
    ("FX3U 二重コイルの診断", "get_diagnostics"),
    ("Q03UDVCPU duplicate coil", "get_diagnostics"),
    ("GX Works2 ウィンドウ一覧", "list_gxworks2_sessions"),
    (r"D:\demo\Motor.gxw", "inspect_gxw_project"),
    ("Simulator2 测试计划", "prepare_simulator_scenario"),
    ("GX2 实时波形", "start_simulator_trace"),
    ("GX2 交付回执", "get_operation_status"),
    ("FX5U 双线圈", "lint_gx3_project"),
    ("R04CPU 二重コイル", "lint_gx3_project"),
    ("GX Works3 cross-reference Y3", "trace_gx3_device"),
    ("GX3 FBD/LD 编写上下文", "get_gx3_fbd_context"),
    ("FX5U ST syntax", "validate_gx3_st"),
    ("Simulator3 実行 シナリオ", "run_gx3_simulator_scenario"),
    ("GX Works3 compile and publish", "compile_gx3_project"),
    ("trace_gx3_device", "trace_gx3_device"),
    ("指令手册", "search_plc_manual"),
])
def test_ranked_discovery_across_languages_and_cpu_families(catalog, query, expected):
    data = body(catalog.call_tool(DISCOVER, {"query": query}, "q"))["data"]
    assert data["matches"][0]["name"] == expected, data
    assert not any("inputSchema" in row for row in data["matches"][1:])


def test_ambiguous_source_offers_both_families_and_small_schemas_inline(catalog):
    data = body(catalog.call_tool(DISCOVER, {"query": "查一下这个工程有哪些线圈被重复写入"}, "both"))["data"]
    assert {t["name"] for t in data["matches"][:2]} == {"get_diagnostics", "lint_gx3_project"}
    for target in ("get_operation_status", "compile_gx3_project"):
        first = body(catalog.call_tool(DISCOVER, {"query": target}, "inline"))["data"]["matches"][0]
        full = body(catalog.call_tool(DISCOVER, {"name": target}, "detail"))["data"]
        assert first["inputSchema"] == full["inputSchema"] and first["summary"] == full["description"]


def test_catalog_is_complete_and_describes_negotiated_schema_without_project(catalog):
    original = {t.name: t for t in catalog.adapter.list_tools()}
    compact = catalog.list_tools()
    assert [t.name for t in compact] == [DISCOVER, READ, APPLY]
    assert [t.annotations.read_only_hint for t in compact] == [True, True, False]
    assert compact[-1].annotations.destructive_hint
    for tool in compact:
        Draft202012Validator.check_schema(tool.input_schema)
    groups = compact[0].input_schema["properties"]["category"]["enum"]
    exposed = set()
    for category in groups:
        offset = 0
        while offset is not None:
            page = body(catalog.call_tool(DISCOVER, dict(category=category, offset=offset, limit=3), "page"))["data"]
            assert len(page["matches"]) <= 3
            for row in page["matches"]:
                assert row["name"] not in exposed
                exposed.add(row["name"])
                assert set(row["next_tools"]) <= original.keys()
                assert row["category"] == category
            offset = page["next_offset"]
    assert exposed == original.keys()
    for name, direct in original.items():
        full = body(catalog.call_tool(DISCOVER, {"name": name}, "one"))["data"]
        assert full["inputSchema"] == json.loads(json.dumps(direct.input_schema))
        assert full["via"] == (READ if direct.annotations.read_only_hint else APPLY)
        assert full["description"] == direct.description
    args = {"name": "get_generation_context"}
    hosted = body(catalog.call_tool(DISCOVER, args, "two", read_budget_tokens=12000))["data"]
    assert "read_budget_tokens" not in hosted["inputSchema"]["properties"]
    assert "read_budget_tokens" in body(catalog.call_tool(DISCOVER, args, "three"))["data"]["inputSchema"]["properties"]
    assert not catalog.adapter.session.service.state_dir.exists()


@pytest.mark.parametrize("name,arguments,code", [
    (READ, {"name": "create_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "create_pcw_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "create_gx3_cam_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "configure_motion_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (APPLY, {"name": "inspect_motion_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "compile_gx3_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "run_gx3_simulator_scenario", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "execute_native_engineering", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (READ, {"name": "replace_active_st", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (APPLY, {"name": "get_current_project", "arguments": {}}, "WRONG_TOOL_ROUTE"),
    (APPLY, {"name": "gxworks_read", "arguments": {}}, "UNKNOWN_TOOL"),
    (READ, {"name": "write_plc", "arguments": {}}, "UNKNOWN_TOOL"),
    ("create_project", {}, "UNKNOWN_TOOL"),
    (READ, {"name": "list_projects", "arguments": {}, "approve": True}, "INVALID_ARGUMENTS"),
    (DISCOVER, {"name": "list_projects", "query": "x"}, "INVALID_ARGUMENTS"),
    (DISCOVER, {"query": " "}, "INVALID_ARGUMENTS"),
    (DISCOVER, {"category": "project", "limit": 0}, "INVALID_ARGUMENTS"),
])
def test_invalid_routes_never_dispatch(catalog, monkeypatch, name, arguments, code):
    monkeypatch.setattr(catalog.adapter, "call_tool", lambda *a, **k: pytest.fail("should not invoke a tool"))
    result = catalog.call_tool(name, arguments, "bad")
    assert result.is_error and body(result)["error"]["code"] == code


def test_service_catalog_limits_and_operator_decision_are_preserved(service_server):
    url, calls, _, _ = service_server
    adapter = DiscoveryAdapter(ServiceMCPToolAdapter(ApplicationServiceClient(url, "isolated-agent-token"), "p1", "v1"),
                               mode="service")
    hidden = adapter.call_tool(DISCOVER, {"name": "compile_gx3_project"}, "hidden")
    assert body(hidden)["error"]["code"] == "UNKNOWN_TOOL"
    denied = adapter.call_tool(APPLY, {"name": "execute_unknown", "arguments": {}}, "denied")
    assert denied.is_error and not any(path.endswith("/call") for path, *_ in calls)
    result = adapter.call_tool(APPLY, {"name": "create_program_candidate", "arguments": {"ladder": {}}}, "create")
    assert body(result)["status"] == "confirmation_required"
    assert calls[-1][1]["project_id"] == "p1" and calls[-1][1]["version_id"] == "v1"
    assert calls[-1][1]["name"] == "create_program_candidate"


def test_standalone_matches_its_own_visibility_and_filters_next_tools():
    direct = MCPToolAdapter(build_default_tool_runtime(), StaticToolContextProvider(build_tool_context({})))
    catalog = DiscoveryAdapter(direct, mode="standalone")
    for name in (*LOCAL_TOOL_NAMES, *FORBIDDEN_TOOL_NAMES, "select_project"):
        assert catalog.call_tool(DISCOVER, {"name": name}, name).is_error
    gx3 = body(catalog.call_tool(DISCOVER, {"name": "get_gx3_fbd_context"}, "gx3"))["data"]
    assert "author_gx3_fbd" not in gx3["next_tools"]
    gx2 = body(catalog.call_tool(DISCOVER, {"name": "create_program_candidate"}, "gx2"))["data"]
    assert gx2["effect"] == "proposal_only"


def test_explicit_compact_launcher_and_install(tmp_path, monkeypatch, capsys):
    from application import mcp_integrations
    from integrations.mcp.__main__ import main
    args = ["--workspace", str(tmp_path / "workspace"), "--state-dir", str(tmp_path / "state"),
            "--tool-mode", "compact"]
    assert main(["--local", "--check", *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["tool_mode"] == "compact" and result["tool_count"] == 3
    written = []
    monkeypatch.setattr(mcp_integrations, "_write_codex_config", lambda invocation: written.extend(invocation))
    assert main(["--install-codex", *args]) == 0
    assert written[written.index("--tool-mode") + 1] == "compact"
    assert json.loads(capsys.readouterr().out)["tool_count"] == 3


def test_compact_stdio_entry_and_hosted_read_contract(tmp_path):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp_test_support import isolated_mcp_environment

    entry = Path(__file__).resolve().parents[1] / "scripts" / "mcp_entry.py"
    params = StdioServerParameters(command=sys.executable, cwd=tmp_path, args=[
        str(entry), "--mode", "local", "--tool-mode", "compact", "--workspace", str(tmp_path / "workspace"),
        "--state-dir", str(tmp_path / "state"), "--read-budget-tokens", "16000"],
        env=isolated_mcp_environment(PYTHONIOENCODING="utf-8"))

    async def exercise():
        with anyio.fail_after(40):
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as client:
                    initialized = await client.initialize()
                    assert DISCOVER in initialized.instructions and "The host configures" in initialized.instructions
                    assert "CompileInspector" in initialized.instructions
                    assert "plan.mode=background" not in initialized.instructions
                    assert {t.name for t in (await client.list_tools()).tools} == {DISCOVER, READ, APPLY}
                    native = await client.call_tool(DISCOVER, {"name": "execute_native_engineering"})
                    entry = body(native)["data"]
                    assert entry["via"] == APPLY and "CAPABILITY_UNSUPPORTED" in entry["description"]
                    assert "后台编译" not in entry["search_terms"]
                    description = await client.call_tool(DISCOVER, {"name": "get_generation_context"})
                    assert "read_budget_tokens" not in body(description)["data"]["inputSchema"]["properties"]
                    project = await client.call_tool(READ, {"name": "get_current_project", "arguments": {}})
                    assert body(project)["data"]["selection_status"] == "none"
    anyio.run(exercise)
