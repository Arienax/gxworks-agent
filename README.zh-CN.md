![GXWorks Agent](resources/assets/banner.png)

# GXWorks Agent

[English](README.md) · **简体中文** · [日本語](README.ja.md)

GXWorks Agent 是一套面向三菱 PLC 的工程工具链，可通过 MCP 接入任意模型，也可使用内置 Web 工作台处理 GX Works2 工程。它将按 CPU 组织的工程知识、确定性语义校验、版本化产物管理，与 GX Works2 / GX Works3 的离线和原生工程能力结合在一起。

[快速上手](#quick-start) · [能力概览](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [诊断与仿真](#diagnostics)

<a name="quick-start"></a>

## 快速上手

从[发布页](https://github.com/Arienax/gxworks-agent/releases/latest)下载 MCP 压缩包，在 Windows 10/11 x64 上完整解压。实际提供的文件以各版本发布页为准。若需要 Web 工作台而发布页未提供 Full 包，可[从源码运行](#source-setup)。两种构建均自带 Python 运行时，无需在系统中安装 Node.js。

| 发布包 | 适用场景 | 启动入口 |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | 接入 Codex、Claude Desktop、DeepSeek Harness 等 MCP 客户端 | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full 构建（如有提供） — 同时使用 Web 工作台与 MCP，共享运行知识与模板 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

在客户端中注册 stdio 服务器，命令填 `gxworks-agent-mcp.exe` 的完整路径，参数填 `--mode local`。以下 PowerShell 命令分别用于启动服务、自检运行环境和一键注册到 Codex：

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

默认使用短说明和直接工具名。客户端会把全部工具参数放进每次模型请求时，可加 `--tool-mode compact`，按需搜索操作、读取参数，分开调用只读与变更入口。已有延迟加载能力的客户端建议保留默认设置。[模式选择与实测对比](docs/mcp-discovery.md)

| 模式 | 说明 |
| --- | --- |
| `local` | 默认模式。独立的可写工程工作区；指定自定义目录时使用 `--mode local --workspace PATH`。 |
| `service` | 连接到正在运行的 Web 工作台，共享工程与审批流程。 |
| `standalone` | 通过 `--workspace PATH --project PROJECT_ID` 打开已保存的只读快照；单独传入 `--workspace` 也会进入此兼容模式。 |

三种模式对应的简写参数分别为 `--local`、`--service` 和 `--standalone`。在 `local` 模式下，可先用 `list_projects` 查看已有工程并通过 `select_project(project_id=...)` 切换，或直接调用 `create_project` 指定目标 CPU 与语言（GX Works2 新工程默认为 Ladder）。DeepSeek Harness 用户可搭配 [dsh-gxworks 插件](https://github.com/Arienax/dsh-gxworks)使用。

DeepSeek Harness 用户可安装 [dsh-gxworks npm 包](https://www.npmjs.com/package/dsh-gxworks)，其中包含 Windows x64 MCP 运行时和 GX Works3 适配器。首次解压时会尝试清理旧版运行时目录，仍在使用的目录可能保留。

<a name="web"></a>

### Web 工作台

运行 Full 包中的 `GXWorks-Agent-Launcher.exe` 并选择端口即可启动。如需使用 Direct 生成或 Design 审阅，在 **设置 → 模型 → 模型 API** 中配置模型；浏览工程、审阅差异和导出产物无需调用模型。

Full 包内置 `dsh-runtime/`，直接支持 Web 端 Ladder 的 Design、单方案分析、Direct 生成及后续修改，复用 Web 中保存的模型配置，无需安装 DSH Desktop、注册额外账号或安装系统 Node.js。ST、FBD、SFC 沿用各自模型流程。源码环境的准备方式见[贡献指南](CONTRIBUTING.md#development-environment)。

![Web 工作台截图，显示工程列表、新任务面板、FX3U 梯形图与软元件注释](resources/assets/web-workbench.png)

<a name="capabilities"></a>

## 能力概览

![GX Works2 和 GX Works3 的工程流程，以及 Simulator2 版本测试、实时观察和 Simulator3 场景测试](resources/assets/feature-architecture.png)

| 平台与 CPU | 离线读写与校验 | 原生工程 | 仿真与监控 |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · 可编程 FX / Q / L | Ladder、ST、FBD、SFC 的离线解析、编辑与校验 | Windows 界面支持显式 CSV 交换与可见编译。源码编辑与校验可离线完成。 | Simulator2 支持 Ladder 版本回归测试，可分步写入激励、检查期望值、回放轨迹，也可实时观察软元件 |
| GX Works3 `.gx3` · 21 款可编程非安全 iQ-F / iQ-R CPU | 基础梯级合成，LD、ST、Inline ST 读写与静态校验，自由画布 FBD/LD 离线读取和[按型号编辑](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入) | PLCopen XML 扩展 LD，支持 ST、结构体、标签和 POU，支持编译、保存和冷重开 | 21 款均支持本机 Simulator3 上电只读采样与多步激励，回报 I/O 覆盖率 |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

MCP 的 `local` 和 `service` 模式支持给候选保存、工程编辑和原生操作传入 `request_key`。断线后选回原工程，用 `get_operation_status` 和原标识找回提案、任务或保存版本。参见[GX2 与 GX3 请求恢复流程](docs/engineering-requests.md)。

通过 `engineering_delivery` 分别查看保存、编译、冷重开和行为验证结果。GX2 按版本选择 Simulator2 运行记录，GX3 可在编译成品上逐组执行 Simulator3 场景，修复后按原场景复测。参见[交付判定与复测示例](docs/engineering-delivery.md)。

<a name="offline-gxw"></a>

### 离线处理已有工程

工程解析、源码编辑、代码生成与语义分析均无需安装 GX Works2。离线编辑保留未知记录并逐个源码报告可修改范围。可以用兼容的 Ladder 和 FBD 模板离线新建工程。

Web 工作台统一 GXW 导入入口，支持混合语言 POU 切换和跨语言差异审阅。

1. **导入工程**：在 Web 对话区拖入 `.gxw` 或点击 **导入 GXW**；在 MCP `local` 模式下，先用 `inspect_gxw_project` 盘点结构，再用 `import_gxw_project` 导入（含多个普通 Program 时显式指定 `program`）。
2. **多 POU 协同编辑**：可在同一工程内自由切换 Ladder/FBD Program、ST FB 或 FUNCTION。MCP 使用 `read_gxw_source` 读取所选源码的编辑模型，并通过 `edit_gxw_project` 按 `version_id` 联合提交源码、声明与注释变更。
3. **审阅与保存**：按源码逐一审阅差异并保存新版本（`save_policy="draft"` 保留诊断继续编辑，`checked` 拦截新增错误），随后即可下载 `program.gxw` 继续后续工程。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 语言 | 典型 GXW 编辑能力 |
| --- | --- |
| Ladder | 修改指令、网络、操作数、标签及注释。按网络查看解码缺项，按实例查看 FB 引脚绑定。带标签的简单工程可用 `edit_gxw_project` 新建梯形图 FB 和多个 BOOL 接线实例 |
| ST | 编辑 Program、FB、FUNCTION 正文与声明，并在接口变更时检查受影响的调用方 |
| FBD | 编辑网络、对象、连线及 FB 实例。通过 `create_fbd_candidate` 离线新建带接口和正文的 ST FB（`create_st_fb`），或在已有工程注册空 FBD FB（`create_fb`） |
| SFC | 编辑受支持的流程图、步、转换、动作、子源码及工程注册信息 |

![GX Works2 的 GXW 四语言编辑示例，展示梯形图、ST 源码、FBD 网络和 SFC 流程图](resources/assets/feature-languages.png)

新建 Ladder 或 FBD 工程可使用兼容的离线模板。新建 ST 或 SFC 可先在 GX Works2 创建并导入保存的 GXW，也可先交付源码产物。[四语言工作流](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)

<a name="native-session"></a>

### 本地 GX Works2 集成

离线编辑、生成和校验无需安装 GX Works2。Windows 上可通过已授权的本机安装执行官方 CSV 导入导出，或用 CompileInspector 在可见工程中编译。原 GX Works2 无头内部 COM 和编辑器进程内存入口返回 CAPABILITY_UNSUPPORTED。

兼容性报告显示本机安装、签名、COM 注册与可用 Provider。MCP 提供同名工具。

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

[原生能力](docs/NATIVE-CAPABILITIES.md) · [接口来源](docs/INTERFACE-PROVENANCE.md) · [互操作原则](docs/INTEROPERABILITY.md)

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 提供专用 MCP 工具处理工程文件和 Simulator3。Web 常规建工程使用 GX Works2。离线盘点支持 7z 封装的 `.gx3`。原生操作需使用 Windows 和本机 GX Works3。Windows 发行包已内置 `PlcAi.GxWorks3Adapter.exe`。从源码运行时可使用[适配器构建脚本](tools/build_gxworks3_adapter.ps1)，或用 `GXWORKS3_ADAPTER_EXE` 指定适配器。

GX Works3 COM 使用本机注册的 TypeLib，第三方集成授权尚未确认。详见 [GX Works3 接口来源](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)。

**型号范围。** GX Works3 工程工具支持 **21 款可编程非安全 CPU** 的 LD、ST 编写、编译、保存、冷重开和 Simulator3 仿真。iQ-F 共 4 款（FX5S、FX5U、FX5UC、FX5UJ），其中 FX5UC 使用 FX5U 新建菜单，保存及在线识别均为 FX5U。iQ-R 共 17 款（8 款标准型、5 款内置以太网型、4 款过程控制型）。[完整型号与工作流](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

**版本与实测。** LD 和声明导入、FBD/LD 编写、ST 活编辑均可在未实测的 GX Works3 版本上尝试。`GXW3.exe` 文件版本为 `1.128.0.1` 时，原生验证覆盖上述 21 款 CPU。在 `1.130.0.1` 上，FX5U 和 R04CPU 也通过了 LD 编译、冷重开和 Simulator3 仿真验证。[导入与验证详情](docs/NATIVE-CAPABILITIES.md#gx-works3-ladder-and-declaration-imports)

1. **盘点与静态检查。** 用 `inspect_gx3_project(include_declarations=true)` 和 `read_gx3_source` 查看程序、标签和结构体字段。用 `trace_gx3_device` 追踪软元件。`lint_gx3_project` 包含 6 条工控安全 lint，检查分支联锁不对称、模式联锁仅约束启动、无保护复位、同一扫描内状态级联、字对重叠及未使用的 I/O，同时报告写入冲突和扫描顺序问题。
2. **校验与编写 LD。** `validate_gx3_ladder` 按 CPU 预检并返回 `write_path`。基础梯级使用离线网格合成，全指令编写路径通过原生 PLCopen XML `bodyMLD` 支持扩展形式，包括浮点及字符串比较、中断指针、多分支子条件、新建 Inline ST，以及 LD 调用已声明的 FB 实例与自定义函数（`fb_call`、`fun_call`）。具体指令和操作数取决于 CPU 及工程配置。
3. **编辑程序与声明。** 在 `local` 模式用 `create_gx3_project(initial_rungs=...)` 新建梯级，或用 `edit_gx3_project` 替换、追加 LD 梯级，编辑 ST 和已有 Inline ST，并写入结构体、全局与局部标签、ST Program、FB 与 Function。梯级注释保存为 LD 行声明，软元件注释写入原生注释表。FB 定义可在声明实例前编译。下载文件的验证结果单独查看 `pou_download`。
4. **迁移与编译。** `validate_gx3_st` 检查 ST 与 Inline ST，传入 `source_plc_model` 可获取 FX3 → FX5、Q/L → iQ-R 的迁移诊断。在 `local` 模式下，`compile_gx3_project` 使用隔离副本编译，默认执行程序检查，并冷重开。传入新的 `.gx3` 绝对路径作为 `save_output_path` 可保存成品。设置 `export_xml=true` 可同时导出工程 XML。

   给保存成品的请求加上 `request_key`，可在断线后用 `get_gx3_compile_status` 找回回执。此时本机会保留输入工程副本。参见[编译请求与重连](docs/gx3-compile-requests.md)。

5. **编写自由画布 FBD/LD。** 本机 MCP 流程预检符号候选、自动布局新网络，增量编辑时保留未改区域的 XML。工程经原生编译和独立冷重开后交付。

   `author_gx3_fbd` 按 CPU 型号选择自由画布 FBD/LD 块目录。FX5U 和 R04CPU 各有 45 个已验证的标准库块名，覆盖 EN/ENO 形态、DINT/REAL 重载和类型转换。FX5UJ 和 R04ENCPU 各有 6 个已验证的块名。该工具会拒绝其余 17 款 CPU 的写入请求。已有工程仍可离线读取。

   1.130.0.1 的原生验证覆盖 8 个新建工程、278 个块用法，均通过编译和独立冷重开。本次直接调用编写接口，未在虚拟机中单独验证 MCP stdio 调用或增量编辑。

   在归属唯一且已登记的局部或全局标签组内，可纯离线追加受支持的标量标签。首次登记标签组、新建自定义 ST FB 定义及声明实例（包括 W4 双实例）涉及 `_Project.txc` 专有段，仍需本机适配器登记。FX5U 和 R04CPU 的 `MUX` 已实证 2–28 路且从 0 编址，`K=0` 选择 `IN0`。`MUX_E` 仅准入已实证的默认两路形态。[FBD/LD 型号矩阵与实测](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)

**已知边界。** 8 款 SFCPU/PSFCPU 安全 CPU 可新建受保护空工程，后续编辑、编译与测试须使用 GX Works3 GUI。3 款远程头站（RJ72GF15-T2 的标准、SR、LR 型）仅支持参数工程。CPU 和模块参数只读。暂不支持无头 SFC 合成。FBD/LD 空工程按本机 CPU 菜单新建。

![GXW 版本审阅与 Simulator2 测试，以及 GX3 编译与 Simulator3 场景测试](resources/assets/feature-workflow.png)

<a name="diagnostics"></a>

## 离线通信与电子凸轮

本地 MCP 的 `audit_plc_communication` 检查 GXW 与 GX3 工程间 IP 冲突，审计 G2-2 实证的通用 CC-Link 刷新区，并读取已测 FX3U CH1 配置。`rewrite_plc_ethernet` 输出新文件，支持已配置 MC TCP 槽位的 Q03UDV IP 和端口改写，以及七处显式 IP 一致的 FX5U 同步改写。

用 [`create_gx3_cam_project` 生成 RD77GF4 GX3，或用 `create_pcw_project` 生成 QD77MS2/4/16 PCW](docs/pcw-creation.md)。两者都能从空白模板创建多张凸轮，也能在工程副本中追加新编号。可直接输入坐标、导入 101 型 CSV 或从锚点按约束求解，并同时设置轴参数。

[配置 Simple Motion 凸轮工程](docs/motion-project.md)时，可以在创建请求中传入 `motion`，也可以用 `inspect_motion_project` 读取已有文件，再用 `configure_motion_project` 另存修改。两端都能导入同型号驱动配置，设置标记检测、定位和块启动，并把输出轴绑定到凸轮。

`diagnose_cam_curve` 读取 QD77MS 和 RD77GF4 的 101 型坐标 CSV、QD77MS2/4/16 PCW 和 RD77GF4 GX3。`adjust_cam_curve` 可输出新 CSV，或替换 PCW、GX3 副本内的坐标凸轮。锚点和同步段允许时，用 `point_count` 指定精确总点数。`rewrite_pcw_axis_parameters` 和 `rewrite_gx3_axis_parameters` 可修改轴的电子齿轮参数及速度上限。[已验证的布局与原生检查](docs/NATIVE-CAPABILITIES.md#offline-communication-and-coordinate-cams)

[追剪凸轮算例](docs/flying-shear-sampling.md)演示如何通过 MCP 或 Python 在给定候选坐标和运动约束下求最少点数。`adjust_cam_curve` 支持 `output_policy="preview"` 预览，提供限值后默认通过检查才写文件。

## 诊断与仿真

| 场景 | 能力说明 |
| --- | --- |
| GX Works2 快照与 CSV | `list_gxworks2_sessions` 发现已打开窗口、`read_gxworks2_snapshot` 读取只读快照；`inspect_gxworks2_csv_files` 按指定 CPU 读取导出的程序与注释 CSV。两条路径均无需先选 Agent 工程即可返回 `source_ref`。 |
| 活动窗口编辑 | `--mode local` 支持 GX Works2 ST、简单 LD 和 GX Works3 ST。经回读确认的修改留在活动编辑器内，等待保存。[写入范围与实测边界](docs/NATIVE-CAPABILITIES.md#active-window-editing) |
| GX Works2 原生源码诊断 | 用 CompileInspector 获取已绑定可见工程的编译结果。旧后台地址分配、代码对比和位置查询返回 CAPABILITY_UNSUPPORTED。 |
| Simulator2 自动化测试 | 在 Web 工作台为当前启用的 Ladder 版本编写或生成测试计划。获批后，工作台导入该版本的程序和注释，启动 Simulator2，按步骤写入允许的激励值、等待并读取响应，检查断言和跨步骤约束。结果与轨迹按版本保存，可在时间轴回放。 |
| Simulator2 本地 MCP 读写与测试 | 在 GX Works2 中启动仿真，用 `connect_simulator` 获取 `target_ref`。在 `--mode local` 下用 `write_simulator_devices` 写入并回读，或用 `run_simulator_scenario` 按步骤写入、等待、采样和断言。可直接传 `steps`，也可执行 `prepare_simulator_scenario` 生成的计划。[调用示例与网关更新](simulator_gateway/README.md#local-mcp) |
| Simulator2 计划与实时观察 | `prepare_simulator_scenario` 只生成计划。用 `read_simulator_devices` 读取当前值，或用 `start_simulator_trace` 只读采样。执行测试后保留仿真连接和最后的状态，运行中的程序可能在下一次扫描改写软元件。 |
| Simulator3 上电只读采样 | `read_gx3_simulator_devices` 对全部 21 款 CPU 的已编译隔离副本上电采样。单次 1–64 个不同地址，D 为无符号 16 位字，M/Y/SM 为位。检查 `simulation.stopped` 和 `native_diagnostic`。 |
| Simulator3 多步激励 | 在 `local` 模式用 `run_gx3_simulator_scenario` 对全部 21 款 CPU 的隔离副本执行 1–32 步激励、等待、读数和断言。`coverage` 回执报告程序 X 输入激励与 Y 输出观测的覆盖情况。 |
| Web 实机监控 | FX3U 和 FX5U 可通过 MX Component 与已配置的逻辑站只读采样。操作员授权绑定工程版本、地址范围与有效期。 |

Simulator2 执行测试时按目标 CPU 校验可写软元件和数值范围。`run_gx3_simulator_scenario` 每次写入 Simulator3 前，都会核对会话归属、仿真激活状态和在线模拟器的 CPU 型号。仿真结论适用于实际执行的用例，现场 I/O、硬件时序及脉冲波形需单独验证。

![GX Works2 与 GX Works3 的工程编辑、请求恢复和仿真测试入口](resources/assets/feature-functions.png)

<a name="source-setup"></a>

## 从源码运行与安装资源

源码开发推荐使用 Python **3.13**（CI 固定 **3.13.14**），Web 前端需要 Node.js **22.14+** 与 npm；构建 Windows 启动器或 x86 原生适配器需要位于 `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe` 的 **.NET Framework 4.0 C# 编译器**。详见[贡献指南](CONTRIBUTING.md#development-environment)与[依赖环境](requirements/README.md)。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe
```

若仅从源码运行 MCP，可在 `.venv-mcp` 中安装 [requirements/mcp.txt](requirements/mcp.txt) 并直接启动（无需 Node.js）：

```powershell
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

开发 MCP 工具时，在客户端启动参数中追加 `--dev` 即可启用[源码热重载](docs/mcp-development.md)。保存修改后，客户端保持连接，当前工程和固定版本随新进程继续使用。直接模式和精简模式都可用。

- 公开源码与可执行包内置基础指令规格和原生工程模板。官方手册定位与读页使用下方所述的内置目录。[源码发布规则](publication/README.md)
- 构建 Full 包还需通过 `--dsh-source` 或 `GXWORKS_DSH_SOURCE` 提供 DeepSeek Harness 运行时。[发布构建器](scripts/build_release.py)

<a name="rag"></a>

## 参考资料与许可

内置 **89 本三菱官方手册目录元数据**，提供 `dl.mitsubishielectric.com` 官方 PDF 直链，不含厂商 PDF 原文与离线正文索引。`search_plc_manual` 使用目录元数据 BM25、中英术语及跨代桥接返回章节和 PDF 页码。`read_official_manual_pages` 使用内置 `pypdfium2`，按需下载并本地缓存官方 PDF，按指定页提取正文或渲染 PNG。已缓存的 PDF 可离线读页。[官方手册定位流程](skills/gxworks-mcp-router/SKILL.md#官方手册定位与生成上下文) · [MCP 工具目录](skills/gxworks-mcp-router/references/tool-catalog.md)

![官方手册定位与按页读取流程，展示内置目录和官方 PDF 本地缓存](resources/assets/feature-rag.png)

如需按规格文档驱动生成，先读取 `get_project_spec`，将 `draft_revision` 作为 `expected_revision` 连同 `changes` 提交给 `update_project_spec`；向用户展示更新差异并获明确同意后，再以当前 `expected_revision` 和 `user_confirmed=true` 调用 `confirm_project_spec`。详见[规格工作流](skills/gxworks-mcp-router/references/workflows.md#规格文档)。

设备投运前，请务必结合实际 CPU、接线、运行模式与机械行程复核生成逻辑，并在对应 GX 编辑器中检查目标工程后再通过厂商软件写入。急停、安全联锁与超程保护必须由独立硬件安全回路或安全系统实现。

原作者为 [Arienax](https://github.com/Arienax)。项目采用 [AGPL-3.0-only](LICENSE)，明确标注的材料适用[第 7 条附加条款](ADDITIONAL-TERMS.md)。详见[许可范围](LICENSE-SCOPE.md)、[第三方权利声明](THIRD_PARTY_NOTICES.md)及[署名声明](NOTICE)。[贡献指南](CONTRIBUTING.md) · [问题反馈](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ 请我喝咖啡

如果 GXWorks Agent 帮你省了时间，欢迎通过[爱发电](https://ifdian.net/a/arienax)或用微信扫描下方赞赏码，请我喝杯咖啡。谢谢你的支持！

<img src="resources/assets/wechat-reward.jpg" width="320" alt="微信赞赏码">

## 商业授权

遵守 AGPL 及适用附加条款即可商用，无需另行授权。如需洽谈其他许可条件，例如闭源再分发或 OEM 集成，请联系 Arienax [Arienax1226@gmail.com](mailto:Arienax1226@gmail.com)。
