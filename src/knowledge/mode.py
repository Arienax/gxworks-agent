# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Select the runtime corpus and resolve optional external knowledge files."""
import os
from pathlib import Path

from shared.paths import resource_path

KNOWLEDGE_MODE_REFERENCES_ONLY = "references_only"
KNOWLEDGE_MODE_FULL_FACTS = "full_facts"
MANUAL_LOCATOR_CORPUS = "official_manual_locator_v1"
FULL_FACTS_CORPUS = "authored_plc_facts_v1"


def configured_knowledge_mode():
    mode = os.environ.get("GXW2_KNOWLEDGE_MODE", "auto").strip().lower()
    if mode not in {"auto", KNOWLEDGE_MODE_REFERENCES_ONLY, KNOWLEDGE_MODE_FULL_FACTS}:
        raise ValueError("GXW2_KNOWLEDGE_MODE must be auto, references_only, or full_facts")
    return mode


def force_references_only():
    return configured_knowledge_mode() == KNOWLEDGE_MODE_REFERENCES_ONLY


def external_knowledge_dir():
    value = os.environ.get("GXW2_KNOWLEDGE_RUNTIME_DIR", "").strip()
    return Path(value).expanduser().resolve() if value else None


def external_knowledge_path(relative):
    directory = external_knowledge_dir()
    if directory is None:
        return None
    relative = Path(relative)
    for path in (directory / "resources" / relative, directory / relative, directory / relative.name):
        if path.is_file() or path.is_symlink():
            return path
    return None


def resolve_knowledge_resource(relative):
    if force_references_only():
        return None
    path = external_knowledge_path(relative) or resource_path(relative)
    return path if path.is_file() else None


def current_knowledge_mode():
    mode = configured_knowledge_mode()
    if mode != "auto":
        return mode
    from knowledge.index_access import index_path

    if external_knowledge_dir() is not None or os.environ.get("GXW2_INSTRUCTION_OWNER_MANIFEST", "").strip() or index_path():
        return KNOWLEDGE_MODE_FULL_FACTS
    return KNOWLEDGE_MODE_REFERENCES_ONLY


def is_references_only():
    return current_knowledge_mode() == KNOWLEDGE_MODE_REFERENCES_ONLY


def manual_fact_gap(plc_model):
    """An installed corpus can lack a particular programmable GX3 CPU.

    A missing or unreadable index is a different failure. Never switch the
    process-wide configuration or borrow another CPU's generation facts.
    """
    from plc.target_identity import gx3_target_identity, is_parameter_only
    if not gx3_target_identity(plc_model) or is_parameter_only(plc_model) or is_references_only():
        return None
    from knowledge.fact_corpus import model_corpus_status
    status = model_corpus_status(plc_model)
    return status if status['status'] == 'no_facts_for_model' else None


def runtime_corpus_label(mode=None):
    return MANUAL_LOCATOR_CORPUS if (mode or current_knowledge_mode()) == KNOWLEDGE_MODE_REFERENCES_ONLY else FULL_FACTS_CORPUS
