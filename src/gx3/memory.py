# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Decode the verified 16-bit word and packed-bit initial memory ranges."""
from hashlib import sha256

from .container import read_database
from .devices import DEV_CODES
from .models import AnalysisState


def read_memory(data, member):
    segments, reasons = [], []
    with read_database(data, member) as db:
        for row in db.execute("SELECT * FROM MEMORY_DATA ORDER BY MemorySEQ"):
            entry = dict(row)
            blob = entry.pop("MemData")
            count, code = row["MemSize"], row["DevCode"]
            entry.update(member=member, prefix=DEV_CODES.get(code, f"unknown_devcode:{code}"),
                         values=None, storage_digest=sha256(blob).hexdigest())
            if row["ExtCode"] or row["ExtNo"] or len(blob) != count * 2 or code not in (1, 32):
                reasons.append(f"{member}: unsupported memory range {row['MemorySEQ']}")
            elif code == 1:
                # MemSize counts storage words. A word holds sixteen M devices.
                entry["values"] = [value >> bit & 1 for value in blob for bit in range(8)]
            else:
                entry["values"] = [int.from_bytes(blob[i:i + 2], "little") for i in range(0, len(blob), 2)]
            segments.append(entry)
    state = AnalysisState("partial", tuple(reasons)) if reasons else AnalysisState()
    return segments, state
