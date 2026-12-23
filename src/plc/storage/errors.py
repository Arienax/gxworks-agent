# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""The computation error every storage rule raises.

Project-file writers convert it to their own format error at their boundary, so the
shared rules never import a project byte reader or writer.
"""
from __future__ import annotations


class StorageRuleError(ValueError):
    """A storage form or encoding this rule set cannot describe."""

class StorageFramingError(StorageRuleError):
    """An encoded operand whose token framing could not be read."""

