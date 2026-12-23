# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Transport-neutral tool messages shared by model providers and runtimes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Any = field(default_factory=dict)
    defer_read: bool = False


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: str
    data: Mapping[str, Any] = field(default_factory=dict)
    is_error: bool = False


__all__ = ["ToolCall", "ToolResult"]
