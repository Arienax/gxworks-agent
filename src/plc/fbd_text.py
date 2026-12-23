# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Text extents shared by the two FBD layouts, in half-width characters."""

from unicodedata import category, east_asian_width


def text_cells(text):
    """Reserve both cells for wide glyphs and ambiguous ones in CJK fonts."""
    if text.isascii():
        return len(text)
    return sum(2 if east_asian_width(ch) in {'W', 'F', 'A'} else 1
               for ch in text if category(ch) not in {'Cf', 'Mn', 'Me'})


def widest_pin_row(pins):
    """Opposite pins share a row, including both faces of IN_OUT pins."""
    rows = {}
    for y, label in pins:
        rows[y] = rows.get(y, 0) + text_cells(label)
    return max(rows.values(), default=0)
