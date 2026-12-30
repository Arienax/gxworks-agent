# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Haystack routing at the existing SQLite boundary, not a new agent stack.

Routes are application-owned. Document text is never a Jinja template or a rule.
The same MetadataRouter rules select SQL source partitions before candidate
limits and check returned records before prompt packing. No LLM/reranker calls.
"""
from __future__ import annotations

import os
import json
import re
from functools import lru_cache
from knowledge.text_matching import normalize_text, NON_MITSUBISHI_MARKERS, MITSUBISHI_SCOPE_MARKERS
from knowledge.index_access import MODEL_COLUMNS, TASK_COLUMNS, row_value

OFFICIAL_INSTRUCTION_TYPES = frozenset({
    "programming", "positioning", "structured_instruction", "structured_function",
    "builtin_io", "builtin_ethernet",
})

# Local workbench: do not enable a new telemetry channel merely by importing a
# retrieval component. Explicit deployment overrides remain the owner's choice.
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "false")


def _document(**kwargs):
    from haystack.dataclasses import Document
    return Document(**kwargs)


def _router(rules):
    from haystack.components.routers.metadata_router import MetadataRouter
    return MetadataRouter(rules=rules)


@lru_cache(maxsize=1)
def _request_router():
    return _router({name: {"field": "meta." + name, "operator": "==", "value": True}
                    for name in ("design", "technical", "debug")})


_FACT_QUESTION = re.compile(
    r"手册|查证|查阅|查询|边界|范围|单位|掉电|断电|溢出|执行条件|触发条件|"
    r"时间基准|扫描周期|保持性|缓冲存储器|"
    r"\b(?:manual|datasheet|range|overflow|retentive|operand|execution|VAR_IN_OUT|ABI)\b|"
    r"\b(?:FX[0-9A-Z]+|Q[0-9A-Z]+|L[0-9A-Z]+)-[0-9A-Z-]+", re.I)


def has_fact_question(query):
    from knowledge.analysis_router import route_analysis_request
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    route = route_analysis_request(query, resolve_opcode=DEFAULT_INSTRUCTION_REGISTRY.resolve_form)
    metadata = getattr(query, "metadata", {})
    # Explicit fact questions support natural-language evidence needs even when
    # no opcode appears. Family mentions alone do not authorize debug examples.
    return bool(route.opcodes or route.devices or route.motion.active or _FACT_QUESTION.search(str(query))
                or (isinstance(metadata, dict) and metadata.get("fact_questions")))


def retrieval_plan(query, task_type, include_design=False):
    task = str(task_type or "generate").casefold()
    analysis = task == "analysis"
    debugging = task in {"debug", "review", "program_review", "diagnosis"}
    disabled = task in {"contract_repair", "format_repair"}
    fact_requested = has_fact_question(query) if analysis and include_design else True
    doc = _document(content=str(query), meta={
        "design": analysis and bool(include_design),
        "technical": not disabled and fact_requested,
        "debug": debugging and not disabled,
    })
    outputs = _request_router().run(documents=[doc])
    return {
        "engine": "haystack.MetadataRouter", "policy": "task-source-scope-v1",
        "design": bool(outputs["design"]), "facts": bool(outputs["technical"]),
        "fact_question_present": fact_requested,
        "source_lanes": ["fact", "support", "unclassified"] + (["debug"] if outputs["debug"] else []),
    }


def source_kind(record):
    manual = str(record.get("manual_type") or "").casefold()
    chunk = str(record.get("chunk_type") or "").casefold()
    if manual in {"debug_cases", "debugging_case"} or chunk in {"debug_case", "debugging_case"}:
        return "debug"
    if manual == "curated_design" or chunk == "design_pattern" or record.get("manual_id") == "curated_control_design":
        return "design"
    if chunk in {"example", "original_case", "example_st", "example_csv"} or record.get("content_origin") == "original_case":
        return "example"
    if manual == "third_party_skill":
        return "support"
    if record.get("content_origin") == "authored_fact":
        from knowledge.fact_corpus import PUBLICATION_STATUS
        if record.get("distribution_status") == PUBLICATION_STATUS:
            return "fact"
    return "fact" if manual else "unclassified"


@lru_cache(maxsize=16)
def _source_router(lanes):
    return _router({"eligible": {"field": "meta.source_kind", "operator": "in", "value": list(lanes)}})


def filter_records(records, lanes):
    """Keep ranking order and original metadata/text; don't replace provenance."""
    records = list(records)
    if not records:
        return []
    docs = [_document(id=str(i), meta={"source_kind": source_kind(row)}) for i, row in enumerate(records)]
    kept = _source_router(tuple(sorted(lanes))).run(documents=docs)["eligible"]
    return [records[int(doc.id)] for doc in kept]


_SOURCE_PARTITION_FIELDS = (
    "manual_type", "chunk_type", "manual_id", "content_origin", "distribution_status",
)


@lru_cache(maxsize=32)
def _eligible_partitions(partitions, lanes):
    records = [dict(zip(_SOURCE_PARTITION_FIELDS, partition)) for partition in partitions]
    return tuple(tuple(r[key] for key in _SOURCE_PARTITION_FIELDS) for r in filter_records(records, lanes))


def source_sql(connection, schema, lanes=None, *, exclude_chunk_types=()):
    """Push metadata scope into SQLite before candidate limits and ranking.

    MetadataRouter still owns source-lane selection. exclude_chunk_types is a
    runtime pre-filter over the same indexed metadata when an exact structured
    lookup already owns that candidate type.
    """
    from knowledge.index_access import quote_identifier as _quote_identifier
    table = schema["chunks"]
    columns = table["columns"]
    expressions = [_quote_identifier(k) if k in columns else "''" for k in _SOURCE_PARTITION_FIELDS]
    expressions = [f"COALESCE({x}, '')" for x in expressions]
    from knowledge.index_access import cached_value, cache_value
    key = ('source_partitions', table['name'], tuple(expressions))
    partitions = cached_value(connection, key)
    if partitions is None:
        partitions = tuple(tuple(row) for row in connection.execute(
            f"SELECT DISTINCT {', '.join(expressions)} FROM {_quote_identifier(table['name'])}").fetchall())
        cache_value(connection, key, partitions)
    accepted = (partitions if lanes is None
                else _eligible_partitions(partitions, tuple(sorted(lanes))))
    excluded = {str(value).strip().casefold() for value in exclude_chunk_types or () if str(value).strip()}
    if excluded:
        accepted = tuple(pair for pair in accepted if str(pair[1]).casefold() not in excluded)
    if not accepted:
        return "0", []
    predicate = " OR ".join("(" + " AND ".join(f"{expression}=?" for expression in expressions) + ")" for _ in accepted)
    return "(" + predicate + ")", [value for pair in accepted for value in pair]


def owner_hit_scope(connection, schema, lanes, exclude_chunk_types, exclude_structured_kinds, plc_model):
    """Predicate on one pooled owner binding, evaluated before the hit limit.

    runtime_fact_publication writes one concrete CPU per binding, upper-case
    entities and the same type in chunks and facts. Other transports keep
    source_subquery's partition handling, including multi-model rows.
    """
    from knowledge.index_access import cached_value, cache_value
    from knowledge.exact_search_storage import SEARCH_SERIALIZATION
    from knowledge.fact_corpus import PUBLICATION_STATUS

    if not {"key", "value"} <= set(schema.get("meta", {}).get("columns", ())):
        return None
    pooled = cached_value(connection, "pooled_owner_search")
    if pooled is None:
        markers = dict(connection.execute(
            "SELECT key,value FROM meta WHERE key IN ('owner_store_serialization','search_serialization')"))
        pooled = cache_value(connection, "pooled_owner_search", (
            markers.get("owner_store_serialization") == "instruction-owner-store-v1"
            and markers.get("search_serialization") == SEARCH_SERIALIZATION))
    if not pooled:
        return None
    excluded = {str(k).casefold() for k in (*exclude_chunk_types, *exclude_structured_kinds)}
    types = [kind for kind in ("instruction", "language") if kind not in excluded]
    if not types or lanes is not None and "fact" not in lanes:
        return "0", []
    predicate = ("b.content_origin='authored_fact' AND b.distribution_status=? AND "
                 "b.chunk_type IN (" + ",".join("?" for _ in types) + ")")
    values = [PUBLICATION_STATUS, *types]
    if plc_model:
        predicate += " AND b.plc_models=?"
        values.append(json.dumps([str(plc_model).upper()], ensure_ascii=False))
    return predicate, values


def source_subquery(
    connection, schema, lanes=None, *, rowid=False,
    exclude_chunk_types=(), exclude_structured_kinds=(),
    plc_model=None, task_type=None,
):
    from knowledge.index_access import first_column as _first_column, CHUNK_ID_COLUMNS as _CHUNK_ID_COLUMNS, quote_identifier as _quote_identifier
    table = schema["chunks"]
    chunk_id_column = _first_column(table["columns"], _CHUNK_ID_COLUMNS)
    identifier = None if rowid else chunk_id_column
    identifier = _quote_identifier(identifier) if identifier else "rowid"
    owner_identifier = (
        _quote_identifier(chunk_id_column) if chunk_id_column else "rowid"
    )
    predicate, values = source_sql(
        connection, schema, lanes, exclude_chunk_types=exclude_chunk_types,
    )
    from knowledge.index_access import MODEL_COLUMNS as _MODEL_COLUMNS, TASK_COLUMNS as _TASK_COLUMNS
    _scope_matches = scope_matches
    # Filter source/model partitions BEFORE any entity/BM25/vector limit.
    # Distinct metadata values are shared by many chunks; no model gets a
    # separate retrieval index or a per-row ranking boost.
    for candidates, requested in ((_MODEL_COLUMNS, plc_model), (_TASK_COLUMNS, task_type)):
        column = _first_column(table["columns"], candidates)
        if requested is None or column is None:
            continue
        expression = f"COALESCE({_quote_identifier(column)}, '')"
        from knowledge.index_access import cached_value, cache_value
        key = ('scope_partitions', table['name'], column)
        partitions = cached_value(connection, key)
        if partitions is None:
            partitions = tuple(tuple(row) for row in connection.execute(
                f"SELECT DISTINCT {expression} FROM {_quote_identifier(table['name'])}"))
            cache_value(connection, key, partitions)
        accepted = [row[0] for row in partitions if _scope_matches(row[0], requested)]
        if not accepted:
            predicate += " AND 0"
        else:
            predicate += f" AND {expression} IN ({','.join('?' for _ in accepted)})"
            values.extend(accepted)
    owner_tables = {
        "device": "device_records",
        "error": "error_records",
    }
    structured_clauses = []
    for raw_kind in exclude_structured_kinds or ():
        kind = str(raw_kind or "").strip().casefold()
        if 'fact_kind' in table['columns']:
            structured_clauses.append(f"COALESCE({_quote_identifier('fact_kind')},'')<>?")
            values.append(kind)
            continue
        # Authored runtime chunks carry kind in the normalized facts index,
        # not necessarily as a physical chunks column (including pooled views).
        facts = schema.get('facts')
        if facts and {'kind', 'chunk_id'} <= set(facts['columns']):
            structured_clauses.append(
                f"{owner_identifier} NOT IN (SELECT chunk_id FROM {_quote_identifier(facts['name'])} "
                "WHERE kind=? AND chunk_id IS NOT NULL)")
            values.append(kind)
            continue
        owner_name = owner_tables.get(kind)
        owner = schema.get(owner_name) if owner_name else None
        if not owner or "chunk_id" not in owner["columns"]:
            if kind == 'error' and 'chunk_type' in table['columns']:
                structured_clauses.append(f"COALESCE({_quote_identifier('chunk_type')},'')<>'error'")
            continue
        ownership = ''
        if kind == 'device':
            # An occurrence index can touch nearly every manual section. It
            # must never remove those sections from residual broad retrieval.
            if 'evidence_kind' not in owner['columns']:
                continue
            ownership = " AND evidence_kind='definition'"
        structured_clauses.append(
            f"{owner_identifier} NOT IN ("
            f"SELECT {_quote_identifier('chunk_id')} "
            f"FROM {_quote_identifier(owner['name'])} "
            f"WHERE {_quote_identifier('chunk_id')} IS NOT NULL{ownership})"
        )
    if structured_clauses:
        predicate = "(" + predicate + ") AND " + " AND ".join(structured_clauses)
    return (
        f"SELECT {identifier} FROM {_quote_identifier(table['name'])} WHERE {predicate}",
        values,
    )

def runtime_status():
    """Validate the selected knowledge resources in this interpreter, offline."""
    from importlib.metadata import version
    from knowledge.evidence import retrieval_failure
    from knowledge.mode import current_knowledge_mode, KNOWLEDGE_MODE_REFERENCES_ONLY, runtime_corpus_label

    mode = current_knowledge_mode()
    scope = {"mode": mode, "runtime_corpus": runtime_corpus_label(mode)}
    if mode == KNOWLEDGE_MODE_REFERENCES_ONLY:
        from knowledge.manual_locator import catalog_status
        catalog = catalog_status()
        return {**scope, "status": catalog["status"], "catalog": catalog,
                **({"failure": catalog["failure"]} if "failure" in catalog else {})}
    try:
        from knowledge.index_access import index_path as _index_path
        import sqlite3
        plan = retrieval_plan("", "format_repair")
        from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
        owner_path = DEFAULT_INSTRUCTION_REGISTRY.selected_owner_database_path()
        owner_status = {"status": "selected_pair_current" if owner_path is not None else "not_selected",
                        "fact_bundle_version": DEFAULT_INSTRUCTION_REGISTRY.fact_bundle_version if owner_path is not None else None}
        path = _index_path()
        if path is None or not path.is_file():
            return {**scope, "status": "unavailable", "selected_owner": owner_status, "failure": {"code": "index_missing", "error_type": "FileNotFoundError"}}
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)
        try:
            connection.execute("SELECT 1 FROM chunks LIMIT 1").fetchone()
        finally:
            connection.close()
        return {**scope, "status": "available", "selected_owner": owner_status, "engine": plan["engine"], "haystack_version": version("haystack-ai")}
    except Exception as error:
        return {**scope, "status": "unavailable", "failure": retrieval_failure(error)}


def query_is_out_of_scope(query, plc_model):
    model = normalize_text(plc_model).upper()
    from plc.target_identity import reference_target_identity
    # A checking profile and a native creation option are separate from the
    # identity of a manual query. Exact fact scopes decide what is delivered.
    if model and reference_target_identity(model) is None:
        return True
    normalized = normalize_text(query).casefold()
    foreign = any(marker.casefold() in normalized for marker in NON_MITSUBISHI_MARKERS)
    in_scope = any(marker.casefold() in normalized for marker in MITSUBISHI_SCOPE_MARKERS)
    return foreign and not in_scope

def scope_values(value):
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip().upper() for item in value if str(item).strip()}
    text = str(value).strip()
    if not text:
        return set()
    if text[:1] in "[{":
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, (list, tuple, set)):
            return {str(item).strip().upper() for item in parsed if str(item).strip()}
    return {
        item.upper()
        for item in re.split(r"[,;|/\s]+", text)
        if item.strip()
    }

def scope_matches(value, requested):
    values = scope_values(value)
    if not values or values.intersection({"*", "ALL", "ANY", "COMMON"}):
        return True
    requested = str(requested or "").strip().upper()
    # Native merged menu options retain their range. A shared source must
    # cover every member, rather than silently treating one member as all.
    from gxworks2.project_profiles import native_project_profile
    profile = native_project_profile(requested)
    if profile is not None and requested == profile.cpu.upper():
        members = {member.upper() for member in profile.cpu.removesuffix("(RemoteI/O)").split("/")}
        return members.issubset(values)
    return not requested or requested in values

def row_in_scope(row, plc_model, task_type):
    model = row_value(row, MODEL_COLUMNS)
    task = row_value(row, TASK_COLUMNS)
    return scope_matches(model, plc_model) and scope_matches(task, task_type)
