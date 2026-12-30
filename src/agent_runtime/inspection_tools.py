# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Shared schemas and handlers for source discovery and runtime observation."""
from __future__ import annotations

from agent_runtime.tool_errors import ToolPreconditionError


def _scenario_steps(*, simulator2=False):
    device = {"type": "string", "minLength": 2, "maxLength": 14}
    device_values = {"type": "object", "maxProperties": 64, "propertyNames": device,
                     "additionalProperties": {"oneOf": [{"type": "boolean"},
                         {"type": "integer", "minimum": -(2**31) if simulator2 else -32768,
                          "maximum": 2**31 - 1 if simulator2 else 65535}]}}
    scenario_steps = {"type": "array", "minItems": 1, "maxItems": 32, "items": {
        "type": "object", "additionalProperties": False, "properties": {
            "label": {"type": "string", "minLength": 1, "maxLength": 120},
            "writes": device_values,
            "wait_ms": {"type": "integer", "minimum": 0, "maximum": 15000, "default": 150},
            "reads": {"type": "array", "maxItems": 64, "uniqueItems": True, "items": device},
            "expect": {**device_values, "description": "断言项必须在本步 reads 中。16 位字按位模式比较。"},
        }}}
    return scenario_steps


def register_inspection_tools(registry):
    from agent_runtime.plc_tools import ToolDefinition
    from agent_runtime.tool_policy import SIMULATOR2_WRITE_TOOLS
    from simulator.models import MAX_TRACE_DEVICES, MAX_TESTS_PER_SUITE
    from simulator.signals import SIGNAL_TYPES
    ref = {"type": "string", "minLength": 1, "maxLength": 128}
    gxw2_target = {"session_id": ref, "process_id": {"type": "integer", "minimum": 1, "maximum": 4294967295}}
    value = {"type": ["boolean", "number"]}
    inputs = {"type": "object", "additionalProperties": value,
              "description": "按 signals.id 填写 role=input 的信号值；BOOL 用 true/false 或 0/1，数值信号按声明类型填写。"}
    signal = {"type": "object", "properties": {
        "id": {"type": "string", "minLength": 1, "maxLength": 96, "pattern": "^[A-Za-z_][A-Za-z0-9_.-]{0,95}$",
               "description": "唯一信号名，供 initial/set/expect 及返回值引用。"},
        "label": {"type": "string", "maxLength": 160, "description": "显示名称，默认使用 id。"},
        "address": {"type": "string", "minLength": 1, "maxLength": 32,
                    "description": "BOOL 使用位软元件；数值类型使用 D 起始地址，32 位类型自动读取连续两个字，低字在前。"},
        "data_type": {"type": "string", "enum": list(SIGNAL_TYPES),
                      "description": "软元件存储值的解码类型；RAW 保留原始整数，仅用于观察。"},
        "role": {"type": "string", "enum": ["input", "output", "state"], "default": "state"},
        "unit": {"type": "string", "maxLength": 24}},
        "required": ["id", "address", "data_type"], "additionalProperties": False}
    config = {"type": "object", "properties": {
        "title": {"type": "string", "maxLength": 160, "default": "仿真观察"},
        "plc_model": {"type": "string", "maxLength": 64,
                      "description": "按实际 FX/Q/L 型号校验地址。实时采样省略时沿用 target_ref 型号；独立准备方案省略时默认 FX3U。"},
        "signals": {"type": "array", "minItems": 1, "maxItems": MAX_TRACE_DEVICES, "items": signal,
                    "description": f"最多 {MAX_TRACE_DEVICES} 个信号，展开并去重后的物理地址也最多 {MAX_TRACE_DEVICES} 个。"},
        "sample_ms": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 100},
        "duration_ms": {"type": "integer", "minimum": 50, "maximum": 300000, "default": 10000},
        "initial": {**inputs, "description": inputs["description"] + "覆盖 steps.set 中的全部输入信号。"},
        "steps": {"type": "array", "maxItems": 500, "items": {"type": "object", "properties": {
            "at_ms": {"type": "integer", "minimum": 0,
                      "description": "相对开始的毫秒数，按非递减顺序排列且在 duration_ms 内。"},
            "label": {"type": "string", "maxLength": 160}, "set": inputs,
            "expect": {"type": "object", "description": "按 signals.id 填写期望值或 {value, tolerance}；tolerance 为非负绝对误差，默认 0。",
                       "additionalProperties": {"oneOf": [value, {"type": "object", "properties": {
                           "value": value, "tolerance": {"type": "number", "minimum": 0}},
                           "required": ["value"], "additionalProperties": False}]}}},
            "required": ["at_ms"], "additionalProperties": False}}},
        "required": ["signals"], "additionalProperties": False}
    steps = _scenario_steps(simulator2=True)
    values = steps["items"]["properties"]["writes"]
    definitions = (
        ('inspect_gxw_project', '离线读取 Ladder/ST/FBD/SFC GXW：提供 data_base64 或本机 path（二选一），无需打开 GX Works2 或选择 Agent 工程。返回实际 CPU、Program/FB/FUNCTION 清单、声明、注释和各源码读写能力；可分析的所选源码返回 source_ref，多程序用 program 选择。Ladder 的 partial 表示存在未解码记录，按 coverage 区分完整、部分和未解析网络，另看 fb_calls 的实例、引脚与绑定缺项。原文件保持不变。',
         {'data_base64': {'type': 'string', 'minLength': 1, 'maxLength': 41943040},
          'path': {'type': 'string', 'minLength': 1, 'maxLength': 32767},
          'program': {'type': 'string', 'minLength': 1, 'maxLength': 512}}, (), 'inspect_gxw_project'),
        ("list_gxworks2_sessions", "检测本机 GX Works2 安装和 GD2.exe 实际路径，同时列出可见窗口及其工程状态。空窗口列表只表示没有发现窗口。无需选择 Agent 工程。",
         {}, (), "list_gxworks2_sessions"),
        ("inspect_gxworks2_ui", "只读查看本机 GX Works2 的实时 Win32/UIA 现场或本地 UI 画像。live 强制采集，cache 只核对安装与宿主信息，auto 优先复用匹配画像。无需选择 Agent 工程。",
         {**gxw2_target, "mode": {"enum": ["auto", "cache", "live"], "default": "auto"},
          "include_controls": {"type": "boolean", "default": True},
          "include_uia_statusbar": {"type": "boolean", "default": True}}, (), "inspect_gxworks2_ui"),
        ("save_gxworks2_ui_profile", "只读采集单一 GX Works2 窗口后，显式原子保存非瞬态 UI 样本到用户数据目录。reset 清空旧样本。无需选择 Agent 工程。",
         {**gxw2_target, "note": {"type": "string", "maxLength": 160},
          "reset": {"type": "boolean", "default": False}}, (), "save_gxworks2_ui_profile"),
        ("read_gxworks2_snapshot", "按发现返回的 session_id 读取指定程序及注释的只读分析快照；默认 MAIN。生成临时导出，不保存原工程或 Agent 版本；返回 source_ref、CPU、来源和解析覆盖。",
         {"session_id": ref, "program": {"type": "string", "minLength": 1, "maxLength": 64,
                                         "pattern": "[^\\x00-\\x1f\\x7f]{1,64}"}},
         ("session_id",), "read_gxworks2_snapshot"),
        ("inspect_gxworks2_csv_files", "直接分析已有的 GX Works2 程序 CSV 与软元件注释 CSV：各自提供内容 data_base64 或本机 path（二选一），并显式指定 plc_model。无需打开 GX Works2 或选择 Agent 工程；返回只读 source_ref、指令读取/有序 IR/图形预览/语义核验分项状态，以及可按网络读取的 CSV 行列来源。",
         {"program_data_base64": {'type': 'string', 'minLength': 1, 'maxLength': 41943040},
          "program_path": {'type': 'string', 'minLength': 1, 'maxLength': 32767},
          "comment_data_base64": {'type': 'string', 'minLength': 1, 'maxLength': 41943040},
          "comment_path": {'type': 'string', 'minLength': 1, 'maxLength': 32767},
          "plc_model": {"type": "string", "minLength": 1, "maxLength": 64},
          "program_name": {"type": "string", "minLength": 1, "maxLength": 512}},
         ("plc_model",), "inspect_gxworks2_csv_files"),
        ("list_simulator_targets", "发现已连接 Simulator2 网关的目标；不需要工程，不启动、连接、停止或下载模拟程序。程序对应关系保留未验证。",
         {}, (), "list_simulator_targets"),
        ("get_simulator_status", "读取明确 target_ref 的型号专用 RUN 监控值；只观察当前模拟器，不推断程序对应关系或真实 PLC 状态。",
         {"target_ref": ref}, ("target_ref",), "get_simulator_status"),
        ("read_simulator_devices", "读取明确 target_ref 的 1 至 64 个软元件；复用 Core 地址策略，只读已连接 Simulator2，不强制值、不复位、不访问真实 PLC。",
         {"target_ref": ref, "addresses": {"type": "array", "minItems": 1, "maxItems": 64,
                                           "items": {"type": "string"}}},
         ("target_ref", "addresses"), "read_simulator_devices"),
        ("connect_simulator", "按实际 FX/Q/L 型号连接现有 GX Simulator2，必要时启动本机专用网关并返回 target_ref；不启动、下载、编译、修改或停止 PLC 程序。型号必须有已登记的原生连接配置。省略型号时沿用已连接目标，首次连接默认 FX3U。",
         {"plc_model": {"type": "string", "minLength": 1, "maxLength": 64,
                        "description": "实际 CPU 型号，例如 FX3G、Q06UDEH、L06；不能用 FX3U 代替其他型号。"}}, (), "connect_simulator"),
        ("prepare_simulator_scenario", "按 signals 定义类型化仿真方案，initial/steps 使用信号 id 和类型化数值，expect 支持绝对容差。返回测试 DSL suite、execution_started=false、view_ref 和 Web 时间轴 URL；用 run_simulator_scenario 传 target_ref 和 view_ref 执行。RAW 信号用于观察。",
         {"config": config}, ("config",), "prepare_simulator_scenario"),
        ("write_simulator_devices", "仅 local。向已连接的 GX Simulator2 写入 1–64 个普通 X/Y/M/S 位、D 字或 T/C 当前值，随后回读。"
         "values 为地址到数值的映射，位用 0/1 或布尔值。SetDevice 逐点写，不保证同一扫描，扫描程序可覆盖写入。"
         "明确失败时检查 written_devices、failed_device 和 remaining_devices。outcome_unknown=true 时禁止直接重放，"
         "用 list_simulator_targets 核对目标，再用 read_simulator_devices 读回 requested_devices。特殊软元件只读，不访问真机。",
         {"target_ref": ref, "values": {**values, "minProperties": 1}}, ("target_ref", "values"), "write_simulator_devices"),
        ("run_simulator_scenario", "仅 local。在 connect_simulator 返回的 target_ref 上执行 Simulator2 测试，CPU 需处于 RUN。保留连接和最终状态。"
         "传 steps 逐步写入、等待、读取和断言（默认 150 ms，累计最多 45000 ms），或传 prepare_simulator_scenario 的 view_ref、suite 或原始 config。"
         "四选一。steps 可写普通 X/Y/M/S/D 和 T/C 当前值，类型化计划可写 X/M/D。逐点 SetDevice 不保证单扫描原子写入。"
         "无断言或不变量时为 executed，仅读回自己写入的值为 self_written_only。检查 verified、code、failed_step 和 coverage。"
         "outcome_unknown=true 时禁止重放步骤或套件，先核对目标并读回 requested_devices。"
         "单次调用没有恢复查询，客户端超时应覆盖各用例与通信总耗时。不复位、不下载、不访问真机。",
         {"target_ref": ref, "steps": steps, "view_ref": ref, "config": config,
          "suite": {"type": "object", "required": ["tests"], "properties": {
              "tests": {"type": "array", "minItems": 1, "maxItems": MAX_TESTS_PER_SUITE, "items": {"type": "object"}}},
              "description": "步骤使用 at_ms（从测试就绪起）或 after_ms（上一步完成后延迟），二选一。wait_for 越过后续 at_ms 时终止测试，普通通信延迟记录在 timing_overrun_ms。"}},
         ("target_ref",), "run_simulator_scenario"),
        ("start_simulator_trace", "按已连接 Simulator2 target_ref 的实际型号进行有限时长只读采样；按 data_type 解码位值或 D 字值，返回 view_ref、最新数值和 Web 时间轴 URL。sample_ms 默认100，duration_ms 默认10000。initial/steps 表达计划，采样期间不执行写入或断言；无需选择 Agent 工程。",
         {"target_ref": ref, "config": config}, ("target_ref", "config"), "start_simulator_trace"),
        ("get_simulator_trace", "读取本会话视图的 status、latest.values/errors、sample_count、dropped_samples、elapsed_ms 和 URL；完整采样序列在 Web 时间轴查看，工具返回摘要（samples 为空数组）。",
         {"view_ref": ref}, ("view_ref",), "get_simulator_trace"),
        ("stop_simulator_trace", "停止指定视图的只读采样并保留回放；不停止模拟器或 PLC 程序。",
         {"view_ref": ref}, ("view_ref",), "stop_simulator_trace"),
    )
    for name, description, properties, required, method in definitions:
        def handler(context, arguments, method=method):
            if method in SIMULATOR2_WRITE_TOOLS and not context.allow_simulator2_write:
                raise ToolPreconditionError("PERMISSION_DENIED", "Simulator2 写入与测试执行需要 MCP --mode local。")
            if context.inspection is None:
                raise ToolPreconditionError("INSPECTION_UNAVAILABLE", "当前主机未提供原生发现和快照服务。")
            if method == "run_simulator_scenario":
                return context.inspection.run_simulator_scenario(**arguments, cancelled=context.cancelled)
            return getattr(context.inspection, method)(**arguments)
        constraints = ({"not": {"required": ["session_id", "process_id"]}}
                       if name in {"inspect_gxworks2_ui", "save_gxworks2_ui_profile"} else {})
        if name == "run_simulator_scenario":
            constraints = {"oneOf": [{"required": [option]} for option in ("steps", "config", "view_ref", "suite")]}
        registry.register(ToolDefinition(name, description, {
            "type": "object", "properties": properties, "required": list(required), **constraints,
            "additionalProperties": False}, handler))
    text = {"type": "string", "minLength": 1, "maxLength": 512}
    program = {"type": "string", "minLength": 1, "maxLength": 512}
    native_tools = (
        ("read_native_device_assignments", "该后台 GXW 检查入口已停用，公开版返回 CAPABILITY_UNSUPPORTED。",
         {"queries": {"type": "array", "minItems": 1, "maxItems": 128, "items": {
             "type": "object", "properties": {"source": text, "name": text, "scope": {"enum": ["local", "global"]}}, "required": ["source", "name"], "additionalProperties": False}},
          "program": program, "compare_saved_code": {"type": "boolean"}}, ("queries",)),
        ("compare_native_compiled_code", "该后台 GXW 检查入口已停用，公开版返回 CAPABILITY_UNSUPPORTED。",
         {"program": program}, ()),
        ("locate_native_code_steps", "该后台 GXW 检查入口已停用，公开版返回 CAPABILITY_UNSUPPORTED。",
         {"queries": {"type": "array", "minItems": 1, "maxItems": 64, "items": {
             "type": "object", "properties": {"resource": text, "step": {"type": "integer", "minimum": 0, "maximum": 2147483647}},
             "required": ["resource", "step"], "additionalProperties": False}},
          "program": program, "compare_saved_code": {"type": "boolean"}}, ("queries",)),
    )
    for name, description, properties, required in native_tools:
        def handler(context, arguments, name=name):
            from application.native_validation import validate_native_snapshot
            snapshot = context.native_snapshot if context.native_snapshot is not None else context.fbd_baseline
            if snapshot is None:
                raise ToolPreconditionError("NO_PROGRAM_SOURCE", "原生查询需要当前已保存版本的 GXW 快照。")
            query_key = 'assignments' if name == 'read_native_device_assignments' else 'locations'
            queries = arguments.get('queries', [])
            bound = 128 if query_key == 'assignments' else 64
            if not isinstance(queries, list) or (name != 'compare_native_compiled_code' and not 1 <= len(queries) <= bound):
                raise ToolPreconditionError("INVALID_ARGUMENTS", '原生查询数量超出本次调用范围。')
            inspection = {'assignments': [], 'locations': [],
                          'saved_code': name == 'compare_native_compiled_code' or arguments.get('compare_saved_code', False)}
            if queries:
                inspection[query_key] = queries
            from gxw.native_diagnostics import native_inspection_queries
            from gxw.models import GXWFormatError
            from gxw.protection import GXWProtectionError
            try:
                inspection = native_inspection_queries(snapshot, inspection)
            except GXWProtectionError:
                raise
            except GXWFormatError as error:
                raise ToolPreconditionError("INVALID_ARGUMENTS", str(error)) from error
            result = validate_native_snapshot(snapshot, project_id=context.project_id, version_id=context.version_id,
                program=arguments.get('program') or (context.version or {}).get('program_name'), expected_cpu=context.plc_model,
                target_mode=(context.version or {}).get('target_mode'), st_text=context.st_text, program_ir=context.program_ir,
                sfc_graph=context.sfc_graph, inspection=inspection)
            if result.get('status') == 'unsupported':
                raise ToolPreconditionError(result['code'], result['message'],
                                            details={key: result[key] for key in
                                                       ('status', 'capability', 'availability', 'alternatives') if key in result})
            return result
        registry.register(ToolDefinition(name, description, {"type": "object", "properties": properties,
            "required": list(required), "additionalProperties": False}, handler))

    _register_gx3_tools(registry)
    _register_gx3_authoring_tools(registry)

    from .bus_motion_tools import register_bus_motion_tools
    register_bus_motion_tools(registry)


def _register_gx3_tools(registry):
    from agent_runtime.plc_tools import ToolDefinition
    from application.gx3_inspection import MAX_BASE64_LENGTH

    text = {"type": "string", "minLength": 1, "maxLength": 512}
    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    offset = {"type": "integer", "minimum": 0, "default": 0}
    handle = {"gx3_ref": text, "path": path}

    def integer(default, maximum):
        return {"type": "integer", "minimum": 1, "maximum": maximum, "default": default}

    definitions = (
        ("inspect_gx3_project", "盘点 .gx3 的 CPU、语言、执行程序和来源。提供 path 或 data_base64。本机 GX Works3 无头查询块口令，受保护或状态未知时返回 code 且无 gx3_ref。可读时复用 gx3_ref。include_declarations 可读取标签和结构字段。清单用 next_offset 续读。",
         {"path": path, "data_base64": {"type": "string", "minLength": 4, "maxLength": MAX_BASE64_LENGTH},
          "offset": offset, "limit": integer(12, 50),
          "include_declarations": {"type": "boolean", "default": False}}, (), ("path", "data_base64")),
        ("read_gx3_source", "用 gx3_ref 或 path 和来源清单中的 source_id 读取 LD 梯级及行声明、ST/Inline ST 源码或 FBD 连线。project_compile_state 是工程快照的编译状态，compile_state 是所选来源的离线状态。用 next_offset 续读。条目有 next_detail_offset 时，传 offset=item_offset 和 detail_offset=next_detail_offset 续读该条目。FBD 执行顺序未验证。",
         {**handle, "source": text, "kind": {"enum": ["auto", "ld", "st", "inline_st", "fbd"], "default": "auto"},
          "offset": offset, "limit": integer(20, 50), "detail_offset": offset}, ("source",), ("gx3_ref", "path")),
        ("trace_gx3_device", "用 gx3_ref 或 path 追踪设备写入及已验证的 LD 条件、注释。读取 unresolved_path_count 和 evidence_boundary 判断覆盖范围。",
         {**handle, "device": {"type": "string", "minLength": 1, "maxLength": 128},
          "max_depth": integer(6, 16), "max_writers": integer(15, 30), "offset": offset}, ("device",), ("gx3_ref", "path")),
        ("read_gx3_simulator_devices", "用 gx3_ref 或 path 对支持 Simulator3 的已编译 GX3 工程进行隔离只读采样。"
         "支持 D 字和 M/Y/SM 位。先核对 CPU 运行态和错误码，诊断见 simulation，停机或有 CPU 错误时采样失败。",
         {**handle, "devices": {"type": "array", "minItems": 1, "maxItems": 64, "uniqueItems": True,
                                "items": {"type": "string", "minLength": 2, "maxLength": 16}},
          "timeout": {"type": "integer", "minimum": 15, "maximum": 180, "default": 90}},
         ("devices",), ("gx3_ref", "path")),
        ("lint_gx3_project", "用 gx3_ref 或 path 只读检查 LD 联锁、运行模式、复位、状态级联、字对重叠和已注释 I/O 的引用，"
         "同时报告双线圈、写入冲突、扫描顺序滞后和 GX3 ST 静态校验。交付前逐条处理或解释安全相关告警。",
         {**handle, "include_st_validation": {"type": "boolean", "default": True},
          "max_findings": integer(40, 100), "offset": offset}, (), ("gx3_ref", "path")),
    )
    for name, description, properties, required, alternatives in definitions:
        def handler(context, arguments, name=name):
            if context.inspection is None:
                raise ToolPreconditionError("INSPECTION_UNAVAILABLE", "当前主机未提供离线分析服务。")
            return getattr(context.inspection.gx3, name)(**arguments)

        registry.register(ToolDefinition(name, description, {
            "type": "object", "properties": properties, "required": list(required), "additionalProperties": False,
            "oneOf": [{"required": [key]} for key in alternatives],
        }, handler))


def _register_gx3_authoring_tools(registry):
    from application.gx3_authoring import LD_CREATE_GUIDANCE
    from application.st_guidance import ST_GUIDANCE
    from gx3.labels import DECLARATION_PRIMITIVES
    from agent_runtime.plc_tools import ToolDefinition
    from agent_runtime.tool_policy import GX3_COMPILE_STATUS_TOOL, GX3_FILE_TOOL_NAMES, GX3_SCENARIO_TOOL, REQUEST_KEY_SCHEMA
    from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT, SIMULATOR_SCENARIO_TIMEOUT_RANGE

    text = {"type": "string", "minLength": 1, "maxLength": 512}
    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    output = {**path, "description": "本机尚不存在的 .gx3 绝对路径。创建、编辑和编译发布须各用不同路径，不能覆盖已有文件。"}
    handle = {"gx3_ref": text, "path": path}
    st = {"type": "string", "maxLength": 512000}
    model = {"type": "string", "minLength": 1, "maxLength": 100}
    st_edit = {"source": text, "block_id": text, "st_text": st}
    comments = {"type": "object", "maxProperties": 512, "propertyNames": {
        "type": "string", "minLength": 1, "maxLength": 64},
        "additionalProperties": {"type": ["string", "null"], "maxLength": 8192}}
    conditions = {"type": ["object", "array"], "description":
        "触点 {kind:'no',device:'X0'}、比较 {kind:'compare',op:'>=',left:'D0',right:5}，"
        "或 {op:'series'|'parallel',items:[...]} 递归组合。比较可用 data_type=int16/int32/float/string，"
        "也可用 width=16/32/float/string，默认 16 位。实数比较接受 JSON 数值（含整数 60）、"
        "E 常量（如 E60 或 E75.5）及 REAL 设备或标签。字符串常量保留三菱双引号。"}
    outputs = {"type": "array", "items": {"type": "object"}, "description":
        "多个输出并联。基础输出可用 device 或 args。扩展用 op 和 args，例如 {op:'SFTL',args:['M10','M100',8,1]}。"
        "OUT_ST 可用 device/preset 或 args。FOR/NEXT、FEND、P0、I0、SRET、IRET 独占梯级并省略 conditions。"
        "EI/DI 是普通条件输出。EMOV 等实数源操作数接受 JSON 数值，60 转为 E60。"
        "Inline ST 用 {op:'INLINE_ST',st_text:'D0 := 1;'}。调用由 new_pous 创建的 FB 时显式传 EN := TRUE。"}
    call_operand = {"type": ["string", "number"]}
    call_pins = {"type": "object", "maxProperties": 64, "additionalProperties": call_operand}
    rungs = {"type": "array", "items": {"type": "object", "properties": {
        "conditions": {**conditions, "description": "省略或 [] 由 SM400 提供无条件使能。 " + conditions["description"]},
        "outputs": outputs,
        "fb_call": {"type": "object", "description": "独占梯级调用局部或全局标签中声明的自定义 FB 实例。"
                    "用 inputs/outputs 按引脚名绑定操作数。由 new_pous 创建的 FB 启用 EN/ENO。"
                    "R04ENCPU、FX5U 的普通 LD 或 ST FB 结构体引脚接同类型标签或单个数组元素（如 g_stRB_In[1]），"
                    "g_stRB_In[1].bEnable 接 BOOL。整数组引脚接元素类型、维数和每维上下界一致的数组标签。"
                    "这两种 CPU 的 VAR_IN_OUT 须逐针填入 in_outs，调用前读入、调用后写回同一实参。"
                    "多个引脚写回同一位置可能覆盖先前结果。"
                    "启用 EN/ENO 的 FB 由顶层 conditions 接 EN，省略或 [] 时以 SM400 接 EN，"
                    "用 eno 绑定 ENO 的位软元件或标签。", "properties": {
                        "instance": text, "inputs": call_pins, "outputs": call_pins,
                        "in_outs": {"type": "object", "maxProperties": 64, "additionalProperties": text,
                                    "description": "VAR_IN_OUT 引脚名到可写实参。可用同类型标签或成员，BOOL 可接 M，INT、DINT、REAL 可接 D。"},
                        "eno": text},
                    "required": ["instance"], "additionalProperties": False},
        "fun_call": {"type": "object", "description": "独占梯级调用无 EN/ENO 的自定义 Function。"
                     "用 inputs 按引脚名绑定全部输入，用 result 指定返回值目标。省略顶层 conditions。",
                     "properties": {"function": text, "inputs": call_pins, "result": text},
                     "required": ["function", "result"], "additionalProperties": False},
        "branches": {"type": "array", "minItems": 1, "description":
                     "与梯级顶层 outputs 二选一。每个分支在共享 conditions 后串接本分支 conditions，再接 outputs。",
                     "items": {"type": "object", "properties": {"conditions": conditions, "outputs": outputs},
                               "required": ["outputs"], "additionalProperties": False}},
        "comment": {"type": "string", "description": "梯级前的行声明，最多 1024 个 UTF-16 码元，换行占两个。"},
    }, "oneOf": [{"required": [field]} for field in ("outputs", "branches", "fb_call", "fun_call")],
        "additionalProperties": False}}

    def edits(properties, required):
        return {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "object",
            "properties": properties, "required": required, "additionalProperties": False}}

    label = {"name": {**text, "maxLength": 128,
                      "description": "支持中文和 GX3 允许的 Unicode 基本多文种平面字符，不能以半角数字开头。"},
             "data_type": {**text, "maxLength": 180,
             "description": "、".join(sorted(DECLARATION_PRIMITIVES)) +
                 "、STRING[n] (1..255)，结构体名、FB 类型名或一至三维数组，如 ARRAY[0..3,1..8] OF INT。"
                 "标准定时器实例用 TON，如 {name:'tonWait',data_type:'TON'}，调用 tonWait(IN := bRun, PT := T#500ms)，"
                 "读取 tonWait.Q 和 tonWait.ET。实例不设标量初值或设备地址。"},
             "initial": {"type": ["string", "number", "boolean", "null"], "maxLength": 128,
                         "description": "基础类型标量初值，BOOL 用 TRUE/FALSE，整数核对符号及位宽。null 清除。"},
             "comment": {"type": ["string", "null"], "maxLength": 1024}}
    local = edits({**label, "class": {"enum": ["VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT"]}},
                  ["name", "data_type"])
    fields = edits(label, ["name", "data_type"])
    declarations = {
        "structs": edits({"name": label["name"], "fields": fields}, ["name", "fields"]),
        "global_labels": edits({**label, "class": {"const": "VAR_GLOBAL"},
                               "device": {"type": ["string", "null"], "maxLength": 32,
                                          "description": "标签绑定 BOOL 用 M，INT/WORD/DINT/DWORD/REAL 标量用 D。物理 X/Y 在程序中直接引用，不填入 device。"}},
                              ["name", "data_type"]),
        "local_labels": edits({"pou": {**label["name"], "description": "新建工程主程序固定为 ProgPou。编辑已有工程用实际 POU 名。"},
                               "declarations": local}, ["pou", "declarations"]) | {
            "description": "新工程用 [{pou:'ProgPou',declarations:[{name:'iChannel',data_type:'INT'}]}]。避免单字母 i、k。"
                           "现有 ST/LD Program 用 VAR，ST Function 还可用 VAR_INPUT，ST FB 另可用 VAR_OUTPUT、VAR_IN_OUT。按名合并，保留原类别。"},
        "new_pous": edits({"name": label["name"], "pou_type": {"enum": ["program", "function_block", "function"]},
                           "language": {"enum": ["st"], "default": "st"}, "st_text": st,
                           "local_labels": local, "return_type": {"enum": sorted(DECLARATION_PRIMITIVES)}},
                          ["name", "pou_type", "st_text"]) | {"description":
                              "供额外 ST POU 使用，不能代替主程序正文。st_text 填正文，接口放在该项的 local_labels。Function 需 return_type 和至少一个 VAR_INPUT。"
                              "新建 FB 启用 EN/ENO，LD 省略条件时以 SM400 接 EN，"
                              "ST / Inline ST 调用时显式传 EN := TRUE。"},
    }

    ladder_fb = edits({"name": label["name"], "pou_type": {"enum": ["function_block"]},
                       "language": {"enum": ["ladder"]}, "local_labels": local, "rungs": rungs},
                      ["name", "pou_type", "language", "local_labels", "rungs"])["items"]
    edit_pous = {**declarations["new_pous"], "items": {"oneOf": [declarations["new_pous"]["items"], ladder_fb]},
                 "description": "ST 用 st_text。普通 LD FB 填 function_block、language=ladder、local_labels 和 rungs，"
                                "VAR_INPUT、VAR_OUTPUT、VAR 可声明 BOOL、INT、DINT、REAL，"
                                "R04ENCPU、FX5U 还可用已声明的结构体名及这些类型的一至三维数组，也可声明 VAR_IN_OUT。"
                                "EN/ENO 隐式提供。定义不进扫描任务，"
                                "在同一请求用 Program 的局部实例和 fb_call 接线。"}

    def flag(default=False):
        return {"type": "boolean", "default": default}

    source_choice = {"oneOf": [{"required": ["gx3_ref"]}, {"required": ["path"]}]}
    scenario_steps = _scenario_steps()
    scenario_id = {"type": "string", "minLength": 1, "maxLength": 64}
    scenario_timeout = {"type": "integer", "minimum": SIMULATOR_SCENARIO_TIMEOUT_RANGE[0],
                        "maximum": SIMULATOR_SCENARIO_TIMEOUT_RANGE[1], "default": SIMULATOR_SCENARIO_TIMEOUT}
    scenarios = {"type": "array", "minItems": 1, "maxItems": 8, "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "steps"],
        "properties": {"id": scenario_id, "timeout": scenario_timeout, "steps": {
            **scenario_steps, "contains": {"required": ["expect"], "properties": {"expect": {"minProperties": 1}}}}}}}
    fbd_target = {**handle, "plc_model": model, "requirement": {**text, "maxLength": 4000},
                  "source": text, "worksheet_id": text,
                  "canvas_index": {"type": "integer", "minimum": 0, "default": 0}}
    fbd_selectors = {"not": {"required": ["gx3_ref", "path"]}, "dependentSchemas": {
        field: {"anyOf": source_choice["oneOf"]} for field in ("source", "worksheet_id")}}
    endpoint = {"type": "object", "required": ["node"], "additionalProperties": False,
                "properties": {"node": text, "port": text}}
    fbd_networks = edits({
        "nodes": edits({"key": text, "kind": {"enum": ["leftPowerRail", "contact", "coil", "inVariable", "outVariable", "block"]},
                        "symbol": text, "negated": {"type": "boolean"}, "edge": {"enum": ["rising", "falling"]},
                        "storage": {"enum": ["set", "reset"]}, "type_name": text, "instance_name": text,
                        "data_type": {"enum": ["INT", "DINT", "REAL"],
                                      "description": "可重载块的数值签名，从目录 value_types 选取。默认 INT。"},
                        "input_count": {"type": "integer", "minimum": 2,
                                        "description": "可变输入块的数据路数，从目录 input_variants.counts 取值。"
                                                       "MUX 的选择引脚 K 不计入。"}}, ["key", "kind"]),
        "connections": edits({"source": endpoint, "target": endpoint}, ["source", "target"]),
    }, ["nodes", "connections"])
    fbd_issue_requirements = {
        "type_name": text, "min_instances": {"type": "integer", "minimum": 1, "maximum": 100},
        **{key: {"type": "array", "items": text, "maxItems": 30}
           for key in ("visible_blocks", "protection_symbols", "output_symbols")},
    }
    fbd_pous = edits({"name": label["name"], "pou_type": {"const": "function_block"},
                      "language": {"const": "st", "default": "st"},
                      "st_text": {**st, "description": "只填写可执行 ST 语句。FB 类型和声明由其他字段提供。"},
                      "local_labels": local}, ["name", "pou_type", "st_text"])
    fbd_candidate = {"type": "object", "additionalProperties": False,
                     "anyOf": [{"required": ["networks"]}, {"required": ["symbol_edits"]}], "properties": {
                         "networks": {**fbd_networks, "minItems": 0}, "new_pous": {**fbd_pous, "minItems": 0},
                         "local_labels": {**local, "minItems": 0},
                         "global_labels": {**declarations["global_labels"], "minItems": 0},
                         "symbol_edits": {**edits({"node": text, "symbol": text}, ["node", "symbol"]), "minItems": 0},
                         "reuse_requirements": {**edits(fbd_issue_requirements, []), "minItems": 0},
                     }}
    verify_output = {**flag(), "description": "发布时读取成品，汇总源码数、lint 和注释核对结果，无需再次打开工程。"}
    definitions = (
        ("get_gx3_st_context", "新建 GX3 ST 时，编写前传入目标 CPU 和原工艺需求。返回按需求选取的局部范例及声明写法。"
         "没有匹配项时直接按需求编写。此操作不创建工程。",
         {"plc_model": model, "requirement": {**text, "maxLength": 12000, "pattern": r"\s*\S[\s\S]*"}},
         ["plc_model", "requirement"], {}),
        ("validate_gx3_st", "按 GX3 CPU 预检 ST 或 Inline ST。新建时可先用 get_gx3_st_context 查工艺范例。新声明与正文一起提交，创建或编辑时沿用同一组字段。"
         "新工程主程序固定为 ProgPou，必填顶层 st_text，创建时沿用此字段。X/Y 在正文直接引用。"
         "绑定工程时可用 source 选择 POU 或 source_id，同语言有多个来源时必选。传 source_plc_model 检查迁移。读取 diagnostics 的位置、声明和修改建议。"
         "局部下标使用 iIndex、iOffset 等名称，避免单字母 i、k。source_corrections 说明生成时的改写，"
         "bit_write_review 列出仍需复核的 BOOL 多处赋值行号。" + ST_GUIDANCE,
         {**handle, **declarations, "plc_model": model, "st_text": {**st, "description": "预检的可执行正文。新工程对应 ProgPou，声明用 local_labels 或 global_labels。"},
          "source_plc_model": model, "source": text,
          "language": {"enum": ["st", "inline_st"], "default": "st"}, "device_points": {"type": "object",
              "maxProperties": 64, "additionalProperties": {"type": "integer", "minimum": 0}}},
         ["plc_model", "st_text"], {"not": {"required": ["gx3_ref", "path"]}}),
        ("validate_gx3_ladder", "按 iQ-F/iQ-R 型号预检梯形图 JSON。supported_ops 列出离线网格合成能力。"
         "write_path=bodyMLD 时另见 body_mld_capabilities，需要 GX Works3 原生导入及编译确认。"
         "扩展包括浮点与字符串比较、I[n] 中断指针、branches、扩展输出、Inline ST、fb_call 和 fun_call。" + LD_CREATE_GUIDANCE,
         {"plc_model": model, "rungs": rungs}, ["plc_model", "rungs"], {}),
        ("get_gx3_fbd_context", "按自然语言需求、CPU 和已有工程返回 FBD/LD 编写上下文、可用块和引脚类型。"
         "用返回的编写约定生成逻辑连接图，再把原需求和完整候选传给 author_gx3_fbd。",
         {**fbd_target, "new_pous": {**fbd_pous, "minItems": 0},
          "block_names": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1,
                          "description": "按块名读取所需接口，如 [\"TON\"]。省略时浏览全部。"},
          "block_offset": {"type": "integer", "minimum": 0, "default": 0}},
         ["plc_model", "requirement"], fbd_selectors),
        ("create_gx3_project", "仅 local 模式。无头新建 .gx3 并可写入 ST 或梯形图、软元件注释和编译。" + LD_CREATE_GUIDANCE +
         "ST 主程序 ProgPou 的正文放顶层 st_text。直接交付编译版可用 compile_after_create=true。分步编译时本步用中间路径，最终路径留给编译发布。"
         "梯形图用 language=ladder、initial_rungs=[{conditions:{kind:'no',device:'X0'},outputs:[{op:'OUT',device:'Y0'}]}]。"
         "基础梯级用离线网格合成，扩展梯级自动用 GX Works3 原生 bodyMLD 导入并编译、冷重开。"
         "交付 LD/ST 时请传 device_comments，为用到的 X/Y/M/D/T/C 等软元件填写中文短注释。"
         "LD 还应填写 initial_rungs[i].comment 行声明。核对回执的注释计数和 comment_warnings。"
         "LD、ST 和 FBD/LD 按本机型号菜单开放。无头 SFC 返回 unsupported_headless_sfc，参数专用远程头站返回 parameter_only_target。"
         "SFCPU/PSFCPU 可新建受保护空工程并返回路径。写入源码、声明、注释或编译须在 GX Works3 中操作。",
         {"plc_model": model, "output_path": output, "language": {"enum": ["st", "ladder", "fbd", "sfc"], "default": "st"},
          **declarations, "new_pous": {**edit_pous, "description": "创建时可随 ST 主程序提交额外 ST POU。"
                                       "LD FB 必须留到 edit_gx3_project，按该 POU 指定的语言提交。"},
          "initial_st_text": {**st, "description": "兼容字段，与 st_text 二选一。"},
          "st_text": {**st, "description": "沿用预检的 ST 正文，支持声明导入的 CPU 同时提交 structs、"
              "global_labels、local_labels、new_pous。" + ST_GUIDANCE}, "initial_rungs": rungs, "device_comments": comments,
          "compile_after_create": {**flag(), "description": "创建后编译并冷重开成功后再发布。"},
          "verify_output": verify_output},
         ["plc_model", "output_path"], {"not": {"required": ["st_text", "initial_st_text"]}}),
        ("edit_gx3_project", "仅 local 模式。写入 ST、Inline ST、LD 梯级（ld_rungs.mode=replace/append）、LD 操作数和软元件注释到新 .gx3。"
         "交付 LD/ST 时请用 device_comments 补齐所用软元件的中文短注释，并为 LD 梯级填写 ld_rungs.rungs[i].comment 行声明。"
         "核对回执的注释计数和 comment_warnings。"
         "扩展梯级自动用原生 bodyMLD，append 保留旧梯级、行声明及 Inline ST，成功后已编译。"
         "支持声明导入的 CPU 可写入 structs、global_labels 和现有 ST POU 或 LD Program 的 local_labels，"
         "并通过 new_pous 添加 ST Program、FB、Function 或普通 LD FB。Function 必须给 return_type。"
         "逐个保留用户指定的 POU 语言，允许明确要求的混合语言。遇限需先报告并经用户确认才能换语言。"
         "LD 可用独占梯级 fb_call 调用已声明的 FB 实例并绑定引脚及 EN/ENO，也可用 fun_call 调用 Function。"
         "LD 局部 VAR 可独立编辑，也可随 bodyMLD 一起编辑。单 LD 源可省略 ld_rungs.source。注释 null 表示删除。",
         {**handle, **declarations, "new_pous": edit_pous, "output_path": output, "st_edits": edits(st_edit, ["st_text"]),
          "inline_st_edits": edits(st_edit, ["block_id", "st_text"]),
          "ld_operand_edits": edits({"source": text, "block_id": text, "position": {"type": "array", "minItems": 2,
              "maxItems": 2, "items": {"type": "integer", "minimum": 0}}, "operand_index": {"type": "integer", "minimum": 0},
              "replacement": {"oneOf": [text, {"type": "integer"}]}},
              ["block_id", "position", "operand_index", "replacement"]),
          "ld_rungs": {"type": "object", "oneOf": [
                       {"required": ["rungs"], "not": {"required": ["contact"]}},
                       {"required": ["source", "contact"], "not": {"anyOf": [{"required": ["mode"]}, {"required": ["rungs"]}]}}],
                       "additionalProperties": False,
                       "description": "编辑已有普通 LD FB 时按 LD、ST 和 Inline ST 核对调用。若未调用，"
                                      "需要唯一已调度的 LD Program 临时接线并恢复。无法确认调用关系时停止自动转换。",
                       "properties": {"source": text, "mode": {"enum": ["replace", "append"], "default": "replace"},
                                      "contact": {"type": "object", "additionalProperties": False,
                                                  "description": "翻转普通 LD FB 左母线上唯一的局部 BOOL 触点，填原极性，不同时传 mode 或 rungs。",
                                                  "required": ["block_id", "symbol", "expected"],
                                                  "properties": {"block_id": text, "symbol": text,
                                                                 "expected": {"enum": ["no", "nc"]}}},
                                      "rungs": rungs}},
          "device_comments": {**comments, "minProperties": 1}, "allow_static_errors": flag(),
          "verify_output": verify_output, "compile_after_edit": {**flag(), "description": "修改后若尚未编译，编译并冷重开成功后再发布。"}},
         ["output_path"], {**source_choice, "anyOf": [{"required": [key]} for key in
             ("st_edits", "inline_st_edits", "ld_operand_edits", "ld_rungs", "device_comments", *declarations)]}),
        ("compile_gx3_project", "仅 local 模式。隔离编译并冷重开 .gx3，默认启用 check_program。给 save_output_path 才发布成品。"
         "长任务建议指定 save_output_path 和 request_key，保存输入副本和回执，断线后先用 get_gx3_compile_status 查询。"
         "场景需 request_key，按编译各阶段和各场景的总时长设置客户端超时或减少单次场景数。"
         "明确要求行为验证时可随 request_key 传 scenarios。每组 id 唯一且至少有一项断言，在冷重开通过的成品上分别启动 Simulator3。"
         "原场景复测传 recheck_of=原 request_key，改变场景传 scenarios，二者互斥。两者均用新 request_key 和新 save_output_path。"
         "按 engineering_delivery.goal_status 判断交付目标，status 只反映编译。"
         "查看 compile、cold_reopen 和 static_diagnostics。timeout 为每个无头阶段的秒数，15 到 180 秒，默认 90。",
         {**handle, "save_output_path": output, "request_key": REQUEST_KEY_SCHEMA, "scenarios": scenarios,
          "recheck_of": {**REQUEST_KEY_SCHEMA, "description": "原封不动复用已发布请求的场景。与 scenarios 互斥，当前 request_key 必须是新值。"},
          "export_xml": flag(), "check_program": flag(True), "verify_output": verify_output,
          "timeout": {"type": "integer", "minimum": 15, "maximum": 180, "default": 90}}, [],
         {**source_choice, "not": {"required": ["scenarios", "recheck_of"]},
          "dependentRequired": {"request_key": ["save_output_path"], "scenarios": ["request_key", "save_output_path"],
                                "recheck_of": ["request_key", "save_output_path"]}}),
        ("author_gx3_fbd", "仅 local 模式。提交从 get_gx3_fbd_context 生成的 FBD/LD 连接图。"
         "networks 提供具名节点及端口连接，布局和布线由工具生成。local_labels 是目标 Program 的 VAR 声明，"
         "new_pous 可提供新的 ST 功能块定义。用 symbol_edits 按已有 local_id 改操作数。"
         "先修正 diagnostics，再重提完整候选。工程经原生编译和独立重开后发布到新路径。",
         {**fbd_target, "candidate": fbd_candidate, "output_path": output, "verify_output": verify_output,
          "timeout": {"type": "integer", "minimum": 15, "maximum": 180, "default": 90}},
         ["plc_model", "requirement", "candidate", "output_path"], fbd_selectors),
        (GX3_SCENARIO_TOOL, "仅 local 模式。用已编译的可编程非安全 iQ-F/iQ-R 工程 gx3_ref 或 path 启动独立 Simulator3，"
         "按步骤写 X/M/Y/B/L 位或 D/W/R 字、等待、读取并断言。只在适配器自建的仿真会话写入，禁止写 SM/SD 或连接真实 PLC。"
         "每步等待最多 15000 ms，累计最多 45000 ms。原生超时默认 180 秒、上限 300 秒，客户端应留足余量，独立场景无恢复查询。"
         "无断言时为 executed，仅读回自己写入的值为 self_written_only。检查 verified、steps、failed_step、simulation.stopped 和 coverage。"
         "先验证正常流程，再依据覆盖缺口安排独立的联锁与故障响应场景。",
         {**handle, "steps": scenario_steps, "timeout": scenario_timeout},
         ["steps"], source_choice),
        (GX3_COMPILE_STATUS_TOOL, "仅 local 模式。按 request_key 查询同一工作区的 GX3 编译回执，无需选择工程。"
         "已知场景名且需要原始观测时，首次查询就同时传 request_key 和 scenario_id。省略场景名时返回汇总。"
         "outcome_unknown 表示结果待核实。查询不会再次编译或仿真。",
         {"request_key": REQUEST_KEY_SCHEMA, "scenario_id": scenario_id}, ["request_key"], {}),
    )
    for name, description, properties, required, constraints in definitions:
        if name in (*GX3_FILE_TOOL_NAMES, GX3_COMPILE_STATUS_TOOL):
            description += (" 编译后按 native_summary 分别报告错误、编译警告、程序检查警告及警告合计。"
                            "未启用检查或计数未知时不得报告零警告。")
        def handler(context, arguments, name=name):
            if (name == GX3_SCENARIO_TOOL or "scenarios" in arguments or "recheck_of" in arguments) and not context.allow_gx3_scenario:
                raise ToolPreconditionError("PERMISSION_DENIED", "Simulator3 场景需要 MCP --mode local。")
            if name in (*GX3_FILE_TOOL_NAMES, GX3_COMPILE_STATUS_TOOL) and not context.allow_gx3_file_output:
                raise ToolPreconditionError("PERMISSION_DENIED", "GX3 文件产出与编译回执查询需要 MCP --mode local。")
            if context.inspection is None:
                raise ToolPreconditionError("INSPECTION_UNAVAILABLE", "当前主机未提供 GX3 分析服务。")
            return context.inspection.gx3_authoring.invoke(name, arguments)

        registry.register(ToolDefinition(name, description, {
            "type": "object", "properties": properties, "required": required, "additionalProperties": False, **constraints,
        }, handler))


def _gxw2_ui_properties(name):
    text = {"type": "string", "maxLength": 512}
    optional_text = {"type": ["string", "null"], "maxLength": 512}
    flag = {"type": "boolean"}
    locale = {key: {"type": ["integer", "null"]} for key in
              ("system_acp", "system_ui_language", "user_ui_language")}
    fingerprint = {**locale, "executable": {"type": ["string", "null"]},
                   "software_version": optional_text, "native_ui_language": optional_text}

    def record(fields, *, nullable=False):
        return {"type": ["object", "null"] if nullable else "object",
                "required": list(fields), "properties": fields}

    def rows(items, limit):
        return {"type": "array", "items": items, "maxItems": limit}

    status_sample = {"texts": rows(text, 16), "cpu_candidates": rows(text, 16),
                     "codepage_candidates": rows({"type": "integer"}, 16)}
    if name == "save_gxworks2_ui_profile":
        return {"profile_path": {"type": "string"}, "fingerprint": record(fingerprint),
                "updated_at": text, "sample_counts": record({key: {"type": "integer", "minimum": 0, "maximum": 12}
                    for key in ("title_patterns", "dialog_samples", "statusbar_samples")}),
                "read_only": {"const": False}, "diagnostics_only": {"const": True}}
    window = {"handle": {"type": "integer"}, "process_id": {"type": "integer"},
              "class_name": text, "title": optional_text}
    button = {"control_id": {"type": "integer"}, "text": text}
    dialog_sample = {"title": text, "static_text": rows(text, 16), "buttons": rows(record(button), 16)}
    dialog = {**window, "static_text": rows(text, 16), "enabled": flag, "controls": rows(record({
        **button, "text": optional_text, "class_name": text, "enabled": flag, "visible": flag}), 16)}
    snapshot = {"foreground": record(window, nullable=True),
                "session": record({**window, "project_open": flag, "native_ui_language": optional_text}),
                "dialogs": rows(record(dialog), 8),
                "statusbar": record({**status_sample, "status": {"enum": ["observed", "unavailable"]}}, nullable=True)}
    profile = {"schema_version": {"const": 1}, "fingerprint": record(fingerprint), "updated_at": text,
               "title_patterns": rows(text, 12), "dialog_samples": rows(record(dialog_sample), 12),
               "statusbar_samples": rows(record(status_sample), 12)}
    return {"mode_used": {"enum": ["live", "cache"]}, "host_locale": record(locale),
            "cache_status": {"enum": ["hit", "miss", "stale"]}, "fingerprint": record(fingerprint),
            "native_ui_language_observed_live": flag, "cached_profile": record(profile, nullable=True),
            "live_snapshot": record(snapshot, nullable=True), "read_only": {"const": True},
            "diagnostics_only": {"const": True}}


def output_schema(name):
    """MCP output contracts; provider function schemas remain unchanged."""
    axis = {"type": "object", "required": ["number", "unit_code", "unit_multiplier",
            "pulses_per_revolution", "travel_per_revolution_raw", "speed_limit_raw"]}
    axis_result = {"output_path": {"type": "string"}, "changed": {"type": "boolean"},
                   "before": axis, "after": axis, "validation": {"const": "offline_readback"}}
    cam_project = {
        "template_path": {"type": "string"}, "hardware_configuration": {"enum": ["inherited_from_template", "configured"]},
        "output_path": {"type": ["string", "null"]}, "published": {"type": "boolean"},
        "output_policy": {"enum": ["preview", "checked", "draft"]}, "point_count": {"type": "integer"},
        "axes": {"type": "array", "items": axis}, "motion_check": {"type": "object"},
        "preserved_cam_numbers": {"type": "array", "items": {"type": "integer"}},
        "cams": {"type": "array", "minItems": 1, "items": {"type": "object",
                 "required": ["cam_number", "point_count", "cycle_length", "stroke", "sampling",
                              "motion_check", "sampled_dynamics"]}},
        "validation": {"const": "offline_readback"}}
    motion = {"path": {"type": "string"}, "model": {"type": "string"}, "module_member": {"type": ["string", "null"]},
              "motion": {"type": "object"}}
    data_properties = {
        "inspect_motion_project": {**motion, "next_position": {"type": ["integer", "null"]}},
        "configure_motion_project": {**motion, "output_path": {"type": ["string", "null"]},
                                     "published": {"type": "boolean"}, "changed": {"type": "boolean"},
                                     "validation": {"const": "offline_readback"}},
        "audit_plc_communication": {"projects": {"type": "object"}, "network_findings": {"type": "array"}},
        "rewrite_pcw_axis_parameters": axis_result,
        "create_pcw_project": {**cam_project, "model": {"enum": ["QD77MS2", "QD77MS4", "QD77MS16"]},
                               "cam_storage_bytes": {"type": "integer", "minimum": 16, "maximum": 262144}},
        "create_gx3_cam_project": {**cam_project, "model": {"const": "RD77GF4"}, "module_member": {"type": "string"},
                                   "cam_storage_estimated": {"type": "boolean"},
                                   "cam_storage_bytes": {"type": "integer", "minimum": 2048, "maximum": 3145728}},
        "rewrite_gx3_axis_parameters": {**axis_result, "module_member": {"type": "string"}},
        "rewrite_plc_ethernet": {"output_path": {"type": "string"}, "changed": {"type": "boolean"},
                                 "before": {"type": "object"}, "after": {"type": "object"},
                                 "validation": {"const": "offline_readback"}},
        "diagnose_cam_curve": {"point_count": {"type": "integer"}, "diagnostics": {"type": "object"},
                               "interpolation": {"enum": ["linear_coordinate_table", "linear_stroke_table",
                                                             "standard_stroke_curve", "none"]}},
        "adjust_cam_curve": {"output_path": {"type": ["string", "null"]}, "point_count": {"type": "integer"},
                             "published": {"type": "boolean"}, "output_policy": {"enum": ["preview", "checked", "draft"]},
                             "sampling": {"type": "object"}, "motion_check": {"type": "object"},
                             "design": {"type": "object"}, "exported_linear_table": {"type": "object"},
                             "sampled_dynamics": {"type": "object"}, "validation": {"const": "offline_readback"}},
        'inspect_native_environment': {'status': {'type': 'string'}, 'capabilities': {'type': 'object'}},
        'configure_native_environment': {'status': {'type': 'string'}, 'capabilities': {'type': 'object'}},
        'inspect_gxw_project': {'source_ref': {'type': ['string', 'null']},
            'cpu_menu': {'type': 'string'}, 'programs': {'type': 'array'},
            'write_backend': {'const': 'offline'}, 'native_required': {'const': False}},
        "get_current_project": {"selection_status": {"enum": ["none", "selected"]},
            "project": {"type": ["object", "null"]}, "next_actions": {"type": "array"}},
        "read_official_manual_pages": {
            "manual_id": {"type": "string"}, "manual_number": {"type": "string"}, "revision": {"type": "string"},
            "official_url": {"type": "string"}, "cache_path": {"type": "string"},
            "total_pages": {"type": "integer", "minimum": 1},
            "pages": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
                "type": "object", "required": ["pdf_page", "text"], "properties": {
                    "pdf_page": {"type": "integer", "minimum": 1}, "text": {"type": "string"},
                    "text_truncated": {"type": "boolean"}, "image_path": {"type": "string"}}}},
        },
        "list_gxworks2_sessions": {"gx_works2_installed": {"type": "boolean", "description": "后端是否找到了 GD2.exe。"},
            "gx_works2_executable": {"type": ["string", "null"], "description": "检测到的完整可执行文件路径，未找到时为 null。"},
            "sessions": {"type": "array", "items": {"type": "object", "properties": {
                "project_open": {"type": ["boolean", "null"], "description": "该窗口是否打开工程，无法确认时为 null。"}}}},
            "selection_status": {"enum": ["none", "candidate", "ambiguous"]}},
        "read_gxworks2_snapshot": {"source_ref": {"type": "string"}, "cpu_menu": {"type": "string"},
            "plc_model": {"type": "string"}, "program_name": {"type": "string"},
            "coverage": {"type": "object"}, "step_width": {"type": ["object", "null"]},
            "editable": {"const": False}, "read_at": {"type": "string"}},
        "inspect_gxworks2_csv_files": {"source_ref": {"type": "string"}, "kind": {"const": "csv_file_snapshot"},
            "plc_model": {"type": "string"}, "program_name": {"type": "string"},
            "origin": {"type": "object"}, "coverage": {"type": "object"},
            "step_width": {"type": ["object", "null"]},
            "editable": {"const": False}, "read_at": {"type": "string"}},
        "list_simulator_targets": {"targets": {"type": "array"}, "available": {"type": "boolean"}},
        "connect_simulator": {"targets": {"type": "array"}, "available": {"type": "boolean"}},
        "get_simulator_status": {"target_ref": {"type": "string"}, "values": {"type": "object"},
            "run_state": {"enum": ["run", "not_running"]}, "program_correspondence": {"const": "unverified"}},
        "read_simulator_devices": {"target_ref": {"type": "string"}, "values": {"type": "object"},
            "program_correspondence": {"const": "unverified"}},
    }
    if name in {"write_simulator_devices", "run_simulator_scenario"}:
        common = {"target_ref": {"type": "string"}, "route": {"const": "GX Simulator2"},
                  "plc_model": {"type": "string"}, "physical_plc": {"const": False},
                  "program_correspondence": {"const": "unverified"}, "evidence_boundary": {"type": "string"}}
        data_properties["write_simulator_devices"] = {
            **common, "writes": {"type": "object"}, "written": {"type": "integer"}, "values": {"type": "object"}}
        data_properties["run_simulator_scenario"] = {
            **common, "status": {"enum": ["passed", "failed", "error", "unavailable", "executed"]},
            "verification_status": {"enum": ["passed", "failed", "blocked", "unverified", "self_written_only"]},
            "verified": {"type": "boolean"},
            "passed": {"type": "boolean"}, "code": {"type": ["string", "null"]},
            "failed_step": {"type": ["integer", "null"]}, "steps": {"type": "array"},
            "results": {"type": "array"}, "coverage": {"type": "object"}}
    properties = (_gxw2_ui_properties(name) if name in {"inspect_gxworks2_ui", "save_gxworks2_ui_profile"}
                  else data_properties.get(name, {}))
    from agent_runtime.tool_policy import GX3_TOOL_NAMES
    if name in GX3_TOOL_NAMES:
        from .gx3_output_schema import gx3_output_schema
        return gx3_output_schema(name)
    if name in {"prepare_simulator_scenario", "start_simulator_trace", "get_simulator_trace", "stop_simulator_trace"}:
        properties = {
            "view_ref": {"type": "string"}, "url": {"type": "string"},
            "schema_version": {"const": 1}, "view_id": {"type": "string"},
            "config": {"type": "object", "description": "规范化的信号、展开地址、采样周期及计划事件。"},
            "source": {"type": "object", "description": "观察来源、目标及程序对应关系。"},
            "binding": {"type": "object"}, "status": {"type": "string"}, "error": {"type": "string"},
            "revision": {"type": "integer"}, "sequence": {"type": "integer"},
            "sample_count": {"type": "integer", "description": "累计采样数，包含已移出的旧样本。"},
            "dropped_samples": {"type": "integer"}, "elapsed_ms": {"type": "integer"},
            "latest": {"type": ["object", "null"], "description": "最近一次采样；尚无采样时为 null。",
                       "properties": {"seq": {"type": "integer"}, "at_ms": {"type": "integer"},
                           "read_at": {"type": "string"}, "values": {"type": "object"},
                           "errors": {"type": "object"}, "case": {"type": "string"}},
                       "required": ["seq", "at_ms", "read_at", "values", "errors", "case"]},
            "samples": {"type": "array", "maxItems": 0, "description": "摘要中为空；完整序列由 URL 对应的视图提供。"},
        }
        if name == "prepare_simulator_scenario":
            properties.update(suite={"type": "object"}, execution_started={"const": False}, next_step={"type": "string"})
    if name in {"read_native_device_assignments", "compare_native_compiled_code", "locate_native_code_steps"}:
        properties = {"snapshot": {"type": "object"}, "compilation": {"type": "object"},
                      "public_check": {"type": "object"}, "diagnostic_projection": {"type": "object"},
                      "inspection": {"type": "object", "required": ["source_context", "execution_correspondence", "assignments", "locations", "saved_code"]}}
    required = list(properties)
    optional = {}
    if name in {"write_simulator_devices", "run_simulator_scenario"}:
        optional = {
            "write_outcome": {"const": "unknown"},
            "outcome_unknown": {"const": True, "description": "丢失写入回执，可能已有部分或全部写入生效。"},
            "retry_safe": {"const": False, "description": "禁止自动重放，核对仿真目标后读回。"},
            "requested_devices": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "next_actions": {"type": "array"},
        }
    return {"type": "object", "required": ["ok", "tool"], "properties": {
        "ok": {"type": "boolean"}, "tool": {"type": "string"},
        "data": {"type": "object", "properties": {**properties, **optional}},
        "error": {"type": "object", "required": ["code", "message"], "properties": {
            "code": {"type": "string"}, "message": {"type": "string"}, "next_actions": {"type": "array"}, **optional}}},
        "allOf": [{"if": {"properties": {"ok": {"const": True}}},
                   "then": {"required": ["data"], "properties": {"data": {"required": required}}},
                   "else": {"required": ["error"]}}]}
