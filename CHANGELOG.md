# Release changes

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
