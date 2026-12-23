# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Observed version-3 DebugInformation2 sections, retaining unknown bytes.

Field order follows DZDataABS_DataManager's LocalLoadOffsetTable and
LocalLoadPOUElementLocationInfo. Offset table rows are sentinel-terminated;
the stored allocation size is not a safe framing count. No source freshness
or source-language coordinate meaning is inferred from these stored records.
The optional five-map view follows LocalLoadSearchMaps/LocalSaveSearchMaps;
the base view continues to preserve their entire tail without interpreting it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import struct

from .models import GXWFormatError


@dataclass(frozen=True)
class CompilerDebugOffsets:
    offset: int
    kind_code: int
    declared_size: int
    rows: tuple[tuple[int, ...], ...]
    sentinel: tuple[int, ...]
    raw: bytes


@dataclass(frozen=True)
class CompilerDebugElement:
    offset: int
    resource_bytes: bytes
    fields: tuple[int, ...]
    names: tuple[bytes, ...]
    kind_code: int
    extra_name: bytes
    offset_table_index: int
    raw: bytes

    @property
    def linked_step_start(self) -> int:
        return self.fields[2]

    @property
    def linked_step_end(self) -> int:
        # Stored endpoint, not a universal half-open/inclusive source span.
        # Two observed editor snapshots extend to the following FEND position.
        return self.fields[3]


@dataclass(frozen=True)
class CompilerDebug:
    raw: bytes
    offset_tables: tuple[CompilerDebugOffsets, ...]
    elements: tuple[CompilerDebugElement, ...]
    element_count_offset: int
    tail_offset: int

    @property
    def opaque_tail(self) -> bytes:
        return self.raw[self.tail_offset:]

    def reconstruct(self) -> bytes:
        return (self.raw[:8] + b"".join(t.raw for t in self.offset_tables)
                + self.raw[self.element_count_offset:self.element_count_offset + 4]
                + b"".join(e.raw for e in self.elements) + self.opaque_tail)


@dataclass(frozen=True)
class CompilerDebugSearchEntry:
    offset: int
    key_bytes: bytes
    groups: tuple[tuple[int, ...], ...]
    fields: tuple[int, ...]
    resource_bytes: bytes | None
    raw: bytes = field(repr=False)


@dataclass(frozen=True)
class CompilerDebugSearchMap:
    offset: int
    index: int
    entries: tuple[CompilerDebugSearchEntry, ...]
    raw: bytes = field(repr=False)


@dataclass(frozen=True)
class CompilerDebugSearchMaps:
    debug: CompilerDebug = field(repr=False)
    maps: tuple[CompilerDebugSearchMap, ...]
    tail_offset: int

    @property
    def opaque_tail(self) -> bytes:
        return self.debug.raw[self.tail_offset:]

    def reconstruct(self) -> bytes:
        return (self.debug.raw[:self.debug.tail_offset] + b''.join(table.raw for table in self.maps)
                + self.opaque_tail)


def parse_compiler_debug_search_maps(debug: CompilerDebug) -> CompilerDebugSearchMaps:
    """Frame the five version-3 lookup maps; keep group order and unknown bytes.

    DataManager1.635 LocalLoadSearchMaps/LocalSaveSearchMaps serialize CMap
    keys, ordered groups of element indices and map-specific trailing fields.
    Keys stay encoded bytes; no source freshness or location ownership is
    inferred here. Duplicate keys are refused because native loading replaces
    a prior association, so their row order is not equivalent.
    """
    reader, maps = _Reader(debug.raw), []
    reader.cursor = debug.tail_offset
    for index in range(5):
        start = reader.cursor
        entries, keys = [], set()
        for _ in range(reader.count(9)):
            entry_start = reader.cursor
            key = reader.name()
            if key in keys:
                raise GXWFormatError('duplicate compiler debug search-map key')
            keys.add(key)
            groups = []
            for _ in range(reader.count(4)):
                values = reader.integers(reader.count(4))
                if any(not 0 <= value < len(debug.elements) for value in values):
                    raise GXWFormatError('compiler debug search map references missing element')
                groups.append(values)
            fields = reader.integers(5 if index == 1 else 2 if index == 2 else 0)
            resource = reader.name() if index == 2 else None
            entries.append(CompilerDebugSearchEntry(entry_start, key, tuple(groups), fields, resource,
                                                   debug.raw[entry_start:reader.cursor]))
        maps.append(CompilerDebugSearchMap(start, index, tuple(entries), debug.raw[start:reader.cursor]))
    return CompilerDebugSearchMaps(debug, tuple(maps), reader.cursor)


def compiler_debug_search_map_permutation(before: bytes, after: bytes) -> bool:
    """Allow only top-level CMap association order to differ.

    Offset tables, elements, all group/list ordering, extra fields and unknown
    suffix bytes remain exact. Parsing failure retains the original byte guard;
    this is not a waiver for changes to a vendor cache as a whole.
    """
    try:
        old = parse_compiler_debug_search_maps(parse_compiler_debug(before))
        new = parse_compiler_debug_search_maps(parse_compiler_debug(after))
    except GXWFormatError:
        return False
    return (old.debug.raw[:old.debug.tail_offset] == new.debug.raw[:new.debug.tail_offset]
            and old.opaque_tail == new.opaque_tail
            and tuple(tuple(sorted(entry.raw for entry in table.entries)) for table in old.maps)
            == tuple(tuple(sorted(entry.raw for entry in table.entries)) for table in new.maps))


@dataclass(frozen=True)
class CompilerSTSourcePoint:
    """Stored ST coordinates with their complete expansion identity.

    Native DBG_INFO reads, prefix GetStepSize and a saved two-instance project
    independently agree on these start coordinates. The stored endpoint may
    reach the following instruction or another expansion; it does not define
    statement ownership, a half-open range, source freshness or compilability.
    """

    element: CompilerDebugElement
    table: CompilerDebugOffsets
    row_index: int
    row: tuple[int, ...]

    @property
    def source_line(self) -> int:
        """Zero-based physical line; multiline statement extent is unknown."""
        return self.element.fields[0] + self.row[0]

    @property
    def compiled_step_start(self) -> int:
        return self.element.linked_step_start + self.row[1]

    @property
    def compiled_step_end(self) -> int:
        return self.element.linked_step_start + self.row[2]

    @property
    def definition_name_bytes(self) -> bytes:
        return self.element.names[2]

    @property
    def context_names(self) -> tuple[bytes, ...]:
        # Keep library, root, definition, parent and instance fields separate.
        # A type name alone cannot distinguish two instances of the same FB.
        return self.element.names


def compiler_st_source_points(debug: CompilerDebug) -> tuple[CompilerSTSourcePoint, ...]:
    """Project the observed ST row form without merging overlapping contexts.

    Other languages remain available in the raw debug object. Unsupported ST
    rows refuse this projection while that object's reconstruction stays exact.
    No source-text bounds or generated-code bounds are inferred here.
    """
    points = []
    for element in debug.elements:
        if element.kind_code != 193:
            continue
        table = debug.offset_tables[element.offset_table_index]
        if table.kind_code != 193:
            raise GXWFormatError("compiler ST element/table language differs")
        for index, row in enumerate(table.rows):
            if (row[0] < 0 or row[1] < 0 or row[2] < row[1]
                    or row[3] != -1 or row[4] & 7 != 7):
                raise GXWFormatError("unsupported compiler ST source-point row")
            points.append(CompilerSTSourcePoint(element, table, index, row))
    return tuple(points)


class _Reader:
    def __init__(self, raw: bytes):
        self.raw = raw
        self.cursor = 0

    def integers(self, count=1) -> tuple[int, ...]:
        end = self.cursor + 4 * count
        if end > len(self.raw):
            raise GXWFormatError("truncated compiler debug fields")
        result = struct.unpack_from("<" + "i" * count, self.raw, self.cursor)
        self.cursor = end
        return result

    def integer(self) -> int:
        return self.integers()[0]

    def count(self, minimum: int) -> int:
        value = self.integer()
        if value < 0 or value > (len(self.raw) - self.cursor) // minimum:
            raise GXWFormatError("compiler debug count exceeds input")
        return value

    def name(self) -> bytes:
        size = self.integer()
        end = self.cursor + size
        if size < 1 or end > len(self.raw):
            raise GXWFormatError("compiler debug name exceeds input")
        value = self.raw[self.cursor:end]
        self.cursor = end
        if value[-1] != 0 or b"\0" in value[:-1]:
            raise GXWFormatError("unsupported compiler debug name framing")
        return value[:-1]


def parse_compiler_debug(raw: bytes) -> CompilerDebug:
    raw = bytes(raw)
    reader, offsets, elements = _Reader(raw), [], []
    if reader.integer() != 3:
        raise GXWFormatError("unsupported compiler debug version")
    for _ in range(reader.count(32)):
        start = reader.cursor
        kind, declared_size = reader.integers(2)
        rows = []
        while True:
            row = reader.integers(6)
            if row[0] == -1:
                break
            rows.append(row)
        offsets.append(CompilerDebugOffsets(start, kind, declared_size, tuple(rows), row, raw[start:reader.cursor]))
    element_count_offset = reader.cursor
    for _ in range(reader.count(67)):
        start = reader.cursor
        resource = reader.name()
        fields = reader.integers(6)
        names = tuple(reader.name() for _ in range(5))
        kind, extra, index = reader.integer(), reader.name(), reader.integer()
        if not 0 <= index < len(offsets):
            raise GXWFormatError("compiler debug references missing offset table")
        elements.append(CompilerDebugElement(start, resource, fields, names, kind, extra, index, raw[start:reader.cursor]))
    return CompilerDebug(raw, tuple(offsets), tuple(elements), element_count_offset, reader.cursor)
