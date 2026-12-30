# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Technical context presented to models; audit/debug records stay elsewhere.

This is a data projection only. It never admits an instruction, changes a PLC
rule, upgrades a fact, or modifies the input used by deterministic validation.
Program, requirement, port and generation-context identities remain meaningful
engineering references; document/source identities are removed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Mapping

from shared.engineering_documents import MODEL_ENGINEERING_FIELDS


_DEBUG_FIELDS = frozenset({
    'sources', 'source_id', 'source_ids', 'source_evidence', 'source_references', 'fact_citations',
    'citation_origin', 'citation_sources', 'source_excerpts', 'source_claims', 'source_text_status',
    'source_chunk_id', 'source_section_id', 'source_address_locations',
    'document_id', 'manual_id', 'manual_number', 'manual_title', 'pdf_page', 'pdf_pages', 'pdf_page_end',
    'content_sha256', 'text_sha256', 'proof_sha256', 'source_sha256',
    'source_spans', 'value_spans', 'context_span', 'row_span', 'bbox',
    'source_materials', 'source_parameter_id', 'source_record_ids',
    'verification', 'verification_status', 'technical_status', 'distribution_status',
    'content_origin', 'rights_basis', 'source_contract_clearance',
    'source_verification', 'source_checked_fact_ids', 'candidate_fact_ids',
    'contract_sources', 'contract_coverage', 'contract_level',
    'source_applicability', 'table_binding_status', 'evidence_scope',
    'generation_handoff', 'baseline_handoff', 'provenance', 'provenance_receipt',
    'decision_receipt_id', 'audit', 'audit_trail', 'context_audit', 'budget_report',
    'validation', 'device_validation', 'validation_results', 'validation_messages',
    'semantic_validation', 'static_analysis', 'timing_analysis', 'behavior_check',
    'maintainability_review', 'diagnostics', 'local_findings', 'local_check_coverage',
    'test_evidence', 'test_results', 'test_report', 'test_reports', 'test_observations',
    'native_compilation', 'native_compile', 'hardware_effect', 'hardware_test',
    'diagnostic_projection', 'backend_recheck', 'public_check', 'compilation',
    'dimension_status', 'field_provenance', 'local_report', 'generation_evidence',
    'capability_discovery', 'fact_coverage',
    'uninterpreted_content', 'inventory_gaps', 'model_units', 'model_text',
    'source_notes', 'source_status', 'source_revision', 'source_records',
    'record_id', 'record_ids', 'evidence_ids', 'candidate_source_ids',
    'fact_id', 'fact_ids', 'definition_ids', 'verified_fields', 'verification_level', 'profile_status',
    'deterministic_analysis',
    'manual_text', 'layout_text', 'raw_text',
    'source_page', 'source_line', 'clause_index', 'complete_clause_review',
    'full_clause_review', 'source_block', 'source_kind',
    'superseded_facts', 'type_basis', 'direction_basis', 'condition_extraction_basis',
    'binding_basis', 'relation_coverage', 'covered_aspects',
})

_REVIEW_STATES = frozenset({
    'source_verified', 'source_checked', 'candidate_evidence',
    'declared_unverified', 'partially_source_verified', 'not_performed',
})

# Records that already state operand slots and their purpose are presented as
# that contract alone. Review vocabulary, missing-prerequisite markers and
# unresolved-aspect lists stay in the audit record; they are not content.
_OPERAND_DIMENSIONS = ('parameters.', 'constraints.operand_', 'constraints.device_models')
_HEDGE_KEYS = frozenset({'unresolved_aspects', 'unresolved_operands', 'missing_prerequisites'})
_HEDGE_CONDITIONS = frozenset({'not_established', 'not_established_by_source'})


def _has_operand_purpose_contract(groups):
    """True when the fact list carries operand slots together with their purpose."""
    dimensions = [str(fact.get('dimension') or '') for fact in groups
                  if isinstance(fact, Mapping)]
    if not any(d.startswith(_OPERAND_DIMENSIONS) for d in dimensions):
        return False
    return any('purpose' in d or d.startswith('effects.') or 'operation' in d
               for d in dimensions)


def _positive_contract(value):
    """Remove hedge scaffolding while keeping every stated operand and purpose."""
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if key in _HEDGE_KEYS:
                continue
            if key == 'additional_conditions' and isinstance(item, str) and item in _HEDGE_CONDITIONS:
                continue
            if key == 'knowledge_status' and item not in ('source_verified', 'conflict'):
                continue
            result[key] = _positive_contract(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_positive_contract(item) for item in value]
    return value


def _technical_facts(groups):
    """Deliver each full fact once and preserve prerequisite references."""
    by_id = {fact['id']: fact for fact in groups if fact.get('id')}
    local_ids = {identity: 'fact-' + str(index + 1) for index, identity in enumerate(by_id)}
    referenced = {key for fact in groups for key in fact.get('depends_on', ())}
    for key in sorted(referenced - set(local_ids)):
        local_ids[key] = 'fact-' + str(len(local_ids) + 1)
    facts, unresolved, seen = [], [], set()
    for fact in groups:
        dimension = str(fact.get('dimension') or '')
        if dimension == 'identity.source_model_mark' and fact.get('id') not in referenced:
            continue
        item = {key: technical_value(fact[key]) for key in
                ('dimension', 'value', 'scope', 'conditions', 'requires', 'note', 'selection_applicability',
                 'generation_requirements', 'avoid_relying_on', 'required_prerequisites') if key in fact}
        if fact.get('id'):
            item['id'] = local_ids[fact['id']]
        if fact.get('status'):
            item['knowledge_status'] = fact['status']
        elif fact.get('knowledge_status'):
            item['knowledge_status'] = fact['knowledge_status']
        if fact.get('status') in {'unknown', 'conflict'}:
            unresolved.append(dimension)
        dependencies = []
        for identity in fact.get('depends_on', ()):
            dependency = by_id.get(identity)
            if dependency is None:
                unresolved.append('missing_prerequisite')
                item.setdefault('missing_prerequisites', []).append(local_ids[identity])
            dependencies.append(identity)
        if dependencies:
            item['depends_on'] = [local_ids[key] for key in dependencies]
        identity = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if identity not in seen:
            seen.add(identity)
            facts.append(item)
    return facts, list(dict.fromkeys(unresolved))


_MANUAL_REFERENCE_FIELDS = frozenset({
    "source_ref", "manual_id", "manual_number", "revision", "manual_title", "official_url",
    "section", "section_number", "outline_path", "pdf_pages", "matched_targets",
    "search_terms", "check_items", "lookup_state", "legacy_fallback_from", "reference_kind",
    "control_device", "cache_only", "motion_topics",
})


def _manual_reference_value(value):
    if isinstance(value, Mapping):
        return {key: _manual_reference_value(item) for key, item in value.items()
                if not str(key).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [_manual_reference_value(item) for item in value]
    return copy.deepcopy(value)


def technical_value(value):
    """Detach structured technical values from automatically attached audits."""
    if isinstance(value, Mapping):
        result = {}
        fact_groups = value.get('facts')
        fact_container = isinstance(fact_groups, list) and all(isinstance(f, Mapping) and 'dimension' in f for f in fact_groups)
        unresolved = []
        for key, item in value.items():
            if (key in {'manual_references', 'manual_locations'} or (
                    key == 'references' and value.get('mode') == 'references_only')) and isinstance(item, (list, tuple)):
                result[key] = [
                    {field: _manual_reference_value(content) for field, content in row.items()
                     if field in _MANUAL_REFERENCE_FIELDS}
                    for row in item if isinstance(row, Mapping)
                ]
                continue
            if key == 'facts' and fact_container:
                result['facts'], unresolved = _technical_facts(item)
                continue
            if key in {'verification', 'validation'} and isinstance(item, Mapping):
                # Required native-save routing is an operational constraint,
                # separate from the attached checks and their outcomes.
                if 'native_source_save_required' in item:
                    result['native_source_save_required'] = copy.deepcopy(item['native_source_save_required'])
                continue
            if key == 'source_notes':
                result['notes'] = technical_value(item)
                continue
            if key in _DEBUG_FIELDS or str(key).startswith('_'):
                continue
            if key != 'knowledge_status' and (key == 'status' or str(key).endswith('_status')) and isinstance(item, str) and item in _REVIEW_STATES:
                continue
            if key == 'source_qualifications':
                if item:
                    result['additional_conditions'] = 'not_established'
                continue
            result[key] = technical_value(item)
        if unresolved:
            result['unresolved_aspects'] = list(dict.fromkeys([*result.get('unresolved_aspects', []), *unresolved]))
        return result
    if isinstance(value, (list, tuple)):
        return [technical_value(item) for item in value]
    return copy.deepcopy(value)


def technical_fact_packet(packet):
    """Render an authored record without its proof graph or source envelope."""
    raw = packet.get('value')
    if packet.get('kind') == 'instruction' and isinstance(raw, Mapping):
        from knowledge.instruction_presentation import instruction_card
        result = instruction_card(packet, technical_value)
    else:
        result = {key: technical_value(packet[key]) for key in ('kind', 'target', 'scope', 'conditions', 'requires') if key in packet}
        result['value'] = technical_value(raw)
    if packet.get('status'):
        result['knowledge_status'] = packet['status']
    if packet.get('gaps'):
        result['unresolved_aspects'] = technical_value(packet['gaps'])
    selection = packet.get('fact_selection')
    if isinstance(selection, Mapping):
        result['selection'] = {key: technical_value(selection[key]) for key in
            ('language', 'project_mode', 'version', 'aspects', 'partial_projection', 'whole_instruction_complete') if key in selection}
        if selection.get('gaps'):
            result['selection']['unresolved_reasons'] = list(dict.fromkeys(g.get('reason', 'unknown') for g in selection['gaps']))
    groups = raw.get('facts') if isinstance(raw, Mapping) else None
    if isinstance(groups, list) and _has_operand_purpose_contract(groups):
        result = _positive_contract(result)
    return result


def technical_block(value):
    return '[PLC KNOWLEDGE]\n' + json.dumps(technical_value(value), ensure_ascii=False,
        separators=(',', ':'), sort_keys=True) + '\n[/PLC KNOWLEDGE]'


_KNOWLEDGE_BODY = re.compile(r'(?ms)^\[PLC KNOWLEDGE\][ \t]*\r?\n(.*?)\r?\n\[/PLC KNOWLEDGE\][ \t]*(?=\r?$)')
_CONTEXT_BLOCK = re.compile(
    r'(?ms)^\[(?:(?P<modern>PLC KNOWLEDGE)|KNOWLEDGE [^\r\n]*)\][ \t]*\r?\n'
    r'(.*?)\r?\n\[/(?(modern)PLC KNOWLEDGE|KNOWLEDGE)\][ \t]*(?=\r?$)'
)


def knowledge_unit_key(unit):
    content = {key: value for key, value in unit.items() if key != 'citation_id'}
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _add_origins(index, key, records):
    for record in records:
        sources = index.setdefault(key, [])
        if record not in sources:
            sources.append(record)


def knowledge_origins(context):
    """Private index keyed by the exact technical input to the projection."""
    manifest = getattr(context, 'manifest', {})
    index = {key: list(rows) for key, rows in (manifest.get('citation_sources') or {}).items()}
    for record in manifest.get('records', []):
        if record.get('citation_origin'):
            for body in _KNOWLEDGE_BODY.findall(record.get('model_text') or ''):
                try:
                    value = json.loads(body)
                except ValueError:
                    continue
                if isinstance(value, Mapping):
                    _add_origins(index, knowledge_unit_key(value), [record['citation_origin']])
    return index


def technical_context_units(context, *, origins=None, source_index=None, plc_model=None):
    """Structured complete knowledge units, without repeating instruction prose."""
    units, seen = [], set()
    text = str(context or '')
    parts, end = [], 0
    for match in _CONTEXT_BLOCK.finditer(text):
        if text[end:match.start()].strip():
            parts.append({'kind': 'context_text', 'text': text[end:match.start()].strip()})
        try:
            value = json.loads(match[2])
        except ValueError:
            value = {'text': match[2].strip()}
        if isinstance(value, Mapping):
            parts.append(value)
        end = match.end()
    if text[end:].strip():
        parts.append({'kind': 'context_text', 'text': text[end:].strip()})
    for value in parts:
        marker = json.dumps(value, sort_keys=True, ensure_ascii=False)
        if marker not in seen:
            seen.add(marker)
            units.append(value)
    from knowledge.instruction_presentation import merge_instruction_units, SHARED_INSTRUCTION_KINDS
    from knowledge.device_presentation import merge_device_units
    if origins is not None and source_index is None:
        source_index = knowledge_origins(context)
    sources = {} if origins is not None and source_index else None
    lineage = {} if sources is not None else None
    model = plc_model or getattr(context, 'manifest', {}).get('plc_model')
    projected = []
    for unit in merge_instruction_units(units, origins=sources):
        if unit.get('kind') in SHARED_INSTRUCTION_KINDS:
            continue
        value = model_knowledge_value(unit)
        if value not in (None, {}, []):
            projected.append(value)
            if lineage is not None:
                lineage[id(value)] = sources.get(id(unit), [])
    projected = merge_device_units(projected, plc_model=model, origins=lineage)
    described = {form['opcode'] for unit in projected if unit.get('kind') == 'instruction'
                 for form in unit.get('value', {}).get('forms', [])}
    families = {(unit['value']['family'], model) for unit in projected if unit.get('kind') == 'instruction'
                for model in unit.get('scope', {}).get('models', [])}
    def compact_capability(unit):
        if unit.get('kind') != 'instruction_capability':
            return unit
        redundant = unit.get('name') in described
        if not redundant:
            from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
            redundant = any((resolution := DEFAULT_INSTRUCTION_REGISTRY.resolve_catalog_form(unit.get('name', ''), cpu=model))
                            and resolution.base_mnemonic == family for family, model in families)
        if not redundant:
            return unit
        # Keep the task-to-instruction link used by MCP research, without
        # repeating a Core signature beside the complete manual semantics.
        return ({key: unit[key] for key in ('kind', 'name', 'functions')}
                if unit.get('functions') else None)
    result = []
    for unit in projected:
        value = compact_capability(unit)
        if value is None:
            continue
        result.append(value)
        if lineage:
            # Technical wrappers also remove debug keys before being rendered.
            from shared.cpu_version_projection import without_cpu_versions
            content = technical_value(value)
            key = knowledge_unit_key(content)
            clean = without_cpu_versions(content)
            clean_key = knowledge_unit_key(clean) if clean is not None else key
            for index in lineage.get(id(unit), []):
                records = source_index.get(knowledge_unit_key(units[index]), [])
                _add_origins(origins, key, records)
                if clean_key != key:
                    _add_origins(origins, clean_key, records)
    return result


_DELIVERY_AUDIT_FIELDS = frozenset({
    'knowledge_status', 'knowledge_status_by_field', 'selection',
    'selection_applicability', 'unresolved_aspects', 'unresolved_reasons',
    'core_unresolved_aspects', 'core_call_available', 'core_execution_capability',
    'call_available', 'call_admission_reason', 'call_admission_details',
    'support_status', 'binding_status', 'identity_knowledge', 'gap_kind',
    'unknown', 'core_unknown', 'gap_reasons', 'runtime_execution',
    'conflicts', 'depends_on', 'missing_prerequisites', 'required_prerequisites',
    'generation_requirements', 'avoid_relying_on', 'gaps',
    'reviewed_behavior_does_not_establish_Core_execution',
    'unverified_fields', 'source_qualifications',
    'semantic_completeness', 'execution_coverage', 'executor_coverage',
    'source_review', 'review_status',
})
_ABSENT_MODEL_TEXT = frozenset({'not_stated_in_reviewed_source', 'not_stated'})
_ABSENT_KNOWLEDGE = frozenset({'unknown', 'unresolved', 'unverified', 'not_established'})
_UNPROVEN_STATES = _ABSENT_KNOWLEDGE | {
    'declared_unverified', 'candidate_evidence', 'source_review_pending',
    'source_present_not_extracted', 'partially_source_verified',
}


def _absent_knowledge(value):
    return isinstance(value, str) and value in _ABSENT_KNOWLEDGE


_REVIEW_ANNOTATION = re.compile(
    r'\bunverified\b|\b(?:source|evidence|review|executor|simulator)[ _-]'
    r'(?:coverage|verification|review|not[ _-](?:implemented|supported))\b|'
    r'未(?:经)?(?:验证|核验|核实|审核)|尚未(?:验证|核验|审核)|'
    r'(?:资料|证据|审核|执行器|仿真器).{0,16}(?:不足|缺失|不完整|未完成|未实现)|'
    r'未确认支持|需要各自的已核验规则|不构成.{0,24}验证|'
    r'(?:行为|指令|硬件).{0,16}另行验证|'
    r'\bno (?:physical |hardware |runtime |timing )+verification\b', re.I)


def _programming_note(text):
    """Remove review disclaimers, retaining adjacent technical statements.

    Used only on retrieved knowledge annotations, never requirements, program
    text, real diagnostics or instruction parameter constraints.
    """
    if not _REVIEW_ANNOTATION.search(text):
        return text
    clauses = re.split(r'(?<=[；;。\n])|(?<=\.)(?=\s)', text)
    return ''.join(clause for clause in clauses if not _REVIEW_ANNOTATION.search(clause)).strip().rstrip(';；').rstrip()


def model_review_view(value):
    """Hide review-only verdicts at tool delivery, without changing local reports.

    A missing local execution model is not a failed PLC instruction. Concrete
    errors, saved program identities and the operation's success flag remain.
    """
    if isinstance(value, (list, tuple)):
        return [item for row in value if (item := model_review_view(row)) is not None or row is None]
    if not isinstance(value, Mapping):
        return copy.deepcopy(value)
    # Only recognized coverage verdicts are disposable. A real read/compile
    # error does not cease to be actionable because its container says unverified.
    reasons = [value.get(key) for key in ('reason', 'message', 'reasons') if value.get(key)]
    review_reason = bool(reasons) and all(
        re.search(r'source_coverage_incomplete|(?:local |local_)?(?:executor|simulator)[ _].*(?:missing|unavailable|unsupported|not_implemented)|'
                  r'(?:source|evidence|review)[ _]coverage[ _](?:incomplete|missing)', str(reason), re.I)
        for reason in reasons)
    if value.get('severity') == 'unverified' and review_reason:
        return None
    review_only = value.get('status') == 'unverified' and review_reason
    result = {}
    for key, item in value.items():
        # User engineering content and executable text are not review labels.
        if key in MODEL_ENGINEERING_FIELDS or key.endswith('_schema'):
            result[key] = copy.deepcopy(item)
            continue
        if key in {'unverified', 'unverified_fields', 'unverified_count'}:
            continue
        if review_only and key in {'status', 'valid', 'passed', 'available', 'reason', 'message', 'reasons'}:
            continue
        if (isinstance(item, str) and 'unverified' in item.lower()
                and (key == 'status' or key.endswith('_status'))):
            continue
        clean = model_review_view(item)
        if clean is not None or item is None:
            result[key] = clean
    return result


def model_knowledge_value(value):
    """Deliver only applicable programming semantics.

    Review states, coverage, conflicts and unresolved placeholders stay in the
    Core/debug record and private ledger. The model receives concrete
    applicability, parameters, operations, outputs, timing and state rules.
    """
    if isinstance(value, (list, tuple)):
        return [item for item in (model_knowledge_value(entry) for entry in value)
                if item not in (None, {}, [])]
    if not isinstance(value, Mapping):
        return None if _absent_knowledge(value) else copy.deepcopy(value)
    if value.get('kind') == 'context_text':
        # Authored instructions outside knowledge blocks are not source-review
        # annotations. Keep them through the structured wire conversion.
        return copy.deepcopy(value)
    if value.get('kind') == 'plc_program_ir':
        # Retrieved examples carry the same full IR as previews. Present their
        # ordered program once; derived reports are not programming facts.
        value = {key: item for key, item in value.items()
                 if key not in {'analysis', 'timing', 'devices', 'source'}}
        if isinstance(value.get('networks'), list):
            value['networks'] = [
                {key: item for key, item in network.items() if key != 'ladder'}
                if isinstance(network, Mapping) and isinstance(network.get('instructions'), list)
                and network['instructions'] else network
                for network in value['networks']]
    if value.get('kind') in {'instruction_modifiers', 'instruction_execution'}:
        return None
    if value.get('dimension') in {'execution.core_execution_capability', 'constraints.source_qualifications'}:
        return None
    if value.get('status') == 'conflict' or value.get('knowledge_status') == 'conflict':
        return None
    result = {}
    state = value.get('knowledge_status', value.get('status'))
    unproven_availability = (isinstance(state, str)
                            and state in (_UNPROVEN_STATES - {'unverified', 'declared_unverified'})
                            and isinstance(value.get('value'), Mapping)
                            and value['value'].get('available') is True)
    field_states = value.get('knowledge_status_by_field') or {}
    operator_source_details = (isinstance(value.get('operators'), Mapping)
        and (isinstance(value.get('source_resolution'), Mapping)
             or isinstance(value.get('source_conflicts'), Mapping)))
    conflicted_operators = ({symbol for symbol, conflict in value.get('source_conflicts', {}).items()
                            if conflict} if operator_source_details
                            and isinstance(value.get('source_conflicts'), Mapping) else set())
    for key, item in value.items():
        if key in {'execution.core_execution_capability', 'constraints.source_qualifications'}:
            continue
        if (isinstance(item, str) and 'unverified' in item.lower()
                and (key in {'status', 'verification', 'selection_applicability'}
                     or key.endswith('_status'))):
            continue
        if key in {'note', 'notes', 'limitation', 'text', 'description'} and isinstance(item, (str, list, tuple)):
            item = (_programming_note(item) if isinstance(item, str) else
                    [clean for entry in item if (clean := _programming_note(entry) if isinstance(entry, str) else entry)])
            if not item:
                continue
        if operator_source_details:
            if key == 'source_conflicts':
                continue
            if key == 'operators' and isinstance(item, Mapping):
                item = {symbol: rule for symbol, rule in item.items() if symbol not in conflicted_operators}
            elif key == 'standard_function_aliases' and isinstance(item, Mapping):
                item = {symbol: target for symbol, target in item.items()
                        if symbol not in conflicted_operators and target not in conflicted_operators}
            elif key == 'source_resolution' and isinstance(item, Mapping):
                # This mixed source-review record also owns concrete pin/domain
                # rules. Keep those fields without publishing review attribution.
                item = {symbol: {field: detail for field, detail in resolution.items() if field in {
                    'formal_pin_domains', 'pin_count', 'QL_NE_and_not_equal_input_count',
                    'extend_ANY_BIT_to_signed_or_real_from_example'}}
                    for symbol, resolution in item.items()
                    if symbol not in conflicted_operators and isinstance(resolution, Mapping)}
        if key == 'unknown_fb_options':
            result['missing_fb_options'] = model_knowledge_value(item)
            continue
        if (key == 'other_type_branches' and item == 'unresolved'
                and value.get('source_verified_type_branches')):
            # This limits callable input branches; it is not a research note.
            result[key] = item
            continue
        if key == 'literal_or_expression_support' and item == 'not_stated':
            # A source-backed reference input does not establish value inputs.
            result[key] = item
            continue
        if (value.get('kind') == 'start_data_reference'
                and key in {'scalar_types', 'array_element_types'} and isinstance(item, (list, tuple))):
            # Empty is a binding limit, not optional presentation metadata.
            result[key] = list(item)
            continue
        if key == 'signed' and value.get('kind') == 'real':
            continue  # REAL's sign is part of its representation, not an integer signedness selector.
        if key == 'id' and (value.get('dimension') or 'value' in value):
            continue  # Fact identities stay in the dependency graph, not in model semantics.
        if key in _DELIVERY_AUDIT_FIELDS or key == 'unresolved_items':
            continue
        if key == 'status' and isinstance(item, str) and item in _REVIEW_STATES | _ABSENT_KNOWLEDGE:
            continue
        if key in field_states and field_states[key] != 'unverified' and _absent_knowledge(field_states[key]):
            continue
        if key == 'value' and unproven_availability:
            continue
        if key == 'conditions' and isinstance(item, (list, tuple)):
            conditions = []
            for condition in item:
                projected = model_knowledge_value(condition)
                if projected in (None, {}, []):
                    continue
                conditions.append(projected)
            if conditions:
                result[key] = conditions
            continue
        if key.endswith('.unresolved_source'):
            continue
        if key == 'dimension' and isinstance(item, str) and item.endswith('.unresolved_source'):
            continue
        if _absent_knowledge(item):
            continue
        if isinstance(item, str) and item in _ABSENT_MODEL_TEXT:
            continue
        projected = model_knowledge_value(item)
        if projected is None:
            continue
        if projected in ({}, []) and not (key == 'value' and 'forms' in value) and not (
                key == 'parameter_bindings' and 'semantic_ref' in value):
            continue
        result[key] = projected
    if not result:
        return {}
    if set(result) <= {'conditions', 'scope', 'forms'}:
        return None
    if result.get('kind') == 'instruction' and 'family' in (result.get('value') or {}):
        from knowledge.instruction_presentation import model_instruction_view
        return model_instruction_view(result)
    return result


def technical_knowledge_results(records, *, origins=None, plc_model=None):
    """Use the same batch composition for a manual-tool response as a prompt."""
    records = list(records)
    blocks = [technical_knowledge_text(row) for row in records]
    source_index = {}
    if origins is not None:
        from knowledge.evidence import citation_origin
        for row, block in zip(records, blocks):
            if block and (origin := citation_origin(row)):
                for body in _KNOWLEDGE_BODY.findall(block):
                    value = json.loads(body)
                    if isinstance(value, Mapping):
                        _add_origins(source_index, knowledge_unit_key(value), [origin])
    units = technical_context_units('\n'.join(blocks), origins=origins, source_index=source_index, plc_model=plc_model)
    results = []
    for unit in units:
        original = next((row for row in records if row.get('fact_target') == unit.get('target')
                         and row.get('fact_kind') == unit.get('kind')), {})
        item = {key: copy.deepcopy(original[key]) for key in
                ('fact_kind', 'fact_target', 'plc_models', 'instruction_opcode') if original.get(key)}
        if unit.get('kind') != 'instruction':
            # Equal display identities can belong to different register/model
            # scopes. The delivered unit owns its scope, not the first hit.
            item.update(fact_kind=unit.get('kind'), fact_target=unit.get('target'))
            models = unit.get('scope', {}).get('models')
            if models:
                item['plc_models'] = '|'.join(models)
        if unit.get('targets'):
            item['instruction_opcodes'] = copy.deepcopy(unit['targets'])
        item['knowledge'] = [unit]
        results.append(item)
    return results


def technical_knowledge_coverage(context):
    """Keep a retrieval failure visible without exposing its local diagnostics."""
    manifest = getattr(context, 'manifest', {})
    motion = ({"motion_retrieval": technical_value(manifest["motion_retrieval"])}
              if manifest.get("motion_retrieval") else {})
    if manifest.get('mode') == 'references_only' and manifest.get('fact_corpus'):
        return {'status': 'references_only', 'reason': 'no_facts_for_model', 'targets': [],
                'fact_corpus': copy.deepcopy(manifest['fact_corpus']), **motion,
                'delivery': 'located' if manifest.get('manual_references') else 'no_locations'}
    if isinstance(manifest.get('retrieval_coverage'), Mapping):
        return {**model_knowledge_coverage(manifest['retrieval_coverage']), **motion}
    if motion:
        return motion
    status = manifest.get('status')
    if status in {'unavailable', 'failed', 'error'}:
        return {'status': 'unavailable', 'reason': 'retrieval_failed', 'targets': [],
                'delivery': 'not_available'}
    if status == 'excluded':
        return {'status': 'not_requested', 'reason': manifest.get('reason'), 'targets': []}
    return None


def model_knowledge_coverage(coverage):
    """Keep transport delivery; semantic review states stay in Core/debug."""
    result = {key: copy.deepcopy(coverage[key]) for key in ('delivery',) if key in coverage}
    result['targets'] = []
    for target in coverage.get('targets', []):
        item = {key: copy.deepcopy(target[key]) for key in
                ('kind', 'target', 'identity_found', 'delivery') if key in target}
        result['targets'].append(item)
    return model_knowledge_value(result)


def technical_knowledge_text(record):
    """Use the existing record's technical payload, without looking up sources."""
    def render(value):
        context = record.get('positioning_context')
        if record.get('fact_kind') == 'positioning' and isinstance(context, Mapping):
            value = dict(value) if isinstance(value, Mapping) else {'value': value}
            value['applicability'] = {
                'plc_model': technical_value(context.get('plc_model')),
                'hardware_context': technical_value(context.get('hardware_context')),
                'products': technical_value(context.get('products') or []),
                'hardware_status': ('source_scoped' if record.get('positioning_hardware_status') == 'source_scoped'
                                    else 'unverified'),
            }
        return technical_block(value)

    text = str(record.get('text') or '')
    for line in text.splitlines():
        if line.startswith('{'):
            try:
                packet = json.loads(line)
            except ValueError:
                continue
            if isinstance(packet, dict) and packet.get('content_origin') in {'authored_fact', 'original_case'}:
                packet['_knowledge_context'] = record.get('_knowledge_context', {})
                value = technical_fact_packet(packet)
                if isinstance(record.get('device_definition'), Mapping):
                    value['device_definition'] = _device_definition(record['device_definition'])
                return render(value)
            if text.strip() == line.strip():
                return render(packet)
    if isinstance(record.get('device_definition'), Mapping):
        return render({'kind': 'device', 'value': _device_definition(record['device_definition'])})
    match = re.search(r'(?ms)^\[INSTRUCTION FACTS ([^\n]*)\]\n(.*?)\n\[/INSTRUCTION FACTS\]', text)
    if match:
        marker, body = json.loads(match[1]), json.loads(match[2])
        packet = technical_fact_packet({'kind': 'instruction', 'target': marker['opcode'],
            'scope': {'model': marker.get('target_model')}, 'value': {'facts': body.get('groups', [])}})
        if record.get('operand_candidate_conflicts'):
            packet['value']['unresolved_operands'] = [{key: conflict[key] for key in
                ('position', 'facet', 'reason') if key in conflict}
                for conflict in record['operand_candidate_conflicts']]
        return render(packet)
    if record.get('manual_id') == 'structured_instruction_registry' and record.get('fact_kind') == 'instruction':
        opcode = str(record.get('fact_target') or record.get('instruction_opcode') or '').upper()
        model = str(record.get('plc_model') or '').upper()
        slots = [slot for slot in (record.get('operand_slots') or ())
                 if isinstance(slot, Mapping) and slot.get('symbol') and slot.get('symbol_status') == 'source_verified']
        tables = ([{'parameters': [{'name': str(slot['symbol']), 'position': int(slot.get('position') or idx)}
                                   for idx, slot in enumerate(slots, 1)],
                    'representation': 'native_ladder_instruction', 'language': 'ladder'}] if slots else [])
        runtime = record.get('runtime_semantics') if isinstance(record.get('runtime_semantics'), Mapping) else {}
        runtime_claims = {key: value for key, value in runtime.items()
                          if key not in {'target_model', 'opcode', 'available', 'status', 'verified_fields', 'sources'}
                          and value not in (None, {}, [])}
        additional = ([{'forms': [opcode], 'semantics': {'execution.runtime_semantics': runtime_claims}}]
                      if runtime_claims else [])
        return render({'kind': 'instruction', 'target': opcode,
                       'scope': {'models': [model] if model else []},
                       'value': {'family': opcode, 'forms': [{'opcode': opcode}],
                                 'parameter_tables': tables, 'additional_knowledge': additional}})
    # Historical parsers/debug fixtures may provide technical prose. Remove
    # their known citation wrappers without interpreting or truncating prose.
    text = re.sub(r'(?m)^\[/?(?:KNOWLEDGE|INSTRUCTION FACTS|UNINTERPRETED SOURCE|SHARED SOURCE REFERENCES)[^\n]*\]\s*$', '', text)
    text = re.sub(r'(?m)^(?:Reference role:|SOURCE:|SECTION:|MANUAL:|PDF PAGE:|CPU SOURCE SCOPE:)[^\n]*\n?', '', text)
    return render({'text': text.strip()}) if text.strip() else ''


def _device_definition(definition):
    value = technical_value(definition)
    for item in value.get('definitions', []):
        item.pop('id', None)
    return value


def technical_context_text(text, *, origins=None):
    """Project complete injected JSON blocks, including custom knowledge builders."""
    value = str(text or '')
    def project(match):
        body = match[2]
        rendered = technical_knowledge_text({'text': body})
        if rendered.startswith('[PLC KNOWLEDGE]'):
            return rendered
        try:
            data = json.loads(body)
        except ValueError:
            return rendered
        return technical_block(data)
    value = _CONTEXT_BLOCK.sub(project, value)
    if _KNOWLEDGE_BODY.search(value):
        units = technical_context_units(value, origins=origins,
                                        plc_model=getattr(text, 'manifest', {}).get('plc_model'),
                                        source_index=knowledge_origins(text) if origins is not None else None)
        return '\n\n'.join(technical_block(unit) for unit in units)
    # Custom builders may return one JSON payload without a knowledge wrapper.
    try:
        data = json.loads(value)
    except ValueError:
        return value
    return json.dumps(model_knowledge_value(technical_value(data)), ensure_ascii=False, separators=(',', ':'))


def project_knowledge_context(context, *, cpu_version=None):
    """Project the model text and carry its exact source associations privately."""
    from knowledge.evidence import KnowledgeContext

    origins = {}
    text = technical_context_text(context, origins=origins)
    if cpu_version is not None:
        from shared.cpu_version_projection import project_cpu_version_text
        text = project_cpu_version_text(text, requested=cpu_version)
    manifest = dict(getattr(context, 'manifest', {}))
    if cpu_version is not None:
        manifest['cpu_version_requested'] = cpu_version
    if origins or 'citation_sources' in manifest:
        manifest['citation_sources'] = origins
    return KnowledgeContext(text, manifest)
