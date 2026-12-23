# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX Works2 ST source layout tests independent of local project archives."""
import struct

import pytest

from gxw.declarations import _string
from gxw.lossless import inspect_program
from gxw.models import GXWFormatError
from gxw.native_write import workspace_body
from gxw.text_pou import parse_st_pou, serialize_st_pou


PREFIX = _string("") + _string("ST 测试") + bytes(42)


def envelope(text, entries, flag):
    body = (text + "\0").encode("utf-16le")
    tail = struct.pack("<I", len(entries)) + b"".join(struct.pack("<I", i) for i in entries) + bytes(20)
    if flag is not None:
        tail += struct.pack("<I", flag)
    length = 17 + len(body) + len(tail) - (25 if flag is None else 29)
    return PREFIX + struct.pack("<B4I", 0xc1, length, length, 1, len(body) // 2) + body + tail


@pytest.mark.parametrize("entries, flag", [
    ((), None), ((245,), None), ((), 0), ((), 1), ((333,), 0),
    ((1534, 1269), 0), ((1406, 1353, 86), 0), ((1486, 1425, 1361, 1349, 1220), 0),
])
def test_st_counted_trailer_round_trip(entries, flag):
    text = "(* 位置 \U0001f680 *)\r\nD0 := 1;"
    raw = envelope(text, entries, flag)
    source = parse_st_pou(raw)
    assert source.text == text and source.text_bytes == text.encode("utf-16le")
    assert source.trailer == raw[-((24 if flag is None else 28) + 4 * len(entries)):]
    image = inspect_program(raw, token_profile=None)
    assert image.layout == "structured-text" and image.reconstruct() == raw
    assert image.regions[-1].raw == source.trailer
    reserved = 20 if flag is None else 24
    assert workspace_body(raw) == raw[len(PREFIX) + 5:-reserved]
    for replacement in (text, "", text * 3):
        saved = serialize_st_pou(source, replacement)
        assert saved == envelope(replacement, entries, flag)
        assert workspace_body(saved) == saved[len(PREFIX) + 5:-reserved]
        assert serialize_st_pou(parse_st_pou(saved), text) == raw


@pytest.mark.parametrize("damage", [
    "header", "terminator", "overflow", "missing_record", "wrong_sizes",
    "wrong_record_count", "reserved", "flag", "truncated", "trailing_byte",
])
def test_st_rejects_inconsistent_record_and_trailer_bounds(damage):
    raw = bytearray(envelope("X", (3, 2), 1))
    start = len(PREFIX)
    trailer = start + 17 + 4
    if damage == "header":
        del raw[start + 16:]
    elif damage == "terminator":
        raw[trailer - 1] = 1
    elif damage == "overflow":
        struct.pack_into("<I", raw, trailer, 0xffffffff)
    elif damage == "missing_record":
        del raw[trailer + 4:trailer + 8]
    elif damage == "wrong_sizes":
        struct.pack_into("<2I", raw, start + 1, 20, 20)
    elif damage == "wrong_record_count":
        struct.pack_into("<I", raw, trailer, 3)
    elif damage == "reserved":
        raw[trailer + 12] = 1
    elif damage == "flag":
        raw[-4] = 2
    elif damage == "truncated":
        del raw[-1:]
    else:
        raw.append(0)
    with pytest.raises(GXWFormatError):
        parse_st_pou(raw)
    with pytest.raises(GXWFormatError):
        workspace_body(raw)
    image = inspect_program(raw, token_profile=None)
    assert image.layout == "unsupported" and image.reconstruct() == raw


def test_short_st_tail_does_not_relax_other_workspace_formats():
    raw = bytearray(envelope("X", (), 0))
    raw[len(PREFIX)] = 0xd0
    assert workspace_body(raw) == raw[len(PREFIX) + 5:-24]
    with pytest.raises(GXWFormatError):
        workspace_body(raw[:-4])
