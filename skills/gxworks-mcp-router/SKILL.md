---
name: gxworks-mcp-router
description: >-
  为 GXWorks Agent 的 GX Works2 / GX Works3 工程任务选择 MCP 工具与工作流，
  覆盖 FX / FX3U / iQ-F FX5U / iQ-R / Q / L 和 Simulator2 / Simulator3。
  用于 Ladder/ST/FBD/SFC 生成与修改、活动编辑器读写、工程读取与原生编译、模拟器观察、离线通信与电子凸轮，
  以及三菱官方 PDF 手册定位与原文逐页读取。
metadata:
  compatibility: >-
    需要已连接 GXWorks Agent MCP；原生工程能力依赖服务端 Windows 与 Mitsubishi 安装。
    以实际连接服务的工具 schema、instructions 和 output_contract 为准。
  source-repository: Arienax/gxworks-agent
  version: '2.3.1'
---

<!--
Copyright 2026 Arienax
SPDX-License-Identifier: AGPL-3.0-only
GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).
-->

# GXWorks MCP 任务路由

先确定输入是新需求、Agent 保存版本、外部 GXW/CSV，还是已打开的 GX Works2 / GX Works3 工程，再选择对应入口。用户指定的工作目录、CPU、语言、程序名和版本直接沿用。当前连接的 MCP 可能来自另一份安装；更新本技能不会重启或切换服务，不能把某份源码的能力当成当前连接已支持的能力。

**逐个保持编程语言。** 工程和每个 POU（Program / FB / Function）都按用户指定的语言编写。保留明确要求的混合工程，例如 LD 主程序 + ST FB。工具受限或报错时，报告具体 POU、受限项和原始诊断，先在原语言内修正。更换任何语言前必须等待用户明确确认，禁止擅自将 LD 改为 ST 或将 LD FB 改为 ST FB。

若当前连接列出 `gxworks_discover`、`gxworks_read`、`gxworks_apply`，下文工具名均为操作名。用 `query` 搭配工程格式或 CPU 搜索。连续读取可一次说明顺序，例如“先盘点 .gx3，再追踪 Y3”。复用各项的 `inputSchema`，按 `via` 逐项传 `name` 和 `arguments`，后一步使用上一步实际返回的引用。缺少参数定义时用 `gxworks_discover(name=操作名)` 单独查询。返回的 `next_actions` 也按同一方式调用。

源码版以 `scripts/mcp_entry.py --local --dev` 启动时，热重载会保留所选工程和固定版本。重载后刷新工具列表，精简模式重新查询操作参数。临时文件引用、窗口或仿真会话失效时，按原目标重新检查或列举。写入结果不明确时先查回执。修改网关或初始化说明后需重连，修改本技能后通过宿主重新加载技能。

## 入口选择

| 用户目标 | 入口与下一步 |
| --- | --- |
| 新建完整需求、直接生成或代码移植 | `create_project(generation_mode="direct", plc_model=实际CPU, target_mode=目标语言)` → `get_generation_context` → 按返回的 `output_contract` 提交候选。 |
| 开放式需求，需要比较控制方案 | `create_project(generation_mode="design")` → `get_design_context` → `propose_design_plan` → 用户选定方案并回答必要参数 → `confirm_design_plan` → 生成。 |
| 查看/修改已有 Agent 工程 | `list_projects` → `select_project`，需要指定版本时传 `version_id`；读取该版本实际源码，再使用返回的编辑合同。选择版本不等于激活版本。 |
| 修改或确认需求规格 | `get_project_spec` → `update_project_spec`；用户明确确认展示的草稿后才用 `confirm_project_spec`。普通 Direct 生成不额外插入规格确认流程。 |
| 只读分析外部文件/已打开工程 | `.gxw` 用 `inspect_gxw_project`；CSV 用 `inspect_gxworks2_csv_files`；窗口用 `list_gxworks2_sessions` → `read_gxworks2_snapshot`。不为只读分析创建无关工程。 |
| 只读分析外部 GX Works3 工程 | `.gx3` 用 `inspect_gx3_project`，由本机 GX Works3 检查块口令。只有返回有效 `gx3_ref` 后，才调用 `read_gx3_source`、`trace_gx3_device` 或 `lint_gx3_project`。用返回的 `source_id` 和 `next_offset` 续读。遇到[保护拒绝](references/result-handling.md#工程保护)时停止处理该工程。 |
| 审计或改写通信参数 | 本地保存的 GXW/GX3 用 `audit_plc_communication`；用户授权写副本时用 `rewrite_plc_ethernet`，提供全新输出路径。适用型号及物理总线参数见[工具目录](references/tool-catalog.md#离线通信与电子凸轮)。 |
| 新建或追加坐标凸轮并配置轴参数 | RD77GF4 GX3 用本地 `create_gx3_cam_project`，QD77MS2/4/16 PCW 用 `create_pcw_project`。选择模板和多模块时见[工作流](references/workflows.md#创建-gx3-或-pcw-坐标凸轮)。 |
| 编辑系统、标记检测、特殊定位、多轴插补、块启动、同步编码器、指令生成轴和同步控制 | `inspect_motion_project` 读现状，`configure_motion_project` 预览或另存。新建时共用 [`motion` 参数](references/workflows.md#配置-simple-motion-工程)。 |
| 诊断或调整电子凸轮 | `diagnose_cam_curve` 读取坐标 CSV、QD77MS PCW 和 RD77GF4 GX3。`adjust_cam_curve` 可预览或输出同格式新文件，精确点数传 `point_count`，约束采样传 `sampling.strategy="constrained"`。按[工具目录](references/tool-catalog.md#离线通信与电子凸轮)核对 `motion_check` 和 `published`。 |
| 调整轴参数 | QD77MS PCW 用 `rewrite_pcw_axis_parameters`，RD77GF4 GX3 用 `rewrite_gx3_axis_parameters`。核对单位和倍率后再写 Pr.2、Pr.3 或 Pr.8。 |
| 读取或编辑活动窗口中的程序 | 仅在用户明确要求在线或前台操作时使用，且要求 `--mode local`。GX Works2 ST 用 `read_gxworks2_active_st` → `edit_st_selection`，简单 LD 用 `read_live_ladder` → `apply_live_ladder_diff`；GX Works3 ST 用 `read_active_st` → `replace_active_st`。先绑定实际窗口与活动程序，按[活编辑工作流](references/workflows.md#活动窗口读写)核对结果。默认使用离线源码编辑。 |
| 在 Simulator3 读取 GX3 上电快照 | 支持采样的 CPU 先编译，再调用 `read_gx3_simulator_devices`。D 返回无符号 16 位字，M/Y/SM 返回 0 或 1。检查 `simulation.stopped`。 |
| 在 Simulator3 验证顺控和联锁 | 仅 local 模式对已编译的可编程非安全 iQ-F/iQ-R 工程调用 `run_gx3_simulator_scenario`。先验证正常流程，再根据 `coverage` 检查联锁和故障响应。逐步采样并断言，核对 `steps`、`failed_step` 和 `simulation.stopped`。写入只发生于本次启动的隔离 Simulator3。 |
| 编写与交付 GX Works3 工程 | 用 `validate_gx3_ladder` 按 iQ-F/iQ-R 型号预检梯形图 JSON，ST 则用 `validate_gx3_st`。在 local 模式新建或编辑。回执为 `stale` 时调用 `compile_gx3_project`，原生 `bodyMLD` 写入成功会直接返回 `compiled`。用新的 `gx3_ref` 检查源码。输出传尚不存在的 `.gx3` 绝对路径。 |
| GX Works3 自由画布 FBD/LD | 先用 `get_gx3_fbd_context` 提交原需求和精确 CPU，按 `next_block_offset` 续读目录。宿主生成具名节点及引脚连接，再用 local 模式 `author_gx3_fbd` 提交候选和新输出路径。修复回执指出缺少的引脚、块或复用条件。成功后按 `next_actions` 回读工程。 |
| 导入外部 GXW 后编辑 | `import_gxw_project` 创建源码版本；多程序文件明确选择 `program`，按文件实际 CPU/语言处理。 |
| 查询指令、软元件或诊断码 | `search_plc_manual` 带实际 CPU、目标 `language` 和所需 `aspects` → `read_official_manual_pages` 读取定位到的原文。 |
| GX Works2 编译 | 在已绑定的可见 GX Works2 工程中使用 CompileInspector。 |
| GX Works2 窗口诊断 | 用 `inspect_gxworks2_ui` 查看可见窗口或匹配的本地 UI 画像。需要显式保存单个窗口的 UI 样本时用 `save_gxworks2_ui_profile`。 |
| Simulator2 软元件与波形 | `connect_simulator` 或 `list_simulator_targets` 取得 `target_ref`。用 `read_simulator_devices` 或 `start_simulator_trace` 观察。local 模式用 `write_simulator_devices` 写入并回读。 |
| Simulator2 多步测试 | 用 local 模式的 `run_simulator_scenario` 传 `target_ref` 和 `steps`，或传 `prepare_simulator_scenario` 返回的 `view_ref` 执行计划。按[工作流](references/workflows.md#simulator2-测试与观察)核对实际值、断言与失败步骤。 |

`validate_gx3_ladder` 的 `supported_ops` 给出所选 CPU 的离线网格指令，`body_mld_capabilities` 列出原生 `bodyMLD` 路径的扩展能力。FX5U、R04CPU 的实数比较和 `EMOV` 实数源可直接填写 JSON 数值，例如 `60` 和 `75.5`，或填写三菱 `E` 常量。查看 `write_path` 和原生回执确认适用性。iQ-F 的 X/Y 使用八进制，iQ-R 的 X/Y 使用十六进制。两系列的 B/W 均使用十六进制。`FX5UC` 在原生新建菜单中映射到 `FX5U`，后续按保存的 CPU 处理。三种 `RJ72GF15-T2` 为参数专用头站。iQ-R 的 `*SFCPU` 和 `*PSFCPU` 返回受保护空工程路径及 `gx3_ref=null`。无头编辑、编译和 Simulator3 采样返回 `GX3_PROTECTED`，请在 GX Works3 中打开工程。

交付 GX Works3 梯形图或 ST 时，在新建和编辑调用中传入 `device_comments`，为实际用到的 X/Y/M/D/T/C 等软元件填写中文短注释。梯形图还应填写各梯级的 `comment` 行声明。检查回执中的 `rung_comment_count`、`device_comment_count` 和 `comment_warnings`，用 `read_gx3_source` 回读行声明，用 `trace_gx3_device` 核对软元件注释。

编写 ST 时先确定数据和状态的归属。同构通道可用数组与有界 `FOR`，相关字段可用结构体，无状态换算考虑 Function，有独立状态的设备可用单个 FB 实例。按在线排障、扫描开销和既有接线取舍。正文与声明一起准备，参见[两端 ST 示例](references/workflows.md#st-数据组织与声明)。

新建 ST 时，GX2 查看 `get_generation_context` 的 `generation_input.st_examples`，GX3 编写前用 `get_gx3_st_context(plc_model, requirement)` 传入原工艺需求。按 `usage` 判断适用性，地址、数量、时序和复位以实际需求为准。没有匹配范例时直接编写。

GX2 新建完整 ST 工程时，用 `create_st_candidate(operation="generate")` 提交包含一个显式 `PROGRAM` 的完整源码。确认后由 GX Works2 读取 ASC、全部编译、保存并冷重开。检查 `delivery.primary_artifact`、`validation` 和 `st_check`。仅提交正文时交付源码。

带声明或自定义 FB 的 GX3 梯形图工程分两步创建。先用 `create_gx3_project(language="ladder")` 建空工程，再用返回的 `gx3_ref` 和新路径调用 `edit_gx3_project`，按需提交 `structs`、`global_labels`、`local_labels`、`new_pous` 和 `ld_rungs`。LD FB 使用 `language="ladder"` 和 `rungs`。交付文件保存后，用 `inspect_gx3_project(path=最终文件)` 分页核对每个来源的 `pou`、`kind` 和 `language`，与用户逐项要求对照。

R04ENCPU 和 FX5U 的普通 LD Program 可用 `fb_call` 调用普通 LD FB 或已有 ST FB。`g_stRB_In[1].bEnable` 接 BOOL，`g_stRB_In[1]` 接同类型结构体，`g_stRB_In` 接元素类型和逐维上下界相同的整数组。每个 VAR_IN_OUT 在 `in_outs` 中绑定一次可写实参。按[工作流](references/workflows.md#gx3-ld-结构体引脚)核对双向写回、调用来源和两次原生回读。

支持声明导入的 CPU 在 `validate_gx3_st`、ST 新建 `create_gx3_project` 和 `edit_gx3_project` 中共用 `structs`、`global_labels`、`local_labels`、`new_pous`。现有 ST Function 和 FB 的局部变量与接口按名合并。由 `new_pous` 创建的 FB 默认启用 EN/ENO，LD 的 `fb_call` 省略条件时自动用 `SM400` 接 EN，ST / Inline ST 无条件调用时显式传 `EN := TRUE`。`fun_call` 调用已声明的 Function。用 `inspect_gx3_project(include_declarations=true)` 分页回读声明。

GX3 编写后用 `lint_gx3_project` 检查并联联锁、模式切换、复位、同扫描状态推进、字对重叠、未用 I/O、写入冲突和扫描顺序滞后。交付前逐条处理或解释安全相关发现。`compile_gx3_project` 默认开启 `check_program=true`。随后用两场独立的 Simulator3 场景验证正常流程与联锁响应，按[结果处理](references/result-handling.md)判读覆盖。

工具名可能带宿主前缀。参数以运行时 schema 为准，不照搬不同版本示例。创建工程使用工具支持的 CPU 名称（例如 `FX3U`），完整订货型号的点数/输出类型另外保留；不猜型号支持的语言或工程类型。

用户已给出的 CPU 型号、I/O 分配、文件路径与程序名直接复用；仅在读取工程后仍缺少关键现场工艺条件或存在真实多选歧义时向用户确认。`plc_model` 类参数一律传 CPU 系列名（新建对话框名称，如 `FX3U`、`FX3U/FX3UC`、`Q03UDV`），不带点数或规格后缀；用户给的完整订货型号（如 `FX3U-48MR/ES`）只用于读取其点数与规格，创建工程时归一到系列名。检查外部文件或已打开的 GX Works2 窗口时可直接调用发现与快照工具，编辑并保存版本时再选择或创建 Agent 工程。

宿主若提供 `gxworks_generate_ladder`，可按该包装器合同执行新建 Direct 或已确认的 Design。没有包装器时使用上述 MCP 工具链。用户指定本地 ModelScope 等模型配置时，走指定安装的内置模型运行入口；MCP 上下文/候选工具本身不会自动调用 Web 保存的模型配置。详见[工作流](references/workflows.md)。

## 官方手册定位与生成上下文

将相关完整用户需求传给 `get_generation_context.user_requirement`；不要用自己的算法摘要替换用户的时序、I/O 和约束。保留已有确认规格和正在编辑的版本身份。

资料工具默认返回 `context_schema_version=4`，直接读取 `data.document`。已知宿主工具输出容量时，由启动配置 `--read-budget-tokens` 或 `GXWORKS_MCP_READ_BUDGET_TOKENS` 设置交付上限，宿主负责读取和组装。前文资料标记 `$conversation_ref` 时，可用 `gxworks_read_context_unit(ids=[...])` 批量恢复。未配置容量的客户端沿用 `delivery.next` 正文续读，显式 `read_format="paged"` 可请求版本 3 兼容格式。

1. 调用 `search_plc_manual`，传入实际 CPU、编程语言和完整指令形式，取得 `manual_id`、`pdf_pages` 和 `check_items`。定位无需本地 RAG。`get_generation_context` 返回 `manual_references` 时可直接使用其中的定位结果。`legacy_fallback_from` 表示跨代概念定位，需要核对目标 CPU 的原生指令名、软元件号及适用条件。
2. 调用 `read_official_manual_pages` 并传入 `manual_id` 和 `pdf_pages`，每批最多 6 个 PDF 页码。需要核对操作数表、方向图或时序图时设 `render_images=true`，通过返回的服务器本地 PNG 查看。服务端自行复用缓存或下载官方 PDF。禁止用 `web_fetch` 抓二进制 PDF、现场 `pip install` 或手写 Python/Node PDF 解密脚本。

若下载或读取失败，报告手册号、修订版、章节、PDF 页码和 `check_items`，指出仍待核实的行为。若没有定位结果，按 `coverage` 状态报告型号或查询覆盖范围。

多个任务并行时，Design 提交按 `analysis_id` 或 `repair_id` 绑定，确认按用户选中的 `draft_id`。生成按本次 `generation_context_id` 或 `implementation_review.context_document` 绑定。若提供 `manual_documents`，只列实际使用且已完整交付的工具文档。按实际采用的指令补查缺项。Design 确认后实施已选方案，记录新增的行为取舍即可。FRAG 只使用该上下文实际交付的模板。

检索覆盖、调用准入、Core 可执行语义、GX Works2 编译和 PLC 实际行为是不同结果。可选行为验证未知时说明边界，不擅自阻断正常生成或删改明确需求；也不添加步数上限。分页、错误码与回执判读见[结果处理](references/result-handling.md)。

保存后修正生成的梯形图时，读取当前版本的编辑上下文，只传本次修改；沿用 compact 局部梯级表达和原 `rung_id`，未修改部分由服务端保留。不要复用保存前的生成回执，也不需要重新选型或重查全部手册。手册按 CPU、语言、资料版本复用；程序保存不会使其失效。原生导入的有序指令源码仍沿用来源绑定的补丁合同。


Codex 的 `functions.exec` 应逐个 `text(block.text)` 输出 MCP 文本，输出预算覆盖宿主配置的返回容量。已配置宿主容量时，收到 `HOST_CONTEXT_TOO_LARGE` 可按具体技术缺项查询，或由宿主调整容量。兼容客户端若收到 `delivery.next`，按顺序续读；遇到宿主截断时，先完整重读当前页。交付容量只影响返回的分页方式。

模板、示例的适用限制只约束该具体构造，不能用于淘汰整个指令族。资料规则与现场是否满足前提分开记录；周期、容量等实现选择不得冒充用户条件。取舍依赖的未确认条件写入 `applicability_conditions` 并保留 conditional，不能借引用一条真实规则升级成 known/excluded。

## 候选保存与交付

默认优先交付 GXW。当前共享保存流程在环境和目标支持时创建对应语言工程并尝试原生编译、保存、冷重开；是否执行及是否通过均读取实际 `delivery`、`validation` 和保存回执。已有源码保持不变等路径不保证再次执行原生流程。

- `local`：已授权的生成/编辑经共享事务保存；收到 `version_id` 后用 `get_project_artifacts` 取实际路径。保存的草稿可能未激活。
- `service`：按服务已有策略形成提案；pending 提案尚未保存，只有保存回执才能证明落盘。
- `context`：绑定单工程的工具可能只返回 `confirmation_required`，本模式不能自行批准并提交。

模式和权限以服务 instructions 为准。`compile_project` 是 Core 编译/产物构建，不代表 GX Works2 原生编译或保存。梯形图派生 ST 导出保持默认关闭和界面隐藏；不要把它当作应恢复的功能。用户实际编写的 ST 源码生成是独立入口。

无法生成 GXW 时，Ladder 可返回程序/注释 CSV，ST 可返回 UTF-8 代码 TXT 与全局标签 CSV，FBD/SFC 返回结构化候选和可用预览，并说明实际原因。原生编译失败可能保留供诊断的 GXW，不能称为编译通过，也不要擅自降为 CSV 掩盖错误。以本次合同和返回产物为准。

## 身份与状态

`project_id/version_id` 属于 Agent 保存工程；`source_ref` 是只读来源快照；窗口发现的 `session_id` 用于绑定可见 GX Works2 窗口；`target_ref/view_ref` 属于模拟器目标和采样视图。不要互换或猜值。`program/source_name/network_id`、资源、任务、端口和声明身份均从实际读取结果取得。

原生工程路径不明或返回 `PROJECT_PATH_UNKNOWN` / `UNBOUND` 时先解决绑定，不能按窗口标题猜工程。保存、编译、界面显示和 Simulator2 行为分别报告；普通生成不自动扩大为模拟器或真实设备写入。

<!-- mitsubishi-programming-system:start -->
## 三菱编程通则

助记符、D/P 修饰及合法组合均采用工具解析结果（如 WAND→DAND）；D/P 通则只解释已解析的修饰。实际调用使用工具给出的完整助记符。

D 表示对应形式的双字数值修饰。各参数的类型、位宽、设备占用及输出布局逐项采用有效参数表；32 位值在 16 位字设备中占连续两字，低字在前、高字在后；原生 32 位软元件每值占一个点。型号范围采用该形式的适用条件。

P 仅规定调用触发：执行条件 OFF→ON 时调用一次，持续 ON 保持单次调用，经过 OFF 后再次上升可再次调用。调用后的持续运行、完成、停止、再次使能，以及条件 OFF 时的保持、清除和硬件状态，均采用该指令的具体定义。

标志位按对应指令定义使用；共享标志位的结果紧随该指令读取，需要跨后续指令保留时复制到普通软元件。

检索时传入用户指定的 language。普通任务使用一种语言的参数表；跨语言改写同时读取来源语言与目标语言，并采用目标语言的调用形式。
<!-- mitsubishi-programming-system:end -->

## 按需参考

- [工作流](references/workflows.md)：Direct/Design、规格编辑、四语言源码操作、可见编译、模型用量统计。
- [结果处理](references/result-handling.md)涵盖分页还原、手册定位与生成上下文、保存状态、失败恢复和验证范围。
- [工具目录](references/tool-catalog.md)：按职责找工具；复杂参数读取当前工具 schema。
- [来源与维护](references/sources.md)：当前代码入口及运行时读取的编程通则区块。
