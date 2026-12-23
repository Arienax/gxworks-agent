# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Case-derived vocabulary expands recall without assigning implementations."""
import json
import re
from functools import lru_cache

from knowledge.mode import resolve_knowledge_resource


def entries():
    path = resolve_knowledge_resource('knowledge/retrieval_vocabulary.json')
    return _read_entries(path) if path is not None else []


@lru_cache(maxsize=1)
def _read_entries(path):
    return json.loads(path.read_text(encoding='utf-8'))['entries']


def matching_entries(query):
    text = str(query)
    return [entry for entry in entries() if any(
        re.search(r'(?<![A-Za-z0-9_])' + re.escape(phrase) + r'(?![A-Za-z0-9_])', text, re.I)
        if phrase.isascii() else phrase in text for phrase in entry['phrases'])]


def expand_query(query):
    expansions = dict.fromkeys(entry['terms'] for entry in matching_entries(query))
    return ' '.join([str(query), *expansions])


def purpose_terms(function):
    return sorted({term for entry in entries() if entry['function'] == function
                   for term in entry['terms'].split()})


def resource_queries(function):
    return list(dict.fromkeys(query for entry in entries() if entry['function'] == function
                             for query in entry.get('resource_queries', ())))
