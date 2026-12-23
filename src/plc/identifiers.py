# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX label spellings. Scope, reserved words and device conflicts belong to the caller."""
import re


# GX Works3 Operating Manual, Appendix 4 (unusable label characters). In
# particular, the digit rule concerns ASCII digits, not every Unicode Nd.
# GX Works2 has a separate project code page and permits e.g. GBK middle dot.
_GX3_EXTRA = r'[^\x00-\xbf\s\ud800-\udfff\ufffe-\U0010ffff]'
_GX2_EXTRA = r'[^\x00-\xa0\s\ud800-\udfff\ufffe-\U0010ffff]'


def _spelling(extra):
    start = rf'(?:[A-Za-z_]|{extra})'
    part = rf'(?:[A-Za-z_0-9]|{extra})'
    return rf'{start}{part}*', part


GX2_NAME, GX2_NAME_PART = _spelling(_GX2_EXTRA)
GX3_NAME, GX3_NAME_PART = _spelling(_GX3_EXTRA)
GX2_IDENTIFIER = re.compile(GX2_NAME)
GX3_IDENTIFIER = re.compile(GX3_NAME)


def gx2_reference(name):
    """A symbol such as ℃ is part of a label, even at a regex word boundary."""
    return re.compile(rf'(?<!{GX2_NAME_PART}){re.escape(name)}(?!{GX2_NAME_PART})', re.I)


def gx3_name(value):
    return (isinstance(value, str) and 1 <= len(value) <= 128 and value != '_'
            and GX3_IDENTIFIER.fullmatch(value) is not None)


def st_identifier_view(source, *, gx3):
    """Give the ASCII grammar an equal-byte-width view, never a replacement name.

    Q runs cannot be mistaken for hex digits, GX devices or IEC keywords.
    Quotes, escapes and comment delimiters are ASCII, so the same projection
    inside literal/comment content leaves their boundaries intact. The AST
    always reads text from the original UTF-8 buffer.
    """
    extra = _GX3_EXTRA if gx3 else _GX2_EXTRA
    return re.sub(extra + '+', lambda m: 'Q' * len(m[0].encode('utf-8')), source)


def encode_gx2_name(name, encoding):
    """Some Windows code pages accept aliases that decode to a different name."""
    raw = name.encode(encoding)
    if raw.decode(encoding) != name:
        raise UnicodeError(f'{name!r} does not round-trip through {encoding}')
    return raw
