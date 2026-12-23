# 工具职责索引

`--tool-mode compact` 下，用 `gxworks_discover` 查询下表的操作，按返回的 `via` 和 `inputSchema` 调用。搜索工具不会执行工程操作或查阅 PLC 手册。

这是查找入口的索引，不复制完整参数 schema。实际名称、可用性、权限与字段以当前服务 `tools/list` 和 instructions 为准。安装版落后于源码时，按其支持的合同工作并说明差异；不要给旧工具发送新字段。

## 工程、设计和规格

| 工具 | 用途 |
| --- | --- |
| `list_projects`, `create_project`, `select_project` | 独立 local 会话的工程发现、创建和明确选择；create 指定 CPU/语言及 Direct/Design。 |
| `get_current_project`, `get_project_artifacts` | 查看当前工程与版本状态。local 可用 `get_project_artifacts(version_id=保存回执中的版本)` 取未激活的诊断产物，读取不会改变选中版本。 |
| `import_gxw_project` | local 将实际 GXW 导入为源码版本，多程序文件明确 program。 |
| `get_design_context`, `propose_design_plan`, `confirm_design_plan` | local Design 分析、修复草稿、确认方案和用户参数答案。 |
| `get_project_spec`, `update_project_spec`, `confirm_project_spec` | 读取规格、修改草稿、确认指定修订；后两者经过共享提案/保存流程。 |
| `export_project_review` | local 模式下将 .gxw、.gx3 或当前 GX2 工程的保存版本导出到工作区外的绝对路径 `output_dir`。可传 `base_path` 或 `base_version_id` 比较差异。只写审阅目录，不回写工程或执行 Git 操作。 |
| `get_operation_status` | 选择原 GX2 工程，用 `request_key`、`proposal_id`、`execution_job_id` 或 `version_id` 查询。可传 `run_ids`、`required_checks`，要求 Simulator2 执行时选 `simulator2`。查询不会批准或重试操作。 |

`create_project.plc_model` 使用 GX Works2 新建对话框的 CPU 系列名，如 `FX3U`、`FX3U/FX3UC`、`FX3G/FX3GC`、`L02/L02-P`、`Q03UDV`；不传 `FX3U-48M`、`FX3U-48MR/ES` 等完整订货型号。点数、输出类型与环境等级另存为工程参数。完备规格/转写用 `generation_mode="direct"`，开放式方案比较用 `design`。

## 知识、生成和源码

| 工具 | 用途 |
| --- | --- |
| `get_generation_context` | 返回新建或编辑合同、完整生成输入、相关官方手册定位和候选输出要求。显式使用 `plan_review` 时按返回合同处理。 |
| `search_plc_manual` | 查询指令、软元件和错误码时优先调用。按 CPU 和编程语言返回三菱官方在线 PDF 直链、章节、页码和待核对事项，无需本地 RAG 或 `web_search`。`debug=true` 可查看 `match_trace`。 |
| `read_official_manual_pages` | 用 `manual_id` 和最多 6 个 `pdf_pages` 读取官方原文。首次可下载已登记的 PDF，后续复用缓存。`render_images=true` 返回服务器本地 PNG 路径。 |
| `create_program_candidate`, `patch_program` | Ladder 候选与局部修改；不直接编辑 canonical IR。 |
| `get_current_program_info`, `read_network` | 读取当前程序结构及网络，支持范围由实际 schema 决定。 |
| `get_fbd_catalog` | FBD 参数合同、块/端口/任务等定义；按文档分页读取。 |
| `read_fbd_project`, `read_fbd_libraries`, `read_fbd_definition` | FBD 源码、库和完整定义。 |
| `create_fbd_candidate` | FBD 图形与定义操作。`create_st_fb` 离线新建 ST 功能块，`create_fb` 在已保存的 FBD 工程中新建空图形功能块。 |
| `read_st_project`, `create_st_candidate` | 新建 ST 用 generate/st_text，完整 PROGRAM 及其类型、Function 和 FB 经 ASC 导入、编译、保存及冷重开后交付 GXW。通过 `delivery`、`validation` 和 `st_check` 区分源码交付与原生结果。local 可按 `version_id` 读取诊断版源码。指定 `program` 和 `include_references=true` 可查询读写位置，用 `reference_offset` 翻页。 |
| `read_sfc_project`, `create_sfc_candidate` | SFC 结构读取、新建或既有源码操作；不沿用旧版一律要求基底的结论。 |
| `read_gxw_source`, `edit_gxw_project` | 读取保存版本的源码和 `fb_calls`，按 version_id 联合编辑源码和声明，或单独提交 `create_ladder_fb`。 |

## 检查、原生工程和发现

| 工具 | 用途 |
| --- | --- |
| `get_diagnostics`, `validate_current_program` | 当前程序的静态诊断/验证；不代表真实 PLC 行为。 |
| `compile_project` | Core 编译及产物构建，不能用来证明 GX Works2 原生编译。 |
| `validate_project` | 默认执行本地检查。旧 native=true 返回 CAPABILITY_UNSUPPORTED。 |
| `inspect_native_environment` | 只读检查 GX Works2/3 安装、文件签名、COM 注册与当前 Provider 能力。 |
| `configure_native_environment` | 保存当前用户的兼容性报告。旧 verify_project 参数返回不支持的校验状态。 |
| `import_current_program_to_gxworks2` | 按已有执行策略导入当前程序；pending 不是导入成功。 |
| `execute_native_engineering` | 可见工程批次可创建 ST 功能块和简单梯形图空 FB。公开版对旧 background 和依赖进程内存的 live 请求返回 CAPABILITY_UNSUPPORTED。 |
| `get_native_engineering_session`, `pause_native_engineering_session` | 为历史持续会话保留的兼容工具。公开版的可见编译走 CompileInspector。 |
| `inspect_gxw_project`, `inspect_gxworks2_csv_files` | 外部 GXW/CSV 只读检查并获得来源引用。 |
| `inspect_gx3_project` | 盘点外部 .gx3。传 `path` 或 `data_base64`，可读时获得会话 `gx3_ref`。`include_declarations` 可分页读标签和结构字段。 |
| `read_gx3_source` | 用 `source` 指定 `source_id`，分页阅读 LD 梯级及行声明、ST、Inline ST 或 FBD 局部连接。`project_compile_state` 对应工程快照，`compile_state` 对应所选来源的离线状态。ST 块内引用与诊断用 `detail_offset` 续读。 |
| `trace_gx3_device` | 查看指定软元件的写入、已验证 LD 条件和软元件注释。 |
| `read_gx3_simulator_devices` | 读取隔离 Simulator3 的上电快照，采样 D 字和 M/Y/SM 位。CPU 故障或停机时，查看 `simulation` 中的诊断。 |
| `run_gx3_simulator_scenario` | 仅 local 模式。用编译后的可编程非安全 iQ-F/iQ-R 工程 `gx3_ref` 或 `path`，在同一个隔离 Simulator3 中顺序执行 1–32 步。`timeout` 默认 180 秒，范围 15–300 秒。每步可包含 `label`、`writes`、`wait_ms`、`reads`、`expect`。`coverage` 回报程序 X 输入激励与 Y 输出观测。只写仿真 CPU 的 X/M/Y/B/L 位和 D/W/R 字。SM/SD 只读，R 取决于工程的文件寄存器配置。 |
| `lint_gx3_project` | 只读检查 LD 联锁、模式、复位、状态级联、字对重叠、未用 I/O、写入冲突和扫描顺序，以及 GX3 ST 静态检查摘要。 |
| `get_gx3_st_context` | 传 `plc_model` 和原工艺 `requirement`，只读获取局部 ST 范例、配套声明及适用条件。 |
| `validate_gx3_st` | 按目标 CPU 预检 ST/Inline ST，可附带计划写入的声明和新 POU。有 `source_plc_model` 时提供迁移建议。 |
| `validate_gx3_ladder` | 按 iQ-F/iQ-R 型号预检梯形图 JSON。查看 `write_path`、离线 `supported_ops` 或原生 `body_mld_capabilities`。FX5U、R04CPU 的浮点比较及 `EMOV` 实数源接受 JSON `60`、`75.5` 或 `E60`、`E75.5` 字符串。 |
| `create_gx3_project` | local 模式按本机 CPU 和语言菜单新建 GX3。ST 正文 `st_text`（兼容 `initial_st_text`）可随 `structs`、`global_labels`、`local_labels` 和 `new_pous` 提交。交付 LD/ST 时传 `device_comments`，LD 的 `initial_rungs` 还应填写梯级 `comment`。SFCPU/PSFCPU 返回受保护空工程路径。 |
| `get_gx3_fbd_context` | 按精确 CPU、版本和需求提供自由画布可调用块和端口。来源可为已有工程。 |
| `author_gx3_fbd` | local 模式布局和写入候选 FBD/LD。预检、原生编译和冷重开通过后发布文件。 |
| `edit_gx3_project` | local 模式编辑源码、声明和注释。`local_labels` 可修改 ST/LD Program 局部变量、ST FB 和 Function 接口。`new_pous` 新建的 FB 默认启用 EN/ENO。无条件 LD `fb_call` 自动用 `SM400`，ST / Inline ST 显式传 `EN := TRUE`。扩展梯级经原生 `bodyMLD` 替换或追加。FB 定义可先编译，实例化后核对下载文件。 |
| `compile_gx3_project` | local 模式隔离重编译并冷重开，默认 `check_program=true`。传 `save_output_path` 保存通过的工程。新请求用新路径和新 `request_key`，`scenarios` 指定场景，`recheck_of` 复测原场景，两者互斥。需要下载列表核验时单独查看 `pou_download`。默认模式下该核验返回 `unsupported`。 |
| `get_gx3_compile_status` | local 模式下按 `request_key` 找回编译回执，查看 `result.engineering_delivery.goal_status`。传 `scenario_id` 查看原始步骤和观测，查询无需选择工程。 |
| `list_gxworks2_sessions`, `read_gxworks2_snapshot` | 窗口发现及绑定快照；不等同于持续编辑会话。 |
| `inspect_gxworks2_ui` | 只读检查窗口或安装对应的 UI 画像。`auto` 优先匹配画像，`cache` 只查缓存与本机安装信息，`live` 采集可见窗口。 |
| `save_gxworks2_ui_profile` | 显式采集单个可见窗口，将稳定 UI 样本写入用户数据目录。两项 UI 工具均无需选择 Agent 工程。 |
| `read_native_device_assignments` | 旧后台地址分配查询，公开版返回 CAPABILITY_UNSUPPORTED。 |
| `compare_native_compiled_code`, `locate_native_code_steps` | 旧后台代码比较与步号定位，公开版返回 CAPABILITY_UNSUPPORTED。 |

## 离线通信与电子凸轮

这些工具由 `--mode local` 提供。读工具接收保存文件路径，写工具要求全新输出路径。

| 工具 | 输入与能力边界 |
| --- | --- |
| `audit_plc_communication` | 传 `projects`，每项指定 `id` 和 `path`。`ethernet_domain` 区分独立网络，`station_domains` 将本地网络名映射到物理总线，`bus_windows` 指定总线保留区。CC-Link 解析覆盖 G2-2 实证的通用 Ver.1 主站及单个远程设备站刷新。 |
| `rewrite_plc_ethernet` | Q03UDV 可改 IP 和已有 MC TCP 端口，多槽位时指定 `slot`。FX5U 需七处显式 IP 一致，R04CPU 需三处一致。R08CPU 可审计。查看 `validation`、`before` 和 `after`。 |
| `diagnose_cam_curve` | 读取 QD77MS 和 RD77GF4 的 101 型坐标 CSV、QD77MS PCW 和 RD77GF4 GX3。用 `cam_number` 选表，GX3 有多个模块时用 `module_member`。行程比模型以主轴度数和输出百分比报告，可传电机及同步区间参数。 |
| `inspect_motion_project` | 查看 PCW / GX3 系统、标记、轴、定位、块启动、同步和凸轮清单。`findings` 核对引用，`plc_interface` 列出模块相对地址。 |
| `configure_motion_project` | 通过 `motion` 编辑已有文件。特殊定位用 `positions`，多轴插补从基准轴传 `partners`。`preview=true` 预览，或传新 `output_path`。创建工具可传同样的 `motion`。 |
| `create_pcw_project` | 通过 `template_path` 选择 QD77MS2/4/16 PCW，编号 1–256，每表 2–16,384 点。`axes` 可同时更新 pulse ×1 轴。 |
| `create_gx3_cam_project` | 选择已初始化 RD77GF4 模块扩展参数的 ZIP GX3，多模块时指定 `module_member`。编号 1–1024，每表 2–65,535 点。两端均在 `cams` 传唯一 `cam_number` 和整数 `points` 或同号 `csv_path`，已有表时用 `append=true` 追加新编号，`output_path` 使用新路径。 |
| `adjust_cam_curve` | 预览或输出新坐标 CSV、QD77MS PCW 或 RD77GF4 GX3。选表和模块沿用诊断参数。固定采样用 `point_count` 或 `subdivisions`。求最少点数时传 `motor`、`sync` 及 `sampling`，其中设置 `strategy="constrained"`、`max_points`、`max_position_error`、`max_velocity_error`、`max_velocity_jump`、`max_acceleration`、`max_jerk`。 |
| `rewrite_gx3_axis_parameters` | RD77GF4 的 pulse 或毫米 ×1 轴。Pr.2、Pr.3、Pr.8 在脉冲轴上使用 pulse/转、pulse/转、pulse/s，在毫米轴上使用 pulse/转、0.1 μm/转、0.01 mm/min。 |
| `rewrite_pcw_axis_parameters` | 输出新 QD77MS PCW。选择 pulse 且 ×1 的轴，可更新每转脉冲数、每转移动量和速度上限。 |

凸轮仅预览时传 `output_policy="preview"`，无需输出路径。指定电机或采样限值时默认 `checked`。`motion_check.violations` 区分连续设计、整数折线和差分估计。未给限值时默认导出 `draft`，`not_checked` 表示没有核对限值。不要为了绕过超限自动改成草稿。以 `published` 判断文件是否写出。

约束采样默认 `sampling.objective="min_points"`。要优先减小全周期最大转速跳变，设为 `"min_velocity_jump"`，跳变相同时选点数更少的表。`max_points` 限制输出点数，`divisions` 控制每个自由区间的候选分段数。平滑优先时自动分段数按 `max_points` 取值，范围为 32 至 256，可显式指定其他分段数。该选项也适用于新建 PCW 和 GX3 时的 `cams[].sampling`。

`grid_exhausted` 表示当前采样网格没有解，`budget_exhausted` 表示搜索触及资源上限，两者都不能推断为 `infeasible`。从 `error.sampling.reason` 查原因。已取消或未找到合格坐标表时，不会输出部分结果。

## 活动窗口读写

这六个工具仅由 `--mode local` 提供。用户明确要求在线或前台操作时才启用，默认走离线编辑。写入成功表示已回读核对，编辑结果仍待保存。

| 工具 | 用途 |
| --- | --- |
| `read_gxworks2_active_st`, `edit_st_selection` | 分页读取活动 ST，按唯一锚点替换选区并回读。可校验完整正文版本和预检语法，回执含实际版本与适配等级。 |
| `read_live_ladder`, `apply_live_ladder_diff` | 仅在用户明确要求在线或前台操作时使用。按原步号及相邻内容编辑已绑定的离线简单 LD。默认 `write_mode="auto"`，支持限定物理局部的 `local_block` 和活动程序 CSV 的 `csv`。FX、Q、L 物理局部路径按英文、简中或日文的实际原生菜单及工程条件识别。按 `write_scope` 与 `readback` 判读实际路径。物理局部写入要求全程序已转换，回执含版本、剪贴板状态和 `atomic_undo=false`。 |
| `read_active_st`, `replace_active_st` | 在 GX Works3 以 UIA 读取活动 ST。写入要求目标窗口在前台，使用原生行跳转局部替换并回读正文。 |

实测范围和拒绝条件见[活编辑工作流](workflows.md#活动窗口读写)。

## Simulator2

Web 工作台为当前启用的 Ladder 版本执行获批测试计划，可分步写入激励、等待响应、检查断言并回放结果。MCP 场景准备和实时采样各有独立入口。

`list_simulator_targets` 发现目标，`connect_simulator` 连接，`get_simulator_status`、`read_simulator_devices` 查看状态和值。`prepare_simulator_scenario` 准备计划。`start_simulator_trace`、`get_simulator_trace`、`stop_simulator_trace` 管理只读采样。

| local 工具 | 参数与结果 |
| --- | --- |
| `write_simulator_devices` | 传 `target_ref`、`values`，一次写入 1–64 个普通 X/Y/M/S 位、D 字或 T/C 当前值。核对 `writes` 与回读的 `values`。 |
| `run_simulator_scenario` | 传 `target_ref` 和 `steps`、`config`、`view_ref`、`suite` 中的一项。查看 `passed`、`code`、`failed_step`、`steps`、`results` 和 `coverage`。保持现有连接，不自动复位。 |

[tool-names.txt](tool-names.txt) 是本次维护依据源码注册项整理的名称集合，用于维护比对；它不是运行时工具可用性的承诺。宿主的 `gxworks_generate_ladder` 等包装器不属于此集合。
