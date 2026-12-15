# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Shared primitives for source-preserving ST generation."""

from .st_frontend import Node


def nodes(value):
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from nodes(item)
    if isinstance(value, Node):
        yield value


def apply_edits(text, edits):
    chunks = []
    previous = 0
    for start, end, replacement in sorted(edits):
        if start < previous:
            raise ValueError('Overlapping ST edits. Separate the affected calls into statements.')
        chunks.extend((text[previous:start], replacement))
        previous = end
    return ''.join([*chunks, text[previous:]])


def fresh_name(base, used):
    name = base
    index = 1
    while name.upper() in used:
        index += 1
        name = base + str(index)
    used.add(name.upper())
    return name
