# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Source and database device spellings use the same CPU numbering profile."""
from plc.device_profiles import SOURCE_DEVICE_PROFILES

# Verified DEVICE_DATA code/prefix pairs. LD additionally has its own symbol for LZ.
DEV_CODES = {
    1: "M", 2: "SM", 16: "X", 17: "Y", 32: "D", 33: "SD", 39: "R",
    40: "ZR", 48: "W", 49: "SW", 66: "T", 70: "C", 74: "ST",
    82: "LT", 86: "LC", 90: "LST",
}

DEVICE_PREFIXES = frozenset(DEV_CODES.values()) | {"LZ", "TC"}
_HEX_DIGITS = "0123456789ABCDEF"
_MODEL_NUMBERED = {"X", "Y", "B", "SB", "W", "SW", "DX", "DY", "FX", "FY"}


def device_radix(cpu, prefix):
    profile = SOURCE_DEVICE_PROFILES.get(cpu)
    if profile is None and prefix in _MODEL_NUMBERED:
        return None
    return (profile or {}).get("radices", {}).get(prefix, 10)


def format_device(cpu, prefix, number, bit=None):
    radix = device_radix(cpu, prefix)
    if radix is None and number != 0:
        return None
    radix = radix or 10
    digits = format(number, {8: "o", 10: "d", 16: "X"}[radix])
    return f"{prefix}{digits}" if bit is None else f"{prefix}{digits}.{bit:X}"


def format_ld_device(cpu, prefix, number, bit=None):
    # GX Works3 1.128.0.1 stores the displayed FX5U X/Y octal digits in
    # hexadecimal nibbles in LDDB. Its DC table stores the octal ordinal.
    if cpu == "FX5U" and prefix in {"X", "Y"}:
        if bit is not None:
            return None
        try:
            number = int(format(number, "X"), 8)
        except ValueError:
            return None
    return format_device(cpu, prefix, number, bit)


def ld_device_number(cpu, prefix, number):
    if cpu == "FX5U" and prefix in {"X", "Y"}:
        return int(format(number, "o"), 16)
    return number


def split_device(cpu, text):
    base, separator, bit = text.upper().partition(".")
    if separator and (len(bit) != 1 or bit not in _HEX_DIGITS):
        return None
    prefixes = DEVICE_PREFIXES | SOURCE_DEVICE_PROFILES.get(cpu, {}).get("device_limits", {}).keys()
    for prefix in sorted(prefixes, key=lambda value: (-len(value), value)):
        if not base.startswith(prefix):
            continue
        digits = base[len(prefix):]
        radix = device_radix(cpu, prefix)
        if radix is None:
            if digits and all(char == "0" for char in digits):
                radix = 10
            else:
                continue
        if digits and all(char in _HEX_DIGITS[:radix] for char in digits):
            return prefix, int(digits, radix), int(bit, 16) if separator else None
    return None


def canonical_device(cpu, text):
    address = split_device(cpu, text)
    return format_device(cpu, *address) if address else None
