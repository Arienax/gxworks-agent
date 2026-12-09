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
| `gx3.writer.validate_fbddb_edits(source, result, *, adapter, output_path, timeout)` | 用 GX Works3 1.128.0.1 按程序检查重编译，再在独立进程冷重开。比较目标 XML、所有源数据库和类型声明，编译、警告、检查警告及冷读条件全部满足后发布。调用方可传入 `GxWorks3Adapter()`。 |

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

FX5U 和 R04CPU 的目录各提供 24 个精确块接口。目录与布局、计划器和画布写入复用同一 CPU/版本形态记录。阶段 4 新增以下标准库形态，均无 EN/ENO。定时器、计数器和边沿检测器需要各自的局部实例。数值端口的 `INT` 表示有符号 16 位整数。

| 组别 | 新增块 | 输入 | 输出 |
| --- | --- | --- | --- |
| 脉冲定时 | `TP` | `IN: BOOL`、`PT: TIME` | `Q: BOOL`、`ET: TIME` |
| 减计数 | `CTD` | `CD, LD: BOOL`、`PV: INT` | `Q: BOOL`、`CV: INT` |
| 增减计数 | `CTUD` | `CU, CD, R, LD: BOOL`、`PV: INT` | `QU, QD: BOOL`、`CV: INT` |
| 边沿 | `R_TRIG`、`F_TRIG` | `CLK: BOOL` | `Q: BOOL` |
| 比较 | `EQ`、`NE`、`GT`、`LE`、`LT` | `IN1, IN2: INT` | 与块同名的 `BOOL` 返回引脚 |
| 运算、极值 | `ADD`、`SUB`、`MUL`、`DIV`、`MAX`、`MIN` | `IN1, IN2: INT` | 与块同名的 `INT` 返回引脚 |
| 多路选择 | `MUX` | `K, IN0 … IN27: INT`，按路数取连续数据引脚 | `MUX: INT` |

`MUX` 支持 2–28 路。标准库的 `K=0` 选择 `IN0`，末路索引为数据路数减 1。省略候选块的 `input_count` 使用两路。目录的 `input_variants` 给出可选路数和默认引脚之后的追加引脚。 自动布局按每列的连线数为密集引脚预留竖直布线空间。

`get_gx3_fbd_context` 按下降沿减计数、单脉冲、方向比较、区间判断、算术与多路选值等工艺意图排列接口。Lint 校验所选路数、具名引脚和数据类型，在裸字误接 BOOL/TIME 以及显式字类型冲突时定位原连线并给出修复办法。GX Works3 能按部分数值引脚推导裸字类型，适用的寄存器连接可继续使用。

GX Works3 `1.128.0.1` 上，FX5U 与 R04CPU 的 17 个新增块均完成原生全编译与独立冷重开，编译错误、警告和检查警告均为 0。两种 CPU 的 `MUX` 逐个验证了 2 至 28 路。安装库的标准 `MUX` 实现从索引 0 开始比较。两种 CPU 的目录与计划器双向差集均为空。上述 17 个候选块无排除项。

### 原生场景与证据

自然语言场景由 `cn:deepseek-v4.1-flash` 经 stdio MCP 调用 `get_gx3_fbd_context` 和 `author_gx3_fbd`。每个最终候选均在 GX Works3 `1.128.0.1` 重编译、保存并由独立进程冷读。SVG 的四项计数依次为交叉、底部折返、节点碰撞和文字碰撞。

| 场景 | CPU | 节点 / 连线 | 原生错误 / 警告 / 检查警告 | 冷读 | SVG |
| --- | --- | ---: | ---: | --- | ---: |
| 下降沿减计数到零后输出单脉冲 | FX5U | 26 / 22 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 四则线性换算和限幅 | R04CPU | 21 / 16 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 三路与四路配方选择和条件传送 | R04CPU | 29 / 25 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |
| 追加小于阈值判断网络 | FX5U | 31 / 25 | 0 / 0 / 0 | 一致 | 0 / 0 / 0 / 0 |

减计数场景的最终图先判断旧计数是否大于零，再判断本拍扣减后的值是否为零，并在装载时抑制脉冲。增量场景保留 27 个旧节点的 XML 字节、22 条旧连线和原文档扩展。独立离线 MUX 工程在两种 CPU 对应的 Simulator3 上均得到 `K=0 → IN0`、`K=1 → IN1`。

本机证据以 `native-summary.json`、`catalog-parity.json` 和 `phase4-scenarios.json` 为索引。原始工程、冷读 XML 和原生回执按项目保存在 `native/`，模型候选、MCP 回执和 SVG 随各场景保存。索引中的路径相对于本机证据目录。


### 阶段 4 回归

- 源码布局和架构约束共 230 项通过。
- GX3 与适配器常规套件 526 项通过、33 项跳过。28 路 MUX 的自动布局和写入回归包含连线无交叉及节点无碰撞检查。
- GX2 回归 2037 项通过、4 项跳过、42 项失败。在基准提交 `00cca44` 逐项复跑后，42 个失败用例全部复现，新增失败为 0。原始输出见 `pytest-gx2.txt` 和 `pytest-gx2-before.txt`。
