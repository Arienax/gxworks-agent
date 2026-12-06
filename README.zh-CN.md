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
| GX Works3 `.gx3` · iQ-F / iQ-R 等已识别目标 | 读取 LD、ST、Inline ST、声明和 FBD 局部连线，编辑受支持的 LD/ST 并检查 ST 迁移 | 新建按本机 CPU 和语言菜单选择。FX5U/R04CPU 为全流程实测机型，L04HCPU/R16NCCPU 已验证 Ladder 新建。 | 对已编译的 FX5U/R04CPU 工程进行 Simulator3 只读采样 |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

<a name="offline-gxw"></a>

### 离线处理已有工程

工程解析、源码编辑、代码生成与语义分析均无需安装 GX Works2。离线编辑会自动保留文件中的未知记录，并逐个源码报告可执行的修改范围；新建原生 `.gxw` 工程则需要兼容的本机安装。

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

GX Works3 使用独立的 MCP 文件工作流。Web 常规建工程仍使用 GX Works2。离线盘点与校验无需安装厂商软件。源码 MCP-only 环境读取 7z 封装的 `.gx3` 需额外安装 [requirements/web.txt](requirements/web.txt) 中的 `py7zr`。本地原生操作需要 Windows、GX Works3 与 `PlcAi.GxWorks3Adapter.exe`。当前发布包尚未内置此适配器，可用 [build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) 构建，或用 `GXWORKS3_ADAPTER_EXE` 指定已有的兼容适配器。

**型号范围。** 新建工程时动态查询并缓存本机 GX Works3 的 CPU 目录，按选定 CPU 查询可用语言。Core 校验覆盖 iQ-F 的 FX5U、FX5UC、FX5UJ、FX5S，以及 iQ-R 的 R04CPU 等型号。GX Works3 `1.128.0.1` 上的全流程实测以 FX5U 和 R04CPU 为主，覆盖工程新建、编译、保存和冷重开。L04HCPU、R16NCCPU 已验证原生 Ladder 新建。Simulator3 采样面向 FX5U 和 R04CPU。

1. **盘点与 lint。** 用 `path` 或 `data_base64` 调用 `inspect_gx3_project`，设 `include_declarations=true` 读取标签表和结构体字段。用 `gx3_ref` 调用 `read_gx3_source`，把目录中的 `source_id` 传给 `source`。通过 `trace_gx3_device` 和 `lint_gx3_project` 查看设备写入、双线圈、写冲突和扫描顺序滞后。FBD 可读取局部连线。暂不支持通用 FBD 图形编辑与无头 SFC 新建。
2. **校验与迁移。** `validate_gx3_st` 校验 ST 和 Inline ST。传入 `source_plc_model`，可获取有手册依据的 **FX3 → FX5** 和 **Q/L → iQ-R** 跨代 ST 诊断与修改建议。`validate_gx3_ladder` 校验 FX5U 和 R04CPU 的结构化梯级。
3. **在 `local` 模式编写 LD、ST 和注释。** 用 `create_gx3_project(initial_rungs=...)` 从零构建梯级，或用 `edit_gx3_project` 的 `ld_rungs` 按 `replace` 或 `append` 替换或追加。支持嵌套串并联触点、比较、并联输出、应用指令、`OUT_T`、`OUT_C` 和梯级注释。空条件使用 `SM400`。编辑工具还可改写受支持的 ST、已有 Inline ST 正文与操作数，并用 `device_comments` 增删改软元件注释，传 `null` 删除。
4. **编写声明和 ST POU。** FX5U 和 R04CPU 在 GX Works3 `1.128.0.1` 下可用 `edit_gx3_project` 写入自定义 `structs`、可绑定软元件的 `global_labels`、已有 ST Program 的 `VAR` 局部标签（`local_labels`），以及新建 ST Program、FB、Function（`new_pous`）。新建 FB 可声明 `VAR_INPUT`、`VAR_OUTPUT`、`VAR_IN_OUT`。新建 Function 可使用 `VAR_INPUT`，并需指定受支持的基本类型 `return_type`。
5. **在 `local` 模式编译与交付。** `compile_gx3_project` 在隔离副本编译，默认执行程序检查，并冷重开结果。向 `save_output_path` 传入新的 `.gx3` 绝对路径发布成品，再用 `gx3_ref` 回读。启用 `export_xml=true` 后，编译和冷重开时都执行工程 XML 导出，并返回各阶段的结果与字节数。对外发布的文件为编译后的 `.gx3`。[GX Works3 工作流](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

![GXW 与 GX3 工程流程，展示 GXW 版本审阅和可选本地编译，以及 GX3 的盘点、校验、编辑、编译与复核](resources/assets/feature-workflow.png)

<a name="diagnostics"></a>

## 诊断与仿真

| 场景 | 能力说明 |
| --- | --- |
| GX Works2 快照与 CSV | `list_gxworks2_sessions` 发现已打开窗口、`read_gxworks2_snapshot` 读取只读快照；`inspect_gxworks2_csv_files` 按指定 CPU 读取导出的程序与注释 CSV。两条路径均无需先选 Agent 工程即可返回 `source_ref`。 |
| GX Works2 原生源码诊断 | `read_native_device_assignments` 查询编译器分配的软元件地址；`compare_native_compiled_code` 对比已保存代码与重新编译结果；`locate_native_code_steps` 将步号映射回源码位置（歧义位置保持 `unresolved`）。 |
| Ladder 版本测试 | 在配置的仿真后端上执行版本绑定的测试计划、激励与断言。 |
| Simulator2 实时波形 | 通过 `connect_simulator` 与 `start_simulator_trace` 从已运行目标只读采样，并在内置时间轴查看器中展示（场景输入仅作计划参考，采样全程只读）。 |
| Simulator3 隔离采样 | `read_gx3_simulator_devices` 对已编译 FX5U/R04CPU 工程的隔离副本只读采样（单次 1–64 个地址，D 为无符号 16 位字，M/Y/SM 为位，结束后检查 `simulation.stopped`）。 |
| Web 实机监控 | FX3U 和 FX5U 可通过 MX Component 与已配置的逻辑站只读采样。操作员授权绑定工程版本、地址范围与有效期。 |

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

- **公开源码仓库**：不包含根目录 `knowledge/`、`resources/knowledge/` 及私有手册资料；可分发工程模板位于 `src/gxw/templates/`，含 FX3U 参考工程及按 CPU 整理的 Ladder/FBD 模板归档。[源码发布规则](publication/README.md)
- **可执行发布包**：内置经审校的运行事实与原创案例（`knowledge/`）、指令资源（`resources/instructions/mitsubishi/`）和模板（`gxw/templates/`），不包含厂商 PDF 与原始手册索引。[发布资源准备](docs/guides/runtime-owner-store-production.md#packaging-boundary)
- **源码复用随包知识**：将发布包内 `knowledge/` 复制到源码 `resources/knowledge/`，并将 `resources/instructions/mitsubishi/` 复制到同名目录即可。自行构建 Full 包时，通过 `--resource-root` 指定运行资源，通过 `--dsh-source` 或 `GXWORKS_DSH_SOURCE` 提供 DSH 运行时。[发布构建器](scripts/build_release.py)

<a name="rag"></a>

## 参考资料与许可

Core 基于按 CPU 组织的指令事实、工程案例与确定性规则执行校验。架构细节、完整工作流与工具参数见[知识架构与分发指南](docs/guides/runtime-owner-store-production.md)与 [MCP 工具目录](skills/gxworks-mcp-router/references/tool-catalog.md)。

![GX Works2 的 GXW 知识检索与生成流程，展示按 CPU 检索、程序生成与 Core 校验](resources/assets/feature-rag.png)

如需按规格文档驱动生成，先读取 `get_project_spec`，将 `draft_revision` 作为 `expected_revision` 连同 `changes` 提交给 `update_project_spec`；向用户展示更新差异并获明确同意后，再以当前 `expected_revision` 和 `user_confirmed=true` 调用 `confirm_project_spec`。详见[规格工作流](skills/gxworks-mcp-router/references/workflows.md#规格文档)。

设备投运前，请务必结合实际 CPU、接线、运行模式与机械行程复核生成逻辑，并在对应 GX 编辑器中检查目标工程后再通过厂商软件写入。急停、安全联锁与超程保护必须由独立硬件安全回路或安全系统实现。

项目由 [Arienax](https://github.com/Arienax) 原创，贡献者享有权利的源码采用 [AGPL-3.0](LICENSE) 许可。另见[许可范围](LICENSE-SCOPE.md)、[第三方权利声明](THIRD_PARTY_NOTICES.md)与 [NOTICE](NOTICE)。[贡献指南](CONTRIBUTING.md) · [问题反馈](https://github.com/Arienax/gxworks-agent/issues)
