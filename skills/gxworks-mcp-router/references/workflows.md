# 按任务选择工作流

## 创建 GX3 或 PCW 坐标凸轮

本地工具直接读写工程副本，无需选定 Agent 工程。对 RD77GF4 GX3 使用 `create_gx3_cam_project`，对 QD77MS2/4/16 PCW 使用 `create_pcw_project`。用 `diagnose_cam_curve` 确认模板的 `model`、`axes` 和 `cams`。GX3 须已打开过 RD77GF4 的模块扩展参数并保存，多个运动模块时传 `module_member`。省略 `template_path` 时使用 `%LOCALAPPDATA%\gxworks-agent\templates` 下的 `RD77GF4.gx3` 或 `QD77MS2.pcw`。CPU 和模块地址沿用模板，放大器分配可另外导入。

`cams` 每张表传 `cam_number`，并传整数 `master`、`position` 组成的 `points` 或同号 101 型脉冲 `csv_path`。默认保留坐标，传采样选项后从锚点求解。`axes` 可一起更新 Pr.2、Pr.3、Pr.8，先确认单位和倍率。默认使用零凸轮模板，已有表时用 `append=true` 追加未占用编号。修改已有表用 `adjust_cam_curve`。

预览用 `output_policy="preview"`。给定限值后默认 `checked`，所有新增表均须具备限值并通过。核对 `published`、`motion_check`、`preserved_cam_numbers` 和各表点数。有 `cam_storage_estimated=true` 时总容量含估算值。`offline_readback` 表示文件回读，原生冷开、导出和设备运行分别记录。

## 配置 Simple Motion 工程

用 `inspect_motion_project(path=...)` 核对模块、轴单位、凸轮清单和 `findings`。`axes` 和 `sections` 可筛选，`first`、`count` 分页读取 1–600 号定位行。`plc_interface` 给出模块相对地址与已配启动号。

多轴插补从基准轴的 `motion.positions[]` 传完整有序的 `partners`。例如 `{"axis":1,"number":20,"method":"absolute","address":1000,"speed":5000,"partners":[{"axis":2,"address":0}]}`。圆弧两轴都给 `arc_address`，RD77GF4 螺旋再给直线轴的 `address` 和 `pitches`。四轴直线和多轴速度控制用基准轴速度，圆弧与螺旋用合成速度。核对轴参数 Pr.20 与 RD 行内 Da.29，两者的枚举不同。回读的 `interpolation_axis` 从 `reference_axis` 修改，省略 `partners` 保持原组，改回单轴显式传 `[]`。

定位表用 `jump` 的 `jump_to` 和 `condition`（0 无条件，1–10 对应启动块的条件号），`loop` 的 `repetitions` 和 `lend`。块启动的 `for`、`next` 独立配置。速度转位置用 `speed_position_forward` 或 `speed_position_reverse`，位置转速度用 `position_speed_forward` 或 `position_speed_reverse`，位移传非负整数。

用 `configure_motion_project(path=..., motion=..., preview=true)` 预览，再改用新 `output_path`。新建凸轮时可把同一个 `motion` 传给创建工具。完整字段见 `configure_motion_project`。`system_path` 从同型号原生工程替换全部轴的驱动设置。`axis_parameters` 用原始整数单位，不能与创建工具的 `axes` 简写并用。`marks` 按号编辑。`positions` 按轴和编号逐行更新，`blocks[].steps` 替换整段，`conditions` 按号替换。`servo_inputs` 配置输入，`synchronous_axes` 以 `axis`、`main_axis` 和 `cam_number` 绑定输出。`cams[].sync` 仅约束曲线。保存后回读 `findings` 并区分离线文件状态和设备运行。

新绑定编码器时用 `encoder_inputs` 配置 1–4，`main_axis` 为 801–804。`encoder_type=201` 表示 CPU 传入编码器值。`main_axis=201` 则是 QD77MS 第 1 指令生成轴，用 `command_axes` 和 `command_positions`，每轴 100 行，需模板已有对应记录。

## 新建 Direct / Design

完整步序、时序、算法、跨品牌/语言移植以及明确要求“直接生成”使用 Direct。开放式工艺需要权衡方案时使用 Design；不能仅因程序复杂就强制 Design。

Direct：创建或选定实际工程，完整传入需求，读完 `get_generation_context`。按 `generation_input`、`output_contract`、`instruction_research` 进行实现；必要的手册文档读完后再提交顶层 `implementation_review`。不生成试格式示例版本，不在提交前替换用户的地址、时序或停止/恢复语义。

Design：`get_design_context` 返回当前分析合同；`propose_design_plan` 提交分析。遇到 `repair_required` 按返回的 `repair_id` 和路径补交 repairs，不重写未要求修改的部分。将必要参数和方案选择一起展示给用户；`confirm_design_plan` 的 `draft_id`、`approach_id` 使用当前草稿，`parameter_answers` 使用用户实际提供的答案。确认后按 `next_actions` 从确认规格生成。可选推断无法验证不等于用户显式约束可以忽略。

收到 `READ_BUDGET_TOO_SMALL` 时，沿 `next_actions` 用原需求和建议的 `read_budget_tokens` 重新读取，并从新文档开始续页。固定小页 `read_format="paged"` 遇到必需对象过大时，请切回默认 `resolved` 并使用协商预算；若宿主无法承载该对象，规格完整且明确要求直接生成的任务可走 Direct。仍需比较方案的任务应保留 Design，使用支持该预算的客户端继续。

宿主包装器仅在实际可用且符合用户选定模型时使用。包装器与 MCP 服务版本可能不同，不编造包装器参数，也不要求所有宿主安装同一包装器。

## 规格文档

`get_project_spec` 读取文档；`update_project_spec` 按当前 schema 提交 changes，并用读取结果的 `draft_revision` 作为 `expected_revision`。这是修改草稿，不是确认需求。用户确认展示的具体版本后，才提交 `confirm_project_spec(expected_revision=该修订, user_confirmed=true)`。

`get_generation_context(workflow="plan_review")` 是显式规格评审路径；服从它返回的草稿更新合同。不要把所有新建 Direct 任务都路由进 plan_review。生成/编辑使用当前确认规格；对旧版本的检查也要注意其保存时的规格快照，不能将两个版本的要求混用。

## 四语言生成与已有源码修改

| 目标 | 当前源码合同中的常用路径 |
| --- | --- |
| Ladder 新建 | `create_program_candidate(ladder=...)`；使用生成上下文输出 schema，不自行生成 canonical IR。 |
| Ladder 修改 | 读取当前程序/相关网络；按输出合同提交完整或局部候选，或使用 `patch_program`。 |
| ST 新建 | 支持时 `create_st_candidate(operation="generate", st_text=..., declarations=...)`；`create_st_program` 用于向已有工程的实际 resource/task 添加程序。 |
| ST 修改 | `read_st_project` 或 `read_gxw_source` 读取正文、声明和身份，按返回合同编辑。 |
| FBD 新建 | `get_fbd_catalog`、生成上下文 → `create_fbd_candidate(operation="generate", model=...)`。model 的形状和类型取自当前合同。 |
| FBD 修改 | 读取图形、接口和定义，使用单图候选或联合源码事务。沿用已有绑定，新逻辑按当前 CPU 目录选标准块和原生继电图元。 |
| SFC 新建/修改 | 当前版本支持时用 `create_sfc_candidate(operation="generate", ...)` 新建；已有工程先 `read_sfc_project`，按合同编辑。旧服务若仅支持已有源码，不能发送新版生成参数。 |

### ST 数据组织与声明

新建时把工艺原文传给 GX2 的 `get_generation_context(user_requirement=...)` 或 GX3 的 `get_gx3_st_context(plc_model, requirement)`。GX2 在 `generation_input` 中、GX3 在结果顶层返回匹配的 `st_examples`。每个 `example` 给出对应入口的声明和源码写法，先读 `usage`，再按实际工艺改写。已有工程以实际声明和任务为准。

结合 `example_guidance` 确认两例之间的处理顺序、共用声明和事件来源。多个同型设备各自保留历史时，复用同一 FB 类型并分别声明实例。按设备号或段号关联多个字段时，可让各阶段共用一个结构体数组。提交前核对数组边界、循环下标、实例和类型定义。

先沿用已有命名、地址和状态更新顺序。区分请求、允许、命令、反馈和复位，便于在线观察。同类通道比较数组加有界 `FOR`、批量指令和逐项实现。检查每扫描工作量、下标上下界和真实地址映射。少量独立联锁留在 Program 即可。设备或配方的相关字段可用结构体，同型同形数据可整体赋值。无状态计算考虑 Function，单台有复杂状态的设备也适合 FB，多台设备各用独立实例。

互斥条件可用 `ELSIF`，同一选择量的多值或范围可用 `CASE`。按类型选择掩码、`XOR`、`MOD`、类型化常量与显式转换。循环内可用 `EXIT`，`WHILE` 或 `REPEAT` 要能在本扫描结束，跨扫描等待用状态和定时器。`unverified` 提示核对具体形式、声明或型号依据，先看诊断位置和建议。

**GX2 FX3U** 已有四个采样值时，可将以下参数交给 `create_st_candidate`，逐个更新超限位。标签的现场来源按工程确定。

```json
{
  "operation": "generate",
  "declarations": [
    {"name":"iChannel","data_type":"INT"},
    {"name":"samples","data_type":"ARRAY [0..3] OF INT"},
    {"name":"alarms","data_type":"ARRAY [0..3] OF BOOL"}
  ],
  "st_text": "FOR iChannel := 0 TO 3 DO alarms[iChannel] := samples[iChannel] > 100; END_FOR;"
}
```

GX2 新建 ST 用 `create_project(target_mode="st", …)`，默认选择结构化工程并启用标签。完整工程在 `st_text` 内一起提交一个 `PROGRAM 名称 … END_PROGRAM` 和需要的 `TYPE T_Data : STRUCT iValue : INT; END_STRUCT; END_TYPE`、`FUNCTION`、`FUNCTION_BLOCK`，声明各自的参数、局部变量和实例。自定义函数按声明顺序传位置实参，FB 可以使用命名输入，调用后读取输出成员。独立全局标签及接线放入 `declarations`。仅提交正文时交付源码。

确认保存后，新建工程由可见 GX Works2 读取 ASC。核对 `validation.asc_import`、`gx_compile`、`native_save`、`cold_reopen` 和 `native_counts`。新建 Q/L 工程默认登记为扫描程序，FX 保留执行程序。通过 `execution_type` 和 `task_path` 确认冷重开后的分组和任务。检查 `st_check.source_corrections` 中的修正，`findings` 和 `native_findings` 分别给出源码和原生诊断。用 `delivery.primary_artifact` 判断交付内容。成功时用 `gxw` 取工程、`st_source` 取完整 ST、`st` 取主程序正文。环境不可用时按 `delivery.reason` 查看原因，用 `st` 取源码，可另取 `asc` 和全局标签 CSV。

若 `activation_blocked=true`，用保存回执中的 `version_id` 查诊断产物和 `validation.native_phase`。断线后先用原 `request_key` 查询状态。新工程尚无可编辑 GXW 时，解决环境问题或修正源码后，用新 `request_key` 和 `operation="generate"` 提交完整源码。修改已有 GXW 用实际来源和任务，补充实现需要的局部变量，提交完整声明列表时保留其他行。已有 Function 和 FB 分别用 `edit_st_function` 和 `edit_st_fb`。

**GX3 FX5U** 将一行采样值限幅后存入另一行，以下为 `validate_gx3_st` 的参数。新建时加上新的绝对 `output_path`，将示例中的字段原样传给 `create_gx3_project`。

```json
{
  "plc_model": "FX5U",
  "local_labels": [{"pou":"ProgPou","declarations":[
    {"name":"iChannel","data_type":"INT"},
    {"name":"aSamples","data_type":"ARRAY[0..1,0..3] OF INT"}
  ]}],
  "new_pous": [{
    "name":"F_Adjust","pou_type":"function","return_type":"INT",
    "local_labels":[{"name":"iRaw","class":"VAR_INPUT","data_type":"INT"}],
    "st_text":"F_Adjust := LIMIT(INT#0, iRaw, INT#100);"
  }],
  "st_text": "FOR iChannel := 0 TO 3 DO aSamples[1,iChannel] := F_Adjust(aSamples[0,iChannel]); END_FOR;"
}
```

### FBD 组织与复用

FBD 新逻辑优先用当前 CPU 支持的传送、算术、比较、定时计数、选择、限幅、沿检测标准块和原生触点、线圈。用网络划分、步序和命名中间量表达顺控、报警及互锁，避免布尔门堆叠和封装一次性普通业务。传送块以目录给出的 `MOV`、`MOVE_E` 等实际拼写和端口为准。继电网络需要常供电时，在 `nodes` 中声明 `{"id":"rail","kind":"left_rail"}`，从 `rail.OUT` 连接各起始触点；每网络使用一个显式左母线。

生成上下文按工作台与工程绑定的精确 CPU 查可用接口。GXW 使用共享 CPU 菜单时，已选定的具体型号决定调用准入。选择、限幅和条件传送候选有 `task_behaviors` 标记。手册用于确认动作、类型、有符号性和适用条件。块名、库归属、端口和 EN/ENO 以当前工程目录为准。

主图上下文包含已保存的项目自定义 FB 类型和端口。明确要求复用时，在单图候选传 `reuse_constraints`，指定 `fb_type`、`minimum_instances`，以及工艺要求的 `protection_contacts`、`standard_timers` 和 `outputs`。提供输出时，检查会沿连线和在先网络唯一写入的 BOOL 信号，找出各输出需要的 FB、触点和官方定时块。这个静态检查确认图形可见和连接关系，工艺时序仍由独立验证覆盖。FB 保持和中间状态放在私有 `VAR`，外部映射输出集中赋值，避免 C9300。
- 从候选回执的 `validation.fbd_lint` 与 `error.findings` 读取网络号、节点和修改建议。优先修复本次编辑引入的错误，再复核告警和保存图形。

FBD 主图优先使用已有标准块，多实例复用时共用一个 FB 定义。结构化 FBD 工程用 `create_fbd_candidate` 的 `create_st_fb` 离线提交名称、接口和 ST 正文，可作为首个操作。已有 FBD 工程还可用 `create_fb` 创建空 FBD 功能块，再选中新源码编辑图形。已有 ST 功能块用 `edit_st_fb`。按目标 ST 规则书写表达式，例如 FX3U 的前缀 `NOT(expr)`。用带职责的接口名，如 `StopRequest`，GX Works2 会拒绝将 `Stop` 用作标签名（C5054）。保存后回读实际接口和源码身份，每个独立状态用独立实例。

从定义阶段切到主图阶段时，需求有时只称呼设备类型。若任务目录未列出新注册的 FB，用实际名称 `function_block:<类型名>` 和所需的原生模板重新读取 `get_generation_context(templates=[...])`。按保存的接口和原需求核对每个实例的绑定。

ST 正文、接口、FBD 调用者和声明有联动时，优先使用 `edit_gxw_project` 同一离线事务提交；固定明确的 `version_id` 和源码身份。它不接受 `generation_context_id`。声明字段省略通常保留原表，提交列表通常替换整张表；按操作合同保留未改成员。软元件注释同样遵守当前替换/保留合同，不把缺省当删除。

## 外部文件与只读分析

外部 GXW 先 `inspect_gxw_project`；需要保存成 Agent 版本时再 `import_gxw_project`。已打开工程先发现窗口，再读取绑定快照。CSV 用 CSV 检查工具。`source_ref` 可传给接受此参数的分析工具，不把它当版本 ID。

外部 .gx3 先 `inspect_gx3_project(path=...)`。若为 `protected`，依照 `evidence_boundary` 报告哪些证据无法读取。若为 `inspected`，用返回的 `gx3_ref` 和 `sources[].source_id` 读特定来源，也可直接传 `path`。列表用 `next_offset` 续读，ST 的 offset 以文本片段计。单个 LD 梯级或 FBD 工作表出现 `next_detail_offset` 时，用该条目的 `item_offset` 作为 `offset`，用 `next_detail_offset` 作为 `detail_offset`。按需要回溯设备或检查项目。结合 `analysis_state` 报告缺口。FBD 可见连线仅限局部拓扑，编译和 PLC 运行均无离线验证。

### GX Works3 编写与交付

先按用户要求确定工程语言，分别记录每个 Program、FB、Function 的名称和语言。工具报错时保留每个 POU 的要求，报告实际限制，未经用户明确确认不得换语言。用户指定 LD 主程序 + ST FB 时，主程序保持 LD，只有指定的 ST FB 用 `language="st"` 和 `st_text`。

新建 ST 工程的主程序为 `ProgPou`。预检、创建均用顶层 `st_text`，创建也接受原字段 `initial_st_text`，两者不能并传。额外 ST POU 用 `new_pous`。物理 X/Y 地址可直接在正文使用。一次创建并编译可用 `compile_after_create=true`。分步发布时将最终路径留给 `save_output_path`，创建和编辑使用各自的新路径。已占用时检查 `suggested_output_path`。改变断言或时序需另传 `scenarios` 并省略 `recheck_of`，新场景结果与原场景分别报告。

用户要求在编译成品上验证指定行为时，给 `compile_gx3_project` 传入新的 `request_key`、`save_output_path` 和 `scenarios`。按 `engineering_delivery.goal_status` 判断交付，在 `get_gx3_compile_status` 中用原标识和 `scenario_id` 查看观测。环境中断时先核实执行状态。断言不符时核对失败步骤和写入位置，按授权范围修改后另存，用新请求和 `recheck_of` 指向原请求重跑各组。

FBD/LD 自由画布以 `get_gx3_fbd_context` 获取精确 CPU、GX Works3 版本、官方块真实引脚与已保存 ST FB。离线未检测到安装时 `version` 为 `null`。按 `context.cpu_capability.available` 和返回的块目录编写，`previously_verified` 只表示版本实测历史。宿主依据需求生成 `networks` 中的逻辑节点和有向端口连接。带触点的网络从 `leftPowerRail` 接入，块名与端口名采用查询结果。自动布局生成坐标、执行号和正交折线。

显式多实例复用用 `reuse_requirements` 提交 FB 类型、最低独立实例数、主图可见的块和保护、输出信号。内部状态优先在各 FB 的私有 `VAR` 声明。增量更新通过 `symbol_edits` 指定已有图元 `local_id`，也可以追加独立网络。

在 local 模式调用 `author_gx3_fbd`，沿用同一需求、CPU 与来源，只在新输出路径发布。检查 `diagnostics`、`comparison`、`topology` 和 `layout_metrics`。离线验收使用编译、独立冷重开及源码对比。

1. 用 `validate_gx3_st(plc_model, st_text)` 做静态预检，带上同批 `structs`、`global_labels`、`local_labels` 和 `new_pous`，创建或编辑时沿用。迁移时传 `source_plc_model`，改造已有工程可传 `gx3_ref` 或 `path` 绑定标签和设备上下文。按 `diagnostics` 的 POU、行列、规则和建议修正。
2. 在 local 模式中，新建用 `create_gx3_project` 同时提交 `initial_st_text` 和 `device_comments`。改造用 `edit_gx3_project` 回写到新文件，并以 `device_comments` 补齐所用软元件的中文短注释。ST 源和块都唯一时，`st_edits` 每项只填 `st_text`。有多个候选时使用返回的来源和块 ID。软元件注释的 `null` 表示删除。
3. 用新的 `gx3_ref` 调用 `lint_gx3_project`，逐条处理或说明联锁、复位、状态推进、写入与扫描顺序方面的安全告警。调用 `compile_gx3_project` 时默认开启 `check_program=true`。要交付文件时填新的 `save_output_path`。结合 `compile.errors`、`compile.warnings`、`compile.check_warnings` 和 `static_diagnostics` 查看诊断，再核对 `cold_reopen.status`。`cold_reopen.comment_visibility` 报告最多 16 个设备注释的原生抽查结果。随后按 `next_actions` 盘点并回读源码。

iQ-F/iQ-R 梯形图先按 CPU 调用 `validate_gx3_ladder(plc_model, rungs)`。iQ-F 的 X/Y 用八进制，iQ-R 的 X/Y 用十六进制，B/W 在两系列中均用十六进制。每条梯级例如
`{"conditions":{"kind":"no","device":"X0"},"outputs":[{"op":"OUT","device":"Y0"}]}`。
`conditions` 可使用 `series` 或 `parallel` 的递归 `items`，多个 `outputs` 自动并联。省略条件或传 `[]` 时自动用 `SM400` 实现无条件执行。梯级 `comment` 显示在预检摘要中。
检查 `write_path`。`supported_ops` 列出离线 LDDB 网格能力，`body_mld_capabilities` 列出扩展能力。扩展应用指令按 `{"op":"SFTL","args":["M10","M100",8,1]}` 提交，整数操作数转为 `K` 常量。积算定时器可写 `{"op":"OUT_ST","device":"ST0","preset":10}`。变址和已声明的标签使用原操作数拼写。无条件的 `FOR`、`NEXT`、`FEND`、`P0`、`SRET` 各独占一条梯级并省略 `conditions`。`CALL` 使用 `args:["P0"]`。新 Inline ST 写 `{"op":"INLINE_ST","st_text":"D0 := 1;"}`。iQ-F 与 iQ-R 都可用 `FF` 反转位软元件。`ALT` 仅用于 iQ-F。
不依赖新增声明的梯级可用 `create_gx3_project(language="ladder", initial_rungs=..., device_comments=...)` 一次创建。带结构体、标签或自定义 FB 的梯形图工程分两步处理。

1. 用 `create_gx3_project(plc_model=目标CPU, language="ladder", output_path=中间路径)` 建空工程。保留返回的 `gx3_ref`。
2. 调用 `edit_gx3_project`，传该 `gx3_ref` 和另一条新 `output_path`。按需提交 `structs`、`global_labels`、主程序 `local_labels`、`new_pous` 和 `ld_rungs`。普通 LD FB 填 `pou_type="function_block"`、`language="ladder"`、自己的 `local_labels` 与 `rungs`。主程序实例放到所属标签组，调用梯级放到 `ld_rungs.rungs`，用 `fb_call` 接线。LD FB 的 VAR、VAR_INPUT、VAR_OUTPUT 接受 BOOL、INT、DINT、REAL。R04ENCPU 和 FX5U 还接受已声明的结构体，以及上述标量或结构体的一至三维数组。两种 CPU 的 VAR_IN_OUT 也可用这些类型。遇到限制时指出具体 POU 和引脚，更换语言须先取得用户确认。

交付文件保存后用 `inspect_gx3_project(path=最终文件)` 按 `next_offset` 读完 `sources`，按 `pou` 和 `kind` 核对每个 `language`。缺失、未知或不符时按[结果处理](result-handling.md#保存批准与产物)报告。

改造用 `edit_gx3_project(ld_rungs={"mode":"replace","rungs":[...]}, device_comments=...)`。
追加用 `append`。多个 LD 来源时用 `ld_rungs.source` 指定成员或 POU。填写各梯级的 `comment`，每条最多 1024 个 UTF-16 码元，换行占两个。`rung_comment_count` 统计本次新增并落盘的行声明，`device_comment_count` 统计结果文件已有及新写入的原生软元件注释。若出现 `comment_warnings`，可用 `device_comments` 补齐软元件注释。冷重开后用 `read_gx3_source` 读取紧邻梯级之前的 `kind="statement"` 条目，用 `trace_gx3_device` 核对条件和软元件注释。
当 `write_path="bodyMLD"` 时，使用本机 GX Works3 原生导入、隔离编译并冷重开，核对预期指令和两次导出。`compile.import_version.previously_verified` 记录该版本此前是否已实测，未知版本也执行相同检查。追加合并现有指令流、行声明和 Inline ST 正文。导入失败看 `compile.xml_import`，编译后核对 `compile.cold_reopen` 和 `compile.xml_export`。基础离线整段替换仍要求来源没有旧布局的 Inline ST 或控制元数据引用。

比较触点用 `data_type` 选择 `int16`、`int32`、`float` 或 `string`。整数比较可直接写入离线网格，含扩展操作数或其他扩展指令时按整组梯级选择路径。`width=16/32` 与整数类型等价，同时指定时须一致，两者均省略时为 16 位。FX5U、R04CPU 的实数比较和 `EMOV` 等指令的实数源操作数接受设备、REAL 标签、JSON 数值或 `E` 常量。JSON `60` 和 `75.5` 分别生成 `E60`、`E75.5`。GX Works3 1.128.0.1 接受 `E60.0`，并导出为 `E60`。实数位置填 `"K60"` 会在预检提示改为 `60` 或 `"E60"`。`EBIN` 的源是十进制科学计数表示的字数据，使用存有该表示的设备。字符串常量保留三菱双引号。梯级用 `branches=[{conditions,outputs}, ...]` 时，每个分支继承顶层 `conditions` 并串接自己的触点。`P0`、`I0`、`I50`、`FEND`、`SRET`、`IRET` 独占梯级。`EI`、`DI` 使用普通条件输出写法。

GX Works3 1.128.0.1 的默认 FX5U 工程通过 `OUT ST0 K10`，默认 R04CPU 工程通过普通长定时器 `OUT LT0 K10`。互换这两个定时器写法时，原生导入返回 `0x1903`。R04CPU 的 `LST0` 定时器样例和 `CALL P0 / FEND / P0 / SRET` 组合也被拒绝。后者在 FX5U 通过，`LZ0` 变址样例则在 R04CPU 通过、在 FX5U 被拒绝。脉冲、定位和模块指令按 CPU、参数与硬件条件编译。Simulator3 点位采样不能验证脉冲波形。对变址目标、移位范围和控制流，静态读取的 `evidence_boundary` 给出可确认的范围。

R04CPU 默认的 `ST` 与文件寄存器 `R` 分配为零。默认工程上的 `MOV K123 R0` 可以编译，Simulator3 的 `DeviceWriteRun` 仍拒绝写 `R0`（HRESULT `1`，原生码 `0x010A4031`）。标准 PLCopen 项目导入没有 CPU 内存分配设置。需在 GX Works3 的 CPU 参数中配置点数和文件寄存器，并针对该工程独立验证。

三个文件产出工具都要求新的 `.gx3` 绝对路径。

支持声明导入的 CPU 用 `local_labels=[{pou, declarations}]` 按名合并。ST/LD Program 用局部 `VAR`，ST Function 可另加 `VAR_INPUT`，ST FB 还可加 `VAR_OUTPUT` 和 `VAR_IN_OUT`。已有变量保留类别。改变接口时同步更新调用者。全局标签合并到 `Global` 表。XML 声明可用一至三维数组和显式长度的 `STRING[n]`。数组不直接绑定设备或设置标量初值。

GX3 的标准 `TON` 实例写作 `{"name":"tonWait","data_type":"TON"}`。主程序放入 `local_labels` 对应组的 `declarations`，新增 FB 放入该项的 `new_pous[].local_labels`。每个独立计时任务声明自己的实例，按扫描调用 `tonWait(IN := bRun, PT := T#500ms);`，从 `tonWait.Q` 和 `tonWait.ET` 读取结果。IN、Q 用 BOOL，PT、ET 用 TIME。实例不填 `device` 或 `initial`。

`new_pous` 中的 ST Function 需要 `return_type` 和至少一个 `VAR_INPUT`，新增 ST Program 追加到 `MAIN` 扫描资源。已存在的 Inline ST 正文用 `inline_st_edits` 修改。原生导入后用独立副本编译并核对冷重开导出。单独保存声明仍为 `stale`，`declaration_import_version` 记录版本信息。用 `cold_reopen.pous` 核对 POU 名称，再用 `inspect_gx3_project(include_declarations=true)` 和 `next_offset` 回读声明。

SFCPU 和 PSFCPU 无头新建返回受保护空工程的 `output_path`，`gx3_ref` 为 `null`。编辑、编译和 Simulator3 采样返回 `GX3_PROTECTED`。在 GX Works3 中打开后继续操作。`RJ72GF15-T2`、`RJ72GF15-T2(SR)` 和 `RJ72GF15-T2(LR)` 的程序新建返回 `parameter_only_target`。

可先用 `new_pous` 保存 FB/FUN，再按需对新 `gx3_ref` 添加实例和调用。默认模式下，编译和冷重开可完成，下载列表未验证时 `pou_download.status` 为 `unsupported`。在受支持版本显式开启下载检查后，缺失或 0 字节的必需文件会让 `compile_gx3_project` 返回 `incomplete_pou_download` 并拒绝发布。[GX Works3 接口来源与下载列表限制](../../../docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)

LD 调用 FB 时，在局部或全局标签中声明实例，使用独占梯级 `{conditions, fb_call:{instance, inputs, outputs, in_outs, eno}}`。`inputs` 和 `outputs` 以引脚名为键、设备或标签为值，可省略普通引脚。VAR_IN_OUT 必须逐一写入 `in_outs`。`new_pous` 创建的 FB 默认启用 EN/ENO。LD 用 `conditions` 接 EN、`eno` 接 ENO，省略 `conditions` 或传 `[]` 时用 `SM400` 接 EN。ST / Inline ST 无条件调用此类 FB 时显式传 `EN := TRUE`，有条件调用时传入相应 BOOL。调用无 EN/ENO 的自定义 FUN 使用 `{fun_call:{function, inputs, result}}`，绑定全部输入及一个返回值。编译回执可核对同会话的 `warm_pou_download` 与冷重开的 `pou_download`。

#### GX3 LD 结构体引脚

R04ENCPU 和 FX5U 的普通 LD Program 调用普通 LD FB 或已有 ST FB 时，按接口原名绑定。例如 `RobotA` 的 `stIn` 为 `VAR_INPUT ST_RobotIn`，`stOut` 为 `VAR_OUTPUT ST_RobotOut`，调用梯级可写成下面这样。

```json
{"fb_call":{"instance":"RobotA","inputs":{"stIn":"g_stRB_In[1]"},"outputs":{"stOut":"g_stRB_Out[1]"}}}
```

同类型标签 `stMainIn`、同类型成员 `stMachine.stRobot` 也能直接接 `stIn`。传单个元素时，每维均需一个界内整数常量下标。`g_stRB_In[1].bEnable` 接 BOOL。整数组引脚直接传数组，逐维比对上下界和顺序，结构体元素还要核对类型名。例如下面的 `srcRobots` 与实参均为 `ARRAY[0..2] OF ST_RobotIn`，`refGrid` 与实参均为 `ARRAY[0..1,0..2] OF INT`。

```json
{"fb_call":{"instance":"GridA","inputs":{"srcRobots":"g_stRB_In"},"in_outs":{"refGrid":"g_aiGrid","refAmount":"D40"}}}
```

每个 VAR_IN_OUT 需要同类型的可写标签、成员或数组。BOOL 也可接 M，INT、DINT、REAL 可接 D，DINT 和 REAL 占连续两字。不要重复绑定同一引脚或传入常量、只读成员。需要两份修改都生效时，给不同引脚分配独立存储区。两种 CPU 的 Simulator3 同址 INT 测试中，第一引脚从 111 改为 118，第二引脚和全局量仍读到 111，写回后实参为 111。

已有 ST FB 先核实调用者和实例类型，来源为 `unknown` 时核对编译后另存的工程。普通 LD FB 新声明不接受 WORD、DWORD、TIME、STRING[n]。已有 ST FB 的标量 WORD、DWORD 调用规则保持不变。这条路径不扩展 GX2、`fun_call` 或 TON。

编辑已有 LD FB 正文时，以 LD 调用、ST 和 Inline ST 解析结果确定调用关系。已有实例可以尚未调用。若无法排除 FBD 或不完整正文中的调用，停止自动转换并报告来源。确定未调用时需要唯一可识别的已调度 LD Program。适配器私下补齐临时实例和所有双向实参，校验调用后恢复原调用者，按 `fb_conversion` 分开核对临时重建与最终 `BuildProject`。

检查 `ladder_fb_calls.compile` 与 `cold_reopen` 是否均为 `matched`，再用 `inspect_gx3_project(include_declarations=true)` 分页核对接口类别、结构体名和数组范围。自动化测试涵盖同容量错布局、读写属性变化、实参对调和临时变量残留。两型号均已原生编译、保存、冷重开 LD 和 ST 两种被调工程。各型号的双实例 LD 工程通过 20 步整数组和 22 步双向写回仿真。离线调用图可为 `partial/opaque`，`pou_download.code=download_layout_unconfirmed` 表示下载文件布局仍未确认。

#### Simulator3 采样

对支持 Simulator3 的 CPU 可用 `read_gx3_simulator_devices(gx3_ref=..., devices=["D20","M10","Y0","SM400"])` 观察编译成品。也可用 `path`，每次接收 1–64 个不同地址，默认超时 90 秒。D 值为无符号 16 位字。M/Y/SM 每个地址返回 0 或 1。采样来自隔离的 Simulator3 副本，结束后检查 `simulation.stopped`。若工具要求先编译，按 `next_actions` 使用可读工程副本。若返回 `simulator_cpu_error` 或 `simulator_plc_stopped`，读数为空，检查 `simulation.run_status`、`simulation.error_code`、`simulation.diagnostics` 和 `native_diagnostic`。

需要验证带输入激励的行为时，在 local 模式对已编译的可编程非安全 iQ-F/iQ-R 工程调用 `run_gx3_simulator_scenario`。每步先写入，再等待扫描，然后读取并比对 `expect`。例如用两步分别写 `X2=1` 和 `X2=0`，在释放后的步骤读取工步和输出。期望项都要在本步 `reads` 中。位值使用 0、1 或布尔值，字值输入范围为 −32768 到 65535，返回和比较时按无符号 16 位字解释。iQ-F 的 X/Y 使用八进制，iQ-R 的 X/Y 使用十六进制。等待默认 150 ms，单步最多 15000 ms，累计最多 45000 ms。`timeout` 默认 180 秒，可设 15–300 秒。

支持 21 款 CPU。iQ-F 为 FX5S、FX5U、FX5UC、FX5UJ。iQ-R 为 R00/R01/R02/R04/R08/R16/R32/R120 CPU，R04/R08/R16/R32/R120 ENCPU，以及 R08/R16/R32/R120 PCPU。FX5UC 的保存和在线身份均为 FX5U。可在 `reads` 和 `expect` 中核对 `SD0=0`、`SD203=0`、`SM403=1`。

多程序文件用读取结果选程序；用户已经给了明确程序时不再提问。仅在真实歧义会改变修改对象时确认。失败或身份未知时保留原文件，不创建另一个同名工程来假装接管成功。

## 活动窗口读写

以下工具仅在 `--mode local` 可用，用户明确要求在线或前台操作时才启用，默认走离线编辑。工具直接绑定本机打开的工程与活动程序。回读针对编辑器内容，修改仍待手动保存。完整读取超出 MCP 响应大小限制时返回 `READ_OBJECT_TOO_LARGE`。工具回执为拒绝、未确认或结果未知时，重新读取实际内容后再决定下一步，避免重复写入。

- **GX Works2 ST**。用 `list_gxworks2_sessions` 取得同一 MCP 会话的 `session_id`，以工程绝对路径、CPU、`owner` 和 `kind=program|fb|function` 调用 `read_gxworks2_active_st`。1.635.0.1 英文界面实测 BOOL、INT、DINT、REAL 和 STRING(32) 函数，简中和日文界面各实测 BOOL 函数。大正文可传从 1 开始的 `start_line`、`max_lines`，按 `next_start_line` 续读，同一版本的 `source_sha256` 一致，各页 `source` 可直接拼接。用 `edit_st_selection` 和唯一的 `prefix + expected + suffix` 在原 `RichEdit20W` 中替换。可用 `expected_sha256` 核对完整读取版本，或用 `syntax_check=true` 在写前检查候选语法，范围为 `syntax_only`。以 `status=matched` 确认回读，正文留在编辑器中待保存。
- **GX Works2 简单 LD**。仅在用户明确要求在线或前台操作时使用，默认走离线源码编辑。绑定 `session_id`、工程绝对路径和 `program_name`，可用 `read_live_ladder` 读取活动程序并获取步号与相邻锚点。该读取工具使用 CSV。活动差分的写入范围以 `apply_live_ladder_diff` 回执的 `write_scope` 为准。
  - 默认 `write_mode="auto"`。满足运行时条件时，单指令走 `ladder_block_list`，整块增删换走 `ladder_block_native`。这两种写入各自独立重开列表回读，写入调用内无活动程序 CSV 导出或导入。合法的批量差分可走 `active_program_csv`，该路径导入后独立重导整页。它支持 FX3U/FX3UC、FX3G/FX3GC、FX3S、Q03UDV 的已确认步宽。
  - `write_mode="local_block"` 限定物理局部编辑，条件不满足时显式拒绝。`write_mode="csv"` 选择原活动程序 CSV 路径。无写入时 `write_scope="none"`。指令锚点传 `op` 和 `args`，梯级锚点传完整指令数组，程序首尾缺少锚点传 `null`。可加 `expected_block` 精确核对旧梯块的 Unicode TSV，包含步号、声明和注解。
  - `insert_instruction` 在 `step` 对应的 `expected` 指令前插入 `replacement`，`delete_instruction` 从梯块列表删除该指令。整块插入的步号指向后续梯级或 `END`，整块删除与 `replace_rung` 指向旧块首步。替换沿用删除的邻块锚点并附完整 `replacement`。新梯块可附 `statement` 和逐指令的 `notes` 数组，空注解用 `null`。
  - 工具先检查整个程序的未转换状态。出现丢弃提示时选 No，返回 `unconverted_program`。写入拒绝读出、监视、模拟、RUN 中写入、受保护指针/控制边界，以及无法确认的原生梯块。整块替换先粘贴并回读，再剪切移位后的旧块。用 `completed_phases`、`pending_phase` 和 `current_state` 判读失败现场。`atomic_undo=false`，`clipboard_status` 报告纯文本剪贴板恢复结果。供体为工具启动的单独隔离工程，验证新块后关闭。
  - 物理局部通道标记为 FX、Q、L 全型号适配，实际写入按原生布局和工程条件核对。命令来自已加载的英文、简中或日文菜单。Q/L 使用工程保存的软元件分配核对步宽。原生列表提交和剪贴板粘贴可改变注解占用的步数，工具会核对注解正文、步号和相邻梯块。单程序工程的受管供体只含目标新块和 END。多程序工程要求能取得匹配的空白供体和软元件分配。
  - 英文 GX Works2 1.635.0.1 的 FX3U 混合工程中，单指令替换、插入、删除分别约 5.21、5.27、4.11 秒，整块插入、剪切、两阶段替换约 15.03、6.68、19.17 秒。计时含独立回读，整块插入及替换还含供体启动和退出。
- **GX Works3 ST**。指定 `GXW3.exe` PID、`.gx3` 工程绝对路径和活动 `program`，调用 `read_active_st` 以 UIA 读取 LF 归一化正文。即使 `previously_verified` 为 `false`，也按活动编辑器和正文回读结果判断。用 `replace_active_st` 替换唯一匹配的 `old`，可将读到的完整 `source` 作为 `expected_source`。写入要求目标位于前台，经原生行跳转局部替换并回读。发现无法完整恢复的非纯文本剪贴板时会拒绝。
- **GX Works3 其他活编辑路径**。普通 LD 仅保留实验 CLI，导入后须显式执行原生转换，再重新导出核对，未接入 MCP。GX3 FBD/LD 的自绘网络列表未通过真机定位核验，未接入 MCP。GX3 `AttachProject` 加 XML 导入会销毁原编辑页 HWND，未接入原页写入。

GX Works2 活编辑回执的 `software_version` 来自已绑定进程。`verified` 表示真机版本 1.635.0.1，英文、简中和日文应用界面均已执行 LD 或 ST 活编辑。`adapted` 表示其他 1.x 运行时的控件、标题和所需菜单或对话框符合结构检查。日文 LD 真机验证使用简中 Windows 文件选择框。内部 ABI 与受管工程操作沿用原版本限制。

在 VMware 隔离离线工程中，1.576.0.1 和 1.615.0.1 的简中界面、FX3U/FX3UC 均返回 `adapted`。两版实测了从软元件注释切到 MAIN、带行声明的 LD 梯级 CSV 编辑与重导回读，以及 ST Program 正文局部替换和全文回读。简中原生 LD 标题为 `[PRG]读取 MAIN (只读) 3步` 时，读取和编辑均返回 `read_only_mode`。1.640.0.1 目前只有离线结构模拟。

物理局部通道在两个 VMware 版本上分别通过 FX3U/FX3UC、Q03UDV、L02/L02-P 的列表替换和两阶段整块替换，均为 `adapted`，独立回读匹配且零 CSV 传输。宿主机 1.635.0.1 的九个型号菜单项在英文和简中均通过。日文界面通过七个，Q03UDV 和 Q06UDV 的本机日文安装在打开工程时返回 `ES:03ff0004`。

## GX Works2 梯形图功能块

先用 `inspect_gxw_project` 选取 Program 或 FB 的逻辑 `program`，已保存的版本用 `read_gxw_source`。核对接口声明、正文覆盖和调用绑定三项。正文的 `coverage.parse_status=partial` 表示存在未解码记录，按 `coverage` 的三类网络计数和 `unknown_record_indices` 定位。调用者的 `fb_calls` 给出各实例的形参、实参、转送记录和绑定缺项。普通 CALL 不作为 FB 调用。

带标签的简单工程可用 `edit_gxw_project` 提交一个 `create_ladder_fb` 编辑。用当前版本和调用 Program 的 `source_name`，命令填 `name`、`declarations`、`instructions`（标签操作数前缀为单引号，不写 END）。可选 `calls` 中每项用独立的 `instance`，`arguments` 将所有 BOOL 输入口和输出口按名绑定到位设备或标签。保存后选中返回的新版本再读。未启用标签时，在 GX Works2 启用标签并保存副本后导入，保留原 CPU。

对于识别出的内联 ST，`shared_in_out` 表示与输入共用实参，转送记录见 `input_record_indices`。`unconnected` 表示未接线。原生全窗口监视前完成转换和全部编译，打开 FB 窗口时选定调用实例。若仍提示存在未编译的程序，核对 FB 的待编译状态和实例列表。

若要求可见创建，在已保存的 FX3U 工程上用 `execute_native_engineering` 的默认批次。带标签的简单工程用 `create_ladder_fb` 和 `source_name` 创建空 FB，结构化工程用 `create_st_fb`。沿用当前审批流程。

## GXW 离线交付与可见编译

使用支持的离线 GXW 读写流程保存工程。`compile_project` 构建 Core 产物。需要厂商编译结果时在已绑定的可见 GX Works2 工程中使用 CompileInspector。界面状态不明确时，用 `list_gxworks2_sessions` 识别窗口，再用 `inspect_gxworks2_ui(mode="live")` 查看实际控件和状态栏。旧 `validate_project(native=true)` 与 `execute_native_engineering` 的 `background` 及依赖进程内存的 `live` 请求返回 `CAPABILITY_UNSUPPORTED`。可用范围见[原生能力](../../../docs/NATIVE-CAPABILITIES.md)。

## Simulator2 测试与观察

在原工程用 `get_operation_status` 传入 `version_id` 和本次 `run_ids`，需要实际 Simulator2 结果时在 `required_checks` 中指定 `simulator2`。分开报告版本保存、原生检查和测试结果，重新编辑后按新版本核对。

在 local 模式用 `connect_simulator(plc_model="FX3U")` 连接已启动的目标，按实际 CPU 替换型号。从 `targets` 取 `target_ref`，后续操作使用同一引用。普通软元件写入可调用 `write_simulator_devices`，例如传 `values={"M0":1,"D10":120}`。这次写入不会锁定值，扫描程序可再次改写。

多步验证用 `run_simulator_scenario`。假设测试逻辑让 Y0 跟随 X0，可用以下参数。每步按写入、等待、读取、断言的顺序执行，断言地址须出现在该步 `reads` 中。

```json
{
  "target_ref": "<target_ref>",
  "steps": [
    {"label":"按下","writes":{"X0":1},"wait_ms":150,"reads":["Y0"],"expect":{"Y0":1}},
    {"label":"松开","writes":{"X0":0},"wait_ms":150,"reads":["Y0"],"expect":{"Y0":0}}
  ]
}
```

已有类型化计划时，用 `prepare_simulator_scenario` 返回的 `view_ref` 或 `suite` 替换上述 `steps`。也可直接传原始 `config`。声明为 input 的 X/M/D 信号需在 `initial` 中给出初值。执行后检查 `results[].assertions` 和 `invariant_violations`，用执行结果中新的 `view_ref` 调用 `get_simulator_trace`。没有构建 Web 前端时仍可执行，`url` 为空。

需要将回归记录保存到当前 Ladder 版本时，用 Web 工作台的测试计划。获批后工作台导入程序与注释、准备 Simulator2、执行测试并保存结果。

实时观察用 `start_simulator_trace`，读取 `get_simulator_trace` 后用 `stop_simulator_trace` 结束采样。采样和准备计划都不会触发写入。连接已有目标时 `program_correspondence` 为 `unverified`，结果只描述本次仿真，不能证明某一版本已下载执行。

## 指定本地模型与 token 统计

先确认用户指定的代码目录和已保存配置；仅查看脱敏后的配置标识、模型名、接口地址和参数，不输出密钥。内置 Workbench/模型运行时才使用保存的 provider 配置，独立 MCP 通常由宿主模型消费上下文。

复用现有运行入口和配置，不为测试更改全局活动模型或模型调优参数。用户要求多轮独立测试时，每轮使用同一完整输入与新工程/会话；保留实际生成结果与所有请求，包括运行流程自己的修复或重试，并分别汇总轮次和请求数量。

统计流式用量前，确认当前 provider 合同支持并启用了 usage 返回；只调整本次观测选项，不改全局配置或采样参数。输入和输出 token 优先用 provider 的实际 usage，并说明是否包含推理 token。上下文资料 token 以实际送入模型的资料文本或对象单独计数，注明 tokenizer 或估算方法。MCP 分页预算、字符数和整段 system prompt 长度不能用作精确的资料 token 数。服务未返回 usage 或模型 tokenizer 不可用时，标明缺失或估算。
