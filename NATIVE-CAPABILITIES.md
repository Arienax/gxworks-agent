# Native capabilities

inspect_native_environment reports schema version 2, four Providers and their availability. On Windows the checker reads file metadata, SHA-256, PE architecture, Authenticode trust status and COM registration. configure_native_environment saves the selected compatibility report. An available installation is a prerequisite. Individual operations check the project, session and configured station separately.

## Capability Registry

| Capability | Provider | Dependencies and authorization | Unavailable behavior |
| --- | --- | --- | --- |
| gxw2_offline_read, gxw2_offline_write | OfflineProjectProvider | Saved GXW or supported template. self_authored_offline. | Core rejects unsupported formats, project types and edits. |
| gxw3_offline_read, gxw3_offline_write | OfflineProjectProvider | Supported saved GX3. self_authored_offline. | Unsupported edits or unreadable source are rejected. |
| mx_simulator2 | OfficialComSdkProvider | Released x86 helper, compatible MX Component ActProgType and Simulator2. vendor_documented_sdk. | Missing registration makes the capability unavailable. Session connection uses the selected Simulator2 route. |
| mx_hardware_read | OfficialComSdkProvider | Released x86 helper, licensed MX Component ActUtlType and configured logical station. vendor_documented_sdk. | Missing registration makes the capability unavailable. A rejected station connection produces no reading. |
| gxw3_com | OfficialComSdkProvider | GX Works3 x86, matching COM registration, registered TypeLib and local adapter. registered_typelib_unlicensed. | Path and contract mismatches prevent COM activation. Download verification rejects unconfirmed layouts. See [download record alignment](INTERFACE-PROVENANCE.md#download-record-alignment). |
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

## Unsupported operations

gxw2_headless_workspace covers the retired internal COM paths for project creation, editing, saving, compiling, checks, assignments, locations, references and tasks. gxw2_live_active_document covers the retired process-memory graph and label transport and persistent sessions that require it. Both return CAPABILITY_UNSUPPORTED and list supported alternatives. Existing Web routes and MCP names remain available for callers to receive that status.

Compatible shipped Ladder and FBD templates can be used to generate new GXW files. Existing supported Ladder, ST, FBD and SFC projects can still be edited offline. New ST and SFC without a compatible source can be delivered as source artifacts. GUI compilation remains available through visible GX Works2 workflows. compile_project builds Core artifacts.

See [interface provenance](INTERFACE-PROVENANCE.md) and [interoperability policy](INTEROPERABILITY-POLICY.md).
