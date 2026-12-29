# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""FX5 intelligent module requirements, distinct from built-in CPU functions.

JY997D55801-AC p.101 names the modules for each form. SH-082452ENG-M
pp.297-299 identifies which CPU and GX Works3 releases support each module.
These are connection requirements, never an indication of installed hardware.
"""
from __future__ import annotations

from typing import NamedTuple


class Compatibility(NamedTuple):
    page: int
    firmware: str | None  # None = first release, not an observed version.
    gx_works3: str
    configurator: str | None = None


_TSN = "FX5-CCLGN-MS"
_FIELD = "FX5-CCLIEF"
_ENET = "FX5-ENET"
_ENET_IP = "FX5-ENET/IP"
_EIP = "FX5-EIP"
_MOTION = ("FX5-40SSC-G", "FX5-80SSC-G")
_POSITION = ("FX5-20PG-P", "FX5-20PG-D")
_U = {
    _TSN: Compatibility(299, "1.210", "1.065T"),
    _FIELD: Compatibility(299, "1.030", "1.025B"),
    _ENET: Compatibility(298, "1.110", "1.050C", "1.00A"),
    _ENET_IP: Compatibility(298, "1.110", "1.050C", "1.00A"),
    _EIP: Compatibility(298, "1.340", "1.120A"),
    **dict.fromkeys(_MOTION, Compatibility(298, "1.230", "1.072A")),
    _POSITION[0]: Compatibility(298, "1.050", "1.035M"),
    _POSITION[1]: Compatibility(298, "1.050", "1.050C"),
}
_UJ = {
    _TSN: Compatibility(299, "1.040", "1.090U"),
    _FIELD: Compatibility(299, None, "1.060N"),
    _ENET: Compatibility(298, None, "1.060N", "1.00A"),
    _ENET_IP: Compatibility(298, None, "1.060N", "1.00A"),
    _EIP: Compatibility(298, "1.100", "1.120A"),
    **dict.fromkeys(_POSITION, Compatibility(298, None, "1.060N")),
}
_PLATFORMS = {"FX5S": {}, "FX5UJ": _UJ, "FX5U": _U, "FX5UC": _U}
# One mnemonic can select a different control block by module. In
# particular, the TSN UINI and CC-Link IE Field UINI are separate chapters.
_FORMS = {
    **{op: {page: (_TSN, _FIELD)} for op, page in zip(
        ("GP.READ", "GP.SREAD", "GP.WRITE", "GP.SWRITE", "GP.SEND", "GP.RECV"),
        (1124, 1130, 1136, 1144, 1152, 1160))},
    **{op: {page: (_ENET, _ENET_IP, _EIP)} for op, page in zip(
        ("GP.OPEN", "GP.CLOSE", "GP.SOCRCV", "GP.SOCSND"), (1166, 1169, 1171, 1173))},
    **{p + ".SLMPSND": {1175: (_TSN, _EIP, *_MOTION)} for p in ("G", "GP")},
    **{p + ".UINI": {1186: (_TSN,), 1192: (_FIELD,)} for p in ("G", "GP")},
    **{p + ".CCPASET": {1189: (_FIELD,)} for p in ("G", "GP")},
    **{op + str(axis): {page: _POSITION} for op, page in (
        ("G.ABRST", 1196), ("GP.PSTRT", 1200), ("GP.TEACH", 1203)) for axis in (1, 2)},
    "GP.PFWRT": {1206: _POSITION}, "GP.PINIT": {1209: _POSITION},
}


def module_requirements(opcode, model, *, page=None):
    """Return the complete alternatives for one instruction, or None out of scope."""
    if not isinstance(opcode, str) or not isinstance(model, str):
        return None
    name = opcode.upper().replace("_", ".")
    cpu = model.upper().removesuffix("CPU")
    if name not in _FORMS or cpu not in _PLATFORMS:
        return None
    allowed = _PLATFORMS[cpu]
    branches = []
    references = {297}
    for start, modules in _FORMS[name].items():
        if page is not None and start != page:
            continue
        references.update(_U[m].page for m in modules)
        compatible = {}
        for part in modules:
            if part not in allowed:
                continue
            item = allowed[part]
            compatible[part] = {
                "cpu_firmware_minimum": item.firmware or "first_release",
                "gx_works3_minimum": item.gx_works3,
            }
            if item.configurator:
                tool = "certificate_configuration" if part == _ENET else "ethernet_ip_configuration"
                compatible[part][tool + "_minimum"] = item.configurator
        branch = {"pdf_page": start, "compatible_modules": compatible,
                  "excluded_modules": [part for part in modules if part not in allowed]}
        if compatible:
            # AC p.1186 gives the TSN form a single range rather than
            # the separate UJ row in the other positioning-number tables.
            branch["module_position"] = {"minimum": 1, "maximum": 8 if cpu == "FX5UJ" and start != 1186 else 16}
        branches.append(branch)
    if not branches:
        return None
    return {"native_opcode": name, "model": cpu, "branches": branches,
            "instruction_manual": "jy997d55801ac", "module_table": 101,
            "hardware_manual": "sh082452engm",
            "hardware_pages": sorted(references),
            "module_possible": any(b["compatible_modules"] for b in branches)}


def module_guidance(data):
    """State the hardware requirement even when a caller only reads one result."""
    cpu, op = data["model"], data["native_opcode"]
    if not data["module_possible"]:
        return f"{cpu} 无法连接 {op} 要求的智能模块。此限制仅针对该模块指令。"
    parts = dict.fromkeys(m for branch in data["branches"] for m in branch["compatible_modules"])
    return (f"{op} 需要 {cpu} 外接 " + "、".join(parts) +
            " 中的对应模块。请核对所选模块、安装号、CPU 固件与 GX Works3 版本。")
