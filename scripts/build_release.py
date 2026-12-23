# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Build lean MCP and combined Web/MCP (Full) Windows distributions."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from runtime_knowledge_resources import (
    assert_public_knowledge_paths, runtime_instruction_data, runtime_knowledge_data, stage_original_cases,
)
from release_notices import stage as stage_notices
from export_open_source import TEMPLATE_NAMES, safe_template_json, safe_native_encoding


ROOT = Path(__file__).resolve().parents[1]
# The collector validates owner manifests through the runtime reader before freeze.
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
from knowledge.mode import runtime_corpus_label
from shared.project_info import PROJECT_VERSION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resource-root', type=Path,
                        help='External resource root required by full_facts; defaults to the source checkout for references_only')
    parser.add_argument('--knowledge-profile', choices=('references_only', 'full_facts'), default='references_only')
    parser.add_argument('--component', choices=('full', 'web', 'mcp', 'both'), default='both',
                        help='web is a compatibility alias for full; both builds mcp and full')
    parser.add_argument('--skip-frontend', action='store_true')
    parser.add_argument('--dsh-source', type=Path,
                        help='DSH SDK source or prebuilt runtime root (also GXWORKS_DSH_SOURCE); required for Full')
    parser.add_argument('--version', default=PROJECT_VERSION, type=str.strip)
    args = parser.parse_args()
    if not args.version:
        parser.error('--version must not be empty')
    if args.knowledge_profile == 'full_facts' and args.resource_root is None:
        parser.error('--resource-root is required with --knowledge-profile full_facts')
    output = args.output.resolve()
    if output == ROOT or output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        parser.error('use a separate build directory outside the source checkout')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='validation-', dir=output) as cache:
        previous_cache = os.environ.get('GX_RELEASE_VALIDATION_CACHE')
        os.environ['GX_RELEASE_VALIDATION_CACHE'] = cache
        try:
            return _build(args, output, parser)
        finally:
            if previous_cache is None:
                os.environ.pop('GX_RELEASE_VALIDATION_CACHE', None)
            else:
                os.environ['GX_RELEASE_VALIDATION_CACHE'] = previous_cache


def _build(args, output, parser):
    logs = output / 'logs'
    logs.mkdir(exist_ok=True)

    def run(label, command, *, env=None, cwd=ROOT):
        print(label, flush=True)
        with (logs / (label + '.log')).open('wb') as stream:
            result = subprocess.run(command, cwd=cwd, env={**(env or os.environ), 'PYTHONIOENCODING': 'utf-8'},
                                    stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            output_text = (logs / (label + '.log')).read_text(encoding='utf-8', errors='replace')[-5000:]
            print(output_text.encode(sys.stdout.encoding or 'utf-8', errors='backslashreplace')
                  .decode(sys.stdout.encoding or 'utf-8'))
            raise SystemExit(label + ' failed; inspect the build log')

    if not args.skip_frontend:
        npm = shutil.which('npm.cmd')
        if not npm:
            parser.error('Node.js/npm is required to build the frontend')
        run('frontend-install', [npm, 'ci'], cwd=ROOT / 'web')
        run('frontend-build', [npm, 'run', 'build'], cwd=ROOT / 'web')
    resource_root = (args.resource_root or ROOT).resolve()
    profile = args.knowledge_profile
    inputs = output / 'inputs'
    if inputs.exists() and any(inputs.iterdir()):
        raise ValueError('Use a fresh build output: staged runtime inputs already exist')
    encoding_source = ROOT / 'resources/instructions/mitsubishi/fx3u_step_widths.json'
    resource_options = dict(profile=profile, native_encoding_source=encoding_source, public_root=ROOT)
    selected = runtime_knowledge_data(resource_root, **resource_options)
    selected += runtime_instruction_data(resource_root, **resource_options)
    if profile == 'references_only':
        assert_public_knowledge_paths(Path(destination) / Path(source).name for source, destination in selected)
    staged = {}
    for source_name, destination in selected:
        source = Path(source_name)
        relative = Path(destination) / source.name
        if relative.parts[0] not in {'resources', 'skills'}:
            relative = Path('resources') / relative
        previous = staged.get(relative)
        if previous is not None:
            if previous != source:
                raise ValueError('Conflicting runtime staging destination: ' + str(relative))
            continue
        staged[relative] = source
        target = inputs / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source == encoding_source:
            target.write_bytes(safe_native_encoding(source))
        else:
            shutil.copyfile(source, target)
    for name in sorted(TEMPLATE_NAMES):
        source = ROOT / 'src/gxw/templates' / name
        target = inputs / 'gxw/templates' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == '.json':
            target.write_bytes(safe_template_json(source))
        else:
            shutil.copyfile(source, target)
    if profile == 'full_facts':
        stage_original_cases(inputs / 'resources/knowledge/runtime/original_cases.json')
    runtime_knowledge_data(inputs, profile=profile)
    if args.component != 'mcp':
        from stage_dsh_runtime import stage_dsh_runtime
        stage_dsh_runtime(inputs / 'dsh-runtime', source=args.dsh_source)
    if profile == 'full_facts':
        run('compile-instruction-catalog', [sys.executable, '-m', 'plc.instruction_catalog_store',
                                           str(inputs / 'resources/instructions/mitsubishi'), '--include-family-knowledge'],
            env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')})
    helpers = output / 'helpers'
    for label, script, directory in (
        ('hardware-helper', 'build_hardware_reader.ps1', 'hardware-reader'),
        ('simulator-helper', 'build_simulator_gateway.ps1', 'simulator-gateway'),
        ('compatibility-helper', 'build_compatibility_inventory.ps1', 'compatibility-inventory'),
        ('gxworks3-helper', 'build_gxworks3_adapter.ps1', 'gxworks3-adapter'),
    ):
        run(label, ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                    '-File', str(ROOT / 'tools' / script), '-OutputDirectory', str(helpers / directory)])
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    components = ('mcp', 'full') if args.component == 'both' else (
        'full' if args.component == 'web' else args.component,)
    artifacts = output / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    for component in components:
        env = os.environ.copy()
        env['PYTHONPATH'] = str(ROOT / 'src') + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        env.update(GX_RELEASE_COMPONENT=component, GX_RELEASE_RESOURCES=str(inputs), GX_RELEASE_HELPERS=str(helpers),
                   GX_RELEASE_KNOWLEDGE_PROFILE=profile)
        run('freeze-' + component, [sys.executable, '-m', 'PyInstaller', '--noconfirm',
            '--distpath', str(output / 'dist'), '--workpath', str(output / 'work' / component),
            str(ROOT / 'packaging/pyinstaller/release.spec')], env=env)
        name = 'GXWorks-Agent-' + ('Full' if component == 'full' else 'MCP')
        package = output / 'dist' / name
        if component == 'full':
            run('build-web-launcher', [sys.executable, str(ROOT / 'scripts/build_web_launcher.py'),
                                       str(package / 'GXWorks-Agent-Launcher.exe')])
        stage_notices(package, component, profile=profile, source_commit=commit)
        (package / 'release.json').write_text(json.dumps({'version': args.version,
            'source_commit': commit, 'component': component, 'license': 'AGPL-3.0-only',
            'entrypoints': ['gxworks-agent-mcp.exe'] + (['GXWorks-Agent-Web.exe', 'GXWorks-Agent-Launcher.exe'] if component == 'full' else []),
            'runtime_corpus': runtime_corpus_label(profile),
            **({'generation_runtime': 'bundled-dsh'} if component == 'full' else {})}, indent=2) + '\n', encoding='utf-8')
        run('smoke-' + component, [sys.executable, str(ROOT / 'scripts/release_smoke.py'), component, str(package)])
        archive = artifacts / (name + '-windows-x64.zip')
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for path in sorted(package.rglob('*')):
                if path.is_file():
                    bundle.write(path, name + '/' + path.relative_to(package).as_posix())
        with tempfile.TemporaryDirectory(prefix='extracted-', dir=output) as directory:
            with zipfile.ZipFile(archive) as bundle:
                if bundle.testzip() is not None:
                    raise RuntimeError('Corrupt release archive: ' + str(archive))
                bundle.extractall(directory)
            run('smoke-extracted-' + component, [sys.executable, str(ROOT / 'scripts/release_smoke.py'),
                component, str(Path(directory) / name)])
        print(str(archive), flush=True)
    print('Executable packages built and checked', flush=True)


if __name__ == '__main__':
    main()
