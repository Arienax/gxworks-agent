# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import json
import os
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace

import pytest

from gxworks2 import native_environment as env


def test_missing_installation_fails_closed(tmp_path):
    report = env.inspect_native_environment(tmp_path, executable=tmp_path / 'missing.exe')
    assert report['schema_version'] == 2
    assert report['status'] == 'unavailable'
    assert report['capabilities']['gxw2_gui_compile']['status'] == 'unavailable'
    assert report['capabilities']['gxw3_com']['status'] == 'unavailable'
    assert report['capabilities']['mx_simulator2']['status'] == 'unavailable'
    assert report['capabilities']['live_active_document']['status'] == 'unsupported'


def test_report_keeps_signatures_and_matches_registration(tmp_path, monkeypatch):
    gx2 = tmp_path / 'GPPW2' / 'GD2.exe'
    gx3 = tmp_path / 'GPPW3' / 'GXW3.exe'
    for exe in (gx2, gx3):
        exe.parent.mkdir()
        exe.touch()
    checker = tmp_path / 'checker.exe'
    checker.touch()
    signature = {'valid': True, 'status': 'valid', 'signer_subject': 'Vendor',
                 'issuer': 'Root', 'trust_status': '0x00000000'}
    product = {'architecture': 'x86', 'sha256': '0' * 64, 'signature': signature}
    report = {'schema_version': 2,
              'gxworks2': {'status': 'inspected', 'executable': {**product, 'path': str(gx2)},
                           'installed_ui_codepages': [932, 936]},
              'gxworks3': {'status': 'inspected', 'executable': {**product, 'path': str(gx3)},
                           'call_dll': product, 'typelib': {'available': True}},
              'mx_component': [{'prog_id': 'ActProgType.ActProgType', 'available': True},
                               {'prog_id': 'ActUtlType64.ActUtlType64', 'available': True}]}

    def run(args, **kwargs):
        assert args == [str(checker), '--inspect-gxworks2', str(gx2), '--inspect-gxworks3', str(gx3)]
        return SimpleNamespace(returncode=0, stdout=json.dumps(report), stderr='')

    profile = tmp_path / 'profile.json'
    monkeypatch.setattr(env.subprocess, 'run', run)
    monkeypatch.setattr(env, '_profile_path', lambda: profile)
    if os.name != 'nt':
        pytest.skip('native compatibility helper is Windows-only')
    result = env.configure_native_environment(tmp_path, executable=checker, verify_project='unused.gxw')
    assert result['installed_ui_codepages'] == [932, 936]
    assert result['gxworks3']['call_dll']['signature'] == signature
    assert result['capabilities']['gxw3_com']['status'] == 'available'
    assert result['providers']['registered_com'] == {'gxw3_com': result['capabilities']['gxw3_com']}
    assert result['capabilities']['gxw3_com']['provenance'] == 'vendor_registered_typelib'
    assert set(result['providers']['official_com_sdk']) == {'mx_simulator2', 'mx_hardware_read'}
    assert result['capabilities']['mx_simulator2']['status'] == 'available'
    assert result['capabilities']['mx_hardware_read']['status'] == 'unavailable'
    assert result['verification']['status'] == 'unsupported'
    saved = json.loads(profile.read_text(encoding='utf-8'))
    assert saved['schema_version'] == 2 and saved['gx_works2_executable'] == str(gx2)
    assert saved['compatibility']['gxworks2']['executable']['signature'] == signature
    assert saved['compatibility']['providers'] == result['providers']
    for field in ('private_anchors', 'live_anchors', 'structured_envelope', 'resolved_rvas'):
        assert field not in json.dumps(saved)


@pytest.mark.parametrize(('machine', 'architecture'), [(0x14c, 'x86'), (0x8664, 'x64'), (0, 'unknown')])
def test_checker_reports_minimal_pe_header_and_unsigned_file(tmp_path, machine, architecture):
    checker = env._checker(None)
    if os.name != 'nt' or not checker.is_file():
        pytest.skip('build the Windows compatibility inventory to run the PE-header check')
    gd2 = tmp_path / 'GD2.exe'
    header = bytearray(70)
    header[:2] = b'MZ'
    struct.pack_into('<I', header, 0x3c, 64)
    struct.pack_into('<4sH', header, 64, b'PE\0\0', machine)
    gd2.write_bytes(header)
    proc = subprocess.run([str(checker), '--inspect-gxworks2', str(gd2)],
                          check=True, capture_output=True, encoding='utf-8', timeout=10)
    report = json.loads(proc.stdout)
    assert report['schema_version'] == 2
    file = report['gxworks2']['executable']
    assert file['architecture'] == architecture and len(file['sha256']) == 64
    assert file['signature']['valid'] is False
    assert file['signature']['signer_subject'] is None and file['signature']['issuer'] is None
    assert {item['architecture'] for item in report['mx_component']} == {'x86', 'x64'}
