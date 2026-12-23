# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Format errors and coverage shared by the GX3 readers."""
from dataclasses import dataclass
from typing import Literal


class GX3FormatError(ValueError):
    """The archive or a project record cannot be decoded faithfully."""


class GX3ProtectionError(GX3FormatError):
    """Archive metadata indicates password protection."""


@dataclass(frozen=True)
class AnalysisState:
    status: Literal["checked", "partial", "unsupported", "unreadable"] = "checked"
    reasons: tuple[str, ...] = ()


def project_coverage(states):
    reasons = tuple(dict.fromkeys(reason for state in states for reason in state.reasons))
    return AnalysisState("partial", reasons) if reasons else AnalysisState()
