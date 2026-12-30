# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Keep motion lookup requests, locations and scoped evidence distinct."""
from __future__ import annotations

from collections.abc import Mapping

from knowledge.motion_intent import MOTION_TERMS


# Values of the typed operation field in the instruction owners. A chapter
# title, alias, device address or incidental mention cannot establish a rule.
_OPERATIONS = {
    "relative_move": "relative_positioning",
    "one_speed_positioning_incremental": "relative_positioning",
    "absolute_move": "absolute_positioning",
    "one_speed_positioning_absolute": "absolute_positioning",
    "mechanical_zero_return": "zero_return",
    "interrupt_fixed_feed": "interrupt_positioning",
    "one_speed_interrupt_constant_quantity_feed": "interrupt_positioning",
    "variable_speed_operation": "variable_speed_pulse_output",
    "variable_speed_pulse": "variable_speed_pulse_output",
    "pulse_output_with_forward_rotation_only": "pulse_output",
}


def _operation(value):
    operation = value.get("operation")
    if operation == "positioning" and value.get("reference") in {"relative", "absolute"}:
        return value["reference"] + "_positioning"
    if operation == "pulse_output" and value.get("profile") == "acceleration_deceleration":
        return "ramped_pulse_output"
    return _OPERATIONS.get(operation, operation)


def instruction_rules(record, goals, *, plc_model, language):
    """Read applicable facts after CPU, language and dependency projection."""
    from knowledge.structured_facts import authored_packet
    from knowledge.fact_corpus import public_source_ref
    from knowledge.scope import scope_matches
    packet = authored_packet(record) or {}
    owner = packet.get("value") or {}
    opcode = record.get("instruction_opcode")
    if not opcode or packet.get("kind") != "instruction" or owner.get("opcode") != opcode:
        return []
    requested = {g["target"].lower(): g.get("qualifiers", {}) for g in goals}
    rules = []
    for fact in owner.get("facts", ()):
        scope = fact.get("scope") or {}
        value = fact.get("value")
        if (fact.get("dimension") not in {"effects.documented_operation", "effects.result_rule", "effects.positioning"}
                or fact.get("status") != "source_verified" or fact.get("verification") != "source_checked"
                or fact.get("selection_applicability") != "applicable" or not isinstance(value, Mapping)
                or not scope.get("models") or not scope_matches(scope["models"], plc_model)
                or opcode not in scope.get("forms", ())
                or language and scope.get("languages") and language not in scope["languages"]):
            continue
        role = _operation(value)
        if role not in MOTION_TERMS:
            continue
        roles = {role}
        if role in {"relative_positioning", "absolute_positioning"}:
            roles.add("positioning")
        if role in {"ramped_pulse_output", "variable_speed_pulse_output"}:
            roles.add("pulse_output")
        if role == "variable_speed_pulse_output":
            roles.add("variable_speed")
        # A verified single-axis operation does not prove group coordination.
        refs = list(dict.fromkeys(public_source_ref(s) for s in fact.get("sources", ())
                                  if s.get("manual_id") and s.get("revision") and s.get("pdf_pages")))
        if not refs:
            continue
        for target in sorted(roles & requested.keys()):
            qualifiers = requested[target]
            if role in qualifiers.get("excluded_actions", ()):
                continue
            path = qualifiers.get("path")
            if target == "path_interpolation" and path and value.get("path") != path:
                continue
            rule = {"target": target.upper(), "opcode": opcode, "dimension": fact["dimension"],
                    "operation": role, "source_refs": refs}
            if rule not in rules:
                rules.append(rule)
    return rules


def motion_candidates(goals, *, plc_model, task_type, language, excluded, project_mode=None,
                      instance_context=None, version=None):
    """Read possible owners, retaining the operation and its source as advisory evidence."""
    from knowledge.motion_manuals import matching_instruction_names
    from knowledge.structured_facts import resolve_instruction_records
    roles = [g["target"].lower() for g in goals]
    if "positioning" in roles:
        roles.extend(("relative_positioning", "absolute_positioning"))
    path = next((g["qualifiers"]["path"] for g in goals if g.get("qualifiers", {}).get("path")), "")
    names = matching_instruction_names(roles, plc_model=plc_model, language=language, path=path)
    names = [name for name in names if name not in excluded]
    if not names:
        return []
    matches = []
    for row in resolve_instruction_records(names, plc_model=plc_model, task_type=task_type,
                                           language=language, project_mode=project_mode,
                                           instance_context=instance_context, version=version):
        rules = instruction_rules(row, goals, plc_model=plc_model, language=language)
        if rules and row["instruction_opcode"] not in excluded:
            matches.append({**row, "_origin": "candidate", "motion_rules": rules})
    # One entry per requested operation before alternative forms.
    priority = {}
    for goal in goals:
        match = next((row for row in matches if any(r["target"] == goal["target"] for r in row["motion_rules"])), None)
        if match:
            priority[match["id"]] = match
    return [*priority.values(), *(row for row in matches if row["id"] not in priority)]


def motion_report(intent, goals, references, *, facets, available, missing="no_matching_chapter"):
    locations = []
    located = set()
    for ref in references:
        topics = ref.get("motion_topics", ())
        if topics:
            located.update(topics)
            locations.append({k: ref[k] for k in (
                "source_ref", "manual_id", "revision", "pdf_pages", "section", "motion_topics")})
    issues = []
    for name in facets:
        reason = "manual_not_read" if name in located else "outside_top_k" if name in available else missing
        issues.append({"target": name.upper(), "reason": reason})
    if intent.needs_clarification:
        issues.append({"target": "COORDINATION", "reason": "ambiguous_synchronization"})
    return {"intent": intent.as_dict(), "targets": [g["target"] for g in goals],
            "manual_locations": locations, "read_pages": [], "verified_rules": [], "unresolved": issues}


def with_delivered_rules(report, records):
    """A verified operation covers that operation alone, never unread I/O or hardware pages."""
    rules = []
    for row in records:
        for rule in row.get("motion_rules", ()):
            if rule["target"] in report["targets"] and rule not in rules:
                rules.append(rule)
    verified = {rule["target"] for rule in rules}
    issues = [item for item in report["unresolved"] if item["target"] not in verified]
    previous = {rule["target"] for rule in report["verified_rules"]}
    issues.extend({"target": target, "reason": "operation_not_delivered"} for target in sorted(previous - verified))
    return {**report, "verified_rules": rules, "unresolved": issues}
