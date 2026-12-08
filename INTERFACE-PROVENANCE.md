# Interface provenance

## Retained interfaces

| Module | Interface and source | Authorization and scope |
| --- | --- | --- |
| Offline GXW and GX3 | The project-authored parsers and writers in src/gxw and src/gx3 operate on saved files and supported templates. | self_authored_offline. Vendor formats, templates and other third-party material retain their applicable rights. |
| MX Component | The Simulator2 helper uses ActProgType and the documented UNIT_SIMULATOR2 route. The hardware reader uses ActUtlType with the user’s logical station. The compatibility checker reports x86 and x64 controls. | vendor_documented_sdk. Requires the user’s licensed local MX Component installation. [MX Component Version 5 Reference Manual](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/sh082395eng/sh082395engi.pdf) |
| GX Works3 COM Adapter | Windows x86 COM registration selects the local GXW3Call.dll. The adapter binds 5 interfaces and 29 method declarations from the registered GXW3CallLib TypeLib. | registered_typelib_unlicensed. **No Mitsubishi Electric written third-party SDK authorization has been obtained.** Before commercialization, review the installed product’s EULA and request written authorization through the e-F@ctory Alliance. [Mitsubishi Electric e-F@ctory Alliance](https://www.mitsubishielectric.com/fa/solutions/digital-manufacturing/en/alliance/) |
| GX Works2 CSV exchange | The project reads and writes documented CSV files for supported programs, comments and declarations. | official_file_exchange. [GX Works2 operating manuals](https://www.mitsubishielectric.com/fa/download/search.page?kisyu=%2Fplceng&mode=manual&q=GX+Works2) |
| GX Works3 XML exchange | src/gxworks3/project_xml.py prepares supported PLCopen XML exchanges. Native import and export also depend on GX Works3-specific extensions and the registered COM contract. | official_file_exchange for the format. Native COM calls carry the authorization status above. [IEC 61131-10](https://webstore.iec.ch/en/publication/33034) · [PLCopen XML exchange](https://www.plcopen.org/standards/xml-echange/) · [GX Works3 Operating Manual catalog](https://www.mitsubishielectric.com/fa/download/search.page?kisyu=%2Fplceng&mode=manual&q=GX+Works3) |
| Windows desktop automation | pywinauto, visible Win32 controls and Microsoft Active Accessibility support GX Works2 CSV operations and CompileInspector. | ui_automation. Requires a licensed installation and interactive session. Users and legal reviewers should check the applicable EULA provisions for automation. [Microsoft Active Accessibility](https://learn.microsoft.com/en-us/windows/win32/winauto/how-active-accessibility-works) |

The owned GX Works2 batch compiler uses Win32 window messages for visible controls, Microsoft UI Automation for status and option-tree access, and Microsoft Active Accessibility for compile rows. The loaded-language check uses Windows Tool Help module metadata. [UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32) · [Tool Help module snapshots](https://learn.microsoft.com/en-us/windows/win32/api/tlhelp32/nf-tlhelp32-createtoolhelp32snapshot)

## GX Works3 registered TypeLib contract

The adapter checks the x86 registry InprocServer32 paths under HKCR/CLSID and the TypeLib path under HKCR/TypeLib. It opens GXW3CallLib with LoadTypeLibEx and REGKIND_NONE, verifies LIBID {B315BAD7-5F04-4D1B-9689-EA2F41BC5BF4} and version 1.0, and binds the dual interfaces by IID, method name, signature and ITypeInfo oVft. [Microsoft LoadTypeLibEx documentation](https://learn.microsoft.com/en-us/windows/win32/api/oleauto/nf-oleauto-loadtypelibex)

| Interface | CLSID | IID | Consumed methods |
| --- | --- | --- | --- |
| IGXW3CallProduct | 8da501e2-a5c2-48f5-9e18-b396fe88c5dc | 7ad9a457-0428-4b0d-9bb0-7dd3267821f6 | InitializeEX, GetPlcSeriesList, GetPlcTypeList, GetLanguageTypeList |
| IGXW3CallProject | b8fb0f14-3102-4c45-bc50-ddd931402475 | e08d3c60-12e5-4f3c-9a79-315cfbfe3389 | InitializeEX, GetPlcTypeString, CreateNewProject, OpenProject, CloseProject, SaveProject, SaveAsProject, ExportProjectXml, ImportProjectXml, IsProjectCompiled, RebuildProject, GetPOUNames, GetFileListForDownload, GetLabelDeviceComment |
| IGXW3CallSession | 6896a2ff-5f4e-4540-a167-00e220c5a521 | 7ecae380-ec16-4562-a71b-3046455b5a7c | InitializeEX, IsSimulation |
| IGXW3CallView | 9b637eca-ad0c-44a8-a8dc-8d84aa631894 | 8bc7e5ad-7b5d-443d-8bd7-08a098327080 | InitializeEX, StartSimulator, StopSimulator |
| IGXW3CallCommunication | 59f35404-36d9-4291-92de-1e8f5f540f13 | 69f228f8-5ec3-4dc6-b870-63dc1a258aee | InitializeEX, ReadDeviceRandom, IsPlcOnline, DeviceWriteOpen, DeviceWriteRun, DeviceWriteClose |

The method contract includes the 32-byte project identifier. The adapter also verifies the full field layouts of ST_PRODUCT_INFO (48 bytes, alignment 4) and _ST_OBJNAME (514 bytes, alignment 2).

### Download record alignment

The TypeLib declares _ST_PLC_FILE_DATA as 568 bytes with alignment 8. The field offsets are 0 for wFileType, 2 for wcFileName, 516 for lDriveNo, 520 for cFilePassword and 560 for ullFileSize. The observed GXW3Call.dll 1.28.5.1 runtime returns 561-byte records with Pack=1 and the size at byte 553. By default the adapter omits download-list requests and reports `pou_download.status=unsupported` with `download_layout_unconfirmed` when the check is needed. Compilation, save, cold reopen and XML exchange can still complete. The explicit `GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES=1` option requires version 1.28.5.1 and the verified TypeLib layout. The call receipt records version_specific_packed_opt_in. Because the registered TypeLib declaration and runtime record layout disagree, download-list inspection stays disabled by default.

The worker records Authenticode status for GXW3.exe and GXW3Call.dll. With GX_REQUIRE_VENDOR_SIGNATURE=1, both must pass Windows trust verification before COM activation. Signature and registration evidence describe technical properties of the local files. Authorization requires a separate legal determination. [Microsoft WinVerifyTrust documentation](https://learn.microsoft.com/en-us/windows/desktop/api/wintrust/nf-wintrust-winverifytrust)

## Retired public components

The public release removed PrivateAnchorResolver, PublicRecordTransport, LiveAnchorResolver, ActiveDocument.cs, NativeUiLease.cs, LegacyNavigatorContract.cs, NativeExceptionTrace.cs and PlcAi.WorkspaceSourceSave.exe. The GX Works2 legacy Navigator TypeLib in the audited installation lacks the extensions used by the retired headless adapter. Headless workspace and process-memory operations return unsupported. Historical records are kept outside the public distribution.

See [interoperability policy](INTEROPERABILITY-POLICY.md), [native capabilities](NATIVE-CAPABILITIES.md) and [license scope](LICENSE-SCOPE.md).
