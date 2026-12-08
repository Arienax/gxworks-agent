# Native capabilities

`inspect_native_environment` reports schema version 2 and availability for five providers. On Windows the checker reads local file metadata, Authenticode trust status and COM registration. `configure_native_environment` saves the compatibility report. Individual operations check their project, session and station requirements separately.

## Capability Registry

| Capability | Provider | Dependencies and provenance | Unavailable behavior |
| --- | --- | --- | --- |
| gxw2_offline_read, gxw2_offline_write | OfflineProjectProvider | Saved GXW or supported template. self_authored_offline. | Core rejects unsupported formats, project types and edits. |
| gxw3_offline_read, gxw3_offline_write | OfflineProjectProvider | Supported saved GX3. self_authored_offline. | Unsupported edits or unreadable source are rejected. |
| mx_simulator2 | OfficialComSdkProvider | Released x86 helper, compatible MX Component ActProgType and Simulator2. vendor_documented_sdk. | Missing registration makes the capability unavailable. Session connection uses the selected Simulator2 route. |
| mx_hardware_read | OfficialComSdkProvider | Released x86 helper, licensed MX Component ActUtlType and configured logical station. vendor_documented_sdk. | Missing registration makes the capability unavailable. A rejected station connection produces no reading. |
| gxw3_com | RegisteredComProvider | Licensed GX Works3 x86 installation, matching COM and TypeLib registration, and local adapter. `vendor_registered_typelib`. | Path and contract mismatches prevent COM activation. See [GX Works3 interface provenance](INTERFACE-PROVENANCE.md#gx-works3-registered-typelib) for download-list limitations and the authorization status. |
| gxw2_csv | OfficialImportExportProvider | Supported GX Works2 CSV table. official_file_exchange. | Invalid or unsupported CSV is rejected. Interactive transfer uses gxw2_gui_csv. |
| gxw3_plcopen_xml | OfficialImportExportProvider | Supported PLCopen XML project. official_file_exchange. Native transfer depends on the COM Provider. | The file exchange rejects unsupported content. The native operation reports missing or incompatible COM separately. |
| gxw2_gui_compile, gxw2_gui_csv | UiAutomationProvider | Licensed GX Works2 x86, pywinauto, interactive Windows desktop and a bound project. ui_automation. | Missing software or ambiguous desktop state prevents the operation. |

### GX Works2 batch compile

`application.gxw2_batch_compile.batch_edit_and_compile` accepts saved GXW bytes and batches supported existing Ladder, ST, FBD and SFC edits with declaration patches. A failed offline syntax or semantic check returns before the desktop is used. Unverified offline checks remain visible in the receipt. Each accepted batch publishes a new `rev-NNNN.gxw` under a temporary working directory and rebuilds it once using an owned visible GX Works2 1.635.0.1 window. Consecutive batches can switch projects in the same process. The receipt includes offline findings, the native summary, accessible diagnostic rows when available, and separate offline, window switching and compile timings. Request `save_compiled=True` to receive saved bytes when the compiler reports zero errors.

`WarmCompileSession` accepts an idle timeout in seconds and supports explicit `close()`. The default shared session uses 300 seconds. The working directory is temporary and is removed after verified cleanup. A modal dialog, lost focus or uncertain process identity can stop automation and leave the working copy available until the original process exits. The workflow requires an interactive Windows desktop and uses the existing Simplified Chinese, English and Japanese vocabulary for dialog matching. It remains an explicit GUI workflow.

The live test covers the English GX Works2 interface with a CP936 FX3U project. When closing an already compiled managed revision, the workflow can discard unsaved compiler state after it verifies the observed English save prompt and its standard Yes and No buttons. Other save prompts require operator action. Keep the owned window reserved for the batch workflow while the session is open.

Batch receipts include `phase_timings_ms` for staging, launch and validation, project close and open, codepage verification, rebuild and optional snapshot. Phases skipped by a batch report 0.0 ms. The existing top-level timings retain their scope.

### GX Works2 UI diagnostics and local profiles

`inspect_gxworks2_ui` reads bounded foreground, dialog, control and status-bar metadata using Win32 and UI Automation. `live` samples a visible window, `cache` checks local installation and Windows locale metadata, and `auto` uses a matching profile when there is no explicit target. Use `session_id` or `process_id` to select a window when more than one is visible. Cache mode can run with GX Works2 closed. Its UI language is the last observed value when the installation and locale fields match.

`save_gxworks2_ui_profile` explicitly observes one live window and atomically merges its reusable samples into `gxworks2-ui-profile.json` in the user data directory. The executable path, software version, observed UI language, system ACP, system UI language and user UI language form the fingerprint. Mismatches report `stale`; a save under a new fingerprint starts a fresh profile. The cache stores window patterns, dialog text and button IDs, and status-bar samples. Live foreground and window identity remain in the live result. Neither tool changes focus, clicks controls or manages the GD2 process. Warm automation continues to verify its targets against the live desktop.

### Active-window editing

The six tools below are available in MCP `--mode local` on an interactive Windows desktop with a bound native window, project and editor. Verified writes leave changes in the editor for the operator to save. A complete read that exceeds the MCP response limit returns `READ_OBJECT_TOO_LARGE`.

| Active editor | MCP tools | Write scope and observed limits |
| --- | --- | --- |
| GX Works2 ST | `read_gxworks2_active_st`, `edit_st_selection` | Read Program, FB and supported Function bodies with optional line pagination. All pages include the digest of the full native text. The edit uses unique context and optionally the same digest before replacing the anchored selection in `RichEdit20W`. Optional `syntax_check` checks the candidate body at syntax-only scope. The project stays open with unsaved edits. |
| GX Works2 simple LD | `read_live_ladder`, `apply_live_ladder_diff` | The tool finds the requested program through its exact project tree path and verifies the offline Write page before exporting. The edit imports the full program CSV and independently compares the re-export row by row, including steps, statements and notes. Supported width profiles are FX3U/FX3UC, FX3G/FX3GC, FX3S and Q03UDV. Q03UDV width-dependent operands require the saved project allocation. An insertion may include a single-line statement. Edits refuse ambiguous row ownership, unknown widths, protected control-flow boundaries and unconverted blocks. |
| GX Works3 ST | `read_active_st`, `replace_active_st` | UI Automation reads the text. Foreground writes use the native Go To Line command, replace only the matched span and read back the full source. The write is refused if the clipboard contains non-text data that cannot be fully restored. GX Works3 1.128.0.1 was exercised up to 154 lines and 6,983 normalized characters. The truncation threshold has yet to be measured. |

On GX Works2 1.635.0.1 with the English UI, FX3U/FX3UC and Q03UDV each passed replacement from `MOV` to `DMOV`, insertion of a branch with a Chinese statement, and deletion of that branch. Both existing programs contained Chinese statements and notes, timer and counter outputs, loops and a subroutine. FX3G/FX3GC and FX3S each passed a basic insertion with a Chinese statement. FX CSV text with a leading asterisk is refused for editing because the IDE changed its asterisk prefix during import. Q03UDV CSV uses `RET` for a subroutine return. Unconverted blocks are refused when their caption or the native CSV notice identifies them.

GX Works2 active LD and ST receipts include `software_version` and `version_support_tier`. Version 1.635.0.1 is `verified`. Other 1.x versions may qualify as `adapted` only through their bound Win32/UIA layout and the exact editor title. LD also confirms the localized Edit menu labels and command IDs, then checks each native dialog before accepting it. ST checks the process-owned writable `RichEdit20W` with control ID 100 and uses the bound tree and MDI messages for navigation. An existing UI Profile for the same installation may rule out conflicting title evidence. Internal ABI and managed engineering keep their exact-version guards.

Installed GX Works2 versions 1.576.0.1 and 1.615.0.1 each returned `adapted` in isolated offline VMware tests using the Simplified Chinese UI and FX3U/FX3UC projects. Both passed LD navigation from device comments to MAIN, CSV insertion with a rung statement and re-export, and ST Program selection replacement with full readback. Both refused LD reads and edits with `read_only_mode` while the native page showed `[PRG]读取 MAIN (只读) 3步`. Version 1.640.0.1 has simulated layout coverage only.

On 1.635.0.1, the Simplified Chinese and Japanese UIs both passed LD navigation from device comments to MAIN, insertion and CSV readback. The Japanese CSV contract uses its own column names, confirmation text and progress labels, verified with a 3,001-record program. These sessions used the host's Simplified Chinese Windows file-picker buttons. Offline Read mode, monitoring, simulation, RUN-write and unconverted messages have explicit refusal paths. The localized monitoring, simulation and RUN-write patterns were checked from local resources and tests.

English ST Function selection editing was exercised with BOOL (`Bit`), INT (`Word[Signed]`), DINT (`Double Word[Signed]`), REAL (`FLOAT (Single Precision)`), and STRING(32) (`String(32)`). Simplified Chinese and Japanese UIs each passed a BOOL Function edit, and Japanese Program and FB bodies were read by their exact native titles. Unsized String and `Word[Signed](0..1)` were observed during English Function creation. A caption or dialog missing from the accepted vocabulary is refused.

GX Works3 ordinary LD is experimental CLI only. It requires explicit native conversion followed by a fresh export and comparison. The GX Works3 FBD/LD network list uses a custom-drawn container and could not be located reliably in the native editor, so it has no MCP tool. GX Works3 `AttachProject` followed by XML import destroys the original editor page HWND and is excluded from in-place editor writes.

## Unsupported operations

gxw2_headless_workspace covers the retired internal COM paths for project creation, editing, saving, compiling, checks, assignments, locations, references and tasks. gxw2_live_active_document covers the retired process-memory graph and label transport and persistent sessions that require it. Both return CAPABILITY_UNSUPPORTED and list supported alternatives. Existing Web routes and MCP names remain available for callers to receive that status.

Compatible shipped Ladder and FBD templates can be used to generate new GXW files. Existing supported Ladder, ST, FBD and SFC projects can still be edited offline. New ST and SFC without a compatible source can be delivered as source artifacts. GUI compilation remains available through visible GX Works2 workflows. compile_project builds Core artifacts.

See [interface provenance](INTERFACE-PROVENANCE.md) and the [interoperability principles](INTEROPERABILITY.md).
