![GXWorks Agent](resources/assets/banner.png)

# GXWorks Agent

[English](README.md) · **简体中文** · [日本語](README.ja.md)

GXWorks Agent 是一套面向三菱 PLC 的工程工具链，可通过 MCP 接入任意模型，也可使用内置 Web 工作台处理 GX Works2 工程。它将按 CPU 组织的工程知识、确定性语义校验、版本化产物管理，与 GX Works2 / GX Works3 的离线和原生工程能力结合在一起。

[快速上手](#quick-start) · [能力概览](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [诊断与仿真](#diagnostics)

<a name="quick-start"></a>

## 快速上手

下载 Windows 10/11 x64 发布包并完整解压。两款可执行包均自带 Python 运行时，无需额外安装 Node.js。[下载发布包](https://github.com/Arienax/gxworks-agent/releases/latest)

| 发布包 | 适用场景 | 启动入口 |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | 接入 Codex、Claude Desktop、DeepSeek Harness 等 MCP 客户端 | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | 同时使用 Web 工作台与 MCP，共享运行知识与模板 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

在客户端中注册 stdio 服务器，命令填 `gxworks-agent-mcp.exe` 的完整路径，参数填 `--mode local`。以下 PowerShell 命令分别用于启动服务、自检运行环境和一键注册到 Codex：

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

| 模式 | 说明 |
| --- | --- |
| `local` | 默认模式。独立的可写工程工作区；指定自定义目录时使用 `--mode local --workspace PATH`。 |
| `service` | 连接到正在运行的 Web 工作台，共享工程与审批流程。 |
| `standalone` | 通过 `--workspace PATH --project PROJECT_ID` 打开已保存的只读快照；单独传入 `--workspace` 也会进入此兼容模式。 |

三种模式对应的简写参数分别为 `--local`、`--service` 和 `--standalone`。在 `local` 模式下，可先用 `list_projects` 查看已有工程并通过 `select_project(project_id=...)` 切换，或直接调用 `create_project` 指定目标 CPU 与语言（GX Works2 新工程默认为 Ladder）。DeepSeek Harness 用户可搭配 [dsh-gxworks 插件](https://github.com/Arienax/dsh-gxworks)使用。

DeepSeek Harness 可安装单一独立 npm 包 `dsh-gxworks@0.5.0`（约 43 MB），内置 Windows x64 MCP 运行时及 GX Works3 适配器。首次解压时自动尝试清理旧版本的本地运行时目录。仍在使用的目录可能保留。

<a name="web"></a>

### Web 工作台

运行 Full 包中的 `GXWorks-Agent-Launcher.exe` 并选择端口即可启动。如需使用 Direct 生成或 Design 审阅，在 **设置 → 模型 → 模型 API** 中配置模型；浏览工程、审阅差异和导出产物无需调用模型。

Full 包内置 `dsh-runtime/`，直接支持 Web 端 Ladder 的 Design、单方案分析、Direct 生成及后续修改，复用 Web 中保存的模型配置，无需安装 DSH Desktop、注册额外账号或安装系统 Node.js。ST、FBD、SFC 沿用各自模型流程。源码环境的准备方式见[贡献指南](CONTRIBUTING.md#development-environment)。

![Web 工作台截图，显示工程列表、新任务面板、FX3U 梯形图与软元件注释](resources/assets/web-workbench.png)

<a name="capabilities"></a>

## 能力概览

![GXWorks Agent 架构：MCP 与 Web 入口、GX Works2 和 GX Works3 工程链路及对应的模拟器](resources/assets/feature-architecture.png)

| 平台与 CPU | 离线读写与校验 | 原生工程 | 仿真与监控 |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · 可编程 FX / Q / L | Ladder、ST、FBD、SFC 的离线解析、编辑与校验 | 本地集成面向 GX Works2 `1.576A+`。持续可见的 ST/FBD 会话面向 `1.635M` 桌面。 | Ladder 版本测试与已登记 CPU 的 Simulator2 只读波形 |
| GX Works3 `.gx3` · 21 款可编程非安全 iQ-F / iQ-R CPU | 基础梯级合成，LD、ST、Inline ST 读取与编辑，FBD 局部连线读取和静态校验 | PLCopen XML 扩展 LD，支持 ST、结构体、标签和 POU，支持编译、保存和冷重开 | 21 款均支持本机 Simulator3 上电只读采样与多步激励，回报 I/O 覆盖率 |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

<a name="offline-gxw"></a>

### 离线处理已有工程

工程解析、源码编辑、代码生成与语义分析均无需安装 GX Works2。离线编辑会自动保留文件中的未知记录，并逐个源码报告可执行的修改范围；新建原生 `.gxw` 工程则需要兼容的本机安装。

Web 工作台统一 GXW 导入入口，支持混合语言 POU 切换和跨语言差异审阅。

1. **导入工程**：在 Web 对话区拖入 `.gxw` 或点击 **导入 GXW**；在 MCP `local` 模式下，先用 `inspect_gxw_project` 盘点结构，再用 `import_gxw_project` 导入（含多个普通 Program 时显式指定 `program`）。
2. **多 POU 协同编辑**：可在同一工程内自由切换 Ladder/FBD Program、ST FB 或 FUNCTION。MCP 使用 `read_gxw_source` 读取所选源码的编辑模型，并通过 `edit_gxw_project` 按 `version_id` 联合提交源码、声明与注释变更。
3. **审阅与保存**：按源码逐一审阅差异并保存新版本（`save_policy="draft"` 保留诊断继续编辑，`checked` 拦截新增错误），随后即可下载 `program.gxw` 继续后续工程。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 语言 | 典型 GXW 编辑能力 |
| --- | --- |
| Ladder | 修改已有指令与网络、操作数、标签及注释 |
| ST | 编辑 Program、FB、FUNCTION 正文与声明，并在接口变更时检查受影响的调用方 |
| FBD | 编辑网络、对象、连线及已有 FB 实例；通过 `create_fbd_candidate` 的 `operation="create_st_fb"` 新建 ST FB，或用 `operation="import_library"` 迁移受支持的 ST 库实现（不含 FBD 库正文） |
| SFC | 编辑受支持的流程图、步、转换、动作、子源码及工程注册信息 |

![GX Works2 的 GXW 四语言编辑示例，展示梯形图、ST 源码、FBD 网络和 SFC 流程图](resources/assets/feature-languages.png)

新建 `.gxw` 工程时，Ladder 与 SFC 默认使用简单工程，ST 与 FBD 默认使用结构化工程。具体菜单组合随 CPU 而定：FX1 提供简单 Ladder/SFC；其余可编程 FX 提供结构化 ST/FBD；Q/L 在项目类型允许时同时支持简单 ST 与结构化 Ladder（纯参数型目标不提供程序编辑）。详见[四语言工作流](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)。

<a name="native-session"></a>

### 本地 GX Works2 集成

离线解析、编辑、代码生成和校验无需安装 GX Works2。本地新建 `.gxw`、编译、程序检查和保存面向 **GX Works2 1.576A 及之后版本（`1.576A+`）**，已在 **1.576A**、**1.615R** 和 **1.635M** 实测这些流程。持续可见的 ST/FBD 会话目前面向 **1.635M** 的 Windows 交互桌面。

三层本地 ABI 自动适配分别识别工作区 COM 契约、编译与诊断接口、可见编辑器绑定。高级诊断还可能需要用本机工程验证。实际可用功能以所选安装的检测结果为准。

在 `1.635.0.1` 上，已验证 57 个可编程菜单（Q 42、L 5、FX 10，共 69 个具体型号）的 **226** 个默认合法 CPU/语言组合，覆盖工程新建、编写和编辑、编译、程序检查、保存与冷重开。[发布记录](CHANGELOG.md)

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2' --verify-project 'D:\Projects\Sample.gxw'
```

MCP 提供同名工具。用 `inspect_native_environment` 检测本机环境，可选填 `installation`。用 `configure_native_environment` 配置本机环境，还可选填 `verify_project`。

当候选版本符合条件且本机具备兼容原生路径时，交付流程会自动尝试原生编译、公开程序检查、保存与冷重开，可按 `compilation.acceptance`（或版本 `gx_compile`）、`public_check`、`native_save` 与 `cold_reopen` 四项分别核对结果：仅产生提示性公开检查结果时仍可交付离线 `.gxw`（原生保存与冷重开标记为 `not_run`）；编译失败时保留带诊断的候选供下载，不影响当前有效版本；无原生新建路径时自动回退交付 Ladder CSV、ST 文本与标签，或 FBD/SFC 结构化候选。

`compile_project` 用于构建 Core 产物，`validate_project(native=true)` 仅在隔离副本上校验已保存 `.gxw` 而不改写原版本。如需对已有版本显式执行后台编译、保存与冷重开并交付新版本，可向 `execute_native_engineering` 传入：

```json
{
  "plan": {
    "schema_version": 1,
    "mode": "background",
    "commands": [
      {"operation": "compile"},
      {"operation": "save"},
      {"operation": "reopen"}
    ]
  }
}
```

持续可见会话使用 `plan.mode="live"`、`plan.schema_version=1` 与 `plan.commands`，通过 `plan.session_action`（`start` / `continue` / `end` / `rebind`）和 `plan.session_id` 管理会话生命周期，节奏与修订控制放在 `plan.controls`，并用 `get_native_engineering_session` 查询当前状态与修订号。详见[后台编译与持续可见编辑](skills/gxworks-mcp-router/references/workflows.md#gxw-后台编译与持续可见编辑)。

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 使用独立的 MCP 文件工作流，占 `local` 模式 68 个 MCP 工具中的 11 个。Web 常规建工程使用 GX Works2。离线盘点支持 7z 封装的 `.gx3`。原生操作需使用 Windows 和本机 GX Works3。Windows 发行包已内置 `PlcAi.GxWorks3Adapter.exe`。从源码运行时可使用[适配器构建脚本](tools/build_gxworks3_adapter.ps1)，或用 `GXWORKS3_ADAPTER_EXE` 指定适配器。

**型号范围。** GX Works3 `1.128.0.1` 下，**21 款可编程非安全 CPU** 支持编写、编译、冷重开与 Simulator3 仿真。iQ-F 共 4 款（FX5S、FX5U、FX5UC、FX5UJ），其中 FX5UC 使用 FX5U 新建菜单，保存及在线识别均为 FX5U。iQ-R 共 17 款（8 款标准型、5 款内置以太网型、4 款过程控制型）。[完整型号与工作流](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

1. **盘点与静态检查。** 用 `inspect_gx3_project(include_declarations=true)` 和 `read_gx3_source` 查看程序、标签和结构体字段。用 `trace_gx3_device` 追踪软元件。`lint_gx3_project` 包含 6 条工控安全 lint，检查分支联锁不对称、模式联锁仅约束启动、无保护复位、同一扫描内状态级联、字对重叠及未使用的 I/O，同时报告写入冲突和扫描顺序问题。
2. **校验与编写 LD。** `validate_gx3_ladder` 按 CPU 预检并返回 `write_path`。基础梯级使用离线网格合成，全指令编写路径通过原生 PLCopen XML `bodyMLD` 支持扩展形式，包括浮点及字符串比较、中断指针、多分支子条件、新建 Inline ST，以及 LD 调用已声明的 FB 实例与自定义函数（`fb_call`、`fun_call`）。具体指令和操作数取决于 CPU 及工程配置。
3. **编辑程序与声明。** 在 `local` 模式用 `create_gx3_project(initial_rungs=...)` 新建梯级，或用 `edit_gx3_project` 替换、追加 LD 梯级，编辑 ST 和已有 Inline ST，并写入结构体、全局与局部标签、ST Program、FB 与 Function。梯级注释保存为 LD 行声明，软元件注释写入原生注释表。新增 FB/FUN 需在编译前由扫描程序调用。
4. **迁移与编译。** `validate_gx3_st` 检查 ST 与 Inline ST，传入 `source_plc_model` 可获取 FX3 → FX5、Q/L → iQ-R 的迁移诊断。在 `local` 模式下，`compile_gx3_project` 使用隔离副本编译，默认执行程序检查，并冷重开。传入新的 `.gx3` 绝对路径作为 `save_output_path` 可保存成品。设置 `export_xml=true` 可同时导出工程 XML。

**已知边界。** 8 款 SFCPU/PSFCPU 安全 CPU 可新建受保护空工程，后续编辑、编译与测试须使用 GX Works3 GUI。3 款远程头站（RJ72GF15-T2 的标准、SR、LR 型）仅支持参数工程。CPU 和模块参数只读。暂不支持无头 SFC 合成或通用 FBD 图形合成，FBD 可读取局部连线，FBD/LD 空工程按本机 CPU 菜单新建。

![GXW 版本审阅与可选本地编译，以及 GX3 的盘点、编辑、编译和 Simulator3 场景仿真](resources/assets/feature-workflow.png)

<a name="diagnostics"></a>

## 诊断与仿真

| 场景 | 能力说明 |
| --- | --- |
| GX Works2 快照与 CSV | `list_gxworks2_sessions` 发现已打开窗口、`read_gxworks2_snapshot` 读取只读快照；`inspect_gxworks2_csv_files` 按指定 CPU 读取导出的程序与注释 CSV。两条路径均无需先选 Agent 工程即可返回 `source_ref`。 |
| GX Works2 原生源码诊断 | `read_native_device_assignments` 查询编译器分配的软元件地址；`compare_native_compiled_code` 对比已保存代码与重新编译结果；`locate_native_code_steps` 将步号映射回源码位置（歧义位置保持 `unresolved`）。 |
| Ladder 版本测试 | 在配置的仿真后端上执行版本绑定的测试计划、激励与断言。 |
| Simulator2 实时波形 | 通过 `connect_simulator` 与 `start_simulator_trace` 从已运行目标只读采样，并在内置时间轴查看器中展示（场景输入仅作计划参考，采样全程只读）。 |
| Simulator3 上电只读采样 | `read_gx3_simulator_devices` 对全部 21 款 CPU 的已编译隔离副本上电采样。单次 1–64 个不同地址，D 为无符号 16 位字，M/Y/SM 为位。检查 `simulation.stopped` 和 `native_diagnostic`。 |
| Simulator3 多步激励 | 在 `local` 模式用 `run_gx3_simulator_scenario` 对全部 21 款 CPU 的隔离副本执行 1–32 步激励、等待、读数和断言。`coverage` 回执报告程序 X 输入激励与 Y 输出观测的覆盖情况。 |
| Web 实机监控 | FX3U 和 FX5U 可通过 MX Component 与已配置的逻辑站只读采样。操作员授权绑定工程版本、地址范围与有效期。 |

场景写入仅限本机 Simulator3。每次写入前执行三重仿真隔离检查：确认会话由当前进程启动并持有、GX Works3 报告仿真已激活、通信端确认在线目标为匹配 CPU 的模拟器。编译和仿真结果只在回执所述范围内验证软件行为。实际 I/O、硬件时序及脉冲波形须单独验证。

![GX Works2 与 GX Works3 常用 MCP 工具一览，涵盖工程编辑、编译、诊断与仿真采样](resources/assets/feature-functions.png)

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

- 公开源码与可执行包内置基础指令规格和原生工程模板。官方手册定位与读页使用下方所述的内置目录。[源码发布规则](publication/README.md)
- 构建 Full 包还需通过 `--dsh-source` 或 `GXWORKS_DSH_SOURCE` 提供 DeepSeek Harness 运行时。[发布构建器](scripts/build_release.py)

<a name="rag"></a>

## 参考资料与许可

内置 **89 本三菱官方手册目录元数据**，提供 `dl.mitsubishielectric.com` 官方 PDF 直链，不含厂商 PDF 原文与离线正文索引。`search_plc_manual` 使用目录元数据 BM25、中英术语及跨代桥接返回章节和 PDF 页码。`read_official_manual_pages` 使用内置 `pypdfium2`，按需下载并本地缓存官方 PDF，按指定页提取正文或渲染 PNG。已缓存的 PDF 可离线读页。[官方手册定位流程](skills/gxworks-mcp-router/SKILL.md#官方手册定位与生成上下文) · [MCP 工具目录](skills/gxworks-mcp-router/references/tool-catalog.md)

![官方手册定位与按页读取流程，展示内置目录和官方 PDF 本地缓存](resources/assets/feature-rag.png)

如需按规格文档驱动生成，先读取 `get_project_spec`，将 `draft_revision` 作为 `expected_revision` 连同 `changes` 提交给 `update_project_spec`；向用户展示更新差异并获明确同意后，再以当前 `expected_revision` 和 `user_confirmed=true` 调用 `confirm_project_spec`。详见[规格工作流](skills/gxworks-mcp-router/references/workflows.md#规格文档)。

设备投运前，请务必结合实际 CPU、接线、运行模式与机械行程复核生成逻辑，并在对应 GX 编辑器中检查目标工程后再通过厂商软件写入。急停、安全联锁与超程保护必须由独立硬件安全回路或安全系统实现。

项目由 [Arienax](https://github.com/Arienax) 原创，贡献者享有权利的源码采用 [AGPL-3.0](LICENSE) 许可。另见[许可范围](LICENSE-SCOPE.md)、[第三方权利声明](THIRD_PARTY_NOTICES.md)与 [NOTICE](NOTICE)。[贡献指南](CONTRIBUTING.md) · [问题反馈](https://github.com/Arienax/gxworks-agent/issues)
