![GXWorks Agent](resources/assets/banner-en.png)

# GXWorks Agent

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

GXWorks Agent is an engineering toolkit for Mitsubishi PLCs. Connect your own model over MCP, or use the bundled Web workbench for GX Works2 projects. It combines CPU-scoped engineering knowledge, deterministic semantic checks, versioned artifacts, and offline plus native engineering workflows for GX Works2 and GX Works3.

[Quick start](#quick-start) · [Capabilities](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [Diagnostics and simulation](#diagnostics)

<a name="quick-start"></a>

## Quick start

Download a Windows 10/11 x64 release package and extract the entire ZIP. Both executable packages bundle their own Python runtime and require no system Node.js installation. [Downloads](https://github.com/Arienax/gxworks-agent/releases/latest)

| Package | Best for | Entry point |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | Connecting MCP clients such as Codex, Claude Desktop, or DeepSeek Harness | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Using both the Web workbench and MCP with shared runtime resources | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

Register the full path to `gxworks-agent-mcp.exe` as a stdio server with `--mode local`. The commands below start the server, verify the runtime environment, or register it with Codex:

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

| Mode | Behavior |
| --- | --- |
| `local` | Default mode. Runs an independent, writable engineering workspace; pass `--mode local --workspace PATH` for a custom directory. |
| `service` | Connects to a running Web workbench, sharing its projects and approval flow. |
| `standalone` | Opens a read-only saved snapshot with `--workspace PATH --project PROJECT_ID` (a bare `--workspace` also selects this compatibility mode). |

Shorthand flags are `--local`, `--service`, and `--standalone`. In `local` mode, use `list_projects` and `select_project(project_id=...)` to switch to an existing project, or call `create_project` with the target CPU and language (GX Works2 defaults to Ladder). DeepSeek Harness users can pair this with the [dsh-gxworks plugin](https://github.com/Arienax/dsh-gxworks).

<a name="web"></a>

### Web workbench

Launch `GXWorks-Agent-Launcher.exe` from the Full package and select a port. Configure a model under **Settings → Model → Model API** for Direct generation or Design review; browsing projects, reviewing diffs, and exporting artifacts require no model calls.

The Full package bundles `dsh-runtime/` for Web Ladder Design, single-plan analysis, Direct generation, and follow-up edits. It reuses the model settings saved in Web and runs without DSH Desktop, a separate DSH account, or system Node.js. ST, FBD, and SFC follow their respective model pipelines. See the [contributor guide](CONTRIBUTING.md#development-environment) for source setup.

![Web workbench showing the project list, new task panel, FX3U ladder diagram, and device comments](resources/assets/web-workbench-en.png)

<a name="capabilities"></a>

## Capability overview

![GXWorks Agent architecture showing the MCP and Web entry points, GX Works2 and GX Works3 project paths, and their simulators](resources/assets/feature-architecture-en.png)

| Platform and CPU | Offline source and checks | Native engineering | Simulation and monitoring |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · programmable FX / Q / L | Offline parsing, editing, and checks for Ladder, ST, FBD, and SFC | Local integration for GX Works2 `1.576A+`. Persistent visible ST/FBD sessions target the `1.635M` desktop. | Ladder version tests and read-only Simulator2 traces for registered CPUs |
| GX Works3 `.gx3` · iQ-F / iQ-R and other recognized targets | Read LD, ST, Inline ST, declarations, and partial FBD topology. Edit supported LD/ST and check ST migration. | Project creation follows the installed CPU and language menus. FX5U/R04CPU are the main end-to-end test targets. L04HCPU/R16NCCPU have been verified for Ladder creation. | Read-only Simulator3 sampling for compiled FX5U/R04CPU projects |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

<a name="offline-gxw"></a>

### Existing projects offline

Project parsing, source editing, code generation, and semantic analysis work without GX Works2 installed. Offline edits preserve unknown records and report editable scope per source; creating a new native `.gxw` project requires a compatible local installation.

1. **Import a project:** Drop a `.gxw` file into the Web chat or choose **Import GXW**. In MCP `local` mode, call `inspect_gxw_project` first and then `import_gxw_project` (specify `program` when a file contains multiple ordinary Programs).
2. **Edit across POUs:** Switch freely between Ladder/FBD Programs, ST FBs, and ST FUNCTIONs within the same project. In MCP, read the editing model with `read_gxw_source`, then submit source, declaration, and comment edits together via `edit_gxw_project` against a `version_id`.
3. **Review and save:** Review per-source diffs and save a new version (`save_policy="draft"` keeps diagnostics for iteration; `checked` blocks newly introduced errors), then download `program.gxw` to continue downstream work.

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| Language | Typical GXW edits |
| --- | --- |
| Ladder | Edit existing instructions and networks, operands, labels, and comments |
| ST | Edit Program, FB, and FUNCTION bodies and declarations; check affected callers when interfaces change |
| FBD | Edit networks, objects, connections, and existing FB instances; use `create_fbd_candidate` with `operation="create_st_fb"` to create an ST FB or `operation="import_library"` to transfer supported ST library implementations (excluding FBD library bodies) |
| SFC | Edit supported charts, steps, transitions, actions, child sources, and project registrations |

![GX Works2 GXW editing examples showing a ladder diagram, ST source, FBD networks, and an SFC chart](resources/assets/feature-languages-en.png)

New `.gxw` projects default to simple projects for Ladder/SFC and structured projects for ST/FBD. Available combinations follow GX Works2 menus: FX1 supports simple Ladder/SFC; other programmable FX targets support structured ST/FBD; Q/L also support simple ST and structured Ladder where the project type allows (parameter-only targets have no program editing). See the [four-language workflows](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改).

<a name="native-session"></a>

### Local GX Works2 integration

Offline parsing, editing, code generation, and checks run without GX Works2. For local `.gxw` creation, compilation, program checks, and saving, the integration targets **GX Works2 1.576A and later (`1.576A+`)**. These workflows were tested on **1.576A**, **1.615R**, and **1.635M**. Persistent visible ST/FBD sessions currently target the **1.635M** interactive Windows desktop.

On `1.635.0.1`, **226** default legal CPU/language combinations across 57 programmable menus (42 Q, 5 L, 10 FX and 69 concrete models) were verified for project creation, authoring and editing, compilation, program checks, saving, and cold reopen. [Release notes](CHANGELOG.md)

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2' --verify-project 'D:\Projects\Sample.gxw'
```

Use the same commands as MCP tools. `inspect_native_environment` checks the local setup and accepts an optional `installation`. `configure_native_environment` configures the setup and also accepts an optional `verify_project`.

When an eligible candidate is saved and a compatible native path is available, delivery automatically attempts native compilation, public program checks, save, and cold reopen. Inspect `compilation.acceptance` (or the version's `gx_compile`), `public_check`, `native_save`, and `cold_reopen` separately: advisory public findings still allow offline `.gxw` delivery (with save/reopen marked `not_run`); failed compilations keep a downloadable diagnostic candidate without overwriting the active version; when native GXW creation is unavailable, fallback outputs provide Ladder CSVs, ST text and labels, or structured FBD/SFC candidates.

`compile_project` builds Core artifacts, while `validate_project(native=true)` checks an isolated copy of a saved `.gxw` without altering its stored build. To explicitly compile, save, and cold-reopen an existing version as a new version, pass the following plan to `execute_native_engineering`:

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

Visible sessions use `plan.mode="live"`, `plan.schema_version=1`, and `plan.commands`, with `plan.session_action` (`start` / `continue` / `end` / `rebind`) and `plan.session_id` for session lifecycle management, `plan.controls` for pacing and revision checks, and `get_native_engineering_session` to inspect live state and revision. See the [background and visible workflows](skills/gxworks-mcp-router/references/workflows.md#gxw-后台编译与持续可见编辑).

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 uses a dedicated MCP file workflow. Standard Web project creation continues to use GX Works2. Offline inspection and checks work without the vendor software. For 7z-packed `.gx3` files, a source MCP-only environment also needs `py7zr` from [requirements/web.txt](requirements/web.txt). Local native operations require Windows, GX Works3, and `PlcAi.GxWorks3Adapter.exe`. The release packages currently omit this adapter. Build it with [build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) or point `GXWORKS3_ADAPTER_EXE` to an existing compatible copy.

**CPU coverage.** Project creation queries and caches the installed GX Works3 CPU catalog and looks up the languages available for the selected CPU. Core checks cover iQ-F models such as FX5U, FX5UC, FX5UJ, and FX5S, and iQ-R models such as R04CPU. FX5U and R04CPU are the main end-to-end test targets on GX Works3 `1.128.0.1`, covering project creation, compilation, save, and cold reopen. L04HCPU and R16NCCPU have been verified for native Ladder creation. Simulator3 sampling targets FX5U and R04CPU.

1. **Inspect and lint.** Call `inspect_gx3_project` with `path` or `data_base64`. Set `include_declarations=true` to read label tables and structure fields. Pass the inventory's `source_id` as `source` to `read_gx3_source` along with `gx3_ref`. Use `trace_gx3_device` and `lint_gx3_project` to inspect writes, duplicate coils, conflicts, and scan-order delays. FBD readback covers local connections. General FBD graph editing and headless SFC creation are unavailable.
2. **Validate and migrate.** `validate_gx3_st` checks ST and Inline ST. Set `source_plc_model` to get manual-backed diagnostics and suggested changes for **FX3 → FX5** and **Q/L → iQ-R**. `validate_gx3_ladder` checks structured rungs on FX5U and R04CPU.
3. **Write Ladder, ST, and comments in `local`.** Build rungs from scratch with `create_gx3_project(initial_rungs=...)`, or use `edit_gx3_project` with `ld_rungs` in `replace` or `append` mode. Supported forms include nested series and parallel contacts, comparisons, parallel outputs, application instructions, `OUT_T`, `OUT_C`, and rung comments. An empty condition uses `SM400`. The editor also updates supported ST and existing Inline ST bodies, operands, and `device_comments`. A `null` comment value deletes the entry.
4. **Author declarations and ST POUs.** On FX5U and R04CPU with GX Works3 `1.128.0.1`, `edit_gx3_project` supports custom `structs`, `global_labels` with device bindings, `local_labels` for `VAR` in existing ST Programs, and `new_pous` for ST Program, Function Block, and Function. A new FB can declare `VAR_INPUT`, `VAR_OUTPUT`, and `VAR_IN_OUT`. A new Function supports `VAR_INPUT` and requires a supported primitive `return_type`.
5. **Compile and publish in `local`.** `compile_gx3_project` compiles in isolation, runs program checks by default, and cold-reopens the result. Use a new absolute `.gx3` path for `save_output_path`, then review the saved project with `gx3_ref`. `export_xml=true` also exports project XML during compilation and cold reopen and reports each result and byte count. The published file is the compiled `.gx3`. [GX Works3 workflow](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

![GXW and GX3 workflows showing GXW version review and optional local compilation, plus GX3 inspection, validation, editing, compilation, and review](resources/assets/feature-workflow-en.png)

<a name="diagnostics"></a>

## Diagnostics and simulation

| Workflow | What you get |
| --- | --- |
| GX Works2 snapshots and CSVs | `list_gxworks2_sessions` discovers open windows and `read_gxworks2_snapshot` captures a read-only copy; `inspect_gxworks2_csv_files` reads exported program and comment CSVs for an explicit CPU. Both return a `source_ref` without selecting an Agent project. |
| GX Works2 native source diagnostics | `read_native_device_assignments` queries compiler-assigned addresses; `compare_native_compiled_code` compares saved versus freshly compiled channels; `locate_native_code_steps` maps code steps back to source candidates (ambiguous locations stay `unresolved`). |
| Ladder version tests | Execute version-bound test plans, stimuli, and assertions in the configured simulation backend. |
| Simulator2 live trace | `connect_simulator` and `start_simulator_trace` sample typed signals read-only from a running target for the bundled timeline viewer (scenario inputs act as a plan; tracing itself is read-only). |
| Simulator3 isolated sampling | `read_gx3_simulator_devices` samples an isolated compiled FX5U/R04CPU copy (1–64 distinct devices per call; D returns unsigned 16-bit words, M/Y/SM return bits; verify `simulation.stopped` afterward). |
| Web PLC monitoring | Read-only access for FX3U and FX5U through MX Component and a configured logical station. Operator authorization is scoped to the project version, address range, and expiry. |

![Common MCP tools for GX Works2 and GX Works3, covering project editing, compilation, diagnostics, and simulator sampling](resources/assets/feature-functions-en.png)

## Run from source and install resources

Development uses Python **3.13** (CI pins **3.13.14**) and Node.js **22.14+** with npm for the Web frontend. Building the Windows launcher or x86 native adapters requires the **.NET Framework 4.0 C# compiler** at `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe`. See the [contributor guide](CONTRIBUTING.md#development-environment) and [dependency environments](requirements/README.md).

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe
```

For MCP-only use from source, install [requirements/mcp.txt](requirements/mcp.txt) into `.venv-mcp` and start directly (no Node.js required):

```powershell
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

- **Public source repository:** Excludes `knowledge/`, `resources/knowledge/`, and private manual assets. Distributable templates live in `src/gxw/templates/`, including the FX3U reference project and CPU-specific Ladder/FBD template archives. [Source publication policy](publication/README.md)
- **Executable packages:** Bundle reviewed runtime facts and original examples (`knowledge/`), instruction assets (`resources/instructions/mitsubishi/`), and templates (`gxw/templates/`), while omitting vendor PDFs and raw manual indexes. [Release resource staging](docs/guides/runtime-owner-store-production.md#packaging-boundary)
- **Reusing packaged knowledge from source:** Copy the package's `knowledge/` contents into `resources/knowledge/` and its `resources/instructions/mitsubishi/` into the matching source directory. When building a Full package, supply runtime assets via `--resource-root` and the DSH runtime via `--dsh-source` or `GXWORKS_DSH_SOURCE`. [Release builder](scripts/build_release.py)

<a name="rag"></a>

## References and license

The Core relies on CPU-scoped instruction facts, engineering examples, and deterministic validation. See the [knowledge architecture and distribution guide](docs/guides/runtime-owner-store-production.md) and the [MCP tool catalog](skills/gxworks-mcp-router/references/tool-catalog.md) for architecture details, workflows, and tool parameters.

![GX Works2 GXW knowledge and generation workflow showing CPU-specific retrieval, program generation, and Core validation](resources/assets/feature-rag-en.png)

For specification-driven generation, read `get_project_spec`, submit `changes` to `update_project_spec` with `draft_revision` as `expected_revision`, present the updated diff to the user, and call `confirm_project_spec` with the latest `expected_revision` and `user_confirmed=true` once explicitly approved. See the [specification workflow](skills/gxworks-mcp-router/references/workflows.md#规格文档).

Before commissioning any machine, verify generated logic against the actual CPU, wiring, operating modes, and mechanical limits, and validate the project in the corresponding GX editor before writing through vendor software. Emergency stops, safety interlocks, and overtravel protection must be implemented in independent hardware safety circuits or safety systems.

Originally created by [Arienax](https://github.com/Arienax). Contributor-owned source is licensed under [AGPL-3.0](LICENSE). See [license scope](LICENSE-SCOPE.md), [third-party notices](THIRD_PARTY_NOTICES.md), and [NOTICE](NOTICE). [Contributing](CONTRIBUTING.md) · [Issues](https://github.com/Arienax/gxworks-agent/issues)
