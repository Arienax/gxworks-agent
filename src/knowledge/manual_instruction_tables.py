# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Page coordinates from instruction tables, independent of call admission.

An exact, manual-scoped name can have several unrelated uses. Keep the names,
program forms and PDF pages together. Never add these names to the compiler
registry or the free-text ranking index just to make the pages discoverable.
"""

from collections import defaultdict
import re


_ROLES = {
    "cpu": "CPU instructions",
    "module": "Module-specific instructions",
    "net": "Network instructions",
    "structured": "Structured instructions",
    "st": "ST call",
    "fun": "Functions and operators",
    "motion": "Motion function blocks",
    "netfb": "Network function blocks",
    "sfc": "SFC instructions",
}


def index_tables(catalog):
    """Use a table only for its registered edition (also in a partial catalog)."""
    index = defaultdict(lambda: defaultdict(list))
    chapters = {}
    for section in catalog["chapters"]:
        if section.get("outline_path"):
            for page in section["pdf_pages"]:
                chapters[section["manual_id"], page] = section
    for key, table in catalog.get("instruction_tables", {}).items():
        manual = catalog["manuals"].get(key)
        if not manual or manual.get("revision") != table["revision"]:
            continue
        for role, pages, names in table["rows"]:
            if (role not in _ROLES or not names or not 1 <= len(pages) <= 6
                    or any(type(p) != int or p < 1 for p in pages) or pages != sorted(set(pages))):
                raise ValueError(f"Invalid instruction table in {key}")
            section = chapters.get((key, pages[0]), {})
            if key == "jy997d55801ac" and not section:
                # AB and AC have the same 1,340 directory entries in the
                # same order. Reuse headings only, not pages or conditions.
                section = chapters.get(("fx5_programming_ab", pages[0] - 2), {})
            for name in names.split():
                title = section.get("section") or f"{_ROLES[role]} / {name}"
                index[key][name].append({
                    "manual_id": key, "section": title, "title": title,
                    "section_number": section.get("section_number", ""),
                    "outline_path": section.get("outline_path") or [_ROLES[role], name],
                    "pdf_pages": pages, "opcode": name, "table_role": role,
                })
    return {key: dict(entries) for key, entries in index.items()}


# Match the whole printed name. A contact such as LD<>_U must not get reduced
# to LD. A bare numeric expression or a device plus an offset is not a mnemonic.
_SYMBOL = re.compile(
    r"(?<![A-Z0-9_.$+*/<>=-])(?:"
    r"M\+MXF?-[A-Z][A-Z0-9_]+|(?:AND|OR)\(\.{3}\)|"
    r"[A-Z$][A-Z0-9_$]*(?:\.[A-Z0-9_$]+)*(?:[<>=]{1,2}|[+*/-])P?(?:_U)?|"
    r"[+*/-](?:P(?:_U)?|_U)"
    r")(?![A-Z0-9_.$+*/<>=-])", re.I | re.ASCII)


def take_symbols(query, books):
    found = {}

    def replace(match):
        name = match[0].upper()
        if not any(name in book for book in books.values()):
            return match[0]
        found[name] = name
        return " " * len(match[0])

    return _SYMBOL.sub(replace, query), found


def page_candidates(books, target, base, language, *, sfc=False):
    """Prioritize the actual representation without interpreting its operands."""
    structured = language in {"st", "fbd", "structured_ladder", "structured_ladder_block"}
    for key, book in books.items():
        for name in dict.fromkeys((target, base)):
            for row in book.get(name, ()):
                role = row["table_role"]
                if role == "sfc":
                    if not sfc:
                        continue
                    weight = 10
                elif role == "st":
                    if language != "st":
                        continue
                    weight = 9
                elif role == "structured":
                    weight = 8 if structured else -1
                elif role == "fun":
                    # In structured text AND/OR are operators, not ladder
                    # contacts even where both appear in a structured book.
                    operator = language in {"st", "fbd"} and name in {"AND", "OR", "NOT", "XOR"}
                    weight = 9 if operator else 7 if structured else -1
                elif role in {"motion", "netfb"}:
                    weight = 6
                elif role in {"net", "module"}:
                    weight = 5
                else:
                    weight = 1 if structured else 4
                yield row, weight, name == target
