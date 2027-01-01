# Third-party notices

The project's own copyright, original repository and author attribution are
recorded in [NOTICE](NOTICE), retained in source copies and in released packages.

GXWorks Agent is independent of Mitsubishi Electric. GX Works, MELSEC and
Mitsubishi Electric are trademarks of their respective owners. This repository
ships project-authored helpers and blank project templates for interoperability. GX Works2, GX Works3 and MX Component binaries and manuals are obtained separately from Mitsubishi Electric. See [license scope](LICENSE-SCOPE.md).

The GX Works3 adapter uses the locally registered GXW3CallLib TypeLib. Third-party integration authorization remains unconfirmed. See [interface provenance](https://github.com/Arienax/gxworks-agent/blob/main/docs/INTERFACE-PROVENANCE.md#third-party-integration-authorization).

XML exchange follows IEC 61131-10 and PLCopen XML within the supported scope. [IEC 61131-10](https://webstore.iec.ch/en/publication/33034) · [PLCopen XML](https://www.plcopen.org/standards/xml-echange/)

See the [interoperability principles](https://github.com/Arienax/gxworks-agent/blob/main/docs/INTEROPERABILITY.md) and [native capabilities](https://github.com/Arienax/gxworks-agent/blob/main/docs/NATIVE-CAPABILITIES.md).

Python and npm dependencies retain their own licenses and copyright notices.
Dependency versions are listed in `requirements/` and `web/package-lock.json`.
Distributors of binaries must collect and retain the notices required by the
dependencies they include. The project's [AGPL-3.0-only license](LICENSE) and
[Section 7 terms](ADDITIONAL-TERMS.md) do not replace those terms. The
dependency notices in a binary package may also cover build tools and
optional dependencies present in the build environment.

Web Ladder generation embeds the DeepSeek Harness Python SDK and distributes
the independent DSH SDK runtime, copyright (c) 2026 DeepSeek, under MIT.
The SDK source attribution and retained license are in
`src/integrations/dsh_runtime/vendor/`; Full packages also include the standalone
runtime and its Node.js and dependency notices under `dsh-runtime/`.
DSH Desktop and its user settings are not required or copied into the product.

ST recognition uses [tree-sitter](https://github.com/tree-sitter/tree-sitter)
0.25.2 and [tree-sitter-iec61131-3-st](https://github.com/HeytalePazguato/tree-sitter-iec61131-3-st)
0.1.2, pinned at commit `00e24f50f8ded0d71c146659030fb66d7c4d1529`.
Both retain their MIT licenses. Binary distributions include their original
license files under dependency notices. GX source adaptation and PLC semantics
are maintained in GXWorks Agent Core.

The official manual reader uses pypdfium2 5.14.0 under Apache-2.0 or
BSD-3-Clause. Executable packages include its PDFium binary and the original
wrapper and PDFium dependency notices under `THIRD_PARTY_LICENSES/pypdfium2/`.

## GX Works3 archive support

GX3 inspection uses [py7zr 1.1.4](https://github.com/miurahr/py7zr/tree/v1.1.4)
(LGPL-2.1-or-later). Its compression and volume dependencies include
[inflate64](https://pypi.org/project/inflate64/), [multivolumefile](https://pypi.org/project/multivolumefile/),
[pybcj](https://pypi.org/project/pybcj/) and [pyppmd](https://pypi.org/project/pyppmd/).
Release packages provide the respective LGPL notices and installed versions
under `THIRD_PARTY_LICENSES/<package>/`. A separate license for GXWorks Agent
does not waive these libraries' licensing, source or relinking requirements.

## Web assets

The workbench and simulator viewer include third-party frontend code.
Notices are grouped under `THIRD_PARTY_LICENSES/frontend/` in binary packages.
The npm tarball for `react-remove-scroll-bar` 2.3.8 omits its MIT license file.
The build supplies the [upstream license](https://github.com/theKashey/react-remove-scroll-bar/blob/8ca9ba5ea52de03308fe8ced94f7b159a44d28ff/LICENSE)
from [the retained copy](https://github.com/Arienax/gxworks-agent/blob/main/packaging/licenses/react-remove-scroll-bar-2.3.8.LICENSE).

## Knowledge resources

The default `references_only` build includes a manual catalog and source
references. The optional `full_facts` profile adds the project-authored fact
database and original cases. Vendor manuals and original manual-text indexes
are excluded. References do not grant a vendor license. See the
[optional knowledge source notices](https://github.com/Arienax/gxworks-agent/blob/main/resources/manuals/THIRD_PARTY_NOTICES.md).
