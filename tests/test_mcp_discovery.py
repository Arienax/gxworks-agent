# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Discovery uses the actual adapter, project and consent boundaries."""
import json
from pathlib import Path
import sys

import anyio
import pytest

pytest.importorskip("mcp", reason="Install requirements/mcp.txt for MCP integration tests")

from jsonschema import Draft202012Validator
from mcp import Client

from agent_runtime.plc_tools import build_tool_context
from agent_runtime.runtime import build_default_tool_runtime
from agent_runtime.tool_policy import FORBIDDEN_TOOL_NAMES, LOCAL_TOOL_NAMES
from application.engineering_session import EngineeringSession
from integrations.mcp.context_provider import StaticToolContextProvider
from integrations.mcp.discovery import APPLY, DISCOVER, READ, DiscoveryAdapter
from integrations.mcp.local_adapter import LocalMCPToolAdapter
from integrations.mcp.server import (LOCAL_SERVER_INSTRUCTIONS, SERVER_INSTRUCTIONS, SERVICE_SERVER_INSTRUCTIONS,
                                     create_local_server)
from integrations.mcp.service_client import ApplicationServiceClient, ServiceMCPToolAdapter
from integrations.mcp.tool_adapter import MCPToolAdapter
from tests.test_mcp import _generation_ladder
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
    ("Simulator2 写入软元件", "write_simulator_devices"),
    ("Simulator2 多步激励", "run_simulator_scenario"),
    ("Simulator2 実行 シナリオ", "run_simulator_scenario"),
    ("GX2 实时波形", "start_simulator_trace"),
    ("GX2 交付回执", "get_operation_status"),
    ("GX2 ST 交叉引用", "read_st_project"),
    ("FX3U 解析 FB 实例和引脚", "inspect_gxw_project"),
    ("GX Works2 新建梯形图 FB", "edit_gxw_project"),
    ("GX2 新建 ST FB", "create_fbd_candidate"),
    ("GX2 可见新建功能块", "execute_native_engineering"),
    ("FX3U ST クロスリファレンス", "read_st_project"),
    ("GX3 ST 标签引用", "read_gx3_source"),
    ("GX Works3 ST references", "read_gx3_source"),
    ("FX5U 双线圈", "lint_gx3_project"),
    ("R04CPU 二重コイル", "lint_gx3_project"),
    ("GX Works3 cross-reference Y3", "trace_gx3_device"),
    ("GX3 FBD/LD 编写上下文", "get_gx3_fbd_context"),
    ("FX5U ST syntax", "validate_gx3_st"),
    ("Simulator3 実行 シナリオ", "run_gx3_simulator_scenario"),
    ("GX3 コンパイル結果 観測値", "get_gx3_compile_status"),
    ("GX Works3 compile and publish", "compile_gx3_project"),
    ("GX Works2 离线梯形图编译", "compile_project"),
    ("PCW 修改轴参数", "rewrite_pcw_axis_parameters"),
    ("RD77GF4 轴参数修改", "rewrite_gx3_axis_parameters"),
    ("GX3 軸パラメータを変更", "rewrite_gx3_axis_parameters"),
    ("Read axis parameters in Mixer.gx3", "inspect_motion_project"),
    ("PCW カム一覧", "inspect_motion_project"),
    (r"D:\demo\Line.pcw", "inspect_motion_project"),
    ("GX3 读取轴参数", "inspect_motion_project"),
    ("GX3 RD77GF4 jump", "configure_motion_project"),
    ("trace_gx3_device", "trace_gx3_device"),
    ("指令手册", "search_plc_manual"),
])
def test_ranked_discovery_across_languages_and_cpu_families(catalog, query, expected):
    data = body(catalog.call_tool(DISCOVER, {"query": query}, "q"))["data"]
    assert data["matches"][0]["name"] == expected, data
    assert not any("inputSchema" in row for row in data["matches"][1:])


def test_ordered_requests_offer_matching_read_schemas_in_one_search(catalog, monkeypatch):
    from scripts.benchmark_mcp_discovery import ALL_CASES

    monkeypatch.setattr(catalog.adapter, "call_tool", lambda *a, **kw: pytest.fail("discovery dispatched a tool"))
    for prompts, steps in ALL_CASES.values():
        for query in prompts:
            data = body(catalog.call_tool(DISCOVER, {"query": query}, "search"))["data"]
            matches = data["matches"]
            assert [row["name"] for row in matches if "inputSchema" in row] == [step[0] for step in steps], query
            for row, (name, args, _) in zip(matches, steps):
                direct = body(catalog.call_tool(DISCOVER, {"name": name}, "detail"))["data"]
                assert row["via"] == direct["via"] and row["inputSchema"] == direct["inputSchema"]
                Draft202012Validator(row["inputSchema"]).validate(args)
                if len(steps) > 1:
                    assert row["via"] == READ


def test_linked_discovery_respects_page_boundaries_and_never_inlines_a_follow_up_write(catalog):
    def matches(query, **kwargs):
        return body(catalog.call_tool(DISCOVER, dict(query=query, **kwargs), "search"))["data"]["matches"]

    query = "inspect_gx3_project then trace_gx3_device"
    assert len(matches(query)) == 2 and len(matches(query, limit=5)) == 5
    browse = body(catalog.call_tool(DISCOVER, {"category": "program"}, "browse"))["data"]
    assert len(browse["matches"]) == 5 and browse["next_offset"] == 5
    page = matches(query, limit=1)
    assert len(page) == 1 and page[0]["name"] == "inspect_gx3_project"
    assert matches(query, offset=1, limit=1)[0]["name"] == "trace_gx3_device"
    assert not any(row["platform"] == "gx3" for row in matches(query, platform="gx2"))
    pair = matches("list_projects then select_project")
    assert pair[0]["name"] == "list_projects" and pair[1]["name"] == "select_project"
    assert "inputSchema" in pair[0] and "inputSchema" not in pair[1] and pair[1]["via"] == APPLY
    for family, expected, other in (("gx2", "pcw", "gx3"), ("gx3", "gx3", "pcw")):
        motion = matches("inspect_motion_project", platform=family)[0]
        assert f"rewrite_{expected}_axis_parameters" in motion["next_tools"]
        assert f"rewrite_{other}_axis_parameters" not in motion["next_tools"]


def test_ambiguous_source_offers_both_families_and_small_schemas_inline(catalog):
    data = body(catalog.call_tool(DISCOVER, {"query": "查一下这个工程有哪些线圈被重复写入"}, "both"))["data"]
    assert {t["name"] for t in data["matches"][:2]} == {"get_diagnostics", "lint_gx3_project"}
    for target in ("get_operation_status", "compile_gx3_project"):
        first = body(catalog.call_tool(DISCOVER, {"query": target}, "inline"))["data"]["matches"][0]
        full = body(catalog.call_tool(DISCOVER, {"name": target}, "detail"))["data"]
        assert first["inputSchema"] == full["inputSchema"] and first["summary"] == full["description"]


def test_initialization_guidance_for_agent_selected_tools():
    for text in (LOCAL_SERVER_INSTRUCTIONS, SERVER_INSTRUCTIONS, SERVICE_SERVER_INSTRUCTIONS):
        assert len(text) < 2700
        assert "GXWorks Agent by Arienax" in text and "https://github.com/Arienax/gxworks-agent" in text
        assert "wait for explicit user consent before tool calls" in text
        assert "already approved this use" in text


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


def test_compact_sdk_preserves_saved_receipts_and_never_expands_list(tmp_path, monkeypatch):
    monkeypatch.setattr("application.gxw_delivery.installation", lambda: None)
    with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
        async def run():
            async with Client(create_local_server(session, tool_mode="compact")) as client:
                first = (await client.list_tools()).tools
                assert {t.name for t in first} == {DISCOVER, READ, APPLY}

                async def call(via, name, **args):
                    reply = await client.call_tool(via, {"name": name, "arguments": args})
                    assert reply.structured_content == body(reply)
                    return body(reply)

                found = await client.call_tool(DISCOVER, {"query": "检查重复线圈", "platform": "gx3"})
                assert body(found)["data"]["matches"][0]["name"] == "lint_gx3_project"
                assert (await call(READ, "get_current_project"))["data"]["selection_status"] == "none"
                bad = await call(APPLY, "create_project", name_override=True)
                assert bad["error"]["code"] == "INVALID_ARGUMENTS"
                result = await client.call_tool(APPLY, {"name": "create_project",
                    "arguments": {"name": "demo", "plc_model": "FX3U", "generation_mode": "direct"}})
                assert body(result)["ok"], body(result)
                args = {"ladder": _generation_ladder(), "request_key": "save-01"}
                saved = await call(APPLY, "create_program_candidate", **args)
                retry = await call(APPLY, "create_program_candidate", **args)
                assert saved["status"] == "saved" and retry["data"]["request"]["replayed"]
                status = await call(READ, "get_operation_status", request_key="save-01")
                assert status["data"]["version_id"] == saved["version_id"] == retry["version_id"]
                assert status["data"]["engineering_delivery"]["goal_status"] == "passed"
                assert len(session.service.projects.raw_project(session.project_id)["versions"]) == 1
                gx3 = await call(READ, "get_gx3_compile_status", request_key="not-there")
                assert gx3["error"]["code"] == "GX3_REQUEST_NOT_FOUND"
                assert (await client.list_tools()).tools == first
        anyio.run(run)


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


def test_local_gx3_delivery_across_compact_and_direct_sessions(tmp_path, monkeypatch, synthetic_gx3_access):
    from tests.test_gx3_mcp_authoring import _mock_compile, _raw
    monkeypatch.setattr("shared.paths.local_data_dir", lambda: tmp_path / "native-state")
    _mock_compile(monkeypatch)
    source, output = tmp_path / "source.gx3", tmp_path / "compiled.gx3"
    source.write_bytes(_raw(tmp_path))
    args = {"path": str(source), "save_output_path": str(output), "request_key": "publish-1"}
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    with EngineeringSession(workspace, state_dir=state) as session:
        catalog = DiscoveryAdapter(LocalMCPToolAdapter(session), mode="local")
        command = {"name": "compile_gx3_project", "arguments": args}
        assert catalog.call_tool(READ, command, "wrong").is_error and not output.exists()
        bad = catalog.call_tool(APPLY, dict(command, arguments={**args, "approve": True}), "bad")
        assert body(bad)["error"]["code"] == "INVALID_ARGUMENTS" and not output.exists()
        saved = body(catalog.call_tool(APPLY, command, "write"))["data"]
        assert saved["engineering_delivery"]["goal_status"] == "passed" and output.exists()
    with EngineeringSession(workspace, state_dir=state) as session:
        direct = LocalMCPToolAdapter(session)
        previous = body(direct.call_tool("get_gx3_compile_status", {"request_key": "publish-1"}, "query"))
        assert previous["data"]["result"]["engineering_delivery"] == saved["engineering_delivery"]
        assert body(direct.call_tool("compile_gx3_project", args, "retry"))["data"]["request"]["replayed"]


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
                    assert "wait for explicit user consent before tool calls" in initialized.instructions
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


def test_benchmark_counts_discovery_calls_and_missing_steps_without_dispatch(catalog, monkeypatch):
    from types import SimpleNamespace
    from agent_runtime.messages import ToolCall
    from model_runtime import provider
    from scripts.benchmark_mcp_discovery import CASES, evaluate, summarize

    monkeypatch.setattr(catalog.adapter, "call_tool", lambda *a, **kw: pytest.fail("must simulate engineering actions"))
    view = {"instructions": LOCAL_SERVER_INSTRUCTIONS, "tools": [
        t.model_dump(by_alias=True, exclude_none=True, mode="json") for t in catalog.adapter.list_tools()]}
    _, steps = CASES["gx3_trace"]
    first, second = [ToolCall(str(i), READ, {"name": name, "arguments": args})
                     for i, (name, args, _) in enumerate(steps)]
    discover = ToolCall("search", DISCOVER, {"query": "GX3 盘点"})
    invalid = ToolCall("invalid", DISCOVER, {"query": "GX3", "name": "inspect_gx3_project"})
    replies = iter([(discover,), (first,), (second,), (first,), (), (invalid,), (first,), (second,)])

    def collect(*args, **kwargs):
        return SimpleNamespace(message=provider.AssistantMessage(tool_calls=next(replies)), usage=provider.Usage(7))

    monkeypatch.setattr(provider, "collect_response", collect)
    fake = SimpleNamespace(profile={"model": "offline"})
    completed, incomplete = [evaluate(fake, view, "compact", "gx3_trace", "zh", i) for i in (1, 2)]
    assert completed["first_correct"] and completed["first_valid_call"] == 2
    assert completed["calls"] == 3 and completed["input_tokens"] == 21
    assert incomplete["error"] == "no_tool_call" and incomplete["missed_steps"] == 1
    report, = summarize([completed, incomplete])
    assert report["completed"] == 1 and report["first_correct"] == 2 and report["input_tokens"] == 35
    assert report["cached_input_tokens"] is None and report["cache_hit_percent"] is None
    retried = evaluate(fake, view, "compact", "gx3_trace", "ja", 3)
    assert retried["completed"] and retried["first_valid_call"] == 2
    assert retried["discovery_calls"] == retried["wrong_calls"] == 1
    assert retried["route_errors"] == {"INVALID_ARGUMENTS": 1}
    assert summarize([completed, retried])[0]["route_errors"] == {"INVALID_ARGUMENTS": 1}


def test_benchmark_weights_cache_hits_by_actual_input_and_preserves_unknown_usage():
    from model_runtime.provider import Usage
    from model_runtime.usage import public_token_counts, token_usage_fields
    from scripts.benchmark_mcp_discovery import metered_totals

    readings = [Usage(100, 7, raw_usage={"prompt_cache_hit_tokens": 0}),
                Usage(300, 9, raw_usage={"input_tokens_details": {"cached_tokens": 240}})]
    totals = metered_totals([public_token_counts(token_usage_fields(usage)) for usage in readings])
    assert totals == dict(input_tokens=400, output_tokens=16, cached_input_tokens=240,
                          uncached_input_tokens=160, cache_hit_percent=60)
    missing = metered_totals([totals, {"input_tokens": 10, "output_tokens": 1}])
    assert missing["input_tokens"] == 410 and missing["uncached_input_tokens"] is None
    assert metered_totals([totals, {}])["input_tokens"] is None


@pytest.mark.parametrize("case", ["gx2_cam", "gx3_cam"])
def test_cam_benchmark_requires_the_requested_section_and_same_project(catalog, case):
    from scripts.benchmark_mcp_discovery import ALL_CASES, SimulatedOperations

    _, steps = ALL_CASES[case]
    tools = [tool.model_dump(by_alias=True, exclude_none=True, mode="json")
             for tool in catalog.adapter.list_tools()]
    simulated = SimulatedOperations(tools, steps)
    inspect, source, _ = steps[0]
    diagnose, selection, _ = steps[1]
    assert simulated.call_tool(diagnose, selection, "early").is_error
    assert simulated.call_tool(inspect, dict(source, sections=["positions"]), "missing").is_error
    assert simulated.call_tool(inspect, dict(source, sections=["cam"]), "bad").is_error
    result = simulated.call_tool(inspect, dict(source, sections=["cams"]), "list")
    assert body(result)["data"]["motion"]["cams"][1]["cam_number"] == 3
    assert simulated.call_tool(diagnose, dict(selection, path="other.gx3"), "other").is_error
    assert not simulated.call_tool(diagnose, selection, "correct").is_error
    assert simulated.index == 2 and simulated.errors == 4
    assert simulated.operation_errors == {"wrong_operation": 1, "missing_cam_list": 1, "invalid_schema": 1,
                                          "unexpected_arguments": 1}


def test_review_export_local_modes_and_version_selection(tmp_path, synthetic_gx3_access):
    from gxw.project_templates import blank_ladder_baseline
    from tests.test_gx3_offline import synthetic
    from application.project_review import review_path

    source = synthetic(tmp_path / 'inputs')
    gxw = tmp_path / 'input.gxw'
    gxw.write_bytes(blank_ladder_baseline('FX3U'))
    output = tmp_path / 'out'
    with EngineeringSession(tmp_path / 'workspace', state_dir=tmp_path / 'state') as session:
        adapter = LocalMCPToolAdapter(session)
        catalog = DiscoveryAdapter(adapter, mode='local')
        tool = 'export_project_review'
        for query in ('GX2 Git 审阅目录', 'GX3 Git review', 'GX Works3 Git レビュー'):
            match = body(catalog.call_tool(DISCOVER, dict(query=query), query))['data']['matches'][0]
            assert match['name'] == tool and match['via'] == APPLY and match['effect'] == 'file_output'
        command = dict(name=tool, arguments=dict(path=str(source), output_dir=str(output)))
        assert catalog.call_tool(READ, command, 'bad').is_error and not output.exists()
        saved = body(catalog.call_tool(APPLY, command, 'first'))
        assert saved['ok'] and saved['data']['format'] == 'gx3', saved
        assert (output / 'project.json').read_bytes() == review_path(source).files()['project.json']
        assert session.project_id is None
        imported = body(adapter.call_tool('import_gxw_project', {'path': str(gxw)}, 'import'))['data']
        selected = (session.project_id, session.version_id)
        assert selected == (imported['project_id'], None) and imported['pinned_version_id'] is None
        dest = tmp_path / 'version-review'
        exported = body(adapter.call_tool(tool, dict(output_dir=str(dest)), 'version'))
        assert exported['ok'] and exported['data']['version_id'] == imported['version_id'], exported
        assert (dest / 'project.json').read_bytes() == review_path(gxw).files()['project.json']
        assert adapter.call_tool(tool, dict(output_dir=str(dest), path=str(source),
                                            version_id=imported['version_id']), 'mix').is_error
        assert adapter.call_tool(tool, dict(output_dir=str(session.workspace / 'write')), 'internal').is_error
        assert selected == (session.project_id, session.version_id)
        attached = EngineeringSession.attach(session.service, project_id=session.project_id)
        assert tool not in {schema['function']['name'] for schema in attached.list_tools()}
