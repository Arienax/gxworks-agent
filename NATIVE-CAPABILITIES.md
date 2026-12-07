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

## Unsupported operations

gxw2_headless_workspace covers the retired internal COM paths for project creation, editing, saving, compiling, checks, assignments, locations, references and tasks. gxw2_live_active_document covers the retired process-memory graph and label transport and persistent sessions that require it. Both return CAPABILITY_UNSUPPORTED and list supported alternatives. Existing Web routes and MCP names remain available for callers to receive that status.

Compatible shipped Ladder and FBD templates can be used to generate new GXW files. Existing supported Ladder, ST, FBD and SFC projects can still be edited offline. New ST and SFC without a compatible source can be delivered as source artifacts. GUI compilation remains available through visible GX Works2 workflows. compile_project builds Core artifacts.

See [interface provenance](INTERFACE-PROVENANCE.md) and [interoperability policy](INTEROPERABILITY-POLICY.md).
