# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from types import SimpleNamespace

import pytest

from application import native_providers as providers


def test_default_providers_expose_distinct_provenance():
    compatibility = {'capabilities': {
        'gxw3_com': {'status': 'available'},
        'mx_simulator2': {'status': 'available'},
    }}
    registry = providers.build_default_registry(compatibility)
    summary = registry.summary()
    assert set(summary['providers']) == {
        'offline_project', 'official_com_sdk', 'registered_com', 'official_import_export', 'ui_automation',
    }
    assert set(summary['providers']['official_com_sdk']) == {'mx_simulator2', 'mx_hardware_read'}
    assert set(summary['providers']['registered_com']) == {'gxw3_com'}
    for name, tier in {
        'gxw2_offline_read': 'self_authored_offline',
        'gxw3_offline_write': 'self_authored_offline',
        'mx_simulator2': 'vendor_documented_sdk',
        'mx_hardware_read': 'vendor_documented_sdk',
        'gxw3_com': 'vendor_registered_typelib',
        'gxw2_csv': 'official_file_exchange',
        'gxw3_plcopen_xml': 'official_file_exchange',
        'gxw2_gui_compile': 'ui_automation',
    }.items():
        assert summary['capabilities'][name]['provenance'] == tier
    assert registry.unsupported('gxw3_com') is None


def test_missing_vendor_installations_keep_gxw_and_file_exchange_available():
    registry = providers.build_default_registry()
    for name in ('gxw2_offline_read', 'gxw2_offline_write', 'gxw2_csv', 'gxw3_plcopen_xml'):
        assert registry.resolve(name).status == 'available'
    for name in ('mx_simulator2', 'mx_hardware_read', 'gxw3_com', 'gxw2_gui_compile', 'gxw2_gui_csv',
                 'gxw3_offline_read', 'gxw3_offline_write'):
        assert registry.resolve(name).status == 'unavailable'
        assert registry.unsupported(name)['status'] == 'unsupported'
        assert registry.unsupported(name)['message']


def test_gx3_file_provider_requires_both_registered_interface_and_adapter(monkeypatch, tmp_path):
    report = {'capabilities': {'gxw3_com': {'status': 'available'}}}
    adapter = tmp_path / 'adapter.exe'
    monkeypatch.setenv('GXWORKS3_ADAPTER_EXE', str(adapter))
    missing = providers.build_default_registry(report)
    adapter.touch()
    ready = providers.build_default_registry(report)
    for name in ('gxw3_offline_read', 'gxw3_offline_write'):
        assert missing.resolve(name).status == 'unavailable'
        assert ready.resolve(name).status == 'available'
        assert 'confirmed absence of locked POUs' in ready.resolve(name).requires
        assert name not in providers.build_default_registry().resolve('gxw3_com').alternatives


def test_retired_capabilities_cannot_be_reenabled_by_local_compatibility():
    retired = (providers.HEADLESS_WORKSPACE, providers.LIVE_DOCUMENT)
    registry = providers.build_default_registry({'capabilities': {name: {'status': 'available'} for name in retired}})
    for name in retired:
        capability = registry.resolve(name)
        assert capability.status == 'unsupported' and capability.provenance is None
        result = registry.unsupported(name)
        assert result['code'] == 'CAPABILITY_UNSUPPORTED' and result['alternatives']
        assert all(alternative not in retired for alternative in result['alternatives'])
        assert not any(name in provider for provider in registry.summary()['providers'].values())


def test_registry_prefers_first_available_provider_for_same_capability():
    tier = providers.ProvenanceTier.OFFICIAL_FILE_EXCHANGE
    first = providers.CapabilityDescriptor('shared', tier, status='unavailable', reason='missing input')
    second = providers.CapabilityDescriptor('shared', tier, requires=('supported file',))
    third = providers.CapabilityDescriptor('shared', tier, requires=('different file',))
    registry = providers.CapabilityRegistry(
        tuple(SimpleNamespace(probe=lambda report, item=item, index=index: providers.ProviderStatus(str(index), (item,)))
              for index, item in enumerate((first, second, third))))
    assert registry.resolve('shared') is second
    assert registry.unsupported('shared') is None


@pytest.mark.parametrize('language', ['ladder', 'st', 'fbd', 'sfc'])
def test_background_plan_returns_capability_without_queuing_job(language):
    from agent_runtime.native_tools import _request_native_engineering
    from agent_runtime.tool_errors import ToolPreconditionError

    context = SimpleNamespace(version={'target_mode': language, 'plc_model': 'FX3U'}, project={},
                              native_snapshot=b'bypassed', fbd_baseline=None)
    plan = {'schema_version': 1, 'mode': 'background',
            'commands': [{'operation': name} for name in ('compile', 'save', 'reopen')]}
    with pytest.raises(ToolPreconditionError) as caught:
        _request_native_engineering(context, {'plan': plan})
    assert caught.value.code == 'CAPABILITY_UNSUPPORTED'
    assert caught.value.details['capability'] == providers.HEADLESS_WORKSPACE
