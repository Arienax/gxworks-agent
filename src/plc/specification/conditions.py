# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Derive bit predicates from confirmed bindings, never from proposal prose.

These are level tests, not a circuit design, edge detector or acceptance gate.
Callers supply the current canonical snapshot; nothing is cached or allocated.
"""
from __future__ import annotations

from collections.abc import Mapping

from plc.device_identity import canonical_device


def external_input_bindings(bindings):
    """Explicit roles only; a mentioned address or a label is not an input."""
    for row in bindings if isinstance(bindings, (list, tuple)) else ():
        if not isinstance(row, Mapping):
            continue
        kind = str(row.get('kind') or '').upper()
        role = str(row.get('role') or '').lower()
        if kind == 'X' or kind in {'M', 'S'} and role in {'input', 'start', 'stop', 'interlock'}:
            yield row


def generation_input_conditions(bindings, *, plc_model="FX3U"):
    """Return settled input predicates plus unresolved identities, without edits.

    Only explicitly typed input bindings participate. In particular a word
    register or an output with an active_level is not a boolean input. A stop
    action at bit=0 means its *inactive* level permits running. Other roles do
    not acquire a stop/interlock meaning from their name or address.
    """
    settled, unresolved = [], []
    eligible = list(external_input_bindings(bindings))
    for index, row in enumerate(bindings if isinstance(bindings, (list, tuple)) else ()):
        if not isinstance(row, Mapping):
            continue
        kind = str(row.get("kind") or "").upper()
        role = str(row.get("role") or "").lower()
        # X is a physical input. M/S are considered only when the binding has
        # an explicit input role, never by scanning a human-readable label.
        if row not in eligible:
            continue
        identity = str(row.get("binding_id") or f"io_bindings[{index}]")
        address = canonical_device(row.get("address"))
        has_level_fact = "active_level" in row or "inactive_level" in row
        if not has_level_fact:
            # A generic I/O identity is still a valid confirmed binding. Only
            # bindings that actually carry electrical-level metadata participate
            # in predicate materialization or unresolved-level diagnostics.
            continue
        level = row.get("active_level")
        inactive = row.get("inactive_level")
        valid_level = type(level) is int and level in (0, 1)
        valid_address = (isinstance(address, str) and address.startswith(kind)
                         and address[len(kind):].isdigit())
        if valid_address:
            from plc.validation import parse_device_address
            valid_address = parse_device_address(address, plc_model) is not None
        if not valid_address or not valid_level or (
            inactive is not None and (type(inactive) is not int or inactive != 1 - level)
        ):
            unresolved.append(identity)
            continue
        active = ("NO " if level else "NC ") + address
        inactive_test = ("NC " if level else "NO ") + address
        result = {"binding_id": identity, "address": address,
                  "active_level": level, "inactive_level": 1 - level,
                  "active_when": active, "inactive_when": inactive_test}
        label = row.get("label", row.get("name"))
        if isinstance(label, str) and label.strip():
            result["label"] = label.strip()
        if role:
            result["role"] = role
        if role == "stop":
            result["run_permit_when"] = inactive_test
        settled.append(result)
    return {"level_predicates": settled, "unresolved_input_bindings": unresolved}
