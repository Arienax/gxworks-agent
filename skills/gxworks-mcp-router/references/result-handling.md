# 结果、分页与失败恢复

## 工程保护

先查看工具的 `error.code` 或盘点结果的 `data.code`。`GXW_PROJECT_PROTECTED`、`GX3_PROTECTED`、`GXW_BLOCK_PASSWORD_PROTECTED`、`GX3_BLOCK_PASSWORD_PROTECTED` 都要求停止整份工程的处理。即使部分 POU 没有上锁，也不要切换工具、提取源码或另存副本。请工程所有者通过厂商软件处理授权。

`GXW_PROTECTION_UNKNOWN` 和 `GX3_PROTECTION_UNKNOWN` 表示无法确认保护状态，同样停止。GX3 可核对本机 GX Works3 与协议 2 适配器是否可用。单独的 ST 文本静态检查无需读取工程文件。

## 文档分页

Codex 的 `functions.exec` 读取资料时，每次只输出一页，设置 `max_output_tokens: 16000`，逐个 `text(block.text)` 输出 MCP 的文本内容，不输出整个 MCP 包装对象。检查实际工具输出是否出现 `truncated`：出现时用更大的输出预算重读同一页；不要直接续到下一页，也不要把服务端 `delivery.complete` 当作宿主已完整显示的证明。单页预算不是项目总资料预算。遇到 READ_BUDGET_TOO_SMALL，按返回的 host_output_tokens 提高宿主输出预算，再使用 next_actions 中原查询和 read_budget_tokens 重试；禁止缩减需求、检索范围或自行截取正文。复杂接口与多轴工程也按实际对象体积协商，不按案例或轴数裁减资料。

模板、示例的适用限制只约束该具体构造，不能用于淘汰整个指令族。资料规则与现场是否满足前提分开记录；周期、容量等实现选择不得冒充用户条件。取舍依赖的未确认条件写入 `applicability_conditions` 并保留 conditional，不能借引用一条真实规则升级成 known/excluded。


版本 4 直接读取 `data.document`，交付标识在 `data.delivery`。超限结果仍为版本 4 正文分段，按 `delivery.next` 继续阅读。仅显式 `read_format="paged"` 使用版本 3，须收集所有对象并解析传输引用。会话引用指向已交付的事实，只有无法使用前文时才用 `gxworks_read_context_unit` 的 `ids` 参数批量恢复。

单页上限当前为 6,000 个估算 token、32 KiB UTF-8；这是传输预算，不是模型实际计费。支持 cursor-only 续读的服务仍优先使用 next 给出的参数，避免重新构造查询。游标绑定查询、CPU、工程版本、知识版本和会话。

- `STALE_READ_CURSOR`：上下文已变化，按当前状态去掉旧游标重新读取，不能混拼新旧 objects。
- `READ_OBJECT_TOO_LARGE`：缩小明确允许的读取范围，不能截断完整必需源码或伪造 complete。
- 文档缺失、未读完或 review 过期：按 `next_actions` 重新读取对应文档，再提交当前 review。未引用的其他手册文档没有读完，不等于本次实现引用的文档也不完整。

`implementation_review.context_document` 使用文档 ID，不能填 `generation_context_id`。手册引用必须与实际查询及使用相符；完整交付也不等于手册包含了所有想知道的知识。

## 保存回执中的整理明细

`data.normalization.skipped_summary` 只统计成功保存后收起的结构保留项。`skipped` 中的未决项和 `changes` 仍需逐项查看。待确认、行为草稿、原生诊断、失败及未知状态保留原明细。保存、编译、冷重开和行为结果分别看对应回执。

需要核对原序时，按 `data.next_actions` 中的读取动作取回明细。direct 调 `gxworks_read_context_unit(id=detail_ref)`，compact 已包装成 `gxworks_read`，按给出的 `arguments` 调用即可。每页的 `data.offset` 从零开始，`data.total` 是两组记录的总数。分别按顺序拼接 `data.normalization.skipped` 和 `changes`，用 `data.next_ref` 作为下一页的 `id`。不要把明细混入知识批量读取的 `ids`。

`data.normalization_detail.expires_at` 为 Unix 秒。默认有效期为 24 小时，`lifetime=session` 的引用随 standalone 会话结束失效。使用原调用身份和保存版本，GX3 文件还要匹配输入与输出快照。遇到 `DETAIL_EXPIRED` 或 `DETAIL_UNAVAILABLE` 时核对原回执和工程状态，勿为恢复明细重复写入。

## 判读官方手册定位与生成上下文

`search_plc_manual` 和生成输入中的 `manual_references` 返回待核对的官方手册位置。用 `manual_id` 和 `pdf_pages` 调用 `read_official_manual_pages`，在 `data.pages` 读取 `text`，需要图表时用 `render_images=true` 取得 `image_path`。服务端缓存 PDF，`download_if_missing=false` 可限制为只读缓存。`text_truncated` 表示该页文本达到上限，可用渲染图核对剩余内容。遇到 `legacy_fallback_from` 时，以目标手册确认原生名称和适用条件。[手册流程](../SKILL.md#官方手册定位与生成上下文)

`top_k` 限制返回的定位条数。通过 `aspects` 指定需要核对的执行行为、效果、类型、时序或调用形式，并查看相应的 `check_items`。排查手册匹配时可用 `debug=true` 查看 `match_trace`。

区分以下事实：

| 信息 | 可说明什么 |
| --- | --- |
| 手册定位与官方原文 | 定位结果给出待查位置。核对后的原文说明该手册修订和 CPU 下适用的参数、设备、类型及执行条件。 |
| 生成上下文 | 当前版本或任务的输入、调用要求和候选输出合同。 |
| Core 语义与执行覆盖 | 本地软件是否能执行/验证该行为；未知不等于 PLC 不支持。 |
| native validation | GX Works2 实际编译或检查结果。 |
| Simulator2/PLC 记录 | 在明确目标、输入和条件下实际观测的运行结果。 |

用户显式约束必须保留。可选模型推断、行为或形式验证未知时说明范围，不升级为额外生成硬门槛。发现事实缺项先判断是否影响实现；不要无理由反复查询或改变规格。需要外部手册时遵循用户范围，不能把其它型号的规则补成当前型号的已证实事实。

## 保存、批准与产物

工程和每个 POU（Program / FB / Function）分别保持用户指定语言，包括明确要求的 LD 主程序 + ST FB。梯形图创建遇到声明或 `new_pous` 报错时，先用 `create_gx3_project(language="ladder")` 建空工程，再用 `edit_gx3_project` 提交声明、定义和梯级。若 LD FB 的接口类型或正文受限，报告具体 POU、字段和诊断。未经用户明确确认，不得更换任何语言，也不得把 LD FB 改成 ST FB 继续交付。

对最终保存或编译发布的文件执行 `inspect_gx3_project(path=最终文件)`，以 `next_offset` 续读。按 `sources[].pou` 和 `kind`（`PROGRAM`、`FUNCTION_BLOCK`、`FUNCTION`）逐项核对 `language`（如 `LD`、`ST`）。项目级 `languages` 和编译成功都不能证明每个 POU 的语言正确。名称有歧义时按 `source_id` 调用 `read_gx3_source` 核实。缺项、未知或无法读取时标记未核实，不符时列出要求值和实际值，不能声称交付符合要求。

`confirmation_required` 或 proposal pending 只表示产生待处理动作。MCP 工具调用的宿主批准不自动等于工程提案批准。不得修改工作区记录或绕过操作端接口强行批准。

local 会话按已有授权策略执行共享事务；`version_id` 和保存回执证明版本已保存，`active_version_id` 才说明活动版本。保存的行为草稿可能仍不激活。service 模式 pending 应交给其工作台流程；local 模式 pending 则读取实际 `get_operation_status`，不要虚构必须去 Web 确认。context 模式可能不具备提交能力。

`get_project_artifacts` 返回受管理的实际路径，不是重新导出。只交付实际存在且与当前版本对应的产物。梯形图派生 `st_from_ir` 默认关闭/隐藏；不要根据旧版工具描述假定一定有 ST 产物。

GXW 原生失败可能保留诊断候选并阻止激活。GXW 存在、SVG 可显示、CSV 可导入均不能证明原生编译通过。超时后先查看操作状态和已有部分结果，不盲目重复原生操作。

## 原生身份与验证范围

窗口标题或同名文件不能单独确立工程身份。`PROJECT_PATH_UNKNOWN`、`UNBOUND` 或路径/CPU/窗口身份不匹配时先解决绑定；没有保存版本可检查时，不创建无关版本来满足前置条件。

按实际返回分别报告结构/类型检查、Core 编译、原生 compiler/public check、保存、冷重开和行为测试。warnings 不自动等于编译失败；编译失败也不能被“成功保存文件”覆盖。源码未改或某路径未请求交付时，不能推断共享保存必然重新编译、冷重开。

`edit_gx3_project` 可分步保存新增的 FB/FUN，保存后编译态为 `stale`。完整冷重开导出能确认没有对应实例时，已登记的零字节 FB 文件列入 `pou_download.definition_only`。已声明实例即使未调用，仍要求非零文件。FUN 文件不享受此豁免。读取回执时单独核对 `pou_download`。默认返回的 `unsupported` 表示下载文件未验证。显式开启下载检查后，`incomplete_pou_download` 表示缺失或 0 字节的必需下载文件，工程发布被拒绝。

`read_gx3_simulator_devices` 在模拟 CPU 故障或停机时返回 `simulator_cpu_error` 或 `simulator_plc_stopped`，此时 `values` 为空。查看 `simulation.run_status`、`simulation.error_code`、`simulation.diagnostics` 和 `native_diagnostic` 定位原因。

`run_simulator_scenario` 的步骤从 0 开始。核对 `passed` 和 `code`。直接步骤用 `mismatches` 查看期望与实值，类型化计划看 `results[].assertions`。断言失败后继续后续步骤，连接变化、CPU 停机或网关错误会中止执行。先前已写入的值不会自动回滚。覆盖范围按已写入和已观察的地址统计。旧网关返回 `SIMULATOR_GATEWAY_UPDATE_REQUIRED` 时，重建并重启 Simulator2 网关后重新连接。

`run_gx3_simulator_scenario` 的 `steps[].index` 从 0 开始。断言未命中时返回 `assertion_mismatch`，对应步骤的 `mismatches` 包含期望和实际值，后续步骤仍继续执行。CPU 停机、报错或写入失败时停止场景，检查 `failed_step`、该步诊断的 `sd0` 和 `sd203`，以及 `simulation.stopped`。已在运行的 Simulator3 不接管。R04CPU 默认无文件寄存器的工程可能拒绝写 R，定位时查看 `native_diagnostic` 和工程参数。

`coverage.exercised_inputs` 列出在已完成步骤中写过 0 和 1 的程序输入。`constant_inputs` 列出只写过一个电平的输入，`unexercised_inputs` 列出未写入的程序输入，`unexercised_outputs` 列出未采样的程序输出。统计以可确认读写方向的 X/Y 引用为准，断言失配的已完成步骤仍计入。只写未采样的输出仍在 `unexercised_outputs`，`coverage_warnings` 提示激励缺口和源码读取范围。

Simulator3 场景分两次执行。第一场核对正常顺控、计时、轮换、暂停恢复和指示灯。第二场把覆盖缺口与工程规定的联锁和故障响应逐项对照，验证适用的单一和多重故障、模式切换、报警复位和配方边界。每个用例在隔离仿真中断言预期的安全状态，再核对实际输出采样。

`lint_gx3_project` 报告的是可回溯到源码的静态线索。并联支路编号从 1 开始，`rungs[].rung_pos` 采用 LDDB 的位置值。模式规则依赖设备注释明确标记模式信号，并检查同一 LD POU 内的线圈依赖。`downstream_outputs` 表示已识别的梯形图依赖。运行时的实际输出和时序通过编译后的 Simulator3 场景核对。未解码的连线和不完整的源码会限制静态判断。

扩展梯级通过 `bodyMLD` 导入时，`compile.xml_import` 返回 HRESULT、原生返回码及导入错误值。`ladder_import_failed` 同时返回 `compile.ladder_import_diagnostic`，含指令计数、原生消息和少量带索引的样本。`ladder_readback_mismatch` 的 `compile.readback_diff` 给出从 0 开始的首处差异索引、比较来源、预期和实际文本，以及编译会话与冷重开的回读是否等价。R04CPU 的 `XB` 与 `X0B`、实数 `E60.0` 与 `E60` 按等价处理。离线追踪可保留扩展指令的已识别软元件、固定地址标签及变址寄存器。移位范围、动态目标和控制流的限制见 `evidence_boundary`。

LD 自定义 FB/FUN 的 `warm_pou_download` 来自导入后同会话，`pou_download` 来自冷重开。引脚绑定报错会指出输入或输出方向、问题名称及该方向的声明引脚。离线列表可识别调用块，尚未解码框内引脚连线。`new_pous` 创建的 FB 默认启用 EN/ENO。LD 的 `fb_call` 省略 `conditions` 时自动以 `SM400` 使能，ST / Inline ST 无条件调用时显式传 `EN := TRUE`。用 Simulator3 对 FB 的输出设备写断言，确认块体执行并写回。

可见 GX Works2 编译中断时，重新确认实际窗口、工程绑定和已有编译回执。界面状态不明确时用 `inspect_gxworks2_ui(mode="live")` 查看当前可见状态，确认后再继续。
