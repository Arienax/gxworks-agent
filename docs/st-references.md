# GX2 与 GX3 的 ST 引用和编辑影响

从一次变量读写可以查到两件事。第一件是它绑定到哪条声明，第二件是能否由声明确定软元件。局部变量可以有明确的类型和声明，同时没有已知地址。

| 来源 | 选择方式 | 查询和编辑结果 |
|---|---|---|
| GX2 的 ST Program、FB、FUNCTION | 用 `program` 指定 GXW 中的逻辑来源名 | `read_st_project` 传 `include_references=true`，读取 `references.items`。每页 32 条，用 `reference_offset` 翻页。离线修改见对应的 `source_checks[].reference_impact` |
| GX3 ST 与梯形图中的 Inline ST | 用 `source` 指定 POU、成员或清单中的 `source_id`。Inline ST 选择所属梯形图 | `read_gx3_source` 查看块内引用和静态诊断，`trace_gx3_device` 追踪已确定的地址。修改结果见 `edit_gx3_project` 的 `static_checks[].reference_impact` |

对已有 GX3 工程调用 `validate_gx3_st` 时一并传入 `path` 或 `gx3_ref`。同语言有多个候选时选择 `source`。续读同一段源码的引用时，将 `item_offset` 和 `next_detail_offset` 分别传给 `read_gx3_source` 的 `offset` 和 `detail_offset`。只拿到一段 GX2 源码时，仍可查询源码内声明和直接地址，结果不借用另一个版本的标签。

## 编译与程序检查

GX2 完整 ST 生成会把源码中的 `//` 行注释转换为 ASC 使用的 `(* … *)`，保留字符串和已有块注释。预检会指出把 WORD、DWORD 位串直接用作计数量、CASE 选择量或与同宽有符号整数混合赋值的位置。计数量按范围选择整数类型，关联赋值两端一起核对。

GX2 ASC 的 `validation.native_summary` 和 GX3 编译回执的 `native_summary` 分别列出错误数、编译警告数、程序检查警告数和两类警告合计。查询 GX3 持久回执时读取 `result.native_summary`。未启用程序检查或缺少警告计数时，合计为 `null`。编译通过可以同时有警告。

GX2 的 `native_compile_findings` 保留原生诊断列表行号及警告类别。GX3 原生编译接口返回计数。静态检查的 `bit_write_review` 另列 BOOL 标签、位软元件和数组成员的多处赋值位置。`[*]` 汇总动态下标，需核对是否同一元素。静态提示与原生检查警告分开统计。

新建 GX2 完整 ST 源码时，简单的 D 寄存器与 INT 范围常量比较可在判断前显式读入 INT。互补输出分支可合并，后续无条件覆盖且没有中途读取或别名的常量复位可省去。候选的 `source_corrections` 列出处理结果。

GX3 预检和新建使用相同的正文及标签表。新工程的普通局部 `VAR` 可转入 ProgPou 标签表，单字母 `i`、`k` 连同引用改为不冲突的名称。显式标签、编辑工程和新增 POU 应直接提交合法的 `local_labels` 与可执行正文。不要在正文中再放 `PROGRAM` 外壳或混用两套声明。

新建可导入声明的 GX3 工程时，可用局部 INT 暂存同一扫描中的多次布尔赋值。数组采用已有的两次完整遍历，保留元素间的处理顺序。有提前返回、引用传递或无法确定读写关系时保留原写法。改写后重新检查，目标 CPU 对新增转换的检查不通过时保留原文及多写提示。`source_corrections` 列出变化。静态通过后仍需检查实际编译与程序检查计数。

## 新建 ST 时按需求取例

GX2 新建时，`get_generation_context` 在 `generation_input.st_examples` 中提供与工艺相关的局部范例。Web 生成使用同一套选取规则。GX3 在编写前调用 `get_gx3_st_context(plc_model, requirement)`，把自然语言工艺需求传入 `requirement`。每次最多两例。GX2 无匹配时省略该字段，GX3 无匹配或当前 CPU 没有声明导入接口时返回空列表。直接预检已有代码不依赖取例。

`example_guidance` 说明所选范例如何配合。两例衔接同一流程时，共用的类型、状态表和事件只声明一次，按扫描顺序合并正文。GX2 源码保留一个入口 PROGRAM。GX3 用 `structs` 定义结构体，用 `new_pous` 定义公共 FB，主程序实例和循环下标归入 `local_labels` 的 ProgPou 分组，块内声明直接填入各自的 `new_pous[].local_labels`。

| 需求特征 | 可借鉴的局部写法 |
|---|---|
| 同构通道、连续采样 | 将固定软元件映射到数组，用有界循环统计峰值或更新各通道计数。布尔输入可在边界转为 INT 的 0 或 1 |
| 队列选优、首个空位 | 比较所有合格候选时保留并列规则。只找首个匹配项时可在结构体数组中提前退出 |
| 独立设备、重复换算 | 多个 FB 实例分别保存状态，纯函数按参数返回结果 |
| 同型设备各自锁存和复位 | 同一 FB 类型按设备分别实例化，结构体数组按编号组织测量值、参数和结果，主程序汇总 |
| 多个申请口保持请求、轮流获准 | 每个实例先读取上拍结果，登记或撤销等待。分配阶段统一刷新同一张表，本拍获准后再更新共享资源。共用运行请求的主备设备沿用设备轮换逻辑 |
| 延时确认 | CASE 表示跨扫描状态。GX2 例依赖外部单扫描节拍，GX3 例每扫描调用 TON |
| 行列坐标、历史记录 | 双层循环生成位置表，倒序复制历史数据以免覆盖未读值 |
| 多路报警、设备轮换 | 分别记录本轮首报和当前最小报警号。轮换时保留上次分配号，当前设备故障或出现新请求才重新查找 |
| 先进先出、优先级调度 | 环形队列先出后入，在有效范围内去重。共享工位先处理完成信号，允许抢占时才接受更高优先级 |
| 自动步序、手自动切换 | 进入检测步只发一次启动脉冲，每步单独计时。切换控制来源后等所选请求释放再重新使能 |
| 双向气缸、输送段交接 | 分开处理两个方向的到位超时和反馈冲突。交接中撤销许可时暂停，到料确认后等两端释放 |
| 配方、多段保温曲线 | 空闲时先检查整组参数，再更新生效值。按允许温差累计保持时间，跳过禁用段并处理全部禁用 |
| 分段配方有目标和时长，末段结束 | 将输入映射成按原段号排列的结构体数组，整组有效才更新执行快照。跳段和到时共用后续段查找。明确要求循环时选循环曲线 |
| 模拟量、产量统计 | 换算前限幅，断线时保持原值并标记无效，恢复后重置滤波。完工按上升沿计数，换批和完工同拍时先封存旧批 |
| 报警字、状态字 | 用掩码筛选有效位。写状态字时先清除自己负责的位，再按当前状态组合，保留其他位 |
| 滑动平均、排序与中值 | 环形窗口按实际样本数求均值，先减旧值再加入新值。小窗口在副本上插入排序并取中间项 |
| 二维仓位、编号互换 | 先验证编号或行列，再换算地址和读写二维数组。存取冲突、重复入库和空取分别处理 |
| 嵌套结构体、设备参数 | GX2 把上下限和编号放在同一层，GX3 按依赖顺序声明内外层类型。整组校验后同类型整体赋值，以输入参数将生效值传给 FB |
| 公共功能块、多层调用 | 工位 FB 各自保存上次请求，调用公共扣减块。用 `VAR_IN_OUT` 逐层传递可写变量，明确同拍分配顺序 |
| 通信握手、数据打包 | 超时重发保留原序号，匹配应答优先。按字节范围检查后移位组合，解包时先提取八位再转换 |
| 浮点与整数转换 | 先扩宽操作数再求差，验证除数、显示精度和目标范围。FX1N、FX1NC 和 FX1S 取定点例，按百分之一百分点保存，整数除法舍去余数。L02 与 GX3 取 REAL 例 |
| 大数组分扫描处理 | 记录游标、阈值和部分结果，限制每扫描处理项数，最后一批按剩余数量结束。整轮完成后发布，取消保留上次结果 |

例如，“按登记先后取件，换批时封存件数”会取到队列和换批两例。“按配方设置三段目标温度，各段分别保温”会取到曲线和配方两例。先按需求确定同一扫描内的处理顺序、循环或停止条件，再组合所需逻辑。

每例的 `usage` 说明输入条件和选择依据。`example` 中的 GX2 源码按需包含类型、接口和入口程序，MCP 使用 `st_text`，Web 的 `st_body_json` 使用 `st_code`。GX3 将 `st_text` 与 `local_labels`、`structs`、`new_pous` 分开。根据实际接线、更新条件和初值改写，避免把示例地址或节拍带入目标工程。

例如，通信握手同时要求高低字节编解码时，拿到的两例分别处理发送时机与报文内容。组装时需把报文锁定到当前序号，首次发送和重发都使用这份内容。GX2 提示 `ST_CALL_COVERAGE` 且严重程度为 `unverified` 时，按目标型号继续核对位移或类型转换的调用形式。

GX Works2 1.635 在 FX1N、L02 上对结构体成员嵌套报 C5052，FX1N 的 REAL 局部标签另报 C5027。单精度标签的型号范围见《GX Works2 Version 1 Operating Manual (Structured Project)》SH-080781ENG-AG 第 5.5.2 节表注 1。采用上表写法的三轮合并工程已分别在 FX1N、L02 上完成 ASC 导入、全部编译、保存与冷重开。

## 正文和声明一起检查

GX2 和 GX3 的标签名都可以用中文，例如声明 `计数值` 为 `INT` 后可写 `计数值 := 计数值 + 1;`。声明、结构体成员、FB 实例和引脚要与引用使用相同的拼写。请避开空白、半角数字开头、保留字和软元件地址。解析时保留原始字符，诊断的行列对应原文。

- GX3 的标签名最长 128 个字符。可以混用中文、假名、韩文、希腊字母等基本多文种平面内允许的字符。表情符号 `🙂`、扩展 B 区汉字 `𠀀` 和中点 `·` 均不能用于 GX3 标签名。
- GX2 的 ST 和结构化梯形图/FBD 标签名最长 32 个字符。写入已有工程时按工程代码页检查，中文 ASC 使用 CP936。普通梯形图和 SFC 按编码后的长度计算，通常上限为 32 字节，FB 实例和输入输出标签为 16 字节。例如在 CP936 下，8 个汉字的输入标签占 16 字节。

| 入口 | 声明和作用域 | 交付 |
|---|---|---|
| GX2 `create_st_candidate(operation="generate")` | `st_text` 接受正文加独立 `declarations`，也接受带类型、Function、FB 和一个显式入口 Program 的完整源码。接口和实例在各自的 POU 中声明 | 新建完整工程经 ASC 导入并验证后交付 GXW。仅提交正文时交付源码。已有 GXW 的编辑继续绑定选中版本、来源和任务 |
| GX3 `validate_gx3_st` | 用 `structs`、`global_labels`、`local_labels` 和 `new_pous` 构造待写入的作用域，按该作用域检查正文与新增 POU | 静态诊断，不修改工程。新增 POU 的诊断含 `pou` 和该正文的行列 |
| GX3 `create_gx3_project` 和 `edit_gx3_project` | 沿用预检时的声明字段。ST 新建把正文放入 `initial_st_text`，主程序局部标签指定 `pou="ProgPou"`。编辑时传实际 POU 名，按名更新声明，保留未改行和声明类别 | 导入后在独立副本中编译并核对冷重开导出。发布文件的编译状态仍以 `compile_state` 为准 |

[GX2 和 GX3 的循环示例](../skills/gxworks-mcp-router/references/workflows.md#st-数据组织与声明)包含完整的索引和数组声明。GX2 多定义源码中的 Program 局部变量保留在源码内，不重复导出到全局标签 CSV。继续修改纯源码版本时，`get_generation_context` 在 `generation_input.current_source` 中提供上次的源码和独立声明，仍以 `generate` 提交完整结果。

GX2 结构体类型写作 `TYPE T_Data : STRUCT iValue : INT; END_STRUCT; END_TYPE`。新建源码时，如果语法树确认完整的结构体类型定义缺少结尾分号，生成入口会补齐并重新解析。检查原文和编辑已有工程时保留原文并报告位置。MCP 的 `create_st_candidate` 保存结果和 `get_project_artifacts` 可从 `st_check.source_corrections` 读取修正行列，从 `st_check.findings` 读取检查结果。每组最多返回 32 条，超出时相应的 `source_corrections_count` 或 `findings_count` 给出总数。

表达式诊断按目标 CPU 给出运算符写法、参数类型或位宽建议。GX2 查看 `suggested_fix`，GX3 查看 `diagnostics[].suggestion`。遇到 `unverified` 时，按该型号手册、工程编译选项或原生编译结果确认相应形式。

## GX2 完整 ST 工程生成

在新建 ST 工程中提交一个 `PROGRAM … END_PROGRAM`，可以同时定义 `TYPE … STRUCT`、`FUNCTION` 和 `FUNCTION_BLOCK`。将独立全局标签及软元件地址放入 `declarations`。Web、MCP、DSH 和 Python 共用生成及版本保存流程。预览显示转换后的源码。确认保存后，系统在单独的结构化工程副本中调用可见的 GX Works2 读取 ASC，核对导入内容，执行全部编译及程序检查，保存并退出。再用新进程打开保存结果，核对程序树、任务登记、各单元正文、声明、地址和结构体成员。

生成时按函数接口将命名实参转换为位置实参，将 FB 的输出关联改为调用后读取实例成员，并对可确定作用域的 `SUM` 重命名。对每扫描先复位、再置位的独立布尔 Y 输出，确认没有读取、别名或提前返回后，可由局部变量暂存并在末尾写一次。转换后重新解析并检查。形参不匹配或重排可能改变嵌套调用顺序时，检查会报告需要修改的调用。

| 查询项 | 含义 |
|---|---|
| `delivery.route=gx2_asc` | 看 `primary_artifact` 和 `reason` 确认实际交付。GX Works2 不可用或有已打开的窗口时保留源码、声明和可生成的 ASC |
| `validation` | `asc_export`、`asc_import`、`gx_compile`、`native_save`、`cold_reopen` 分别记录结果。`native_counts` 区分错误、警告、检查警告。`execution_type` 和 `task_path` 给出冷重开看到的执行类型和任务路径。`read_st_project` 的 `compilation_source=saved_version` 表示采用所选版本的编译回执，读取时不会重新编译 |
| `st_check` | `source_corrections` 记录自动修改，`findings` 为源码检查，`native_findings` 为原生诊断。编译失败或回读不一致的版本不会激活。已保存的失败工程可作为 `rejected_gxw` 供排查 |
| 版本文件 | 成功时 `gxw` 是工程，`st` 是回读的主程序正文，`st_source` 是完整 ST，`asc` 是导入文件。`source_candidate` 保留完整源码及声明，`native_write_report` 记录本次操作。源码交付时 `st` 指向完整源码 |

新建 Q/L 结构化工程时，导入后将未指定执行类型的 `MAIN` 登记为扫描程序（`scan`）。FX 沿用执行程序（`execution`）。编译前和冷重开时都核对分组、`MAIN`、`TaskScan` 和实际入口。已登记在其他执行类型下的程序不会被静默改写。已有工程编辑保留原任务安排。

FX3U 的 INT 除法在对商直接取负时可能保留旧值。对能确定操作数为 INT 的表达式，生成时将 `-(a / b)` 改为 `(0 - (a / b))`，原文检查则给出 `ST_NEGATED_INT_QUOTIENT` 和修改建议。原生编译计数和模拟器逐步输出分别记录。

GX3 的 XML 写入支持一至三维数组和显式长度的 `STRING[n]`。变量 `initial` 用于受支持的基础标量。设备映射用全局标签，BOOL 对应 M，INT、WORD、DINT、DWORD、REAL 标量对应 D。

在支持声明导入的 GX3 工程中，Program 或 FB 的局部声明可写 `{"name":"tonWait","data_type":"TON"}`。正文用 `tonWait(IN := bRun, PT := T#500ms);` 调用，再读 `tonWait.Q` 和 `tonWait.ET`。实例按标准 FB 类型导入，无需在 `new_pous` 中定义 TON，实例本身不接受标量初值或直接设备地址。GX Works3 1.128.0.1 已在 FX5U 上验证 Program 局部实例，在 FX5U 和 R04CPU 上验证 FB 内部实例，均通过原生编译与冷重开。

在 GX Works3 1.128.0.1 上，FX5U 的二维数组、Function、FB 及接口更新，R04CPU 的三维数组、结构体与 `STRING[16]` 均经原生编译和冷重开。两种 CPU 都验证了 `MIN`、`MAX`、`LIMIT`、`SEL` 的 INT 形式以及 `SHL(D0:U, 1)`、`SHR(D0:U, 1)`。其他重载缺少接口依据时返回 `unverified`。

## 读懂返回值

- `binding.status` 为 `bound`、`ambiguous` 或 `unverified`。声明来源包括作用域、可用的表名或组 ID、行号或声明跨度。重名时用 `candidates` 查看冲突来源。GX2 按工程的 `global_variable_hiding` 选项决定是否允许局部遮蔽。GX3 按所属程序选择局部标签，局部声明没有地址时也不会借用同名全局地址。
- `address_status` 描述静态地址映射。只有能确定地址时才返回 `device`。CPU 指令形式单独看 `cpu_form`，例如 `OUTHS` 在 FX5U 和 R04CPU 上的检查结果不同。调用实参方向无法确定时保留 `unknown`。
- `offset` 与 `end_offset` 按原文字符计数，从 0 开始，结束位置不包含在内。`line` 和 `column` 从 1 开始。能对应到具体引用的诊断会带上绑定和建议检查的范围 `repair_scope`。GX2 的 `ST_DECLARATION_BINDING` 可指出编辑前使用的表和改绑后的声明。
- `reference_impact` 比较同一个程序或块修改前后的读写对象。相同对象的重复读写只计一次，读写兼有的对象分开计入两类。用 `added_count`、`removed_count` 和 `truncated` 判断展示是否完整。出现未确定引用时标记 `partial`，无法解析或 GX3 同批声明仍待导入时标记 `unverified`。这项比较不能判断赋值常量或执行条件变化带来的行为差异。

## 实现位置

[STAnalysis](../src/plc/st_references.py) 持有当前源码、CPU、语法树及作用域。[Symbols](../src/plc/st_semantics.py) 按作用域解析声明。[GXW 离线编辑](../src/gxw/offline_authoring.py) 分别使用原工程和候选声明，检查是否改绑。[GX3 快照](../src/gx3/st_context.py) 按成员、语言和块复用解析结果。静态检查、原生编译、冷重开和仿真结果分别记录。
