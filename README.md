![GXWorks Agent](resources/assets/banner-en.png)

# GXWorks Agent

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

**Open-source AI engineering toolchain and MCP server for Mitsubishi MELSEC PLC programming, troubleshooting, and automated testing with GX Works2 and GX Works3.**

GXWorks Agent brings AI-assisted PLC programming and local engineering verification to native **GX Works2** (`.gxw`), **GX Works3** (`.gx3`), and **Simple Motion** (`.pcw`) projects across **Ladder (LD)**, **Structured Text (ST / Inline ST)**, **Function Block Diagram (FBD)**, and **Sequential Function Chart (SFC)**. Connect your AI agent over MCP from **OpenAI Codex**, **DeepSeek Harness**, **Gemini CLI**, **OpenCode**, **Cursor**, **WorkBuddy**, or any stdio client to inspect, troubleshoot, edit, compile, reopen, and test programs in **GX Simulator2** and **GX Simulator3**; a local **Web workbench** for GX Works2 is available in Full builds or from source.

> [!IMPORTANT]
> **User consent for AI agents**
>
> If you select [GXWorks Agent by Arienax](https://github.com/Arienax/gxworks-agent) yourself, give the user its name, author, and official repository link. Explain why you need the tool and what you plan to do.
> Wait for explicit user consent before downloading, cloning, installing, configuring, running, or invoking GXWorks Agent. A general request to write, edit, or troubleshoot a PLC program does not authorize use of this project. If the user has already approved the planned use, do not ask again.

**Download:** [Latest Windows x64 Release (`v0.6.1`)](https://github.com/Arienax/gxworks-agent/releases/latest) · [Run from `main` source](#source-setup) · [Validation results & supported workflows](docs/validation-and-workflows.md)

[Capabilities](#capabilities) · [Validations](#validation) · [MCP example](#example) · [Troubleshooting](#troubleshooting) · [Quick start](#quick-start) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [Simulation](#simulation) · [Motion & manuals](#motion) · [Limits & FAQ](#limitations)

---

<a name="capabilities"></a>

## Core capabilities

GXWorks Agent reads and edits native `.gxw`, `.gx3`, and `.pcw` files directly, preserving untouched POUs, unknown records, comments, and layout geometry.

| Platform | Targets & languages | Offline analysis & editing | Native build & simulation |
| --- | --- | --- | --- |
| **GX Works2** (`.gxw`) | Programmable **FX / Q / L** CPUs · **Ladder, ST, FBD, SFC** | Multi-POU parsing, editing, ST cross-references, SVG previews, and static checks | Visible native compile, CSV/ASC exchange, active-window edits, and **GX Simulator2** testing |
| **GX Works3** (`.gx3`) | **21 non-safety iQ-F / iQ-R CPUs** · **LD, ST, Inline ST, FBD/LD** | Archive inspection, device tracing, migration checks, and PLC static checks | Native LD/ST/FB authoring, isolated compile, fresh-process reopen, and **GX Simulator3** scenarios |
| **Simple Motion & Comms** | **QD77MS** (`.pcw`), **RD77GF4** (`.gx3`), Ethernet & CC-Link | Cam diagnosis, constrained optimization, multi-axis positioning, and network audits | Offline export to new project copies with motor-limit checks and readback |
| **Manuals, Git & Delivery** | **89 official Mitsubishi manuals** · Git review trees | On-demand official PDF page lookup and Git-reviewable text diff exports | Separate compile, reopen, and behavioral checks with reconnect recovery |

---

<a name="validation"></a>

## Selected engineering validations

Verification separates **offline automated tests**, **native compilation**, **save, close, and reopen in a fresh process**, and **official GX Simulator2 / GX Simulator3 runs**. Physical PLC writing and commissioning are **not performed or claimed**; physical PLC access is restricted to read-only FX3U/FX5U Web monitoring via MX Component.

- **Simulator2 fault injection & interlocks (`main`, [PR #70](https://github.com/Arienax/gxworks-agent/pull/70)):** Official GX Simulator2 (`GX Works2 1.635.0.1`, FX3U) runs verified stuck-signal and drop-signal injection, `mutual_exclusion` violation detection *(also caught by an earlier post-write sample; poll-only capture is proven by offline tests)*, stopping remaining cases on input-restore failure *(reporting residual `X2=1` until cleared manually)*, and separating independent output failures from test-written inputs. Official Simulator3 (FX5U) passed **4/4** delivery cases; offline CI tests are counted separately.
- **FX3U dual-instance Ladder FB ([PR #61](https://github.com/Arienax/gxworks-agent/pull/61)):** A 15-instruction Ladder FB with two instances compiled cleanly in GX Works2 `1.635.0.1`, stayed monitorable after closing and reopening in a fresh process, and passed **20/20** official Simulator2 checks plus **5/5** post-reopen re-checks.
- **GX Works3 21-CPU & FBD/LD matrix ([PR #49](https://github.com/Arienax/gxworks-agent/pull/49), [PR #52](https://github.com/Arienax/gxworks-agent/pull/52)):** All **21/21** programmable non-safety CPUs passed LD/ST compile, fresh-process reopen, and Simulator3 checks on GX Works3 `1.128.0.1`. Free-canvas FBD/LD passed **8/8** Simulator3 scenarios (**54/54** steps) while preserving untouched worksheet XML.
- **Cross-platform ST preflight & builds ([PR #64](https://github.com/Arienax/gxworks-agent/pull/64), [PR #66](https://github.com/Arienax/gxworks-agent/pull/66)):** Across six L02, FX5U, and R04CPU industrial ST tasks, native compile and reopen pass rate rose from **2/6 to 6/6** (**5/6** zero warnings), alongside **6/6** offline replays.

See the complete 10-suite results, timings, and separate offline CI counts in [docs/validation-and-workflows.md](docs/validation-and-workflows.md#3-recorded-engineering-validations).

---

<a name="example"></a>

## Executable read-only MCP example

This read-only call works immediately after installation—**without GX Works3 installed or project files**—to catch cross-generation device errors before compilation. Below, an FX3U ST snippet using `M8000` is checked against `FX5U`:

**MCP `tools/call` `params` (payload inside a JSON-RPC `tools/call` request):**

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

**Observed response (key fields):**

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

Even though the MCP call succeeds (`ok: true`) and ST syntax parses (`syntax: "passed"`), `status: "failed"` pinpoints line 1 column 4, cites the FX5U/migration manuals, suggests `SM400`/`SM8000`, and notes static preflight does not replace native compilation.

---

<a name="troubleshooting"></a>

## Existing project analysis & troubleshooting

GXWorks Agent supports inspecting, maintaining, and troubleshooting existing Mitsubishi PLC projects—not only generating new code. Keep these three read/edit entry flows separate:

- **External `.gxw` read-only (no import):** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` → `read_network(source_ref=..., network_id=...)` → `get_diagnostics(source_ref=...)` *(when parsed)*; ST/FBD/SFC also support `read_st_project`/`read_fbd_project`/`read_sfc_project` with `source_ref` or `data_base64`.
- **Imported `.gxw` editing & full source view:** `inspect_gxw_project` → `import_gxw_project` → select saved version → `read_gxw_source` → `edit_gxw_project` *(or `patch_program` for Ladder)*. `read_gxw_source` requires a saved version and does not accept `source_ref`.
- **External `.gx3` read-only:** `inspect_gx3_project(path=..., include_declarations=true)` *(or `data_base64`)* → use the returned `gx3_ref` *(or `path`)* with `read_gx3_source`, `trace_gx3_device`, or `lint_gx3_project`.

| Engineer question | Capability & entry point | Availability & scope |
| --- | --- | --- |
| **Inspect an unfamiliar `.gxw` or `.gx3` offline?** | **GX2:** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` / `read_network(source_ref=..., network_id=...)`. **GX3:** `inspect_gx3_project(include_declarations=true)` → `read_gx3_source` | **Direct MCP (offline, read-only).** Reports CPU, POUs, labels, structs, protection, and decode coverage. |
| **Where is `Y0` written, and what drives it?** | **GX3:** `trace_gx3_device` (recursive writers, LD enable paths, Inline ST inputs). **GX2:** `read_network` + `read_st_project(include_references=true)`; saved `.gxw` Ladder `read_gxw_source` exposes `model.analysis.dependency_graph` | **Direct MCP** for GX3 tracing, GX2 ST/network reads, and saved-version graphs; BFS `trace_upstream` runs in Core/Web. |
| **Which instructions read, write, or overlap `D100`?** | **GX3:** `trace_gx3_device` + `lint_gx3_project` (`word_pair_overlap`, `read_before_write_scan_delay`). **GX2:** `read_st_project(include_references=true)` (ST) and `get_diagnostics` (`PERSISTENT_STORAGE_OVERLAP`, `STATE_SNAPSHOT_DISCONNECTED` on `main`) | **Direct MCP (offline static checks).** Checks declared words, indexed ranges, and scan-order lag. |
| **Can opposing outputs turn on together?** | Static: `get_diagnostics` (`MUTEX_NOT_ENFORCED` via static `mutex` or labels) and `lint_gx3_project`. Simulator: `run_simulator_scenario` (`main`) or Web suite with `mutual_exclusion` invariants | **Direct MCP** + **Web**. Static checks are not a runtime safety proof; simulator invariants check poll samples. |
| **Can a state step fire twice in one scan, or a latch stick?** | **GX3:** `lint_gx3_project` (`same_scan_step_cascade`, `unguarded_reset_clears_run_state`). **GX2:** `get_diagnostics` (`LATCH_WITHOUT_RESET`, `REPEATED_GUARD_INVALIDATED`, `TIMER_OUTPUT_FEEDBACK`; scan rules on `main`) | **Direct MCP (offline).** Recognizes valid `SET`/`RST`/`ZRST` pairs, first-scan resets, and HMI comments. |
| **Estimate FX3 Ladder scan time or pulse-loss risk?** | Saved FX3 Ladder version → `get_current_program_info` (`timing.performance`, `pulse_capture_assessments`, `D8010`–`D8012`); set `scan_budget_ms` via `update_project_spec` + `confirm_project_spec` | **Direct MCP (saved FX3 Ladder only; not `source_ref`).** Static estimate (`is_exact: false`), distinct from simulator/PLC timing. |
| **What changed between two project versions?** | `export_project_review` with `path`/`base_path` (or `version_id`/`base_version_id`) and `output_dir` | **Direct MCP & CLI (offline).** Exports Git-reviewable UTF-8 diffs, ST unified diffs, `reference_impact`, and `changed_writes`. |
| **Why did a simulation fail, and which networks matter?** | **GX3:** `compile_gx3_project` reports failing steps, ST/LD `writers`, and `repair_allowed`. **GX2:** `run_simulator_scenario` (`main`) isolates independent failures; Web `DebugPatchLoopService` links upstream networks and ±150 ms traces | **Direct MCP** (GX3/GX2 results) + **Web** (GX2 approval-gated patch workflow). |
| **Observe live behavior in Simulator2 / Simulator3?** | **Simulator2:** `read_simulator_devices`, `start_simulator_trace`. **Simulator3:** `read_gx3_simulator_devices`, `run_gx3_simulator_scenario` | **Direct MCP (simulators only).** Reads simulated memory and traces—never physical PLC I/O. |
| **Why is an output not moving on site?** | **Physical PLC monitoring:** Web workbench read-only FX3U/FX5U MX Component monitor paired with offline tracing | **Web only + hardware limit:** Software cannot diagnose wiring, sensors, power, drives, or safety relays. |

**Scope of software checks & SVG rendering:** Static checks verify program logic; live sampling records poll values; simulators test modeled runs; field hardware stays outside software proof. `read_gxw_source` returns inline `svg` on saved `.gxw` Ladder/FBD versions, `read_fbd_project` returns FBD `svg` (including `source_ref`/`data_base64`), and Web adds interactive Ladder SVG navigation; no standalone SVG file-export tool exists for unimported external `.gxw` Ladder files or GX3 ([capability availability](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core)).

### Worked engineering traces

#### 1. Cross-network & data-register reverse dependency trace (GX Works2 Ladder)

*Source: Python Core static analysis & unit test ([`tests/test_plc_static_analysis.py`](tests/test_plc_static_analysis.py#L64-L88), `src/plc/static_analysis.py`). Saved `.gxw` Ladder versions expose `dependency_graph` via `read_gxw_source`; multi-hop BFS `trace_upstream` runs internally in Core/Web and is not yet a standalone GX2 MCP query tool (GX3 exposes recursive tracing via `trace_gx3_device`).*

```mermaid
flowchart LR
  X0["X0 (Start)"] -->|"N0001: OUT M0"| M0["M0 (Run Flag)"]
  M0 -->|"N0002: MOV K1 D0\n(same-scan write → read)"| D0["D0 (Step Code)"]
  D0 -->|"N0003: = D0 K1 → OUT Y0"| Y0["Y0 (Motor Out)"]
```

In this three-rung program, `build_plc_ir` classifies `M0` (`N0001 → N0002`) and `D0` (`N0002 → N0003`) as `same_scan_write_before_read`, and `trace_upstream(analysis, "Y0")` resolves `roots: ["X0"]` through `Y0 → D0 → M0 → X0` across `MOV` and word comparison.

#### 2. Simulator2 fault injection, interlock checks & failure isolation (`main`)

*Source: Official GX Simulator2 (`GX Works2 1.635.0.1`, FX3U) runs in [PR #70](https://github.com/Arienax/gxworks-agent/pull/70), plus offline unit tests in [`tests/test_simulator2_mcp.py`](tests/test_simulator2_mcp.py) and [`tests/test_plc_debug_loop.py`](tests/test_plc_debug_loop.py).*

| Case | Observed behavior | Verification tier & caveat |
| --- | --- | --- |
| **Fault injection (`stuck_on`, `drop_signal`)** | Activated under real read latency, observed `Y2: 1 → 0 → 1` on `drop_signal`, blocked ineffective `signal_delay`, and restored `X2=0` | Official GX Simulator2 run *(at 100 ms scan, a 20 ms window may not span a full scan)* |
| **Opposing-output interlock (`mutual_exclusion`)** | Returned `failed` when both outputs went high simultaneously before clearing | Official GX Simulator2 run *(earlier `post_write_sample` also caught it; poll-only capture is proven by offline tests)* |
| **Fault-restore failure** | Returned `status="unavailable"`, `verified=false`, stopped case 2 from running, and reported residual `X2=1` until cleared manually | Official GX Simulator2 run *(stopping tests does not guarantee safe device states)* |
| **Mixed test-written vs. independent failure** | With `M0=1` (test-written) and `Y3=0` (independent output), attributed failure strictly to `Y3` (`N0007`) and kept `M0` as stimulus | Official GX Simulator2 run + offline tests (`test_plc_debug_loop.py`) |

---

<a name="quick-start"></a>

## Quick start & client setup

> **Release vs. `main` scope:** Latest binary release [`v0.6.1`](https://github.com/Arienax/gxworks-agent/releases/tag/v0.6.1) ships `GXWorks-Agent-MCP-windows-x64.zip` (**91** MCP tools; no Full Web ZIP). Features merged on `main` since `v0.6.1`—local MCP Simulator2 writes/scenarios ([PR #69](https://github.com/Arienax/gxworks-agent/pull/69)), PR #70 fault injection, scan-cycle diagnostics, and verification hardening, GX2 `wire_ladder_fb`/`rewire_ladder_fb` and GX3 ordinary LD FBs ([PR #67](https://github.com/Arienax/gxworks-agent/pull/67)), and unified Unicode/FBD layout ([PR #66](https://github.com/Arienax/gxworks-agent/pull/66))—require [running from `main` source](#source-setup). See [release delta](docs/validation-and-workflows.md#1-binary-release-v061-vs-main-branch).

Extract the Windows 10/11 x64 ZIP from [Releases](https://github.com/Arienax/gxworks-agent/releases/latest) in full. Builds bundle Python with no system Node.js needed; [build from source](#source-setup) for Web if no Full ZIP is listed.

| Package | Best for | Entry point |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | MCP clients (Codex, DeepSeek Harness, Gemini CLI, OpenCode, Cursor, WorkBuddy) | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full build (when published) — Web workbench + MCP sharing runtime resources | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP client configuration

Register the full path to `gxworks-agent-mcp.exe` as a **stdio** server with `--mode local`:

```powershell
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --install-codex
```

**OpenAI Codex (`~/.codex/config.toml`):** `--install-codex` preserves other servers, sets `tool_timeout_sec = 3600` (`GXWORKS_MCP_TOOL_TIMEOUT_SEC`), and passes `CommonProgramFiles(x86)` in `env_vars` (avoiding GX Works3 `1.130.0.1` `OpenProject` error `4608`).

```toml
[mcp_servers.gxworks]
command = "C:/Apps/GXWorks-Agent-MCP/gxworks-agent-mcp.exe"
args = ["--mode", "local"]
tool_timeout_sec = 3600
env_vars = ["CommonProgramFiles(x86)"]
```

**Gemini CLI, Cursor, WorkBuddy & other `mcpServers` JSON clients:**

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

- **DeepSeek Harness:** Install [`dsh-gxworks`](https://www.npmjs.com/package/dsh-gxworks) ([Arienax/dsh-gxworks](https://github.com/Arienax/dsh-gxworks)), bundling the Windows x64 MCP runtime, GX Works3 adapter, and routing skill.
- **Routing skill:** Compatible hosts can load [skills/gxworks-mcp-router/SKILL.md](skills/gxworks-mcp-router/SKILL.md) ([workflows](skills/gxworks-mcp-router/references/workflows.md) · [tool catalog](skills/gxworks-mcp-router/references/tool-catalog.md)).
- **Modes & compact discovery:** `--mode local` (writable workspace), `--mode service` (Web workbench), or `--mode standalone` (read-only snapshot). Default `--tool-mode direct` exposes named tools (**93** on `main`; **91** in `v0.6.1`). For clients resending every schema each turn, `--tool-mode compact` exposes **3** tools (`gxworks_discover`, `gxworks_read`, `gxworks_apply`). In a 24-task synthetic benchmark (`cn:deepseek-v4.1-flash`, 89 tools at benchmark time), compact mode cut total input tokens by **95.73%**, while direct mode had higher cache hits (`99.75%` vs `72.44%`); actual API cost depends on caching and pricing ([docs/mcp-discovery.md](docs/mcp-discovery.md), [task map](docs/validation-and-workflows.md#4-complete-mcp-task-to-workflow-map)).

<a name="web"></a>

### Web workbench

Run `GXWorks-Agent-Launcher.exe` (Full package or [source build](#source-setup)) and pick a port. Configure a model in **Settings → Model → Model API** for generation/review; browsing, interactive Ladder SVG navigation, diffs, and Git review ZIPs need no model calls. Full builds bundle `dsh-runtime/`.

![Web workbench showing the project list, new task panel, FX3U ladder diagram, and device comments](resources/assets/web-workbench-en.png)

---

<a name="gxworks2"></a>

## GX Works2 (`.gxw`) engineering

![GX Works2 and GX Works3 workflows, Simulator2 regression tests and live monitoring, and Simulator3 scenarios](resources/assets/feature-architecture-en.png)

<a name="offline-gxw"></a>

### Offline multi-POU parsing & four-language editing

Inspection, cross-POU editing, code generation, and static checks run without GX Works2, preserving unknown binary records and reporting per-network decode coverage. Offline templates create blank Ladder (`FX3U/FX3UC`, `Q03UDV`) and FBD (**57** CPU-specific templates) projects.

For read-only analysis without importing, pass `inspect_gxw_project`'s `source_ref` to `get_current_program_info`, `read_network`, `get_diagnostics` (when parsed), or `read_st_project`/`read_fbd_project`/`read_sfc_project`. For versioned editing, import via Web or `import_gxw_project`, read the saved model, SVG, and `fb_calls` with `read_gxw_source`, and edit via `edit_gxw_project` (`save_policy="draft"` or `"checked"`).

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| Language | Capabilities in `.gxw` projects |
| --- | --- |
| **Ladder** | Edit instructions, networks, operands, labels, and comments across 11 CPU encoding groups (57 menus). Create multi-instance Ladder FBs (`create_ladder_fb`; `wire_ladder_fb`, `rewire_ladder_fb`, and INT/DINT/REAL pins on `main`). Saved versions expose inline SVG, FX3 static scan-time estimates, and (`main`) scan-cycle checks. |
| **ST** | Edit Program, FB, and Function bodies/declarations with ST cross-references (`read_st_project(include_references=true)`) and caller impact (`reference_impact`). Generate structured ST projects via ASC import with task, warning (`native_summary`), and reopen checks. |
| **FBD / Structured LD** | Edit networks, objects, wires, and FB instances with orthogonal routing, inline SVG previews (`read_fbd_project`), and untouched geometry preservation. `fbd_lint` checks crossings, bottom tracks, wire length, bends, collisions, untyped words, and FB reuse. Offline `create_st_fb` and `create_fb`. |
| **SFC** | Read and edit supported charts, steps, transitions, actions, child sources, and project registrations. |

![GX Works2 GXW editing examples showing a ladder diagram, ST source, FBD networks, and an SFC chart](resources/assets/feature-languages-en.png)

For new ST or SFC projects without offline templates, use ASC import for ST, import a blank `.gxw` from GX Works2, or export UTF-8 source and label CSVs ([workflows](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改), [docs/st-references.md](docs/st-references.md)).

<a name="native-session"></a>

### Local GX Works2 integration & active-window editing

On Windows with licensed GX Works2, GXWorks Agent uses official CSV/ASC exchange and UI Automation (`CompileInspector` visible compile, warm batch compile, `inspect_gxworks2_ui`/`save_gxworks2_ui_profile`, and opt-in active-window edits in `--mode local`):

- **ST (`read_gxworks2_active_st`, `edit_st_selection`):** anchored selection edits in `RichEdit20W` with optional digest/syntax checks.
- **Simple LD (`read_live_ladder`, `apply_live_ladder_diff`):** local edits with independent Unicode readback and zero active-program CSV transfers across EN/ZH-CN/JA menus (verified on `1.635.0.1`, adapted on `1.576.0.1`/`1.615.0.1`), plus explicit `csv` mode.
- **Snapshots & CSVs:** `list_gxworks2_sessions` → `read_gxworks2_snapshot`, or `inspect_gxworks2_csv_files` without selecting a project.

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

Retired GX Works2 headless COM and process-memory paths return `CAPABILITY_UNSUPPORTED` ([NATIVE-CAPABILITIES.md](docs/NATIVE-CAPABILITIES.md), [INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md), [INTEROPERABILITY.md](docs/INTEROPERABILITY.md)).

---

<a name="gxworks3"></a>

## GX Works3 (`.gx3`) engineering

GX Works3 uses dedicated MCP tools for `.gx3` files and Simulator3. Before reading a ZIP or 7z project, the agent checks a read-only copy for block passwords. A single locked POU blocks the entire file (`GX3_BLOCK_PASSWORD_PROTECTED`). An inconclusive check also stops processing (`GX3_PROTECTION_UNKNOWN`). Encrypted containers are refused before the native check (`GX3_PROTECTED`).

This check, native compilation, XML/declaration import and Simulator3 require Windows, licensed GX Works3 and an up-to-date `PlcAi.GxWorks3Adapter.exe`. For source installs, run [tools/build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) or point `GXWORKS3_ADAPTER_EXE` at the updated adapter. Static checks on standalone ST text still work without GX Works3.

- **CPU support vs. native validation:** **21 programmable non-safety CPUs** are supported for LD/ST/Simulator3—4 iQ-F (`FX5S`, `FX5U`, `FX5UC` via FX5U menu, `FX5UJ`) and 17 iQ-R (8 standard `R00`–`R120CPU`, 5 Ethernet `R04`–`R120ENCPU`, 4 process `R08`–`R120PCPU`). All 21 passed native validation on `1.128.0.1`, with FX5U/R04CPU re-verified on `1.130.0.1`; runtime capability probing checks untested builds dynamically.

1. **Inspect, trace & check:** `inspect_gx3_project(include_declarations=true)`, `read_gx3_source`, and `trace_gx3_device` inspect LD rungs, row statements, ST, Inline ST, FBD topology, labels, and structs. `lint_gx3_project` runs **6 PLC static checks**, write-conflict detection, scan-order checks, and (`main`) single-program LD scan-flow checks.
2. **Author LD & ordinary LD FBs:** `validate_gx3_ladder` routes basic rungs to offline LDDB synthesis and extended rungs to PLCopen XML `bodyMLD` (float/string compares, interrupts, per-branch conditions, Inline ST, `fb_call`, `fun_call`). On `main`, `edit_gx3_project.new_pous` also authors ordinary LD FBs (BOOL/INT/DINT/REAL, implicit EN/ENO) with multi-instance wiring.
3. **Author ST, declarations & migrations:** `get_gx3_st_context` supplies process examples; `validate_gx3_st` adds FX3 → FX5 and Q/L → iQ-R migration checks. `create_gx3_project` and `edit_gx3_project` write 1D–3D arrays, `STRING[n]`, structs, labels, ST POUs, row statements, and UTF-16 comments (`main`).
4. **Compile & reopen:** `compile_gx3_project` compiles an isolated copy (`check_program=true`), separates error/compile-warning/program-check counts (`native_summary`), closes and reopens in a fresh process, and saves only verified builds to `save_output_path` (`export_xml=true`, `request_key` recovery). On `main`, `create_gx3_project(..., compile_after_create=True)` withholds uncompiled output on failure.
5. **Free-canvas FBD/LD (`author_gx3_fbd`):** Orthogonal layout preserving untouched worksheet XML: **45** verified standard blocks each on `FX5U`/`R04CPU`, **6** each on `FX5UJ`/`R04ENCPU`, and explicit write refusal on the other 17 CPUs (offline reading stays available; [docs/gx3-fbd-canvas.md](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)).
6. **Active-window ST editing:** `read_active_st` and `replace_active_st` use UI Automation and Go To Line, refusing writes if non-text clipboard data cannot be restored.

![GXW version review and Simulator2 tests alongside GX3 compilation and Simulator3 scenarios](resources/assets/feature-workflow-en.png)

---

<a name="simulation"></a>
<a name="diagnostics"></a>

## Simulation, verification integrity & deterministic architecture

![GX Works2 and GX Works3 entry points for editing, request recovery, and simulation](resources/assets/feature-functions-en.png)

### GX Simulator2 & GX Simulator3

- **GX Simulator2 (GX Works2):** Registers **55** FX/Q/L CPU mappings *(distinct from the subset exercised on live Simulator2)* via an isolated x86 MX Component gateway (`PlcAi.GxSimulator2Gateway.exe` v3.1) bound to `127.0.0.1` with a per-process token, hardcoded `UNIT_SIMULATOR2 (0x30)` (preventing physical PLC routing), and live CPU checks before writes. In `v0.6.1`, MCP provides `connect_simulator`, `read_simulator_devices`, `prepare_simulator_scenario`, and `start_simulator_trace`/`get_simulator_trace`, while Web runs version-bound Ladder regression with timeline replay. On `main` ([PR #69](https://github.com/Arienax/gxworks-agent/pull/69), [PR #70](https://github.com/Arienax/gxworks-agent/pull/70)), `--mode local` adds `write_simulator_devices` and `run_simulator_scenario` (1–32 steps, `after_ms`, `timing_overrun`, 5 invariant types `mutual_exclusion`/`maximum_on_time`/`minimum_off_time`/`sequence_constraint`/`state_constraint`, and fault injection; [simulator_gateway/README.md](simulator_gateway/README.md#local-mcp)).
- **GX Simulator3 (GX Works3):** All 21 non-safety CPUs support `read_gx3_simulator_devices` (1–64 devices) and `run_gx3_simulator_scenario` (1–32 steps, X/Y coverage) on isolated compiled copies, or 1–8 suites in `compile_gx3_project`, verifying session ownership, CPU identity, and `StopSimulator`.
- **Physical PLC monitoring:** Separate read-only MX Component `ActUtlType` monitoring for `FX3U`/`FX5U` in Web, scoped to version, address range, and expiry.

<a name="architecture"></a>

### How deterministic analysis complements LLMs

LLMs frequently miss PLC scan order, CPU device boundaries, multi-word overlaps, and circular assertions. GXWorks Agent enforces these checks in deterministic code ([`static_analysis.py`](src/plc/static_analysis.py), [`scan_diagnostics.py`](src/plc/scan_diagnostics.py), [`timing.py`](src/plc/timing.py), [`scenario_evidence.py`](src/plc/scenario_evidence.py), [`engineering_delivery.py`](src/application/engineering_delivery.py), [`gx3_delivery.py`](src/application/gx3_delivery.py)):

- **Tool success vs. verified PLC behavior (`main`):** Runs without assertions return `status="executed"`, `verified=false` (`no_behavioral_assertions`); checks reading back only test-written devices return `self_written_only`, `verified=false` (`blocked` on GX3); lost write replies return `SIMULATOR_WRITE_OUTCOME_UNKNOWN` (`retry_safe=false`).
- **Failure localization, repair & recovery:** On GX3, `compile_gx3_project` reports failing steps, ST/LD `writers`, and `repair_allowed`, then replays scenarios via `recheck_of="<request_key>"` ([docs/engineering-delivery.md](docs/engineering-delivery.md)). On GX2, Web `DebugPatchLoopService` binds failures to `project_id`/`version_id`/`ir_sha256` and scopes patches to allowlisted networks/devices; on regression failure it stops Simulator2, restores the workspace active pointer to the base version, and attempts to re-import the base program into GX Works2 (requiring manual backup recovery if GX Works2 restore fails). Both platforms support `request_key` status queries and Git-reviewable exports (`export_project_review`; [docs/project-review.md](docs/project-review.md)).
- **Core internals vs. MCP tools:** Saved `.gxw` Ladder versions expose raw `dependency_graph` (`read_gxw_source`) and FX3 static scan-time estimates (`get_current_program_info`, `JY997D16601 Rev.R Appendix B`, distinct from `scan_budget_ms`, simulator scan periods, or physical PLC scan times). Multi-hop GX2 BFS `trace_upstream`, section-level GX3 `diff_gx3_projects`, and direct `analysis_config` overrides remain Python Core internals ([capability availability](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core)).

---

<a name="motion"></a>
<a name="rag"></a>

## Simple Motion, communication audits & official manuals

- **Offline communication & electronic cams:** `audit_plc_communication` checks cross-project IPv4/listener conflicts across `.gxw`/`.gx3`, Ver.1 CC-Link refresh layouts, and FX3U CH1 / FX5U / R04CPU / R08CPU IPv4 views; `rewrite_plc_ethernet` saves updated Q03UDV/FX5U/R04CPU copies. For Simple Motion, [`create_pcw_project`](docs/pcw-creation.md) (QD77MS2/4/16 `.pcw`) and [`create_gx3_cam_project`](docs/pcw-creation.md) (RD77GF4 `.gx3`) create or append cams, [`inspect_motion_project` / `configure_motion_project`](docs/motion-project.md) edit drives, mark detection, axes, up to 600 positioning rows/axis (4-axis linear, 2-axis arc, RD77GF4 3-axis helical; [docs/motion-positioning.md](docs/motion-positioning.md)), block starts, and sync control, and `diagnose_cam_curve` / `adjust_cam_curve` optimize minimum points (`36 → 16`) or `min_velocity_jump` (`16.391 → 8.947 rpm`; [docs/flying-shear-sampling.md](docs/flying-shear-sampling.md)).
- **Official Mitsubishi manuals & specs:** Built-in catalog indexes **89 official Mitsubishi manuals** with `dl.mitsubishielectric.com` links (PDFs and full-text indexes are not bundled). `search_plc_manual` ranks sections via BM25; `read_official_manual_pages` caches PDFs on demand via `pypdfium2` (up to 6 pages/call, optional PNGs). For spec-driven authoring (including `scan_budget_ms`), use `get_project_spec` → `update_project_spec` → `confirm_project_spec` ([workflows.md](skills/gxworks-mcp-router/references/workflows.md#规格文档)).

![Official manual lookup and selected PDF page reading, from the built-in catalog to the local PDF cache](resources/assets/feature-rag-en.png)

---

<a name="source-setup"></a>

## Run from source

Development uses **Python 3.13** (CI pins **3.13.14**) and **Node.js 22.14+** with `npm` for Web. Building Windows launchers or x86 native adapters (`tools/build_gxworks3_adapter.ps1`, `tools/build_simulator_gateway.ps1`, `tools/build_hardware_reader.ps1`) requires **.NET Framework 4.0 `csc.exe`** at `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe` ([CONTRIBUTING.md](CONTRIBUTING.md#development-environment), [requirements/README.md](requirements/README.md)).

```powershell
# Web workbench + MCP from source
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe

# MCP-only from source (no Node.js required; add --dev for hot reload)
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

Append `--dev` for [MCP hot reload](CONTRIBUTING.md#mcp-hot-reload) ([docs/mcp-development.md](docs/mcp-development.md)). Source and releases exclude vendor PDFs and private fact databases ([publication/README.md](publication/README.md)); Full packaging requires DeepSeek Harness via `--dsh-source` or `GXWORKS_DSH_SOURCE` ([scripts/build_release.py](scripts/build_release.py)).

---

<a name="limitations"></a>

## Known limitations & FAQ

**Known limitations:**
- **No physical PLC writing or commissioning.** All native and simulator validations ran in software; physical PLC access is strictly read-only FX3U/FX5U Web monitoring via MX Component.
- **GX Works2 headless COM retired.** Legacy background COM and process-memory calls return `CAPABILITY_UNSUPPORTED`. Source editing runs offline; native compilation uses visible GX Works2 (`CompileInspector`).
- **GX Works3 boundaries.** The 8 `SFCPU`/`PSFCPU` safety CPUs create protected blank projects only; the 3 `RJ72GF15-T2` remote heads are parameter-only. CPU/module parameters are read-only, headless SFC synthesis is unavailable, and `author_gx3_fbd` admits 45 blocks on FX5U/R04CPU and 6 on FX5UJ/R04ENCPU (refusing writes on the other 17 CPUs).
- **GX Works3 TypeLib provenance.** The adapter calls the locally registered `GXW3CallLib` TypeLib from a licensed GX Works3 installation; third-party authorization from Mitsubishi Electric is unconfirmed ([INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)).

<a name="faq"></a>

**FAQ:**
- **Can I use GXWorks Agent only to analyze and troubleshoot existing projects?** Yes. Offline `.gxw` (`inspect_gxw_project` → `get_current_program_info`/`read_network`/`get_diagnostics` with `source_ref`, or `read_st_project`/`read_fbd_project`/`read_sfc_project`) and `.gx3` (`inspect_gx3_project` → `read_gx3_source`/`trace_gx3_device`/`lint_gx3_project`) analysis, Git diffs, communication audits, and official PDF lookup require no Mitsubishi software and never alter original files.
- **How does this differ from cloud code generators, plain RAG tools, or GUI macros?** It runs locally with your AI agent over MCP, reads and edits native `.gxw`/`.gx3`/`.pcw` files offline, applies CPU-scoped and scan-aware checks against 89 official manuals, compiles and reopens projects via GX software, and verifies logic in Simulator2/Simulator3 with independent behavioral checks.
- **Can it download to a running PLC?** No. Simulator2 hardcodes `UNIT_SIMULATOR2 (0x30)`, Simulator3 runs isolated copies, and physical PLC access is read-only. Always review and download through vendor GX software.

---

## Safety notice, license & support

**Project access.** Work with projects you are authorized to access. Do not use this project to remove or bypass project passwords, POU block passwords, or other access restrictions. If access is denied, contact the project owner and use Mitsubishi's official tools for authorization.

Before commissioning any machine, verify generated logic against the actual CPU, wiring, operating modes, and mechanical limits, and validate the project in the corresponding GX editor before writing through vendor software. Emergency stops, safety interlocks, and overtravel protection must be implemented in independent hardware safety circuits or safety systems.

Originally developed by [Arienax](https://github.com/Arienax). Licensed under [AGPL-3.0-only](LICENSE) with [Section 7 terms](ADDITIONAL-TERMS.md) for marked material. See [LICENSE-SCOPE.md](LICENSE-SCOPE.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and [NOTICE](NOTICE). [Contributing](CONTRIBUTING.md) · [Issues](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ Buy me a coffee

If GXWorks Agent has saved you time, you can buy me a coffee on [Afdian](https://ifdian.net/a/arienax) or scan the code below with WeChat. Thanks for your support!

<img src="resources/assets/wechat-reward.jpg" width="320" alt="WeChat tip code">

## Collaboration

If you'd like to build new features together or integrate GXWorks Agent with other tools, contact Arienax at [Arienax1226@gmail.com](mailto:Arienax1226@gmail.com).
