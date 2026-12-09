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

本机资料目录为 `D:\gxworks-agent-private\research\gx3\fbd-canvas-phase1-20261209`。各 `<CPU>/S<n>/` 下的对应文件如下。

| 用途 | 文件 |
| --- | --- |
| 原始工程、SQLite 和 XML | `source.gx3`、`FBDDB.sqlite`、`worksheet.xml`（S1–S4）、`native-export.xml` |
| 字段和关联文件变化 | `pre-change-fbddb.json`、`records.json`、`from-previous.json`、`labels.json`、`compiled-mil.json`、`compiled-steps.json` |
| JSON、SVG 和逐图比较 | `diagnostics/`、`native-diagnostic-comparison.json`。资料目录根部的 `compare_diagnostics.py` 可重跑比较。 |
| 原生回执及重新编译工程 | `roundtrip.json`、`roundtrip-compile.ndjson`、`roundtrip-cold.ndjson`、`roundtrip-compiled.gx3` |

资料目录根部的 `roundtrip-summary.json` 汇集 8 份工程的编译进程 ID、冷重开进程 ID、诊断计数与二次读回结果。

## 阶段 2 接口设计

1. `plan_fbddb_edits(project, member, worksheet_id, edits)` 返回基于该 worksheet 的变更计划。节点以画布和 `localId` 定位，引脚以方向、名称和原生参数 ID 定位。连接操作显式提交端点与折点。新增 worksheet 使用独立的创建操作，由写器按已验证的 ID 规则分配标识。
2. `apply_fbddb_edits(project, plan)` 检查源 worksheet 与计划读入时一致，校验端点及悬空引用，再一次写入所选记录。对同一变更同时涉及的标签、实例和 POU 绑定建立单次事务。复制其他成员并将受影响的编译状态标记为待验证。
3. `validate_fbddb_edits(source, result)` 对候选调用现有原生编译与冷重开，比较节点、引脚、路由、标签和未编辑 POU，再交付候选工程。首批操作覆盖 FX5U/R04CPU 已建立原生样本的增量修改。新对象或关联字段经原生增量样本核实后再开放。
