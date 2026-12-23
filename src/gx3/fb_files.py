# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Edit the FB/FUN file list in the program settings, never its generated CPU.PRM copy."""
from dataclasses import dataclass
import struct

from .container import read_container
from .models import GX3FormatError
from .writer import _rewrite_zip


def _extend_files(data, folders):
    offset = 0
    tables = []
    while offset < len(data):
        if offset + 8 > len(data):
            raise GX3FormatError("Truncated GX3 program settings.")
        size, tag = struct.unpack_from("<II", data, offset)
        if size < 8 or offset + size > len(data):
            raise GX3FormatError("Invalid GX3 program settings length.")
        if tag == 0xE12:
            tables.append((offset, size))
        offset += size
    if len(tables) != 1:
        raise GX3FormatError("Missing or ambiguous FB/FUN file settings.")
    start, size = tables[0]
    record = data[start:start + size]
    if size < 24 or struct.unpack_from("<3I", record, 8) != (1, 1, 4):
        raise GX3FormatError("Unrecognized FB/FUN file settings.")
    count, = struct.unpack_from("<I", record, 20)
    pos = 24
    names = set()
    for i in range(count):
        if pos + 12 > size:
            raise GX3FormatError("Truncated FB/FUN file row.")
        version, key, length = struct.unpack_from("<III", record, pos)
        pos += 12
        if (version != 1 or key != 0x80000000 + i or length < 4 or length % 2 or pos + length > size
                or record[pos + length - 2:pos + length] != bytes(2)):
            raise GX3FormatError("Invalid FB/FUN file row.")
        name = record[pos:pos + length - 2].decode("utf-16-le").casefold()
        if name in names or "\0" in name:
            raise GX3FormatError("Ambiguous FB/FUN file name.")
        names.add(name)
        pos += length
    # Keep all four option values, including CPU-specific encodings.
    if size - pos != 56 or any(struct.unpack_from("<III", record, pos + 14 * i) != (0xFFFFFFFF, i + 1, 2)
                               for i in range(4)):
        raise GX3FormatError("Invalid FB/FUN file option records.")
    rows = bytearray()
    for folder in folders:
        if not folder or "\0" in folder or folder.casefold() in names:
            raise GX3FormatError("FB file name conflicts with existing program settings.")
        name = (folder + "\0").encode("utf-16-le")
        if len(name) > 514:
            raise GX3FormatError("FB file name is too long.")
        rows.extend(struct.pack("<III", 1, 0x80000000 + count, len(name)) + name)
        names.add(folder.casefold())
        count += 1
    return (data[:start] + struct.pack("<I", size + len(rows)) + record[4:20] +
            struct.pack("<I", count) + record[24:pos] + rows + data[start + pos:])


@dataclass(frozen=True)
class FBFileEdit:
    member: str
    before: bytes
    after: bytes

    @classmethod
    def plan(cls, source, folders):
        members = read_container(source).members
        candidates = [(name, data) for name, data in members.items()
                      if "/" not in name and name.lower().endswith(".w3pa")
                      and data[4:8] == struct.pack("<I", 0xE11)]
        if len(candidates) != 1:
            raise GX3FormatError("Expected one CPU program settings member for FB registration.")
        member, before = candidates[0]
        return cls(member, before, _extend_files(before, folders))

    def apply(self, source, *, restore=False):
        raw = source.read_bytes()
        container = read_container(raw)
        before, after = (self.after, self.before) if restore else (self.before, self.after)
        if container.kind != "zip" or container.members.get(self.member) != before:
            raise GX3FormatError("Program settings changed during FB registration.")
        expected = {**container.members, self.member: after}
        result = _rewrite_zip(raw, expected)
        if read_container(result).members != expected:
            raise GX3FormatError("FB file registration changed unrelated GX3 members.")
        return result
