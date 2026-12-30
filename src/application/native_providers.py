# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Provider availability and interface provenance for native engineering."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from importlib.util import find_spec
import os
from typing import Literal, Mapping, Protocol

from gxworks2.workspace_adapter import HEADLESS_REASON, HEADLESS_WORKSPACE

LIVE_DOCUMENT = 'gxw2_live_active_document'
LIVE_REASON = '公开发行版已停用 GX Works2 进程内存访问。可使用离线 GXW、官方 CSV 或标准 GUI 编译。'
Status = Literal['available', 'unavailable', 'unsupported']


class ProvenanceTier(str, Enum):
    """Identify the interface source independently of local licensing and integration authorization."""

    SELF_AUTHORED_OFFLINE = 'self_authored_offline'
    VENDOR_DOCUMENTED_SDK = 'vendor_documented_sdk'
    OFFICIAL_FILE_EXCHANGE = 'official_file_exchange'
    UI_AUTOMATION = 'ui_automation'
    VENDOR_REGISTERED_TYPELIB = 'vendor_registered_typelib'


@dataclass(frozen=True)
class CapabilityDescriptor:
    name: str
    provenance: ProvenanceTier | None
    requires: tuple[str, ...] = ()
    status: Status = 'available'
    reason: str | None = None
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    capabilities: tuple[CapabilityDescriptor, ...]


class NativeProvider(Protocol):
    def probe(self, compatibility: Mapping) -> ProviderStatus:
        """Describe supported operations from local compatibility metadata."""


def _registered(compatibility, name):
    return (compatibility.get('capabilities') or {}).get(name, {}).get('status') == 'available'


def _availability(name, provenance, requires, available, reason, alternatives=()):
    return CapabilityDescriptor(name, provenance, requires, 'available' if available else 'unavailable',
                                None if available else reason, alternatives)


class OfflineProjectProvider:
    def probe(self, compatibility):
        tier = ProvenanceTier.SELF_AUTHORED_OFFLINE
        gx3_ready = _registered(compatibility, 'gxw3_com')
        if gx3_ready:
            from gxworks3.adapter import GxWorks3Adapter, GxWorks3Error
            try:
                GxWorks3Adapter()._executable()
            except (GxWorks3Error, OSError, ValueError):
                gx3_ready = False
        requires = ('GX Works3 x86', 'matching GXW3CallLib registration', 'GX Works3 adapter protocol 2',
                    'confirmed absence of locked POUs')
        reason = 'GX3 file access requires a local GX Works3 block password check and the updated adapter.'
        return ProviderStatus('offline_project', (
            CapabilityDescriptor('gxw2_offline_read', tier, ('GXW snapshot',)),
            CapabilityDescriptor('gxw2_offline_write', tier, ('supported template or GXW snapshot',)),
            _availability('gxw3_offline_read', tier, ('GX3 snapshot', *requires), gx3_ready, reason),
            _availability('gxw3_offline_write', tier, ('supported GX3 snapshot', *requires), gx3_ready, reason),
        ))


class OfficialComSdkProvider:
    def probe(self, compatibility):
        tier = ProvenanceTier.VENDOR_DOCUMENTED_SDK
        return ProviderStatus('official_com_sdk', (
            _availability('mx_simulator2', tier, ('x86 MX Component ActProgType', 'GX Simulator2'),
                          _registered(compatibility, 'mx_simulator2'), 'x86 ActProgType registration is unavailable.'),
            _availability('mx_hardware_read', tier, ('x86 MX Component ActUtlType', 'configured logical station'),
                          _registered(compatibility, 'mx_hardware_read'), 'x86 ActUtlType registration is unavailable.'),
        ))


class RegisteredComProvider:
    def probe(self, compatibility):
        return ProviderStatus('registered_com', (
            _availability('gxw3_com', ProvenanceTier.VENDOR_REGISTERED_TYPELIB,
                          ('GX Works3 x86', 'matching GXW3CallLib and COM registration'),
                          _registered(compatibility, 'gxw3_com'), 'Matching GX Works3 COM registration is unavailable.',
                          ('gxw3_plcopen_xml',)),
        ))


class OfficialImportExportProvider:
    def probe(self, compatibility):
        tier = ProvenanceTier.OFFICIAL_FILE_EXCHANGE
        return ProviderStatus('official_import_export', (
            CapabilityDescriptor('gxw2_csv', tier, ('GX Works2 CSV format',)),
            CapabilityDescriptor('gxw3_plcopen_xml', tier, ('supported PLCopen XML project',)),
        ))


class UiAutomationProvider:
    def probe(self, compatibility):
        tier = ProvenanceTier.UI_AUTOMATION
        ready = (_registered(compatibility, 'gxw2_gui_compile') and os.name == 'nt'
                 and find_spec('pywinauto') is not None)
        requires = ('GX Works2 x86', 'pywinauto', 'interactive Windows desktop', 'bound project')
        reason = 'GX Works2 x86 and desktop automation support are required.'
        return ProviderStatus('ui_automation', (
            _availability('gxw2_gui_compile', tier, requires, ready, reason, ('gxw2_offline_read',)),
            _availability('gxw2_gui_csv', tier, requires, ready, reason, ('gxw2_csv',)),
        ))


_RETIRED = {
    HEADLESS_WORKSPACE: CapabilityDescriptor(
        HEADLESS_WORKSPACE, None, status='unsupported', reason=HEADLESS_REASON,
        alternatives=('gxw2_offline_read', 'gxw2_offline_write', 'gxw2_csv', 'gxw2_gui_compile')),
    LIVE_DOCUMENT: CapabilityDescriptor(
        LIVE_DOCUMENT, None, status='unsupported', reason=LIVE_REASON,
        alternatives=('gxw2_offline_read', 'gxw2_csv', 'gxw2_gui_compile')),
}


class CapabilityRegistry:
    def __init__(self, providers, compatibility: Mapping | None = None):
        self.providers = tuple(provider.probe(compatibility or {}) for provider in providers)

    def resolve(self, name: str) -> CapabilityDescriptor:
        if name in _RETIRED:
            return _RETIRED[name]
        candidates = [capability for provider in self.providers for capability in provider.capabilities
                      if capability.name == name]
        return next((item for item in candidates if item.status == 'available'),
                    candidates[0] if candidates else CapabilityDescriptor(
                        name, None, status='unsupported', reason='No provider declares this capability.'))

    def unsupported(self, name: str) -> dict | None:
        capability = self.resolve(name)
        if capability.status == 'available':
            return None
        return {'status': 'unsupported', 'code': 'CAPABILITY_UNSUPPORTED', 'capability': name,
                'availability': capability.status, 'message': capability.reason,
                'alternatives': list(capability.alternatives)}

    def summary(self) -> dict:
        def details(capability):
            return {**asdict(capability), 'provenance': capability.provenance.value if capability.provenance else None,
                    'requires': list(capability.requires), 'alternatives': list(capability.alternatives)}

        names = {capability.name for provider in self.providers for capability in provider.capabilities} | _RETIRED.keys()
        return {'providers': {provider.provider: {capability.name: details(capability)
                                                    for capability in provider.capabilities}
                              for provider in self.providers},
                'capabilities': {name: details(self.resolve(name)) for name in sorted(names)}}


def build_default_registry(compatibility: Mapping | None = None) -> CapabilityRegistry:
    return CapabilityRegistry((OfflineProjectProvider(), OfficialComSdkProvider(), RegisteredComProvider(),
                               OfficialImportExportProvider(), UiAutomationProvider()), compatibility)
