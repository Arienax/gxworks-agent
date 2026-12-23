# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Ordinary PyInstaller distribution with reviewed resources and native helpers."""
import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata, get_package_paths, collect_submodules

root = Path(SPECPATH).resolve().parents[1]
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "src"))
from scripts.runtime_knowledge_resources import runtime_knowledge_data, runtime_instruction_data, runtime_viewer_data, unique_runtime_data

component = os.environ['GX_RELEASE_COMPONENT']
if component not in {'full', 'mcp'}:
    raise ValueError('Unknown release component')
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

resources = Path(os.environ['GX_RELEASE_RESOURCES']).resolve()
helpers = Path(os.environ['GX_RELEASE_HELPERS']).resolve()
profile = os.environ.get('GX_RELEASE_KNOWLEDGE_PROFILE', 'references_only')
name = 'GXWorks-Agent-Full' if component == 'full' else 'GXWorks-Agent-MCP'

datas = [
    (str(resources / 'gxw/templates'), 'gxw/templates'),
    (str(root / 'resources/model_catalog'), 'resources/model_catalog'),
    (str(root / 'resources/locales'), 'resources/locales'),
    (str(root / 'resources/config.default.json'), '.'),
    (str(root / 'resources/pattern_library.json'), '.'),
    (str(root / 'resources/plc_models.json'), '.'),
    (str(root / 'resources/instructions/control_runtime.json'), 'resources/instructions'),
    (str(root / 'skills'), 'skills'),
    (str(root / 'src/integrations/dsh_runtime/bridge.mjs'), 'integrations/dsh_runtime'),
    (str(root / 'src/integrations/dsh_runtime/windows_sdk.mjs'), 'integrations/dsh_runtime'),
    (str(root / 'src/integrations/dsh_runtime/vendor/LICENSE'), 'integrations/dsh_runtime/vendor'),
]
datas += unique_runtime_data(runtime_knowledge_data(resources, profile=profile) +
                             runtime_instruction_data(resources, profile=profile,
                                                      include_compiled_catalog=profile == 'full_facts'))
datas += ([(str(root / 'web/dist'), 'web/dist')] if component == 'full' else runtime_viewer_data(root))
if component == 'full':
    if not (resources / 'dsh-runtime').is_dir():
        raise FileNotFoundError('Full builds require the staged DSH SDK runtime')
    datas.append((str(resources / 'dsh-runtime'), 'dsh-runtime'))
datas += copy_metadata('haystack-ai')
datas += copy_metadata('tree-sitter') + copy_metadata('tree-sitter-iec61131-3-st')
datas += collect_data_files('pypdfium2') + collect_data_files('pypdfium2_raw')
pdfium_binaries = collect_dynamic_libs('pypdfium2_raw')
if not any(Path(source).name == 'pdfium.dll' for source, _ in pdfium_binaries):
    raise FileNotFoundError('pypdfium2_raw is missing its Windows PDFium binary')
for directory, executable in (
    ('hardware-reader', 'PlcAi.HardwareReader.exe'),
    ('simulator-gateway', 'PlcAi.GxSimulator2Gateway.exe'),
    ('gxworks3-adapter', 'PlcAi.GxWorks3Adapter.exe'),
    ('compatibility-inventory', 'PlcAi.NativeCompatibility.exe'),
):
    source = helpers / directory / executable
    if not source.is_file():
        raise FileNotFoundError(source)
    datas.append((str(source), directory))

# Let Analysis follow the entry's imports. Collecting every application/Haystack
# module also ships offline PDF ingestion, optional integrations and model SDKs.
# Only imports resolved dynamically at runtime need explicit roots here.
hiddenimports = [
    'pythoncom', 'pywinauto',
    'pywinauto.controls.uia_controls', 'comtypes.client', 'win32com.client',
    'anyio._backends._asyncio',
]

# Haystack's lazy package exports contain TYPE_CHECKING imports of every
# optional component. Our retrieval boundary uses only MetadataRouter; prevent
# those type-only imports from pulling PDF/model integrations into either build.
haystack_components = Path(get_package_paths('haystack')[1]) / 'components'
unused_components = [
    'haystack.components.' + path.stem for path in haystack_components.iterdir()
    if path.name not in {'__init__.py', '__pycache__', 'routers'}
    and (path.is_dir() or path.suffix == '.py')
] + [
    'haystack.components.routers.' + path.stem
    for path in (haystack_components / 'routers').glob('*.py')
    if path.name not in {'__init__.py', 'metadata_router.py'}
]

def freeze(entry, executable_name, *, web=False):
    dynamic_imports = hiddenimports + collect_submodules('tree_sitter') + collect_submodules('tree_sitter_iec61131_3_st') + (['uvicorn.logging', 'uvicorn.loops.asyncio',
        'uvicorn.protocols.http.h11_impl', 'uvicorn.lifespan.on'] if web else [])
    a = Analysis([str(root / 'scripts' / entry)], pathex=[str(root / 'src')],
        binaries=pdfium_binaries, datas=datas, hiddenimports=dynamic_imports,
        hookspath=[], hooksconfig={}, runtime_hooks=[],
        excludes=unused_components + ['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'tkinter', 'mcp.cli',
                 'pytest', '_pytest', 'IPython', 'PIL', 'pymupdf', 'fitz'] +
                 (['numpy'] if profile == 'references_only' else []) +
                 ([] if web else ['integrations.web', 'fastapi', 'uvicorn', 'openai', 'jiter']),
        noarchive=False, optimize=1)
    pyz = PYZ(a.pure)
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=executable_name,
        debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
        console=True, disable_windowed_traceback=False, contents_directory='.',
        icon=[str(root / 'resources/app.ico')])
    return exe, a.binaries, a.datas


collected = list(freeze('mcp_entry.py', 'gxworks-agent-mcp'))
if component == 'full':
    collected.extend(freeze('web_entry.py', 'GXWorks-Agent-Web', web=True))
# Both entrypoints share DLLs, templates, knowledge and frontend assets in one
# onedir distribution. No nested copy of the standalone MCP distribution.
coll = COLLECT(*collected, strip=False, upx=False, name=name)
