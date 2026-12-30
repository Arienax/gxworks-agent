# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Verify the GX Works2 protection metadata before interpreting any project sources."""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path

from .container import CompoundFile
from .models import GXWFormatError


_MESSAGES = {
    'GXW_PROJECT_PROTECTED': '工程启用了用户认证或权限限制，已拒绝离线读取。',
    'GXW_BLOCK_PASSWORD_PROTECTED': '工程包含设置了块口令的程序，已拒绝离线读取。',
    'GXW_PROTECTION_UNKNOWN': '无法确认工程的保护状态，已拒绝离线读取。',
}
GXW_PROTECTION_CODES = frozenset(_MESSAGES)
_PERMISSIONS = ('bDataView', 'bDataEdit', 'bDataSave', 'bListViewPermission',
                'bReadPermission', 'bWritePermission')
_BPW = 'BlockPassword.bpw'


class GXWProtectionError(GXWFormatError):
    def __init__(self, code: str, *, user_manage=None, restricted_permission_count=None,
                 protected_block_count=None, reason=None):
        super().__init__(_MESSAGES[code])
        self.code = code
        details = dict(user_manage=user_manage, restricted_permission_count=restricted_permission_count,
                       protected_block_count=protected_block_count, reason=reason)
        self.details = {key: value for key, value in details.items() if value is not None}


def _unknown(reason):
    return GXWProtectionError('GXW_PROTECTION_UNKNOWN', reason=reason)


class _ProtectionXML(ET.TreeBuilder):
    def doctype(self, *args):
        raise ValueError('unsupported DTD')


def _rows(raw, dataset, tag, *, all_rows=False):
    root = ET.fromstring(raw, parser=ET.XMLParser(target=_ProtectionXML()))
    if root.tag == dataset:
        current = root
    elif root.tag == '{urn:schemas-microsoft-com:xml-diffgram-v1}diffgram':
        current, = root.findall(dataset)
    else:
        raise ValueError
    rows = current.findall(tag)
    if not rows:
        raise ValueError
    return list(root.iter(tag)) if all_rows else rows


def _boolean(row, name):
    field, = row.findall(name)
    value = (field.text or '').strip()
    if len(field) or value not in ('true', 'false'):
        raise ValueError
    return value == 'true'


def _project_permissions(outer):
    try:
        project, = _rows(outer['projectlist.xml'], 'DSPROJECT', 'D_Project')
        user_manage = _boolean(project, 'bUserManage')
    except (ET.ParseError, ValueError, LookupError):
        raise _unknown('invalid_project_list') from None
    if user_manage:
        raise GXWProtectionError('GXW_PROJECT_PROTECTED', user_manage=True)

    try:
        rows = _rows(outer['dataprotection.xml'], 'DSPROJECTDATAPROTECTION', 'L_ProjectdataProtection', all_rows=True)
        restricted = sum(not _boolean(row, name) for row in rows for name in _PERMISSIONS)
    except (ET.ParseError, ValueError, LookupError):
        raise _unknown('invalid_data_protection') from None
    if restricted:
        raise GXWProtectionError('GXW_PROJECT_PROTECTED', user_manage=False, restricted_permission_count=restricted)


def _block_password_stream(outer, nested):
    from .project_metadata import project_stream_mapping
    try:
        stream = project_stream_mapping(outer)[_BPW] if 'projectdatalist.xml' in outer else _BPW
        if stream != _BPW and _BPW in nested:
            raise ValueError
        return nested[stream]
    except (ValueError, LookupError):
        raise _unknown('unresolved_block_password_stream') from None


def _protected_blocks(raw):
    offset = 12
    try:
        magic, version, count = struct.unpack_from('<III', raw)
        if magic != 0xffffffff or version != 1:
            raise ValueError
        protected = 0
        for _ in range(count):
            f1, = struct.unpack_from('<I', raw, offset)
            offset += 4
            length = f1 & 0x7fffffff
            field_start = offset
            offset += length + 16  # opaque field and GUID
            f2, = struct.unpack_from('<I', raw, offset)
            if f1 & 0x80000000 or length > 1 or f2 & 0x80000000:
                protected += 1
            elif length != 1 or raw[field_start] != 0:
                raise ValueError
            offset += 4 + (f2 & 0x7fffffff) + 16  # opaque name and SYSTEMTIME
        if offset != len(raw):
            raise ValueError
    except (ValueError, struct.error):
        raise _unknown('invalid_block_password_records') from None
    return protected


def inspect_gxw_protection(outer: Mapping[str, bytes], nested: Mapping[str, bytes]) -> dict:
    """Return safe counts for a readable file or raise a classified denial."""
    _project_permissions(outer)
    protected = _protected_blocks(_block_password_stream(outer, nested))
    details = dict(user_manage=False, restricted_permission_count=0, protected_block_count=protected)
    if protected:
        raise GXWProtectionError('GXW_BLOCK_PASSWORD_PROTECTED', **details)
    return details


def assert_gxw_unprotected(outer: Mapping[str, bytes], nested: Mapping[str, bytes]) -> None:
    inspect_gxw_protection(outer, nested)


def check_project_access(source: str | Path | bytes) -> bytes:
    """Return the checked snapshot so later reads need not reopen a mutable path."""
    try:
        raw = source if isinstance(source, bytes) else Path(source).expanduser().read_bytes()
        open_unprotected_hdb(CompoundFile(raw))
        return raw
    except GXWProtectionError:
        raise
    except (OSError, ValueError, struct.error, IndexError):
        raise _unknown("unreadable_project") from None


class _Streams(Mapping):
    """Read individual CFB streams lazily for readers that preserve opaque allocations."""
    def __init__(self, cfb):
        self.cfb = cfb

    def __getitem__(self, name):
        entry = self.cfb.get_stream_entry(name)
        raw = self.cfb.read_entry(entry)
        if len(raw) != entry.stream_size:
            raise GXWFormatError('incomplete CFB stream')
        return raw

    def __contains__(self, name):
        return bool(self.cfb.find_streams(name))

    def __iter__(self):
        return (entry.name for entry in self.cfb.iter_streams())

    def __len__(self):
        return sum(1 for _ in self.cfb.iter_streams())


def open_unprotected_hdb(outer: CompoundFile | Mapping[str, bytes]) -> CompoundFile:
    """Check just the protection streams when the caller needs the physical CFB."""
    source = None
    if isinstance(outer, CompoundFile):
        source = outer.source
        outer = _Streams(outer)
    try:
        nested = CompoundFile(outer['_hdb'], source=source)
    except (KeyError, GXWFormatError, struct.error, IndexError):
        raise _unknown('unreadable_hdb') from None
    assert_gxw_unprotected(outer, _Streams(nested))
    return nested
