# MCP 工具发现与客户端选择

默认使用 `--tool-mode direct`。客户端可以直接调用原来的工具名。启动说明保留工程选择、权限和结果判读，具体参数和操作流程随单项工具说明、生成上下文与 `next_actions` 提供。

| 客户端如何加载工具 | 建议设置 | 原因 |
| --- | --- | --- |
| 已按需加载工具，或需要逐项展示操作权限 | `direct` | 保留各项工具的输入约束和原始操作提示，减少发现往返 |
| 每轮都把完整工具列表发给模型，或工具数量有上限 | `compact` | 初始列表固定为三项，按需获取工程操作的说明和参数 |
| 固定脚本按名称调用 | `direct` | 无需修改调用参数 |

`--mode` 决定使用哪个工程运行环境。`--tool-mode` 决定客户端看到什么工具。两者可以组合使用。`local`、`service` 和 `standalone` 沿用各自的工程范围、审批策略和能力。不同客户端可以在自己的启动配置里分别选择。切换参数后重新连接该客户端。

本地源码开发可加 [`--dev`](mcp-development.md)。精简模式重载后仍显示三项工具，用 `gxworks_discover` 重新查询修改过的操作、搜索词和参数。

```powershell
.\gxworks-agent-mcp.exe --mode local --tool-mode compact --check
.\gxworks-agent-mcp.exe --mode local --tool-mode compact
.\gxworks-agent-mcp.exe --mode service --tool-mode compact
```

## 工作区与版本选择

`--local --check` 不会为诊断创建工程或状态文件。`workspace_exists` 表示工作区是否已经存在，`workspace_writable` 和 `state_writable` 检查现有目录或最近一级已存在的父目录。`--local --check` 和 `--local --install-codex` 输出 JSON 时，`ok=true` 返回退出码 0，`ok=false` 返回 1。若写锁繁忙或目录不可写，查看 `writer_lock_status`、`ready_for_writes` 和 `warnings`。安装命令的 `codex_configured=true` 表示已写入配置，工作区暂不可写时仍会返回 `ok=false`。

多个本地客户端可以同时列出工程、选择版本、查看已保存源码和产物，以及向工作区外导出审阅文件。普通 `get_generation_context` 读取不占用工程写锁，分页读取仍可记录交付进度。切换未确认的设计流程会修改设计状态。首次写入后，该会话持有写锁直到关闭。遇到 `busy` 可以继续查看工程，写入请关闭持锁会话或指定独立的 `--workspace`。

`import_gxw_project` 返回本次导入的 `version_id`。默认 `pinned_version_id` 为空，后续读取和修改跟随活动版本。使用 `--version` 或 `select_project(project_id, version_id)` 显式固定版本后，保存新版本不会改变固定选择。按 `continuation` 选择新版本，或只传 `project_id` 恢复跟随。若 `activation_blocked` 为真，先用返回的 `version_id` 查诊断产物。

## Codex 超时与断线处理

CLI 的 `--install-codex` 和工作台的连接操作会更新 `config.toml` 中的 `mcp_servers.gxworks`，默认写入 [`tool_timeout_sec`](https://learn.chatgpt.com/docs/config-file/config-reference) 为 3600 秒。要调整，在运行安装命令或启动 Web 工作台前设置 `GXWORKS_MCP_TOOL_TIMEOUT_SEC` 为正整数秒，再执行连接并重新加载客户端。其他 MCP 服务、技能数组和工程配置保持不变。原配置有语法错误或无法单独替换目标表时会停止写入。

Windows 配置还会通过 `env_vars` 传递 `CommonProgramFiles(x86)`。在 GX Works3 1.130.0.1 上，缺少该变量时原生 `OpenProject` 可返回 4608。手动维护 Codex 配置时，将这个变量名加入 `mcp_servers.gxworks` 的 `env_vars` 列表即可。

| 调用 | 时间预算与恢复方式 |
| --- | --- |
| `compile_gx3_project` | 每个原生阶段默认 90 秒，上限 180 秒。建议长任务同时给出新 `save_output_path` 和 `request_key`。`scenarios` 或 `recheck_of` 必须提供这两项。按编译、导出、冷重开和各组仿真的总耗时留出余量，必要时减少单次场景数。断线先用 `get_gx3_compile_status` 查询原请求 |
| `run_gx3_simulator_scenario` | 独立场景默认 180 秒，上限 300 秒。编译后附带的 1–8 组场景也各自计时 |
| `run_simulator_scenario` | DSL 的每个用例最长 300 秒，最多 200 个用例，整组调用可能超过一小时。按耗时分组，另计准备和通信时间 |

两个独立仿真入口都没有按 `request_key` 恢复的接口。快速 `steps` 最多 32 步，每步最多等待 15 秒，累计最多等待 45 秒。客户端预算还要计入启动、写入、读取及收尾。超时后先核对仿真状态和已产生的记录，避免重复写入。

## 仿真结果与时序

GX2 和 GX3 返回 `verified` 与 `verification_status`。没有执行断言或不变量检查时，`status=executed`、`passed=false`、`code=no_behavioral_assertions`。全部比较命中但只检查了场景自身写入的地址时，`verification_status=self_written_only`、`verified=false`。通过 `coverage.self_written_assertions`、`independent_assertions`、`written_outputs` 和 `coverage_warnings` 核对覆盖范围。GX3 编译附带的每组场景都需要 `expect`，自写自读无法独立满足交付目标。

Simulator2 的 `coverage.invariant_checks` 列出每条不变量观察的地址、其中由场景写入的地址和 `self_written`。检查的所有地址均由场景写入时，这条不变量不能单独证明程序响应。

Simulator2 套件需要每个用例都有独立的行为证据。若某个用例没有执行行为检查，或仅核对自己的写入，其他用例独立验证通过后，整套仍返回 `status=executed`、`verification_status=unverified`、`verified=false`，对应的 `code` 分别为 `no_behavioral_assertions` 和 `self_written_only`。环境不可用、执行出错和检查失败优先于 `executed`。可从 `results` 查看各用例的验证结果。

Simulator2 的 `suite` 中，`at_ms` 从用例准备完成时起算，`after_ms` 从上一步完成时起算，单步两者互斥。等待完成后再发 100 毫秒脉冲可以这样写。

```json
{"tests":[{"name":"pulse","initial":{"X0":0},"steps":[
  {"at_ms":0,"wait_for":{"Y0":1},"timeout_ms":1000},
  {"after_ms":0,"set":{"X0":1}},
  {"after_ms":100,"set":{"X0":0}}
]}]}
```

`wait_for` 的最后一次读取完成时若已越过后续步骤的 `at_ms`，执行器在该步骤以 `timing_overrun` 终止，不补发过期写入。普通读写耗时和调度抖动造成的迟到会记入 `timing_overrun_ms`，步骤仍按顺序执行。超过用例的 `timeout_ms` 后不再发起新的激励写入。需要保证两步之间的最短等待时间时，请使用 `after_ms`。

`planned_at_ms` 记录计划时刻，`started_at_ms`、`completed_at_ms` 记录实际执行时刻。壁钟模式下，`elapsed_ms` 用单调时钟计入准备与通信。用例就绪后，`timing_drift_ms = elapsed_ms - setup_elapsed_ms - planned_at_ms`，连接、复位和初始化不计入漂移。内存后端用逻辑时刻减去计划时刻。快速步骤同时提供 `requested_wait_ms` 和 `actual_elapsed_ms`，GX2 另列 `write_ms` 和 `read_ms`，GX3 的 `milliseconds` 来自原生步骤记录。

Simulator2 按顺序逐点调用 `SetDevice`，多个地址可能跨扫描生效。网关接受请求后，即使客户端断开，也会继续按顺序执行到完成或遇到错误。它不会自动重发写入。请根据收到的回执处理。

- MX 明确报错时，`completed_count`、`written_devices` 和 `writes` 列出已确认的前缀，`failed_device` 记录失败位置，`remaining_devices` 列出尚未执行的地址。
- 写入超时、连接中断或回执无效时，`write_simulator_devices` 在 `error` 中返回 `SIMULATOR_WRITE_OUTCOME_UNKNOWN`。`run_simulator_scenario` 停止后续步骤并在 `data.code` 中给出相同代码。两者均带 `write_outcome="unknown"`、`outcome_unknown=true`、`retry_safe=false` 和本批 `requested_devices`。`coverage.written` 只包含已确认的地址，空数组也可能对应全部生效。
- **禁止直接重放写入、步骤或套件。** 等待网关处理完当前请求，用 `list_simulator_targets` 核对原仿真 CPU，再用 `read_simulator_devices` 按每组最多 64 点读回 `requested_devices`。原引用失效时，核实新引用指向同一仿真实例后再读。读回反映当前值，不能排除已经发生的脉冲或程序覆盖。若写入已确认而随后读回失败，`SIMULATOR_READBACK_FAILED` 保留确认过的地址。

网关客户端按每次实际请求的点数设置 HTTP 等待时间，普通读写至少为 `5 + 0.25 × 点数` 秒，64 点为 21 秒，256 点为 69 秒。绑定目标的观察请求每组最多 64 点。CPU 复位至少为 `15 + 0.25 × (清零点数 + 初始化点数)` 秒，包含恢复 RUN 的轮询。调用方设置的更长超时仍生效。客户端的整次工具超时还需要覆盖各批读写和步骤等待。

## 精简模式的三项工具

需要将 GX2 或 GX3 工程导出为可比较的文本时，搜索 `Git 审阅目录`，通过 `gxworks_apply` 调用 [export_project_review](project-review.md)。

| 工具 | 用途 |
| --- | --- |
| `gxworks_discover` | 用 `query` 搜索，用 `category` 浏览，或用 `name` 读取某一操作完整定义。搜索不会改变 `tools/list` |
| `gxworks_read` | 调用标记为该入口的读取、静态分析和状态查询操作 |
| `gxworks_apply` | 调用标记为该入口的其他操作，包括选择工程、保存、编译、编辑和执行场景 |

先看 `via`、`effect`、`requires` 和 `next_tools`。结果附有 `inputSchema` 时直接复用。缺少参数定义时，单独传 `name` 即可获取原工具的参数约束、影响提示和已有的输出约束。对于 `oneOf` 等条件参数以完整定义为准。按 `via` 传入 `name` 和原始 `arguments`。后续动作或续页指向的操作也遵循这一规则。

搜索支持中文、日本語和 English。可在 `query` 中包含文件扩展名、CPU 型号或原工具名。已明确工程类型时可传 `platform` 为 `gx2` 或 `gx3`，共享工具的后续建议会按平台筛选。关键词搜索默认每页 2 项，仅按分类浏览时默认每页 5 项。`limit` 可设为 1–12。翻页时沿用原条件并将 `next_offset` 传给 `offset`。PLC 指令和手册内容仍用 `search_plc_manual` 与 `read_official_manual_pages` 获取。

### 续读指令的适用条件

`search_plc_manual`、`get_generation_context` 和 `get_design_context` 默认直接返回 `data.document`。在完整事实模式下，单条指令超过单页预算时，版本 4 可按 `additional_knowledge` 的完整条件组续读。首段包含指令形式、参数表和能放下的条件组。续段保留指令标识、适用范围和相同的 `citation_id`。`additional_knowledge_page.total` 是该单元的条件组总数，续段的 `offset` 是从 0 开始的组位置，`unit` 是原结果内的知识单元序号。

按 `data.delivery.next` 顺序读取，直至 `complete=true`。精简模式沿用该操作的 `via`，例如查手册走 `gxworks_read`，本地 `get_design_context` 走 `gxworks_apply`。Python 调用方可用 `assemble_read_pages` 还原文档。若指令头或单个条件组仍放不下，按 `READ_BUDGET_TOO_SMALL` 中的 `host_output_tokens` 调整宿主容量，再使用 `next_actions` 给出的原查询和新预算从头读取。

`search_plc_manual` 的 `aspects` 使用互不重复的枚举值。续页保持原工程、CPU 和查询参数，跳页会返回 `READ_PAGE_SKIPPED`。收到 `STALE_READ_CURSOR` 时按原查询重新读取。MCP 在末页或宿主组装的完整响应通过最终封装检查后登记审阅。部分读取和封装失败的读取不提供已审阅的引用。

### 一次查找连续的读取操作

将两步按顺序写在同一个 `query` 中，例如下列请求。

```json
{"query":"先盘点 Mixer.gx3 的 CPU，再追踪 Y3 的写入位置"}
```

两步都命中当前目录中有先后关系的读取操作，且参数定义合计不超过 3,200 字节时，第一页可同时返回两份 `inputSchema`。先调用 `inspect_gx3_project`，再把实际返回的 `gx3_ref` 传给 `trace_gx3_device`。GX2 离线诊断同样先盘点 GXW，再按返回的 `source_ref` 读取诊断。遇到前一步失败或缺少引用时，先处理该结果。

发现请求只查询目录。每个工程操作仍需单独调用，后续写操作不会随读取自动执行。对 PCW 和 GX3 运动工程，可用“先读取凸轮清单，再诊断第 3 号凸轮”查找两项只读操作。修改轴参数或新建凸轮需另选对应平台的写入工具。

### GX Works2

例如先在 `gxworks_discover` 搜索离线读取 GXW 的操作。

```json
{"query":"离线读取 Motor.gxw 的程序和声明","platform":"gx2"}
```

按返回的 `via` 调用 `gxworks_read`。

```json
{"name":"inspect_gxw_project","arguments":{"path":"D:\\demo\\Motor.gxw"}}
```

检查可分析的程序时，用实际返回的 `source_ref` 读取诊断。快照用于分析。若要查保存版本的 Simulator2 测试，在原工程按 `version_id` 调用 `get_operation_status`，指定 `required_checks` 和 `run_ids`。详见[交付判定](engineering-delivery.md#gx-works2)。

### 中文工艺候选与方案比较

在 `full_facts` 下，梯形图需求可以直接描述操作，例如“把相同数值填满连续区域”或“按字把历史记录右移并补入新值”。补充位宽、执行方式和目标软元件有助于缩小选择范围。“累计值”会优先考虑双字，明确的 16 位要求优先。“每个扫描”和“上升沿”会选择不同的执行形式。

`get_generation_context` 的 `document.generation_input.knowledge` 优先放点名指令和各操作的首选。`get_design_context` 的 `document.knowledge` 以及明确要求对比选型的生成请求还会保留同功能备选。禁止使用的指令从候选中排除。`instruction_capability` 是候选卡，`instruction` 给出已交付的事实。需要采用备选时，按当前 CPU 和形式用 `search_plc_manual` 补查调用条件。两种 MCP 路由共用该逻辑。

若 `ladder_instruction_form.applicability` 带有 `cpu_serial_check_required`，应核对目标 CPU 序列号前五位是否达到 `cpu_serial_first_five_minimum`。列出调用形式只说明参数可绑定。

Python 可调用 `knowledge.retriever.discover_capabilities` 查看功能和备选。`recall_lanes` 标识选定属主、效果索引或词法检索的来源，`gaps` 保留未匹配或点名形式冲突。可选侧表的使用方法见[工艺召回](fact-task-projection.md#native-ladder-process-recall)。

### 从运动工艺查找资料

例如查询“双轴相对定位，X0 控制 Y0、Y4，X1 控制 Y1、Y5，两轴都到位后继续”。`search_plc_manual` 和 `get_design_context` 在 `document.motion_retrieval` 返回查询结果，直接生成可查看 `document.generation_input.knowledge_coverage.motion_retrieval`。两种知识模式共用 `intent` 和 `targets`。独立点位、共同启动、等待全部完成、轨迹插补和主从同步可以组合。单写“同步”时保留歧义，影响方案选择时再澄清。

`manual_locations` 列出目标型号和语言对应的章节。按 `manual_workflow.page_requests` 调用 `read_official_manual_pages`，该次响应的 `data.read_pages` 记录交付了正文或图像的页码。搜索本身的 `read_pages` 为空。`verified_rules` 列出本次交付的、有来源且符合适用条件的操作规则。单轴动作的规则不能证明多轴协同、接线或硬件适用性。`unresolved` 区分尚未读页、未找到章节、名额不足及需要澄清的协同要求。检索候选保持 `candidate`，已选方案中的调用保留 `selected`，用户点名的调用才标记为 `explicit`。

### 梯形图的单扫描诊断

当前程序的 `get_diagnostics`、`validate_project` 和 `validate_current_program` 可返回下列警告。精简模式按发现结果的 `via` 调用。对 GX3，`validate_gx3_ladder` 在网格或 bodyMLD 预检通过后检查可还原为有序指令的梯级，`lint_gx3_project` 检查执行顺序明确、可解析为同一序列的单程序 LD 网格。预检用 `warning_count` 与 `truncated` 标出摘要，工程检查可按 `next_offset` 翻页。

| 规则 | 核对内容 |
|---|---|
| `STATE_SNAPSHOT_DISCONNECTED` | 比较所读的状态字和转移所写的字不同。检查循环取样是否早于读操作，首扫初值能否覆盖后续扫描。 |
| `PERSISTENT_STORAGE_OVERLAP` | 运算结果的完整字区与记录区相交。核对索引范围、步长及记录存活期。索引未知时不推定交集字数。 |
| `REPEATED_EVENT_ACCOUNTING` | 记录步保持时，计数、指针或槽写入可能重复。检查各副作用读到的许可和完成位。 |
| `SINGLE_STEP_PERMIT_BYPASS` | 已识别单步意图，后续转移可能在同扫复用按键沿或跨扫自行推进。 |

查看 `evidence` 中的触发条件、采样位置和未知前提，结合 `network_refs`、`addresses` 和 `json_paths` 定位。GX3 工程检查用 `note` 和 `rungs` 关联原位置。警告保留现有校验结论。离线未发现问题也需要独立验证运行行为。

Python 用 `plc.ir.build_scan_view(program)` 查看详细顺序和读写区。可将已知约束作为 `build_plc_ir` 的 `analysis_config.scan` 或已确认规格的 `logic_contracts.scan` 提供，下面的设备和范围均为示例。

```json
{
  "scan": {
    "ranges": {"D12": [0, 7]},
    "persistent_ranges": [["D100", "D131"]],
    "external_writes": ["D60"],
    "step_mode": "single_step",
    "step_buttons": ["X6"]
  }
}
```

范围包含两端。已知自动运行可指定 `step_mode` 为 `automatic`。外部更新不假定写入先后。中断、跨任务、未确定次序的网络（`unordered_networks`）或无法展开的控制流会在 `scan_order_unknown` 中说明。已辨明的互斥临时区和允许的块内搬移重叠列在 `storage_reuse`。ST 和 FBD 继续由各自的语义分析器处理。

### GX Works3

例如用 `gxworks_discover` 精确读取编译操作的输入定义。

```json
{"name":"compile_gx3_project"}
```

用户要求编译并发布时，按 `via` 调用 `gxworks_apply`，使用新的输出路径。

```json
{"name":"compile_gx3_project","arguments":{"path":"D:\\demo\\Mixer.gx3","save_output_path":"D:\\demo\\Mixer.v2.gx3","request_key":"mixer-v2"}}
```

断线后用 `gxworks_read` 查询原请求。只有明确传入场景时才会执行行为验证，检查 `engineering_delivery.goal_status` 判读交付结果。

```json
{"name":"get_gx3_compile_status","arguments":{"request_key":"mixer-v2"}}
```

## 权限与执行

- 目录由当前会话实际提供的工具生成。精简模式拒绝直接调用底层工具名，隐藏的操作也无法通过包装调用。
- 用错入口时返回 `WRONG_TOOL_ROUTE`，不会代替调用者执行变更。调用时复用原工具的参数校验、请求标识、工程上下文、审批与读取预算。服务模式的提案仍由工作台处理。
- `gxworks_apply` 使用覆盖所有变更的风险提示。逐项提示在操作详情的 `annotations` 内。需要按每个工具名称制定客户端审批规则时请选择直接模式。
- 在 local 模式下，Simulator2 的 `write_simulator_devices` 和 `run_simulator_scenario` 通过 `gxworks_apply` 调用。传入 `connect_simulator` 返回的 `target_ref`。只准备计划或采样时使用 `gxworks_read`。查询工具列表不会启动仿真器。

## 对照评测

评测脚本模拟每轮发送完整可见工具目录的客户端。每轮把启动说明、工具名称、说明、输入参数以及本题已有的工具返回传给模型。启动字符数、发送前的 JSON 字节数与模型服务返回的输入 token 分开统计。

### 89 项工程操作的复测

2026 年 12 月 13 日，使用 `cn:deepseek-v4.1-flash` 和本地模式。先在原有的 18 道题上对比改动前后的精简模式，再单列带凸轮任务的结果。两组都使用中文、日文、英文需求，没有向模型发送真实工程。

| 精简模式，原 18 题 | 输入 token | 工具调用 | 首次有效结果平均调用次数 | 无效调用 | 漏步骤 | 耗时中位数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 调整前 | 130,226 | 57 | 2.44 | 1 | 0 | 4.75 秒 |
| 识别连续读取，搜索仍返回 5 项 | 126,744 | 51 | 2.22 | 2 | 0 | 4.92 秒 |
| 搜索默认返回 2 项，补充查询和发布说明 | 108,664 | 48 | 2.06 | 0 | 0 | 3.99 秒 |

三轮均完成 18/18，首次选对工程操作 18/18。最后一轮的输入比调整前少 16.56%。将整道题直接传给目录搜索时，改动前有 5 题把后续操作排在了第一步之前。模型可以修正排序，因此目录首项命中和模型首次选对操作分别统计。

增加 PCW 和 GX3 的凸轮任务后，每组 24 题。直连与精简按题交替执行，模型服务返回的用量如下。

| 每组 24 题 | 直连 | 精简 |
| --- | ---: | ---: |
| 启动说明字符数 | 1,805 | 2,318 |
| 初始工具数 | 89 | 3 |
| 完成 / 首次选对工程操作 | 24 / 24 | 24 / 24 |
| 输入 token | 3,880,020 | 165,557 |
| 缓存命中的输入 token | 3,870,336 | 119,936 |
| 未命中的输入 token | 9,684 | 45,621 |
| 按输入量加权的缓存命中率 | 99.75% | 72.44% |
| 输出 token | 5,925 | 9,852 |
| 工具调用（含发现） | 39 | 72 |
| 无效调用 / 漏步骤 | 0 / 0 | 1 / 0 |
| 耗时中位数 | 3.73 秒 | 4.09 秒 |

精简模式减少了 95.73% 的总输入，但直连在这轮复测中复用了更多缓存，未命中输入和输出都更少。上一轮直连的缓存命中率为 89.54%，未命中输入为 405,756。两次都没有人为控制缓存状态。实际费用取决于客户端的发送方式、缓存状态和各类 token 的价格。默认使用直连，优先在上下文受限或每次都发送大量未缓存定义的客户端使用精简模式。

精简模式的 1 次无效调用发生在中文 GX3 凸轮题。模型在获得有效清单前两次调用 `inspect_motion_project`。补充 `sections=["cams"]` 和 `motion.cams[].cam_number` 的说明后，分别用 PCW 和 GX3 的中、日、英任务复测两轮。两种模式均完成 12/12，未出现无效调用或遗漏步骤。精简模式有一次模型服务暂不可用，重试后完成。复测独立统计，未替换上表结果。

### DSH 桌面版复测

2026 年 12 月 13 日，本机 DeepSeek Harness Desktop 以隔离配置加载源码插件和本地 MCP，使用 `cn:deepseek-v4.1-flash`。先运行直连，再运行精简，每题新建会话。两组使用相同的 18 道中日英合成题，覆盖 GX2 和 GX3。桌面端耗时包含模型给出最终答复，和上面的工具调用耗时分开统计。

| 每组 18 题 | 直连 | 精简 |
| --- | ---: | ---: |
| 客户端收到的工具数 | 89 | 3 |
| 完成 | 18/18 | 18/18 |
| 首次选对工程操作 | 17/18 | 18/18 |
| 漏掉的必要步骤 | 0 | 0 |
| 工具调用 / 工具报错 | 31 / 4 | 53 / 2 |
| 取得用量的模型请求 / 全部请求 | 49 / 50 | 69 / 69 |
| 已计量输入 token | 4,887,154 | 179,008 |
| 缓存命中的输入 token | 4,478,336 | 139,648 |
| 未命中的输入 token | 408,818 | 39,360 |
| 已计量请求的缓存命中率 | 91.63% | 78.01% |
| 已计量输出 token | 9,998 | 15,731 |
| 单题耗时中位数 | 6.64 秒 | 6.92 秒 |

直连在日文 GX2 回执题上先查询了当前工程，随后成功取回结果。精简模式未选错必要的工程操作。工具报错包括任务要求已完成后的多余调用，以及进入工程操作前的失败。直连有一次 HTTP 503，重试后完成。该次没有返回用量，未纳入 token 总和及命中率计算。

按已返回的用量，精简模式总输入少 96.34%，未命中输入少 90.37%。工具调用和输出增加，单题耗时中位数多约 0.29 秒。两种模式的桌面离线测试也分别验证了原始需求传递、设计选择、用户确认、补填参数和回执查询。以上测试使用合成工程响应。

### 早期 84 项工程操作的对照

2026 年 12 月 12 日，使用 `cn:deepseek-v4.1-flash` 串行评测。原版和新版直连按题交替运行。精简模式在补充搜索首项的完整说明和 GX3 发布提示后，单独重跑相同的 18 题。

| 入口 | 启动说明字符数 | 初始工具数 | 累计输入 token | 首次选对操作 | 首次有效结果平均调用次数 | 无效调用次数 | 耗时中位数 | 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 改动前 | 21,628 | 84 | 2,629,488 | 17/18 | 1.17 | 3 | 3.49 秒 | 18/18 |
| 直连 `direct` | 1,769 | 84 | 2,430,125 | 17/18 | 1.06 | 1 | 3.70 秒 | 18/18 |
| 精简 `compact` | 2,244 | 3 | 125,706 | 18/18 | 2.44 | 1 | 4.67 秒 | 18/18 |

三组均未遗漏必需步骤。直连的累计输入量较原版下降 7.58%，精简模式下降 95.22%。精简模式平均需要更多调用才能拿到首个有效结果，耗时中位数比直连多约 0.97 秒。默认保留直连。若客户端每轮发送全部工具定义，且输入量是主要成本，可选精简模式。

无效调用包括选错操作、入口或参数不符合要求。原版在日文 GX2 回执题上多查了三次工程信息，直连在中文 GX3 发布题上先查了一次状态，精简模式在日文 GX2 回执题上有一次调用未进入工程操作。直连有一次模型服务暂不可用，重试后完成。输入量按模型服务返回的用量累计。

同轮评测中的早期精简版本完成 18/18，首次选对 17/18，无效调用 5 次，累计输入 139,677 token。上表列出修改后的复测结果。单个模型和这组小样本无法代表所有客户端的实际时延和准确率。

### 题目与计分

默认包括 6 个任务，每题各有中文、日文、英文版本。可选的两项凸轮任务使用含运动工具的目录。

| 平台 | 任务 | 达到目标所需的操作 |
| --- | --- | --- |
| GX2 | 离线查重复线圈 | 盘点 GXW，再用返回的 `source_ref` 获取诊断 |
| GX2 | 核实两次 Simulator2 运行 | 使用给出的版本、两个运行 ID 与 `simulator2` 检查 |
| GX2 | 读取已打开工程 | 列举窗口，使用返回的会话 ID 读取程序快照 |
| GX3 | 追踪 Y3 | 先盘点 CPU，再用返回的 `gx3_ref` 追踪设备写入 |
| GX3 | 断线后读取指定场景 | 按请求标识和场景 ID 取回观测 |
| GX3 | 编译并另存 | 使用指定的源文件、输出路径和请求标识，不启动仿真 |
| PCW / GX3 | 分别读取凸轮清单并诊断 | 先盘点运动工程，再在同一文件按编号诊断第 3 号凸轮 |

首次命中统计第一个工程操作是否选对，目录查询不计入选错。首次有效结果所需的调用次数从第一次工具调用开始计数，包含搜索、参数查询和无效调用。每个必需步骤都要通过工具参数结构和关键值检查，才算完成。时延从首次模型请求到最后一个必需操作返回为止，包含发现和可能的模型重试。模型服务如报告可重试故障，单次请求最多补试一次。

`discovery_calls` 单列目录查询次数。`route_errors` 按错误码汇总未进入工程操作的失败。`operation_errors` 记录选错操作、参数结构错误、关键参数不符或未请求凸轮清单的次数。两类错误合计为 `wrong_calls`。缓存命中率按各次请求命中的输入 token 之和除以输入 token 总数计算。任一请求缺失缓存计数时，该组的命中量、未命中量和命中率保留为未知。

这项测试衡量模型在合成任务上的工具选择和调用成本。原生编译、仿真、实际工作台等待时间和用户阅读最终答复的时间均未计入。已有延迟加载或本地缓存的客户端需要按自己的发送方式评估。

## 如何复现实测

[评测脚本](../scripts/benchmark_mcp_discovery.py)在临时空工作区读取本地目录。模型只能接触工具定义、合成题和预设的工程响应。脚本校验调用顺序、原工具参数和题目要求的关键字段，不会执行实际的工程动作。输出文件只记录每题指标与操作名，不写入模型对话、工程文件或凭据。

在 PowerShell 中从仓库根目录执行。第一条 Python 命令用于在改动前保存目录，若旧版本缺少脚本，可将当前脚本复制到旧版本的 `scripts` 目录后执行。第二条命令在新版本上读取原目录。省略 `--original` 和 `--mode` 时对比当前的直连和精简模式。默认输出初始目录大小。指定 `--live` 才会调用工作台当前配置的模型并消耗额度。

```powershell
$env:GXW2_KNOWLEDGE_MODE = 'references_only'
$env:PYTHONPATH = 'src;.'
python -m scripts.benchmark_mcp_discovery --mode direct --capture "$env:TEMP\gxworks-before.json"
python -m scripts.benchmark_mcp_discovery --original "$env:TEMP\gxworks-before.json" --mode original direct compact --live --output "$env:TEMP\gxworks-routes.jsonl"
python -m scripts.benchmark_mcp_discovery --mode direct compact --case gx2_diagnostics gx2_receipt gx2_window gx3_trace gx3_receipt gx3_publish gx2_cam gx3_cam --live --output "$env:TEMP\gxworks-motion-routes.jsonl"
```

输出文件应选择尚未占用的路径。在同一个版本连续执行前两条命令时，前两组将使用相同的说明和目录。最后一条命令运行含凸轮的 24 题对照。
