# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Stage project notices and installed dependency licenses for executable ZIPs."""
import importlib.metadata as metadata
import json
from pathlib import Path
import posixpath
import re
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = (
    'LICENSE', 'NOTICE', 'ADDITIONAL-TERMS.md', 'LICENSE-SCOPE.md', 'THIRD_PARTY_NOTICES.md',
    'docs/INTEROPERABILITY.md', 'docs/INTERFACE-PROVENANCE.md', 'docs/NATIVE-CAPABILITIES.md',
    'README.md', 'README.zh-CN.md', 'README.ja.md', 'CHANGELOG.md',
)


def _link_source_files(package: Path, document: Path, source_commit: str):
    """Keep local links where possible and point source-only files at the matching revision."""
    parent = document.parent.relative_to(package).as_posix()

    def replace(match):
        prefix, path = match.groups()
        relative = posixpath.normpath(posixpath.join(parent, path))
        if relative.startswith('../') or (package / relative).exists() or not (ROOT / relative).is_file():
            return match.group()
        if relative.startswith('resources/assets/'):
            return f'{prefix}https://raw.githubusercontent.com/Arienax/gxworks-agent/{source_commit}/{relative}'
        return f'{prefix}https://github.com/Arienax/gxworks-agent/blob/{source_commit}/{relative}'

    original = document.read_text(encoding='utf-8')
    # Match only local paths in Markdown links and HTML images, leaving fragments intact.
    updated = re.sub(r'(\]\(|src=")([\w.-][\w./-]*)(?=[#)"])', replace, original)
    if updated != original:
        document.write_text(updated, encoding='utf-8')


def _stage_frontend(output: Path):
    # Both packages ship browser assets, including the simulator in the MCP package.
    web = ROOT / 'web'
    lock = json.loads((web / 'package-lock.json').read_text(encoding='utf-8'))
    for path, spec in lock['packages'].items():
        if not path.startswith('node_modules/'):
            continue
        if '..' in Path(path).parts:
            raise ValueError(f'Invalid package path in web/package-lock.json: {path}')
        directory = web / path
        manifest = directory / 'package.json'
        required = not (spec.get('dev') or spec.get('optional'))
        if not manifest.is_file():
            if required:
                raise FileNotFoundError(f'Missing {manifest}. Run npm ci in web/ even with --skip-frontend.')
            continue
        info = json.loads(manifest.read_text(encoding='utf-8'))
        if info['version'] != spec['version']:
            raise ValueError(f'Unexpected version in {manifest}. Run npm ci in web/.')
        target = output / 'frontend' / directory.relative_to(web / 'node_modules')
        notices = [file for file in directory.iterdir()
                   if re.fullmatch(r'(?i)(licen[cs]e|copying|copyright(?:notice)?|notice)(-[\w-]+)?(\.(md|txt))?', file.name)
                   and file.is_file() and file.stat().st_size]
        if not notices and not required:
            continue
        target.mkdir(parents=True, exist_ok=True)
        if required and not any(file.name.lower().startswith(('licen', 'copying')) for file in notices):
            if (info['name'], info['version'], info.get('license')) != ('react-remove-scroll-bar', '2.3.8', 'MIT'):
                raise FileNotFoundError(f'Missing frontend license in {directory}')
            # The 2.3.8 tarball omits the upstream MIT text. Keep it verbatim from
            # https://github.com/theKashey/react-remove-scroll-bar/blob/8ca9ba5ea52de03308fe8ced94f7b159a44d28ff/LICENSE
            shutil.copyfile(ROOT / 'packaging/licenses/react-remove-scroll-bar-2.3.8.LICENSE', target / 'LICENSE')
        for file in notices:
            shutil.copyfile(file, target / file.name)


def stage(package: Path, component: str, *, profile: str = 'references_only', source_commit: str = 'main'):
    (package / 'docs').mkdir(exist_ok=True)
    for name in DOCUMENTS:
        shutil.copyfile(ROOT / name, package / name)
    if component == 'full':
        assets = package / 'resources/assets'
        assets.mkdir(parents=True, exist_ok=True)
        for source in sorted((ROOT / 'resources/assets').iterdir()):
            if source.suffix.lower() in {'.gif', '.png', '.jpg'}:
                shutil.copyfile(source, assets / source.name)
    output = package / 'THIRD_PARTY_LICENSES'
    output.mkdir(exist_ok=True)
    _stage_frontend(output)
    index = ['# Dependency notices', '',
             'These notices come from the build environment and may cover tools and optional dependencies.',
             'The lists do not establish which modules were bundled in this executable.', '',
             'Frontend notices are grouped by npm package under `frontend/`.', '',
             '## Python distributions in the build environment', '']
    seen = set()
    excluded = {'pillow', 'pymupdf', 'fitz'}
    if profile == 'references_only':
        excluded.add('numpy')
    for distribution in sorted(metadata.distributions(), key=lambda item: item.metadata['Name'].lower()):
        name = distribution.metadata['Name']
        if name.lower() in seen or name.lower() in excluded:
            continue
        seen.add(name.lower())
        folder = output / re.sub(r'[^A-Za-z0-9_.-]', '_', name)
        folder.mkdir(exist_ok=True)
        (folder / 'package.txt').write_text(name + ' ' + distribution.version + '\n', encoding='utf-8')
        for count, relative in enumerate(distribution.files or ()):
            if name.lower() == 'pypdfium2' and 'licenses' in relative.parts:
                source = Path(distribution.locate_file(relative))
                target = folder.joinpath(*relative.parts[relative.parts.index('licenses') + 1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                continue
            if not re.match(r'(?i)^(license|licence|copying|notice|authors)([._-].*|$)', relative.name):
                continue
            source = Path(distribution.locate_file(relative))
            if source.is_file() and source.suffix.lower() not in {'.py', '.pyc', '.pyd', '.dll'}:
                shutil.copyfile(source, folder / (str(count) + '-' + source.name))
        index.append('- ' + name + ' ' + distribution.version)
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_license.is_file():
        shutil.copyfile(python_license, output / 'Python-LICENSE.txt')
    (output / 'README.md').write_text('\n'.join(index) + '\n', encoding='utf-8')
    for name in DOCUMENTS:
        if name.endswith('.md'):
            _link_source_files(package, package / name, source_commit)
