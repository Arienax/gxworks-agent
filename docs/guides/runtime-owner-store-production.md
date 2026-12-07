# Owner-store production routing and release-resource staging

Selecting `GXW2_INSTRUCTION_OWNER_MANIFEST` selects the authenticated owner
store for default production instruction/language retrieval as well as Registry
lookups. Exact targets, aliases and broad searches use the same selected store.
Device, error and general legacy knowledge remain in their existing database.
An explicit caller-supplied connection retains precedence; it is not silently
replaced by the selected owner store.

Broad results from different database domains are merged by domain-local rank,
not by comparing raw BM25 scores with different corpus statistics. Result IDs are
domain-qualified to avoid cross-database chunk-ID collisions. Raw SQL lookup keys
remain available internally so parent/child and source-page retrieval query the
correct original rows. This does not rewrite stored fact identities or primary
keys and does not expand CPU or native engineering support.

## Vector indexes and functional recall

Each database declares its own sibling `vector_artifact`. Runtime checks both
the corpus identity and the current chunk coverage before using that sidecar;
an index built for an older database cannot supply vectors for appended facts.
Owner-store text IDs are preserved throughout vector lookup.

`tools/build_dense_embeddings.py` accepts `--database`, `--output` and
`--manifest` for the selected store. Supply its actual manifest explicitly;
`--basis` can reuse a rebuilt domain sidecar's feature/LSA basis while projecting
the owner documents in bounded batches. Build the domain sidecar first. The
builder updates database vector metadata and its corresponding manifest, and
the package collector includes the declared owner sidecar.

Functional lookup keeps BM25 and LSA active alongside aliases. Resource queries
use the same scoped retriever; typed instruction references fetch related device
families after selection. `knowledge/retrieval_vocabulary.json` supplies case
synonyms and resource concepts, not CPU support or mandatory instruction choices.

## Packaging boundary

`build_release.py` defaults to `--knowledge-profile references_only`. Its inputs
are the public source checkout, the official manual catalog, and the existing
build dependencies. The compiled instruction catalog contains the `base`,
`source`, and `cpu` sections. `search_plc_manual` returns official manual
locations for the host to verify.

For a local research run, configure the external directory and the Owner Store
manifest before starting MCP or Web:

```powershell
$env:GXW2_KNOWLEDGE_MODE = 'full_facts'
$env:GXW2_KNOWLEDGE_RUNTIME_DIR = 'D:\gxworks-knowledge'
$env:GXW2_INSTRUCTION_OWNER_MANIFEST = 'D:\gxworks-knowledge\instruction_definitions.manifest.json'
```

The directory accepts both a `resources/` tree and flat runtime files. Use
`GXW2_KNOWLEDGE_MODE=references_only` to force isolation for an A/B run. The
default `auto` selects `full_facts` when a mount or a valid fact database is
present and `references_only` otherwise.

`build_release.py --knowledge-profile full_facts --resource-root <directory>` stages the resource graph selected by the same
validated collector used by the release specification. A supported manifest and
its sibling database can replace the definition gzip; the normal catalog seed
and the other required mixed-corpus resources remain required. Legacy resource
roots without a manifest retain their existing gzip path. Missing, altered or
inconsistent selected resources fail rather than silently falling back.

Place the manifest and its authenticated sibling database in the selected
resource root, in `resources/instructions/mitsubishi`, or in
`resources/knowledge/runtime`. Runtime environment variables apply to the
running application. The release builder selects private files via `--resource-root`.

The staging entry point refuses a reused nonempty runtime-input staging area.
Tests exercise the actual `build_release.main()` selection/copy path while
stubbing the external freezer/build actions. They do not constitute a completed
PyInstaller release or permission to distribute private source evidence.

## Validation scope

Routing and staging tests cover resource selection and the retriever/application
boundary. Final package checks separately exercise frozen executables from a new
ZIP extraction. Missing optional dependencies are skipped coverage, never passed
validation. Temporary candidates and private audit data remain separate from
deployed runtime resources and public source.

## Store names and compatibility

New builds write `instruction_owners.sqlite`. `--storage-layout current` selects
the current supported compact layout; the explicit layouts are `source-pool`,
`field-pool` and `fact-rows`. The semantic `fact_bundle_version` is independent
of this physical transport and is preserved, including newer semantic compiler
revisions. Format selection does not promote knowledge into call capability.
The mixed instruction/device/error corpus remains
`plc_facts.sqlite`. Existing manifests continue to resolve their declared sibling
filename; existing databases do not need to be renamed or migrated. Runtime
startup checks versions, structure and requested records. Explicit build audits
perform the existing whole-file integrity verification.
