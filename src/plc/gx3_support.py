# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""CPU coverage and historical validation of GX Works3 workflows."""

# These file versions describe past runs. Runtime admission uses the active
# editor, CPU catalog and native round trip, independently of this evidence.
GXWORKS3_NATIVE_VERSION = "1.128.0.1"
GXWORKS3_130_VERSION = "1.130.0.1"
_VERSION_EVIDENCE = {
    GXWORKS3_NATIVE_VERSION: frozenset({"import", "fbd", "live_st", "protected_defaults"}),
    GXWORKS3_130_VERSION: frozenset({"import", "fbd", "live_st"}),
}


def gx3_previously_verified(version: str | None, operation: str) -> bool:
    """Report version-level history separately from the current operation's result."""
    return operation in _VERSION_EVIDENCE.get(version, ())


# iQ-F X/Y store the displayed octal digits in the nibbles of LDDB operands.
# The device comment database stores the octal ordinal instead.
IQF_LD_CPUS = frozenset({"FX5S", "FX5U", "FX5UC", "FX5UJ"})
IQR_LD_CPUS = frozenset({
    "R00CPU", "R01CPU", "R02CPU", "R04CPU", "R08CPU", "R16CPU", "R32CPU", "R120CPU",
    "R04ENCPU", "R08ENCPU", "R16ENCPU", "R32ENCPU", "R120ENCPU",
    "R08PCPU", "R16PCPU", "R32PCPU", "R120PCPU",
})
LD_M8000_UNAVAILABLE = IQF_LD_CPUS
IQR_PLAIN_PULSE_CPUS = IQR_LD_CPUS

# GX Works3 natively saves these blank projects in an encrypted container.
PROTECTED_DEFAULT_CPUS = frozenset({
    "R08PSFCPU", "R16PSFCPU", "R32PSFCPU", "R120PSFCPU",
    "R08SFCPU", "R16SFCPU", "R32SFCPU", "R120SFCPU",
})
CREATE_LD_ST_FBD_CPUS = IQF_LD_CPUS | IQR_LD_CPUS | PROTECTED_DEFAULT_CPUS
DECLARATION_CPUS = IQF_LD_CPUS | IQR_LD_CPUS
SIMULATOR_CPUS = IQF_LD_CPUS | IQR_LD_CPUS
SIMULATOR_SCENARIO_TIMEOUT = 180
SIMULATOR_SCENARIO_TIMEOUT_RANGE = (15, 300)
