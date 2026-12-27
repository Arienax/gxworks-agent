# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Conservative GX3 ZIP edits on isolated SQLite copies."""
from copy import copy
from dataclasses import dataclass, replace
from io import BytesIO
import json
from math import floor, isfinite
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from .comments import has_native_comment_schema
from .container import has_table, member_path, read_container, read_database
from .devices import DEV_CODES, format_device, ld_device_number, split_device
from .fbd_catalog import instance_types
from .fbddb import FBDEditPlan, deserialize_fbddb, serialize_fbddb_unchanged
from .labels import SCALAR_LABEL_TABLES, append_scalar_label_rows, read_labels
from .lddb import LINE_STATEMENT_TYPES, encode_line_statement, parse_ladder, verify_lddb_roundtrip
from .metadata import normalize_guid, read_metadata
from .models import GX3FormatError
from .native_support import IQF_LD_CPUS
from .stdb import matches_st_fb_bodies, parse_st


@dataclass(frozen=True)
class EditResult:
    raw: bytes
    changed_member: str
    compile_state: str = "stale"


_LD_DELETE_TRIGGER = "LadderBlockDeleteTrigger"
_LD_DELETE_SQL = (
    "CREATE TRIGGER LadderBlockDeleteTrigger AFTER DELETE ON LadderBlocks FOR EACH ROW "
    "WHEN OLD.blocktype <> 255 BEGIN INSERT INTO DeletedBlockTable(id) VALUES(OLD.id); END"
)


def _target(container, member, suffix):
    names = container.with_suffix(suffix)
    if member is None and len(names) == 1:
        return names[0]
    if member in names:
        return member
    raise GX3FormatError(f"Select one {suffix} member")


def _archive_edit(source, member, suffix, tables, change, *, track_ld_deletes=False):
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    container = read_container(raw)
    if container.kind != "zip":
        raise GX3FormatError("GX3 writes require a ZIP project")
    member = _target(container, member, suffix)
    cpu = read_metadata(container)
    if cpu["series"] is None:
        raise GX3FormatError("GX3 edits require a registered CPU")
    with TemporaryDirectory(prefix="gx3-edit-") as work:
        path = Path(work) / "member.db"
        path.write_bytes(container.members[member])
        db = sqlite3.connect(path)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA journal_mode=DELETE")
            if not all(has_table(db, name) for name in tables):
                raise GX3FormatError(f"{member} does not contain the expected tables")

            native_delete_trigger = False
            if track_ld_deletes and has_table(db, "DeletedBlockTable"):
                definition = db.execute("SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=? AND tbl_name=?",
                                        (_LD_DELETE_TRIGGER, "LadderBlocks")).fetchone()
                if definition:
                    native_delete_trigger = " ".join(definition[0].split()).casefold() == _LD_DELETE_SQL.casefold()

            def authorize(action, arg, column, database, trigger):
                if action in (sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE):
                    if (native_delete_trigger and action == sqlite3.SQLITE_INSERT and database == "main"
                            and trigger == _LD_DELETE_TRIGGER and arg.casefold() == "deletedblocktable"):
                        return sqlite3.SQLITE_OK
                    if database != "main" or arg.casefold() not in tables or trigger is not None:
                        return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            db.set_authorizer(authorize)
            with db:
                if change(db, cpu["cpu"]) is False:
                    return EditResult(raw, member, "unconfirmed_offline")
        except sqlite3.Error as error:
            raise GX3FormatError(f"{member}: write failed: {error}") from error
        finally:
            db.close()
        replacement = path.read_bytes()
    return EditResult(_rewrite_zip(raw, {**container.members, member: replacement}), member)


def _rewrite_zip(raw, members):
    out = BytesIO()
    with ZipFile(BytesIO(raw)) as original, ZipFile(out, "w") as archive:
        archive.comment = original.comment
        for info in original.infolist():
            key = member_path(info.filename)
            if key in members:
                archive.writestr(copy(info), members[key])
    return out.getvalue()


def roundtrip_fbddb(project, *, member=None) -> EditResult:
    """Read a selected FBD/LD database and serialize it without modifying the project."""
    raw = project if isinstance(project, bytes) else Path(project).read_bytes()
    container = read_container(raw)
    if container.kind != "zip":
        raise GX3FormatError("GX3 writes require a ZIP project")
    member = _target(container, member, "_FBDDB.db")
    original = container.members[member]
    serialized = serialize_fbddb_unchanged(deserialize_fbddb(original, member))
    if serialized != original:
        raise GX3FormatError(f"{member}: unchanged serializer modified the source image")
    return EditResult(raw, member, "unconfirmed_offline")


@dataclass(frozen=True)
class FBDWriteResult(EditResult):
    plan: FBDEditPlan | None = None
    changed_members: tuple[str, ...] = ()
    declaration_receipt: object = None


@dataclass(frozen=True)
class FBDValidation:
    status: str
    native: object
    comparison: dict
    cold_export_xml: str | None = None


def _check_fbd_declarations(container, declarations, *, cpu, scope="local"):
    if not declarations:
        return True
    data = container.members.get("LabelData.db")
    if data is None:
        return False
    labels = read_labels(data, "LabelData.db")
    expected = {(row["name"], row["data_type"]): row.get("device") for row in declarations}

    def matches(group):
        actual = {(row["name"], row["type"]): row.get("device") for row in group["rows"]}
        return all(key in actual and (not device or split_device(cpu, actual[key] or "") == split_device(cpu, device))
                   for key, device in expected.items())

    return sum(matches(group) for group in labels["groups"].values() if group["scope"] == scope) == 1


def _bind_fbd_version(plan, adapter):
    """Bind an offline plan at its first native step and detect installation changes."""
    version = adapter._installation().executable_version
    if plan.version is None:
        return replace(plan, version=version)
    if plan.version != version:
        raise GX3FormatError(f"GX Works3 changed from {plan.version} to {version} since FBD planning")
    return plan


def _fbd_declaration_base(raw, container, plan, declarations, adapter):
    if plan.declaration_mode == "offline_canvas_write":
        return raw, None
    if plan.declaration_mode == "offline_scalar_in_registered_group":
        edited = _archive_edit(raw, "LabelData.db", "LabelData.db", SCALAR_LABEL_TABLES,
                               lambda db, _cpu: append_scalar_label_rows(db, declarations["offline_label_rows"]))
        return edited.raw, None
    if adapter is None:
        raise GX3FormatError("This FBD declaration plan requires native GX Works3 project registration")
    rows = declarations["local_labels"]
    globals_ = declarations.get("global_labels", ())
    local = [dict(pou=plan.program, declarations=rows)] if rows else []
    library = tuple(sorted({row["data_type"].upper() for row in rows} & instance_types(plan.cpu, plan.version)))
    with TemporaryDirectory(prefix="gx3-fbd-declarations-") as directory:
        source, output = (Path(directory) / name for name in ("source.gx3", "declarations.gx3"))
        source.write_bytes(raw)
        receipt = adapter.import_project_declarations(source, output, plc_model=plan.cpu, local_labels=local,
                                                      new_pous=declarations["new_pous"], global_labels=globals_,
                                                      fbd_library_types=library)
        if receipt.status != "passed":
            raise GX3FormatError("GX Works3 did not save FBD declarations")
        prepared = output.read_bytes()
    updated = read_container(prepared)
    if (read_metadata(updated)["cpu"] != plan.cpu or not _check_fbd_declarations(updated, rows, cpu=plan.cpu)
            or not _check_fbd_declarations(updated, globals_, cpu=plan.cpu, scope="global")):
        raise GX3FormatError("GX Works3 declaration readback did not match the FBD plan")
    # The declaration importer may re-export the Program body. Retain the exact
    # original source members as the base for the subsequent lexical edit.
    originals = {name: container.members[name]
                 for suffix in ("_FBDDB.db", "_LDDB.db", "_STDB.db")
                 for name in container.with_suffix(suffix)}
    if originals.keys() - updated.members.keys():
        raise GX3FormatError("GX Works3 changed existing source identities while importing declarations")
    return _rewrite_zip(prepared, {**updated.members, **originals}), receipt


def apply_fbddb_edits(project, plan: FBDEditPlan, *, adapter=None) -> FBDWriteResult:
    """Apply a revision-bound FBD plan to an isolated project image."""
    raw = project if isinstance(project, bytes) else Path(project).read_bytes()
    source = read_container(raw)
    if not isinstance(plan, FBDEditPlan) or source.fingerprint != plan.source_fingerprint:
        raise GX3FormatError("FBD plan targets a different project revision")
    if adapter is not None and plan.declaration_mode == "native_registration_required":
        plan = _bind_fbd_version(plan, adapter)
    declarations = json.loads(plan.declarations_json)
    base, declaration_receipt = _fbd_declaration_base(raw, source, plan, declarations, adapter)

    def change(db, _cpu):
        if plan.storage == "blob":
            bom = b""
            previous = db.execute("SELECT data FROM worksheet WHERE id=?", (plan.worksheet_id,)).fetchone()
            if previous and previous[0].startswith(b"\xff\xfe"):
                bom = b"\xff\xfe"
            payload = bom + plan.xml.encode("utf-16-le")
        else:
            payload = plan.xml
        if plan.create:
            db.execute("INSERT INTO worksheet(id,data) VALUES (?,?)", (plan.worksheet_id, payload))
        else:
            cursor = db.execute("UPDATE worksheet SET data=? WHERE id=?", (payload, plan.worksheet_id))
            if cursor.rowcount != 1:
                raise GX3FormatError("FBD plan worksheet identity changed")

    edited = _archive_edit(base, plan.member, "_FBDDB.db", {"worksheet"}, change)
    mil_member = plan.member[:-len("_FBDDB.db")] + "_MilDB.db"
    if mil_member in read_container(edited.raw).members:
        def invalidate(db, _cpu):
            return db.execute("DELETE FROM MIL WHERE id=?", (plan.worksheet_id,)).rowcount != 0

        edited = _archive_edit(edited.raw, mil_member, "_MilDB.db", {"mil"}, invalidate)
    after = read_container(edited.raw)
    changed = tuple(name for name in sorted(source.members.keys() | after.members.keys())
                    if source.members.get(name) != after.members.get(name))
    return FBDWriteResult(edited.raw, plan.member, "stale", plan, changed, declaration_receipt)


def _fbd_source_differences(candidate, cold):
    suffixes = ("_FBDDB.db", "_LDDB.db", "_STDB.db", "_SFCDB.db")
    names = {name for suffix in suffixes for item in (candidate, cold) for name in item.with_suffix(suffix)}
    return sorted(name for name in names if candidate.members.get(name) != cold.members.get(name))


def validate_fbddb_edits(source, result: FBDWriteResult, *, output_path=None, adapter, timeout=90):
    """Require a clean rebuild and exact cold source readback before publication."""
    from .offline_project import read_gx3_project

    if not isinstance(result, FBDWriteResult) or result.plan is None or (
            read_container(source).fingerprint != result.plan.source_fingerprint):
        raise GX3FormatError("FBD validation requires the original project and a matching write result")
    plan = _bind_fbd_version(result.plan, adapter)
    candidate = read_container(result.raw)
    sheets = deserialize_fbddb(candidate.members[plan.member], plan.member).worksheets
    if [s["xml"] for s in sheets if s["id"] == plan.worksheet_id] != [plan.xml]:
        raise GX3FormatError("Candidate worksheet does not match the FBD plan")
    declarations = json.loads(plan.declarations_json)
    comparison = {}
    cold_xml = None

    def cold_readback(path, receipt):
        nonlocal cold_xml
        cold = read_gx3_project(path)
        items = [s for s in cold["sources"] if s["member"] == plan.member]
        sheets = [s for item in items for s in item.get("worksheets", ()) if s["id"] == plan.worksheet_id]
        compile = receipt.compile
        cold_worker = receipt.cold_reopen.worker
        warm_worker = receipt.worker
        comparison.update(
            cpu_matches=cold["cpu"] == plan.cpu,
            worksheet_matches=len(sheets) == 1 and sheets[0]["xml"] == plan.xml,
            source_differences=_fbd_source_differences(candidate, cold["container"]),
            declarations_match=(_check_fbd_declarations(cold["container"], declarations["local_labels"], cpu=plan.cpu)
                                and _check_fbd_declarations(cold["container"], declarations.get("global_labels", ()),
                                                            cpu=plan.cpu, scope="global")),
            new_fb_bodies_match=matches_st_fb_bodies(cold["sources"], declarations["new_pous"]),
            rebuilt=all(item == 0 for item in (compile.errors, compile.warnings, compile.check_warnings))
                    and compile.compiled_after is True,
            independent_cold_process=bool(warm_worker and warm_worker.pid and cold_worker and cold_worker.pid
                                          and warm_worker.pid != cold_worker.pid and receipt.cold_reopen.compiled),
        )
        if path.with_suffix(".xml").is_file():
            cold_xml = path.with_suffix(".xml").read_text(encoding="utf-16")
        return all(value if key != "source_differences" else not value for key, value in comparison.items())

    with TemporaryDirectory(prefix="gx3-fbd-verify-") as directory:
        input_path = Path(directory) / "candidate.gx3"
        input_path.write_bytes(result.raw)
        native = adapter.compile_and_reopen_gx3(input_path, save_output_path=output_path, timeout=timeout,
                                                check_program=True, export_xml=True, before_publish=cold_readback,
                                                include_pou_download_metadata=False)
    status = "passed" if native.status == "passed" and comparison else "failed"
    return FBDValidation(status, native, comparison, cold_xml)


def seed_empty_st_block(project, *, member=None) -> tuple[EditResult, str]:
    """Initialize the exact empty StBlocks layout emitted by native ST creation."""
    def change(db, cpu):
        nonlocal block_id
        columns = [row[1] for row in db.execute("PRAGMA table_xinfo(StBlocks)")]
        if columns != ["id", "pos", "data"]:
            raise GX3FormatError("Unexpected StBlocks columns")
        first = db.execute("SELECT id FROM StBlocks ORDER BY pos, id LIMIT 1").fetchone()
        if first is not None:
            block_id = normalize_guid(first[0])
            return False
        block_id = str(uuid4())
        db.execute("INSERT INTO StBlocks (id, pos, data) VALUES (?, ?, ?)", (f"_guid/{block_id}", 1.0, ""))
        return True

    block_id = ""
    result = _archive_edit(project, member, "_STDB.db", {"stblocks"}, change)
    return result, block_id


def _find_block(db, table, block_id):
    guid = normalize_guid(block_id)
    matches = [row for row in db.execute(f"SELECT id, data FROM {table}")
               if normalize_guid(row[0]) == guid]
    if len(matches) != 1:
        raise GX3FormatError(f"Expected exactly one {table} row for {block_id}")
    return matches[0]


def _source_text(source, allow_invalid_syntax):
    if not isinstance(source, str) or "\0" in source:
        raise GX3FormatError("ST source must be text without NUL characters")
    if allow_invalid_syntax:
        return
    parsed = parse_st(source)
    if not parsed["ast"] and any(reason.startswith("ST frontend:") for reason in parsed["analysis_state"].reasons):
        raise GX3FormatError(parsed["analysis_state"].reasons[0])


def edit_st_source(project, block_id, source, *, member=None, allow_invalid_syntax=False):
    """Replace a StBlocks body. The result requires native compilation."""
    _source_text(source, allow_invalid_syntax)

    def change(db, cpu):
        key, _ = _find_block(db, "StBlocks", block_id)
        db.execute("UPDATE StBlocks SET data=? WHERE id=?", (source, key))

    return _archive_edit(project, member, "_STDB.db", {"stblocks"}, change)


def edit_inline_st_source(project, block_id, source, *, member=None, allow_invalid_syntax=False):
    """Replace an IstBlocks body and dirty each explicitly linked ladder block."""
    _source_text(source, allow_invalid_syntax)
    guid = normalize_guid(block_id)

    def change(db, cpu):
        key, _ = _find_block(db, "IstBlocks", guid)
        owners = []
        for rung, raw in db.execute("SELECT id, data FROM LadderBlocks WHERE blocktype=0"):
            if f".i+st{guid.replace('-', '')}" not in raw.lower():
                continue
            parsed = parse_ladder(raw, cpu)
            if not any(cell.get("inline_id") == guid for cell in parsed["cells"]):
                raise GX3FormatError("Inline ST marker has no verified ladder cell")
            owners.append(rung)
        if not owners:
            raise GX3FormatError("Inline ST source has no verified owner")
        db.execute("UPDATE IstBlocks SET data=? WHERE id=?", (source, key))
        db.executemany("UPDATE LadderBlocks SET translated=0, ConvTarget=1 WHERE id=?", [(rung,) for rung in owners])

    return _archive_edit(project, member, "_LDDB.db", {"istblocks", "ladderblocks"}, change)


_NATIVE_DEFAULT_COLUMN = 6


class GX3NativeCommentImportRequired(GX3FormatError):
    """No supported comment database is present in the source project."""


def comment_edit_member(container, member=None):
    """Find a native-format comment member, excluding the old synthetic databases."""
    members = []
    if container.members.get("_Project.txc"):
        for name in container.with_suffix("_DC.db"):
            if member is not None and member != name:
                continue
            with read_database(container.members[name], name) as db:
                if has_native_comment_schema(db):
                    members.append(name)
    if not members:
        raise GX3NativeCommentImportRequired("GX3 has no supported registered comment database. Import device comments with GX Works3.")
    if len(members) != 1:
        raise GX3FormatError("Select one native _DC.db member for device-comment editing.")
    return members[0]


def reconcile_comment_import(original, imported, *, original_orphans):
    """Drop surviving legacy comment databases once native import has replaced them."""
    before = read_container(original)
    after = read_container(imported)
    old_names = set(before.with_suffix("_DC.db"))
    new_names = set(after.with_suffix("_DC.db"))
    members = after.members
    if old_names and old_names == set(original_orphans):
        old_keys = {name.casefold() for name in old_names}
        native_found = False
        leftovers = set()
        for name in sorted(new_names):
            try:
                with read_database(members[name], name) as db:
                    native = has_native_comment_schema(db)
            except GX3FormatError:
                continue
            if native:
                native_found = True
            elif name.casefold() in old_keys:
                leftovers.add(name)
        if native_found and leftovers:
            if after.kind != "zip":
                raise GX3FormatError("GX3 comment archive cleanup requires a ZIP project")
            members = {name: data for name, data in members.items() if name not in leftovers}
            imported = _rewrite_zip(imported, members)
    changed = [name for name in ("_Project.txc", *sorted(old_names | new_names))
               if before.members.get(name) != members.get(name)]
    return imported, changed


def normalize_comment_changes(cpu, changes):
    codes = set(DEV_CODES.values())
    normalized = {}
    for device, text in changes.items():
        parsed = split_device(cpu, device)
        if parsed is None or parsed[0] not in codes or parsed[1] > 0x7fffffff:
            raise GX3FormatError(f"Unsupported comment address {device!r}")
        canonical = format_device(cpu, *parsed)
        if canonical in normalized or text is not None and (not isinstance(text, str) or "\0" in text):
            raise GX3FormatError(f"Invalid or duplicate comment change for {device}")
        normalized[canonical] = text if text else None
    return normalized


def edit_device_comments(project, changes, *, member=None, comment_number=None):
    """Set or delete rows in an existing GX Works3 comment database."""
    raw = project if isinstance(project, bytes) else Path(project).read_bytes()
    member = comment_edit_member(read_container(raw), member)
    if comment_number is not None and (type(comment_number) is not int or not 0 <= comment_number <= 15):
        raise GX3FormatError("Comment number must be between 0 and 15.")

    def change(db, cpu):
        codes = {prefix: code for code, prefix in DEV_CODES.items()}
        columns = {row[0] for row in db.execute("SELECT DISTINCT CmtNo FROM COMMENT_DATA WHERE CmtNo BETWEEN 0 AND 15")}
        default_column = next((column for column in (_NATIVE_DEFAULT_COLUMN, 7) if column in columns),
                              min(columns, default=_NATIVE_DEFAULT_COLUMN))
        changed = False
        for device, text in normalize_comment_changes(cpu, changes).items():
            prefix, number, bit = split_device(cpu, device)
            fields = (codes[prefix], number, 0 if bit is None else bit + 1)
            keys = db.execute("SELECT SEQ FROM DEVICE_DATA WHERE DevCode=? AND DevNoLow=? AND BitNo=?"
                              " AND ExtCode=0 AND ExtNo=0 AND IsLocal=0 AND DevNoHigh=0", fields).fetchall()
            if len(keys) > 1:
                raise GX3FormatError(f"Multiple storage entries for {device}")
            if not keys:
                if text is None:
                    continue
                device_seq = db.execute("INSERT INTO DEVICE_DATA (DevCode, DevNoLow, BitNo, ExtCode, ExtNo,"
                                        " IsLocal, DevNoHigh) VALUES (?, ?, ?, 0, 0, 0, 0)", fields).lastrowid
            else:
                device_seq = keys[0][0]
            rows = db.execute("SELECT SEQ, CmtNo, CmtData, DelFlag FROM COMMENT_DATA WHERE DeviceSEQ=?",
                              (device_seq,)).fetchall()
            row_columns = {row[1] for row in rows if type(row[1]) is int and 0 <= row[1] <= 15}
            column = comment_number
            if column is None:
                column = next(iter(row_columns)) if len(row_columns) == 1 else default_column
            existing = [row for row in rows if row[1] == column]
            if len(existing) > 1:
                raise GX3FormatError(f"Multiple comment entries for {device}")
            if text is None:
                if existing:
                    db.execute("DELETE FROM COMMENT_DATA WHERE SEQ=?", (existing[0][0],))
                    changed = True
            elif existing:
                if existing[0][2] != text or existing[0][3]:
                    db.execute("UPDATE COMMENT_DATA SET CmtData=?, DelFlag=NULL WHERE SEQ=?", (text, existing[0][0]))
                    changed = True
            else:
                db.execute("INSERT INTO COMMENT_DATA (DeviceSEQ, CmtNo, CmtData) VALUES (?, ?, ?)",
                           (device_seq, column, text))
                changed = True
        return changed

    return _archive_edit(raw, member, "_DC.db", {"device_data", "comment_data"}, change)


def edit_ld_operand(project, block_id, position, operand_index, replacement, *, member=None):
    """Replace a scalar device in the original family or a same-width decimal constant."""
    def change(db, cpu):
        key, raw = _find_block(db, "LadderBlocks", block_id)
        parsed = parse_ladder(raw, cpu)
        if not verify_lddb_roundtrip(raw, parsed, cpu):
            raise GX3FormatError("LD source failed round-trip verification")
        cells = [cell for cell in parsed["cells"] if cell["pos"] == tuple(position)]
        if len(cells) != 1 or not 0 <= operand_index < len(cells[0]["operands"]):
            raise GX3FormatError("Select one existing LD operand")
        cell = cells[0]
        operand = cell["operands"][operand_index]
        edits = []
        if (operand["kind"] not in {"device", "constant"} or operand.get("index_device")
                or "value_span" not in operand):
            raise GX3FormatError("LD operand replacement requires an unindexed device or decimal constant")
        if operand["kind"] == "device":
            device = split_device(cpu, replacement) if isinstance(replacement, str) else None
            if not device or device[0] != operand["symbol"] or (device[2] is None) != (operand["bit"] is None):
                raise GX3FormatError("LD replacement must retain the device family and bit-view shape")
            if operand["address_uncertain"] or (device[0] in {"X", "Y"} and cpu.startswith("FX5")
                                                 and cpu not in IQF_LD_CPUS and device[1]):
                raise GX3FormatError("FX5 LD X/Y numeric representation is unresolved")
            value = ld_device_number(cpu, device[0], device[1])
            if value > 0x7fffffff:
                raise GX3FormatError("LD replacement address exceeds the stored range")
            if operand_index == 1 and cell.get("operator") == "OUT__32":
                from plc.scan_operands import tc_finding
                from plc.validation import parse_device_address
                if (not parse_device_address(replacement.upper(), cpu)
                        or tc_finding("OUT", [cell["operands"][0].get("device"), replacement], cpu)):
                    raise GX3FormatError("Invalid long preset device or missing high word")
            if operand["bit_span"]:
                edits.append((*operand["bit_span"], str(device[2])))
        else:
            if operand.get("literal_uncertain"):
                raise GX3FormatError("LD constant with a separate text field cannot be edited")
            limit = 2 ** (15 if operand["symbol"] == "K_1" else 31)
            is_preset = operand_index == 1 and cell.get("operator") in {
                "OUT__16", "OUTH__16", "OUTHS__16", "OUT__32"}
            if is_preset:
                from plc.scan_operands import tc_finding
                coil = cell["operands"][0]
                if (not coil.get("device") or coil.get("address_uncertain")
                        or coil.get("symbol") not in {"T", "ST", "C", "LT", "LST", "LC"}):
                    raise GX3FormatError("Cannot verify the LD preset coil")
                if type(replacement) is not int or not 0 <= replacement < limit * 2:
                    raise GX3FormatError("LD preset outside the original width")
                issue = tc_finding(cell["operator"].split("__")[0], [coil["device"], f"K{replacement}"], cpu)
                if issue:
                    raise GX3FormatError(issue["message"])
                sign = "u" if replacement >= limit else "s"
                if operand.get("literal_sign", "s") != sign:
                    if "sign_span" not in operand:
                        raise GX3FormatError("Cannot change signedness without an LD sign field")
                    edits.append((*operand["sign_span"], sign))
            elif operand.get("literal_sign") == "u" or type(replacement) is not int or not -limit <= replacement < limit:
                raise GX3FormatError("LD replacement must be a signed constant of the original width")
            value = replacement
        edits.append((*operand["value_span"], str(value)))
        candidate = raw
        for start, end, entry in sorted(edits, reverse=True):
            candidate = candidate[:start] + entry + candidate[end:]
        after = parse_ladder(candidate, cpu)
        if not verify_lddb_roundtrip(candidate, after, cpu):
            raise GX3FormatError("Edited LD source failed round-trip verification")
        result = next(item for item in after["cells"] if item["pos"] == cell["pos"])["operands"][operand_index]
        if (result.get("raw_address", result.get("value")) != value
                or result.get("bit") != (device[2] if operand["kind"] == "device" else None)):
            raise GX3FormatError("LD replacement failed operand verification")
        db.execute("UPDATE LadderBlocks SET data=?, translated=0, ConvTarget=1 WHERE id=?", (candidate, key))

    return _archive_edit(project, member, "_LDDB.db", {"ladderblocks"}, change)


def write_ld_rungs(project, rungs, *, mode="replace", member=None):
    """Write checked LD rungs to an isolated GX3 copy and preserve its END row."""
    from .ld_builder import build_ld_rungs

    if mode not in ("replace", "append"):
        raise GX3FormatError("LD rung mode must be replace or append")

    def change(db, cpu):
        report, built = build_ld_rungs(rungs, plc_model=cpu)
        if report["error_count"]:
            issue = report["diagnostics"][0]
            raise GX3FormatError(f"{issue['path']}: {issue['message']} {issue['suggestion']}")
        rows = list(db.execute("SELECT id, pos, blocktype FROM LadderBlocks ORDER BY pos, id"))
        ends = [row for row in rows if row[2] == 5]
        if len(ends) != 1:
            raise GX3FormatError("LD edits require exactly one existing END block")
        end_id, _, _ = ends[0]
        if mode == "replace":
            for table in ("IstBlocks", "McMcrTable", "FoldBlockTable", "NopTemporaryTable"):
                if has_table(db, table) and db.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                    raise GX3FormatError(f"Cannot replace ladder rungs while {table} contains references to the original layout")
        replaced = (0, *LINE_STATEMENT_TYPES)
        kept = [pos for _, pos, kind in rows if kind != 5 and (mode == "append" or kind not in replaced)]
        if any(type(pos) not in (int, float) or not isfinite(pos) or abs(pos) >= 2**52 for pos in kept):
            raise GX3FormatError("LD block positions are outside the writable range")
        last = max(kept, default=0)
        first = max(0, floor(last)) + 1 if mode == "append" else 1
        blocks = []
        for rung in built:
            if rung.comment:
                blocks.append((1, encode_line_statement(rung.comment), 1, 1, 0))
            blocks.append((0, rung.data, rung.height, 0, 1))
        if mode == "replace":
            if any(pos in range(first, first + len(blocks)) for pos in kept):
                raise GX3FormatError("New rung positions conflict with retained LD blocks")
            db.execute("DELETE FROM LadderBlocks WHERE blocktype IN (?, ?, ?)", replaced)
        db.executemany("INSERT INTO LadderBlocks (id, pos, blocktype, data, rowsize, translated, ConvTarget) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       [(f"_guid/{uuid4()}", float(pos), *block) for pos, block in enumerate(blocks, first)])
        end_pos = max(last, first + len(blocks) - 1) + 1.0
        db.execute("UPDATE LadderBlocks SET pos=? WHERE id=?", (end_pos, end_id))

    return _archive_edit(project, member, "_LDDB.db", {"ladderblocks"}, change, track_ld_deletes=mode == "replace")
