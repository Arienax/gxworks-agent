# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public release restrictions for native adapters and integration source."""
from __future__ import annotations

from pathlib import Path
import re

from .source_policy import CACHE_DIRECTORIES, RETIRED_NATIVE_FILES


DOCUMENTS = {
    'docs/INTEROPERABILITY.md': ('documented SDKs', 'independent codecs', 'access controls',
                                'proprietary code or resources', 'vendor authorization'),
    'docs/INTERFACE-PROVENANCE.md': ('GXW3CallLib', 'vendor_registered_typelib', 'Third-party integration authorization',
                                    'written third-party SDK authorization', 'PLCopen XML', 'Windows UI Automation'),
    'docs/NATIVE-CAPABILITIES.md': ('Capability Registry', 'Unsupported operations', 'CAPABILITY_UNSUPPORTED',
                                    'OfflineProjectProvider', 'OfficialComSdkProvider', 'RegisteredComProvider',
                                    'OfficialImportExportProvider', 'UiAutomationProvider', 'vendor_registered_typelib'),
    'THIRD_PARTY_NOTICES.md': ('MX Component', 'GX Works3', 'IEC 61131-10', 'docs/INTERFACE-PROVENANCE.md'),
    'LICENSE-SCOPE.md': ('GX Works3', 'MX Component', 'PLCopen XML', 'docs/INTEROPERABILITY.md'),
}
RETIRED_EXECUTABLES = ('PlcAi.ActiveDocument.exe', 'PlcAi.WorkspaceSourceSave.exe')
SOURCE_ROOTS = ('native_adapters', 'src', 'simulator_gateway', 'hardware_reader', 'tools')
SOURCE_SUFFIXES = frozenset({
    '.asm', '.bat', '.c', '.cmd', '.cpp', '.cs', '.h', '.js', '.json', '.mjs', '.ps1', '.psm1',
    '.py', '.spec', '.toml', '.ts', '.xml', '.yaml', '.yml',
})
FORBIDDEN_SYMBOLS = re.compile(
    r'\b(?:ReadProcessMemory|WriteProcessMemory|SuspendThread|NtCreateThreadStateChange|'
    r'NtChangeThreadState|AddVectoredExceptionHandler|PrivateAnchorResolver|LiveAnchorResolver|'
    r'PublicRecordTransport|PrivateFunctionBinding|GX_NATIVE_ABI_\w+|ImportAddressSlot|RttiType|'
    r'LegacyNavigatorContract)\b', re.IGNORECASE)
BYTE_PATTERN = re.compile(r'(?<!\w)(?:(?:0x)?[0-9a-f]{2}|\?\?)(?:[ \t,]+(?:(?:0x)?[0-9a-f]{2}|\?\?)){3,}(?!\w)', re.IGNORECASE)
INTEGER_SLOT = re.compile(r'\.Method\s*<[^>\n]+>\s*\(\s*(?:[0-9]|\+\s*[0-9])')
LEGACY_OBSERVATION_OFFSETS = re.compile(
    r'\b0x(?:73e5|4810|39f30|829a2|82a34|6c0e|6c82|8e48)\b|'
    r'\b(?:compiler_member_offset|manager_records_offset|verified-local-anchors)\b|'
    r"""['"](?:[a-z_]+_)?rva['"]\s*(?:==|:)\s*(?:0x[0-9a-f]+|\d+)""",
    re.IGNORECASE)
BRIDGE = 'native_adapters/gxworks3combridge.cs'
OBSERVATIONS = 'src/gxworks2/workspace_observations.py'
RELEASE_SPEC = 'packaging/pyinstaller/release.spec'


def _source_paths(root: Path):
    for folder in SOURCE_ROOTS:
        for path in (root / folder).rglob('*'):
            relative = path.relative_to(root)
            if (path.suffix.casefold() in SOURCE_SUFFIXES and path.is_file()
                    and not any(part.casefold() in CACHE_DIRECTORIES for part in relative.parts)):
                yield path, relative.as_posix()


def check_native_compliance(root: Path, names, *, require_documents=True) -> list[str]:
    indexed = {name.replace('\\', '/').casefold(): name for name in names}
    retired = set(RETIRED_NATIVE_FILES) & indexed.keys()
    # Enumerate names case-insensitively even on a case-sensitive checkout.
    for folder in ('native_adapters', 'tools'):
        directory = root / folder
        if directory.is_dir():
            on_disk = {path.relative_to(root).as_posix().casefold() for path in directory.iterdir()}
            retired.update(on_disk & RETIRED_NATIVE_FILES)

    problems = [f'{indexed.get(name, name)}: retired native file present' for name in sorted(retired)]
    spec = root / RELEASE_SPEC
    if spec.is_file():
        packaging = spec.read_text(encoding='utf-8').casefold()
        problems.extend(f'{RELEASE_SPEC}: packages retired executable {name}'
                        for name in RETIRED_EXECUTABLES if name.casefold() in packaging)

    for path, name in sorted(_source_paths(root)):
        try:
            source = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            problems.append(f'{name}: native boundary source could not be read')
            continue
        for match in FORBIDDEN_SYMBOLS.finditer(source):
            problems.append(f'{name}: forbidden native symbol {match.group()}')
        if any('??' in match.group() for match in BYTE_PATTERN.finditer(source)):
            problems.append(f'{name}: wildcard machine-code signature')
        if name.casefold() == BRIDGE and INTEGER_SLOT.search(source):
            problems.append(f'{name}: hard-coded COM vtable slot')
        if name.casefold() == OBSERVATIONS and LEGACY_OBSERVATION_OFFSETS.search(source):
            problems.append(f'{name}: hard-coded internal RVA or retired offset')

    if require_documents:
        for name, markers in DOCUMENTS.items():
            try:
                document = (root / name).read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                problems.append(f'{name}: required compliance document unavailable')
                continue
            for marker in markers:
                if marker not in document:
                    problems.append(f'{name}: missing disclosure {marker}')
    return problems
