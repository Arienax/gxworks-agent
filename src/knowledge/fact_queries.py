# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Explicit fact-query routing; these predicates never affect broad RRF."""
from __future__ import annotations

import re
import copy
from collections.abc import Mapping

from knowledge.text_matching import normalize_text, PRODUCT_TERM_RE
from knowledge.analysis_router import positive_requirement_text
from knowledge.motion_intent import LITERAL_NAMES, excludes_motion, motion_intent, rejects_motion_control


def motion_requirement(query):
    """Use the process request before a narrowed fact query or generated suggestions."""
    metadata = getattr(query, "metadata", {})
    for key in ("motion_requirement", "discovery_requirement", "capability_requirement"):
        if metadata.get(key):
            return metadata[key]
    return query


def motion_language(query, language=None):
    """Follow the same language choice as a normal instruction read."""
    from knowledge.instruction_presentation import instruction_delivery_languages
    mode = language or getattr(query, "metadata", {}).get("target_mode")
    if mode:
        return str(mode).casefold()
    from knowledge.structured_facts import query_languages
    text = positive_requirement_text(motion_requirement(query))
    requested = query_languages(text)
    return next(iter(requested)) if len(requested) == 1 else instruction_delivery_languages(text)[-1]


def process_lookup_query(query):
    """Keep compiled examples out of the user's motion request, including direct Python reads."""
    from knowledge.evidence import KnowledgeQuery
    metadata = getattr(query, "metadata", {})
    if not metadata or metadata.get("repair_scope") or metadata.get("semantic_function"):
        return query
    text = motion_requirement(query)
    if text == query or not (motion_intent(text).active or excludes_motion(text)):
        return query
    return KnowledgeQuery(text, precompiled=True, metadata=metadata, truncated=getattr(query, "truncated", False))


def scoped_fact_targets(query, targets, *, plc_model, language=None, confirmed_spec=None):
    """Reconcile an existing fact plan with the active process and its exclusions."""
    from knowledge.analysis_router import excluded_instruction_names
    from knowledge.query_vocabulary import exact_instruction_targets
    targets = exact_instruction_targets(targets)
    metadata = getattr(query, "metadata", {})
    if metadata.get("repair_scope") or metadata.get("semantic_function"):
        return targets
    requirement = motion_requirement(query)
    intent = motion_intent(requirement)
    if not (intent.active or excludes_motion(requirement)):
        return targets
    excluded = set(targets.get("_excluded_instructions", ())) | excluded_instruction_names(requirement)
    origins = targets.get("_instruction_origins") or {}
    withdrawn = rejects_motion_control(requirement)
    retained = []
    for row in targets.get("instructions", ()):
        name = row["opcode"]
        if name in LITERAL_NAMES:
            if withdrawn:
                excluded.add(name)
            elif origins.get(name) == "named" and name not in intent.literals:
                # An earlier query may have been compiled from a suggested
                # implementation. The current text owns literal names.
                continue
        if name not in excluded:
            if not row.get("base_opcode"):
                from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
                form = DEFAULT_INSTRUCTION_REGISTRY.resolve_form(name, cpu=plc_model)
                row = {**row, "base_opcode": getattr(form, "base_mnemonic", name)}
            retained.append(row)
    goals = positioning_targets(query, plc_model=plc_model, confirmed_spec=confirmed_spec, language=language)
    # A legacy plan can be the only carrier of an already bound wiring
    # question. Preserve that context for the same CPU and products.
    for goal in goals:
        if goal["target"] != "DIRECTION_OUTPUT_ASSIGNMENT" or goal.get("hardware_context") is not None:
            continue
        previous = next((old for old in targets.get("positioning", ()) if all(
            old.get(k) == goal[k] for k in ("target", "plc_model", "products"))), None)
        if previous:
            goal["hardware_context"] = copy.deepcopy(previous.get("hardware_context"))
    return {**targets, "instructions": retained, "_excluded_instructions": sorted(excluded),
            "_instruction_origins": {r["opcode"]: origins[r["opcode"]] for r in retained if r["opcode"] in origins},
            "positioning": goals}


def positioning_targets(query, *, plc_model=None, confirmed_spec=None, language=None):
    """Plan operation and coordination lookups without selecting instructions."""
    requirement = motion_requirement(query)
    intent = motion_intent(requirement)
    wiring = query_is_direction_output_assignment(requirement)
    if not (intent.roles or wiring):
        return []
    metadata = getattr(query, "metadata", {})
    spec = confirmed_spec if isinstance(confirmed_spec, Mapping) else {}
    hardware = (metadata.get("hardware_context") if isinstance(metadata, Mapping) else None)
    if hardware is None:
        hardware = spec.get("hardware_context")
    model = str(plc_model or "").upper()
    products = list(dict.fromkeys(match[0].upper() for match in PRODUCT_TERM_RE.finditer(
        positive_requirement_text(requirement))))
    targets = []
    if wiring:
        targets.append({"target": "DIRECTION_OUTPUT_ASSIGNMENT", "plc_model": model,
                        "hardware_context": copy.deepcopy(hardware), "products": products})
        # "Y0 pulse output: is direction fixed?" asks one wiring question.
        if intent.wiring_only:
            return targets
    qualifiers = {k: v for k, v in intent.as_dict().items() if v and k not in {
        "actions", "coordination", "literals"}}
    language = motion_language(query, language)
    for role in intent.roles:
        targets.append({"target": role.upper(), "plc_model": model, "language": language,
                        **({"qualifiers": copy.deepcopy(qualifiers)} if qualifiers else {})})
    return targets


def query_is_positioning(query):
    """Recognize motion queries without confusing a step state machine with a stepper."""

    return motion_intent(query).active


def query_is_direction_output_assignment(query):
    """Recognize pulse/direction wiring assignment questions in either language."""

    normalized = normalize_text(positive_requirement_text(query))
    direction = re.search(
        r"方向(?:输出|信号)|direction\s+(?:signal|output)", normalized, re.IGNORECASE,
    )
    assignment = re.search(
        r"固定|配对|映射|任意|指定|分配|可以用|assign|arbitrary|fixed|pair|any\s+output|must",
        normalized, re.IGNORECASE,
    )
    motion = query_is_positioning(normalized) or PRODUCT_TERM_RE.search(normalized) or re.search(
        r"(?<![A-Za-z0-9_])Y\d+(?![A-Za-z0-9_])", normalized, re.IGNORECASE,
    )
    return bool(direction and assignment and motion)


def query_is_clock_semantics(query):
    normalized = normalize_text(query)
    return bool(
        re.search(
            r"(?<![A-Za-z0-9_])M801[1-4](?![A-Za-z0-9_])|"
            r"时钟|闪烁|振荡|方波|\bclock\b|\bblink\w*\b|\bflash\w*\b|"
            r"\boscillat\w*\b|square\s*wave",
            normalized,
            re.IGNORECASE,
        )
    )


def query_is_timer_preset(query):
    """Scope device-range evidence to timer settings, units, and time-base questions."""
    normalized = normalize_text(query)
    timer = re.search(r"\btimers?\b|\bT\d+\b|定时器|计时器|时基", normalized, re.IGNORECASE)
    setting = re.search(
        r"\bK\d*\b|\bpreset\b|\btime\s*base\b|\bresolution\b|\bunits?\b|"
        r"\btimer\s+(?:numbers?|ranges?)\b|时基|时间基准|分辨率|预置值|设定值|定时器编号",
        normalized, re.IGNORECASE,
    )
    return bool(timer and setting and not query_is_clock_semantics(normalized))


def timer_range_evidence(text, plc_model):
    """Require model, timer range and time units in the original evidence body."""
    body = re.split(r"\n\[(?:PAGE|TABLE)\b", str(text or ""), maxsplit=1)[-1]
    model = normalize_text(plc_model)
    if not model:
        return False
    model_pattern = r"\s*".join(re.escape(character) for character in model)
    return bool(
        re.search(r"(?<![A-Za-z0-9])" + model_pattern + r"(?![A-Za-z0-9])", body, re.IGNORECASE)
        and re.search(r"\bT\d+\s*(?:to|[-–～]|至)\s*T\d+\b", body, re.IGNORECASE)
        and re.search(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds?)\b", body, re.IGNORECASE)
    )
