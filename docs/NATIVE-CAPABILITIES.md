# Native capabilities

`inspect_native_environment` reports schema version 2 and availability for five providers. On Windows the checker reads local file metadata, Authenticode trust status and COM registration. `configure_native_environment` saves the compatibility report. Individual operations check their project, session and station requirements separately.

## Capability Registry

| Capability | Provider | Dependencies and provenance | Unavailable behavior |
| --- | --- | --- | --- |
| gxw2_offline_read, gxw2_offline_write | OfflineProjectProvider | Saved GXW or supported template. self_authored_offline. | Core rejects unsupported formats, project types and edits. |
| gxw3_offline_read, gxw3_offline_write | OfflineProjectProvider | Saved GX3. The self-authored offline parser requires a read-only protection check by GX Works3 and the protocol 2 adapter. | Encrypted containers, locked POUs and unknown protection states prevent file access. |
| mx_simulator2 | OfficialComSdkProvider | Released x86 helper, compatible MX Component ActProgType and Simulator2. vendor_documented_sdk. | Missing registration makes the capability unavailable. Session connection uses the selected Simulator2 route. |
| mx_hardware_read | OfficialComSdkProvider | Released x86 helper, licensed MX Component ActUtlType and configured logical station. vendor_documented_sdk. | Missing registration makes the capability unavailable. A rejected station connection produces no reading. |
| gxw3_com | RegisteredComProvider | Licensed GX Works3 x86 installation, matching COM and TypeLib registration, and local adapter. `vendor_registered_typelib`. | Path and contract mismatches prevent COM activation. See [GX Works3 interface provenance](INTERFACE-PROVENANCE.md#gx-works3-registered-typelib) for download-list limitations and the authorization status. |
| gxw2_csv | OfficialImportExportProvider | Supported GX Works2 CSV table. official_file_exchange. | Invalid or unsupported CSV is rejected. Interactive transfer uses gxw2_gui_csv. |
| gxw3_plcopen_xml | OfficialImportExportProvider | Supported PLCopen XML project. official_file_exchange. Native transfer depends on the COM Provider. | The file exchange rejects unsupported content. The native operation reports missing or incompatible COM separately. |
| gxw2_gui_compile, gxw2_gui_csv | UiAutomationProvider | Licensed GX Works2 x86, pywinauto, interactive Windows desktop and a bound project. ui_automation. | Missing software or ambiguous desktop state prevents the operation. |

### GX Works2 batch compile

`application.gxw2_batch_compile.batch_edit_and_compile` accepts saved GXW bytes and batches supported Ladder, ST, FBD and SFC edits with declaration patches. A separate `create_ladder_fb` edit can register a definition and wire its instances before the same compile step. A failed offline syntax or semantic check returns before the desktop is used. Unverified offline checks remain visible in the receipt. Each accepted batch publishes a new `rev-NNNN.gxw` under a temporary working directory and rebuilds it once using an owned visible GX Works2 1.635.0.1 window. Consecutive batches can switch projects in the same process. The receipt includes offline findings, the native summary, accessible diagnostic rows when available, and separate offline, window switching and compile timings. Request `save_compiled=True` to receive saved bytes when the compiler reports zero errors.

`WarmCompileSession` accepts an idle timeout in seconds and supports explicit `close()`. The default shared session uses 300 seconds. The working directory is temporary and is removed after verified cleanup. A modal dialog, lost focus or uncertain process identity can stop automation and leave the working copy available until the original process exits. The workflow requires an interactive Windows desktop and uses the existing Simplified Chinese, English and Japanese vocabulary for dialog matching. It remains an explicit GUI workflow.

The live test covers the English GX Works2 interface with a CP936 FX3U project. When closing an already compiled managed revision, the workflow can discard unsaved compiler state after it verifies the observed English save prompt and its standard Yes and No buttons. Other save prompts require operator action. Keep the owned window reserved for the batch workflow while the session is open.

Batch receipts include `phase_timings_ms` for staging, launch and validation, project close and open, codepage verification, rebuild and optional snapshot. Phases skipped by a batch report 0.0 ms. The existing top-level timings retain their scope.

### GX Works2 function blocks

`inspect_gxw_project` and `read_gxw_source` distinguish the saved declaration, the Ladder body and the caller. Select each logical source with `program`. A `partial` body has at least one opaque record. The counts `parsed_network_count`, `partial_network_count` and `unparsed_network_count` partition the displayed networks. Inspect `unknown_record_indices` in each network and `coverage.unknown_instructions` for the original offsets and reasons.

`fb_calls` links each marked block to its caller's instance declaration, FB source, directions, formal types, actual operands and transfer records. A binding can be `bound`, `partial` or `unresolved` independently of instruction decoding. Ordinary CALL and CALLP instructions do not establish an FB instance. The reader recognizes bit transfers and unconditional typed moves. For generated inline ST blocks with a matching instance, STB header and local scalar declaration, an IN_OUT output can share its input's label. `binding_kind=shared_in_out` points to the input via `input_record_indices` and leaves the output `record_indices` empty. An unwired `__IST_EN_OUT` has `binding_kind=unconnected` and a null actual. Ambiguous transfers and other missing paths remain visible as binding issues.

Submit one edit to `edit_gxw_project` with the current `version_id` and the calling Ladder Program's logical name. Labelled simple projects and Q/L structured projects with ordinary Ladder Programs can register Ladder FBs. The example appends two calls before the caller's terminal END. Label operands in the body take a leading apostrophe. Omit END from the body. The FX3U writer accepts BOOL labels on LD, LDI, AND, ANI, OR, ORI, OUT, SET and RST. Supply every scalar BOOL, INT, DINT or REAL input and output. INT inputs accept signed decimal values such as `K-3`. DINT and REAL may use the first D address of a two-word span. Creating calls together with a definition requires a caller without FEND. Omit `calls` to create the definition alone.

```json
{
  "version_id": "v0001",
  "save_policy": "checked",
  "edits": [{
    "source_name": "MAIN.Program.pou",
    "command": {
      "operation": "create_ladder_fb",
      "name": "RunCtrl",
      "declarations": [
        {"name": "RequestBit", "class_name": "VAR_INPUT", "data_type": "BOOL"},
        {"name": "RunBit", "class_name": "VAR_OUTPUT", "data_type": "BOOL"}
      ],
      "instructions": [{"op": "LD", "args": ["'RequestBit"]}, {"op": "OUT", "args": ["'RunBit"]}],
      "calls": [
        {"instance": "InstA", "arguments": {"RequestBit": "X0", "RunBit": "Y0"}},
        {"instance": "InstB", "arguments": {"RequestBit": "X1", "RunBit": "Y1"}}
      ]
    }
  }]
}
```

For an existing Ladder FB, use `wire_ladder_fb` with `name`, a fresh `instance`, `arguments` and the `before_record_index` of the first FEND or terminal END. Use `rewire_ladder_fb` with the existing name, instance, `start_record_index`, `expected_arguments` and new `arguments`. Read the index from the selected caller's `fb_calls`. The writer compares the direction, formal, type and actual of each pin, using the caller, record index, instance and definition to distinguish repeated calls.

The writer pairs input and output interface rows by position while preserving transfer order on each side. The Q/L writer uses MOV for INT. The FX3U encoder accepts label operands on DMOV, DEMOV and DFLT and rejects them on MOV. An interface change that alters an existing binding requires a corresponding caller edit. Native save verification also checks the label owners and declarations. On Q03UDV a headless build and independent reopen verified eleven calls, including two instances with two INT outputs each. The private Workspace workflow recorded conversion for MAIN and the new definition after comparing the generated code with every call and checking the saved code in a separate process.

For a structured FBD project, `create_fbd_candidate` accepts `create_st_fb` with `source_name`, `declarations` and `st_text`, including as a first operation. Use `create_fb` with `source_name` in a saved FBD project, then select the new empty graph for editing. Each offline route writes a candidate copy and reads back the registered source. Registration updates the existing `CallTree.dat` POU pool and caller references. The source remains pending until GX Works2 compiles it. In an approved visible FX3U batch, `create_ladder_fb` with `source_name` creates an empty Ladder FB in a saved labelled simple project. Structured batches retain `create_st_fb`. GX Works3 uses its separate `new_pous` and LD `fb_call` contracts.

For projects containing Ladder or FBD FB definitions the warm compiler saves its private revision to check conversion even when the caller omits `save_compiled`. With zero compiler errors the saved-project checks still reject pending calling Programs, called FBs and their label tables. `save_compiled=True` returns the saved bytes.

`ladder_fb_conversion` checks instruction bodies, stored steps and pin bindings. For direct FBD Program calls to project-defined FBD or ST blocks, `fbd_fb_conversion` checks the calling graph including wires, each called body, instance declarations and definition ownership. It reports `matched_calls`, `instance_count`, `callee_languages` and the `converted` source and label files. Both checks verify structured project settings, CPU parameters, task registration and the POU pool with forward and reverse references. An incomplete saved call tree fails verification.

`ladder_fb_conversion.uncalled` reports body and label status separately for each uncalled definition. The edit origin is `created`, `modified`, `unchanged` or `unknown` when there is no prior source or edit record. An uncalled definition can remain pending after a successful compile. Registering a fresh definition without instances preserves the conversion state of unrelated Programs and FBs.

On GX Works2 1.635.0.1 a Q02/Q02H body edit kept two call sites. Q03UDV passed two independent rebuilds with eight calls across four definitions. Simulator2 passed 20 plus 5 steps on the saved project with independent BOOL state, signed INT values and two-word DINT and REAL transfers. L02 simple Ladder rebuilt and saved with two BOOL instances.

In Q04UDV and L02 structured projects, changing one ordinary Ladder FB contact from LD to LDI produced two inline expansions per project. Both projects passed independent cold rebuilds with the edited instruction, separate private bits and unchanged CPU parameters. A Q04UDV FBD variant with a structure array on IN_OUT passed cold rebuild with three warnings. These headless checks included restoring two missing instance references in each exported call tree before cold rebuild. A separate Q04UDV FBD project with the same private latch circuit and a BOOL interface executed two instances over ten Simulator2 steps.

GX Works2 1.635.0.1 on Windows created an empty FX3U Ladder FB through its visible editor, compiled with zero errors and warnings, saved and reopened it. A separate offline Ladder project with the two instances above compiled with zero errors and warnings, was saved and reopened in a new process with both bindings intact. A 15-instruction variant using all nine BOOL operations also compiled without errors or warnings and retained both bindings after saving. Separate ST FB and empty FBD FB projects each compiled with zero errors and one warning (C2008 in the blank FBD_MATRIX main graph) and were saved.

A 15-instruction RunCtrl example with active-high reset (`OR ResetReq`) compiled with zero errors and warnings. After saving and reopening in a new process, GX Works2 listed both instances for monitoring. In GX Simulator2, MAIN and the selected FB instance ran under all-window monitoring. All 20 steps passed for independent start, hold, reset, loss of permission and reset priority. After saving the selection of MAIN.InstB and reopening, five more steps passed. These runs used a simulated FX3U and exercised the Ladder example. The inline ST bindings above were checked against saved source.

### Structured Ladder and FBD

The GX Works2 FBD type checker accepts single-precision REAL on the FX2N/FX2NC menu. GX Works2 1.635.0.1 compiled a REAL constant assigned to a local label and an FBD Program calling two ST FB instances with REAL pins. The same constant and label on FX1N/FX1NC produced declaration error `0x500c5027`. These observations cover compilation. No PLC execution was tested.

In a parameter network, declare one `{"id":"rail","kind":"left_rail"}` and connect `rail.OUT` to the leading BOOL input on each parallel branch. The writer emits a native vertical wire at grid column 1. A contact can feed a coil or a compatible block input. The ordinary input terminal also accepts constants and explicit variables. The named graph is checked against independent native connectivity after layout, including which nets reach the rail.

The router places connected stages from left to right, aligns their ports and places single-use argument terminals next to their blocks. Repeated argument values get local terminals. An explicitly connected shared port retains one electrical net. Imported source-bound symbol edits reuse saved geometry, and preserve-only networks retain their records. Dense or feedback graphs can still require a return route.

The candidate's `validation.fbd_lint` includes per-network `layout_metrics` and findings with severity, network numbers, node locations, edit scope and repair suggestions. Wire length is measured in editor-grid units along a connection. Bottom tracks are identified from saved geometry. Text extents use SVG anchors and estimated glyph advances. Physical crossings, node overlap, text overlap and connectivity are measured independently. Checked candidates block introduced lint errors. Draft and read-only receipts retain diagnostic details for review.

In an imported two-network FX3U project, a retained single-use ST wrapper was reported as an existing error. Adding a different single-use wrapper to the edited network was blocked at preview. Replacing the second network's input contact passed native compilation and cold reopen. The first network's native header and records remained byte-identical. The wrapper check recognizes the default FALSE initializer saved for BOOL ports.

A six-branch FX3U seal-in interlock with 20 physical nodes compiled and reopened with zero crossings, bottom tracks or collisions. Its longest connection was 32 grid units with at most two bends. The network size warning applies above 18 nodes or five calls. The routing advisory applies to a crossing, a bottom track, a connection longer than 65 grid units or more than four bends. A visible node or label collision raises the routing finding to warning.

A newly created Q03UDV project with TON driving MOV.EN compiled with zero errors and warnings in 1.635.0.1. The first compile materialized the uninitialized P allocation as 2048..4095. The saved and independently reopened files matched byte for byte. The cold reader can close its own copy after verifying the opened file, readback and on-disk bytes match. It responds to the exact English save prompt with No after verifying the dialog owner and button identities. The bundled Q03UDV blank was replaced with a newly created native template. The replacement reopens without the operation-history notice. The verified cold-close workflow exits without forced termination.

Run `python tools/gxw_fx3u_layout_benchmark.py --output-dir <new-directory>` on an interactive Windows desktop with GX Works2 1.635.0.1 to reproduce the five FX3U cases. The runner opens one owned process at a time and writes inputs, SVGs, compiled projects and a JSON comparison. The comparison records the old layout's substitutions for graphics that its parameter schema could not express.

The FX3U comparison against `3bbef58` produced the following saved-geometry results. Each cell with an arrow shows the old and new measurement. All five programs compiled with zero errors in GX Works2 1.635.0.1 and were reopened in independent processes. The resulting nine networks had zero node and text collisions.

| Program | Crossings | Bottom tracks | Longest connection (grid units) | Most bends | Native warnings |
| --- | --- | --- | --- | --- | --- |
| Conveyor start/hold/stop | 0 → 0 | 4 → 0 | 42 → 12 | 4 → 2 | 0 |
| Count, time, compare and move | 1 → 0 | 0 → 0 | 31 → 21 | 4 → 0 | 0 |
| Three instances of one motor FB with three standard timers | 0 → 0 | 0 → 0 | 31 → 12 | 4 → 0 | 0 |
| Latched alarm and protected reset | 0 → 0 | 6 → 0 | 36 → 12 | 4 → 2 | 0 |
| Analog limit | 0 → 0 | 0 → 0 | 5 → 5 | 0 → 0 | 0 |

GX Works2 issued C9215 when the comparison read D20 directly. The count example binds the global INT label `PartCount` to D20 and connects that label to the counter, comparison and transfer. Lint reports `fbd_untyped_numeric_device` when a generic comparison or arithmetic operator reads an untyped word device. The original router received TRUE terminals for left rails and ordinary coils of the same footprint for the alarm's SET and RESET coils. That substitution measures the old route only. The new alarm uses native SET and RESET coils. These are deterministic parameter examples with offline compilation and readback. PLC scan behavior and LLM generation rates were outside the comparison.

### GX Works2 UI diagnostics and local profiles

`inspect_gxworks2_ui` reads bounded foreground, dialog, control and status-bar metadata using Win32 and UI Automation. `live` samples a visible window, `cache` checks local installation and Windows locale metadata, and `auto` uses a matching profile when there is no explicit target. Use `session_id` or `process_id` to select a window when more than one is visible. Cache mode can run with GX Works2 closed. Its UI language is the last observed value when the installation and locale fields match.

`save_gxworks2_ui_profile` explicitly observes one live window and atomically merges its reusable samples into `gxworks2-ui-profile.json` in the user data directory. The executable path, software version, observed UI language, system ACP, system UI language and user UI language form the fingerprint. Mismatches report `stale`; a save under a new fingerprint starts a fresh profile. The cache stores window patterns, dialog text and button IDs, and status-bar samples. Live foreground and window identity remain in the live result. Neither tool changes focus, clicks controls or manages the GD2 process. Warm automation continues to verify its targets against the live desktop.

### GX Works3 ladder and declaration imports

Use `edit_gx3_project.new_pous` to define an ordinary LD FB with `pou_type="function_block"`, `language="ladder"`, `local_labels` and nonempty `rungs`. Declare BOOL, INT, DINT or REAL as VAR_INPUT, VAR_OUTPUT or private VAR. On R04ENCPU and FX5U these classes also accept named project structures and one- to three-dimensional arrays of these scalar or structure types. VAR_IN_OUT accepts the same types on those two CPUs. Declare the instance in the calling Program's locals or in the globals. The FB definition stays outside the scan task. New FBs have implicit EN/ENO. An omitted LD enable uses SM400.

On R04ENCPU and FX5U, an ordinary LD Program can connect these pins on an ordinary LD FB or an existing ST FB. For example, the following rung reads a whole array, writes one structure and updates a two-dimensional array.

```json
{"fb_call":{"instance":"RobotA","inputs":{"srcRobots":"g_stRB_In"},"outputs":{"stOut":"g_stRB_Out[1]"},"in_outs":{"refGrid":"g_aiGrid"}}}
```

| Formal | Binding rule |
|---|---|
| Structure | Use the same declared type. A label, a member such as `stMachine.stRobot` or an element such as `g_stRB_In[1]` can supply it. A BOOL pin can read `g_stRB_In[1].bEnable`. Each subscript must be an in-range integer constant. |
| Whole array | Match the element type, rank and lower and upper bounds of every axis in order. Two structures with identical fields and different type names are distinct. Even a lower-bound shift accepted by the native compiler fails the writer's exact layout check. |
| VAR_IN_OUT | Bind each pin once in `in_outs` to a writable actual. Use a matching label or member, M for BOOL, or D for INT, DINT or REAL. DINT and REAL require two consecutive words. Each pin has an incoming and outgoing transfer. `inputs` and `outputs` may omit ordinary pins. |

The new LD FB declaration path rejects WORD, DWORD, TIME and STRING[n]. Existing scalar WORD and DWORD calls to ST FBs retain their native transfer rules. These additions leave GX Works2, `fun_call` and TON unchanged. Preserve the selected language of each POU when a binding fails.

For a successful call edit, `ladder_fb_calls` reports the caller, number of submitted calls, connected pin directions (including connected EN and ENO) and up to eight sites with native instruction index, instance and definition. Both native exports must match the actual transfers and ordered pin declarations. The adapter follows the affected array roots and structure definitions, including constant and read-only attributes, even for a body edit or append with no new calls. The offline grid view can still report `partial/opaque`.

To edit an existing LD FB, select its exact `ld_rungs.source` from inspection. Use `rungs` with `mode="replace"` or `"append"`, or supply `contact={"block_id":"…","symbol":"bHeld","expected":"no"}` without a mode to flip a unique local BOOL load. The grid, POU type, local table and input snapshot must agree with the native export. An uncompiled file can still show an unknown source. An FB body has no Program END.

The adapter checks subroutine file registration in the CPU program settings. An LD FBCALL, a parsed ST call or an Inline ST call bound to the instance establishes use. An instance declaration alone leaves the FB eligible for private conversion. When no call can be proved and a caller is unreadable (including a free-form FBD body), the edit stops. A confirmed unused FB needs one unambiguous scheduled LD Program. The adapter rebuilds a private copy with a fresh instance and one typed local per VAR_IN_OUT, then verifies that call in both exports. For an existing instance it rebuilds the edited FB separately from the original copy to retain the original instance table. An incremental `BuildProject` restores the caller. Publication requires matching file settings, caller, FB bodies and declarations, no temporary symbols in the label table or either XML export, and no dirty rungs. `fb_conversion` separates the private rebuild results from the final incremental build, which has no separate program check.

Automated tests cover the MCP request and native XML adapter paths, including equal-size layout mismatches, missing and swapped operands, read-only changes, unreadable callers, corrupt temporary calls and incomplete cleanup. GX Works3 1.130.0.1 with GXW3Call 1.29.0.1 compiled, saved and independently reopened LD calls to LD and ST FBs on R04ENCPU and FX5U. On each CPU the dual-instance LD array project passed 20 Simulator3 steps (480 independent output checks), and the VAR_IN_OUT project passed 22 (1,166 checks). These counts exclude diagnostic devices. In the shared INT experiment the first pin changed from 111 to 118 while the second pin and global still read 111. After both writes the actual was 111. Use distinct actuals when both changes must persist. The runs used no physical PLC. The download list still reports `pou_download.code="download_layout_unconfirmed"`.

In a separate set of 12 edits per CPU on R04ENCPU and FX5U, direct native rebuilds cleared the exported body of an uninstantiated FB despite zero compile errors. An unused local or global instance retained the body, as did calls from LD, ST and Inline ST. The adapter preserved all edited bodies and callers through independent cold opens with no dirty rungs or temporary labels. The global-instance case used an FB with VAR_IN_OUT.

Earlier scalar tests on GX Works3 1.130.0.1 rebuilt, saved and cold-opened FX5U and R04CPU dual-instance LD FB projects. Each passed twelve Simulator3 steps. FX5U also passed a contact inversion in a project containing seven ordinary Ladder FBs and a separate append through cold readback. An FX5U variant with INT, DINT, REAL and explicit EN/ENO passed thirteen Simulator3 steps. These runs reported `download_layout_unconfirmed` for the download file list.

Basic LD grids, including `int16` and `int32` comparisons, use offline LDDB synthesis. Extended LD uses `bodyMLD`. The adapter can attempt LD and declaration imports across GX Works3 versions, including declarations for FBD library instances. It rebuilds an isolated copy and checks the requested content against the compilation export and the independently reopened export. Standalone declaration edits retain their staged state.

The import receipt records previous version-level validation for `1.128.0.1` and `1.130.0.1`. On `1.130.0.1`, FX5U and R04CPU passed native rebuild, independent cold reopen and Simulator3 checks for branches, floating-point and string comparisons, FB and function calls, and Inline ST appended to an integer grid with structure, global and local declarations.

### GX Works3 free-canvas FBD/LD

The offline `.gx3` workflow reads topology and geometry and preserves untouched worksheet XML during incremental edits. In local MCP, `get_gx3_fbd_context` provides typed interfaces and `author_gx3_fbd` checks symbolic candidates, lays out networks, applies edits and verifies the result through native compilation and independent cold reopen. `read_gx3_source` returns the saved topology and geometry.

The catalog, planner, declaration import and MCP authoring entry select forms by CPU. An unfamiliar GX Works3 version can use the same forms. The MCP context reports the detected `version`, or `null` when no installation is available. An offline plan without a version binds to the installation at its first native step. Changing the installation version after binding requires a new plan.

`get_gx3_fbd_context` reports version history in `context.cpu_capability.previously_verified`. `author_gx3_fbd` returns `previously_verified` alongside the current result. The authoring tool checks compilation, independent cold reopen, declarations and canvas contents before publishing the output.

| CPUs | Official free-canvas block admission | Authoring result |
| --- | --- | --- |
| FX5U and R04CPU | 45 standard-library block names per CPU, including EN/ENO forms, DINT/REAL overloads and type conversions | Native compilation and independent cold reopen verified |
| FX5UJ and R04ENCPU | Six per CPU, using verified family interfaces for `NE`, `LT`, `DIV_E`, `INT_TO_REAL`, `MUL` and `LIMIT` | Native compilation and independent cold reopen verified on both targets |
| The other 17 CPUs | Empty authoring catalog pending target validation | Explicit authoring refusal with a reason. Saved projects remain readable offline. |

On 1.130.0.1, the VM run called the authoring API directly for 278 block uses across 8 new projects. Each project compiled with zero errors, warnings and check warnings. An independent process reopened each project and confirmed the declarations, worksheet and connections. The run did not separately exercise MCP over stdio or incremental edits in the VM.

The offline writer can append supported scalar labels to a uniquely identified local or global group whose registration and label-table structure are already present. First-time group registration and new custom ST FB definitions with instance declarations require the local adapter to update the proprietary `_Project.txc` registration. This covers the W4 definition and two-instance case. Existing custom ST FBs can be reused explicitly. Existing jumps and connectors are preserved as opaque records.

On FX5U and R04CPU, `MUX` has verified 2–28 input forms with zero-based selection (`K=0` selects `IN0`). `MUX_E` admits the verified default two-input form. The CPU matrix lists the status of every target. [CPU matrix and evidence](gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入) · [Declaration registration](gx3-fbd-canvas.md#声明登记边界)

### Offline communication and coordinate cams

| Local MCP tool | Implementation |
| --- | --- |
| `audit_plc_communication` | Reads Q03UDV Ethernet and configured MC TCP slots, the single-master single-remote-device Ver.1 CC-Link refresh layout, the observed FX3U CH1 layout and the built-in Ethernet views for FX5U, R04CPU and R08CPU. Compares IP and listener claims within an Ethernet domain and station claims on caller-declared physical buses. Use `bus_windows` to declare reserved bus addresses. |
| `rewrite_plc_ethernet` | Writes a new Q03UDV project with updated IP and/or an existing MC TCP port. A configured MC TCP slot is required. For ZIP GX3, updates seven consistent explicit IPv4 views on the FX5U layout and three on the R04CPU layout. R08CPU is available for audit. Conflicting or unrecognized layouts are refused before publication. |
| `diagnose_cam_curve` | Reads type 101 coordinate CSV (including RD77GF4 pulse exports with a `[HEADER]` line and a cycle/stroke trailer), QD77MS2/4/16 PCW or RD77GF4 GX3. Reports project axes and cam inventory, plus selected coordinate points, stroke-ratio samples or standard curve intervals. Reports position, velocity, acceleration, jerk, cycle closure, synchronization and caller-supplied motor limits for recognized curve models. Select a table with `cam_number` and a GX3 module with `module_member`. An optional SVG shows the modeled curve. |
| [`inspect_motion_project`](motion-project.md) | Reads QD77MS2/4/16 PCW and RD77GF4 GX3 drive assignments, marks, axis settings, positioning, block starts, servo and encoder inputs, command generation axes, synchronous outputs and cam inventory. Reports module-relative PLC addresses and checks references. |
| [`configure_motion_project`](motion-project.md) | Previews or saves changes in a new file. The creation tools accept the same `motion` object. Import a same-model drive profile, set mark detection, configure axis parameters and homing, edit up to 600 positions and five blocks per axis, and bind synchronous outputs to cams. Both formats support synchronous encoder inputs. QD77MS files with command generation records support a separate 100-position table per command axis. Individual virtual-axis switching applies to assigned QD77MS MR-J4(W)-B(-RJ) drives. |
| [Positioning and interpolation](motion-positioning.md) | Edit up to four axes of linear interpolation, fixed feed or velocity control, two-axis arcs, RD77GF4 helical motion, speed/position switching in both directions, current value changes, NOP, JUMP and LOOP/LEND. Supply the other axes in the reference row's `partners` array. |
| [`create_pcw_project`](pcw-creation.md) | Creates coordinate cams in a QD77MS2/4/16 PCW copy. Numbers 1–256, 2–16,384 points per table, 262,144 bytes total. Updates pulse ×1 axes and the active PCW history. |
| [`create_gx3_cam_project`](pcw-creation.md) | Creates coordinate cams in one initialized RD77GF4 module of a ZIP GX3 copy. Specify `module_member` when several match. Numbers 1–1024, 2–65,535 points per table, 3,145,728 bytes total. Checks the module instance, writes the cam tree and data, and verifies that every other member is unchanged. |
| `adjust_cam_curve` | Writes a new type 101 CSV or replaces a selected integer coordinate cam in a QD77MS PCW or RD77GF4 GX3 copy. Preserves other records and members, cycle length and stroke. GX3 writes require a ZIP project and matching module instance identifiers. RD77GF4 cam edits require method 3, pulse input and output, and the 1,704-byte editor suffix. Use `point_count` for an exact count within the target's limits or `subdivisions` for intervals per transition. |
| `rewrite_gx3_axis_parameters` | Edits an RD77GF4 pulse or millimeter ×1 axis. Pr.2 is in pulses per revolution. Pr.3 and Pr.8 use pulses per revolution and pulses/s on a pulse axis, or 0.1 μm per revolution and 0.01 mm/min on a millimeter axis. |
| `rewrite_pcw_axis_parameters` | Writes Pr.2 pulses per revolution, Pr.3 travel per revolution or Pr.8 speed limit to a new QD77MS PCW for an axis configured in pulses with a ×1 multiplier. |

Both creation tools accept integer pulse coordinates and matching QD77MS or RD77GF4 type 101 CSVs. They share the solver, axis edits and batch checks. The default requires an empty cam list. With `append=true`, existing numbers are reserved and only new tables enter the motion check. Capacity includes retained tables. RD77GF4 reports an estimate when retaining other curve formats. The hardware configuration comes from the template.

For [constrained sampling](flying-shear-sampling.md), supply `motor`, `sync`, and `sampling` with `strategy="constrained"`, `max_points` and five error and dynamics bounds. The solver preserves all anchors and minimizes point count on the selected grid. Exhausting the grid or search budget leaves the file unwritten. `output_policy="preview"` performs an in-memory round trip. With limits, `checked` is the default and requires a passing `motion_check` before publication. Without limits, the default is `draft`. Explicit draft mode can save a fixed sample with reported violations. Check `published` separately from `validation`.

Standard stroke curves use degrees and percent. The diagnostic models constant velocity, constant acceleration and simple harmonic interpolation. The harmonic model uses short quintic intervals matched to the sine curve through its second derivative. Sampled stroke and coordinate tables use piecewise linear interpolation, which can retain velocity jumps even when an adjustment's continuous design is C2. `sampled_dynamics` reports velocity jumps and finite-difference estimates of acceleration and jerk, including the cycle seam.

Creation tests cover synthetic QD77MS2/4/16 and RD77GF4 projects, including cross-format CSV input, appending, module selection, cancellation and 65,535-point RD77GF4 encoding and readback.

Positioning tests cover 35 Q-series and 41 R-series Da.2 encodings across the supported models. The QD77MS2 editor displayed two-axis lines and arcs, both switching modes, current value change, NOP, conditional JUMP and a three-repeat loop. The RD77GF4 editor displayed the helical motion, linear-axis pitch count and the four-axis order 1, 4, 2, 3. All four generated positioning tables matched a GX Works3 save with the same settings.

Motion settings tests cover all four models, including cross-axis references and condition tables. Separate offline native checks on QD77MS2 and RD77GF4 verified mark detection, positioning and acceleration group selection. The Q editor also showed the imported virtual and real drive assignments, an output following encoder 801, CPU encoder resolution 8192 and two separate command generation positions (+2222 and −2222). The R editor showed the 3/2 main gear, cam 2, a two-step block and a conditional wait. These checks did not run any machinery.

Simple Motion 1.7.0.1 cold-opened a new Q03UDV / QD77MS2 PCW. The native list showed No.001 and No.012 with 16 and 5 points. Both CSV exports matched byte for byte. Save As preserved the complete motion stream including the three edited axis values. This blank template had no amplifier assigned, so the axis values were verified in the re-saved file. No controller was connected.

GX Works3 1.128.0.1 cold-opened an R04CPU / RD77GF4 project created from a zero-cam template. Simple Motion displayed No.0002, No.0012 and the appended No.1024. All 24 exported coordinate pairs matched, and the axis page showed the requested Pr.2, Pr.3 and Pr.8. Native size calculations matched the offline results for three projects with 3, 8 and 9 tables.

GX Works3 1.130L opened a second R04CPU / RD77GF4 project. Simple Motion displayed 16, 21 and 3 coordinates for cams 2, 12 and 1024. On a separate copy, the native adapter rebuilt the project with zero errors and warnings, saved it and reopened it in a new process. The module data, including all 40 coordinates and 19 positioning rows, was unchanged. The original network parameter page showed a warning icon. This check did not validate the network, run a simulation or drive hardware.

Native validation used offline project files. GX Works2 1.635.0.1 checked and cold-opened the Q03UDV Ethernet rewrite. GX Works3 1.128.0.1 checked and cold-opened FX5U and R04CPU IPv4 rewrites. Simple Motion 1.7.0.1 cold-opened the QD77MS2 PCW cam and axis rewrites and exported all 17 adjusted coordinates byte for byte. Earlier CSV validation round-tripped 256 coordinates and verified the QD77MS2 native coordinate-count limit.

GX Works3 1.128.0.1 reported zero module parameter errors on the RD77GF4 offline copy. Independent cold opens reproduced all three axis values and both native CSV exports matched all 256 coordinates after growth from 17 points.

### Active-window editing

The editor tools check the protection state of the saved project bound to the window before accessing program text. Changes to protection settings that have not been saved are outside that file check.

The six tools below are available in MCP `--mode local` on an interactive Windows desktop with a bound native window, project and editor. Use them when the operator explicitly requests active-window or foreground work. Saved source editing defaults to the offline path. Verified writes leave changes in the editor for the operator to save. A complete read that exceeds the MCP response limit returns `READ_OBJECT_TOO_LARGE`.

| Active editor | MCP tools | Write scope and observed limits |
| --- | --- | --- |
| GX Works2 ST | `read_gxworks2_active_st`, `edit_st_selection` | Read Program, FB and supported Function bodies with optional line pagination. All pages include the digest of the full native text. The edit uses unique context and optionally the same digest before replacing the anchored selection in `RichEdit20W`. Optional `syntax_check` checks the candidate body at syntax-only scope. The project stays open with unsaved edits. |
| GX Works2 simple LD | `read_live_ladder`, `apply_live_ladder_diff` | The tool binds the offline Write page through the exact project and program. Physical edits use GX Works2's ladder block list for a single instruction or the native step gutter for a whole block. Both reopen the block list for independent Unicode readback of steps, instructions, statements and notes. The existing CSV path compares a fresh export after full active-program import. It supports known width profiles for FX3U/FX3UC, FX3G/FX3GC, FX3S and Q03UDV. Q03UDV width-dependent operands require saved project allocation. |
| GX Works3 ST | `read_active_st`, `replace_active_st` | UI Automation reads the active editor. Foreground writes use the native Go To Line command, replace the matched span and read back the full source. The write is refused if the clipboard contains non-text data that cannot be fully restored. The target reports `software_version` and `previously_verified` for diagnostics. |

GX Works3 1.128.0.1 was exercised up to 154 lines and 6,983 normalized ST characters. The truncation threshold has yet to be measured. On 1.130.0.1 an FX5U live edit rejected a stale source, replaced a second-line expression and confirmed the full text. A separate save, rebuild and independent cold reopen preserved the change.

GX Works2 `apply_live_ladder_diff` defaults to `write_mode="auto"`. A supported single instruction or block uses physical local editing. A compatible wider diff uses `active_program_csv`. Select `local_block` to require a physical write or `csv` to use the existing whole-active-program CSV path. Local receipts identify `ladder_block_list` or `ladder_block_native` and `independent_ladder_block_list` readback. A call without a write reports `write_scope="none"`. The separate `read_live_ladder` tool still exports CSV to get the full program.

Physical writes use the same runtime eligibility checks across the programmable GX Works2 FX, Q and L models. The tool binds an unlabeled simple LD Program, resolves the block-list command from the loaded English, Simplified Chinese or Japanese menu, and checks the native controls and step widths. The Q/L planner uses the saved device allocation. In Q/L a list commit can change the stored width of an inline note. Native paste can mark the same note with an asterisk and allocate a step. Both paths verify the Unicode annotation and the resulting steps. Native gutter operations address the first instruction, which can follow a separately numbered statement.

Jump and the block list check the whole program for unconverted ladder before editing. A discard prompt is declined and returns `unconverted_program`. The native gutter uses Cut for deletion and refuses END, pointer and control-flow boundaries. Copy verifies foreground focus, a new clipboard sequence and the expected PID. The operation reports the pure-text clipboard restoration outcome in `clipboard_status`. Each physical write reports `atomic_undo=false`. Whole-block replacement pastes and independently verifies the new block before cutting the relocated old block. Its receipt reports completed phases and any unconfirmed dispatch.

For a saved project with a single Ladder Program, a donor uses an isolated copy of the exact project and contains only the replacement block and END in its program. A multi-program project requires a compatible captured blank donor and matching allocation. Unsupported layouts, encodings and operand forms are rejected before a physical write. Explicit `csv` retains its own CPU and step-width coverage.

The 1.635.0.1 offline desktop sample covered nine CPU menu selections. FX3U/FX3UC, FX3G/FX3GC, FX3S, Q00U, Q03UDV, Q06UDV, L02/L02-P, L06/L06-P and L26/L26-P passed in English and Simplified Chinese. Seven passed in Japanese. The local Japanese installation returned `ES:03ff0004` for Q03UDV and Q06UDV before editing. Q00U passed in Japanese. The sample verified Unicode statements and notes, a list replacement, native two-phase replacement and independent readback with zero CSV transfers. These are menu selections for the test projects. Individual members of a combined menu selection have no separate native test result.

Physical local edits also passed on isolated offline VMware snapshots of 1.576.0.1 and 1.615.0.1 with the Simplified Chinese UI. On each version, FX3U/FX3UC, Q03UDV and L02/L02-P passed list replacement and native two-phase replacement with Unicode annotations, independent readback, zero CSV transfers and confirmed donor exit. All six reported `adapted`. The calls took 3.96–4.33 s for list replacement and 13.43–15.11 s for two-phase replacement, including verification and donor exit.

On the mixed offline FX3U project with Chinese statements and notes, a three-way parallel branch, a timer and a P0 subroutine, a previous production call took 5.21 s for an instruction replacement, 5.27 s for an insertion, and 4.11 s for a deletion. Block insertion took 15.03 s and two-phase replacement took 19.17 s, including donor startup and exit. Block Cut took 6.68 s. The calls performed zero active-program CSV transfers. The two grey-block checks preserved the unrelated X7 draft.

On GX Works2 1.635.0.1 with the English UI, FX3U/FX3UC and Q03UDV each passed replacement from `MOV` to `DMOV`, insertion of a branch with a Chinese statement, and deletion of that branch. Both existing programs contained Chinese statements and notes, timer and counter outputs, loops and a subroutine. FX3G/FX3GC and FX3S each passed a basic insertion with a Chinese statement. FX CSV text with a leading asterisk is refused for editing because the IDE changed its asterisk prefix during import. Q03UDV CSV uses `RET` for a subroutine return. Unconverted blocks are refused when their caption or the native CSV notice identifies them.

GX Works2 active LD and ST receipts include `software_version` and `version_support_tier`. Version 1.635.0.1 is `verified`. Other 1.x versions may qualify as `adapted` only through their bound Win32/UIA layout and the exact editor title. LD also confirms the localized Edit menu labels and command IDs, then checks each native dialog before accepting it. ST checks the process-owned writable `RichEdit20W` with control ID 100 and uses the bound tree and MDI messages for navigation. An existing UI Profile for the same installation may rule out conflicting title evidence. Internal ABI and managed engineering keep their exact-version guards.

Installed GX Works2 versions 1.576.0.1 and 1.615.0.1 each returned `adapted` in isolated offline VMware tests using the Simplified Chinese UI and FX3U/FX3UC projects. Both passed LD navigation from device comments to MAIN, CSV insertion with a rung statement and re-export, and ST Program selection replacement with full readback. Both refused LD reads and edits with `read_only_mode` while the native page showed `[PRG]读取 MAIN (只读) 3步`. Version 1.640.0.1 has simulated layout coverage only.

On 1.635.0.1, the Simplified Chinese and Japanese UIs both passed LD navigation from device comments to MAIN, insertion and CSV readback. The Japanese CSV contract uses its own column names, confirmation text and progress labels, verified with a 3,001-record program. These sessions used the host's Simplified Chinese Windows file-picker buttons. Offline Read mode, monitoring, simulation, RUN-write and unconverted messages have explicit refusal paths. The localized monitoring, simulation and RUN-write patterns were checked from local resources and tests.

English ST Function selection editing was exercised with BOOL (`Bit`), INT (`Word[Signed]`), DINT (`Double Word[Signed]`), REAL (`FLOAT (Single Precision)`), and STRING(32) (`String(32)`). Simplified Chinese and Japanese UIs each passed a BOOL Function edit, and Japanese Program and FB bodies were read by their exact native titles. Unsized String and `Word[Signed](0..1)` were observed during English Function creation. A caption or dialog missing from the accepted vocabulary is refused.

GX Works3 ordinary LD is experimental CLI only. It requires explicit native conversion followed by a fresh export and comparison. MCP FBD/LD editing works on saved `.gx3` files. GX Works3 `AttachProject` followed by XML import destroys the original editor page HWND and is excluded from in-place editor writes.

## Unsupported operations

gxw2_headless_workspace covers the retired internal COM paths for project creation, editing, saving, compiling, checks, assignments, locations, references and tasks. gxw2_live_active_document covers the retired process-memory graph and label transport and persistent sessions that require it. Both return CAPABILITY_UNSUPPORTED and list supported alternatives. Existing Web routes and MCP names remain available for callers to receive that status.

Compatible shipped Ladder and FBD templates can be used to generate new GXW files. Existing supported Ladder, ST, FBD and SFC projects can still be edited offline. New ST and SFC without a compatible source can be delivered as source artifacts. GUI compilation remains available through visible GX Works2 workflows. compile_project builds Core artifacts.

See [interface provenance](INTERFACE-PROVENANCE.md) and the [interoperability principles](INTEROPERABILITY.md).
