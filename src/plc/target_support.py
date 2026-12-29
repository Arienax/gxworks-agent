# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Target identities and exact, operation-scoped GX Works evidence.

Selection metadata never grants instruction, ABI, or execution support. Evidence
is exact-target and operation scoped; merged menu options retain their identity.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from gxworks2.project_profiles import GXWORKS2_NATIVE_VERSION, NATIVE_PROJECT_PROFILES, native_project_profile
from plc.gx3_support import (
    CREATE_LD_ST_FBD_CPUS, DECLARATION_CPUS, GXWORKS3_NATIVE_VERSION, GXWORKS3_130_VERSION,
    IQF_LD_CPUS, IQR_LD_CPUS, PROTECTED_DEFAULT_CPUS, SIMULATOR_CPUS, gx3_previously_verified,
)
from plc.runtime_semantics import control_runtime_facts
from plc.target_identity import CORE_ONLY_TARGETS as CORE_TARGET_IDENTITIES
from plc.target_identity import GX3_CPU_GROUPS, PLATFORM_GXWORKS3, gx3_target_identity, is_parameter_only


OPERATIONS = ("composition", "fbd_topology", "fbd_native_compile", "closed_loop_scan")
GXWORKS3_HEADLESS_SCOPE = "isolated_headless_project"
GX3_OPERATIONS = (
    "create_ladder", "create_st", "create_fbd", "create_sfc", "create_unspecified",
    "compile", "save", "cold_reopen", "xml_export", "import_declarations", "simulation",
)
# Core identities only: these are not GX Works2 native menu options.
# Operation capabilities remain gated by exact CPU source-scoped facts.
CORE_ONLY_TARGETS = frozenset(CORE_TARGET_IDENTITIES)
NATIVE_UI_LANGUAGES = ("zh-CN", "en", "ja")
LIVE_OPERATIONS = (
    "create_global_labels", "edit_global_labels", "edit_pou_labels", "delete_label",
    "create_st_fb", "edit_st_fb", "create_st_program", "edit_st_program",
    "configure_project", "create_fbd_call", "edit_fbd_graph", "compile",
    "show_assignments", "save", "reopen",
)


def require_native_program_target(cpu):
    """Validate a menu identity without granting native operation evidence."""
    profile = native_project_profile(cpu)
    if profile is None:
        if gx3_target_identity(cpu):
            raise ValueError("Live native editing requires GX Works2; this CPU requires GX Works3")
        raise ValueError("Live native editing requires a known GX Works2 FX, Q or L CPU menu target")
    if not profile.program_supported:
        raise ValueError("The selected native CPU is a parameter-only target without program operations")
    return profile


def target_cpu_names():
    """Known identities, independent of instruction/device validation coverage.

    Includes GX Works2 menu identities and members, plus GX Works3 identities.
    """
    names = {cpu for _, cpus in GX3_CPU_GROUPS for cpu in cpus}
    for profile in NATIVE_PROJECT_PROFILES:
        names.add(profile.cpu)
        names.update(profile.cpu.removesuffix("(RemoteI/O)").split("/"))
    return tuple(sorted(names))


def normalize_target_cpu(cpu="FX3U"):
    """Preserve a known selected CPU; never replace an unknown one with FX3U."""
    candidate = str(cpu or "FX3U").strip().upper()
    profile = native_project_profile(candidate)
    if profile is not None:
        return profile.cpu if candidate == profile.cpu.upper() else candidate
    gx3 = gx3_target_identity(candidate)
    if gx3:
        return gx3[1]
    raise ValueError(f"Unknown PLC target {cpu!r}")


@dataclass(frozen=True)
class TargetEvidence:
    cpu: str
    operation: str
    status: str
    source: str
    software_version: str
    scope: str
    native_ui_language: str | None = None


class TargetSupportRegistry:
    """A provider supplies evidence, never an implicit family fallback."""
    def __init__(self, evidence=()):
        self._evidence = {}
        for row in evidence:
            profile = native_project_profile(row.cpu)
            gx3 = gx3_target_identity(row.cpu)
            exact_cpu = gx3[1] if gx3 else profile.cpu if profile else None
            if exact_cpu is None or row.cpu != exact_cpu:
                raise ValueError("target evidence must name the exact native menu option")
            allowed_ops = GX3_OPERATIONS if gx3 else OPERATIONS + LIVE_OPERATIONS
            if row.operation not in allowed_ops or row.status not in {"verified", "unverified", "unsupported"}:
                raise ValueError("invalid target operation or evidence status")
            if (row.native_ui_language is not None and row.native_ui_language not in NATIVE_UI_LANGUAGES
                    or not gx3 and row.operation in LIVE_OPERATIONS and row.native_ui_language is None):
                raise ValueError("live native operation evidence requires the exact native UI language")
            if row.status == "verified":
                if is_parameter_only(row.cpu):
                    raise ValueError("parameter-only targets cannot acquire program operation support")
                if gx3 and (row.cpu in {"MX-R", "MX-F"} or row.operation == "create_sfc"):
                    raise ValueError("GX Works3 evidence requires a concrete CPU and a supported headless operation")
            if not all(isinstance(value, str) and value.strip() for value in (row.source, row.software_version, row.scope)):
                raise ValueError("target evidence needs source, version and operation scope")
            key = (row.cpu, row.operation, row.software_version, row.scope, row.native_ui_language)
            if key in self._evidence:
                raise ValueError("duplicate target evidence")
            self._evidence[key] = row

    def target(self, cpu, *, software_version=None, scope=None, native_ui_language=None):
        if native_ui_language is not None and native_ui_language not in NATIVE_UI_LANGUAGES:
            raise ValueError("unknown native UI language")
        profile = native_project_profile(cpu)
        if profile is None:
            gx3 = gx3_target_identity(cpu)
            if gx3:
                return self._gx3_target(cpu, gx3, software_version, scope, native_ui_language)
            return {"requested_cpu": cpu, "menu_cpu": None, "status": "unknown", "operations": {}}
        family = "Q" if profile.series[0].startswith("Q") else "L" if profile.series[0].startswith("L") else "FX"
        operations = {}
        for operation in OPERATIONS:
            matching = [row for (model, op, version, evidence_scope, language), row in self._evidence.items()
                        if model == profile.cpu and op == operation and version == software_version
                        and evidence_scope == scope and language == native_ui_language]
            operations[operation] = {"status": "unsupported" if not profile.program_supported else "unverified",
                                     "reason": "parameter_only_target" if not profile.program_supported else "exact_target_evidence_required",
                                     "evidence": []}
            if matching:
                operations[operation] = {"status": matching[0].status, "evidence": [vars(r).copy() for r in matching]}
        return {"requested_cpu": str(cpu), "menu_cpu": profile.cpu, "family": family,
                "members": profile.cpu.removesuffix("(RemoteI/O)").split("/"),
                "program_supported": profile.program_supported,
                "catalog_version": ".".join(map(str, GXWORKS2_NATIVE_VERSION)),
                "operations": operations,
                "scan_fact_status": "source_scoped_subset" if control_runtime_facts(cpu).get("control") else "unverified"}

    def _gx3_target(self, cpu, identity, software_version, scope, native_ui_language):
        series, member = identity
        target_boundary = None
        if is_parameter_only(member):
            target_boundary = "parameter_only_target"
        elif member in {"MX-R", "MX-F"}:
            target_boundary = "concrete_cpu_required"
        if scope is None:
            scope = GXWORKS3_HEADLESS_SCOPE
        operations = {}
        for operation in GX3_OPERATIONS:
            reason = target_boundary or ("unsupported_headless_sfc" if operation == "create_sfc" else None)
            if (reason is None and member in PROTECTED_DEFAULT_CPUS and not operation.startswith("create_")
                    and scope == GXWORKS3_HEADLESS_SCOPE and gx3_previously_verified(software_version, "protected_defaults")):
                reason = "GX3_PROTECTED"
            row = self._evidence.get((member, operation, software_version, scope, native_ui_language))
            if row is not None:
                operations[operation] = {"status": row.status, "evidence": [vars(row).copy()]}
            else:
                operations[operation] = {
                    "status": "unsupported" if reason else "unverified",
                    "reason": reason or "exact_target_evidence_required",
                    "evidence": [],
                }
        return {"requested_cpu": str(cpu), "menu_cpu": None, "family": series,
                "members": [member], "engineering_platform": PLATFORM_GXWORKS3,
                "status": "scoped" if software_version else "identity_only",
                "program_supported": target_boundary is None, "operations": operations,
                "scan_fact_status": "source_scoped_subset" if control_runtime_facts(member).get("control") else "unverified"}

    def live_capabilities(self, cpu, *, software_version, native_ui_language, scope="live_native_session"):
        """Look up exact menu/version/language/operation receipts, with no family fallback."""
        if native_ui_language not in NATIVE_UI_LANGUAGES:
            raise ValueError("live capabilities require the actual native UI language")
        profile = native_project_profile(cpu)
        result = {}
        for operation in LIVE_OPERATIONS:
            row = self._evidence.get((profile.cpu, operation, software_version, scope, native_ui_language)) if profile else None
            if row is not None:
                result[operation] = {"status": row.status, "evidence": [vars(row).copy()]}
            else:
                parameter_only = profile is not None and not profile.program_supported
                result[operation] = {
                    "status": "unsupported" if parameter_only else "unverified",
                    "reason": "parameter_only_target" if parameter_only else "exact_target_language_evidence_required",
                    "evidence": [],
                }
        return result

    def catalogue(self):
        return [self.target(profile.cpu) for profile in NATIVE_PROJECT_PROFILES]


# Completed author-owned native-session receipts, scoped to the observed menu
# and bounded operations. These are FX3U project observations, not evidence of
# every physical member's PLC execution. A new global table was not witnessed.
_FX3U_ZH_LIVE_STEPS = (
    ('edit_global_labels', 'continuous-mcp-6/103'),
    ('edit_pou_labels', 'continuous-mcp-6/105'),
    ('delete_label', '066-reconcile-observed-cursor-row-delete'),
    ('create_st_fb', 'continuous-mcp-6/104'),
    ('edit_st_fb', 'continuous-mcp-6/109'),
    ('create_st_program', '035-active-st-program-create'),
    ('edit_st_program', 'continuous-mcp-6/110'),
    ('configure_project', '043-active-allocation-ranges'),
    ('create_fbd_call', 'continuous-mcp-6/106'),
    ('edit_fbd_graph', 'continuous-mcp-6/107'),
    ('compile', 'continuous-mcp-6/108'),
    ('show_assignments', 'continuous-mcp-6/120'),
    ('save', 'continuous-mcp-6/120'),
    ('reopen', 'continuous-mcp-6/124'),
)

# Each entry names a completed independent-engineering-cell audit. Keep the
# operation list explicit: adding a new action must not inherit old evidence.
_SAMPLED_LIVE_OPERATIONS = (
    'create_global_labels', 'edit_global_labels', 'edit_pou_labels',
    'create_st_fb', 'edit_st_fb', 'create_st_program', 'edit_st_program',
    'configure_project', 'create_fbd_call', 'edit_fbd_graph', 'compile',
    'show_assignments', 'save', 'reopen',
)
_SAMPLED_LIVE_CELLS = (
    ('FX3S', 'en', 's18-fx3s-en-mcp-02'),
    ('Q03UDV', 'en', 's18-q03udv-en-mcp-01'),
    ('L02/L02-P', 'en', 's18-l02-en-mcp-03'),
    ('Q00U', 'en', 's18-q00u-en-mcp-01'),
    ('Q06UDEH', 'en', 's18-q06udeh-en-mcp-01'),
    ('FX3G/FX3GC', 'en', 's18-fx3g-en-mcp-01'),
    ('FX3U/FX3UC', 'en', 's18-fx3u-en-mcp-01'),
    ('L06/L06-P', 'en', 's18-l06-en-mcp-01'),
)


def _default_live_evidence():
    records = {}

    def retain(row):
        key = (row.cpu, row.operation, row.software_version, row.scope, row.native_ui_language)
        records.setdefault(key, row)

    for operation, step in _FX3U_ZH_LIVE_STEPS:
        retain(TargetEvidence('FX3U/FX3UC', operation, 'verified',
            'gxw-live-native-engineering-20261018/' + step,
            '1.635.0.1', 'live_native_session', 'zh-CN'))
    for cpu, language, source in _SAMPLED_LIVE_CELLS:
        for operation in _SAMPLED_LIVE_OPERATIONS:
            retain(TargetEvidence(cpu, operation, 'verified',
                'gxw-live-sampled18-20261019/' + source + '/cell-audit#' + operation,
                '1.635.0.1', 'live_native_session', language))
    return tuple(records.values())


# Only observed CPU/operation pairs receive headless evidence.
_GX3_HEADLESS_RECEIPTS = {
    "FX5U": {
        "create_ladder": "create-fx5u-ld", "create_st": "create-fx5u-st", "create_fbd": "create-fx5u-fbd_ld",
        "compile": "fx5u_st-rebuild", "save": "fx5u_st-rebuild",
        "cold_reopen": "fx5u_st-cold", "xml_export": "fx5u_st-cold#ExportProjectXml", "simulation": "fx5u_st-sim",
    },
    "R04CPU": {
        "create_ladder": "create-r04cpu-ld", "create_st": "create-r04cpu-st", "create_fbd": "create-r04cpu-fbd_ld",
        "compile": "r04cpu-rebuild", "save": "r04cpu-rebuild",
        "cold_reopen": "r04cpu-cold", "xml_export": "r04cpu-cold#ExportProjectXml", "simulation": "r04cpu-sim",
    },
    "L04HCPU": {"create_ladder": "create-l04hcpu-ld"},
    "R16NCCPU": {"create_ladder": "create-r16nccpu-ld"},
}

_GX3_MATRIX_OPERATIONS = {
    **dict.fromkeys(("create_ladder", "create_st", "create_fbd"), CREATE_LD_ST_FBD_CPUS),
    **dict.fromkeys(("compile", "save", "cold_reopen", "xml_export"), IQF_LD_CPUS | IQR_LD_CPUS),
    "import_declarations": DECLARATION_CPUS,
    "simulation": SIMULATOR_CPUS,
}

DEFAULT_TARGET_SUPPORT = TargetSupportRegistry((
    *_default_live_evidence(),
    *(TargetEvidence(cpu, operation, "verified", "gxworks3-sprint-1.5/" + receipt,
                     GXWORKS3_NATIVE_VERSION, GXWORKS3_HEADLESS_SCOPE)
      for cpu, receipts in _GX3_HEADLESS_RECEIPTS.items() for operation, receipt in receipts.items()),
    *(TargetEvidence(cpu, operation, "verified", f"gxworks3-{GXWORKS3_NATIVE_VERSION}/{cpu}/{operation}",
                     GXWORKS3_NATIVE_VERSION, GXWORKS3_HEADLESS_SCOPE)
      for operation, cpus in _GX3_MATRIX_OPERATIONS.items() for cpu in sorted(cpus)
      if operation not in _GX3_HEADLESS_RECEIPTS.get(cpu, {})),
    *(TargetEvidence(cpu, operation, "verified", f"gxworks3-{GXWORKS3_130_VERSION}/{cpu}/{operation}",
                     GXWORKS3_130_VERSION, GXWORKS3_HEADLESS_SCOPE)
      for cpu in ("FX5U", "R04CPU", "FX5UJ", "R04ENCPU")
      for operation in ("create_fbd", "compile", "save", "cold_reopen", "xml_export", "import_declarations",
                        *(("create_st",) if cpu == "FX5U" else ()),
                        *(("create_ladder", "simulation") if cpu in {"FX5U", "R04CPU"} else ()))),
))


def native_target_catalogue():
    return deepcopy(DEFAULT_TARGET_SUPPORT.catalogue())
