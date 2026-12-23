# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Detect protection from archive metadata before reading project payloads."""
from .models import GX3ProtectionError


def check_zip_protection(infos, raw):
    for info in infos:
        offset = info.header_offset
        local_flags = (int.from_bytes(raw[offset + 6:offset + 8], "little")
                       if raw[offset:offset + 4] == b"PK\x03\x04" else 0)
        if (info.flag_bits | local_flags) & 1:
            raise GX3ProtectionError(f"GX3 contains an encrypted ZIP member: {info.filename}")


def check_7z_protection(archive):
    # The reader checks the coder chain of every data folder, including solid folders.
    if archive.needs_password():
        raise GX3ProtectionError("GX3 contains encrypted 7z members")
