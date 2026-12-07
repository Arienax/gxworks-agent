# Interoperability policy

The public repository supports project-authored offline codecs, documented vendor SDKs, documented exchange formats and standard Windows control automation. Declared COM contracts from an installed TypeLib require source and authorization disclosures. See [interface provenance](INTERFACE-PROVENANCE.md).

## Prohibited techniques

- Machine-code signature scanning, resolution of unpublished implementation addresses and hard-coded internal RVAs.
- Reading or writing another process’s memory, suspending its threads and using VEH to dump exception context or process memory.
- Inspecting PE IAT entries, RTTI, relocations or private executable sections to reproduce internal behavior. PE compatibility checks are limited to the architecture header fields and standard Windows metadata APIs.
- Bypassing these limits through encrypted offsets, private environment configuration, bundled proprietary helpers or remote execution.
- Misstating interface provenance or claiming vendor authorization based on installation, registration or signature evidence.

## Review checklist

- Identify the operation, Provider, source of its contract, target versions and local prerequisites.
- Record applicable terms or written authorization for the proposed use and distribution. Have legal review check the EULA for automation and third-party integration.
- Confirm packaging uses project-owned helpers and permitted dependencies. Exclude vendor binaries, manuals, debugging captures and private research material.
- Verify explicit failure behavior for missing software and incompatible contracts. Provide a supported alternative where available.
- Test the supported scope and inputs that could otherwise invoke a retired interface. Run the public boundary checks and update the provenance and capability pages.

The native compliance test enforces public source restrictions in CI. Legal review remains necessary where an integration depends on vendor terms. See [native capabilities](NATIVE-CAPABILITIES.md) and [license scope](LICENSE-SCOPE.md).
