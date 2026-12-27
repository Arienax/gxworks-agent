# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Optional, manifest-bound lookup of native Ladder instruction candidates."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import os
from pathlib import Path
import sqlite3

from knowledge.instruction_effects import Effect
from plc.target_identity import reference_target_identity, target_members

FORMAT = "native-ladder-effects-v1"
MAX_BYTES = 32 * 1024 * 1024
# The Q/L addition index alone has 26 port and encoding alternatives.
MAX_ROWS = 32


@lru_cache(maxsize=128)
def _lookup(path, identity, signature, member, role):
    # Cache bounded, fixed-shape keys. Never cache facts or DB handles.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA cache_size=-512")
        version = db.execute("SELECT format, bundle, source FROM publication LIMIT 1").fetchone()
        if version != (FORMAT, *signature):
            return ()
        rows = db.execute(
            "SELECT opcode,role,bits,ports,trigger,direction,encoding FROM effects WHERE member=? AND role=? "
            "ORDER BY opcode,bits,ports,trigger,direction,encoding LIMIT ?", (member, role, MAX_ROWS))
        result = []
        for opcode, kind, bits, ports, trigger, direction, encoding in rows:
            if (isinstance(opcode, str) and 0 < len(opcode) <= 48 and kind == role
                    and bits in (0, 1, 16, 32, 64) and isinstance(ports, str) and 1 <= len(ports) <= 4
                    and trigger in ("", "level", "pulse") and direction in ("", "left", "right")
                    and encoding in ("", "binary", "bcd", "real")):
                result.append(Effect(opcode, kind, bits, ports, trigger, direction, encoding))
        return tuple(result)


def indexed_effects(plc_model, roles):
    """Missing, partial and outdated indexes leave ordinary recall available."""
    from knowledge.mode import is_references_only
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry

    if not roles or is_references_only():
        return {}
    model = reference_target_identity(plc_model)
    members = target_members(model) if model else ()
    if not members:
        return {}
    owner = registry.selected_owner_database_path()
    if owner is None:
        return {}
    signature = registry.selected_owner_signature()
    try:
        override = os.environ.get("GXW2_INSTRUCTION_EFFECT_INDEX", "").strip()
        path = Path(override).expanduser().resolve() if override else owner.with_suffix(".effects.sqlite")
        stat = path.stat()
        if not 0 < stat.st_size <= MAX_BYTES or not path.is_file():
            return {}
        identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        results = {}
        for role in roles:
            # A CPU menu option must have matching literal forms on every member.
            rows = set.intersection(*[set(_lookup(path, identity, signature, member, role)) for member in members])
            if rows:
                results[role] = tuple(sorted(rows))
        return results
    except (OSError, sqlite3.Error, ValueError):
        return {}
