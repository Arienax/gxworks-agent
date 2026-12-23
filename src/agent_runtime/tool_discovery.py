# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Rank the current engineering catalog. No PLC knowledge lookup or project load."""
from __future__ import annotations

import re
import unicodedata

from agent_runtime.tool_policy import (
    BUS_MOTION_FILE_TOOLS, BUS_MOTION_TOOLS, GX2_REQUEST_TOOLS, GX3_FILE_TOOL_NAMES,
    GX3_TOOL_NAMES, LIVE_EDITOR_TOOL_NAMES, LIVE_EDITOR_WRITE_TOOL_NAMES, SIMULATOR2_WRITE_TOOLS, SOURCE_TOOL_NAMES,
)
from agent_runtime.tool_registry import tool_context_requirement
from plc.target_identity import PLATFORM_GXWORKS2, PLATFORM_GXWORKS3, target_platform


_SHARED = {"export_project_review", "inspect_native_environment", "configure_native_environment", "search_plc_manual",
           "read_official_manual_pages", "gxworks_read_context_unit", *BUS_MOTION_TOOLS}
_PROJECT = {"list_projects", "create_project", "select_project", "import_gxw_project",
            "get_current_project", "get_project_spec", "update_project_spec", "confirm_project_spec"}
_RECEIPTS = {"get_operation_status", "get_gx3_compile_status", "get_project_artifacts", "export_project_review"}
_DESIGN = {"get_design_context", "propose_design_plan", "confirm_design_plan", "get_generation_context"}
_MANUALS = {"search_plc_manual", "read_official_manual_pages", "gxworks_read_context_unit"}
_NATIVE = {"execute_native_engineering", "import_current_program_to_gxworks2",
           "pause_native_engineering_session", "get_native_engineering_session"}
_CATEGORIES = {
    "project": _PROJECT, "delivery": _RECEIPTS, "generation": _DESIGN, "manual": _MANUALS,
    "native": _NATIVE, "editor": LIVE_EDITOR_TOOL_NAMES, "motion": BUS_MOTION_TOOLS,
}

# Aliases express engineering intent. Names, descriptions and schemas come from the adapter.
_CREATE_CAMS = ("新建凸轮 创建凸轮 生成凸轮 新增凸轮 追加凸轮 多凸轮 空白模板 新建电子凸轮 创建电子凸轮 生成电子凸轮 "
                "カム新規 カム作成 複数カム create add append blank template multiple cams")
_AXIS_EDITS = ("修改轴参数 轴参数修改 设置轴参数 每转脉冲数 每转移动量 速度上限 軸パラメータ変更 "
               "軸パラメータを変更 速度制限値 pulse pulses revolution pr.2 pr.3 pr.8")
_AXIS_PHRASES = ("change axis", "update axis", "edit axis", "set axis")
_PHRASES = {
    "create_fbd_candidate": ("create st fb", "create fbd fb", "new st fb", "new fbd fb", "st fb 作成"),
    "edit_gxw_project": ("create ladder fb", "new ladder fb", "ラダー fb 作成"),
    "inspect_motion_project": ("read axis", "inspect axis", "list cams", "cam list"),
    "rewrite_pcw_axis_parameters": _AXIS_PHRASES,
    "rewrite_gx3_axis_parameters": _AXIS_PHRASES,
}
_TERMS = {
    "export_project_review": "git 工程审阅 审阅目录 版本差异 导出文本 レビュー 差分 テキスト出力 review directory export diff",
    "inspect_motion_project": ("读取运动工程 查看轴参数 读取轴参数 读取pr. 查看pr. 凸轮清单 凸轮列表 检查定位数据 插补轴 读取多轴插补 "
                               "块启动 同步控制 标记检测 伺服 simple motion inspect interpolation pcw rd77gf4 qd77ms "
                               "カム カム一覧 軸パラメータ 補間 読取"),
    "rewrite_pcw_axis_parameters": _AXIS_EDITS,
    "rewrite_gx3_axis_parameters": _AXIS_EDITS,
    "configure_motion_project": "配置运动工程 修改定位数据 多轴插补 直线插补 圆弧插补 螺旋插补 特殊定位 跳转 循环 JUMP LOOP LEND 速度位置切换 块启动 伺服分配 同步控制 系统设置 标记检测 回原点 齿轮 离合器 同步编码器 指令生成轴 simple motion configure positioning interpolation helical circular block start encoder pcw rd77gf4 qd77ms 位置決め 円弧補間 直線補間 同期制御",
    "create_gx3_cam_project": _CREATE_CAMS + " rd77gf4",
    "create_pcw_project": _CREATE_CAMS + " 新建pcw 生成pcw 新規作成 空のテンプレート simple motion qd77ms",
    "adjust_cam_curve": "修改凸轮 调整凸轮 电子凸轮 追剪 约束采样 凸轮预览 電子カム 制約付きサンプリング cam constrained sampling flying shear rd77gf4 qd77ms",
    "diagnose_cam_curve": "凸轮诊断 诊断凸轮 诊断电子凸轮 カム診断 カムを診断 電子カム 診断 cam diagnose diagnostics rd77gf4 qd77ms",
    "list_projects": "工程列表 已保存工程 项目列表 プロジェクト一覧 list projects saved projects",
    "select_project": "选择工程 切换工程 切り替え 選択 select switch",
    "create_project": "新建工程 创建项目 新規作成 new project create project",
    "get_current_project": "当前工程 当前选择 現在のプロジェクト current project",
    "import_gxw_project": "导入工程 导入gxw 取り込み import",
    "get_operation_status": "交付 回执 提案 进度 重连 运行记录 恢复 断线 请求标识 检查结果 承認状況 再接続 実行結果 検証結果 受付 receipt status proposal recover delivery reconnect run_ids request_key",
    "get_gx3_compile_status": "交付 编译结果 回执 查询编译 重连 恢复 断线 观测 进度 编译状态 再接続 コンパイル結果 観測値 receipt status recover observations reconnect scenario_id request_key",
    "get_project_artifacts": "产物 成品路径 文件路径 成果物 保存先 artifacts output paths",
    "get_design_context": "设计方案 方案对比 設計 比較 design approaches",
    "get_generation_context": "生成上下文 生成程序 自保持 编写 新建梯形图 自己保持 生成 コンテキスト generate generation self-hold latch context",
    "create_program_candidate": "提交梯形图 梯形图候选 提交候选 ラダー候補 submit ladder candidate",
    "patch_program": "修改梯级 局部修改 ラダー修正 patch rung",
    "inspect_gxw_project": "FB 功能块 实例 引脚 盘点 检视 离线读取 读取工程 工程清单 项目清单 構成 一覧 オフライン 読み込み inspect inventory open offline",
    "inspect_gx3_project": "盘点 检视 离线读取 读取工程 工程清单 声明 标签 構成 一覧 宣言 読み込み inspect inventory declarations labels open",
    "list_gxworks2_sessions": "列出窗口 打开窗口 窗口列表 安装路径 窗口 会话 ウィンドウ ウィンドウ一覧 起動中 windows sessions installation",
    "read_gxworks2_snapshot": "程序快照 注释快照 スナップショット snapshot",
    "inspect_gxworks2_csv_files": "导出文件 注释csv 読込 csv comments",
    "read_network": "读取网络 梯级详情 ネットワーク network rung",
    "get_diagnostics": "双线圈 重复线圈 重复写入 多重写入 写入冲突 静态诊断 诊断 二重コイル 重複書き込み 診断 duplicate coil multiple writes diagnostics",
    "lint_gx3_project": "双线圈 重复线圈 重复写入 多重写入 写入冲突 静态检查 互锁 扫描顺序 二重コイル 重複書き込み インターロック duplicate coil multiple writes lint interlock conflict",
    "trace_gx3_device": "追踪 追溯 交叉引用 写入位置 谁写 线圈来源 書き込み箇所 クロスリファレンス 追跡 trace writes writer cross-reference",
    "read_gx3_source": "读取源码 源码 正文 ST标签 引用 ソース 読み出し ラベル参照 source code st references",
    "read_gxw_source": "读取源码 源码 离线编辑 声明 ソース source code",
    "read_st_project": "读取st st源码 st程序 ST交叉引用 读写位置 stソース クロスリファレンス st source references cross-reference",
    "read_fbd_project": "读取fbd 功能块图 fbd図 fbd graph",
    "read_sfc_project": "读取sfc 顺序功能图 sfc図 sfc chart",
    "create_st_candidate": "提交st st候选 st候補 st candidate",
    "create_fbd_candidate": "新建FB 新建功能块 新建stfb 创建stfb 新建fbdfb 创建fbdfb stfb st功能块 create_st_fb create_fb 提交fbd fbd候选 fbd候補 fbd candidate",
    "create_sfc_candidate": "提交sfc sfc候选 sfc候補 sfc candidate",
    "get_gx3_st_context": "st上下文 st工艺范例 编写st 结构化文本 用例 st作例 st context structured text examples",
    "validate_gx3_st": "st预检 校验st st语法 结构化文本 st検証 構造化テキスト st syntax validate structured text",
    "validate_gx3_ladder": "梯形图预检 校验梯形图 ラダー検証 ラダー ladder ld preflight",
    "get_gx3_fbd_context": "fbd上下文 编写上下文 fbd/ld 可用块 引脚 端子 ブロック一覧 fbd context pins catalog",
    "author_gx3_fbd": "绘制fbd 编写fbd 画布 ブロック配置 author fbd canvas",
    "create_gx3_project": "新建工程 创建工程 新規作成 new project create",
    "edit_gx3_project": "修改 编辑 另存 标签 変更 編集 edit modify replace",
    "edit_gxw_project": "梯形图FB 梯形图功能块 新建功能块 create_ladder_fb wire_ladder_fb rewire_ladder_fb 接线 重接 联合修改 联合编辑 离线修改 編集 修正 edit modify",
    "compile_gx3_project": "编译 冷重开 发布 复测 重新验证 保存成品 再検証 再オープン コンパイル コールド 保存先 compile publish publishing reopen recheck recheck_of save_output_path",
    "compile_project": "离线编译 本地编译 梯形图编译 离线梯形图 オフラインコンパイル offline compile core",
    "execute_native_engineering": "可见新建功能块 create_ladder_fb create_st_fb 原生编译 冷重开 原生保存 可见批次 ネイティブ コンパイル compile native reopen visible batch",
    "search_plc_manual": "查手册 说明书 指令 软元件 错误码 命令 マニュアル エラーコード manual instruction operand",
    "read_official_manual_pages": "读取手册 页码 页面 手册原文 ページ pdf pages manual_id",
    "read_active_st": "当前编辑器 活动st 选中代码 アクティブ 選択範囲 active st editor selection",
    "read_gxworks2_active_st": "当前编辑器 活动st 选中代码 アクティブ 選択範囲 active st editor selection",
    "read_live_ladder": "当前梯形图 在线梯形图 ラダー画面 live ladder",
    "replace_active_st": "替换选区 置換 replace selection",
    "edit_st_selection": "替换选区 置換 replace selection",
    "apply_live_ladder_diff": "修改当前梯形图 ラダー変更 apply diff",
    "prepare_simulator_scenario": "测试计划 仿真方案 准备场景 激励 断言 テスト計画 シナリオ 作成 prepare scenario stimulus test plan",
    "run_simulator_scenario": "执行场景 执行测试 运行测试 多步激励 仿真测试 断言 执行方案 シナリオ 実行シナリオ シナリオ実行 アサーション execute scenario simulate assertions stimuli",
    "write_simulator_devices": "写入软元件 修改软元件 写软元件 写入仿真 修改仿真值 置位 デバイス書込 書き込み write set devices values",
    "run_gx3_simulator_scenario": "执行场景 仿真测试 激励 断言 シナリオ 実行 アサーション scenario simulate assertions stimuli",
    "read_gx3_simulator_devices": "仿真快照 启动采样 デバイス読出し simulator snapshot devices",
    "list_simulator_targets": "仿真目标 接続先 targets",
    "connect_simulator": "连接仿真 接続 connect",
    "read_simulator_devices": "读取软元件 实时值 デバイス読出し devices values",
    "start_simulator_trace": "波形 采样 示波器 トレース 波形 waveform timeline sample",
    "get_simulator_trace": "查看波形 读取波形 查看采样 波形取得 get trace",
    "stop_simulator_trace": "停止采样 停止波形 計測停止 stop trace",
}
_NEXT = {
    "inspect_motion_project": ("configure_motion_project", "diagnose_cam_curve",
                               "rewrite_pcw_axis_parameters", "rewrite_gx3_axis_parameters"),
    "configure_motion_project": ("inspect_motion_project", "diagnose_cam_curve"),
    "create_pcw_project": ("diagnose_cam_curve", "adjust_cam_curve", "rewrite_pcw_axis_parameters"),
    "create_gx3_cam_project": ("diagnose_cam_curve", "adjust_cam_curve", "rewrite_gx3_axis_parameters"),
    "list_projects": ("select_project", "create_project"),
    "select_project": ("get_current_project", "get_generation_context"),
    "create_project": ("get_generation_context", "get_design_context"),
    "get_design_context": ("propose_design_plan",), "propose_design_plan": ("confirm_design_plan",),
    "confirm_design_plan": ("get_generation_context",),
    "get_generation_context": ("create_program_candidate", "create_st_candidate", "create_fbd_candidate",
                               "create_sfc_candidate", "edit_gxw_project"),
    "inspect_gxw_project": ("get_current_program_info", "get_diagnostics", "read_st_project", "read_fbd_project",
                            "read_sfc_project"),
    "list_gxworks2_sessions": ("read_gxworks2_snapshot", "read_gxworks2_active_st", "read_live_ladder"),
    "read_gxworks2_snapshot": ("get_current_program_info", "read_network", "get_diagnostics"),
    "inspect_gx3_project": ("read_gx3_source", "trace_gx3_device", "lint_gx3_project"),
    "get_gx3_st_context": ("validate_gx3_st",),
    "get_gx3_fbd_context": ("author_gx3_fbd",),
    "create_gx3_project": ("edit_gx3_project", "compile_gx3_project"),
    "edit_gx3_project": ("lint_gx3_project", "compile_gx3_project"),
    "compile_gx3_project": ("get_gx3_compile_status", "run_gx3_simulator_scenario"),
    "search_plc_manual": ("read_official_manual_pages",),
    "list_simulator_targets": ("get_simulator_status", "read_simulator_devices"),
    "connect_simulator": ("read_simulator_devices", *SIMULATOR2_WRITE_TOOLS, "start_simulator_trace"),
    "prepare_simulator_scenario": ("connect_simulator", "run_simulator_scenario"),
    "write_simulator_devices": ("read_simulator_devices", "run_simulator_scenario"),
    "run_simulator_scenario": ("read_simulator_devices", "get_simulator_trace"),
    "start_simulator_trace": ("get_simulator_trace", "stop_simulator_trace"),
    "read_live_ladder": ("apply_live_ladder_diff",), "read_active_st": ("replace_active_st",),
    "read_gxworks2_active_st": ("edit_st_selection",),
}


def category(name):
    for group, names in _CATEGORIES.items():
        if name in names:
            return group
    if "simulator" in name:
        return "simulation"
    if "native" in name or "gxworks2" in name:
        return "native"
    if name.startswith(("validate_", "lint_", "trace_", "compile_")) or name == "get_diagnostics":
        return "validation"
    return "program"


def platform(name):
    if name in ("create_pcw_project", "rewrite_pcw_axis_parameters"):
        return "gx2"
    if name in ("create_gx3_cam_project", "rewrite_gx3_axis_parameters"):
        return "gx3"
    if name in _SHARED:
        return "shared"
    if name in GX3_TOOL_NAMES or name in {"read_active_st", "replace_active_st"}:
        return "gx3"
    return "gx2"


def requirements(name):
    if name == "export_project_review":
        return "file path or saved version"
    if name == "gxworks_read_context_unit":
        return "conversation_ref"
    if name in _DESIGN or name in {"get_operation_status", "get_native_engineering_session",
                                   "pause_native_engineering_session"}:
        return "project"
    if name in {"get_project_artifacts", "execute_native_engineering"}:
        return "version"
    if name in SOURCE_TOOL_NAMES:
        return "saved source or source_ref"
    return tool_context_requirement(name)


def effect(name, read_only, mode):
    if name in LIVE_EDITOR_WRITE_TOOL_NAMES:
        return "live_editor"
    if name == "compile_gx3_project":
        return "compile_optional_publish_and_simulate"
    if name == "export_project_review" or name in GX3_FILE_TOOL_NAMES or name in BUS_MOTION_FILE_TOOLS:
        return "file_output"
    if name == "read_gx3_simulator_devices":
        return "isolated_simulation_read"
    if name == "run_gx3_simulator_scenario":
        return "isolated_simulation"
    if name in SIMULATOR2_WRITE_TOOLS:
        return "connected_simulator_write"
    if name in {"connect_simulator", "start_simulator_trace", "stop_simulator_trace", "prepare_simulator_scenario"}:
        return "simulation_session"
    if read_only:
        return "read"
    if name in {"select_project", "get_design_context", "propose_design_plan", "confirm_design_plan"}:
        return "session"
    if name in GX2_REQUEST_TOOLS:
        if mode == "standalone":
            return "proposal_only"
        if name in _NATIVE:
            return "native_operation"
        return "save_version" if mode == "local" else "workbench_proposal"
    return "configuration" if name in {"save_gxworks2_ui_profile", "configure_native_environment"} else "project_or_session"


def next_tools(name, visible, target=None):
    names = _NEXT.get(name, ("get_operation_status",) if name in GX2_REQUEST_TOOLS else ())
    return [item for item in names if item in visible and (not target or platform(item) in {target, "shared"})]


def search_terms(name):
    return list(dict.fromkeys([*name.split("_"), *_TERMS.get(name, "").split(), *_PHRASES.get(name, ())]))


def _normal(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _target(text):
    # File type is stronger evidence than a CPU mentioned for comparison.
    for pattern, family in ((r"\.gxw\b", "gx2"), (r"\.gx3\b", "gx3"), (r"\bpcw\b|qd77ms", "gx2"),
                            (r"rd77gf4", "gx3"),
                            (r"gx\s*(?:works\s*)?2|simulator\s*2|\bgxw\b", "gx2"),
                            (r"gx\s*(?:works\s*)?3|simulator\s*3", "gx3")):
        if re.search(pattern, text, re.ASCII):
            return family
    for token in re.findall(r"[a-z]+[0-9][a-z0-9/-]*", text):
        model = target_platform(token.upper())
        if model in {PLATFORM_GXWORKS2, PLATFORM_GXWORKS3}:
            return "gx3" if model == PLATFORM_GXWORKS3 else "gx2"
    return None


_MOTION_TOPIC = re.compile(r"凸轮|カム|轴参数|軸パラメータ|rd77gf4|qd77ms|\b(?:cams?|pcw|axis parameters)\b", re.ASCII)


def _rank(tools, text, target, category_hint):
    words = set(re.findall(r"[a-z0-9_]+", text))
    words -= {"a", "in", "the", "and", "gx", "project", "gxw", "gx3", "gx2", "works2", "works3"}
    cjk = set(re.findall(r"(?=([一-鿿ぁ-ヿ]{2}))", text))
    compact = re.sub(r"\s+", "", text)
    motion = bool(_MOTION_TOPIC.search(text))
    ranked = []
    for name, tool in tools.items():
        family = platform(name)
        if (target and family not in {target, "shared"}) or (category_hint and category(name) != category_hint):
            continue
        score = 0
        if text:
            fields = set(name.split("_"))
            score = 3 * len(fields & words)
            if name == text:
                score += 1000
            elif name in words:
                score += 200
            score += 13 * sum(phrase in text for phrase in _PHRASES.get(name, ()))
            terms = _TERMS.get(name, "").split()
            for raw_term in terms:
                term = _normal(raw_term)
                if (term in words if term.isascii() and term.isalnum() else term in compact):
                    # A module or file family is weaker than an explicit read or edit.
                    score += 2 if term in {"pcw", "rd77gf4", "qd77ms"} else 5 + min(len(term), 8)
            description = _normal(tool.description or "")
            score += min(4, sum(1 for token in words if len(token) >= 3 and token in description))
            score += min(5, sum(1 for phrase in cjk if phrase in description))
            if motion and name == "diagnose_cam_curve" and ("诊断" in text or "診断" in text):
                score += 12
            if name == "inspect_motion_project" and target == "gx2" and "pcw" in words:
                score += 4
            if not motion and target and name in {"inspect_gx3_project", "inspect_gxw_project"}:
                score += 11 if re.search(r"\.gx[w3]\b", text, re.ASCII) else 2
            if not score and (not target or family == "shared"):
                continue
        ranked.append((score, name))
    return sorted(ranked, key=lambda item: (-item[0], item[1]))


# Only promote explicitly ordered steps that are linked in this session's catalog.
# The second clause often has more searchable words than the first.
_SEQUENCE = re.compile(r"\bthen\b|[、,;。]\s*(?:然后|接着|再(?!(?:実行|接続|コンパイル))|次に|返された)|"
                       r"してから[、, ]*|之后再|然后再?")


def search_tools(tools, *, query="", platform_hint=None, category_hint=None):
    """Rank visible operations and preserve a known target for follow-up suggestions."""
    text = _normal(query).strip()
    target = platform_hint or _target(text)
    names = [name for _, name in _rank(tools, text, target, category_hint)]
    parts = _SEQUENCE.split(text, maxsplit=1)
    if len(parts) == 2 and all(part.strip() for part in parts):
        first, second = (_rank(tools, part.strip(), target, category_hint) for part in parts)
        if first and second and min(first[0][0], second[0][0]) >= 6:
            start, follow = first[0][1], second[0][1]
            if follow in next_tools(start, tools, target):
                return [start, follow, *(n for n in names if n not in (start, follow))], follow, target
    return names, None, target


def rank_tools(tools, *, query="", platform_hint=None, category_hint=None):
    names, _, _ = search_tools(tools, query=query, platform_hint=platform_hint, category_hint=category_hint)
    return names
