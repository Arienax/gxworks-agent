# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Dispatch offline project inspection from a filename and container header."""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Protocol

from gx3.models import GX3FormatError, GX3ProtectionError, GX3_PROTECTION_CODES
from gxw.container import CFB_SIGNATURE
from gxw.protection import GXWProtectionError, GXW_PROTECTION_CODES
from plc.target_identity import PLATFORM_GXWORKS2, PLATFORM_GXWORKS3

ProjectContainerKind = Literal["gxw", "gx3"]

_GX3_SIGNATURES = (b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c")
PROTECTION_ERRORS = (GXWProtectionError, GX3ProtectionError)


def protection_error(code):
    """Reconstruct a local, sanitized denial from a tool or loopback response."""
    if isinstance(code, str):
        if code in GXW_PROTECTION_CODES:
            return GXWProtectionError(code)
        if code in GX3_PROTECTION_CODES:
            return GX3ProtectionError(code)
    return None


class OfflineProjectProtocol(Protocol):
    def inspect_offline_project(self, raw: bytes, program: str | None = None) -> dict:
        """Read project metadata and optionally select a program."""
        ...


def detect_project_container(raw: bytes, *, filename: str | Path | None = None) -> ProjectContainerKind | None:
    """Recognize an engineering container candidate without opening it."""
    extension = Path(filename).suffix.lower() if filename is not None else ""
    if raw.startswith(CFB_SIGNATURE) and extension in {"", ".gxw"}:
        return "gxw"
    if raw.startswith(_GX3_SIGNATURES) and extension in {"", ".gx3"}:
        return "gx3"
    return None


def inspect_project_container(raw: bytes, program: str | None = None, *,
                              filename: str | Path | None = None) -> dict:
    """Dispatch offline project inspection by container signature."""
    kind = detect_project_container(raw, filename=filename)
    if kind == "gxw":
        from gxw import offline_project
        reader: OfflineProjectProtocol = offline_project
        return {**reader.inspect_offline_project(raw, program),
                "format": kind, "platform": PLATFORM_GXWORKS2, "status": "inspected"}
    if kind == "gx3":
        from gx3 import offline_project

        platform = {"format": kind, "platform": PLATFORM_GXWORKS3}
        try:
            return {**offline_project.inspect_offline_project(raw, program), **platform, "status": "inspected"}
        except GX3ProtectionError as error:
            return {**platform, "status": error.status, "code": error.code, "message": str(error)}
        except GX3FormatError as error:
            return {**platform, "status": "unreadable", "message": str(error)}
    return {"format": None, "platform": None, "status": "unrecognized_container",
            "message": "The project filename and container signature do not identify a GXW or GX3 project."}
