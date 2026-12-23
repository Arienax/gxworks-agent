# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read and save Windows compatibility metadata for GX Works installations."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from shared.paths import bundled_executable, cached_executable
from storage.session import SessionStore
from storage.user_data import user_data_dir
from .workspace_adapter import HEADLESS_REASON

_PROFILE_NAME = 'gxworks2-native-profile.json'
_ABI_SCHEMA = 2
_CHECKER_NAME = 'PlcAi.NativeCompatibility.exe'
_RETIRED = (
    'project_read', 'project_write', 'project_create', 'native_compile', 'native_save',
    'basic_diagnostics', 'advanced_diagnostics', 'assignments', 'locations', 'references',
    'sfc_graph', 'sfc_check_input', 'tasks',
)
_LIVE_REASON = 'GX Works2 process-memory editing is retired. Use offline GXW, official CSV or visible GUI compilation.'


def _profile_path():
    return user_data_dir() / _PROFILE_NAME


def _explicit_executables(installation):
    path = Path(installation).expanduser()
    if not path.is_absolute():
        raise ValueError('Specify an absolute GX Works installation path.')
    if path.name.casefold() in ('gd2.exe', 'gxw3.exe'):
        return (path.resolve(), None) if path.name.casefold() == 'gd2.exe' else (None, path.resolve())
    candidates = [(path / exe, path / subdir / exe)
                  for subdir, exe in (('GPPW2', 'GD2.exe'), ('GPPW3', 'GXW3.exe'))]
    return tuple(next((candidate.resolve() for candidate in group if candidate.is_file()), None)
                 for group in candidates)


def _checker(executable):
    return Path(executable or bundled_executable('compatibility-inventory', _CHECKER_NAME)
                or cached_executable('compatibility-inventory/v2', _CHECKER_NAME)).expanduser().resolve()


def _inspect(checker, gx2, gx3):
    args = [str(checker)]
    for option, selected in (('--inspect-gxworks2', gx2), ('--inspect-gxworks3', gx3)):
        if selected is not None:
            args.extend((option, str(selected)))
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8',
                            timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError(f'Compatibility checker exited with {result.returncode}. {result.stderr.strip()[:600]}')
    try:
        report = json.loads(result.stdout.lstrip('\ufeff'))
        if (not isinstance(report, dict) or report.get('schema_version') != _ABI_SCHEMA
                or any(report.get(key) is not None and not isinstance(report[key], dict)
                       for key in ('gxworks2', 'gxworks3'))
                or not isinstance(report.get('mx_component'), list)
                or any(not isinstance(item, dict) for item in report['mx_component'])):
            raise ValueError('Unsupported compatibility report.')
    except ValueError as error:
        raise ValueError('Compatibility checker returned an invalid report.') from error
    return report


def _capabilities(report):
    def supported(ok, reason):
        return {'status': 'available' if ok else 'unavailable', 'reason': None if ok else reason}

    gx2, gx3 = (report.get(name) or {} for name in ('gxworks2', 'gxworks3'))
    mx = {item.get('prog_id') for item in report['mx_component'] if item.get('available') is True}
    gx2_x86 = (gx2.get('executable') or {}).get('architecture') == 'x86'
    gx3_x86 = (gx3.get('executable') or {}).get('architecture') == 'x86'
    return {
        **{name: {'status': 'unsupported', 'reason': HEADLESS_REASON} for name in _RETIRED},
        **{name: {'status': 'unsupported', 'reason': _LIVE_REASON}
           for name in ('live_active_document', 'live_labels')},
        'gxw2_gui_compile': supported(gx2_x86, 'GX Works2 x86 is unavailable.'),
        'gxw3_com': supported(gx3_x86 and (gx3.get('typelib') or {}).get('available') is True,
                            'GX Works3 x86 and matching COM/TypeLib registration are required.'),
        'mx_simulator2': supported('ActProgType.ActProgType' in mx, 'The x86 MX Component ActProgType registration is unavailable.'),
        'mx_hardware_read': supported('ActUtlType.ActUtlType' in mx, 'The x86 MX Component ActUtlType registration is unavailable.'),
    }


def inspect_native_environment(installation=None, *, executable=None, include_metadata=False, finder=None):
    from .finder import GXWorks2Finder
    from gxworks3.finder import find_gxworks3

    if installation is not None:
        gx2, gx3 = _explicit_executables(installation)
    elif os.name == 'nt':
        gx2 = (finder or GXWorks2Finder()).find_executable(sessions=(), remember=False)
        selected = find_gxworks3()
        gx3 = selected.executable if selected else None
    else:
        gx2, gx3 = None, None
    report = {'schema_version': _ABI_SCHEMA, 'gxworks2': None, 'gxworks3': None, 'mx_component': []}
    checker = _checker(executable)
    if os.name == 'nt' and checker.is_file():
        try:
            report = _inspect(checker, gx2, gx3)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            report['reason'] = str(error)
    else:
        report['reason'] = ('The native compatibility checker is unavailable.' if os.name == 'nt'
                            else 'Windows is required for vendor installation checks.')
    gx2_report = report.get('gxworks2') or {}
    observed = any((report.get(name) or {}).get('status') == 'inspected' for name in ('gxworks2', 'gxworks3'))
    report.update(status='inspected' if observed else 'unavailable',
                  installation_root=gx2_report.get('installation_root'),
                  executable=gx2_report.get('executable'),
                  installed_ui_codepages=gx2_report.get('installed_ui_codepages', []))
    if not observed:
        report.setdefault('reason', 'No GX Works installation was found.')
    from application.native_providers import build_default_registry

    report['capabilities'] = _capabilities(report)
    summary = build_default_registry(report).summary()
    report['capabilities'].update(summary['capabilities'])
    report['providers'] = summary['providers']
    return report


def configure_native_environment(installation=None, *, verify_project=None, executable=None):
    report = inspect_native_environment(installation, executable=executable)
    if verify_project is not None:
        report['verification'] = {'status': 'unsupported', 'reason': HEADLESS_REASON}
    if report['status'] == 'inspected':
        path = _profile_path()
        gx2 = (report.get('gxworks2') or {}).get('executable') or {}
        gx3 = (report.get('gxworks3') or {}).get('executable') or {}
        previous_gx2 = None
        if gx2.get('path') is None:
            from .finder import GXWorks2Finder
            previous_gx2 = GXWorks2Finder._cached_executable(path)
        SessionStore._write_json(path, {
            'schema_version': _ABI_SCHEMA,
            'gx_works2_executable': gx2.get('path') or (str(previous_gx2) if previous_gx2 else None),
            'gx_works3_executable': gx3.get('path'),
            'compatibility': report,
        })
        report['local_profile'] = {'status': 'saved', 'path': str(path)}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('inspect_native_environment', help='Read GX Works installation compatibility metadata.')
    configure = commands.add_parser('configure_native_environment', help='Save the per-user compatibility report.')
    for command in (inspect, configure):
        command.add_argument('--installation', help='Absolute installation root or path to GD2.exe/GXW3.exe.')
        command.add_argument('--adapter', help='Path to the compatibility checker.')
    inspect.add_argument('--include-metadata', action='store_true', help='Retained option for compatibility.')
    configure.add_argument('--verify-project', help='Retained option. Headless project verification is unsupported.')
    args = parser.parse_args(argv)
    try:
        if args.command == 'inspect_native_environment':
            report = inspect_native_environment(args.installation, executable=args.adapter, include_metadata=args.include_metadata)
        else:
            report = configure_native_environment(args.installation, executable=args.adapter, verify_project=args.verify_project)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return int(report['status'] == 'unavailable' or args.command == 'configure_native_environment'
               and args.verify_project is not None)


if __name__ == '__main__':
    raise SystemExit(main())
