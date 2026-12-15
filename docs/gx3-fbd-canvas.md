# GX Works3 FBD/LD 自由画布阶段 1

实测环境为 GX Works3 1.128.0.1 与 GXW3Call.dll 1.28.5.1。使用 FX5U 和标准 iQ-R R04CPU，各从一个新建空工程递进保存。工程操作为离线新建、PLCopen 导入、编译、保存和重开。

## 1. 代码边界

| 入口 | 原有行为 | 阶段 1 处理 |
| --- | --- | --- |
| `src/gx3/fbddb.py` | 读取 `worksheet(id, data)` 和 UTF-16LE XML。为四种图元投影部分属性，为带 `localId` 的元素提取 ID、名称和入边引用。 | 按画布层级读取节点。将嵌套的母线引脚和块参数 ID 归入所属节点。保留坐标、尺寸、引脚方向、锚点、折点、块类型和实例、执行号及扩展字段。 |
| `src/gx3/lddb.py` | 读取 `LadderBlocks` 的网格、操作数和可编辑跨度，支持核对替换前后的字符串。 | 自由画布的拓扑和坐标来自 XML。继续使用独立的 LD 网格解析器。 |
| `src/gx3/writer.py` | 选定成员，在临时 SQLite 中更新白名单表。生成新 ZIP 时复制其余成员。无需修改时返回输入字节。 | 复用容器、成员选择、保护识别和 `EditResult`。零改动序列化直接交付原 SQLite 和原 ZIP 字节。 |
| `src/gx3/container.py` | 检测归档保护和格式，对 SQLite 使用受限的只读副本。 | 同一路径读取 FBD 数据库和同一 POU 的 MIL 数据库。 |
| `src/gx3/offline_project.py` | 装配来源、标签、元数据和覆盖状态。 | 向 FBD 读器传入关联 MIL 和标签关系。 |
| `src/gx3/models.py` | 提供格式错误和覆盖状态。 | FBD 继续报告 `partial`，因为变量效果和运行语义尚未分析。 |
| `src/gx3/labels.py` | 读取标签表、定义关系、分配与实例层。 | 对样本中带 MIL 引用的名称绑定标签行，并将 FB 引脚关联至实例对应的类型定义行。 |
| `src/gxworks3/adapter.py` | 原生重编译、保存，再启动独立适配器工作进程冷重开。 | 原生验证走现有入口，使用 `export_xml=True` 和 `check_program=True`。 |

同一份 S4 工程在修改前被投影成 45 个节点，其中 18 个是母线链路或块参数的索引记录。修正后为原生导出中的 27 个图元，索引记录仍随所属引脚或块返回。各阶段原有读数保存在 `pre-change-fbddb.json`。

注释的 XHTML 文本与原 XML 片段可以输出。本轮递进样本未包含注释、跳转、显式连接符或跨页引用。扩展记录的 `useAutoConnector`、`useUserConnector`、`invisible` 和 `wasExplicitFeedback` 原值已经保留，S0–S4 只观察到这些连接标志为 `false`。其他构造可见于 `unknown_records` 和 worksheet 原 XML，专门的拓扑语义尚待对照样本。

## 2. 原生样本与字段差分

| 阶段 | 增加内容 | 每种 CPU 的节点 / 连线 | 每种 CPU 的 worksheet BLOB 字节数 |
| --- | --- | ---: | ---: |
| S0 | 新建空白 FBD/LD | 0 / 0 | 0，表内无行 |
| S1 | 左母线、`M0` 常开触点和 `M10` 线圈 | 3 / 2 | 3,998 |
| S2 | `M1` 常闭与 `M2` 上升沿并联驱动 SET，独立 `M3` 驱动 RESET | 10 / 8 | 12,562 |
| S3 | `MOV`、EN/ENO 和两个 INT 局部标签 | 15 / 12 | 20,572 |
| S4 | 自定义 ST FB `FBPhaseGate`、两个独立实例和各自的外部保护触点 | 27 / 22 | 39,194 |

S1–S4 通过 GX Works3 的 PLCopen 导入、原生保存及导出取得。同一次导入定义和调用在两种 CPU 上均返回 6403，S4 因此先导入 ST FB 与局部实例声明，再导入调用。

| 记录 | 已观测字段 |
| --- | --- |
| SQLite | `CREATE TABLE worksheet (id text primary key, data TEXT)` 和 `sqlite_autoindex_worksheet_1`。S0 已有表和索引。S1 起每个样本一行，`id` 为 `_guid/…`，`typeof(data)` 为 `blob`。阶段间保持成员名及行 ID。 |
| 画布 | `body/LD` 承载 FBD/LD 图元。节点属性包括 `localId`、`width`、`height` 和 `executionOrderId`，直接子元素 `position(x,y)` 保存坐标。触点的常闭和边沿分别为 `negated`、`edge`，线圈的置位和复位为 `storage=set/reset`。 |
| 引脚 | 块的 `inputVariables`、`outputVariables`、`inOutVariables` 下以 `variable@formalParameter` 命名。锚点由节点位置加 `relPosition`。4 单位高的样本触点、线圈和操作数框将隐含锚点放在相应侧边中点。母线的引脚 ID 和执行号记录在 `linkInformation`。 |
| 连线 | 输入引脚下的 `connection@refLocalId` 和可选 `formalParameter` 指向源节点与源引脚。连续 `position` 按**目标到源**排列。S2 有两条四点折线。每个输入可有多条连接记录。 |
| 执行号 | 节点的 `executionOrderId` 与链路、参数的 `executionOrder` 均保留。S2 及之后不同逻辑段会重复使用执行号，单个数字不足以推导全程序调度。 |
| 标签与实例 | 画布保存 `variable`、`expression`、`typeName`、`instanceName`。同体 `_MilDB.db` 中同 worksheet ID 的编译记录通过 `_lid/<LabelID>/<RowID>` 对应 `LabelData.db`。S4 的两个实例落在两条独立行，`RowRelationTbl` 指向同一 FB 定义，`InstanceLayerTbl` 保存各自的引脚实例。无 MIL 引用或候选冲突时保留可读名称。 |
| 文档与不透明内容 | `docInformation` 保存画布版本、栅格和执行号显示属性。未识别的 XML、属性、表、附加列及索引由原始镜像保留。样本未发现单独的 worksheet 应用层校验字段。 |

首次编译增加同体 `_MilDB.db`、POU 的 `_StepInfo.db` 和 `ConvertData/` 中的编译结果。S3 开始有两个 INT 标签，S4 增加独立的 ST POU 数据库、FB 的 MIL/步骤/编译结果，并改变 `CPU.PRM`、`LabelData.db` 和分配数据。两种 CPU 的 `_Project.txc` 也随每个阶段变化。归档清单里的二进制差异只能表明成员变化，未知内容随原成员字节保留。

## 3. 诊断导出

```powershell
$env:PYTHONPATH = "src"
python -m gx3.fbd_diagnostics <project.gx3> <output-directory>
```

`fbddb.json` 包含图元、坐标、执行号、引脚、连线和原 XML。SVG 按原坐标绘制，每个画布一份，连线沿原有折点。S1–S4 的八份诊断逐份与原生 PLCopen 导出比较，110 个节点和 88 条连线均匹配。比对覆盖节点顺序、属性、尺寸、显式锚点、各连线路径两端、折点及 SVG 坐标。S3/S4 的标签和类型也与原生导出的声明一致。

## 4. 原样回写与冷重开

`gx3.writer.roundtrip_fbddb(source, member=...)` 返回 `EditResult`。存在多个 FBDDB 时，调用者明确选择成员。回写不声明编译已确认，也不打开数据库写事务。

FX5U 和 R04CPU 的 S1–S4 均完成原样回写 → `PlcAi.GxWorks3Adapter.exe` 原生重编译与保存 → 独立工作进程冷重开 → 二次读取。8 次均为 0 错误、0 警告、0 检查警告。编译前归档完全一致。编译并冷重开后的 FBDDB 原始数据库字节、解析字段与 ST POU 读回一致。

### 回归

- GX3 与适配器常规回归 504 通过、33 跳过、1 项排除。跳过项为需显式启用的原生测试。排除项会打开受保护示例。测试原文见 `gx3-pytest.txt`。
- 单独启用 5 项只做离线工程操作的 GX3 原生回归，3 通过、2 失败。FX5U 与 R04CPU 的行声明测试都在 lint 断言处得到 2 条 `commented_io_unused`，原提交上的两项用例也在同一断言失败。测试原文见 `gx3-pytest-native-offline.txt` 和 `gx3-pytest-native-before-change.txt`。
- GX2 的 `tests/test_gxworks2_import.py` 在本次变更和原提交 `2f43f2f` 上均为 338 通过、1 失败。同一用例在 CSV 第一网络多报 `SOURCE_RECORD_SEMANTICS_UNVERIFIED`。本次 GX3 改动的新增失败数为 0。运行记录见 `gx2-pytest-full-facts.txt` 和 `gx2-pytest-before-change.txt`。

### 本机原始数据

阶段 1 交付的证据目录按 `<CPU>/S<n>/` 组织。

| 用途 | 文件 |
| --- | --- |
| 原始工程、SQLite 和 XML | `source.gx3`、`FBDDB.sqlite`、`worksheet.xml`（S1–S4）、`native-export.xml` |
| 字段和关联文件变化 | `pre-change-fbddb.json`、`records.json`、`from-previous.json`、`labels.json`、`compiled-mil.json`、`compiled-steps.json` |
| JSON、SVG 和逐图比较 | `diagnostics/`、`native-diagnostic-comparison.json`。资料目录根部的 `compare_diagnostics.py` 可重跑比较。 |
| 原生回执及重新编译工程 | `roundtrip.json`、`roundtrip-compile.ndjson`、`roundtrip-cold.ndjson`、`roundtrip-compiled.gx3` |

资料目录根部的 `roundtrip-summary.json` 汇集 8 份工程的编译进程 ID、冷重开进程 ID、诊断计数与二次读回结果。

## 阶段 2 确定性写入

| 接口 | 契约 |
| --- | --- |
| `gx3.fbddb.plan_fbddb_edits(project, member, worksheet_id, edits, *, create, canvas_index, program, local_labels, new_pous)` | 输入网格位置、执行号与具名端点，可用新节点键或已有 `localId` 引用。空表创建时分配稳定的 worksheet GUID。节点与引脚 ID 分配在原画布使用的 ID 上界之后。 |
| `gx3.writer.apply_fbddb_edits(project, plan, *, adapter)` | 核对来源版本，只在临时 SQLite 事务中写目标 worksheet。标签和新 ST FB 由注入的 GX Works3 适配器先在隔离工程导入声明。目标画布仍从原源数据库的字节范围增量写入。 |
| `gx3.writer.validate_fbddb_edits(source, result, *, adapter, output_path, timeout)` | 用与计划版本一致的 GX Works3 按程序检查重编译，再在独立进程冷重开。比较目标 XML、所有源数据库和类型声明，编译、警告、检查警告及冷读条件全部满足后发布。调用方可传入 `GxWorks3Adapter()`。 |

首批操作为 `add_node`、`set_symbol`、`move_node`、`connect`、`disconnect`。折点以目标到源的顺序提交，首尾由引脚锚点生成。移动节点时，同一计划应拆下并重新连接受影响的线路。离线规划检查引脚、执行顺序、重叠、悬空输入及折线路径。分支由同一目标引脚的多条连接记录表达。

支持左母线、触点、线圈、输入和输出变量，以及 FX5U/R04CPU 样本验证过的 MOV、TON 和本次声明的自定义 ST FB。未编辑的节点、线及扩展保留原有 XML 字节范围。改写已有 worksheet 后删除对应的 MIL 生成行。结果标为 `stale`，重新读取含 MIL 表的工程时也能识别这项失效。原生全工程编译标志由现有适配器的显式重建刷新。

### 阶段 2 原生验证

| 场景 | CPU | 节点 / 连线 | 错误 / 警告 / 检查警告 | 冷读及 SVG |
| --- | --- | ---: | ---: | --- |
| W1 · 常开触点和线圈 | FX5U、R04CPU | 3 / 2 | 0 / 0 / 0 | 一致 |
| W2 · 并联、常闭、上升沿、SET/RESET | FX5U、R04CPU | 10 / 8 | 0 / 0 / 0 | 一致 |
| W3 · MOV、TON，INT/TIME 标签和定时器实例 | FX5U、R04CPU | 21 / 17 | 0 / 0 / 0 | 一致 |
| W4 · 双 ST FB 实例及独立保护触点 | FX5U、R04CPU | 33 / 27 | 0 / 0 / 0 | 一致 |
| W5 · 修改局部触点并追加 MOV 网络 | FX5U | 33 / 27 | 0 / 0 / 0 | 一致，26 个原节点逐字节相同 |
| W6 · 修改局部触点并追加 MOV 网络 | R04CPU | 33 / 27 | 0 / 0 / 0 | 一致，26 个原节点逐字节相同 |

各场景以实际冷重开导出的 PLCopen XML 核对 JSON 与 SVG 的几何、节点序列和连线路径。W5/W6 的补充验证在源工程副本中加入不透明 XML 扩展及 SQLite 表，两者通过直接增量写入和原生冷重开后均相同。跳转、显式连接符及跨页引用的写入仍需对应原生格式证据。

每个场景有 `source.gx3`、`request.json`、`plan.json`、`candidate.gx3`、`validated.gx3`、`validation.json`、`native-cold-export.xml`、`compiled-diagnostics/` 与 `native-svg-comparison.json`。证据总表为 `native-summary.json`。

### 阶段 2 回归

- 源码布局和架构约束合计 230 项通过。主运行通过 229 项，另 1 项能力清单检查以本地资料补跑通过。
- GX3 与适配器常规套件 509 项通过、33 项依 opt-in 条件跳过、1 项按受保护示例限制排除。沿用 `tests/test_gx3_offline.py` 的所有权登记。
- GX2 快速套件 338 项通过、1 项已知失败，与阶段 1 回执一致。失败用例仍为 `test_csv_analysis_keeps_the_ordered_ir_when_the_drawing_preview_fails`。

## 阶段 3 自动布局与 MCP 编写

| 接口 | 契约 |
| --- | --- |
| `gx3.fbd_layout.layout_fbddb(networks, *, specs, existing)` | 输入具名节点和引脚连接。按依赖从左向右排列，以输入顺序和块引脚顺序安排支路，将独立操作数移至其第一个使用块旁。返回执行号、引脚锚点、正交折点、诊断计数和可直接交给计划器的 `edits`。 |
| `gxworks3.catalog_cache.fbd_block_catalog(cpu, version)` | FX5U 和 R04CPU 的 `1.128.0.1` 目录均为 MOV、TON、TOF、CTU、GE、SEL、LIMIT。目录和计划器使用相同的形态记录。每个块仅列出已验证的端口与 BOOL、INT、TIME 形态。 |
| `get_gx3_fbd_context` | 输入原始需求和精确 CPU，可选已有工程或刚声明的 ST FB。从目录中按工艺意图排序，返回端口、已有 ST FB、局部声明和目标画布摘要。目录超过当页预算时返回 `next_block_offset`。 |
| `author_gx3_fbd` | 本机模式接收原始需求和模型生成的符号图、标签、FB 声明、复用条件或局部操作数编辑。Lint 后自动布局并计划。预检回执给出字段位置、修正建议和后续调用。编译和独立冷重开均通过后发布工程。 |
| `inspect_gx3_project`、`read_gx3_source(kind="fbd")` | 读取已有或刚发布的工程，使用同一离线解析器返回拓扑、执行号、引脚锚点、折点与诊断。 |

追加网络从当前画布最后一行线路或节点以下开始，并沿用既有执行号上界。局部操作数编辑复用阶段 2 写入，既有节点及连线的几何不参与重新布局。布局器可报告复杂布线仍需的交叉或底部折返。

上下文识别选择、限幅、条件传送、通断延时、边沿计数与比较。已声明类型与引脚冲突时返回修正位置。Lint 会检查一次性简单 ST 包装、显式复用的独立实例数、以及要求在主图显示的保护、定时块和输出。私有 `VAR` 是内部状态的建议存放位置。官方块比例由工艺表达决定。

自然语言宿主先调用 `get_gx3_fbd_context`，将原需求和明确的目录交给当前模型生成 `candidate`，再调用 `author_gx3_fbd`。提交的候选只需符号连接。离线布局、编写、原生编译和冷重开由工具执行。模型收到修正回执后可重新提交完整候选。

### 阶段 3 原生验证

配置模型为 `cn:deepseek-v4.1-flash`。自然语言场景通过 stdio MCP 获取上下文与写入，所有场景按最终实现重新提交原始模型候选。每个工程由 GX Works3 `1.128.0.1` 原生编译，再由独立进程冷重开读回。

| 场景 | CPU | 原首轮 | 模型修复轮数 | 节点 / 连线 | 错误 / 警告 / 检查警告 | 冷读 | SVG 交叉 / 底部折返 / 节点碰撞 / 文字碰撞 |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: |
| S1 · 输送线启保停和急停联锁 | FX5U | 缺母线连接 | 1 | 6 / 6 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| S2 · 计数、定时、比较、条件传送 | FX5U | 通过 | 0 | 24 / 21 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| S3 · 模拟量限幅 | FX5U | 通过 | 0 | 5 / 4 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| S4 · 三工位 ST FB 复用 | FX5U | Lint 未识别实例名 | 2 | 39 / 39 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| S5 · 报警置复位、断开延时及条件传送 | R04CPU | 通过 | 0 | 21 / 17 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| S6 · 局部操作数编辑及追加网络 | FX5U | 通过 | 0 | 30 / 24 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |

S4 在两次模型修复后仍被旧 Lint 拒绝。修正 Lint 后，原首轮候选在不增加模型调用的情况下通过。冷读确认同一 ST FB 的三个独立实例，每工位的保护、TON 和输出均在主图。S6 仅改动旧节点 `3` 的操作数，26 个其他原节点的 XML 字节、22 条原连线以及原文档扩展均一致。

原始材料包括目录与计划器对比 `catalog-parity.json`、模型首次生成与修复记录 `nl-verified/`、最终 MCP 回执及工程 `nl-final/`。每个最终场景保留 `planned-layout.json`、`author-receipt.json`、`validated.gx3`、`read-source-mcp.json` 和 `cold-svg/`，SVG 文字测量见 `cold-svg-text-bounds.json`，汇总见 `phase3-summary.json`。

### 阶段 3 回归

- 源码布局和架构约束 230 项通过，运行记录见 `pytest-architecture.txt`。
- GX3 与适配器常规套件 519 项通过、33 项按 opt-in 条件跳过、1 项因受保护示例排除。运行记录见 `pytest-gx3.txt`。
- GX2 快速套件 338 项通过，仍有阶段 2 记录的 CSV 诊断用例失败。本轮新增失败数为 0。运行记录见 `pytest-gx2.txt`。

## 阶段 4 官方块与工艺意图

阶段 4 完成时，FX5U 和 R04CPU 的目录各提供 24 个精确块接口。目录与布局、计划器和画布写入复用同一 CPU/版本形态记录。阶段 4 新增以下标准库形态，均无 EN/ENO。定时器、计数器和边沿检测器需要各自的局部实例。数值端口的 `INT` 表示有符号 16 位整数。

| 组别 | 新增块 | 输入 | 输出 |
| --- | --- | --- | --- |
| 脉冲定时 | `TP` | `IN: BOOL`、`PT: TIME` | `Q: BOOL`、`ET: TIME` |
| 减计数 | `CTD` | `CD, LD: BOOL`、`PV: INT` | `Q: BOOL`、`CV: INT` |
| 增减计数 | `CTUD` | `CU, CD, R, LD: BOOL`、`PV: INT` | `QU, QD: BOOL`、`CV: INT` |
| 边沿 | `R_TRIG`、`F_TRIG` | `CLK: BOOL` | `Q: BOOL` |
| 比较 | `EQ`、`NE`、`GT`、`LE`、`LT` | `IN1, IN2: INT` | 与块同名的 `BOOL` 返回引脚 |
| 运算、极值 | `ADD`、`SUB`、`MUL`、`DIV`、`MAX`、`MIN` | `IN1, IN2: INT` | 与块同名的 `INT` 返回引脚 |
| 多路选择 | `MUX` | `K, IN0 … IN27: INT`，按路数取连续数据引脚 | `MUX: INT` |

`MUX` 支持 2–28 路。标准库的 `K=0` 选择 `IN0`，末路索引为数据路数减 1。省略候选块的 `input_count` 使用两路。目录的 `input_variants` 给出可选路数和默认引脚之后的追加引脚。自动布局按每列的连线数为密集引脚预留竖直布线空间。

`get_gx3_fbd_context` 按下降沿减计数、单脉冲、方向比较、区间判断、算术与多路选值等工艺意图排列接口。Lint 校验所选路数、具名引脚和数据类型，在裸字误接 BOOL/TIME 以及显式字类型冲突时定位原连线并给出修复办法。GX Works3 能按部分数值引脚推导裸字类型，适用的寄存器连接可继续使用。

GX Works3 `1.128.0.1` 上，FX5U 与 R04CPU 的 17 个新增块均完成原生全编译与独立冷重开，编译错误、警告和检查警告均为 0。两种 CPU 的 `MUX` 逐个验证了 2 至 28 路。安装库的标准 `MUX` 实现从索引 0 开始比较。两种 CPU 的目录与计划器双向差集均为空。上述 17 个候选块无排除项。

### 原生场景与证据

自然语言场景由 `cn:deepseek-v4.1-flash` 经 stdio MCP 调用 `get_gx3_fbd_context` 和 `author_gx3_fbd`。每个最终候选均在 GX Works3 `1.128.0.1` 重编译、保存并由独立进程冷读。SVG 的四项计数依次为交叉、底部折返、节点碰撞和文字碰撞。

| 场景 | CPU | 原首轮结果 | 模型自修复轮数 | 是否人工干预 | 最终节点 / 连线 | 原生错误 / 警告 / 检查警告 | 冷读 | SVG |
| --- | --- | --- | ---: | --- | ---: | ---: | --- | ---: |
| 下降沿减计数到零后输出单脉冲 | FX5U | 原生编译 2 / 0 / 0 | 0 | 是。修改宿主提示并另给 CTD 零饱和反馈，候选均由模型生成 | 26 / 22 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 四则线性换算和限幅 | R04CPU | 通过 | 0 | 是。沿用本批为初始化标签调整的宿主提示，候选由模型生成 | 21 / 16 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 三路与四路配方选择和条件传送 | R04CPU | 通过 | 0 | 是。沿用同一批宿主提示调整，候选由模型生成 | 29 / 25 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 追加小于阈值判断网络 | FX5U | Lint 拒绝两条从母线进入操作数源的连线 | 1 | 是。沿用同一批宿主提示调整，修复候选由模型生成 | 31 / 25 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |

阶段 4 的减计数模型自修复统计排除两次人工提示干预后的新生成，初次自动重试在取得候选前结束。最终图先判断旧计数是否大于零，再判断本拍扣减后的值是否为零，并在装载时抑制脉冲。增量场景保留 27 个旧节点的 XML 字节、22 条旧连线和原文档扩展。独立离线 MUX 工程在两种 CPU 对应的 Simulator3 上均得到 `K=0 → IN0`、`K=1 → IN1`。

本机证据以 `native-summary.json`、`catalog-parity.json` 和 `phase4-scenarios.json` 为索引。原始工程、冷读 XML 和原生回执按项目保存在 `native/`，模型候选、MCP 回执和 SVG 随各场景保存。索引中的路径相对于本机证据目录。


### 阶段 4 回归

- 源码布局和架构约束共 230 项通过。
- GX3 与适配器常规套件 526 项通过、33 项跳过。28 路 MUX 的自动布局和写入回归包含连线无交叉及节点无碰撞检查。
- GX2 回归 2037 项通过、4 项跳过、42 项失败。在基准提交 `00cca44` 逐项复跑后，42 个失败用例全部复现，新增失败为 0。原始输出见 `pytest-gx2.txt` 和 `pytest-gx2-before.txt`。


## 全量补修批次 1

### 左母线与减计数语义

触点梯级在 `get_gx3_fbd_context` 中要求显式左母线或上游 BOOL 路径。无驱动的首触点和首线圈由 Lint 给出节点位置与补线方式。阶段 3 输送线首轮遗漏的是 X2 许可触点的上游连接。零跳变意图会提示在 CTD 前保存旧值大于零的条件，再和本拍下降沿、扣减后为零及未装载条件共同驱动 TP。

### 声明登记边界

已有声明的 FBD 画布编辑支持离线改写。程序局部标签组或全局标签组已登记、归属唯一且采用已验证的标签表结构时，可离线追加 INT、TIME、REAL 标量。FBD 候选可以提交全局标签及 D 字地址。新建标签组、自定义 ST FB 定义与实例声明需本机适配器登记。上下文以 `declaration_support` 返回上述能力，冷读核对新增标签、显式软元件分配和 ST FB 正文。

FX5U 和 R04CPU 的 W3 增量工程在生成时直接追加标签数据库记录，改写画布并失效旧编译中间记录。两份工程均保留源 `_Project.txc`，生成过程未调用适配器，后续隔离原生编译均为 0 / 0 / 0，独立进程冷读的 INT、TIME、REAL 初值及 REAL 全局标签 D62 均与写入一致。原始数据见 `generation.json`、`native-receipt.json` 和 `cold-comparison.json`。

用空白源工程比较首次登记时，仅将原生候选的 `_Project.txc` 替换为登记前的字节，标签数据库及其余成员逐字节保持相同。两种 CPU 的 W3 各报 1 个编译错误，W4 各报 3 个。编译警告和检查警告均为 0，登记前后的二进制从偏移 320 开始变化。每个对照目录包含 `byte-difference.json` 和 `native-result.json`。

### 条件块与数值签名

FX5U 和 R04CPU 的目录均新增 15 个标准库 EN/ENO 形态和 6 个标准转换函数。条件块的使能端口为 BOOL `EN` 和 BOOL `ENO`。数值或比较结果从与完整块名同名的返回端口输出。目录在原有数值运算、比较、选择和对应条件形态中提供 `INT`、`DINT`、`REAL` 签名。每种签名的画布端口名一致，GX Works3 从带类型的输入推导运算宽度。

条件除法意图推荐 `NE` 产生使能并用 `DIV_E` 执行，零除数路径使用显式的安全值。浮点量程换算意图在乘除前使用 `INT_TO_REAL`，随后的算术与 `LIMIT` 用 REAL 签名。宽类型输入缺少明确类型来源时，Lint 返回对应的块位置和引脚连接建议。

各 CPU 的目录和计划器现在各有 45 个块名，双向差集为 0。两种 CPU 各实证了 36 个默认数值签名或固定类型转换调用、60 个 DINT/REAL 重载调用，原生编译均为 0 / 0 / 0，独立进程冷读的画布与写入内容一致。条件 MUX 已实证默认两路形态。标准 MUX 继续提供阶段 4 实证的 2–28 路。

| 新增形态 | FX5U | R04CPU |
| --- | --- | --- |
| 条件算术 | `ADD_E`、`SUB_E`、`MUL_E`、`DIV_E` | 同 FX5U |
| 条件比较 | `EQ_E`、`NE_E`、`GT_E`、`GE_E`、`LT_E`、`LE_E` | 同 FX5U |
| 条件选择与限幅 | `MAX_E`、`MIN_E`、`SEL_E`、`LIMIT_E`、`MUX_E` | 同 FX5U |
| 类型转换 | `INT_TO_REAL`、`REAL_TO_INT`、`INT_TO_DINT`、`DINT_TO_INT`、`DINT_TO_REAL`、`REAL_TO_DINT` | 同 FX5U |

受控的三工位对照只把 ST 输入 `Stop` 改为 `bStopRequest`，原生编译从 1 / 0 / 0 变为 0 / 0 / 0。声明预检对 FX5U 的 ST FB 输入拒绝该原生助记符，MCP 上下文提示采用有类型和用途的标签名。

### Simulator3 扫描结果

下列场景在 GX Works3 1.128.0.1 的 Simulator3 上验证。条件除法和 REAL 换算均由模型经 stdio MCP 首轮生成，并完成原生 0 / 0 / 0 编译与独立进程冷读。

| 场景 | CPU | 激励与扫描结果 | 匹配 |
| --- | --- | --- | ---: |
| 输送线启保停 | FX5U | 松开启动后保持。急停与许可撤销切断 Y0，恢复输入后保持停止 | 8 / 8 |
| 三工位 ST FB 复用 | FX5U | 三台逐个启动和停止，未操作工位维持原状态。公共保护 X6 撤销后 Y0、Y1、Y2 全为 0 | 9 / 9 |
| 报警置位与受保护复位 | R04CPU | M10 依次为 1、1、1、0、1。解除报警输入后保持，许可成立后复位，报警重新出现后置位 | 5 / 5 |
| 下降沿减计数与单脉冲 | FX5U | D35 实测 2 → 1 → 0。观察网络从 Y0 检测实际的上升沿，D36 在 1 → 0 时由 0 到 1，归零后再次下降沿仍为 1 | 9 / 9 |
| 条件除法 | FX5U | (100, 0)、(100, 4)、(100, 0)、(63, 7)、(−30, 6)、(−30, 0) 依次输出 0、25、0、9、−5、0。CPU 诊断正常 | 6 / 6 |
| REAL 线性换算和限幅 | R04CPU | 输入 −100、0、16000、32000、32767，依次输出 0.0、0.0、50.0、100.0、100.0 | 5 / 5 |
| 两组配方 MUX 与条件传送 | R04CPU | 三路与四路均从索引 0 切起。撤销传送使能后保持上次值，分别恢复使能后各自更新 | 7 / 7 |
| 增量追加 LT | FX5U | D40 输入 11、13、12、5、−1 时，M42 为 1、0、0、1、1。旧输出 M10 继续跟随 M0 | 5 / 5 |

增量 LT 冷读保留了 27 个旧节点的原始 XML 字节，布局无交叉或碰撞。局部标签的阈值初值 12 能冷读，在该 FX5U 工程的扫描中实际表现为 0。固定阈值改用原生 K12，MCP 上下文与 Lint 同步给出 K 常量语法。阶段 4 的整数四则换算另外完成 5 组输入，D1 实测 0、10、610、1000、1000。

短脉冲场景在 250 ms 的工程设定下用独立观察网络验证 Y0 的实际边沿次数。带观察网络的复测图有 1 处连线交叉，节点碰撞为 0。观察网络累计 `R_TRIG(Y0)` 经 `CTU` 的结果，与控制图分开。模型收到增加仿真观察的自然语言要求后重新生成候选，回执保存了此前点读和受控试验的结果。每个场景的 Simulator3 原始激励、回执和样本分别保存为 `request.json`、`receipt.json`、`samples.json`。


## 全量补修批次 2

### 21 款非安全 CPU 的自由画布准入

目录、计划器、库实例声明和 MCP 编写入口按 CPU 型号选择块形态。未实测的 GX Works3 版本也可使用下表中的目录。离线计划未指定版本时，在首次原生操作时绑定本机版本。待验证型号的目录与计划器集合均为空，MCP 在打开写入会话之前返回型号、能力状态与原因。已有工程仍可经离线检查入口读取。所选工程的 CPU 必须与请求一致。

在 GX Works3 1.130.0.1 和 GXW3Call.dll 1.29.0.1 上，`author_gx3_fbd` 新建了 8 个工程。FX5U 和 R04CPU 各覆盖 45 个块名（含 8 种实例声明）、60 个 DINT/REAL 重载用法，以及 `MUX` 的 2 至 28 路 INT 输入。FX5UJ 和 R04ENCPU 各覆盖 6 个块名、8 个用法。所有工程均开启程序检查，编译错误、警告和检查警告均为 0，独立进程冷重开后的声明、画布和连线与请求一致。

| 系列 | CPU | 自由画布写入策略 | 目录与计划器块数 |
| --- | --- | --- | ---: |
| iQ-F | FX5S | 待本型号原生验证 | 0 |
| iQ-F | FX5U | 本型号原生验证 | 45 |
| iQ-F | FX5UC | 待本型号原生验证 | 0 |
| iQ-F | FX5UJ | 参照 FX5U，FX5UJ 原生复验 | 6 |
| iQ-R | R00CPU | 待本型号原生验证 | 0 |
| iQ-R | R01CPU | 待本型号原生验证 | 0 |
| iQ-R | R02CPU | 待本型号原生验证 | 0 |
| iQ-R | R04CPU | 本型号原生验证 | 45 |
| iQ-R | R08CPU | 待本型号原生验证 | 0 |
| iQ-R | R16CPU | 待本型号原生验证 | 0 |
| iQ-R | R32CPU | 待本型号原生验证 | 0 |
| iQ-R | R120CPU | 待本型号原生验证 | 0 |
| iQ-R Ethernet | R04ENCPU | 参照 R04CPU，R04ENCPU 原生复验 | 6 |
| iQ-R Ethernet | R08ENCPU | 待本型号原生验证 | 0 |
| iQ-R Ethernet | R16ENCPU | 待本型号原生验证 | 0 |
| iQ-R Ethernet | R32ENCPU | 待本型号原生验证 | 0 |
| iQ-R Ethernet | R120ENCPU | 待本型号原生验证 | 0 |
| iQ-R Process | R08PCPU | 待本型号原生验证 | 0 |
| iQ-R Process | R16PCPU | 待本型号原生验证 | 0 |
| iQ-R Process | R32PCPU | 待本型号原生验证 | 0 |
| iQ-R Process | R120PCPU | 待本型号原生验证 | 0 |

FX5UJ 和 R04ENCPU 复用其系列参考型号的端口描述，并在各自型号上实证以下 6 个块。

| 块 | 已实证形态 |
| --- | --- |
| DIV_E | INT，BOOL EN/ENO |
| NE、LT | INT 输入，BOOL 结果 |
| INT_TO_REAL | INT 输入，REAL 结果 |
| MUL、LIMIT | INT 和 REAL 同型数值端口 |

两种新增型号分别完成原生新建、首次写入、增量追加、独立冷读和目录差集检查。四次编译均为 0 / 0 / 0。每份增量工程保留了 22 个旧节点的 XML 原字节及 20 条旧连线。原始数据按 CPU 保存为 initial-native.json、incremental-native.json 和 comparison.json。


### 历史回归失败的处置

阶段 4 的 GX2 命令按 test_gxworks2_*.py 和 test_fresh_gxworks2_*.py 选集，并显式挂载全量外置事实包。阶段 3 的窄口径只执行 test_gxworks2_import.py。运行时缺失会导致夹具查找或加载错误，无法解释该次 42 个实际断言失败。PR #47 的公开摘要未列出精确测试选择，公布的 337 项不直接与这两个口径相减。

用 PR #47 的可复查分支快照 2f43f2f 执行阶段 3 的同一个导入模块，full_facts 得到 338 通过、1 失败，references_only 得到 339 通过。可查的旧 Git 历史中，43baf60 为指令解析加入按接口过滤的逻辑，当前工作线的发行快照 594dfb7 已包含该逻辑。PR 快照到阶段 4 基点之间，CSV 断言及其相关诊断源码无改动。全量 AND 事实记录的接口为 ST，原读取逻辑把该同名表达式的接口边界套到普通 LD AND 触点。在旧回执中，N0001 第 4–7 行被连带标为语义未验证。当前保序诊断使用独立触点定义验证该类接点，N0002 第 8–10 行的未知 ZZVENDOR 仍被报告。

| 项数 | 范围 | 根因与处置 |
| ---: | --- | --- |
| 36 | 标签导入 | 旧断言要求经活动网格读取标签。公开版本已退役该进程内存传输，GUI CSV 导出是现行路线。更新断言，核对一次原生导出、一次合并导入、原字段保留和未知列在导入前拒绝。 |
| 1 | CSV 诊断 | full_facts 挂载后，ST AND 的专用接口元数据遮住了已知的有序 LD 触点语义。保存源的基本触点继续采用独立触点定义，未知 ZZVENDOR 诊断保留。 |
| 1 | FBD 连接查验 | 新增 FBD Lint 在测试构造破损工程时提前阻断，连接核验器未执行。用正式的 draft 路径构造人工损坏快照，核验器继续检验原生连线。 |
| 1 | 步宽证据 | 精确头已归入补充表，公开回执采用证据类别。旧断言要求回执首条文字包含原始头。分别校验精确宽度、证据类别、补充头的字节宽度。 |
| 1 | GXW 词法表 | 解码器将原生头与补充词法头合并，旧断言要求同一个 Python 对象。比较基础原生头的逐项定义，保留 WSFL 存储宽度与期望宽度的差异断言。 |
| 1 | FX5U 步宽边界 | 无档案状态及无跨型号证据仍成立，旧断言绑定已替换的错误短语。校验 no_profile、FX5U 名称、无继承证据。 |
| 1 | CSV 保序入库 | 图形路径按设计拒绝 OUT 后的 ANI，保序路径又把原生已验证的 $MOV 字面量误当作普通字操作数拒绝。仅对有原生存储形态证据的保序读入接收文本；宽度仍依赖项目代码页。 |

GX3 阶段 1 的两项行声明测试在只有第一条梯级时已经写入 X1、Y1 的设备注释。检查器为这两个尚未引用的点各报告一条 commented_io_unused 信息提示。用例现在精确比对提示的设备、级别和数量，再追加第二条梯级，核对提示消失以及原生编译、冷读、注释和行声明均保持。阶段 1 的五项原生用例逐项执行，包括 FB/FUN 默认离线编译回退用例、两项离线编辑冷读用例和两项行声明用例。


## 全量补修批次 3

### GX Works2 可见桌面编译

GX Works2 1.635.0.1 在可见窗口中打开、重编译并保存了三份 B 组工程。FX3U 的 LIMITATION 限幅、Q03UDV 的三路 MUX，以及 FX3U 的三电机复用均为 0 错误、0 警告。每份在另一个进程重开，整文件字节一致。L02 的新增 FBD 例程以 X0 触点许可官方 MOV，将有符号 INT 数据从 D10 传到 D12，同样通过原生编译和独立冷读。

| 三电机场景 | 原首轮结果 | 模型自修复轮数 | 是否人工干预 | 最终结果 |
| --- | --- | ---: | --- | --- |
| B 组原运行 | 未连通图形在保存时分块，输出网络排在定时 BOOL 写入之前，Y0–Y2 的复用路径检查拒绝 | 2 | 人工写了两次修复提示，模型重生成候选 | 第二次修复后通过 |
| 本批 stdio MCP 复跑 | 首次候选一次通过，三条可见路径均连接各自的 FB、TON、外部 X6 与输出 | 0 | 无候选或提示词人工修改 | 可见编译 0 错误、0 警告，独立冷读整文件一致 |

生成契约现在优先引导每台设备用一条连通网络表达上述路径。使用具名 BOOL 跨网络时，唯一写入先于读取和物理输出。新增网络省略 source_block。现有复用验收继续校验独立实例和保护、定时、输出路径。

Q03UDV 的原随附空白文件可复现“操作历史参数”提示。随附模板更换为原生新建的空白工程，重新从模板入口取出后打开，无该提示。Windows 文件选择器属于预期交互。冷读关闭仍会出现 GX Works2 的保存询问。驱动核对本次回读和当前工作副本的字节后，对已确认属于该工程的询问选择不保存。退出后工作副本字节保持，强制退出次数为 0。

### GX Works3 条件除法画布

FX5UJ 和 R04ENCPU 的原画布几何相同。除数同时接比较和条件除法。它到 DIV_E.IN2 的跨列支路在 (31, 18) 穿过零值到 NE.IN2 的连线，在 (52, 22) 穿过分子到 DIV_E.IN1 的连线。

默认布局含交叉时，允许跨列供值的输入节点向前留出一列，并在布线比较中尝试画布下方的通道。只有交叉数减少才采用新几何。两款 CPU 的首次与增量原生编译均为 0 / 0 / 0，独立冷重开一致。首次画布交叉数从 2 降到 0，碰撞为 0，保留一条下方绕行线。增量均保留 22 个旧节点的 XML 原字节和 20 条旧连线。
