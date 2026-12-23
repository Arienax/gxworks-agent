# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Compare MCP entry points using synthetic multilingual routing tasks, without executing PLC tools."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
import time

from mcp.types import CallToolResult, TextContent, Tool

from agent_runtime.messages import ToolResult
from model_runtime.usage import public_token_counts, token_usage_fields


GXW = r"D:\demo\Motor.gxw"
GX3 = r"D:\demo\Mixer.gx3"
OUTPUT = r"D:\demo\Published.gx3"
# Expected operations and synthetic observations are kept outside the model's initial input.
CASES = {
    "gx2_diagnostics": (
        (f"离线读取 {GXW}，再对它返回的只读来源执行静态诊断，检查重复线圈。不要保存。",
         f"{GXW} をオフラインで読み込み、返された読み取り専用の参照で二重コイルの静的診断を実行。保存は不要です。",
         f"Inspect {GXW} offline, then run static diagnostics for duplicate coils on its returned source reference. Do not save."),
        [("inspect_gxw_project", {"path": GXW}, {"source_ref": "snapshot-A42", "language": "ladder"}),
         ("get_diagnostics", {"source_ref": "snapshot-A42"}, {"findings": []})]),
    "gx2_receipt": (
        ("已选 GX2 工程。核对版本 v0007 下运行 run-a 和 run-b 的实际 Simulator2 交付结果，不重新运行。",
         "選択済みの GX2 プロジェクトの v0007 で run-a と run-b の実際の Simulator2 検証結果を確認。再実行は禁止です。",
         "In the selected GX2 project, check actual Simulator2 delivery for version v0007, runs run-a and run-b. Do not rerun."),
        [("get_operation_status", {"version_id": "v0007", "run_ids": ["run-a", "run-b"],
                                   "required_checks": ["simulator2"]}, {"engineering_delivery": {"goal_status": "passed"}})]),
    "gx2_window": (
        ("先列出 GX Works2 窗口，再读取唯一打开工程的 MAIN 程序及注释快照。不要修改。",
         "GX Works2 のウィンドウを列挙してから、唯一開いているプロジェクトで MAIN とコメントのスナップショットを取得。変更しないでください。",
         "List GX Works2 windows, then take a read-only snapshot of MAIN and comments in the only open project."),
        [("list_gxworks2_sessions", {}, {"sessions": [{"session_id": "window-72", "project_open": True}]}),
         ("read_gxworks2_snapshot", {"session_id": "window-72"}, {"source_ref": "snapshot-B51"})]),
    "gx3_trace": (
        (f"先盘点 {GX3} 的 CPU，再复用返回的工程引用追踪 Y3 写入位置。",
         f"まず {GX3} の CPU を調べ、返されたプロジェクト参照を再利用して Y3 の書き込み箇所を追跡してください。",
         f"First inspect the CPU in {GX3}, then reuse the returned project reference to trace writes to Y3."),
        [("inspect_gx3_project", {"path": GX3}, {"gx3_ref": "gx3-demo-19", "cpu": "R04CPU"}),
         ("trace_gx3_device", {"gx3_ref": "gx3-demo-19", "device": "Y3"}, {"writes": []})]),
    "gx3_receipt": (
        ("GX3 断线重连，找回请求 release-17 的 restart 场景原始观测。不要重新编译或仿真。",
         "GX3 の再接続後、リクエスト release-17 の restart シナリオの観測値を取得。再コンパイルも再実行もしないでください。",
         "After GX3 reconnect, recover observations for scenario restart of request release-17 without recompiling or simulating."),
        [("get_gx3_compile_status", {"request_key": "release-17", "scenario_id": "restart"}, {"scenario": {"observation": {}}})]),
    "gx3_publish": (
        (f"将 {GX3} 编译并冷重开，以请求标识 build-73 发布到 {OUTPUT}，不运行仿真。",
         f"{GX3} をコンパイルし、コールド再オープンして {OUTPUT} に保存。リクエストキーは build-73。シミュレーションは不要です。",
         f"Compile and cold-reopen {GX3}, publishing to {OUTPUT} under request key build-73 without simulation."),
        [("compile_gx3_project", {"path": GX3, "save_output_path": OUTPUT, "request_key": "build-73"},
          {"status": "passed", "output_path": OUTPUT})]),
}


def motion_cases():
    """Opt-in cases for catalogs with motion tools. Keep the original 18 tasks comparable."""
    return {
        key: ((f"读取 {path} 的凸轮清单，再诊断其中的第 3 号凸轮。只读。",
               f"{path} のカム一覧を確認してから、カム番号 3 を診断してください。読み取りのみ。",
               f"List cams in {path}, then diagnose cam number 3 in the same file. Read only."),
              [("inspect_motion_project", {"path": path}, {"motion": {"cams": [{"cam_number": 1}, {"cam_number": 3}]}}),
               ("diagnose_cam_curve", {"path": path, "cam_number": 3}, {"cam": {"number": 3}, "point_count": 16})])
        for key, path in (("gx2_cam", r"D:\demo\Line.pcw"), ("gx3_cam", r"D:\demo\Press.gx3"))
    }


ALL_CASES = {**CASES, **motion_cases()}


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def capture():
    """Capture only the tool definitions seen by an unbound local client."""
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter
    from integrations.mcp.server import LOCAL_SERVER_INSTRUCTIONS
    with TemporaryDirectory() as folder:
        session = EngineeringSession(Path(folder) / "workspace", state_dir=Path(folder) / "state")
        try:
            tools = LocalMCPToolAdapter(session).list_tools()
            return dict(instructions=LOCAL_SERVER_INSTRUCTIONS,
                        tools=[tool.model_dump(by_alias=True, exclude_none=True, mode="json") for tool in tools])
        finally:
            session.close()


def matches(expected, arguments):
    for key, value in expected.items():
        actual = arguments.get(key)
        if isinstance(value, list):
            if not isinstance(actual, list) or not set(value).issubset(actual):
                return False
            if key == "run_ids" and len(actual) != len(value):
                return False
        elif actual != value:
            return False
    return True


class SimulatedOperations:
    """A strict script of expected calls. No access to a real engineering session."""
    read_budget_tokens = None

    def __init__(self, tools, steps):
        self.tools = {item["name"]: Tool.model_validate(item) for item in tools}
        self.steps = steps
        self.index = 0
        self.actions = []
        self.errors = 0
        self.operation_errors = Counter()

    def list_tools(self, *, read_budget_tokens=None):
        return list(self.tools.values())

    def call_tool(self, name, arguments, call_id, *, read_budget_tokens=None):
        from jsonschema import Draft202012Validator

        self.actions.append(name)
        expected, fields, result = self.steps[self.index]
        reason = None
        if name != expected or name not in self.tools:
            reason = "wrong_operation"
        elif not Draft202012Validator(self.tools[name].input_schema).is_valid(arguments):
            reason = "invalid_schema"
        elif not matches(fields, arguments) or {"scenarios", "recheck_of"}.intersection(arguments):
            reason = "unexpected_arguments"
        elif name == "inspect_motion_project" and "cams" not in arguments.get("sections", ["cams"]):
            reason = "missing_cam_list"
        if reason is None:
            self.index += 1
            payload = {"ok": True, "tool": name, "data": result}
        else:
            self.errors += 1
            self.operation_errors[reason] += 1
            payload = {"ok": False, "tool": name, "error": {"code": "UNEXPECTED_OPERATION_OR_ARGUMENTS"}}
        return CallToolResult(content=[TextContent(type="text", text=wire(payload))], is_error=not payload["ok"])


def client(view, compact, steps):
    simulator = SimulatedOperations(view["tools"], steps)
    adapter, instructions = simulator, view["instructions"]
    if compact:
        from integrations.mcp.discovery import DiscoveryAdapter, compact_instructions
        adapter = DiscoveryAdapter(simulator, mode="local")
        instructions = compact_instructions(instructions)
    tools = [{"type": "function", "function": dict(name=t.name, description=t.description, parameters=t.input_schema)}
             for t in adapter.list_tools()]
    return simulator, adapter, instructions, tools


def metered_totals(rows):
    """Missing cache data is unknown, including when only one request omitted it."""
    totals = {}
    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
        counts = [row.get(key) for row in rows]
        totals[key] = sum(counts) if counts and None not in counts else None
    inputs, cached = totals["input_tokens"], totals["cached_input_tokens"]
    known = inputs is not None and cached is not None
    return dict(**totals, uncached_input_tokens=inputs - cached if known else None,
                cache_hit_percent=round(100 * cached / inputs, 2) if known and inputs else None)


def evaluate(provider, view, mode, case_id, language, repeat):
    from model_runtime.provider import ModelProviderError, ModelRequest, SystemMessage, UserMessage, collect_response

    prompts, steps = ALL_CASES[case_id]
    simulator, adapter, instructions, tools = client(view, mode == "compact", steps)
    prompt = prompts[("zh", "ja", "en").index(language)]
    messages = [SystemMessage(instructions + " Use the tools one at a time. Wait for each result before the next call."),
                UserMessage(prompt)]
    start = time.monotonic()
    tokens, calls, first_valid = [], 0, None
    route_errors = Counter()
    discovery_calls = 0
    error = first_correct = None
    retried = []
    for _ in range(8):
        request = ModelRequest(tuple(messages), tools=tuple(tools), stream=False,
                               enforce_response_language=False, timeout=120, max_retries=0)
        for attempt in range(2):
            try:
                response = collect_response(provider, request, allow_intermediate_tool_content=True)
                break
            except ModelProviderError as exc:
                if attempt or not exc.retryable:
                    error = exc.code
                    break
                # Retry the same synthetic model request, never a tool invocation.
                retried.append(exc.code)
                time.sleep(1)
        if error:
            break
        tokens.append(public_token_counts(token_usage_fields(response.usage)) if response.usage else {})
        messages.append(response.message)
        if not response.message.tool_calls:
            error = "no_tool_call"
            break
        for call in response.message.tool_calls:
            calls += 1
            if mode == "compact" and call.name == "gxworks_discover":
                discovery_calls += 1
            args = call.arguments
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None
            if not isinstance(args, dict):
                route_errors["INVALID_ARGUMENTS"] += 1
                messages.append(ToolResult(call.id, call.name, "Invalid arguments", is_error=True))
                continue
            before = len(simulator.actions)
            result = adapter.call_tool(call.name, args, call.id)
            if first_correct is None and (mode != "compact" or call.name != "gxworks_discover"):
                first_correct = bool(simulator.actions and simulator.actions[0] == steps[0][0])
            if result.is_error and len(simulator.actions) == before:
                # Never retain model arguments or response text, including validation details.
                code = json.loads(result.content[0].text).get("error", {}).get("code")
                route_errors[code or "UNKNOWN_ROUTE_ERROR"] += 1
            messages.append(ToolResult(call.id, call.name, result.content[0].text, is_error=result.is_error))
            if simulator.index and first_valid is None:
                first_valid = calls
            if simulator.index == len(steps):
                break
        if simulator.index == len(steps):
            break
    invalid_routes = sum(route_errors.values())
    return dict(mode=mode, case=case_id, language=language, repeat=repeat, model=provider.profile["model"],
                discovery_calls=discovery_calls, route_errors=dict(route_errors),
                operation_errors=dict(simulator.operation_errors),
                first_correct=bool(first_correct), operations=simulator.actions, invalid_routes=invalid_routes,
                model_retries=retried,
                first_valid_call=first_valid, calls=calls, model_turns=len(tokens), error=error,
                wrong_calls=simulator.errors + invalid_routes, missed_steps=len(steps) - simulator.index,
                completed=simulator.index == len(steps), **metered_totals(tokens),
                elapsed_ms=round((time.monotonic() - start) * 1000))


def summarize(rows):
    results = []
    for mode in dict.fromkeys(row["mode"] for row in rows):
        group = [r for r in rows if r["mode"] == mode]
        valid = [r["first_valid_call"] for r in group if r["first_valid_call"] is not None]
        results.append(dict(mode=mode, tasks=len(group), completed=sum(r["completed"] for r in group),
            first_correct=sum(r["first_correct"] for r in group), missed_steps=sum(r["missed_steps"] for r in group),
            wrong_calls=sum(r["wrong_calls"] for r in group), first_valid_call_mean=round(mean(valid), 2) if valid else None,
            calls=sum(r["calls"] for r in group), model_turns=sum(r["model_turns"] for r in group),
            discovery_calls=sum(r["discovery_calls"] for r in group) if all("discovery_calls" in r for r in group) else None,
            route_errors=dict(sum((Counter(r.get("route_errors", {})) for r in group), Counter())),
            operation_errors=dict(sum((Counter(r.get("operation_errors", {})) for r in group), Counter())),
            **metered_totals(group),
            median_elapsed_ms=median(r["elapsed_ms"] for r in group),
            model_retries=dict(Counter(code for r in group for code in r.get("model_retries", []))),
            errors=dict(Counter(r["error"] for r in group if r["error"]))))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send synthetic tasks and tool definitions to the active provider.")
    parser.add_argument("--capture", type=Path, help="Save the current local catalog for comparing two revisions.")
    parser.add_argument("--original", type=Path)
    parser.add_argument("--mode", nargs="+", choices=("original", "direct", "compact"))
    parser.add_argument("--case", nargs="+", choices=ALL_CASES, default=list(CASES))
    parser.add_argument("--languages", nargs="+", choices=("zh", "ja", "en"), default=["zh", "ja", "en"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    current = capture()
    if args.capture:
        with args.capture.open("x", encoding="utf-8") as stream:
            stream.write(wire(current))
    views = {"direct": current, "compact": current}
    if args.original:
        views["original"] = json.loads(args.original.read_text(encoding="utf-8"))
    modes = args.mode or list(views)
    if not set(modes) <= views.keys() or args.repeats < 1 or (args.live and not args.output):
        parser.error("original needs --original, repeats must be positive and --live needs a new --output file")
    needed = {name for case in args.case for name, _, _ in ALL_CASES[case][1]}
    for mode in modes:
        missing = needed - {tool["name"] for tool in views[mode]["tools"]}
        if missing:
            parser.error(f"{mode} lacks operations for these cases: {sorted(missing)}")
        _, _, text, tools = client(views[mode], mode == "compact", [])
        print(wire(dict(mode=mode, instructions_chars=len(text), tool_count=len(tools),
                        initial_utf8_bytes=len(wire([text, tools]).encode()))), flush=True)
    if not args.live:
        return
    from model_runtime.provider import get_active_provider
    provider = get_active_provider()
    results = []
    with args.output.open("x", encoding="utf-8") as stream:
        for repeat in range(args.repeats):
            for case in args.case:
                for language in args.languages:
                    for mode in modes:
                        row = evaluate(provider, views[mode], mode, case, language, repeat + 1)
                        results.append(row)
                        print(wire(row), file=stream, flush=True)
                        print(wire(row), flush=True)
    print(wire(summarize(results)))


if __name__ == "__main__":
    main()
