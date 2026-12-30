# Interface provenance

| Interface | Provenance | Source |
| --- | --- | --- |
| Offline GXW and GX3 | `self_authored_offline` | Independently implemented codecs read and write supported project snapshots and templates. |
| MX Component | `vendor_documented_sdk` | The Simulator2 helper uses ActProgType and the hardware reader uses ActUtlType with a configured logical station. [Mitsubishi Electric MX Component reference manual](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc/sh082395eng/sh082395engi.pdf) |
| GX Works2 CSV and GX Works3 XML | `official_file_exchange` | CSV follows the documented GX Works2 format. XML follows IEC 61131-10 and PLCopen XML within the supported scope. Native GX Works3 transfer also depends on the registered COM interface. [GX Works2 manuals](https://www.mitsubishielectric.com/fa/download/search.page?kisyu=%2Fplceng&mode=manual&q=GX+Works2) · [IEC 61131-10](https://webstore.iec.ch/en/publication/33034) · [PLCopen XML](https://www.plcopen.org/standards/xml-echange/) |
| Windows desktop automation | `ui_automation` | GX Works2 GUI workflows use standard Win32 controls, Windows UI Automation and Microsoft Active Accessibility. GX Works3 active ST uses Windows UI Automation for reading and the native line-jump command for editing. See [active-window capabilities](NATIVE-CAPABILITIES.md#active-window-editing). [Windows UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32) · [Microsoft Active Accessibility](https://learn.microsoft.com/en-us/windows/win32/winauto/how-active-accessibility-works) |
| GX Works3 COM | `vendor_registered_typelib` | The adapter uses the GXW3CallLib TypeLib registered by the local GX Works3 installation. |

The current release does not provide features that depend on unpublished internal interfaces or process-memory access.

## GX Works3 registered TypeLib

Adapter protocol 2 requires a protection query on existing projects. The `check_protection` operation opens a temporary project copy read-only, calls `GetPOUsLockedByBlockPassword` on the registered project interface and closes the copy. The adapter records the count without enumerating names. Native operations that open existing projects also check for locked POUs before requesting project content, compiling or starting a simulator. The access decision requires a successful query on the same file contents.

Simulator3 resolves the registered project, session, view and communication methods used by each operation. It checks their signatures and vtable offsets without a DLL file-version allowlist. It does not inspect the product catalog, POU name records or download list. Scenario writes require an owned, active simulation and a matching simulator CPU before each write batch.

The adapter resolves the registered x86 TypeLib for the selected GXW3Call.dll and checks its identity, declared version and required signatures. Download-list checks are off by default. Set `GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES=1` to request them. The adapter checks the registered `_ST_PLC_FILE_DATA` layout (568 bytes, size field at offset 560) and requires the COM allocation to match the record count times the packed stride before reading the array. An ambiguous size stops the check. GXW3Call.dll `1.28.5.1` and `1.29.0.1` returned 561-byte records with the size field at offset 553. Reading the list transfers nothing to a PLC.

### Third-party integration authorization

Users must supply their own licensed installations of the vendor software and assess the applicable terms. Local COM and TypeLib registration identify the interface used by the adapter. Third-party integration authorization remains unconfirmed. The project has not obtained written third-party SDK authorization from Mitsubishi Electric.

See the [interoperability principles](INTEROPERABILITY.md), [native capabilities](NATIVE-CAPABILITIES.md), and [license scope](../LICENSE-SCOPE.md).
