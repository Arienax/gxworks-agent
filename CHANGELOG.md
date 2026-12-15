# Release changes

## 0.6.1

[Changes since `v0.6.0`](https://github.com/Arienax/gxworks-agent/compare/v0.6.0...v0.6.1)

### Structured Text and project generation

- **GX Works2** can import complete ST projects through ASC, including user-defined types, functions, function blocks and the entry program. Generation checks the scan execution setting and records compilation, saving and cold reopening separately. The reader handles additional ST endings. ([#63](https://github.com/Arienax/gxworks-agent/pull/63))
- **GX Works3** adds `get_gx3_st_context` and aligns declaration handling across preflight and project creation. Active ST editing, FBD/LD authoring and declaration import use runtime capability checks in place of a fixed software version list. CPU, editor ownership and readback checks remain in place. ([#63](https://github.com/Arienax/gxworks-agent/pull/63))
- **Process examples** guide the use of structure arrays, reusable function blocks and independent instances. Generation can combine two relevant examples and explain how to share declarations and order updates within a scan. ([#63](https://github.com/Arienax/gxworks-agent/pull/63))

### Diagnostics and native verification

- GX Works2 handles line comments during ASC preparation and flags bit-string arithmetic and incompatible assignments. GX Works3 keeps local label names and their references in sync. Both paths reduce redundant writes when the order of reads and writes is clear and report source adjustments in `source_corrections`. ([#64](https://github.com/Arienax/gxworks-agent/pull/64))
- `native_summary` separates errors, compile warnings and program check warnings. Missing check counts leave the warning total unknown. Static multiple-write findings appear separately in `bit_write_review`. ([#64](https://github.com/Arienax/gxworks-agent/pull/64))
- In a six-project comparison covering L02 in GX Works2 and FX5U and R04CPU in GX Works3, successful native compilation and cold reopening rose from 2/6 to 6/6. Five projects had no native warnings. One L02 project retained two C9300 warnings. Process logic was checked by offline replay. ([#64](https://github.com/Arienax/gxworks-agent/pull/64))

## 0.6.0

[Changes since `v0.5.2`](https://github.com/Arienax/gxworks-agent/compare/v0.5.2...v0.6.0)

### Ladder, FBD and active editors

- **GX Works2 Ladder function blocks** now report network coverage separately from instance bindings. Offline creation supports multiple instances with BOOL wiring in labeled simple projects. Structured projects can register ST and empty FBD function blocks. Updating the existing call tree fixes cases where a successful rebuild still left an FB marked as uncompiled and blocked monitoring. A two-instance FX3U project compiled and reopened in GX Works2 `1.635.0.1`, and Simulator2 passed 20 checks plus five after reopening. ([#61](https://github.com/Arienax/gxworks-agent/pull/61))
- **GX Works3 free-canvas FBD/LD** now supports offline inspection, creation and incremental edits. `author_gx3_fbd` lays out networks, checks pin types and connections, reuses custom ST function blocks and preserves untouched worksheet XML. It publishes after native compilation and an independent cold reopen. Scalar labels can be appended offline to existing registered groups. ([#48](https://github.com/Arienax/gxworks-agent/pull/48), [#49](https://github.com/Arienax/gxworks-agent/pull/49))
- On GX Works3 `1.128.0.1` and `1.130.0.1`, FBD authoring offers 45 standard-library block names each for FX5U and R04CPU, and six each for FX5UJ and R04ENCPU. On `1.130.0.1`, eight new projects covering 278 block uses compiled and reopened successfully in independent processes. On `1.128.0.1`, all 54 steps in eight Simulator3 scenarios matched expectations. ([#49](https://github.com/Arienax/gxworks-agent/pull/49), [#52](https://github.com/Arienax/gxworks-agent/pull/52))
- **GX Works2 structured Ladder and FBD** gain native left rails, left-to-right routing and incremental edits that preserve existing geometry. Block selection uses the target CPU and project interfaces. Lint flags wiring and layout errors, and FB reuse checks trace each output through the required instances, contacts and timers in scan order. ([#47](https://github.com/Arienax/gxworks-agent/pull/47), [#49](https://github.com/Arienax/gxworks-agent/pull/49))
- **Local MCP** can edit ST selections in either IDE and individual instructions or whole blocks in the GX Works2 simple Ladder editor. It reads changes back and leaves them open for the operator to save. GX Works2 recognizes English, Simplified Chinese and Japanese editor layouts. ([#47](https://github.com/Arienax/gxworks-agent/pull/47))

### Offline communication and Simple Motion

- **Cam sampling** adds `sampling.objective="min_velocity_jump"` to minimize the largest adjacent speed change across the full cycle, including the wraparound, within the point budget. Ties favor fewer points. The default `min_points` objective and existing motion constraints remain in effect. ([#59](https://github.com/Arienax/gxworks-agent/pull/59))
- **Communication audits** detect IP conflicts across saved `.gxw` and `.gx3` projects, duplicate CC-Link station numbers, overlapping refresh ranges and writes to receive areas. Save IPv4 changes in FX5U or R04CPU project copies. On Q03UDV, an existing MC TCP slot allows IPv4 and port changes. R08CPU supports read-only IPv4 audits. ([#50](https://github.com/Arienax/gxworks-agent/pull/50), [#51](https://github.com/Arienax/gxworks-agent/pull/51))
- **Electronic cam tools** diagnose and adjust coordinate tables in type 101 CSVs, QD77MS2/4/16 `.pcw` files and RD77GF4 modules in `.gx3` files. Choose an exact point count or use constrained sampling to minimize it on a selected grid while preserving anchors, synchronization windows and motion limits. ([#50](https://github.com/Arienax/gxworks-agent/pull/50), [#51](https://github.com/Arienax/gxworks-agent/pull/51), [#53](https://github.com/Arienax/gxworks-agent/pull/53), [#55](https://github.com/Arienax/gxworks-agent/pull/55))
- Create or append multiple cams from initialized **Simple Motion** templates. Preview and save changes to axis parameters, drive assignments, mark detection, positioning, multi-axis interpolation, block starts and synchronous control in a new project copy. Automated tests cover all four module models. Native checks covered QD77MS2 and RD77GF4 project files. ([#55](https://github.com/Arienax/gxworks-agent/pull/55))

### Agent workflows and project review

- **Recover interrupted requests** with a stable `request_key`. After reconnecting, use `get_operation_status` for GX Works2 or `get_gx3_compile_status` for GX Works3 to retrieve the original result without repeating a write. `engineering_delivery` reports saving, compilation, cold reopen and behavior separately. Simulator2 results follow the saved GX Works2 version, and Simulator3 scenarios can be rerun after a GX Works3 edit. ([#57](https://github.com/Arienax/gxworks-agent/pull/57))
- **Review projects in Git** with `export_project_review`, which exports and compares text representations of saved GXW and GX3 files. The Web workbench downloads a review ZIP for a selected GX Works2 version without activating it. ST analysis traces reads and writes to declarations and reports how edits affect references, including GX Works3 Inline ST. ([#57](https://github.com/Arienax/gxworks-agent/pull/57))
- **Web and DSH** load tools and manual pages on demand, reuse prior results and accept targeted corrections to rejected Ladder candidates. Improved checks cover self-hold circuits, double-word operands, module addresses and shift counts. In one comparison across three Q03UDV and FX3U generation tasks, model tool calls fell from 36 to 9 and total token use fell by 73.7%. ([#54](https://github.com/Arienax/gxworks-agent/pull/54))

### MCP and native compatibility

- Optional `--tool-mode compact` exposes three tools for discovery, reading and actions, with Chinese, English and Japanese search. Direct tool names remain the default. New benchmarks measure tool discovery costs and compare DSH and Python generation workflows. ([#55](https://github.com/Arienax/gxworks-agent/pull/55), [#57](https://github.com/Arienax/gxworks-agent/pull/57))
- **Local MCP hot reload** keeps the stdio connection, selected project and pinned version across edits. When running from source with `--local --dev`, the server waits for active calls and sampling to finish before switching workers. If the new tools fail to load, the previous worker continues serving requests. ([#58](https://github.com/Arienax/gxworks-agent/pull/58))
- GX Works2 source validation now recognizes Ladder contacts such as `AND` in CSVs and accepts stored string literals in `$MOV` and `$MOVP`. The updated Q03UDV template opens without the operation-history prompt. ([#49](https://github.com/Arienax/gxworks-agent/pull/49))
- GX Works3 writes basic 16-bit and 32-bit integer comparisons offline. Extended Ladder and declaration imports can run on additional versions with native compilation and cold-reopen checks. Simulator3 runs independently of optional POU download-file checks, which now distinguish definition-only FBs from instantiated FBs. ([#52](https://github.com/Arienax/gxworks-agent/pull/52))
- Native environment reports distinguish the registered GX Works3 COM type library from the documented MX Component SDK. Release packages include the updated interoperability documentation. GX Works2 MCP guidance and tests now distinguish offline delivery from visible desktop compilation and reflect the retirement of headless COM in 0.5.2. ([#46](https://github.com/Arienax/gxworks-agent/pull/46), [#56](https://github.com/Arienax/gxworks-agent/pull/56))

## 0.5.2

- GX Works2 added warm compilation batches and read-only UI diagnostics, and retired the process-memory and headless internal COM adapters. GX Works3 now binds GXW3Call through the registered type library. The release also added interoperability documentation and automated compliance checks. ([#45](https://github.com/Arienax/gxworks-agent/pull/45))

## 0.5.1

- GX Works3 ladder calls now drive EN with SM400 when an EN/ENO-enabled FB is called without conditions. ST and Inline ST callers can enable these FBs with `EN := TRUE`.
- GX Works3 ladder preflight emits REAL literals such as `E60` from JSON integers in REAL source operands and identifies incorrect literal forms before native import.
- GX Works3 declaration validation reports names that collide with Mitsubishi instructions or reserved words and suggests a type-prefixed name before native compilation.
- Native ladder readback recognizes equivalent device addresses and literal spellings. Import and readback failures include bounded instruction context, and custom POU binding errors identify the affected pins.
- Existing LD Programs support independent local VAR declaration edits while preserving their ladder body. Simulator3 scenarios default to 180 seconds and accept 15–300 seconds.

## 0.5.0 — 2026-12-07

Changes since `v0.4.4-20261129` through runtime source `2fdf92b`.

- GX Works3 adds 11 dedicated MCP tools, bringing the local MCP catalog to 68. Author and compile projects for 21 programmable non-safety CPU targets (4 iQ-F and 17 iQ-R). Ladder uses offline synthesis for basic rungs and native PLCopen XML `bodyMLD` for extended instructions, including floating-point and string comparisons, interrupt pointers, per-branch conditions, Inline ST, and calls to custom FBs and functions. Edit ST, structures, labels, and ST POUs, and retain both LD row statements and device comments. Six industrial-control lint rules cover asymmetric interlocks, start-only mode interlocks, unguarded resets, same-scan state cascades, word-pair overlap, and unused I/O.
- All 21 targets support read-only power-on sampling and isolated multi-step stimuli in local Simulator3. Scenario receipts report X-input stimulus and Y-output observation coverage. Before any write, the worker checks that it owns the session, that GX Works3 reports simulation active, and that the communication endpoint confirms an online simulator with the expected CPU.
- The bundled catalog has metadata for 89 Mitsubishi official manuals with direct PDF links on `dl.mitsubishielectric.com`. `search_plc_manual` ranks catalog metadata with BM25, Chinese and English terms, and cross-generation bridges. The distribution excludes vendor PDFs and offline full-text indexes. `read_official_manual_pages` uses bundled `pypdfium2` to cache official PDFs locally on demand and extract text or render PNGs for selected pages.
- GX Works2 adds three-layer local ABI adaptation across workspace COM contracts, compiler and diagnostic interfaces, and live editor bindings. The Web workbench unifies GXW import, mixed-language POU switching, and cross-language diffs.
- `dsh-gxworks@0.5.0` is a single self-contained npm package of about 43 MB. First extraction automatically attempts to remove older local runtime directories. In-use directories can remain.
- Headless GX3 synthesis does not cover SFC or general FBD graphs. CPU and module parameter access is read-only. The eight safety CPUs require the GX Works3 GUI beyond protected blank project creation. The three remote heads are parameter-only. Native compilation and Simulator3 results verify software behavior within their reported scope. Physical I/O, hardware timing, and pulse waveforms require separate validation.

## 0.4.2 — 2026-11-17

- Preserve programming facts while suppressing source-review and unverified annotations in model context and tool results.
- Keep CPU-version checks opt-in, retain member-specific instruction constraints, and preserve selected implementation contracts.
- Correct timer delivery and saved-version progression across generation sessions.

- **License**: Switched project-owned source code from Apache-2.0 to **GNU AGPL-3.0** (`LICENSE`, `LICENSE-SCOPE.md`, `NOTICE`) for new releases while keeping third-party MIT components under their original licenses.
- **Web & Runtime**: Integrated **DeepSeek Harness (`dsh-runtime`)** for Web Ladder Design/Direct/revision sessions (`scripts/stage_dsh_runtime.py`), and added multi-workspace switching in the Web workbench.
- **RAG & Core**: Introduced `owner-field-row-v3` fact-graph pooling (`fact_field_codec`, `OwnerDefinitionStore`), SHA-256 text pooling with BM25 conservation (`exact_search_storage`), domain-local RRF retrieval, and index-modified `W`/`R` operand and `B` coil support (#22).

## 0.4.0 — 2026-11-04

- Ladder, ST, FBD and SFC candidates prefer GXW delivery. Saving automatically
  compiles, saves and cold-reopens through an available GX Works2 installation;
  failed compilation retains a diagnostic GXW without activating the version.
- Workspace protocol v4 creates projects through background native components.
  The GX Works2 1.635.0.1 acceptance covers 57 programmable CPU menu identities
  and 226 supported default language combinations; this is software engineering
  validation, not physical PLC verification.
- Existing projects support source-bound offline edits, including complex Q
  instruction formats, declarations, comments and SFC internal source objects.
- ST source candidates bind their own declarations before static checks. When
  GXW cannot be produced, delivery includes UTF-8 code TXT and a GX Works2 global
  label CSV; properties not representable in CSV receive explicit diagnostics.
- Preserve generation summaries and static diagnostics across delivery, retain
  scoped edit requests and the selected version's language, and synchronize Web,
  MCP and skill contracts.
- Discover GX Works2 across explicit configuration, running instances, registry
  installations and local fixed drives. Simulator observations expose typed
  signals, tolerances and sampling summaries through shared tool schemas.
- Existing operand and purpose knowledge is presented as usable manual content
  with its recorded scope. This release does not install the separate full-corpus
  RAG upgrade.
- Scoped checks and package checks are reported separately. Remaining historical
  fact-corpus, hardware-profile and native-sample regression failures are not
  reported as passing; no full repository regression was run for this release.

- A root `NOTICE` records the original project, author and repository. READMEs
  show the author at the top, first-party source files carry a short copyright
  header, and the Web workbench adds an About view with the same attribution.
  Release packages stage `NOTICE` and the package audit requires it.

## 0.3.3 — 2026-10-21

- Existing GX Works2 projects can be read and written offline: inspect an
  uploaded GXW or a local path, list its sources, then joint-edit Ladder, ST,
  FBD and SFC changes against an explicit `version_id` before native import.
- MCP exposes `inspect_gxw_project`, `read_gxw_source` and `edit_gxw_project`;
  the Web workbench adds the GXW import flow and source-bound editing views.
- ST source parsing reuses the shared tree-sitter frontend with the shared
  constraint rules and bounded execution; uncovered constructs stay explicit.
- The shared fact-rule chain, native ST plans and thread-safe session storage
  are integrated. The native UI process lease and workspace validation
  buffers are bounded, and interrupted actions stay pending for review.
- Engineering contracts and native evidence are typed; workbench services are
  split and native diagnostics indexed.
- The Japanese text table loads on demand, reducing the initial Web bundle.
- Updated English, Simplified Chinese and Japanese usage documentation.

## 0.3.2 — 2026-10-19

- Direct generation returns a program with implementation notes and optional
  adjustments. Notes do not block candidate review, opening or export.
- Input-level facts retain their device addresses across equivalent wording
  and explicit revisions. Historical clarification answers continue directly
  into generation with their original project context.
- Existing compact program responses remain compatible, including providers
  that omit the two explanation arrays.
- Updated English, Simplified Chinese and Japanese usage documentation.

## 0.3.1 — 2026-10-19

- Standalone MCP packaging follows runtime imports and excludes the Web server,
  model SDK, offline PDF ingestion and demo animations. Engineering templates,
  reviewed retrieval resources and the simulator viewer remain included.
- Full replaces the Web-only package and includes Web and MCP executables with
  shared resources. Its MCP supports independent and Web service modes.
- Release builds verify both staged directories and extracted final ZIPs.

## 0.3.0 — 2026-10-19

- Persistent native engineering sessions can continue across MCP calls, with
  explicit source revisions, pending-operation receipts and stage saves.
- Active FBD editing binds nodes and terminals to the current native document.
  ST Program/FB editing, task registration, allocation settings and current
  compiled addresses share the same engineering context.
- Native engineering retains the selected CPU, interface language and project
  encoding through editing, compilation and saving.
- Simulator results include a shared timeline viewer in both standalone MCP
  and Web packages. Missing observations and program correspondence remain
  explicit.
- Updated standalone Windows MCP/Web packages include engineering templates,
  reviewed runtime facts and the active-document helper.

Native engineering requires GX Works2 1.635.0.1.

## 0.2.1 — 2026-10-16

Project-authored Core, Web, MCP and native-adapter source is published in the
repository under Apache-2.0. Releases provide independent, ready-to-run MCP and
Web executable ZIPs, with GXW engineering templates, the reviewed runtime fact
corpus and original examples. This includes 57 CPU-specific blank FBD projects.
Previously distributed copies retain their original license.

Recent application changes in this source snapshot include:

- More focused RAG selection and context cleaning; the prompt no longer carries
  redundant copies of structured facts and matching manual text.
- Direct generation now collects related clarification answers in separate
  fields and uses a stricter Ladder response schema and local format handling.
- Ladder export limits oversized parallel branch groups during merge.
- Expanded native FBD/SFC project editing, project inspection and read-only
  simulator views, within the CPU and source-project capabilities implemented
  by the code.
- Updated Web views and the shared MCP/Web service contracts for those flows.
