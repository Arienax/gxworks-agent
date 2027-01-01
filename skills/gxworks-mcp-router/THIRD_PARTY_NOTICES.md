# Third-Party Notices

GXWorks Agent is licensed under [AGPL-3.0-only](LICENSE) with [Section 7 terms](ADDITIONAL-TERMS.md) for marked material. Third-party components retain their own licenses and copyright notices. [Attribution](NOTICE) · [License scope](LICENSE-SCOPE.md)

## DeepSeek Harness

[Vendored Python SDK](https://github.com/Arienax/gxworks-agent/blob/main/src/integrations/dsh_runtime/vendor/README.md) and standalone runtime · [MIT](https://github.com/Arienax/gxworks-agent/blob/main/src/integrations/dsh_runtime/vendor/LICENSE) · Copyright (c) 2026 DeepSeek

The workbench uses the SDK for ladder generation. Full builds include the runtime and notices for Node.js, ripgrep and other dependencies in `dsh-runtime/`.

## Runtime dependencies

Direct dependencies and selected transitive packages are listed below. See [Python requirements](https://github.com/Arienax/gxworks-agent/blob/main/requirements/README.md) and the [npm lockfile](https://github.com/Arienax/gxworks-agent/blob/main/web/package-lock.json) for versions and platform constraints.

| Python packages | License |
| --- | --- |
| `fastapi`, `filelock`, `jsonschema`, `mcp`, `pydantic`, `tomli` | MIT |
| `haystack-ai`, `openai` | Apache-2.0 |
| `numpy`, `pywinauto`, `uvicorn` | BSD-3-Clause |
| `pywin32` | [Multiple licenses](https://github.com/mhammond/pywin32/blob/b312/README.md#licenses) |
| [tree-sitter 0.25.2](https://github.com/tree-sitter/py-tree-sitter/tree/v0.25.2), [tree-sitter-iec61131-3-st 0.1.2](https://github.com/HeytalePazguato/tree-sitter-iec61131-3-st/tree/00e24f50f8ded0d71c146659030fb66d7c4d1529) | MIT |
| [pypdfium2 5.14.0](https://pypi.org/project/pypdfium2/5.14.0/) | Apache-2.0 OR BSD-3-Clause |
| [py7zr 1.1.4](https://github.com/miurahr/py7zr/tree/v1.1.4), [inflate64](https://pypi.org/project/inflate64/), [multivolumefile](https://pypi.org/project/multivolumefile/), [pybcj](https://pypi.org/project/pybcj/), [pyppmd](https://pypi.org/project/pyppmd/) | LGPL-2.1-or-later |

| npm packages | License |
| --- | --- |
| `@radix-ui/react-dialog`, `clsx`, `react`, `react-dom`, `tailwind-merge` | MIT |
| `class-variance-authority` | Apache-2.0 |
| [lucide-react](https://github.com/lucide-icons/lucide/blob/0.577.0/LICENSE) | ISC (MIT for portions derived from Feather) |
| [react-remove-scroll-bar 2.3.8](https://github.com/theKashey/react-remove-scroll-bar/blob/8ca9ba5ea52de03308fe8ced94f7b159a44d28ff/LICENSE) | [MIT](https://github.com/Arienax/gxworks-agent/blob/main/packaging/licenses/react-remove-scroll-bar-2.3.8.LICENSE) (build restores the missing license file) |

## Distribution

Releases group notices by package in `THIRD_PARTY_LICENSES/` (Python), `THIRD_PARTY_LICENSES/pypdfium2/` (including PDFium) and `THIRD_PARTY_LICENSES/frontend/` (npm). The index may include build tools and optional packages.

Redistributors must retain required notices and meet applicable LGPL source and relinking requirements regardless of the GXWorks Agent license.

## Interoperability and knowledge sources

GXWorks Agent is independent of Mitsubishi Electric. GX Works, MELSEC and Mitsubishi Electric are trademarks of their respective owners. The project includes blank templates for [interoperability](https://github.com/Arienax/gxworks-agent/blob/main/docs/INTEROPERABILITY.md). Users obtain GX Works2, GX Works3, MX Component and their manuals separately.

The GX Works3 adapter uses the locally registered `GXW3CallLib` TypeLib. [Third-party integration authorization](https://github.com/Arienax/gxworks-agent/blob/main/docs/INTERFACE-PROVENANCE.md#third-party-integration-authorization) remains unconfirmed. [Supported XML operations](https://github.com/Arienax/gxworks-agent/blob/main/docs/NATIVE-CAPABILITIES.md) follow [IEC 61131-10](https://webstore.iec.ch/en/publication/33034) and [PLCopen XML](https://www.plcopen.org/standards/xml-echange/).

`references_only` (default) includes a manual catalog and references. `full_facts` adds project-authored facts and cases. Both exclude vendor manuals and manual-text indexes. References grant no vendor license. See [optional gxw2-skill import notices](https://github.com/Arienax/gxworks-agent/blob/main/resources/manuals/THIRD_PARTY_NOTICES.md).
