# 按任务选择工作流

## 新建 Direct / Design

完整步序、时序、算法、跨品牌/语言移植以及明确要求“直接生成”使用 Direct。开放式工艺需要权衡方案时使用 Design；不能仅因程序复杂就强制 Design。

Direct：创建或选定实际工程，完整传入需求，读完 `get_generation_context`。按 `generation_input`、`output_contract`、`instruction_research` 进行实现；必要的手册文档读完后再提交顶层 `implementation_review`。不生成试格式示例版本，不在提交前替换用户的地址、时序或停止/恢复语义。

Design：`get_design_context` 返回当前分析合同；`propose_design_plan` 提交分析。遇到 `repair_required` 按返回的 `repair_id` 和路径补交 repairs，不重写未要求修改的部分。将必要参数和方案选择一起展示给用户；`confirm_design_plan` 的 `draft_id`、`approach_id` 使用当前草稿，`parameter_answers` 使用用户实际提供的答案。确认后按 `next_actions` 从确认规格生成。可选推断无法验证不等于用户显式约束可以忽略。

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
| FBD 修改 | 读取图形、接口和定义，使用单图候选或联合源码事务。复杂控制可用职责明确的 ST FB 组装，缺少实现先创建完整 FB。 |
| SFC 新建/修改 | 当前版本支持时用 `create_sfc_candidate(operation="generate", ...)` 新建；已有工程先 `read_sfc_project`，按合同编辑。旧服务若仅支持已有源码，不能发送新版生成参数。 |

当前 public 的 ST 新建字段为 `st_text`，不同连接可能暴露旧字段；以实际 schema 为准，不同时塞入猜测的别名。创建 ST Program 需要已有资源和任务；新建 ST 工程使用 generate 合同。

FBD 首个 `create_st_fb` 可按支持的 CPU 无基底创建 FBD 工程，后续定义和主图以实际保存版本为基础。独立状态用独立实例，使用已读端口与类型，不能只画没有实现的空块。模板中的程序名可能被原生保存映射到实际名称，提交后重新读取实际源码身份再编辑，不能继续假定模板名就是保存后的名称。

ST 正文、接口、FBD 调用者和声明有联动时，优先使用 `edit_gxw_project` 同一离线事务提交；固定明确的 `version_id` 和源码身份。它不接受 `generation_context_id`。声明字段省略通常保留原表，提交列表通常替换整张表；按操作合同保留未改成员。软元件注释同样遵守当前替换/保留合同，不把缺省当删除。

## 外部文件与只读分析

外部 GXW 先 `inspect_gxw_project`；需要保存成 Agent 版本时再 `import_gxw_project`。已打开工程先发现窗口，再读取绑定快照。CSV 用 CSV 检查工具。`source_ref` 可传给接受此参数的分析工具，不把它当版本 ID。

外部 .gx3 先 `inspect_gx3_project(path=...)`。若为 `protected`，依照 `evidence_boundary` 报告哪些证据无法读取。若为 `inspected`，用返回的 `gx3_ref` 和 `sources[].source_id` 读特定来源，也可直接传 `path`。列表用 `next_offset` 续读，ST 的 offset 以文本片段计。单个 LD 梯级或 FBD 工作表出现 `next_detail_offset` 时，用该条目的 `item_offset` 作为 `offset`，用 `next_detail_offset` 作为 `detail_offset`。按需要回溯设备或检查项目。结合 `analysis_state` 报告缺口。FBD 可见连线仅限局部拓扑，编译和 PLC 运行均无离线验证。

### GX Works3 编写与交付

1. 用 `validate_gx3_st(plc_model, st_text)` 做静态预检。迁移时传 `source_plc_model`，改造已有工程可传 `gx3_ref` 或 `path` 绑定标签和设备上下文。按 `diagnostics` 的行列、规则和建议修正。
2. 在 local 模式中，新建用 `create_gx3_project` 同时提交 `initial_st_text` 和 `device_comments`。改造用 `edit_gx3_project` 回写到新文件，并以 `device_comments` 补齐所用软元件的中文短注释。ST 源和块都唯一时，`st_edits` 每项只填 `st_text`。有多个候选时使用返回的来源和块 ID。软元件注释的 `null` 表示删除。
3. 用新的 `gx3_ref` 调用 `lint_gx3_project`，逐条处理或说明联锁、复位、状态推进、写入与扫描顺序方面的安全告警。调用 `compile_gx3_project` 时默认开启 `check_program=true`。要交付文件时填新的 `save_output_path`。结合 `compile.errors`、`compile.warnings`、`compile.check_warnings` 和 `static_diagnostics` 查看诊断，再核对 `cold_reopen.status`。`cold_reopen.comment_visibility` 报告最多 16 个设备注释的原生抽查结果。随后按 `next_actions` 盘点并回读源码。

iQ-F/iQ-R 梯形图先按 CPU 调用 `validate_gx3_ladder(plc_model, rungs)`。iQ-F 的 X/Y 用八进制，iQ-R 的 X/Y 用十六进制，B/W 在两系列中均用十六进制。每条梯级例如
`{"conditions":{"kind":"no","device":"X0"},"outputs":[{"op":"OUT","device":"Y0"}]}`。
`conditions` 可使用 `series` 或 `parallel` 的递归 `items`，多个 `outputs` 自动并联。省略条件或传 `[]` 时自动用 `SM400` 实现无条件执行。梯级 `comment` 显示在预检摘要中。
检查 `write_path`。`supported_ops` 列出离线 LDDB 网格能力，`body_mld_capabilities` 列出扩展能力。扩展应用指令按 `{"op":"SFTL","args":["M10","M100",8,1]}` 提交，整数操作数转为 `K` 常量。积算定时器可写 `{"op":"OUT_ST","device":"ST0","preset":10}`。变址和已声明的标签使用原操作数拼写。无条件的 `FOR`、`NEXT`、`FEND`、`P0`、`SRET` 各独占一条梯级并省略 `conditions`。`CALL` 使用 `args:["P0"]`。新 Inline ST 写 `{"op":"INLINE_ST","st_text":"D0 := 1;"}`。iQ-F 与 iQ-R 都可用 `FF` 反转位软元件。`ALT` 仅用于 iQ-F。
新建用 `create_gx3_project(language="ladder", initial_rungs=..., device_comments=...)`。
改造用 `edit_gx3_project(ld_rungs={"mode":"replace","rungs":[...]}, device_comments=...)`。
追加用 `append`。多个 LD 来源时用 `ld_rungs.source` 指定成员或 POU。填写各梯级的 `comment`，每条最多 1024 个 UTF-16 码元，换行占两个。`rung_comment_count` 统计本次新增并落盘的行声明，`device_comment_count` 统计结果文件已有及新写入的原生软元件注释。若出现 `comment_warnings`，可用 `device_comments` 补齐软元件注释。冷重开后用 `read_gx3_source` 读取紧邻梯级之前的 `kind="statement"` 条目，用 `trace_gx3_device` 核对条件和软元件注释。
当 `write_path="bodyMLD"` 时，GX Works3 1.128.0.1 原生导入、编译并冷重开。追加合并现有指令流、行声明和 Inline ST 正文。导入失败看 `compile.xml_import`，编译后核对 `compile.cold_reopen` 和 `compile.xml_export`。基础离线整段替换仍要求来源没有旧布局的 Inline ST 或控制元数据引用。

比较触点用 `data_type` 选择 `int16`、`int32`、`float` 或 `string`。旧的 `width=16/32` 仍可用，省略时为 16 位。FX5U、R04CPU 的实数比较和 `EMOV` 等指令的实数源操作数接受设备、REAL 标签、JSON 数值或 `E` 常量。JSON `60` 和 `75.5` 分别生成 `E60`、`E75.5`。GX Works3 1.128.0.1 接受 `E60.0`，并导出为 `E60`。实数位置填 `"K60"` 会在预检提示改为 `60` 或 `"E60"`。`EBIN` 的源是十进制科学计数表示的字数据，使用存有该表示的设备。字符串常量保留三菱双引号。梯级用 `branches=[{conditions,outputs}, ...]` 时，每个分支继承顶层 `conditions` 并串接自己的触点。`P0`、`I0`、`I50`、`FEND`、`SRET`、`IRET` 独占梯级。`EI`、`DI` 使用普通条件输出写法。

GX Works3 1.128.0.1 的默认 FX5U 工程通过 `OUT ST0 K10`，默认 R04CPU 工程通过普通长定时器 `OUT LT0 K10`。互换这两个定时器写法时，原生导入返回 `0x1903`。R04CPU 的 `LST0` 定时器样例和 `CALL P0 / FEND / P0 / SRET` 组合也被拒绝。后者在 FX5U 通过，`LZ0` 变址样例则在 R04CPU 通过、在 FX5U 被拒绝。脉冲、定位和模块指令按 CPU、参数与硬件条件编译。Simulator3 点位采样不能验证脉冲波形。对变址目标、移位范围和控制流，静态读取的 `evidence_boundary` 给出可确认的范围。

R04CPU 默认的 `ST` 与文件寄存器 `R` 分配为零。默认工程上的 `MOV K123 R0` 可以编译，Simulator3 的 `DeviceWriteRun` 仍拒绝写 `R0`（HRESULT `1`，原生码 `0x010A4031`）。标准 PLCopen 项目导入没有 CPU 内存分配设置。需在 GX Works3 的 CPU 参数中配置点数和文件寄存器，并针对该工程独立验证。

三个文件产出工具都要求新的 `.gx3` 绝对路径。

支持声明导入的 CPU 可用 `edit_gx3_project` 同时提交 `structs`、`global_labels`、`local_labels`、`new_pous`、ST/LD 编辑和设备注释。声明由 GX Works3 1.128.0.1 原生导入。全局标签更新合并现有 `Global` 表。现有 ST 或 LD Program 的局部 `VAR` 可单独用 `local_labels=[{pou, declarations}]` 写入，原程序主体保留。新增 ST Function 需要 `return_type` 和至少一个 `VAR_INPUT`。R04CPU 工程中，零输入且关闭 EN/ENO 的 Function 可以导入。ST 以 `F()` 调用时原生编译报错。新增 ST Program 追加到 `MAIN` 扫描资源。用 `cold_reopen.pous` 核对原生 POU 名称，再用 `inspect_gx3_project(include_declarations=true)` 和 `next_offset` 回读声明。`new_pous` 接受 ST POU。Program 的 `VAR_INPUT`／`VAR_OUTPUT` 和无头 SFC 暂不支持。已存在的 Inline ST 正文可通过 `inline_st_edits` 修改。

SFCPU 和 PSFCPU 无头新建返回受保护空工程的 `output_path`，`gx3_ref` 为 `null`。编辑、编译和 Simulator3 采样返回 `GX3_PROTECTED`。在 GX Works3 中打开后继续操作。`RJ72GF15-T2`、`RJ72GF15-T2(SR)` 和 `RJ72GF15-T2(LR)` 的程序新建返回 `parameter_only_target`。

可先用 `new_pous` 保存 FB/FUN，再对新 `gx3_ref` 用 `st_edits` 补齐扫描程序里的调用。新增 FB/FUN 必须在编译前被扫描程序调用。缺失或 0 字节的必需下载文件会让 `compile_gx3_project` 返回 `incomplete_pou_download` 并拒绝发布。

LD 调用 FB 时，在局部或全局标签中声明实例，使用独占梯级 `{conditions, fb_call:{instance, inputs, outputs, eno}}`。`inputs` 和 `outputs` 以引脚名为键、设备或标签为值。`new_pous` 创建的 FB 默认启用 EN/ENO。LD 用 `conditions` 接 EN、`eno` 接 ENO，省略 `conditions` 或传 `[]` 时用 `SM400` 接 EN。ST / Inline ST 无条件调用此类 FB 时显式传 `EN := TRUE`，有条件调用时传入相应 BOOL。调用无 EN/ENO 的自定义 FUN 使用 `{fun_call:{function, inputs, result}}`，绑定全部输入及一个返回值。编译回执可核对同会话的 `warm_pou_download` 与冷重开的 `pou_download`。

对支持 Simulator3 的 CPU 可用 `read_gx3_simulator_devices(gx3_ref=..., devices=["D20","M10","Y0","SM400"])` 观察编译成品。也可用 `path`，每次接收 1–64 个不同地址，默认超时 90 秒。D 值为无符号 16 位字。M/Y/SM 每个地址返回 0 或 1。采样来自隔离的 Simulator3 副本，结束后检查 `simulation.stopped`。若工具要求先编译，按 `next_actions` 使用可读工程副本。若返回 `simulator_cpu_error` 或 `simulator_plc_stopped`，读数为空，检查 `simulation.run_status`、`simulation.error_code`、`simulation.diagnostics` 和 `native_diagnostic`。

需要验证带输入激励的行为时，在 local 模式对已编译的可编程非安全 iQ-F/iQ-R 工程调用 `run_gx3_simulator_scenario`。每步先写入，再等待扫描，然后读取并比对 `expect`。例如用两步分别写 `X2=1` 和 `X2=0`，在释放后的步骤读取工步和输出。期望项都要在本步 `reads` 中。位值使用 0、1 或布尔值，字值输入范围为 −32768 到 65535，返回和比较时按无符号 16 位字解释。iQ-F 的 X/Y 使用八进制，iQ-R 的 X/Y 使用十六进制。等待默认 150 ms，单步最多 15000 ms，累计最多 45000 ms。`timeout` 默认 180 秒，可设 15–300 秒。

支持 21 款 CPU。iQ-F 为 FX5S、FX5U、FX5UC、FX5UJ。iQ-R 为 R00/R01/R02/R04/R08/R16/R32/R120 CPU，R04/R08/R16/R32/R120 ENCPU，以及 R08/R16/R32/R120 PCPU。FX5UC 的保存和在线身份均为 FX5U。可在 `reads` 和 `expect` 中核对 `SD0=0`、`SD203=0`、`SM403=1`。

多程序文件用读取结果选程序；用户已经给了明确程序时不再提问。仅在真实歧义会改变修改对象时确认。失败或身份未知时保留原文件，不创建另一个同名工程来假装接管成功。

## GXW 后台编译与持续可见编辑

普通交付优先复用共享保存后的 GXW 和已有结果。仅需检查保存版本时使用 `validate_project(native=true)`；需要显式原生步骤时按 `execute_native_engineering` schema 构建后台计划，绑定真实版本。编译、保存、重开分别看执行回执。`compile_project` 只构建 Core 产物。

用户要求持续可见编辑时才启动 live：首次保存返回的 `session_id`，后续读取 `get_native_engineering_session`，按当前 revision 使用 continue。重复 start 会返回已有会话，不代表执行了新 commands。暂停用 `pause_native_engineering_session`；续做未完成步骤用合同指定的 resume_pending，不能重放已经执行的修改。

会话恢复要验证原工作路径和窗口身份；MCP 重启不应创建第二份工作副本。保存是明确阶段，产生新版本以实际回执为准。原生编译后的地址可用 `read_native_device_assignments` 读取；任何源码编辑都会使旧编译与地址失效。声明的地址与编译器分配结果分别描述。

## Simulator2 观察

发现目标后查看状态、读取设备或 trace。`connect_simulator` 连接观察通道；`prepare_simulator_scenario` 准备场景计划，不是已执行测试。读取 `get_simulator_trace` 后结束自己的采样。除非返回证实程序身份匹配，不能把观测结果归因于本次生成程序。下载、RUN、写入/强制设备需要相应工具及明确授权，不能从生成或观察请求推导。

## 指定本地模型与 token 统计

先确认用户指定的代码目录和已保存配置；仅查看脱敏后的配置标识、模型名、接口地址和参数，不输出密钥。内置 Workbench/模型运行时才使用保存的 provider 配置，独立 MCP 通常由宿主模型消费上下文。

复用现有运行入口和配置，不为测试更改全局活动模型或模型调优参数。用户要求多轮独立测试时，每轮使用同一完整输入与新工程/会话；保留实际生成结果与所有请求，包括运行流程自己的修复或重试，并分别汇总轮次和请求数量。

统计流式用量前，确认当前 provider 合同支持并启用了 usage 返回；只调整本次观测选项，不改全局配置或采样参数。输入和输出 token 优先用 provider 的实际 usage，并说明是否包含推理 token。上下文资料 token 以实际送入模型的资料文本或对象单独计数，注明 tokenizer 或估算方法。MCP 分页预算、字符数和整段 system prompt 长度不能用作精确的资料 token 数。服务未返回 usage 或模型 tokenizer 不可用时，标明缺失或估算。
