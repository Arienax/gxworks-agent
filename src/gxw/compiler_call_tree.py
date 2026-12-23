# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Lossless framing of the stored GX Works2 CallTree.dat maps.

DZDataABS_DataManager 1.635 Save/Load write three maps. A node contains
two integers, four CArchive strings and a list of serialized selectors.
These are cached references, not a claim about linked or executable code.
"""
from __future__ import annotations

from dataclasses import dataclass
import struct

from .models import GXWFormatError


@dataclass(frozen=True)
class CallTreeString:
    offset: int
    raw: bytes
    value_bytes: bytes
    character_width: int

    def text(self, encoding: str = "cp936") -> str:
        return self.value_bytes.decode("utf-16le" if self.character_width == 2 else encoding)

    @property
    def ascii_key(self) -> str | None:
        try:
            value = self.text("ascii")
        except UnicodeError:
            return None
        # Native keys use _mbsupr (with an alternate GB18030 path). Restrict
        # portable normalization to ASCII instead of guessing locale rules.
        return value.upper() if value.isascii() and "\0" not in value else None


@dataclass(frozen=True)
class CallTreeNode:
    offset: int
    raw: bytes
    flags: int
    kind_code: int
    names: tuple[CallTreeString, ...]
    references: tuple[CallTreeString, ...]

    @property
    def ascii_key(self) -> str | None:
        # Native selector formatter 0x30668/0x53B63 uses kind and the first
        # THREE names. The fourth stored string stays independent/raw.
        names = [name.ascii_key for name in self.names[:3]]
        if any(name is None for name in names):
            return None
        kind = self.kind_code if self.kind_code < 0x80000000 else self.kind_code - 0x100000000
        return f"{kind}, {names[0]}, {names[1]}, {names[2]}"


@dataclass(frozen=True)
class CallTreeReference:
    map_index: int
    node_offset: int
    reference_offset: int
    source_key: str | None
    target_key: str | None


@dataclass(frozen=True)
class CompilerCallTree:
    raw: bytes
    maps: tuple[tuple[CallTreeNode, ...], ...]
    resource_offset: int
    resource_tree: bytes | None
    opaque_tail: bytes

    def reconstruct(self) -> bytes:
        return self.raw

    def references(self, map_index: int) -> tuple[CallTreeReference, ...]:
        """Orient reference-map and used-by-map edges in the same direction.

        LocalGetCallTreeData selects map 1 for kind >= 21; LocalGetUsedByData
        selects map 2 for these POUs/instances. It uses map 0 for pool nodes.
        The two indexes can disagree; this method never merges or repairs them.
        """
        if map_index not in (0, 1, 2):
            raise GXWFormatError("compiler call-tree map index must be 0, 1 or 2")
        result = []
        for node in self.maps[map_index]:
            for ref in node.references:
                source, target = node.ascii_key, ref.ascii_key
                if map_index == 2:
                    source, target = target, source
                result.append(CallTreeReference(map_index, node.offset, ref.offset, source, target))
        return tuple(result)


class _Reader:
    def __init__(self, raw):
        self.raw, self.offset = raw, 0

    def take(self, length):
        if length < 0 or length > len(self.raw) - self.offset:
            raise GXWFormatError("truncated compiler call tree")
        value = self.raw[self.offset:self.offset + length]
        self.offset += length
        return value

    def integer(self, width=4):
        return int.from_bytes(self.take(width), "little")

    def string(self):
        # MFC71 ordinal 1159 (AfxReadStringLength), as used by native Load.
        # Keep the entire prefix, including non-minimal width choices.
        start, width = self.offset, 1
        count = self.integer(1)
        if count == 255:
            count = self.integer(2)
            if count == 65534:
                width = 2
                count = self.integer(1)
                if count == 255:
                    count = self.integer(2)
            if count == 65535:
                count = self.integer()
                if count == 0xFFFFFFFF:
                    count = self.integer(8)
                    if count > 0x7FFFFFFF:
                        raise GXWFormatError("compiler call-tree string length exceeds native limit")
        value = self.take(count * width)
        return CallTreeString(start, self.raw[start:self.offset], value, width)


def parse_compiler_call_tree(raw: bytes) -> CompilerCallTree:
    raw = bytes(raw)
    reader, maps = _Reader(raw), []
    for _ in range(3):
        count = reader.integer()
        # Every node needs two u32, four empty strings and a u32 count.
        if count > (len(raw) - reader.offset) // 16:
            raise GXWFormatError("compiler call-tree node count exceeds input")
        nodes = []
        for _ in range(count):
            start = reader.offset
            flags, kind = reader.integer(), reader.integer()
            names = tuple(reader.string() for _ in range(4))
            ref_count = reader.integer()
            if ref_count > len(raw) - reader.offset:
                raise GXWFormatError("compiler call-tree reference count exceeds input")
            refs = tuple(reader.string() for _ in range(ref_count))
            nodes.append(CallTreeNode(start, raw[start:reader.offset], flags, kind, names, refs))
        maps.append(tuple(nodes))
    offset, resource = reader.offset, None
    # Native Save appends ResourceCallTree.dat only when that file opens.
    # Native projects with exactly the three maps are retained as such.
    if reader.offset < len(raw):
        resource = reader.take(reader.integer())
    return CompilerCallTree(raw, tuple(maps), offset, resource, raw[reader.offset:])


def register_call_tree_fb(raw, *, encoding, name, caller=None, instances=(), pins=()):
    """Extend the POU pool and both reference maps for a new project FB.

    Rebuild All consumes this index even when MAIN already contains executable
    transfers. Leave the resource section to GX Works2, including allocation
    and instance paths. Never clear a source's pending status here.
    """
    tree = parse_compiler_call_tree(raw)

    def string(text):
        data = text.encode(encoding)
        if len(data) >= 0xfffe:
            raise GXWFormatError('FB call-tree name is too long')
        size = bytes([len(data)]) if len(data) < 255 else struct.pack('<BH', 255, len(data))
        return size + data

    def selector(key):
        kind, owner, symbol = key
        return f'{kind}, , {owner}, {symbol}'

    def identity(key):
        kind, owner, symbol = key
        return kind, owner.casefold(), symbol.casefold()

    # Entries with an existing identity are extended in place. The references
    # for a reused pin alias may already include this caller or other programs.
    additions = [{}, {}, {}]

    def extend(index, key, refs=()):
        additions[index].setdefault(key, []).extend(map(selector, refs))

    fb = (23, '', name)
    pool = (5, '', '[POU_Pool]')
    extend(0, pool, [fb])
    for index in range(3):
        extend(index, fb)
    if instances:
        program = (23, '', caller)
        extend(0, pool, [program])
        extend(0, program)
        targets = [(27, '', name), *((28, name, n) for n in instances), *((33, '', '_' + n) for n in pins)]
        extend(1, program, targets)
        extend(2, program)
        for target in [fb, *targets]:
            extend(2, target, [program])

    parts = []
    for index, nodes in enumerate(tree.maps):
        requested = {identity(k): (k, refs) for k, refs in additions[index].items()}
        seen = set()
        rows = []
        for node in nodes:
            if node.kind_code not in (5, 23, 27, 28, 33) or node.names[0].value_bytes:
                rows.append(node.raw)
                continue
            key = identity((node.kind_code, node.names[1].text(encoding), node.names[2].text(encoding)))
            if key in seen:
                raise GXWFormatError('ambiguous FB call-tree entry')
            if key not in requested:
                rows.append(node.raw)
                continue
            seen.add(key)
            _, refs = requested.pop(key)
            existing = {ref.text(encoding).casefold() for ref in node.references}
            extra = [string(ref) for ref in refs if ref.casefold() not in existing]
            if not extra:
                rows.append(node.raw)
                continue
            last = node.names[-1]
            offset = last.offset + len(last.raw) - node.offset
            rows.append(node.raw[:offset] + struct.pack('<I', len(node.references) + len(extra))
                        + node.raw[offset+4:] + b''.join(extra))
        if index == 0 and identity(pool) not in seen:
            raise GXWFormatError('missing GXW call-tree POU pool')
        for (kind, owner, symbol), refs in requested.values():
            rows.append(struct.pack('<II', 3, kind) + string('') + string(owner) + string(symbol)
                        + string('') + struct.pack('<I', len(refs)) + b''.join(map(string, refs)))
        parts.extend((struct.pack('<I', len(rows)), *rows))
    updated = b''.join(parts) + raw[tree.resource_offset:]
    parsed = parse_compiler_call_tree(updated)
    if updated[parsed.resource_offset:] != raw[tree.resource_offset:]:
        raise GXWFormatError('unexpected GXW resource call-tree change')
    for index, required in enumerate(additions):
        observed = {}
        for node in parsed.maps[index]:
            if node.kind_code in (5, 23, 27, 28, 33) and not node.names[0].value_bytes:
                key = identity((node.kind_code, node.names[1].text(encoding), node.names[2].text(encoding)))
                observed.setdefault(key, []).append(node)
        for target, references in required.items():
            matches = observed.get(identity(target), ())
            if len(matches) != 1 or not {ref.casefold() for ref in references} <= {
                    r.text(encoding).casefold() for r in matches[0].references}:
                raise GXWFormatError('incomplete Ladder FB call-tree registration: ' + selector(target))
    return updated
