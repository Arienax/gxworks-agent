# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Protection decisions use only current metadata from in-memory native projects."""
import io
import json
import lzma
import os
from pathlib import Path
import struct
from zipfile import ZipFile

import pytest

from gxw.container import CompoundFile
from gxw.container_writer import _write_directory_stream_size, replace_project_stream, validate_cfb_streams
from gxw.experiment import compare_projects
from gxw.integrity import GXWIntegrityError, inspect_project_integrity, read_project_hdb
from gxw.library_transfer import library_inventory
from gxw.lossless import inspect_project
from gxw.object_model import default_baseline
from gxw.offline_project import read_offline_project
from gxw.project_metadata import project_stream_mapping
from gxw.project_resolver import GXWProjectResolver
from gxw.protection import GXWProtectionError, inspect_gxw_protection
from gxw.template_data import template_bytes


def test_native_gxw_block_password_pair():
    from gxw.protection import open_unprotected_hdb

    directory = os.environ.get("GXWORKS_PROTECTION_SAMPLE_DIR")
    if not directory:
        pytest.skip("Set GXWORKS_PROTECTION_SAMPLE_DIR to the local block-password samples")
    root = Path(directory)
    open_unprotected_hdb(CompoundFile((root / "control.gxw").read_bytes()))
    source = root / "program.gxw"
    raw = source.read_bytes()
    with pytest.raises(GXWProtectionError) as rejected:
        read_offline_project(raw)
    assert rejected.value.code == "GXW_BLOCK_PASSWORD_PROTECTED"
    assert rejected.value.details["protected_block_count"] == 1
    assert source.read_bytes() == raw


@pytest.fixture(scope='module')
def streams():
    outer = validate_cfb_streams(default_baseline())
    nested = validate_cfb_streams(outer['_hdb'])
    return outer, nested, project_stream_mapping(outer)['BlockPassword.bpw']


def record(f1=1, f2=1):
    return (struct.pack('<I', f1) + bytes(f1 & 0x7fffffff) + bytes(16)
            + struct.pack('<I', f2) + bytes(f2 & 0x7fffffff) + bytes(16))


def bpw(*records):
    return struct.pack('<III', 0xffffffff, 1, len(records)) + b''.join(records)


def test_unprotected_project_and_all_shipped_cpu_templates(streams):
    outer, nested, _ = streams
    assert inspect_gxw_protection(outer, nested) == dict(user_manage=False, restricted_permission_count=0,
                                                       protected_block_count=0)
    for language in ('fbd', 'ladder'):
        with ZipFile(io.BytesIO(lzma.decompress(template_bytes(f'blank-{language}-projects.zip.xz')))) as archive:
            for row in json.loads(archive.read('manifest.json'))['models']:
                assert read_project_hdb(validate_cfb_streams(archive.read(row['file']))).payloads


@pytest.mark.parametrize('field', ['bUserManage', 'bDataView', 'bDataEdit', 'bDataSave',
                                   'bListViewPermission', 'bReadPermission', 'bWritePermission'])
def test_project_protection(streams, field):
    outer, nested, _ = streams
    project = field == 'bUserManage'
    name = 'projectlist.xml' if project else 'dataprotection.xml'
    original, restricted = (('false', 'true') if project else ('true', 'false'))
    tag = f'<{field}>{{}}</{field}>'
    xml = outer[name].replace(tag.format(original).encode(), tag.format(restricted).encode(), 1)
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection({**outer, name: xml}, nested)
    assert rejected.value.code == 'GXW_PROJECT_PROTECTED'
    assert rejected.value.details['user_manage'] is project
    if not project:
        assert rejected.value.details['restricted_permission_count'] == 1


@pytest.mark.parametrize('name', ['projectlist.xml', 'dataprotection.xml'])
@pytest.mark.parametrize('damage', ['missing', 'malformed', 'empty_dataset', 'invalid_bool', 'duplicate_field'])
def test_unknown_xml_never_exposes_diagnostics_from_input(streams, name, damage):
    outer, nested, _ = streams
    outer = dict(outer)
    field = 'bUserManage' if name == 'projectlist.xml' else 'bReadPermission'
    tag = f'<{field}>'.encode()
    if damage == 'missing':
        del outer[name]
    elif damage == 'malformed':
        outer[name] = b'<private-text'
    elif damage == 'empty_dataset':
        outer[name] = b'<DSPROJECT/>' if name == 'projectlist.xml' else b'<DSPROJECTDATAPROTECTION/>'
    elif damage == 'invalid_bool':
        outer[name] = outer[name].replace(tag, tag + b'private-text', 1)
    else:
        outer[name] = outer[name].replace(tag, f'<{field}>true</{field}>'.encode() + tag, 1)
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection(outer, nested)
    assert rejected.value.code == 'GXW_PROTECTION_UNKNOWN'
    assert set(rejected.value.details) == {'reason'}
    assert 'private-text' not in str(rejected.value) + str(rejected.value.details)


@pytest.mark.parametrize('f1,f2', [(0x80000001, 1), (2, 1), (1, 0x80000002)])
def test_block_flags_in_later_records(streams, f1, f2):
    outer, nested, physical = streams
    data = bpw(record(), record(f1, f2), record(f1, f2))
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection(outer, {**nested, physical: data})
    assert rejected.value.code == 'GXW_BLOCK_PASSWORD_PROTECTED'
    assert rejected.value.details == dict(user_manage=False, restricted_permission_count=0, protected_block_count=2)


@pytest.mark.parametrize('data', [None, b'', bpw(record())[:8], bytes(4) + bpw()[4:],
                                  bpw()[:4] + struct.pack('<II', 2, 0), bpw() + b'x',
                                  bpw(record(), record())[:-1], bpw(record())[:36],
                                  bpw(record())[:16] + b'X' + bpw(record())[17:],
                                  bpw(record(2)) + b'x', bpw(record())[:12] + bytes.fromhex('ffffff7f')])
def test_unknown_block_layout(streams, data):
    outer, nested, physical = streams
    changed = dict(nested)
    if data is None:
        del changed[physical]
    else:
        changed[physical] = data
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection(outer, changed)
    assert rejected.value.code == 'GXW_PROTECTION_UNKNOWN'
    assert set(rejected.value.details) == {'reason'}


def test_explicit_name_cannot_shadow_the_mapped_stream(streams):
    outer, nested, physical = streams
    changed = {**nested, 'BlockPassword.bpw': bpw(), physical: bpw(record(2))}
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection(outer, changed)
    assert rejected.value.code == 'GXW_PROTECTION_UNKNOWN'


def test_missing_directory_binding_cannot_be_replaced_by_a_named_stream(streams):
    outer, nested, _ = streams
    directory = outer['projectdatalist.xml'].replace(b'BlockPassword.bpw', b'missing')
    with pytest.raises(GXWProtectionError) as rejected:
        inspect_gxw_protection({**outer, 'projectdatalist.xml': directory}, {**nested, 'BlockPassword.bpw': bpw()})
    assert rejected.value.code == 'GXW_PROTECTION_UNKNOWN'


def test_unreadable_outer_protection_allocation_is_a_classified_denial():
    raw = bytearray(default_baseline())
    cfb = CompoundFile(raw)
    entry = cfb.get_stream_entry('projectlist.xml')
    _write_directory_stream_size(raw, cfb=cfb, entry_index=entry.index, stream_size=0xffffffff)
    with pytest.raises(GXWProtectionError) as rejected:
        read_offline_project(raw, allow_unverified=True)
    assert rejected.value.code == 'GXW_PROTECTION_UNKNOWN'


def test_fallback_skips_only_integrity_and_never_parses_protected_sources(streams, monkeypatch):
    from gxw import offline_project
    outer, _, physical = streams
    raw = replace_project_stream(default_baseline(), 'Project.gd2', b'unknown envelope')[0]
    assert read_offline_project(raw, allow_unverified=True).context
    assert library_inventory(raw) == library_inventory(default_baseline())
    with pytest.raises(GXWIntegrityError):
        read_offline_project(raw)

    inner = replace_project_stream(outer['_hdb'], physical, bpw(record(2)))[0]
    raw = replace_project_stream(raw, '_hdb', inner)[0]
    monkeypatch.setattr(offline_project, 'read_project_text_context', lambda *_: pytest.fail('parsed project content'))
    for reader in (read_offline_project, lambda data: read_offline_project(data, allow_unverified=True),
                   lambda data: inspect_project_integrity(validate_cfb_streams(data)),
                   lambda data: GXWProjectResolver(CompoundFile(data)), library_inventory, inspect_project,
                   lambda data: compare_projects(data, data)):
        with pytest.raises(GXWProtectionError) as rejected:
            reader(raw)
        assert rejected.value.code == 'GXW_BLOCK_PASSWORD_PROTECTED'
