# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Generic accounting for exact fact evidence that actually reaches a model."""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping

from knowledge.evidence import text_sha256

_VERSION = "fact-coverage-v1"
_DEFAULT_DIMENSION = "definition"


def _instruction_identity(value):
    if not isinstance(value, Mapping):
        return str(value or "").strip().upper(), None
    opcode = str(value.get("opcode") or value.get("base_opcode") or "").strip().upper()
    operands = value.get("operands")
    instance = tuple(str(item) for item in operands) if isinstance(operands, (list, tuple)) else None
    return opcode, instance


def _target_identity(kind, value):
    if kind == "instruction":
        return _instruction_identity(value)
    if kind == "positioning" and isinstance(value, Mapping):
        return str(value.get("target") or "").strip().upper(), None
    if kind == 'error':
        from knowledge.text_matching import canonical_error_code
        return canonical_error_code(value), None
    return str(value or "").strip().upper(), None


def fact_requirements(targets, *, instruction_questions=None):
    """Project structured targets into generic, dimension-addressed requirements."""
    targets = targets if isinstance(targets, Mapping) else {}
    instruction_dimensions = tuple((instruction_questions or {_DEFAULT_DIMENSION: ""}).keys())
    requirements, seen = [], set()
    for kind, key, dimensions in (
        ("instruction", "instructions", instruction_dimensions),
        ("device", "devices", (_DEFAULT_DIMENSION,)),
        ("device_family", "device_families", (_DEFAULT_DIMENSION,)),
        ("error", "errors", (_DEFAULT_DIMENSION,)),
        ("language", "language_features", (_DEFAULT_DIMENSION,)),
        ("positioning", "positioning", (_DEFAULT_DIMENSION,)),
    ):
        for raw_target in targets.get(key) or ():
            target, instance = _target_identity(kind, raw_target)
            if not target:
                continue
            for dimension in dimensions:
                marker = (kind, target, instance, str(dimension))
                if marker in seen:
                    continue
                seen.add(marker)
                requirement = {
                    "id": ":".join((kind, target, str(dimension))),
                    "kind": kind, "target": target, "dimension": str(dimension),
                    "candidate_source_ids": [], "source_ids": [], "status": "unresolved",
                }
                if instance is not None:
                    requirement["instruction_instance"] = {"opcode": target, "operands": list(instance)}
                requirements.append(requirement)
    for row in targets.get("process") or ():
        if isinstance(row, Mapping) and row.get("target"):
            target = str(row["target"]).upper()
            dimension = str(row.get("dimension") or _DEFAULT_DIMENSION)
            requirements.append({"id": f"process:{target}:{dimension}", "kind": "process",
                                 "target": target, "dimension": dimension,
                                 "candidate_source_ids": [], "source_ids": [], "status": "unresolved"})
    return requirements


def _record_descriptor(record, included):
    kind = str(record.get("fact_kind") or record.get("structured_fact_kind") or "").strip().lower()
    target = str(record.get("fact_target") or record.get("structured_fact_target") or "").strip().upper()
    if not kind or not target or not record.get("id"):
        return None
    dimensions = record.get("fact_dimensions") or record.get("candidate_fact_categories") or ()
    dimensions = [str(value) for value in dimensions if str(value)] or [_DEFAULT_DIMENSION]
    if kind == 'language' and _DEFAULT_DIMENSION not in dimensions:
        dimensions.append(_DEFAULT_DIMENSION)
    aliases = [target]
    requested = str(record.get("structured_fact_requested_target") or "").strip().upper()
    if requested and requested not in aliases:
        aliases.append(requested)
    for address in (record.get('device_address_rule') or {}).get('addresses', ()):
        if address not in aliases:
            aliases.append(address)
    descriptor = {
        "id": str(record["id"]), "kind": kind, "target": target,
        "target_aliases": aliases, "dimensions": list(dict.fromkeys(dimensions)),
        "content_sha256": str(record.get("content_sha256") or text_sha256(record.get("text", ""))),
        "included": str(record["id"]) in included,
    }
    # Default prompt blocks omit source identifiers. Keep the exact technical
    # projection so delivery can still be reconciled after prompt assembly.
    from shared.model_context import technical_knowledge_text
    descriptor["model_text"] = str(record.get("model_text") or technical_knowledge_text(record))
    if isinstance(record.get("fact_group_members"), Mapping):
        descriptor["fact_group_members"] = copy.deepcopy(record["fact_group_members"])
    if record.get("motion_rules"):
        descriptor["motion_targets"] = sorted({rule["target"] for rule in record["motion_rules"]})
    instance = record.get("instruction_instance")
    if isinstance(instance, Mapping):
        opcode, operands = _instruction_identity(instance)
        if opcode:
            descriptor["instruction_instance"] = {"opcode": opcode, "operands": list(operands or ())}
    return descriptor


def _requirement_matches_record(requirement, record):
    if requirement.get("kind") == "positioning" and requirement.get("target") in record.get("motion_targets", ()):
        return requirement.get("dimension") == _DEFAULT_DIMENSION
    if requirement.get("kind") != record.get("kind"):
        return False
    if requirement.get("target") not in record.get("target_aliases", (record.get("target"),)):
        return False
    required_instance = requirement.get("instruction_instance")
    if isinstance(required_instance, Mapping) and record.get("instruction_instance") != required_instance:
        return False
    dimension = requirement.get("dimension")
    if dimension not in record.get("dimensions", ()):
        return False
    members = requirement.get("members") or ()
    return not members or set(members) <= set(record.get("fact_group_members", {}).get(dimension, ()))


def _recompute(report, included_ids):
    included = {str(value) for value in included_ids}
    for record in report.get("records", []):
        record["included"] = record.get("id") in included
    for requirement in report.get("requirements", []):
        candidates = [str(value) for value in requirement.get("candidate_source_ids") or ()]
        delivered = [value for value in candidates if value in included]
        requirement["source_ids"] = delivered
        requirement["status"] = (
            "candidate_evidence" if delivered else "not_delivered" if candidates else "unresolved"
        )
    counts = {"candidate_evidence": 0, "not_delivered": 0, "unresolved": 0}
    for requirement in report.get("requirements", []):
        status = requirement.get("status")
        if status in counts:
            counts[status] += 1
    report["summary"] = counts
    return report


def build_coverage(requirements, records, included_ids=()):
    """Account delivery for arbitrary fact kinds and caller-defined dimensions."""
    included = {str(value) for value in included_ids}
    descriptors = []
    for record in records or ():
        if isinstance(record, Mapping):
            descriptor = _record_descriptor(record, included)
            if descriptor is not None:
                descriptors.append(descriptor)
    normalized = []
    for raw in requirements or ():
        if not isinstance(raw, Mapping):
            continue
        kind = str(raw.get("kind") or "").strip().lower()
        target = str(raw.get("target") or "").strip().upper()
        dimension = str(raw.get("dimension") or _DEFAULT_DIMENSION).strip()
        if not kind or not target or not dimension:
            continue
        requirement = copy.deepcopy(dict(raw))
        requirement.update(
            kind=kind, target=target, dimension=dimension,
            candidate_source_ids=[], source_ids=[], status="unresolved",
        )
        requirement.setdefault("id", ":".join((kind, target, dimension)))
        requirement["candidate_source_ids"] = [
            record["id"] for record in descriptors
            if _requirement_matches_record(requirement, record)
        ]
        normalized.append(requirement)
    return _recompute({
        "version": _VERSION, "verification": "not_performed",
        "records": descriptors, "requirements": normalized,
    }, included)


def build_fact_coverage(
    targets, records, included_ids=(), *, instruction_questions=None, extra_requirements=(),
):
    """Adapt structured PLC targets into the domain-agnostic coverage core."""
    normalized_records = []
    for record in records or ():
        if isinstance(record, Mapping) and (record.get('fact_kind') or record.get('structured_fact_kind')) == 'error':
            record = dict(record)
            for key in ('fact_target', 'structured_fact_target', 'structured_fact_requested_target'):
                if record.get(key):
                    record[key] = _target_identity('error', record[key])[0]
        normalized_records.append(record)
    return build_coverage(
        [*fact_requirements(targets, instruction_questions=instruction_questions), *extra_requirements],
        normalized_records,
        included_ids,
    )


def reconcile_fact_coverage(report, included_ids):
    """Recompute delivery after later prompt compilation or privacy filtering."""
    return _recompute(copy.deepcopy(report), included_ids)


def instruction_report_view(report, included_ids):
    """Preserve the legacy instruction receipt shape from generic coverage."""
    result = copy.deepcopy(report)
    records = []
    for row in result.get("records", []):
        value = copy.deepcopy(row)
        value["fact_kind"] = "instruction"
        value["fact_dimensions"] = list(value.get("fact_dimensions") or value.get("candidate_fact_categories") or ())
        records.append(value)
    coverage = build_fact_coverage(
        {"instructions": result.get("targets") or (), "devices": [], "errors": []},
        records, included_ids, instruction_questions=result.get("questions") or {},
        extra_requirements=[*(result.get("operand_requirements") or ()),
                            *(result.get("relation_requirements") or ()),
                            *(result.get("definition_requirements") or ())],
    )
    included_by_id = {row["id"]: row["included"] for row in coverage["records"]}
    for record in result.get("records", []):
        record["included"] = included_by_id.get(record.get("id"), False)
    for view in result.get('definition_views', []):
        delivered = {g['id'] for r in result.get('records', []) if r.get('included')
                     and r.get('fact_target') == view['opcode']
                     and (r.get('definition_task_view') or {}).get('target_model') == view['target_model']
                     for g in r.get('definition_fact_groups', [])}
        view['receipt']['final_delivered_fact_ids'] = sorted(set(view['receipt']['packed_fact_ids']) & delivered)
    result["coverage_version"] = coverage["version"]
    result["verification"] = coverage["verification"]
    result["facts"] = [
        {"opcode": requirement["target"], "question": requirement["dimension"],
         "source_ids": list(requirement["source_ids"]), "status": requirement["status"]}
        for requirement in coverage["requirements"] if "facet" not in requirement
    ]
    result["operand_facts"] = [
        {"opcode": requirement["target"], "position": requirement["position"],
         "facet": requirement["facet"], "source_ids": list(requirement["source_ids"]),
         "status": requirement["status"],
         **({"instruction_instance": requirement["instruction_instance"]} if "instruction_instance" in requirement else {})}
        for requirement in coverage["requirements"] if "facet" in requirement
    ]
    return result


def included_evidence_ids(text, records=(), *, check_cpu_version=None):
    """Match complete facts after the same local delivery projection."""
    expected = {
        str(record["id"]): record.get("content_sha256")
        for record in records if isinstance(record, Mapping) and record.get("id")
    }
    ids = list(dict.fromkeys(str(record['id']) for record in records if isinstance(record, Mapping)
               and record.get('id') and record.get('model_text') and record['model_text'] in str(text)))
    if '[PLC KNOWLEDGE]' in str(text):
        from shared.model_context import technical_context_units, model_knowledge_value
        from shared.cpu_version_projection import without_cpu_versions
        from knowledge.instruction_presentation import instruction_form_units
        if check_cpu_version is None:
            check_cpu_version = getattr(text, 'manifest', {}).get('cpu_version_requested')

        def literal_keys(units, *, versions):
            # Split shared families before applying the same final model view.
            # Raw cards can still contain wrapped purposes and claims already
            # folded into a parameter table in the delivered document.
            return {json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
                    for unit in units for item in instruction_form_units(unit)
                    if (clean := model_knowledge_value(item if versions else without_cpu_versions(item))) not in (None, {}, [])}
        from knowledge.device_presentation import device_unit_covered
        delivered_units = technical_context_units(text)
        delivered = literal_keys(delivered_units, versions=True)
        # Plain text has no policy flag. Accept either complete representation
        # of the source, while comparing against the actual delivered content.
        policies = (True, False) if check_cpu_version is None else (check_cpu_version,)
        for record in records:
            if (isinstance(record, Mapping) and record.get('id') and record.get('model_text')
                    and str(record['id']) not in ids):
                units = technical_context_units(record['model_text'])
                if any((required := literal_keys(units, versions=versions)) and required <= delivered
                       for versions in policies) or (units and all(device_unit_covered(unit, delivered_units) for unit in units)):
                    ids.append(str(record['id']))
    pattern = (
        r"(?ms)^\[KNOWLEDGE (\{[^\r\n]*\})\][ \t]*\r?\n"
        r"((?:(?!^\[KNOWLEDGE |^\[/KNOWLEDGE\]).)*?)\r?\n"
        r"\[/KNOWLEDGE\][ \t]*(?=\r?$)"
    )
    for match in re.finditer(pattern, str(text)):
        try:
            marker = json.loads(match.group(1)).get("id")
        except (ValueError, AttributeError):
            continue
        # A marker alone proves no delivery. Without a source digest, only
        # the complete source-text match above can acknowledge a legacy block.
        if isinstance(marker, str) and marker not in ids and expected.get(marker) and (
            text_sha256(match.group(2)) == expected[marker]
        ):
            ids.append(marker)
    return ids
