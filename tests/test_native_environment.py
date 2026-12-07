from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from gxworks2 import native_environment
from gxworks2.workspace_observations import workspace_abi_bound


def _inventory(root=Path('GX Works2')):
    com_modules = {
        'navigator': 'DZDataNavigatorServer.dll',
        'workspace': 'DZDataABS_Workspace.dll',
        'communication': 'DZCommABS.dll',
        'cpu_catalog': 'DZDataNavigatorServer.dll',
        'project_operation': 'DZDataABS_ProjectOperation.dll',
        'compiler_adapter': 'DZDataABS_CompilerAdapter.dll',
        'code_generator': 'DZDataABS_CodeGenerator.dll',
    }

    def file(name):
        return {'path': str(root / name), 'file_version': '1.620.0.1', 'sha256': 'unknown-installation'}

    modules = {name: {**file(name), 'public_profile': True, 'exports': [], 'typelib': {'hresult': 0, 'types': []}}
               for name in {*com_modules.values(), *native_environment._PUBLIC_WORKSPACE, *native_environment._PRIVATE_VALIDATION}}
    activations = [{'name': key, 'clsid': key, 'hresult': 0, 'interfaces': [],
                    'registered_path': modules[name]['path'], 'loaded_path': modules[name]['path'],
                    'loaded_module': file(name)} for key, name in com_modules.items()]
    compiler = next(row for row in activations if row['name'] == 'compiler_adapter')
    compiler['private_anchors'] = {'CompilerContext': 777}
    compiler['compiler_features'] = {name: {'supported': True} for name in ('assignments', 'locations', 'references')}
    return {'schema_version': 1, 'installation_root': str(root), 'executable': file('GD2.exe'), 'modules': modules,
            'live_modules': {}, 'com_activations': activations, 'structured_envelope': {'rvas': {'ReadStructuredEnvelope': 222}},
            'public_report_transport': {'declared_size': 104, 'transfer_stride': 100}}


def test_public_workspace_survives_missing_private_receipt():
    report = _inventory()
    capabilities = native_environment._capabilities(report)
    assert all(capabilities[name]['status'] == 'supported' for name in (
        'project_read', 'project_write', 'project_create', 'native_compile', 'native_save', 'basic_diagnostics',
        'assignments', 'locations', 'references', 'sfc_graph'))
    assert capabilities['advanced_diagnostics']['status'] == 'degraded'
    report['com_activations'][1]['loaded_path'] = 'other/DZDataABS_Workspace.dll'
    assert native_environment._capabilities(report)['project_write']['status'] == 'unverified'


def test_anchor_and_record_failures_are_reported_on_the_affected_features():
    report = _inventory()
    compiler = next(row for row in report['com_activations'] if row['name'] == 'compiler_adapter')
    compiler['private_anchors'] = None
    compiler['private_anchor_error'] = 'native_anchor_matches: ConvertPublicReport=2'
    compiler['compiler_features']['references'] = {'supported': False, 'error': 'native_typelib_record_size_differs'}
    report['live_anchors'] = {'sc_edit.dll': {'error': 'native_anchor_matches: BoxVtable=0'}}
    capabilities = native_environment._capabilities(report)
    assert capabilities['advanced_diagnostics']['reason'] == compiler['private_anchor_error']
    assert capabilities['references']['reason'] == 'native_typelib_record_size_differs'
    assert capabilities['live_active_document']['status'] == 'unavailable'
    assert capabilities['assignments']['status'] == capabilities['native_compile']['status'] == 'supported'


def test_runtime_inherits_clean_environment_and_removes_stale_verification(monkeypatch, tmp_path):
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'profile'))
    for name in ('GX_NATIVE_ABI_VERIFY', 'GX_NATIVE_ABI_RECEIPT', 'GX_NATIVE_ABI_SFC_RECEIPT'):
        monkeypatch.delenv(name, raising=False)
    assert native_environment._runtime_binding_environment(None, verification=False) is None

    monkeypatch.setenv('GX_NATIVE_ABI_VERIFY', '1')
    child_env = native_environment._runtime_binding_environment(None, verification=False)
    assert isinstance(child_env, dict)
    assert 'GX_NATIVE_ABI_VERIFY' not in child_env
    assert child_env['PLC_AI_DATA_DIR'] == str(tmp_path / 'profile')
    assert os.environ['GX_NATIVE_ABI_VERIFY'] == '1'


def test_runtime_rejects_edited_receipt_and_different_installation(monkeypatch):
    report = _inventory()
    binding = native_environment._private_binding(report)
    record = {'binding': deepcopy(binding), 'checks': {'compile': True}, 'receipt': 'sealed'}
    monkeypatch.setattr(native_environment, '_unseal_receipt', lambda token: (
        {**binding, 'checks': {'compile': True}} if token == 'sealed' else None))
    monkeypatch.setattr(native_environment, '_read_profile', lambda: {'private_verification': record})
    report['local_profile'] = {'private_verification': record}
    assert native_environment._capabilities(report)['advanced_diagnostics']['status'] == 'supported'
    assert native_environment._runtime_binding_environment({}, verification=False)['GX_NATIVE_ABI_RECEIPT'] == 'sealed'
    report['modules']['ECCompiler_IEC.dll']['sha256'] = 'different-file'
    assert not native_environment._private_receipt_current(report)
    record['binding']['rvas']['CompilerContext'] += 1
    assert 'GX_NATIVE_ABI_RECEIPT' not in native_environment._runtime_binding_environment(
        {'GX_NATIVE_ABI_RECEIPT': 'sealed', 'GX_NATIVE_ABI_VERIFY': '1'}, verification=False)


@pytest.mark.skipif(os.name != 'nt', reason='Windows profile discovery')
def test_configure_and_reinspect_mark_a_replaced_module_stale(monkeypatch, tmp_path):
    install = tmp_path / 'installation'
    install.mkdir()
    (install / 'GD2.exe').touch()
    adapter = tmp_path / 'workspace.exe'
    adapter.touch()
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'profile'))
    inventory = _inventory(install)
    monkeypatch.setattr(native_environment.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=json.dumps(inventory), stderr=''))
    configured = native_environment.configure_native_environment(install, executable=adapter)
    assert configured['local_profile']['status'] == 'current'
    assert native_environment.inspect_native_environment(install, executable=adapter)['local_profile']['status'] == 'current'
    inventory['modules']['DZDataABS_Workspace.dll']['sha256'] = 'replaced'
    assert native_environment.inspect_native_environment(install, executable=adapter)['local_profile']['status'] == 'stale'


def test_cli_returns_failure_for_a_rejected_verification(monkeypatch, capsys):
    from integrations.mcp.__main__ import main

    failed = {'status': 'inspected', 'verification': {'status': 'failed', 'reason': 'native_anchor_matches: CompilerContext=0'}}
    monkeypatch.setattr(native_environment, 'configure_native_environment', lambda *a, **k: failed)
    assert main(['configure_native_environment', '--verify-project', 'input.gxw']) == 1
    assert json.loads(capsys.readouterr().out) == failed


@pytest.mark.skipif(not os.environ.get('GX_NATIVE_ABI_TEST_INSTALLATION'), reason='requires a selected GX Works2 installation')
def test_installed_host_anchor_self_check():
    report = native_environment.inspect_native_environment(os.environ['GX_NATIVE_ABI_TEST_INSTALLATION'],
        executable=os.environ.get('GX_WORKSPACE_ADAPTER_EXE'))
    assert report['executable']['file_version'] == '1.635.0.1'
    compiler = next(row for row in report['com_activations'] if row['name'] == 'compiler_adapter')
    assert compiler['private_anchors'] == {'CompilerContext': 0x117ec, 'SelectCompilerAdapter': 0x13a2a,
        'ReleaseRawReports': 0x7d9b, 'ConvertPublicReport': 0x8e48}
    assert report['structured_envelope']['rvas'] == {'ReadStructuredEnvelope': 0x39f30}
    assert all(not row['optional_methods_absent'] for row in report['com_activations'])
    assert {name: row['rvas'] for name, row in report['live_anchors'].items()} == {
        'sc_mdi.dll': {'MdiManager': 0x24008},
        'ed_fbd.dll': {'FbdVtable': 0x50a98, 'InlineEditor': 0x6b288, 'NetworkClipboard': 0x69454,
                       'AutoConnect': 0x69458, 'ConnectionStage': 0x6b488, 'PendingNetwork': 0x6adac},
        'sc_edit.dll': {'Editor': 0x39a48, 'EditorVtable': 0x274a4, 'BoxVtable': 0x27478},
    }


def test_native_abi_receipts_use_capability_and_preserve_legacy_evidence():
    assert workspace_abi_bound({'native_version': '1.635.0.1'})
    modern = {'native_version': '1.615.0.1', 'native_abi': {
        'schema_version': 1, 'workspace': True, 'public_diagnostics': True, 'advanced_diagnostics': False}}
    assert workspace_abi_bound(modern, 'public_diagnostics')
    assert not workspace_abi_bound(modern, 'advanced_diagnostics')
    modern['native_abi']['schema_version'] = True
    assert not workspace_abi_bound(modern)

def test_mcp_exposes_native_configuration_and_read_only_inspection():
    pytest.importorskip('mcp')
    from agent_runtime.tool_catalog import default_tool_definitions
    from integrations.mcp.tool_adapter import mcp_tool

    definitions = {definition.name: definition for definition in default_tool_definitions(
        SimpleNamespace(context=None, candidate=None, fbd=None, patch=None))}
    inspected = mcp_tool(definitions['inspect_native_environment'].api_schema())
    configured = mcp_tool(definitions['configure_native_environment'].api_schema())
    assert inspected.annotations.read_only_hint is True
    assert configured.annotations.read_only_hint is False
    assert set(configured.input_schema['properties']) == {'installation', 'verify_project'}


def test_public_locations_bind_source_from_the_current_adapter(monkeypatch):
    from gxw import diagnostic_inspection

    query = {'resource': 'Main', 'step': 0}
    monkeypatch.setattr(diagnostic_inspection, 'native_inspection_queries',
                        lambda _raw, _requested: {'assignments': [], 'locations': [query], 'saved_code': False})

    def bind(_source, **kwargs):
        return {'status': 'unresolved', 'reason': 'verified' if kwargs['workspace_abi_verified'] else 'missing ABI'}

    monkeypatch.setattr(diagnostic_inspection, 'project_native_source_identity', bind)
    row = {'operation': 'NativeRequestedCodeLocation',
           'source_location': {'resource': 'Main', 'code_step': 0, 'hresult': 0, 'code': 0}}
    observed = {'native_version': '1.615.0.1', 'native_abi': {'schema_version': 1, 'public_diagnostics': True},
                'validation': {'events': [row]}}
    result = diagnostic_inspection.project_native_inspection(b'', observed, {},
        {'compilation': {'source_context': {'status': 'current'}}}, {})
    assert result['locations'][0]['reason'] == 'verified'


def _x86_editor_image(hits):
    import struct

    image = bytearray(0x800)
    image[:2] = b'MZ'
    struct.pack_into('<I', image, 0x3c, 0x80)
    image[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', image, 0x84, 0x14c, 3)
    struct.pack_into('<H', image, 0x94, 224)
    struct.pack_into('<H', image, 0x98, 0x10b)
    struct.pack_into('<I', image, 0xb4, 0x400000)
    struct.pack_into('<I', image, 0xd4, 0x200)
    struct.pack_into('<I', image, 0xf4, 16)
    for index, (name, flags) in enumerate(((b'.text', 0x60000020), (b'.data', 0xc0000040), (b'.reloc', 0x42000040))):
        raw = 0x200 * (index + 1)
        rva = 0x1000 * (index + 1)
        struct.pack_into('<8sIIIIIIHHI', image, 0x178 + 40 * index, name, 0x200, rva, 0x200, raw, 0, 0, 0, 0, flags)
    for index in range(hits):
        offset = 0x210 + 0x20 * index
        image[offset:offset + 14] = (bytes.fromhex('8B 41 1C C3 A1') + struct.pack('<I', 0x402000 + 4 * index)
                                     + bytes.fromhex('C3 8B 44 24 04'))
        struct.pack_into('<H', image, 0x608 + 2 * index, 0x3015 + 0x20 * index)
    struct.pack_into('<II', image, 0x120, 0x3000, 12)
    struct.pack_into('<II', image, 0x600, 0x1000, 12)
    return bytes(image)


@pytest.mark.skipif(not os.environ.get('GX_NATIVE_ABI_TEST_INSTALLATION'), reason='requires the built Windows adapter')
def test_native_locator_and_optional_vtable_tail_require_structural_evidence(tmp_path):
    import subprocess

    adapter = Path(os.environ['GX_WORKSPACE_ADAPTER_EXE'])
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
    if not compiler.is_file():
        pytest.skip('requires the x86 Framework C# compiler')
    script = tmp_path / 'Probe.cs'
    script.write_text(r'''
using System;
using System.Reflection;

static class Probe
{
    static int Main(string[] args)
    {
        var module = Assembly.LoadFrom(args[0]);
        const string prefix = "PlcAi.NativeAdapter.";
        var flags = BindingFlags.Static | BindingFlags.NonPublic;
        MethodInfo tail = module.GetType(prefix + "NativeComContracts").GetMethod("IsUndeclaredTail", flags);
        if (!(bool)tail.Invoke(null, new object[] { 64, 64, false }) ||
            !(bool)tail.Invoke(null, new object[] { 64, 60, false }) ||
            (bool)tail.Invoke(null, new object[] { 64, 68, false }) ||
            (bool)tail.Invoke(null, new object[] { 64, 64, true }) ||
            (bool)tail.Invoke(null, new object[] { 64, 63, false })) return 2;
        MethodInfo unique = module.GetType(prefix + "PrivateAnchorResolver").GetMethod("Unique", flags);
        MethodInfo resolve = module.GetType(prefix + "LiveAnchorResolver").GetMethod("Resolve", flags);
        Type image = module.GetType(prefix + "NativeAbiInventory+PortableExecutable");
        var ctor = image.GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic, null, new[] { typeof(string) }, null);
        for (int i = 0; i <= 2; i++)
        {
            var candidates = new uint[i];
            for (int j = 0; j < i; j++) candidates[j] = 25u + (uint)j;
            object pe = ctor.Invoke(new object[] { args[i + 1] });
            if (!Check(unique, new object[] { candidates, "private" }, i, 25, "private") ||
                !Check(resolve, new[] { "sc_mdi.dll", pe }, i, 0x2000, "MdiManager")) return 1;
        }
        return 0;
    }

    static bool Check(MethodInfo method, object[] parameters, int count, uint expected, string anchor)
    {
        try
        {
            object result = method.Invoke(null, parameters);
            var table = result as System.Collections.Generic.Dictionary<string, uint>;
            return count == 1 && (table == null ? (uint)result : table[anchor]) == expected;
        }
        catch (TargetInvocationException error)
        {
            return count != 1 && error.InnerException.Message == "native_anchor_matches: " + anchor + "=" + count;
        }
    }
}
''', encoding='utf-8')
    exe = tmp_path / 'Probe.exe'
    subprocess.run([str(compiler), '/nologo', '/platform:x86', f'/out:{exe}', str(script)], check=True, timeout=20)
    paths = []
    for count in range(3):
        image = tmp_path / f'editor-{count}.dll'
        image.write_bytes(_x86_editor_image(count))
        paths.append(image)
    subprocess.run([str(exe), str(adapter), *map(str, paths)], check=True, timeout=10)
