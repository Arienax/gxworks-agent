# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound reading of the observed uncompressed ST source envelope.

The source stores UTF-16LE independently of the project's compiler code page.
Text decoding does not parse ST syntax or establish native compilability.
"""
from __future__ import annotations

from dataclasses import dataclass
import struct

from .models import GXWFormatError
from .source_header import source_payload_offset


def _body_size(text_bytes: int, record_count: int) -> int:
    # Both length words include the terminated text and the counted DWORDs.
    # The fixed trailing fields (including the optional flag) are excluded.
    return 16 + text_bytes + 4 * record_count


@dataclass(frozen=True)
class StructuredTextSource:
    raw: bytes
    code_units: int  # Includes the serialized terminating UTF-16 NUL.
    text: str | None
    diagnostic: str | None = None
    text_offset: int = 71

    @property
    def text_end(self) -> int:
        return self.text_offset + 2 * (self.code_units - 1)

    @property
    def text_bytes(self) -> bytes:
        return self.raw[self.text_offset:self.text_end]

    @property
    def trailer(self) -> bytes:
        return self.raw[self.text_end + 2:]

    def reconstruct(self) -> bytes:
        # Never normalize line endings, replace undecodable code units or
        # convert through the native compiler's narrower code page.
        return self.raw


def st_body_layout(raw: bytes, start: int) -> tuple[int, int]:
    """Validate the C1 payload and return its workspace byte size and text unit count."""
    if len(raw) < start + 17 or raw[start] != 0xc1:
        raise GXWFormatError("outside observed uncompressed ST source envelope")
    size, repeated, source_flag, count = struct.unpack_from("<4I", raw, start + 1)
    trailer_start = start + 17 + 2 * count
    if (size != repeated or source_flag not in (0, 1) or count < 1
            or trailer_start + 24 > len(raw) or raw[trailer_start - 2:trailer_start] != b"\0\0"):
        raise GXWFormatError("invalid ST source lengths, flag or terminator")

    # The first trailer word counts opaque DWORD records. The two observed
    # layouts have 20 reserved bytes and, in one layout, a final 0/1 flag.
    records, = struct.unpack_from("<I", raw, trailer_start)
    reserved = trailer_start + 4 + 4 * records
    remaining = len(raw) - reserved
    if (size != _body_size(2 * count, records) or remaining not in (20, 24)
            or raw[reserved:reserved + 20] != bytes(20)
            or (remaining == 24 and struct.unpack_from("<I", raw, reserved + 20)[0] not in (0, 1))):
        raise GXWFormatError("invalid ST source record count, lengths or trailer")
    return size, count


def parse_st_pou(raw: bytes) -> StructuredTextSource:
    """Read the bounded C1 envelope; keep invalid text as an explicit raw gap."""
    raw = bytes(raw)
    start = source_payload_offset(raw)
    _, count = st_body_layout(raw, start)
    text_offset = start + 17
    payload = raw[text_offset:text_offset + 2 * (count - 1)]
    try:
        text = payload.decode("utf-16le")
    except UnicodeError:
        return StructuredTextSource(raw, count, None, "ST source contains undecodable UTF-16 code units", text_offset)
    if "\0" in text:
        return StructuredTextSource(raw, count, None, "ST source contains an embedded NUL; text is opaque", text_offset)
    return StructuredTextSource(raw, count, text, text_offset=text_offset)


def serialize_st_pou(source: StructuredTextSource, text: str) -> bytes:
    """Replace only text and lengths in a known native ST source envelope.

    Descriptions, flags, line endings and opaque header/trailer bytes retain
    their source identity. This prepares source bytes, not a saved GXW file.
    """
    original = parse_st_pou(source.raw)
    if original != source or original.text is None:
        raise GXWFormatError('ST edit requires a current, decodable source envelope')
    if not isinstance(text, str) or '\0' in text:
        raise GXWFormatError('ST source must be text without embedded NUL')
    try:
        payload = text.encode('utf-16le') + b'\0\0'
    except UnicodeError as error:
        raise GXWFormatError('ST source must contain valid UTF-16 text') from error
    trailer = source.trailer
    records, = struct.unpack_from("<I", trailer)
    size = _body_size(len(payload), records)
    if size > 8 * 1024 * 1024:
        raise GXWFormatError('ST source exceeds the native workspace body bound')
    result = bytearray(source.raw[:source.text_offset] + payload + trailer)
    start = source.text_offset - 17
    struct.pack_into('<2I', result, start + 1, size, size)
    struct.pack_into('<I', result, start + 13, len(payload) // 2)
    return bytes(result)
