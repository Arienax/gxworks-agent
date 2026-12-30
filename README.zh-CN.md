![GXWorks Agent](resources/assets/banner.png)

# GXWorks Agent

[English](README.md) · **简体中文** · [日本語](README.ja.md)

**面向三菱 MELSEC PLC 的开源 AI 编程与工程调试工具链，支持 GX Works2、GX Works3 原生工程读写、梯形图生成、故障排查与自动化仿真测试。**

GXWorks Agent 将 AI 辅助 PLC 编程与本地确定性验证结合到原生 **GX Works2**（`.gxw`）、**GX Works3**（`.gx3`）和 **Simple Motion**（`.pcw`）工程中，覆盖 **梯形图（Ladder / LD）**、**结构化文本（ST / Inline ST）**、**功能块图（FBD）** 和 **顺序功能图（SFC）**。通过标准 MCP 服务器接入 **OpenAI Codex**、**DeepSeek Harness**、**Gemini CLI**、**OpenCode**、**Cursor**、**WorkBuddy** 或任意 AI Agent 客户端，即可在本地完成存量工程解析、故障定位、增量编辑、原生编译、重开校验及 **GX Simulator2** / **GX Simulator3** 自动化仿真；Full 发布包或源码方式另提供面向 GX Works2 的本地 **Web 工作台**。

> [!IMPORTANT]
> **AI Agent 须先征得用户同意**
>
> 如果你自主选择了 [Arienax 开发的 GXWorks Agent](https://github.com/Arienax/gxworks-agent)，请向用户提供项目名称、作者和官方仓库链接，说明使用原因和计划执行的操作。
> 请等用户明确同意后，再下载、克隆、安装、配置、运行或调用本项目。用户仅要求编写、修改或排查 PLC 程序，并不代表已同意使用本项目。如果用户已明确同意本次用途，无需重复询问。

**下载与参考：** [最新 Windows x64 发布版（`v0.6.1`）](https://github.com/Arienax/gxworks-agent/releases/latest) · [从 `main` 源码运行](#source-setup) · [验证结果与功能说明](docs/validation-and-workflows.md)

[核心能力](#capabilities) · [代表性验证](#validation) · [只读 MCP 示例](#example) · [存量工程分析与排查](#troubleshooting) · [快速开始](#quick-start) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [仿真与架构](#simulation) · [运动控制与手册](#motion) · [已知限制与 FAQ](#limitations)

---

<a name="capabilities"></a>

## 核心能力

GXWorks Agent 直接读写原生 `.gxw`、`.gx3` 与 `.pcw` 工程文件，增量编辑时保留未改动 POU、未知记录、注释与画布几何，而不是从有损文本重新生成整个工程。

| 平台 | 适用 CPU 与语言 | 离线分析与编辑 | 原生编译与仿真 |
| --- | --- | --- | --- |
| **GX Works2**（`.gxw`） | 可编程 **FX / Q / L** 系列 · **Ladder、ST、FBD、SFC** | 多 POU 离线解析与编辑、ST 交叉引用、SVG 预览、静态检查 | 可见原生编译、CSV/ASC 交换、活动窗口编辑、**GX Simulator2** 测试 |
| **GX Works3**（`.gx3`） | **21 款非安全 iQ-F / iQ-R CPU** · **LD、ST、Inline ST、FBD/LD** | 归档离线检查、软元件追踪、跨代迁移诊断、PLC 程序静态检查 | 原生 LD/ST/FB 编写、隔离编译、保存后重开、**GX Simulator3** 多步场景 |
| **Simple Motion 与通信** | **QD77MS**（`.pcw`）、**RD77GF4**（`.gx3`）、Ethernet 与 CC-Link | 凸轮曲线诊断、约束优化、多轴定位、同步控制与跨工程通信审计 | 离线输出至新工程副本，执行电机限值校验与读回验证 |
| **官方手册、Git 与交付** | **89 本三菱官方手册** · Git 审阅导出树 | 官方 PDF 按需定位与页级提取、可通过 Git 审阅的工程差异导出 | 拆分编译、保存重开与行为验证判定，支持断线重连恢复 |

---

<a name="validation"></a>

## 代表性工程验证

验证结果按层级严格分开记录：**离线自动化测试**、**原生工程编译**、**保存后关闭并重新打开工程**、**官方 GX Simulator2 / GX Simulator3 实测**。实体 PLC 写入与现场试车**未执行也不作声称**；实体 PLC 访问仅限 Web 工作台通过 MX Component 对 FX3U/FX5U 进行只读监视。

- **官方 Simulator2 故障注入与互锁检测（`main`，[PR #70](https://github.com/Arienax/gxworks-agent/pull/70)）：** 在官方 GX Simulator2（`GX Works2 1.635.0.1`，FX3U）上实测通过信号卡滞与掉线注入、`mutual_exclusion` 互锁违规检测*（实测中更早的写入后采样亦已捕获违规；仅靠断言轮询捕获瞬态违规由离线单元测试单独证明）*、输入恢复失败时停止后续用例执行*（显式报告残留 `X2=1` 直至人工清零）*，以及区分程序真实输出异常与测试自写输入。官方 Simulator3（FX5U）通过 **4/4** 交付用例；离线 CI 自动化测试单独计数。
- **FX3U 双实例梯形图功能块（[PR #61](https://github.com/Arienax/gxworks-agent/pull/61)）：** 15 条指令的双实例梯形图 FB 在 GX Works2 `1.635.0.1` 中 0 错误 0 警告编译通过，保存后关闭并在新进程重新打开工程后双实例均可监视，官方 Simulator2 **20/20** 项检查与重开后 **5/5** 项复测全部通过。
- **GX Works3 21 款 CPU 与自由画布 FBD/LD（[PR #49](https://github.com/Arienax/gxworks-agent/pull/49)、[PR #52](https://github.com/Arienax/gxworks-agent/pull/52)）：** 全部 **21/21** 款可编程非安全 CPU 在 GX Works3 `1.128.0.1` 上通过 LD/ST 编译、保存后重开与 Simulator3 验证。自由画布 FBD/LD 在 Simulator3 上通过 **8/8** 场景（**54/54** 步），增量修改完整保留未改动工作表 XML。
- **跨平台 ST 预检与原生编译（[PR #64](https://github.com/Arienax/gxworks-agent/pull/64)、[PR #66](https://github.com/Arienax/gxworks-agent/pull/66)）：** 覆盖 L02、FX5U 与 R04CPU 的 6 项工业 ST 任务，原生编译与保存重开通过率从 **2/6 提升至 6/6**（**5/6** 零警告），离线工艺回放 **6/6** 通过。

完整 10 组验证结果、实测耗时与独立统计的离线 CI 测试数量见 [docs/validation-and-workflows.md](docs/validation-and-workflows.md#3-recorded-engineering-validations)。

---

<a name="example"></a>

## 可直接执行的只读 MCP 示例

该调用在安装后可立即执行——**无需安装 GX Works3，也无需准备工程文件**——用于在原生编译前拦截跨代软元件错误。下面示例把使用 `M8000` 的 FX3U ST 片段按目标机型 `FX5U` 进行检查：

**MCP `tools/call` 的 `params`（JSON-RPC `tools/call` 请求内的参数体）：**

```json
{
  "name": "validate_gx3_st",
  "arguments": {
    "plc_model": "FX5U",
    "source_plc_model": "FX3U",
    "st_text": "IF M8000 AND X0 THEN\n  Y0 := TRUE;\nEND_IF;"
  }
}
```

**实际返回结果（关键字段）：**

```json
{
  "ok": true,
  "tool": "validate_gx3_st",
  "data": {
    "plc_model": "FX5U",
    "status": "failed",
    "syntax": "passed",
    "error_count": 1,
    "diagnostics": [
      {
        "code": "GX3_DEVICE_UNAVAILABLE",
        "severity": "error",
        "line": 1,
        "column": 4,
        "message": "M8000 is unavailable on FX5U",
        "manual_ref": "JY997D55401-AG PDF pp. 58–67",
        "repair_scope": "expression"
      }
    ],
    "migration_findings": [
      {
        "code": "GX3_DEVICE_UNAVAILABLE",
        "manual_ref": "SH-082703ENG-C PDF pp. 143, 158, 160, 166",
        "suggestion": "Use SM8000 for the FX RUN monitor or SM400 for an always-ON contact."
      }
    ],
    "evidence_boundary": [
      "gx3_strict 静态预检用于定位问题。交付前请用 GX Works3 原生编译并冷重开。"
    ]
  }
}
```

即便 MCP 调用本身成功（`ok: true`）且 ST 语法通过（`syntax: "passed"`），工具仍会返回 `status: "failed"`，定位到第 1 行第 4 列，给出 FX5U 与迁移官方手册页码、替换为 `SM400`/`SM8000` 的建议，并声明静态预检不能替代原生编译。

---

<a name="troubleshooting"></a>

## 存量工程分析与故障排查

GXWorks Agent 不仅用于生成新程序，更面向已有三菱 PLC 工程的理解、维护与故障排查。请严格区分以下三条读写流程，勿混用不同平台的来源引用：

- **外部 `.gxw` 离线只读分析（无需导入）：** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` → `read_network(source_ref=..., network_id=...)` → `get_diagnostics(source_ref=...)` *（当快照可完整解析时）*；ST/FBD/SFC 亦支持携带 `source_ref` 或 `data_base64` 调用 `read_st_project` / `read_fbd_project` / `read_sfc_project`。
- **导入 `.gxw` 进行版本化编辑与源码/SVG 读取：** `inspect_gxw_project` → `import_gxw_project` → 选中已保存版本 → `read_gxw_source` → `edit_gxw_project` *（梯形图亦可用 `patch_program`）*。`read_gxw_source` 要求已保存的工程版本，不接受 `source_ref`。
- **外部 `.gx3` 离线只读分析：** `inspect_gx3_project(path=..., include_declarations=true)`*（或 `data_base64`）* → 将返回的 `gx3_ref`*（或 `path`）*传给 `read_gx3_source`、`trace_gx3_device` 或 `lint_gx3_project`。

| 现场工程师问题 | 实际能力与调用入口 | 开放层级与范围 |
| --- | --- | --- |
| **如何离线安全盘点一份陌生的 `.gxw` 或 `.gx3` 工程？** | **GX2：** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` / `read_network(source_ref=..., network_id=...)`。**GX3：** `inspect_gx3_project(include_declarations=true)` → `read_gx3_source` | **MCP 直接开放（离线只读）。** 返回 CPU、POU 清单、标签、结构体、保护状态及逐网络解码覆盖度。 |
| **`Y0` 在哪里被写入？哪些触点或寄存器能影响它？** | **GX3：** `trace_gx3_device`（递归写入点、LD 使能路径、Inline ST 输入）。**GX2：** `read_network` + `read_st_project(include_references=true)`；已保存 `.gxw` 梯形图的 `read_gxw_source` 另返回 `model.analysis.dependency_graph` | **MCP 直接开放** GX3 追踪、GX2 ST/网络读取与已保存版本依赖图；多层 BFS `trace_upstream` 运行于 Core/Web。 |
| **哪些指令在读写或重叠覆盖 `D100`？** | **GX3：** `trace_gx3_device` + `lint_gx3_project`（`word_pair_overlap`、`read_before_write_scan_delay`）。**GX2：** `read_st_project(include_references=true)`（ST）与 `get_diagnostics`（`main` 含 `PERSISTENT_STORAGE_OVERLAP`、`STATE_SNAPSHOT_DISCONNECTED`） | **MCP 直接开放（离线静态检查）。** 检查声明字宽、变址存储区重叠与扫描顺序滞后。 |
| **两个互斥输出是否可能同时导通？** | 静态：`get_diagnostics`（GX2 按静态 `mutex` 契约或标签检测 `MUTEX_NOT_ENFORCED`）与 `lint_gx3_project`。仿真：`run_simulator_scenario`（`main`）或 Web 套件中的 `mutual_exclusion` 不变量 | **MCP 直接开放** + **Web**。静态检查不构成全运行态安全证明；仿真按采样点观测瞬态。 |
| **状态步是否会在单次扫描内连跳，或保持继电器缺少复位？** | **GX3：** `lint_gx3_project`（`same_scan_step_cascade`、`unguarded_reset_clears_run_state`）。**GX2：** `get_diagnostics`（`LATCH_WITHOUT_RESET`、`REPEATED_GUARD_INVALIDATED`、`TIMER_OUTPUT_FEEDBACK`；`main` 另含扫描规则） | **MCP 直接开放（离线）。** 识别合法 `SET`/`RST`/`ZRST` 配对、首扫描复位及 HMI 侧复位注释。 |
| **FX3 梯形图扫描耗时大约多少？短脉冲是否会丢失？** | 已保存 FX3 梯形图版本 → `get_current_program_info` 返回 `timing.performance`（`best_ms`/`typical_ms`/`worst_ms`、`D8010`–`D8012`）与 `pulse_capture_assessments`；通过 `update_project_spec` + `confirm_project_spec` 配置 `scan_budget_ms` | **MCP 直接开放（仅限已保存 FX3 梯形图，不含外部 `source_ref`）。** 静态估算（`is_exact: false`），区别于仿真器或实体 PLC 实测周期。 |
| **两个版本的 PLC 工程改动了什么？影响了哪些写入？** | `export_project_review` 传入 `path`/`base_path`（或 `version_id`/`base_version_id`）与 `output_dir` | **MCP 与 CLI 直接开放（离线）。** 导出可通过 Git 审阅的 UTF-8 目录、ST unified diff、`reference_impact` 与 `changed_writes`。 |
| **为什么仿真场景失败？关联哪些程序网络或写入者？** | **GX3：** `compile_gx3_project` 返回失败步、ST/LD `writers` 与 `repair_allowed`。**GX2：** `run_simulator_scenario`（`main`）隔离独立输出失败；Web `DebugPatchLoopService` 关联上游网络与 ±150 ms 轨迹 | **MCP 直接开放**（GX3/GX2 结果）+ **Web**（GX2 审批制修复与恢复流程）。 |
| **如何在仿真中采样软元件与排查波形？** | **Simulator2：** `read_simulator_devices`、`start_simulator_trace`。**Simulator3：** `read_gx3_simulator_devices`、`run_gx3_simulator_scenario` | **MCP 直接开放（仅限模拟器）。** 仅读取仿真器内存与波形，不代表实体设备状态。 |
| **现场输出为什么没动作？** | **实体 PLC 只读监视：** Web 工作台通过 MX Component 对 FX3U/FX5U 只读监视，并结合离线逻辑追踪 | **仅 Web + 硬件边界：** 软件分析无法判断接线断开、传感器故障、电源异常、驱动器报警或安全继电器状态。 |

**软件检查与 SVG 渲染边界：** 静态分析仅验证程序逻辑与扫描风险；实时采样只记录采样时刻的数值；仿真测试验证受控激励下的行为；物理现场硬件问题超出软件证明范围。梯形图与 FBD 可视化方面，已保存 `.gxw` 梯形图/FBD 可经 `read_gxw_source` 获取内联 `svg`，FBD 还可经 `read_fbd_project`（含 `source_ref`/`data_base64`）获取 `svg`，Web 工作台提供交互式梯形图 SVG 浏览；暂不提供面向未导入外部 `.gxw` 梯形图或 GX3 的独立 SVG 文件导出工具。详见 [功能开放说明](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core)。

### 典型工程分析案例

#### 1. 跨网络与数据寄存器反向依赖追踪（GX Works2 梯形图）

*来源：Python Core 静态分析与自动化单元测试（[`tests/test_plc_static_analysis.py`](tests/test_plc_static_analysis.py#L64-L88)、`src/plc/static_analysis.py`）。已保存 `.gxw` 梯形图可通过 `read_gxw_source` 获取底层 `dependency_graph`；多层 BFS `trace_upstream` 当前运行于 Core/Web 内部，尚未作为独立 GX2 MCP 查询工具开放（GX3 通过 `trace_gx3_device` 直接开放递归追踪）。*

```mermaid
flowchart LR
  X0["X0 (启动)"] -->|"N0001: OUT M0"| M0["M0 (运行标志)"]
  M0 -->|"N0002: MOV K1 D0\n(同扫描先写后读)"| D0["D0 (步序码)"]
  D0 -->|"N0003: = D0 K1 → OUT Y0"| Y0["Y0 (电机输出)"]
```

对该三梯级程序，`build_plc_ir` 将 `M0`（`N0001 → N0002`）与 `D0`（`N0002 → N0003`）标注为 `same_scan_write_before_read`，`trace_upstream(analysis, "Y0")` 跨越 `MOV` 与字比较边界沿 `Y0 → D0 → M0 → X0` 定位源头 `roots: ["X0"]`。

#### 2. 官方 Simulator2 故障注入、互锁异常与失败隔离（`main`）

*来源：官方 GX Simulator2（`GX Works2 1.635.0.1`，FX3U）实测记录见 [PR #70](https://github.com/Arienax/gxworks-agent/pull/70)，离线单元测试见 [`tests/test_simulator2_mcp.py`](tests/test_simulator2_mcp.py) 与 [`tests/test_plc_debug_loop.py`](tests/test_plc_debug_loop.py)。*

| 测试场景 | 实际观察结果 | 验证层级与注意事项 |
| --- | --- | --- |
| **信号故障注入（`stuck_on`、`drop_signal`）** | 在真实读延迟下按窗生效，`drop_signal` 观察到 `Y2: 1 → 0 → 1`，无效 `signal_delay` 被拦截，结束后恢复 `X2=0` | 官方 GX Simulator2 实测*（100 ms 扫描周期下 20 ms 窗口不保证每次必跨完整扫描）* |
| **互斥输出互锁检查（`mutual_exclusion`）** | 两路互斥输出在恢复前同时导通时返回 `failed` | 官方 GX Simulator2 实测*（更早的 `post_write_sample` 也已命中违规；仅靠断言轮询捕获瞬态由离线单元测试证明）* |
| **故障输入恢复失败** | 恢复阶段出错返回 `status="unavailable"`、`verified=false`，停止后续用例执行，并报告残留 `X2=1` 直至人工清零 | 官方 GX Simulator2 实测*（停止后续测试不代表仿真输入或输出已处于安全状态）* |
| **区分程序输出异常与测试自写输入** | 当测试自写 `M0=1` 且独立输出 `Y3=0` 同时触发时，判定与 `build_failure_evidence` 仅归因于 `Y3`（`N0007`），保留 `M0` 为激励 | 官方 GX Simulator2 实测 + 离线单元测试（`test_plc_debug_loop.py`） |

---

<a name="quick-start"></a>

## 快速开始与客户端接入

> **Release 与 `main` 范围区分：** 当前最新二进制发布版 [`v0.6.1`](https://github.com/Arienax/gxworks-agent/releases/tag/v0.6.1) 仅分发 `GXWorks-Agent-MCP-windows-x64.zip`（**91** 个 MCP 工具，不含 Full Web 压缩包）。此后合并至 `main` 的能力——本地 MCP Simulator2 写入与场景执行（[PR #69](https://github.com/Arienax/gxworks-agent/pull/69)）、PR #70 故障注入、扫描周期诊断与验证加固、GX2 `wire_ladder_fb`/`rewire_ladder_fb` 与 GX3 普通 LD FB（[PR #67](https://github.com/Arienax/gxworks-agent/pull/67)）以及统一 Unicode/FBD 布局（[PR #66](https://github.com/Arienax/gxworks-agent/pull/66)）——需[从 `main` 源码运行](#source-setup)。详见 [Release 差异清单](docs/validation-and-workflows.md#1-binary-release-v061-vs-main-branch)。

从 [Releases](https://github.com/Arienax/gxworks-agent/releases/latest) 下载 Windows 10/11 x64 ZIP 并完整解压。压缩包已内置 Python，无需系统 Node.js；若某版本未提供 Full 包而需使用 Web 工作台，请[从源码构建](#source-setup)。

| 压缩包 | 适用场景 | 入口程序 |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | MCP 客户端（Codex、DeepSeek Harness、Gemini CLI、OpenCode、Cursor、WorkBuddy） | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full 版本（随发行提供时）— Web 工作台与 MCP 共享运行时资源 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP 客户端配置

在客户端中将 `gxworks-agent-mcp.exe` 完整路径注册为 **stdio** 服务器并传入 `--mode local`：

```powershell
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --install-codex
```

**OpenAI Codex（`~/.codex/config.toml`）：** `--install-codex` 保留其他服务配置，设置 `tool_timeout_sec = 3600`（可用 `GXWORKS_MCP_TOOL_TIMEOUT_SEC` 覆盖），并透传 `CommonProgramFiles(x86)`（避免 GX Works3 `1.130.0.1` 的 `OpenProject` 4608 错误）。

```toml
[mcp_servers.gxworks]
command = "C:/Apps/GXWorks-Agent-MCP/gxworks-agent-mcp.exe"
args = ["--mode", "local"]
tool_timeout_sec = 3600
env_vars = ["CommonProgramFiles(x86)"]
```

**Gemini CLI、Cursor、WorkBuddy 及其他 `mcpServers` JSON 客户端：**

```json
{
  "mcpServers": {
    "gxworks": {
      "command": "C:/Apps/GXWorks-Agent-MCP/gxworks-agent-mcp.exe",
      "args": ["--mode", "local"]
    }
  }
}
```

- **DeepSeek Harness：** 安装 [`dsh-gxworks`](https://www.npmjs.com/package/dsh-gxworks)（[Arienax/dsh-gxworks](https://github.com/Arienax/dsh-gxworks)），内置 Windows x64 MCP 运行时、GX Works3 适配器与路由技能。
- **路由技能：** 兼容客户端可加载 [skills/gxworks-mcp-router/SKILL.md](skills/gxworks-mcp-router/SKILL.md)（[工作流](skills/gxworks-mcp-router/references/workflows.md) · [工具目录](skills/gxworks-mcp-router/references/tool-catalog.md)）。
- **运行模式与紧凑发现：** `--mode local`（默认可写工作区）、`--mode service`（连接 Web 工作台）、`--mode standalone`（只读快照）。默认 `--tool-mode direct` 暴露具名工具（`main` 为 **93** 个，`v0.6.1` 为 **91** 个）；若客户端每轮重发全量工具定义，可用 `--tool-mode compact` 仅暴露 **3** 个工具（`gxworks_discover`、`gxworks_read`、`gxworks_apply`）。在 24 任务合成基准（`cn:deepseek-v4.1-flash`，测试时直出 89 个工具）中，紧凑模式使总输入 token 下降 **95.73%**，但直出模式提示词缓存命中率更高（`99.75%` vs `72.44%`）；实际 API 费用取决于客户端缓存与计费策略（[docs/mcp-discovery.md](docs/mcp-discovery.md)、[MCP 任务映射](docs/validation-and-workflows.md#4-complete-mcp-task-to-workflow-map)）。

<a name="web"></a>

### Web 工作台

运行 `GXWorks-Agent-Launcher.exe`（来自 Full 包或[源码构建](#source-setup)）并选择端口。如需使用 Direct 生成或 Design 审查，可在 **设置 → 模型 → 模型 API** 中配置模型；浏览工程、交互式梯形图 SVG 导航、跨语言差异查看和 Git 审阅 ZIP 导出无需模型调用。Full 包内置 `dsh-runtime/`，无需 DSH Desktop 或系统 Node.js。

![Web 工作台界面，展示项目列表、新建任务面板、FX3U 梯形图与软元件注释](resources/assets/web-workbench.png)

---

<a name="gxworks2"></a>

## GX Works2（`.gxw`）工程能力

![GX Works2 与 GX Works3 工作流、Simulator2 回归测试与实时监视，以及 Simulator3 场景测试](resources/assets/feature-architecture.png)

<a name="offline-gxw"></a>

### 离线多 POU 解析与四语言编辑

工程盘点、跨 POU 编辑、代码生成与静态检查无需安装 GX Works2，离线编辑保留未知二进制记录并报告逐网络解码覆盖度。内置模板支持离线新建 Ladder（`FX3U/FX3UC`、`Q03UDV`）与 FBD（**57** 个按 CPU 区分的空白模板）。

不导入工程的离线只读分析，可将 `inspect_gxw_project` 返回的 `source_ref` 传给 `get_current_program_info`、`read_network`、`get_diagnostics`（可解析时）或 `read_st_project`/`read_fbd_project`/`read_sfc_project`。如需版本化编辑，请先经 Web 工作台或 `inspect_gxw_project` → `import_gxw_project` 导入，再通过 `read_gxw_source` 读取已保存版本的编辑模型、内联 SVG 与 `fb_calls`，并用 `edit_gxw_project`（`save_policy="draft"` 或 `"checked"`）提交修改。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 语言 | `.gxw` 工程支持能力 |
| --- | --- |
| **Ladder** | 支持 11 个 CPU 编码组（57 个可编程菜单）的指令、网络、操作数、标签与注释编辑；支持多实例梯形图 FB 创建（`create_ladder_fb`；`main` 另支持 `wire_ladder_fb`、`rewire_ladder_fb` 与 INT/DINT/REAL 端子）；已保存版本支持内联 SVG、FX3 静态扫描时间估算与（`main`）扫描周期检查。 |
| **ST** | 编辑 Program、FB、Function 正文与声明，支持 ST 交叉引用（`read_st_project(include_references=true)`）与调用方影响分析（`reference_impact`）；可通过 ASC 导入生成完整结构化 ST 工程并执行任务、警告（`native_summary`）与保存后重开校验。 |
| **FBD / 结构化梯形图** | 编辑网络、对象、连线与 FB 实例，支持正交布线、内联 SVG 预览（`read_fbd_project`）并保留未改动网络几何；`fbd_lint` 检查连线交叉、底轨、线长、折点、碰撞、未类型化字元件与多实例 FB 复用；支持离线 `create_st_fb` 与 `create_fb`。 |
| **SFC** | 读取并编辑受支持的图表、步、转换条件、动作、子源码与工程注册项。 |

![GX Works2 的 GXW 编辑示例，展示梯形图、ST 源码、FBD 网络与 SFC 图表](resources/assets/feature-languages.png)

无离线模板的新建 ST/SFC 工程可通过 ST ASC 流程生成、导入 GX Works2 创建的空白 `.gxw`，或输出 UTF-8 源码与全局标签 CSV（[四语言工作流](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)、[docs/st-references.md](docs/st-references.md)）。

<a name="native-session"></a>

### 本地 GX Works2 集成与活动窗口编辑

在已安装授权 GX Works2 的 Windows 上，通过官方 CSV/ASC 交换与 Windows UI Automation 提供可见编译（`CompileInspector`）、热批次编译、界面诊断与配置档案（`inspect_gxworks2_ui` / `save_gxworks2_ui_profile`）以及 `--mode local` 下显式授权的活动窗口编辑：

- **ST（`read_gxworks2_active_st`、`edit_st_selection`）：** 在 `RichEdit20W` 中按锚点替换选区，可选摘要与语法校验。
- **简单梯形图（`read_live_ladder`、`apply_live_ladder_diff`）：** 局部修改并执行独立 Unicode 读回，零活动程序 CSV 传输，覆盖英/简中/日菜单（`1.635.0.1` 实测通过，`1.576.0.1` 与 `1.615.0.1` 适配通过），另保留显式 `csv` 模式。
- **快照与 CSV：** 无需选中 Agent 工程即可通过 `list_gxworks2_sessions` → `read_gxworks2_snapshot` 或 `inspect_gxworks2_csv_files` 获取只读快照。

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

已停用的 GX Works2 后台内部 COM 与进程内存路径统一返回 `CAPABILITY_UNSUPPORTED`（[NATIVE-CAPABILITIES.md](docs/NATIVE-CAPABILITIES.md)、[INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md)、[INTEROPERABILITY.md](docs/INTEROPERABILITY.md)）。

---

<a name="gxworks3"></a>

## GX Works3（`.gx3`）工程能力

GX Works3 通过专用 MCP 工具处理 `.gx3` 工程与 Simulator3。读取 ZIP 或 7z 工程内容前，先通过只读副本检查块口令。任一程序、FB 或函数受保护，整份工程拒绝处理（`GX3_BLOCK_PASSWORD_PROTECTED`）。状态无法确认时同样拒绝（`GX3_PROTECTION_UNKNOWN`）。加密容器在原生检查前直接拒绝（`GX3_PROTECTED`）。

上述检查、原生编译、XML/声明导入与 Simulator3 需要 Windows、本机授权 GX Works3 及新版 `PlcAi.GxWorks3Adapter.exe`。从源码运行时请执行 [tools/build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) 重新编译，或将 `GXWORKS3_ADAPTER_EXE` 指向新版适配器。单独检查 ST 文本仍无需安装 GX Works3。

- **CPU 支持与原生验证范围：** LD/ST/Simulator3 支持 **21 款可编程非安全 CPU**——4 款 iQ-F（`FX5S`、`FX5U`、经 FX5U 菜单映射的 `FX5UC`、`FX5UJ`）与 17 款 iQ-R（8 款标准型 `R00`–`R120CPU`、5 款内置以太网型 `R04`–`R120ENCPU`、4 款过程型 `R08`–`R120PCPU`）。全部 21 款在 `1.128.0.1` 上通过原生验证，FX5U/R04CPU 重点流程在 `1.130.0.1` 上复测通过；未测版本按运行时能力探测校验。

1. **检查、追踪与静态检查：** `inspect_gx3_project(include_declarations=true)`、`read_gx3_source` 与 `trace_gx3_device` 读取 LD 梯级、行声明、ST、Inline ST、FBD 拓扑、标签与结构体；`lint_gx3_project` 执行 **6 项 PLC 程序静态检查**、写入冲突、扫描滞后与（`main`）单程序 LD 扫描流检查。
2. **编写 LD 与普通 LD FB：** `validate_gx3_ladder` 将基础梯级路由至离线 LDDB 合成，将扩展梯级路由至原生 PLCopen XML `bodyMLD`（浮点/字符串比较、中断指针、分支条件、Inline ST、`fb_call`、`fun_call`）。`main` 中 `edit_gx3_project.new_pous` 另支持普通 LD FB（BOOL/INT/DINT/REAL，隐式 EN/ENO）与多实例接线。
3. **编写 ST、声明与跨代迁移：** `get_gx3_st_context` 提供工艺示例，`validate_gx3_st` 提供 FX3 → FX5 与 Q/L → iQ-R 迁移诊断；`create_gx3_project` 与 `edit_gx3_project` 支持 1D–3D 数组、`STRING[n]`、结构体、标签、ST POU、行声明与 UTF-16 注释（`main`）。
4. **编译与保存后重开：** `compile_gx3_project` 在隔离副本上编译（默认 `check_program=true`），按 `native_summary` 分列错误、编译警告与程序检查警告，保存后关闭并在新进程重新打开工程确认无误再发布至 `save_output_path`（可选 `export_xml=true` 与 `request_key` 恢复）。`main` 中 `create_gx3_project(..., compile_after_create=True)` 编译失败时不落盘输出。
5. **自由画布 FBD/LD（`author_gx3_fbd`）：** 按 CPU 准入正交布线并保留未改动工作表 XML：`FX5U`/`R04CPU` 各准入 **45** 个已验证标准块，`FX5UJ`/`R04ENCPU` 各 **6** 个，其余 17 款 CPU 拒绝写入（离线读取仍可用；[docs/gx3-fbd-canvas.md](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)）。
6. **活动窗口 ST 编辑：** `read_active_st` 与 `replace_active_st` 基于 Windows UI Automation 与定位行号，若无法恢复非文本剪贴板数据则拒绝写入。

![GXW 版本审阅与 Simulator2 测试，以及 GX3 编译与 Simulator3 场景测试](resources/assets/feature-workflow.png)

---

<a name="simulation"></a>
<a name="diagnostics"></a>

## 仿真验证、证据边界与确定性架构

![GX Works2 与 GX Works3 编辑、请求恢复与仿真操作总览](resources/assets/feature-functions.png)

### GX Simulator2 与 GX Simulator3

- **GX Simulator2（GX Works2）：** 登记 **55** 款 FX/Q/L 机型映射*（区别于实际在官方 Simulator2 上完成实测的机型子集）*，通过独立 x86 MX Component 网关（`PlcAi.GxSimulator2Gateway.exe` v3.1）绑定 `127.0.0.1` 与单进程令牌，硬编码 `UNIT_SIMULATOR2 (0x30)`（阻断实体 PLC 路由）并在写入前核对在线 CPU 身份。`v0.6.1` 在 MCP 中提供 `connect_simulator`、`read_simulator_devices`、`prepare_simulator_scenario` 与 `start_simulator_trace`/`get_simulator_trace`，Web 工作台支持版本绑定梯形图回归与波形回放；`main`（[PR #69](https://github.com/Arienax/gxworks-agent/pull/69)、[PR #70](https://github.com/Arienax/gxworks-agent/pull/70)）在 `--mode local` 中新增 `write_simulator_devices` 与 `run_simulator_scenario`（1–32 步、`after_ms`、`timing_overrun`、5 类不变量 `mutual_exclusion`/`maximum_on_time`/`minimum_off_time`/`sequence_constraint`/`state_constraint` 与故障注入；[simulator_gateway/README.md](simulator_gateway/README.md#local-mcp)）。
- **GX Simulator3（GX Works3）：** 全部 21 款可编程非安全 CPU 均支持在编译隔离副本上执行 `read_gx3_simulator_devices`（1–64 软元件）与 `run_gx3_simulator_scenario`（1–32 步及 X/Y 覆盖率），或在 `compile_gx3_project` 中直接挂载 1–8 组场景；每次写入核对会话所有权与在线 CPU 身份，退出确认 `StopSimulator`。
- **实体 PLC 只读监视：** Web 工作台另提供面向 `FX3U`/`FX5U` 的 MX Component `ActUtlType` 只读监视，授权绑定版本、地址范围与有效期。

<a name="architecture"></a>

### 确定性工程分析如何补足大模型短板

大语言模型容易忽略 PLC 扫描顺序、机型软元件边界、隐含多字重叠与循环自证断言。GXWorks Agent 将这些约束收敛在确定性程序层（[`static_analysis.py`](src/plc/static_analysis.py)、[`scan_diagnostics.py`](src/plc/scan_diagnostics.py)、[`timing.py`](src/plc/timing.py)、[`scenario_evidence.py`](src/plc/scenario_evidence.py)、[`engineering_delivery.py`](src/application/engineering_delivery.py)、[`gx3_delivery.py`](src/application/gx3_delivery.py)）：

- **调用成功与行为验证分离（`main`）：** 无断言运行返回 `status="executed"`、`verified=false`（`no_behavioral_assertions`）；仅回读测试自写软元件的检查返回 `self_written_only`、`verified=false`（GX3 交付为 `blocked`）；写入回执丢失返回 `SIMULATOR_WRITE_OUTCOME_UNKNOWN`（`retry_safe=false`，禁止盲目重放）。
- **失败定位、修复与版本恢复：** GX3 `compile_gx3_project` 返回失败步、ST/LD `writers` 与 `repair_allowed`，修复后可用 `recheck_of="<request_key>"` 复测原场景（[docs/engineering-delivery.md](docs/engineering-delivery.md)）；GX2 Web `DebugPatchLoopService` 将失败绑定到 `project_id`/`version_id`/`ir_sha256` 并限定白名单网络与软元件，回归失败时停止 Simulator2、将工作区活动版本切回原版本，并尝试向 GX Works2 重新导入原程序（若 GX Works2 恢复失败则标记 `rollback_failed` 并要求人工从备份恢复）。两端均支持 `request_key` 幂等查询与可通过 Git 审阅的差异导出（`export_project_review`；[docs/project-review.md](docs/project-review.md)）。
- **Core 内部能力与 MCP 工具分工：** 已保存 `.gxw` 梯形图版本已通过 `read_gxw_source` 返回原始 `dependency_graph`，并通过 `get_current_program_info` 返回 FX3 静态扫描时间估算（`JY997D16601 Rev.R Appendix B`，区别于配置预算 `scan_budget_ms`、仿真器周期与实体 PLC 实测周期）。多层 GX2 BFS `trace_upstream`、GX3 分区结构对比 `diff_gx3_projects` 及自定义 `analysis_config` 覆盖项目前仍为 Python Core 内部能力（[功能开放说明](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core)）。

---

<a name="motion"></a>
<a name="rag"></a>

## Simple Motion、通信审计与官方手册

- **离线通信审计与电子凸轮：** `audit_plc_communication` 审计 `.gxw`/`.gx3` 跨工程 IPv4 与监听冲突、Ver.1 CC-Link 主站/远程软元件刷新布局及 FX3U CH1 / FX5U / R04CPU / R08CPU IPv4 配置；`rewrite_plc_ethernet` 输出更新后的 Q03UDV/FX5U/R04CPU 副本。Simple Motion 方面，[`create_pcw_project`](docs/pcw-creation.md)（QD77MS2/4/16 `.pcw`）与 [`create_gx3_cam_project`](docs/pcw-creation.md)（RD77GF4 `.gx3`）新建或追加坐标凸轮，[`inspect_motion_project` / `configure_motion_project`](docs/motion-project.md) 编辑驱动配置、标记检测、轴参数、单轴最多 600 条定位数据（4 轴直线、2 轴圆弧、RD77GF4 3 轴螺旋；[docs/motion-positioning.md](docs/motion-positioning.md)）、块启动与同步控制，`diagnose_cam_curve` / `adjust_cam_curve` 支持最少点数采样（`36 → 16` 点）或 `min_velocity_jump` 优化（`16.391 → 8.947 rpm`；[docs/flying-shear-sampling.md](docs/flying-shear-sampling.md)）。
- **三菱官方手册定位与规格流程：** 内置 **89 本三菱官方手册** 目录元数据与 `dl.mitsubishielectric.com` 直链（不内置厂商 PDF 原文与离线全文索引）。`search_plc_manual` 按 BM25 检索章节与 PDF 页码，`read_official_manual_pages` 通过内置 `pypdfium2` 按需下载缓存官方 PDF（单次最多 6 页，可选 PNG 渲染）。规格驱动生成（含配置 `scan_budget_ms`）使用 `get_project_spec` → `update_project_spec` → `confirm_project_spec`（[workflows.md](skills/gxworks-mcp-router/references/workflows.md#规格文档)）。

![从内置目录定位官方手册、按需缓存本地 PDF 并读取指定页的流程](resources/assets/feature-rag.png)

---

<a name="source-setup"></a>

## 从源码运行

开发使用 **Python 3.13**（CI 固定 **3.13.14**），Web 前端需要 **Node.js 22.14+** 与 `npm`。构建 Windows 启动器或 x86 原生适配器（`tools/build_gxworks3_adapter.ps1`、`tools/build_simulator_gateway.ps1`、`tools/build_hardware_reader.ps1`）需要 `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe` 下的 **.NET Framework 4.0 C# 编译器**（[CONTRIBUTING.md](CONTRIBUTING.md#development-environment)、[requirements/README.md](requirements/README.md)）。

```powershell
# 从源码启动 Web 工作台 + MCP
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe

# 仅从源码运行 MCP（无需 Node.js；追加 --dev 启用热重载）
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

追加 `--dev` 可启用 [MCP 热重载](CONTRIBUTING.md#mcp-hot-reload)（[docs/mcp-development.md](docs/mcp-development.md)）。公开源码与发行包不含厂商 PDF 原文与私有事实库（[publication/README.md](publication/README.md)）；构建 Full 发行包需通过 `--dsh-source` 或 `GXWORKS_DSH_SOURCE` 指定 DeepSeek Harness 运行时（[scripts/build_release.py](scripts/build_release.py)）。

---

<a name="limitations"></a>

## 已知限制与 FAQ

**已知限制：**
- **不包含实体 PLC 写入或现场试车。** 所有原生与仿真验证均在软件环境中完成；实体 PLC 接入仅限 Web 工作台通过 MX Component 对 FX3U/FX5U 进行只读监视。
- **GX Works2 后台 COM 已停用。** 旧版后台 COM 与进程内存操作返回 `CAPABILITY_UNSUPPORTED`。源码编辑离线完成，原生编译使用可见 GX Works2 窗口（`CompileInspector`）。
- **GX Works3 适用边界。** 8 款 `SFCPU`/`PSFCPU` 安全机型仅支持创建受保护空白工程；3 款 `RJ72GF15-T2` 远程站仅支持参数。CPU/模块参数当前只读，暂不支持无头 SFC 合成；`author_gx3_fbd` 当前在 FX5U/R04CPU 准入 45 块、FX5UJ/R04ENCPU 准入 6 块，其余 17 款 CPU 拒绝写入。
- **GX Works3 TypeLib 来源说明。** 本地适配器调用授权 GX Works3 安装注册的 `GXW3CallLib` TypeLib；三菱电机对第三方集成的授权状态尚未确认（[INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)）。

<a name="faq"></a>

**常见问题：**
- **能否仅用 GXWorks Agent 来分析、审计和排查已有 PLC 工程？** 可以。离线 `.gxw`（`inspect_gxw_project` → 携 `source_ref` 调用 `get_current_program_info`/`read_network`/`get_diagnostics`，或调用 `read_st_project`/`read_fbd_project`/`read_sfc_project`）与 `.gx3`（`inspect_gx3_project` → `read_gx3_source`/`trace_gx3_device`/`lint_gx3_project`）分析、Git 审阅差异、通信审计和官方 PDF 查页均无需安装三菱软件，也不会修改原文件。
- **与云端 PLC 代码生成器、普通文档 RAG 或 GUI 宏脚本有何不同？** 本项目在本地结合自有 AI Agent 通过 MCP 运行，离线直接解析与增量编辑原生 `.gxw`/`.gx3`/`.pcw` 文件，按 89 本官方手册与机型/扫描规则执行确定性校验，调用原生 GX 软件编译和保存后重开，并在 Simulator2/Simulator3 中以独立行为检查验证逻辑。
- **能否直接向运行中的实体 PLC 下载程序？** 不能。Simulator2 硬编码 `UNIT_SIMULATOR2 (0x30)`，Simulator3 运行隔离副本，实体 PLC 接入为只读监视；下载前务必在官方 GX 软件中复核并写入。

---

## 安全提示、许可证与支持

**工程访问保护。** 请仅处理有权访问的工程。禁止利用本项目解除或绕过工程口令、POU 块口令或其他访问限制。遇到保护提示时，请联系工程所有者，通过三菱官方工具办理授权。

实机调试前，必须结合实际 CPU、接线、运行模式与机械行程复核生成逻辑，并在对应 GX 编辑器中校验后通过官方软件下载。急停、安全互锁与超程保护必须由独立硬件安全回路或安全系统实现。

原作者 [Arienax](https://github.com/Arienax)。基于 [AGPL-3.0-only](LICENSE) 许可，标注部分适用 [第 7 条附加条款](ADDITIONAL-TERMS.md)。详见 [LICENSE-SCOPE.md](LICENSE-SCOPE.md)、[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [NOTICE](NOTICE)。[参与贡献](CONTRIBUTING.md) · [反馈问题](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ 请作者喝杯咖啡

如果 GXWorks Agent 帮你省下了时间，欢迎在 [爱发电](https://ifdian.net/a/arienax) 支持，或用微信扫描下方赞赏码请我喝杯咖啡。感谢支持！

<img src="resources/assets/wechat-reward.jpg" width="320" alt="微信赞赏码">

## 合作

如果你想一起开发新功能，或将 GXWorks Agent 与其他工具集成，欢迎联系 Arienax（[Arienax1226@gmail.com](mailto:Arienax1226@gmail.com)）。
