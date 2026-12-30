# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Format errors and coverage shared by the GX3 readers."""
from dataclasses import dataclass
from typing import Literal


class GX3FormatError(ValueError):
    """The archive or a project record cannot be decoded faithfully."""


_PROTECTION_MESSAGES = {
    "GX3_PROTECTED": "工程容器受保护，已拒绝读取。",
    "GX3_BLOCK_PASSWORD_PROTECTED": "工程包含设置了块口令的程序部件，已拒绝读取。",
    "GX3_PROTECTION_UNKNOWN": "无法确认工程的块口令状态，已拒绝读取。请检查本机 GX Works3 和无头适配器版本。",
}
GX3_PROTECTION_CODES = frozenset(_PROTECTION_MESSAGES)


class GX3ProtectionError(GX3FormatError):
    """A classified denial. Never include archive paths or native object names."""

    def __init__(self, code="GX3_PROTECTED"):
        super().__init__(_PROTECTION_MESSAGES[code])
        self.code = code
        self.status = "unreadable" if code == "GX3_PROTECTION_UNKNOWN" else "protected"


@dataclass(frozen=True)
class AnalysisState:
    status: Literal["checked", "partial", "unsupported", "unreadable"] = "checked"
    reasons: tuple[str, ...] = ()


def project_coverage(states):
    reasons = tuple(dict.fromkeys(reason for state in states for reason in state.reasons))
    return AnalysisState("partial", reasons) if reasons else AnalysisState()
