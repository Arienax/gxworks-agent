# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Registered CPU target identity: menu identities, their members and their series.

Only identity lives here: which spellings name a saved CPU menu option, which concrete
CPUs a merged option covers, which series a CPU belongs to and which targets carry no
program source. GX Works2 representation - native version, multilingual series labels,
CSV PLC-info headers - stays in :mod:`gxworks2.project_profiles`, which builds its
profiles from this catalogue so the project keeps one table.

This is storage/identity metadata. It never states that a CPU is supported, callable or
generated for; see :mod:`plc.target_support` for that.
"""
from __future__ import annotations

from functools import lru_cache
import re
import unicodedata
from typing import Any, NamedTuple, Optional, Tuple

SERIES_Q = "Q"
SERIES_L = "L"
SERIES_FX = "FX"
SERIES_IQF = "iQ-F"
SERIES_IQR = "iQ-R"
SERIES_LH = "LH"
SERIES_NC = "NC"
SERIES_MX = "MX"

PLATFORM_GXWORKS2 = "gxworks2"
PLATFORM_GXWORKS3 = "gxworks3"

Q_CPUS = (
    "Q00J", "Q00UJ", "Q00", "Q00U", "Q01", "Q01U", "Q02/Q02H", "Q02PH", "Q02U",
    "Q03UD", "Q03UDE", "Q03UDV", "Q04UDH", "Q04UDEH", "Q04UDV", "Q04UDPV",
    "Q06H", "Q06PH", "Q06UDH", "Q06UDEH", "Q06UDV", "Q06UDPV", "Q10UDH",
    "Q10UDEH", "Q12H", "Q12PH", "Q12PRH", "Q13UDH", "Q13UDEH", "Q13UDV",
    "Q13UDPV", "Q20UDH", "Q20UDEH", "Q25H", "Q25PH", "Q25PRH", "Q26UDH",
    "Q26UDEH", "Q26UDV", "Q26UDPV", "Q50UDEH", "Q100UDEH",
    "QJ72LP25/QJ72BR15(RemoteI/O)",
)
L_CPUS = ("L02S/L02S-P", "L02/L02-P", "L06/L06-P", "L26/L26-P", "L26-BT/L26-PBT",
          "LJ72GF15-T2", "LJ72MS15")
FX_CPUS = ("FX0S/FX0", "FX0N", "FX1", "FX1S", "FX1N/FX1NC", "FXU/FX2C",
           "FX2N/FX2NC", "FX3S", "FX3G/FX3GC", "FX3U/FX3UC")

#: Registered menu identities grouped by series, in catalogue order.
CPU_GROUPS = ((SERIES_Q, Q_CPUS), (SERIES_L, L_CPUS), (SERIES_FX, FX_CPUS))

#: Menu options that expose parameter navigation without a program source.
GX3_PARAMETER_ONLY = ("RJ72GF15-T2", "RJ72GF15-T2(SR)", "RJ72GF15-T2(LR)")
PARAMETER_ONLY = frozenset({"QJ72LP25/QJ72BR15(RemoteI/O)", "LJ72GF15-T2", "LJ72MS15", *GX3_PARAMETER_ONLY})

#: Identities the project knows without a GX Works2 creation option.
# Keep Core identities queryable without borrowing native FX step rules.
CORE_ONLY_TARGETS = {cpu: SERIES_FX + "5U" for cpu in ("FX5S", "FX5UJ", "FX5U", "FX5UC")}

GX3_CPU_GROUPS = (
    (SERIES_IQF, tuple(CORE_ONLY_TARGETS)),
    (SERIES_IQR, (
        "R00CPU", "R01CPU", "R02CPU", "R04CPU", "R08CPU", "R16CPU", "R32CPU", "R120CPU",
        "R04ENCPU", "R08ENCPU", "R16ENCPU", "R32ENCPU", "R120ENCPU",
        "R08PCPU", "R16PCPU", "R32PCPU", "R120PCPU",
        "R08PSFCPU", "R16PSFCPU", "R32PSFCPU", "R120PSFCPU",
        "R08SFCPU", "R16SFCPU", "R32SFCPU", "R120SFCPU",
        *GX3_PARAMETER_ONLY,
    )),
    (SERIES_LH, ("L04HCPU", "L08HCPU", "L16HCPU", "L32HCPU")),
    (SERIES_NC, ("R16NCCPU",)),
    (SERIES_MX, (
        "MX-R", "MX-F",
        "MXR-Z500", "MXR500-64", "MXR500-128", "MXR500-256",
        "MXR300-0", "MXR300-16", "MXR300-32", "MXR300-64",
        "MXF100-8", "MXF100-8-EC", "MXF100-16", "MXF100-16-EC",
        "MXF100S-0", "MXF100S-8", "MXF100S-16",
    )),
)
_GX3_IDENTITIES = {cpu: (series, cpu) for series, cpus in GX3_CPU_GROUPS for cpu in cpus}
_GX3_ALIASES = {cpu.removesuffix("CPU"): cpu for cpu in _GX3_IDENTITIES if cpu.endswith("CPU")}
_GX3_ALIASES.update({cpu + "CPU": cpu for cpu in CORE_ONLY_TARGETS})
# IB-1501452(ENG)-G, PDF p. 29, names the CNC module in the C80 system.
_GX3_ALIASES["R16NCCPU-S1"] = "R16NCCPU"

REMOTE_IO_SUFFIX = "(REMOTEI/O)"


def _key(value: Any) -> str:
    return str(value or "").strip().upper()


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """menu spelling -> (series, owning menu identity), members included."""
    catalog = {}
    for series, cpus in CPU_GROUPS:
        for cpu in cpus:
            catalog[_key(cpu)] = (series, cpu)
            # The suffix is written "(RemoteI/O)" in the menu, so strip it on the
            # normalised spelling instead of the literal one.
            for member in _key(cpu).removesuffix(REMOTE_IO_SUFFIX).split("/"):
                catalog.setdefault(_key(member), (series, cpu))
    return catalog


@lru_cache(maxsize=1)
def known_menu_identities() -> frozenset:
    """Registered CPU identities, including both saved Remote I/O spellings."""
    names = set()
    for _series, cpus in CPU_GROUPS:
        for cpu in cpus:
            text = cpu.strip().upper()
            names.add(text)
            names.add(text.removesuffix(REMOTE_IO_SUFFIX))
    names.update(_GX3_IDENTITIES)
    return frozenset(name for name in names if name)


def target_members(plc_model: Any) -> Tuple[str, ...]:
    """Concrete members of one target identity, including merged menu options."""
    text = _key(plc_model).removesuffix(REMOTE_IO_SUFFIX)
    return tuple(part for part in (piece.strip() for piece in text.split("/")) if part)


def target_identity_state(plc_model: Any) -> Tuple[Optional[Tuple[str, ...]], Optional[str]]:
    """Members of one saved CPU menu option, or the reason this identity is none.

    A merged identity has to name a saved menu option as a whole: every part being
    a real CPU is not enough (``FX3U/FX1S`` is not a menu option), and a trailing
    slash names nothing. Core width resolution and the knowledge query both ask
    this, so one spelling of a target has one answer.
    """
    merged_text = ("" if isinstance(plc_model, (list, tuple))
                   else str(plc_model or "").strip().upper())
    if isinstance(plc_model, (list, tuple)):
        # An explicit member list is an internal convenience only.
        members = tuple(str(part).strip().upper() for part in plc_model if str(part).strip())
    else:
        members = target_members(plc_model)
    if members:
        merged = "/".join(members)
        spelling = merged_text.removesuffix(REMOTE_IO_SUFFIX).replace(" ", "")
        if spelling != merged:
            return None, (f"Unsupported CPU identity spelling {merged_text!r}: "
                          "it is not a saved CPU menu option")
        if len(members) > 1 and merged not in known_menu_identities():
            return None, (f"Unsupported merged CPU identity {merged_text or merged!r}: "
                          "it is not a saved CPU menu option")
    if not members:
        return None, "A stored step width needs the saved CPU identity"
    return tuple(_GX3_ALIASES.get(member, member) for member in members), None


def target_series(plc_model: Any) -> Optional[Tuple[str, str]]:
    """GX Works2 ``(series, owning menu identity)`` for a menu or member."""
    return _catalog().get(_key(plc_model))


def gx3_target_identity(plc_model: Any) -> Optional[Tuple[str, str]]:
    """GX Works3 ``(series, canonical CPU)`` for a registered identity or alias."""
    if not isinstance(plc_model, str):
        return None
    key = _key(unicodedata.normalize("NFKC", plc_model))
    return _GX3_IDENTITIES.get(_GX3_ALIASES.get(key, key))


class Gx3NativeMenuAlias(NamedTuple):
    name: str
    series: int
    cpu: int


def gx3_native_menu_alias(plc_model: Any) -> Optional[Gx3NativeMenuAlias]:
    """Native menu for a distinct member that shares another CPU's menu entry."""
    if gx3_target_identity(plc_model) == (SERIES_IQF, "FX5UC"):
        return Gx3NativeMenuAlias("FX5U", 11, 528)
    return None


def target_platform(plc_model: Any) -> Optional[str]:
    identity = reference_target_identity(plc_model)
    if identity in _GX3_IDENTITIES:
        return PLATFORM_GXWORKS3
    if identity is not None:
        return PLATFORM_GXWORKS2
    return None


def target_dialect_profile(plc_model: Any) -> dict:
    """Engineering language metadata for a registered target."""
    platform = target_platform(plc_model)
    if platform == PLATFORM_GXWORKS2:
        return {"engineering_platform": platform, "project_model": "simple_structured",
                "st_dialect": "gx2_legacy", "fbd_mode": "structured_fbd",
                "inline_st_supported": False}
    if platform is None:
        return {}
    series, _ = gx3_target_identity(plc_model)
    # SH-081215ENG-AV, PDF pp. 120 (project creation), 400–401 (inline ST), 442 (FBD/LD).
    profile = {"engineering_platform": platform, "project_model": "unified_iec_label",
               "st_dialect": "gx3_strict", "fbd_mode": "fbd_ld_unified",
               "inline_st_supported": True}
    if is_parameter_only(plc_model):
        profile.update(inline_st_supported=False, allowed_languages=())
    elif series == SERIES_NC:
        # SH-081215ENG-AV, PDF p. 40, section 1.7.
        profile.update(inline_st_supported=False, allowed_languages=("ladder",),
                       labels_transferred_to_cpu=False, device_ladder_primary=True)
    return profile


def execution_target_member(source_model, selected_model):
    """Refine a native menu identity to the project's concrete CPU member."""
    selected = _key(selected_model)
    menu = target_series(source_model)
    if menu and selected in target_members(source_model) and target_series(selected) == menu:
        return selected
    return source_model


def is_parameter_only(plc_model: Any) -> bool:
    resolved = target_series(plc_model) or gx3_target_identity(plc_model)
    return bool(resolved and resolved[1] in PARAMETER_ONLY)


def target_family(plc_model: Any) -> Optional[str]:
    """CPU family, including the existing FX5U key used by Core callers."""
    key = _key(plc_model)
    identity = _GX3_ALIASES.get(key, key)
    if identity in CORE_ONLY_TARGETS:
        return CORE_ONLY_TARGETS[identity]
    resolved = target_series(identity) or gx3_target_identity(identity)
    return resolved[0] if resolved else None


def reference_target_identity(value: Any) -> Optional[str]:
    """Known hardware spellings for reference queries, without creation admission.

    Resolve every member before admitting a merged identity as a whole. A valid
    member must never hide an unknown member or turn a group into one CPU.
    """
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).strip().upper()
    text = re.sub(r"\s*\(\s*REMOTE\s*I\s*/?\s*O\s*\)$", REMOTE_IO_SUFFIX, text)
    remote = text.endswith(REMOTE_IO_SUFFIX)
    parts = text.removesuffix(REMOTE_IO_SUFFIX).split("/")
    members = []
    for part in parts:
        member = part.strip()
        if target_family(member) is None:
            member = re.sub(r"CPU(?:-T)?$", "", member).strip()
            if member not in CORE_ONLY_TARGETS and (member in _GX3_ALIASES or member in _GX3_IDENTITIES):
                return None
        if not member or target_family(member) is None:
            return None
        members.append(_GX3_ALIASES.get(member, member))
    identity = "/".join(members) + (REMOTE_IO_SUFFIX if remote else "")
    if remote and identity not in known_menu_identities():
        return None
    resolved, reason = target_identity_state(identity)
    return identity if resolved and reason is None else None
