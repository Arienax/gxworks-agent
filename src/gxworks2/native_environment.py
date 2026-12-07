# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Discover and configure the local GX Works2 native runtime."""

from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from storage.session import SessionStore
from storage.user_data import user_data_dir


_PROFILE_NAME = 'gxworks2-native-profile.json'
_ABI_SCHEMA = 1
_PUBLIC_WORKSPACE = (
    'DZDataNavigatorServer.dll', 'DZDataABS_Workspace.dll', 'DZDataABS_Inside.dll',
    'DZCommABS.dll', 'DZCommABS_Inside.dll', 'DZDataABS_ProjectOperation.dll',
)
_PRIVATE_VALIDATION = (
    'DZDataABS_Workspace.dll', 'DZDataABS_CompilerAdapter.dll', 'DZDataABS_Compiler_IEC.dll',
    'DZDataABS_SICConverter_IEC.dll', 'ECCompiler_IEC.dll',
)
_PRIVATE_SFC = (
    'DZDataABS_Workspace.dll', 'DZDataABS_CompilerAdapter.dll', 'DZDataABS_Compiler.dll', 'DZDataABS_SICConverter.dll',
)
_CAPABILITIES = (
    'project_read', 'project_write', 'project_create', 'native_compile', 'native_save',
    'basic_diagnostics', 'advanced_diagnostics', 'assignments', 'locations', 'references',
    'sfc_graph', 'sfc_check_input', 'tasks', 'live_active_document', 'live_labels',
)
_READER_EXPORTS = frozenset({'ObjectNew', 'ObjectDelete', 'Open', 'Close', 'ChangePToILcode', 'GetStepSize'})


def _profile_path():
    return user_data_dir() / _PROFILE_NAME


def _read_profile():
    try:
        profile = json.loads(_profile_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return profile if isinstance(profile, dict) and profile.get('schema_version') == _ABI_SCHEMA else {}


def _selected_executable(installation, finder):
    if installation is None:
        return finder.find_executable(remember=False)
    path = Path(installation).expanduser()
    if not path.is_absolute():
        raise ValueError('Specify an absolute GX Works2 installation path.')
    candidates = (path,) if path.name.casefold() == 'gd2.exe' else (path / 'GPPW2/GD2.exe', path / 'GD2.exe')
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise ValueError('GD2.exe was not found in the selected installation.')


def _identity(inventory):
    def file_identity(row):
        return {key: row[key] for key in ('path', 'file_version', 'sha256')} if row else None

    return {
        'executable': file_identity(inventory['executable']),
        'modules': {name: file_identity(row) for name, row in inventory['modules'].items()},
        'live_modules': {name: file_identity(row) for name, row in inventory['live_modules'].items()},
        'com': {row['clsid']: {'registered_path': row['registered_path'], 'loaded': file_identity(row['loaded_module'])}
                for row in inventory['com_activations']},
    }


def _capabilities(inventory):
    modules = inventory['modules']
    activations = {row['name']: row for row in inventory['com_activations']}

    def has_contract(name):
        return (modules.get(name) or {}).get('public_profile') is True

    def bound(name, module):
        row = activations.get(name, {})
        loaded = row.get('loaded_path')
        registered = row.get('registered_path')
        selected = (modules.get(module) or {}).get('path')
        return bool(loaded and registered and selected and
                    os.path.normcase(loaded) == os.path.normcase(registered) == os.path.normcase(selected) and
                    row['hresult'] == 0 and not row.get('contract_error') and
                    all(item['hresult'] == 0 and not item.get('contract_error') for item in row['interfaces']))

    workspace = all(map(has_contract, _PUBLIC_WORKSPACE)) and all((
        bound('navigator', 'DZDataNavigatorServer.dll'), bound('workspace', 'DZDataABS_Workspace.dll'),
        bound('communication', 'DZCommABS.dll'), bound('project_operation', 'DZDataABS_ProjectOperation.dll'),
    ))
    compiler = (workspace and bound('compiler_adapter', 'DZDataABS_CompilerAdapter.dll')
                and (inventory.get('public_report_transport') or {}).get('transfer_stride') in (100, 104))
    factory = workspace and bound('cpu_catalog', 'DZDataNavigatorServer.dll')
    advanced = compiler and _private_receipt_current(inventory)
    graph = workspace and bound('code_generator', 'DZDataABS_CodeGenerator.dll')
    live_anchors = inventory.get('live_anchors') or {}
    live = bool(live_anchors) and all(row.get('rvas') for row in live_anchors.values())

    def capability(ok, reason, *, missing='unverified', depends=()):
        return {'status': 'supported' if ok else missing, 'reason': None if ok else reason,
                'requires': list(depends)}

    workspace_reason = 'Selected x86 COM classes or required public layouts could not be verified.'
    compile_reason = 'The compiler adapter or its public report layout could not be verified.'
    compiler_features = (activations.get('compiler_adapter') or {}).get('compiler_features', {})
    private_error = ((activations.get('compiler_adapter') or {}).get('private_anchor_error')
                     or (inventory.get('structured_envelope') or {}).get('error')
                     or 'Run configure_native_environment with a verification project.')
    return {
        **{name: capability(workspace, workspace_reason, depends=_PUBLIC_WORKSPACE)
           for name in ('project_read', 'project_write', 'native_save', 'tasks')},
        'project_create': capability(factory, 'The selected CPU catalog COM class could not be verified.',
                                     depends=_PUBLIC_WORKSPACE),
        **{name: capability(compiler, compile_reason, depends=('project_read', 'DZDataABS_CompilerAdapter.dll'))
           for name in ('native_compile', 'basic_diagnostics')},
        **{name: capability(compiler and compiler_features.get(name, {}).get('supported') is True,
                            compiler_features.get(name, {}).get('error', compile_reason),
                            depends=('native_compile',))
           for name in ('assignments', 'locations', 'references')},
        'advanced_diagnostics': capability(advanced, private_error,
                                           missing='degraded' if compiler else 'unavailable', depends=_PRIVATE_VALIDATION),
        'sfc_check_input': capability(compiler and _private_receipt_current(inventory, sfc=True),
                                      'Run configure_native_environment with a compiled standalone SFC project.',
                                      missing='degraded' if compiler else 'unavailable', depends=_PRIVATE_SFC),
        'sfc_graph': capability(graph, 'The public SFC converter COM contract could not be verified.',
                                missing='unavailable', depends=('DZDataABS_Workspace.dll', 'DZDataABS_CodeGenerator.dll')),
        'live_active_document': capability(live, next((row['error'] for row in live_anchors.values() if 'error' in row),
                                                       'The editor anchors could not be verified.'),
                                          missing='unavailable', depends=tuple(live_anchors)),
        'live_labels': capability(inventory.get('spread_control_supported') is True,
                                  'The installed Spread control layout could not be verified.',
                                  missing='unavailable', depends=('fpSPRU70.OCX',)),
    }


def _private_binding(inventory, *, sfc=False):
    compiler = next((row for row in inventory['com_activations'] if row['name'] == 'compiler_adapter'), {})
    adapter_rvas = compiler.get('private_anchors')
    envelope = {} if sfc else (inventory.get('structured_envelope') or {}).get('rvas')
    required = _PRIVATE_SFC if sfc else _PRIVATE_VALIDATION
    modules = {name: (inventory['modules'].get(name) or {}).get('sha256') for name in required}
    if adapter_rvas and (sfc or envelope) and all(modules.values()):
        return {'schema_version': 2, 'installation': inventory['installation_root'],
                'modules': modules, 'rvas': {**adapter_rvas, **envelope}}
    return None


def _record_authenticated(record):
    return (isinstance(record, dict) and isinstance(record.get('binding'), dict)
            and isinstance(record.get('checks'), dict)
            and _unseal_receipt(record.get('receipt')) == {**record['binding'], 'checks': record['checks']})


def _private_receipt_current(inventory, *, sfc=False):
    name = 'sfc_verification' if sfc else 'private_verification'
    record = (inventory.get('local_profile') or {}).get(name)
    binding = _private_binding(inventory, sfc=sfc)
    return bool(binding and _record_authenticated(record) and record['binding'] == binding)


def _seal_record(binding, checks):
    encrypted = _dpapi(json.dumps({**binding, 'checks': checks}).encode(), protect=True)
    return {'binding': binding, 'checks': checks, 'receipt': base64.b64encode(encrypted).decode('ascii')}


def _dpapi(value, *, protect):
    class Blob(ctypes.Structure):
        _fields_ = [('count', ctypes.c_uint32), ('data', ctypes.c_void_p)]

    payload = ctypes.create_string_buffer(value)
    entropy = ctypes.create_string_buffer(b'gxworks2-native-abi/v2')
    source = Blob(len(value), ctypes.addressof(payload))
    key = Blob(len(entropy) - 1, ctypes.addressof(entropy))
    output = Blob()
    api = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not api(ctypes.byref(source), None, ctypes.byref(key), None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.data, output.count)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def _unseal_receipt(receipt):
    if os.name != 'nt' or not isinstance(receipt, str):
        return None
    try:
        return json.loads(_dpapi(base64.b64decode(receipt, validate=True), protect=False))
    except (ValueError, OSError):
        return None


def _runtime_binding_environment(env, *, verification):
    abi_variables = ('GX_NATIVE_ABI_VERIFY', 'GX_NATIVE_ABI_RECEIPT', 'GX_NATIVE_ABI_SFC_RECEIPT')
    overrides = {}
    if verification:
        overrides['GX_NATIVE_ABI_VERIFY'] = '1'
    else:
        profile = _read_profile()
        for name, variable in (('private_verification', 'GX_NATIVE_ABI_RECEIPT'),
                               ('sfc_verification', 'GX_NATIVE_ABI_SFC_RECEIPT')):
            record = profile.get(name)
            if _record_authenticated(record):
                overrides[variable] = record['receipt']
    if env is None:
        env = os.environ
        if not overrides and not any(name in env for name in abi_variables):
            return None
    child_env = dict(env)
    for name in abi_variables:
        child_env.pop(name, None)
    child_env.update(overrides)
    return child_env


def _bindings(modules):
    bindings = {}
    for name, module in modules.items():
        if not module or module.get('inspection_error'):
            bindings[name] = {'public': 'unresolved', 'private': 'unresolved'}
            continue
        names = {export for row in module['exports'] for export in row['names']}
        typed = module['typelib']['hresult'] == 0 and module.get('public_profile')
        exported = module.get('export_profile', False) and _READER_EXPORTS <= names
        public = 'export' if exported else 'typelib' if typed else 'unresolved'
        bindings[name] = {'public': public, 'private': 'unresolved',
                          'export_count': len(module['exports']), 'type_count': len(module['typelib']['types'])}
    return bindings


def _describe_private_bindings(result):
    modules = result['bindings']
    for sfc in (False, True):
        if not _private_receipt_current(result, sfc=sfc):
            continue
        binding = _private_binding(result, sfc=sfc)
        for name in binding['modules']:
            modules[name]['private'] = 'verified-local-anchors'
        modules['DZDataABS_CompilerAdapter.dll']['resolved_rvas'] = {
            key: address for key, address in binding['rvas'].items() if key != 'ReadStructuredEnvelope'}
        if not sfc:
            modules['ECCompiler_IEC.dll']['resolved_rvas'] = {'ReadStructuredEnvelope': binding['rvas']['ReadStructuredEnvelope']}


def inspect_native_environment(installation=None, *, executable=None, include_metadata=False, finder=None):
    from .workspace_adapter import workspace_unsupported

    return {'schema_version': _ABI_SCHEMA, **workspace_unsupported()}


def configure_native_environment(installation=None, *, verify_project=None, executable=None):
    return inspect_native_environment(installation, executable=executable)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('inspect_native_environment', help='Inspect the local native installation.')
    configure = commands.add_parser('configure_native_environment', help='Write the per-user native adaptation profile.')
    for command in (inspect, configure):
        command.add_argument('--installation', help='Absolute install root or GD2.exe.')
        command.add_argument('--adapter', help='Path to the x86 native workspace adapter.')
    inspect.add_argument('--include-metadata', action='store_true', help='Include the PE export tables and TypeLib declarations.')
    configure.add_argument('--verify-project', help='Absolute path of an IEC or standalone SFC GXW to verify in an isolated workspace.')
    args = parser.parse_args(argv)
    try:
        if args.command == 'inspect_native_environment':
            report = inspect_native_environment(args.installation, executable=args.adapter, include_metadata=args.include_metadata)
        else:
            report = configure_native_environment(args.installation, executable=args.adapter, verify_project=args.verify_project)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return int(report['status'] == 'unavailable' or report.get('verification', {}).get('status') == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
