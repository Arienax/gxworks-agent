# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Classify scoped manual headings for motion lookup, without reading a PDF."""
from __future__ import annotations

import re

from knowledge.motion_intent import MOTION_TERMS, FAMILIES


def _phrases(phrases):
    return re.compile(r"\b(?:" + "|".join(r"[\s/-]+".join(map(re.escape, p.split()))
                                           for p in phrases) + r")\b", re.I)


_HEADINGS = {role: _phrases(terms) for role, terms in MOTION_TERMS.items()}
_HEADINGS.update({
    "zero_return": _phrases((*MOTION_TERMS["zero_return"], "opr")),
    "interrupt_positioning": _phrases((*MOTION_TERMS["interrupt_positioning"], "interrupt 1-speed positioning")),
    "variable_speed_pulse_output": _phrases((*MOTION_TERMS["variable_speed_pulse_output"], "variable speed operation")),
    "direction_output_assignment": _phrases(("assignment of output numbers",)),
    "hardware_applicability": _phrases(("built-in positioning function", "performance specifications",
                                        "output specifications", "main unit (transistor output)")),
    "completion": _phrases(("completion of positioning", "instruction execution complete",
                            "positioning complete", "positioning completion", "normal end")),
    "abnormal_end": _phrases(("abnormal end", "error codes", "error check", "positioning error")),
    "io": _phrases(("i/o relays", "input/output relays", "input/output assignment",
                    "assignment of output numbers", "input assignment")),
})
_INTERRUPT = re.compile(r"\b(?:interrupt(?: 1-speed)? positioning|interrupt constant quantity feed|interrupt jog|"
                        + "|".join(sorted(FAMILIES["interrupt_position"])) + r")\b", re.I)
_POSITIONING = re.compile(r"\b(?:positioning|position control|motion control)\b", re.I)
_STRUCTURED = {"st", "fbd", "structured_ladder", "structured_ladder_block"}


def motion_facets(intent, *, wiring, io):
    if not intent.roles and not wiring:
        return ()
    if wiring and intent.wiring_only:
        return ("direction_output_assignment",)
    # A general positioning introduction is secondary to an explicitly
    # described trajectory. Completion and fault handling are separate topics.
    return (*intent.roles, *(("direction_output_assignment",) if wiring else ()),
            "hardware_applicability", "completion", *(("io",) if io else ()), "abnormal_end")


def _label(row):
    return " ".join(dict.fromkeys((row["section"], row.get("title", "").rsplit(" > ", 1)[-1])))


def heading_matches(role, row, manual_type, *, path=""):
    """Judge the leaf, never an incidental sibling in a parent heading."""
    leaf = _label(row)
    if not _HEADINGS[role].search(leaf):
        return False
    if role in {"relative_positioning", "absolute_positioning"} and _INTERRUPT.search(
            " ".join([*row["outline_path"], leaf])):
        return False
    if role == "path_interpolation" and path and not re.search(r"\b" + re.escape(path) + r"\b", leaf, re.I):
        return False
    if role in {"hardware_applicability", "completion", "abnormal_end", "direction_output_assignment"} or (
            role == "io" and "relay" not in leaf.lower()):
        return manual_type == "positioning" or bool(_POSITIONING.search(" ".join(row["outline_path"])))
    return True


def language_matches(row, manual_type, language, *, structured_books):
    """Shared hardware chapters apply across languages. Instruction books can differ."""
    if not language:
        return True
    structured = language in _STRUCTURED
    if row.get("table_role") == "st" or manual_type == "structured_text":
        return language == "st"
    if row.get("table_role") == "sfc":
        return language == "sfc"
    if (row.get("table_role") in {"fun", "structured"} or manual_type.startswith("structured_")
            or manual_type == "gxworks2_structured"):
        return structured
    if structured and structured_books:
        if manual_type in {"programming", "gxworks2_simple"}:
            return False
        if manual_type == "positioning" and (row.get("opcode") or "instruction format" in _label(row).casefold()):
            return False
    return True


def eligible_heading(row, intent, excluded):
    text = " ".join([*row["outline_path"], _label(row)])
    if not ("interrupt_positioning" in intent.actions or
            FAMILIES["interrupt_position"].intersection(intent.literals)) and _INTERRUPT.search(text):
        return False
    if any(re.search(r"(?<![A-Z0-9_])" + re.escape(name) + r"(?![A-Z0-9_])", _label(row), re.I)
           for name in excluded):
        return False
    if any(_HEADINGS[role].search(_label(row)) for role in intent.excluded_actions):
        return False
    if "path_interpolation" not in intent.coordination and _HEADINGS["path_interpolation"].search(text):
        return False
    return True


def motion_detail(row, intent):
    """Reject lexical collisions such as drive memory or incrementing binary data."""
    text = " ".join([*row["outline_path"], _label(row)])
    return bool(_POSITIONING.search(text) or any(_HEADINGS[role].search(text) for role in intent.roles))


def action_heading(row):
    """A shared word like 'machine' cannot turn a state machine into homing."""
    leaf = _label(row)
    return any(_HEADINGS[role].search(leaf) for role in MOTION_TERMS)


def matching_instruction_names(roles, *, plc_model, language, path=""):
    """Use in-scope index entries as search keys, never as operation evidence."""
    from knowledge.manual_locator import _catalog, catalog_status
    from knowledge.scope import scope_matches
    if catalog_status()["status"] != "available":
        return []
    catalog = _catalog()
    manuals = {key: book["manual_type"] for key, book in catalog["manuals"].items()
               if scope_matches(book["plc_models"], plc_model)}
    structured = "structured_instruction" in manuals.values()
    names = {}
    for row in catalog["instructions"]:
        kind = manuals.get(row["manual_id"])
        if not kind or not scope_matches(row.get("plc_models"), plc_model):
            continue
        if not language_matches(row, kind, language, structured_books=structured):
            continue
        for role in roles:
            if heading_matches(role, row, kind, path=path):
                names.setdefault(row["opcode"], None)
    return list(names)


def chapter_topic(row):
    """The CPU and positioning books can repeat the same topic under different numbers."""
    path = row["outline_path"][-2:] or [row["section"]]
    return tuple(re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", part).casefold() for part in path)


def motion_matches(index, manuals, facets, intent, *, io_families):
    """Rank inside each requested topic, before the shared top-k is spent."""
    for role in facets:
        for hit in index.rank(dict.fromkeys(_heading_terms(role), 1.0)):
            if hit.kind == "error":
                continue
            row = hit.row
            kind = manuals[row["manual_id"]][0]["manual_type"]
            if role == "io" and hit.kind == "device" and row.get("family") in {"X", "Y"}:
                if row["family"] not in io_families or row.get("device"):
                    continue
            elif not heading_matches(role, row, kind, path=intent.path):
                continue
            # An I/O definition groups many terminals. Assignment examples
            # in a sample program should not replace the device definition.
            priority = int(hit.kind == "device" if role == "io" else hit.kind == "instruction")
            if role == "hardware_applicability":
                priority = int(bool(re.search(r"built-in positioning|performance specifications", _label(row), re.I)))
            if role == "positioning":
                priority = (int("positioning control" in _label(row).casefold())
                            + int(kind in {"positioning", "programming", "cpu_function", "structured_instruction"}))
            yield role, row, priority, hit.score


def _heading_terms(role):
    from knowledge.manual_vocabulary import words
    if role in MOTION_TERMS:
        return words(" ".join(MOTION_TERMS[role]))
    return words({
        "hardware_applicability": "built-in positioning function performance output transistor",
        "direction_output_assignment": "assignment output numbers",
        "completion": "completion complete normal end",
        "abnormal_end": "error abnormal end",
        "io": "I/O relays input output assignment",
    }[role])
