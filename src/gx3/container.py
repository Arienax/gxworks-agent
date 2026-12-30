# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read GX3 members without extracting paths or altering the input."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Mapping
from zipfile import BadZipFile, ZipFile
from zlib import error as ZipCompressionError

from .models import GX3FormatError, GX3ProtectionError
from .protection import check_7z_protection, check_block_protection, check_zip_protection

ZIP_SIGNATURE = b"PK\x03\x04"
SEVEN_Z_SIGNATURE = b"7z\xbc\xaf\x27\x1c"
SIGNATURES = (ZIP_SIGNATURE, SEVEN_Z_SIGNATURE)
_MEMBER_LIMIT = 256 * 1024 * 1024


def member_path(name):
    return name.replace("\\", "/")


@dataclass(frozen=True)
class GX3Container:
    kind: str
    fingerprint: str
    members: Mapping[str, bytes]

    def with_suffix(self, suffix):
        return sorted(name for name in self.members if "/" not in name and name.casefold().endswith(suffix.casefold()))


def _unique_members(pairs):
    members = {}
    seen = set()
    for original, data in pairs:
        name = member_path(original)
        key = name.casefold()
        if key in seen:
            raise GX3FormatError(f"Duplicate GX3 archive member: {name}")
        seen.add(key)
        members[name] = data
    return MappingProxyType(members)


def _zip_members(raw, *, check_only=False):
    with ZipFile(BytesIO(raw)) as archive:
        infos = archive.infolist()
        check_zip_protection(infos, raw)
        if sum(info.file_size for info in infos) > _MEMBER_LIMIT:
            raise GX3FormatError("ZIP project exceeds the offline extraction size limit")
        _unique_members((info.filename, b"") for info in infos)
        check_block_protection(raw)
        if check_only:
            return
        return _unique_members((info.filename, archive.read(info)) for info in infos)


def _seven_z_members(raw, *, check_only=False):
    try:
        from py7zr import SevenZipFile
        from py7zr.exceptions import ArchiveError, PasswordRequired
        from py7zr.io import BytesIOFactory
    except ImportError as error:
        raise GX3FormatError("7z project inspection requires py7zr") from error

    try:
        with SevenZipFile(BytesIO(raw)) as archive:
            check_7z_protection(archive)
            entries = archive.list()
            if any(row.is_symlink or not (row.is_file or row.is_directory) for row in entries):
                raise GX3FormatError("Unsupported link or special file in 7z project")
            if sum(row.uncompressed or 0 for row in entries) > _MEMBER_LIMIT:
                raise GX3FormatError("7z project exceeds the offline extraction size limit")
            _unique_members((row.filename, b"") for row in entries)
            check_block_protection(raw)
            if check_only:
                return
            factory = BytesIOFactory(_MEMBER_LIMIT)
            archive.extractall(factory=factory)
            return _unique_members(
                (row.filename, b"" if row.is_directory or row.uncompressed == 0 else factory.get(row.filename).read())
                for row in entries
            )
    except PasswordRequired:
        raise GX3ProtectionError() from None
    except ArchiveError as error:
        raise GX3FormatError(f"Unreadable 7z project: {error}") from error


def _read(source, *, check_only):
    try:
        raw = source if isinstance(source, bytes) else Path(source).read_bytes()
        if raw.startswith(ZIP_SIGNATURE):
            kind, members = "zip", _zip_members(raw, check_only=check_only)
        elif raw.startswith(SEVEN_Z_SIGNATURE):
            kind, members = "7z", _seven_z_members(raw, check_only=check_only)
        else:
            raise GX3FormatError("Unrecognized GX3 container header")
    except (OSError, BadZipFile, EOFError, RuntimeError, KeyError, ZipCompressionError) as error:
        raise GX3FormatError(f"Unreadable GX3 container: {error}") from error
    if not check_only:
        return GX3Container(kind, sha256(raw).hexdigest(), members)


def check_project_access(source: bytes | str | Path) -> None:
    """Reject protected or indeterminate inputs before a native operation."""
    _read(source, check_only=True)


def read_container(source: bytes | str | Path) -> GX3Container:
    return _read(source, check_only=False)


@contextmanager
def read_database(data, member):
    """Use a private read-only SQLite copy and disable schema-defined callbacks."""
    with TemporaryDirectory(prefix="gx3-read-") as directory:
        path = Path(directory) / "member.db"
        path.write_bytes(data)
        db = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            yield db
        except sqlite3.Error as error:
            raise GX3FormatError(f"{member}: {error}") from error
        finally:
            db.close()


def has_table(db, table):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=? COLLATE NOCASE", (table,)).fetchone() is not None
