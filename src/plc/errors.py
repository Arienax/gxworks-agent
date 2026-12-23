# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Errors shared by deterministic patch validation and artifact delivery."""

class DebugLoopError(RuntimeError):
    """A deterministic Debug/Patch boundary rejected an operation."""
