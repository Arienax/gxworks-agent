# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Build the optional search side table offline, one owner at a time."""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

from knowledge.effect_index import FORMAT, MAX_BYTES
from knowledge.instruction_effects import verified_effects
from knowledge.runtime_fact_publication import hydrate_owner_packet
from plc.instruction_owner_store import OwnerDefinitionStore


def _write(source, index, signature, models):
    index.executescript("""
        CREATE TABLE publication(format TEXT, bundle TEXT, source TEXT);
        CREATE TABLE effects(member TEXT, role TEXT, opcode TEXT, bits INTEGER, ports TEXT,
                             trigger TEXT, direction TEXT, encoding TEXT,
                             PRIMARY KEY(member,role,opcode,bits,ports,trigger,direction,encoding)) WITHOUT ROWID;
    """)
    index.execute("INSERT INTO publication VALUES (?,?,?)", (FORMAT, *signature))
    sql = "SELECT target_model,opcode,owner FROM runtime_owner_index WHERE vendor='mitsubishi'"
    if models:
        sql += " AND target_model IN (" + ",".join("?" for _ in models) + ")"
    owners = rows = 0
    members = set()
    for member, opcode, key in source.execute(sql, models):
        owners += 1
        members.add(member)
        entry = hydrate_owner_packet(source, key)["value"]
        effects = verified_effects(entry, member, opcode)
        index.executemany("INSERT INTO effects VALUES (?,?,?,?,?,?,?,?)", [
            (member, e.role, e.opcode, e.bits, e.ports, e.trigger, e.direction, e.encoding) for e in effects])
        rows += len(effects)
    if missing := set(models) - members:
        raise ValueError(f"No owners for {sorted(missing)}")
    index.commit()
    return owners, rows


def build(manifest, output, models=()):
    models = tuple(dict.fromkeys(model.upper() for model in models))
    with closing(OwnerDefinitionStore(manifest)) as store:
        path = Path(output) if output else store.database_path.with_suffix(".effects.sqlite")
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Choose a new effect index path: {path}")
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            staged = Path(staging) / "effects.sqlite"
            url = store.database_path.as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(url, uri=True)) as source, closing(sqlite3.connect(staged)) as index:
                source.execute("PRAGMA query_only=ON")
                source.execute("PRAGMA trusted_schema=OFF")
                source.execute("PRAGMA threads=1")
                owners, rows = _write(source, index, (store.fact_bundle_version, store.database_sha256), models)
            if not store.current() or staged.stat().st_size > MAX_BYTES:
                raise ValueError("Owner publication changed or search index exceeds the size limit")
            staged.rename(path)
    return {"path": str(path), "owners": owners, "rows": rows, "bytes": path.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="New file. Defaults to <database-stem>.effects.sqlite")
    parser.add_argument("--model", action="append", default=[], help="Repeat for a subset of CPU members")
    args = parser.parse_args()
    print(build(args.manifest, args.output, args.model))


if __name__ == "__main__":
    main()
