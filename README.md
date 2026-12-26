![GXWorks Agent](resources/assets/banner-en.png)

# GXWorks Agent

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

GXWorks Agent is an engineering toolkit for Mitsubishi PLCs. Connect your own model over MCP, or use the bundled Web workbench for GX Works2 projects. It combines CPU-scoped engineering knowledge, deterministic semantic checks, versioned artifacts, and offline plus native engineering workflows for GX Works2 and GX Works3.

[Quick start](#quick-start) · [Capabilities](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [Diagnostics and simulation](#diagnostics)

<a name="quick-start"></a>

## Quick start

Download the MCP ZIP from [Releases](https://github.com/Arienax/gxworks-agent/releases/latest) and extract it in full on Windows 10/11 x64. Available assets vary by release. If you need the Web workbench and no Full ZIP is listed, [run from source](#source-setup). Both builds include Python and run without a system Node.js installation.

| Package | Best for | Entry point |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | Connecting MCP clients such as Codex, Claude Desktop, or DeepSeek Harness | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full build (when available) — Using both the Web workbench and MCP with shared runtime resources | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

Register the full path to `gxworks-agent-mcp.exe` as a stdio server with `--mode local`. The commands below start the server, verify the runtime environment, or register it with Codex:

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

The default keeps named tools and short startup instructions. For clients that send the entire catalog on every model turn, add `--tool-mode compact` for on-demand schemas and separate read and action tools. Keep the default if the client already loads tools on demand. [Mode selection and measurements](docs/mcp-discovery.md) (Chinese).

| Mode | Behavior |
| --- | --- |
| `local` | Default mode. Runs an independent, writable engineering workspace; pass `--mode local --workspace PATH` for a custom directory. |
| `service` | Connects to a running Web workbench, sharing its projects and approval flow. |
| `standalone` | Opens a read-only saved snapshot with `--workspace PATH --project PROJECT_ID` (a bare `--workspace` also selects this compatibility mode). |

Shorthand flags are `--local`, `--service`, and `--standalone`. In `local` mode, use `list_projects` and `select_project(project_id=...)` to switch to an existing project, or call `create_project` with the target CPU and language (GX Works2 defaults to Ladder). DeepSeek Harness users can pair this with the [dsh-gxworks plugin](https://github.com/Arienax/dsh-gxworks).

DeepSeek Harness users can install the [dsh-gxworks npm package](https://www.npmjs.com/package/dsh-gxworks). It includes the Windows x64 MCP runtime and GX Works3 adapter. On first extraction it tries to remove older runtime directories, skipping those still in use.

<a name="web"></a>

### Web workbench

Launch `GXWorks-Agent-Launcher.exe` from the Full package and select a port. Configure a model under **Settings → Model → Model API** for Direct generation or Design review; browsing projects, reviewing diffs, and exporting artifacts require no model calls.

The Full package bundles `dsh-runtime/` for Web Ladder Design, single-plan analysis, Direct generation, and follow-up edits. It reuses the model settings saved in Web and runs without DSH Desktop, a separate DSH account, or system Node.js. ST, FBD, and SFC follow their respective model pipelines. See the [contributor guide](CONTRIBUTING.md#development-environment) for source setup.

![Web workbench showing the project list, new task panel, FX3U ladder diagram, and device comments](resources/assets/web-workbench-en.png)

<a name="capabilities"></a>

## Capability overview

![GX Works2 and GX Works3 workflows, Simulator2 regression tests and live monitoring, and Simulator3 scenarios](resources/assets/feature-architecture-en.png)

| Platform and CPU | Offline source and checks | Native engineering | Simulation and monitoring |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · programmable FX / Q / L | Offline parsing, editing, and checks for Ladder, ST, FBD, and SFC | GX Works2 Windows controls support explicit CSV transfer and visible compilation. Source editing and checks also run offline. | Simulator2 regression tests for saved Ladder versions, with stepwise stimuli, assertions, trace replay, and live device monitoring |
| GX Works3 `.gx3` · 21 programmable non-safety iQ-F / iQ-R targets | Basic LD rung synthesis, LD/ST/Inline ST inspection and editing, and static checks. Free-canvas FBD/LD inspection and [CPU-specific editing](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入). | Extended LD via PLCopen XML, ST, structures, labels, and POUs. Compile, save, and cold-reopen. | Local Simulator3 power-on sampling and multi-step scenarios with I/O coverage on all 21 targets |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

In MCP `local` and `service` modes, pass a stable `request_key` when submitting a candidate, a project edit, or a native operation. After reconnecting, select the same project and call `get_operation_status` with that key to find the original proposal, job, or saved version. See [GX2 and GX3 request recovery](docs/engineering-requests.md) (Chinese).

Use `engineering_delivery` to check saving, compilation, cold reopen and behavior separately. GX2 ties Simulator2 runs to a saved version. GX3 can run Simulator3 scenarios against the published output and repeat them after an edit. See [delivery checks and retesting](docs/engineering-delivery.md) (Chinese).

<a name="offline-gxw"></a>

### Existing projects offline

Project parsing, source editing, code generation, and semantic analysis work without GX Works2 installed. Offline edits preserve unknown records and report the supported scope for each source. Compatible Ladder and FBD templates support offline project creation.

The Web workbench uses one GXW import flow and supports mixed-language POU switching and cross-language diffs.

1. **Import a project:** Drop a `.gxw` file into the Web chat or choose **Import GXW**. In MCP `local` mode, call `inspect_gxw_project` first and then `import_gxw_project` (specify `program` when a file contains multiple ordinary Programs).
2. **Edit across POUs:** Switch freely between Ladder/FBD Programs, ST FBs, and ST FUNCTIONs within the same project. In MCP, read the editing model with `read_gxw_source`, then submit source, declaration, and comment edits together via `edit_gxw_project` against a `version_id`.
3. **Review and save:** Review per-source diffs and save a new version (`save_policy="draft"` keeps diagnostics for iteration; `checked` blocks newly introduced errors), then download `program.gxw` to continue downstream work.

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| Language | Typical GXW edits |
| --- | --- |
| Ladder | Edit instructions, networks, operands, labels and comments. Inspect decode gaps by network and FB pin bindings by instance. Use `edit_gxw_project` in a labelled simple project to create a Ladder FB and wire multiple instances with BOOL pins. |
| ST | Edit Program, FB, and FUNCTION bodies and declarations; check affected callers when interfaces change |
| FBD | Edit networks, objects, connections and FB instances. Use `create_fbd_candidate` offline to create an ST FB with its interface and body (`create_st_fb`) or register an empty FBD FB in a saved project (`create_fb`). |
| SFC | Edit supported charts, steps, transitions, actions, child sources, and project registrations |

![GX Works2 GXW editing examples showing a ladder diagram, ST source, FBD networks, and an SFC chart](resources/assets/feature-languages-en.png)

Use a supported offline template to create Ladder or FBD. For a new ST or SFC project, create the container in GX Works2 and import its saved GXW, or work with the generated source artifacts. [Four-language workflows](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)

<a name="native-session"></a>

### Local GX Works2 integration

Offline editing, generation and checks work without GX Works2. On Windows, use a licensed local installation for official CSV import or export and explicit GUI compilation with CompileInspector. The former GX Works2 headless COM and live editor-memory paths return CAPABILITY_UNSUPPORTED.

The compatibility report describes local installation metadata, signatures, COM registrations and available Providers. Use the same command names as MCP tools.

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

[Native capabilities](docs/NATIVE-CAPABILITIES.md) · [Interface provenance](docs/INTERFACE-PROVENANCE.md) · [Interoperability principles](docs/INTEROPERABILITY.md)

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 has dedicated MCP tools for file workflows and Simulator3. The Web workbench uses GX Works2 for normal project creation. Offline inspection supports 7z-packed `.gx3` files. Native operations require Windows and a local GX Works3 installation. The Windows release includes `PlcAi.GxWorks3Adapter.exe`. For a source checkout, use [the adapter build script](tools/build_gxworks3_adapter.ps1) or set `GXWORKS3_ADAPTER_EXE`.

GX Works3 COM uses the locally registered TypeLib. Third-party integration authorization remains unconfirmed. See [interface provenance](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib).

**CPU coverage.** The GX Works3 tools support LD and ST authoring, compilation, saving, cold reopen, and Simulator3 on **21 programmable non-safety CPUs**. The four iQ-F targets are FX5S, FX5U, FX5UC, and FX5UJ. FX5UC uses the FX5U creation menu and saves and appears online as FX5U. The 17 iQ-R targets are eight standard CPUs, five Ethernet CPUs, and four process CPUs. [Supported models and workflow](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

**Version coverage.** LD and declaration imports, FBD/LD authoring and live ST editing can run on GX Works3 versions outside the tested set. Native tests covered all 21 CPUs with `GXW3.exe` version `1.128.0.1`. On `1.130.0.1`, FX5U and R04CPU also passed LD compilation, cold reopen, and Simulator3 checks. [Import and validation details](docs/NATIVE-CAPABILITIES.md#gx-works3-ladder-and-declaration-imports)

1. **Inspect and lint.** Use `inspect_gx3_project(include_declarations=true)` and `read_gx3_source` to read sources, labels, and structure fields. `trace_gx3_device` traces device use. `lint_gx3_project` checks six industrial-control patterns: asymmetric interlocks, start-only mode interlocks, unguarded resets, same-scan state cascades, word-pair overlap, and unused I/O. It also reports write conflicts and scan-order issues.
2. **Validate and author LD.** `validate_gx3_ladder` reports the CPU-specific `write_path`. Basic rungs use offline grid synthesis. The full instruction authoring path uses native PLCopen XML `bodyMLD` for extended forms such as floating-point and string comparisons, interrupt pointers, per-branch conditions, new Inline ST, and calls to declared FB instances and custom functions (`fb_call` and `fun_call`). Instruction and operand availability follows the selected CPU and its configuration.
3. **Edit programs and declarations.** In `local`, pass `initial_rungs` to `create_gx3_project` or use `edit_gx3_project` to replace or append LD rungs, edit ST and existing Inline ST, and write structures, global and local labels, and ST Programs, FBs, and Functions. Rung comments persist as LD row statements alongside native device comments. An FB definition can compile before an instance is declared. Check `pou_download` separately for download files.
4. **Migrate and compile.** `validate_gx3_st` checks ST and Inline ST, with FX3 → FX5 and Q/L → iQ-R migration diagnostics when `source_plc_model` is set. In `local`, `compile_gx3_project` compiles a copy, runs program checks by default, and cold-reopens the result. Give `save_output_path` a new absolute `.gx3` path to save it. `export_xml=true` also exports project XML.

   To recover a saved compile after reconnecting, supply a stable `request_key` with `save_output_path`. This retains a local input copy and a receipt. Use `get_gx3_compile_status` with the same key in the same workspace. See [compile requests and recovery](docs/gx3-compile-requests.md) (Chinese).

5. **Author free-canvas FBD/LD.** The local MCP workflow checks symbolic candidates, lays out new networks and preserves untouched XML during incremental edits. It publishes after native compilation and an independent cold reopen.

   `author_gx3_fbd` selects the free-canvas FBD/LD catalog by CPU. FX5U and R04CPU each expose 45 verified standard-library block names, including EN/ENO forms, DINT/REAL overloads and type conversions. FX5UJ and R04ENCPU each expose six verified blocks. The tool rejects writes for the other 17 CPUs. Saved projects remain readable offline.

   On 1.130.0.1, the native validation run covered 278 block uses across 8 new projects. All passed compilation and independent cold reopen. The run called the authoring API directly. It did not separately exercise MCP over stdio or incremental edits in the VM.

   Supported scalar labels can be appended offline in a uniquely identified, already registered local or global label group. First-time label-group registration and new custom ST FB definitions and instance declarations, including the two-instance W4 case, require the local adapter to register changes in the proprietary `_Project.txc` section. On FX5U and R04CPU, `MUX` is verified for 2–28 inputs and uses zero-based selection (`K=0` selects `IN0`). `MUX_E` admits the verified default two-input form. [FBD/LD CPU matrix and validation](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)

**Known boundaries.** The eight SFCPU and PSFCPU safety models can produce protected blank projects. Continue editing, compilation, and testing in the GX Works3 GUI. The three RJ72GF15-T2 variants (standard, SR, and LR) are parameter-only remote heads. CPU and module parameters are read-only in this workflow. Headless SFC synthesis is unavailable. Blank FBD/LD project creation follows the installed CPU menu.

![GXW version review and Simulator2 tests alongside GX3 compilation and Simulator3 scenarios](resources/assets/feature-workflow-en.png)

<a name="diagnostics"></a>

## Offline communication and electronic cams

The local MCP tools work with saved files. `audit_plc_communication` checks IP conflicts across GXW and GX3 projects and audits the generic CC-Link refresh layout captured in G2-2. It reads the observed FX3U CH1 configuration and audits the built-in IPv4 views in FX5U, R04CPU and R08CPU GX3 layouts. `rewrite_plc_ethernet` publishes a new file for a Q03UDV with a configured MC TCP slot, an FX5U with seven matching explicit IP views or an R04CPU with three matching views.

Use [`create_gx3_cam_project` for RD77GF4 GX3 or `create_pcw_project` for QD77MS2/4/16 PCW](docs/pcw-creation.md). Start with an empty cam list or append unused numbers in a new copy. Both tools accept pulse coordinates, type 101 CSVs or constrained sampling from anchors, with optional axis settings.

[Configure a Simple Motion project](docs/motion-project.md) with the same `motion` settings during creation or use `inspect_motion_project` and `configure_motion_project` on an existing file. You can import a matching drive configuration, set mark detection, edit positioning and block starts, and bind an output axis to a cam.

`diagnose_cam_curve` reads type 101 coordinate CSVs from QD77MS and RD77GF4, QD77MS2/4/16 PCW projects and RD77GF4 GX3 modules. `adjust_cam_curve` writes a coordinate CSV or replaces an existing coordinate cam in a PCW or GX3 copy. Use `point_count` for an exact total when anchors and synchronization constraints permit it. `rewrite_pcw_axis_parameters` and `rewrite_gx3_axis_parameters` update gearing and speed limits. [Supported layouts and native checks](docs/NATIVE-CAPABILITIES.md#offline-communication-and-coordinate-cams)

The [flying-shear example](docs/flying-shear-sampling.md) shows how to minimize point count on a candidate grid using MCP or Python. Use `output_policy="preview"` with `adjust_cam_curve` for an in-memory preview. With limits supplied, the default export requires a passing motion check.

## Diagnostics and simulation

| Workflow | What you get |
| --- | --- |
| GX Works2 snapshots and CSVs | `list_gxworks2_sessions` discovers open windows and `read_gxworks2_snapshot` captures a read-only copy; `inspect_gxworks2_csv_files` reads exported program and comment CSVs for an explicit CPU. Both return a `source_ref` without selecting an Agent project. |
| Active-window editing | `--mode local` supports GX Works2 ST and simple LD, and GX Works3 ST. Verified changes remain in the editor pending save. [Write scope and tested limits](docs/NATIVE-CAPABILITIES.md#active-window-editing) |
| GX Works2 native source diagnostics | Use CompileInspector on a visible, bound GX Works2 project for vendor compile output. The legacy headless assignment, code comparison and location tools return CAPABILITY_UNSUPPORTED. |
| Simulator2 automated tests | Create or generate a test plan for the active Ladder version in the Web workbench. After approval, the workbench imports the program and comments, starts Simulator2, writes permitted stimuli, waits for responses, and checks assertions and invariants. Results and traces are saved with the version for timeline replay. |
| Simulator2 local MCP writes and tests | Start simulation in GX Works2 and obtain a `target_ref` from `connect_simulator`. In `--mode local`, use `write_simulator_devices` for a write and readback, or `run_simulator_scenario` to write, wait, read and assert across steps. Supply `steps` or run a plan from `prepare_simulator_scenario`. [Examples and gateway update](simulator_gateway/README.md#local-mcp) |
| Simulator2 planning and monitoring | `prepare_simulator_scenario` only prepares a plan. Use `read_simulator_devices` for current values or `start_simulator_trace` for read-only sampling. Tests leave the session running. The next scan may overwrite a device. |
| Simulator3 power-on sampling | `read_gx3_simulator_devices` samples an isolated compiled copy on all 21 targets. Read 1–64 distinct devices per call. D returns unsigned 16-bit words, and M/Y/SM return bits. Check `simulation.stopped` and `native_diagnostic`. |
| Simulator3 scenarios | In `local`, `run_gx3_simulator_scenario` applies 1–32 steps of stimuli, waits, reads, and assertions on the same isolated copy across all 21 targets. The `coverage` receipt tracks program X inputs stimulated and Y outputs observed. |
| Web PLC monitoring | Read-only access for FX3U and FX5U through MX Component and a configured logical station. Operator authorization is scoped to the project version, address range, and expiry. |

Simulator2 tests validate device addresses and stimulus values against the target CPU. Before each Simulator3 write, `run_gx3_simulator_scenario` checks session ownership, active simulation, and the online simulator's CPU model. Results cover the cases run. Physical I/O, hardware timing, and pulse waveforms require separate validation.

![GX Works2 and GX Works3 entry points for editing, request recovery, and simulation](resources/assets/feature-functions-en.png)

<a name="source-setup"></a>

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

When developing MCP tools, append `--dev` to the local source command in your client. [Hot reload](CONTRIBUTING.md#mcp-hot-reload) keeps the stdio connection, project selection and pinned version across edits in both direct and compact mode.

- The source and executable packages include basic instruction specifications and native project templates. Manual lookup and page reading use the built-in catalog described below. [Source publication policy](publication/README.md)
- Building a Full package also requires the DeepSeek Harness runtime, supplied via `--dsh-source` or `GXWORKS_DSH_SOURCE`. [Release builder](scripts/build_release.py)

<a name="rag"></a>

## References and license

The built-in catalog contains metadata for **89 official Mitsubishi manuals**, with direct links on `dl.mitsubishielectric.com`. Vendor PDF originals and offline full-text indexes are excluded. `search_plc_manual` uses BM25 over catalog metadata, Chinese and English terminology, and cross-generation bridges to return sections and PDF page numbers. `read_official_manual_pages` uses bundled `pypdfium2` to download and cache an official PDF locally on demand, then extract text and optionally render PNGs for the requested pages. Cached PDFs can be read offline. [Manual lookup workflow](skills/gxworks-mcp-router/SKILL.md#官方手册定位与生成上下文) · [MCP tool catalog](skills/gxworks-mcp-router/references/tool-catalog.md)

![Official manual lookup and selected PDF page reading, from the built-in catalog to the local PDF cache](resources/assets/feature-rag-en.png)

For specification-driven generation, read `get_project_spec`, submit `changes` to `update_project_spec` with `draft_revision` as `expected_revision`, present the updated diff to the user, and call `confirm_project_spec` with the latest `expected_revision` and `user_confirmed=true` once explicitly approved. See the [specification workflow](skills/gxworks-mcp-router/references/workflows.md#规格文档).

Before commissioning any machine, verify generated logic against the actual CPU, wiring, operating modes, and mechanical limits, and validate the project in the corresponding GX editor before writing through vendor software. Emergency stops, safety interlocks, and overtravel protection must be implemented in independent hardware safety circuits or safety systems.

Originally developed by [Arienax](https://github.com/Arienax). The project uses [AGPL-3.0-only](LICENSE) with [Section 7 terms](ADDITIONAL-TERMS.md) for marked material. See [license scope](LICENSE-SCOPE.md), [third-party notices](THIRD_PARTY_NOTICES.md) and [NOTICE](NOTICE). [Contributing](CONTRIBUTING.md) · [Issues](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ Buy me a coffee

If GXWorks Agent has saved you time, you can buy me a coffee on [Afdian](https://ifdian.net/a/arienax) or scan the code below with WeChat. Thanks for your support!

<img src="resources/assets/wechat-reward.jpg" width="320" alt="WeChat tip code">

## Commercial licensing

Commercial use under the AGPL and applicable additional terms requires no separate license. To discuss other terms for proprietary redistribution or OEM integration, contact Arienax at [Arienax1226@gmail.com](mailto:Arienax1226@gmail.com).
