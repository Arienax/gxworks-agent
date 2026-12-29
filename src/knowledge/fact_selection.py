# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Task projection of authored facts, never a PLC admission or source rewrite.

Select relevant roots, then preserve their full prerequisites, conditions and
uncertainties. Unknown applicability is retained; only proven mismatches are
excluded as roots. The authoritative corpus and checker inputs stay untouched.
"""
from __future__ import annotations
import copy
import json
import re
from collections.abc import Mapping
from plc.instruction_definition import DEFINITION_DIMENSIONS, DefinitionError, select_fact_dependencies

_ALIASES = {
    'arity': ('parameters.arity', 'parameters.typed_operands'),
    'order': ('parameters.order', 'parameters.source_order', 'parameters.typed_operands'),
    'roles': ('parameters.roles', 'parameters.operand_roles', 'parameters.typed_operands'),
    'types': ('parameters.types', 'parameters.value_type', 'parameters.storage_domain',
              'parameters.width', 'parameters.source_width', 'parameters.typed_operands'),
    'devices': ('parameters.devices', 'constraints.operand_devices'),
    'st_call': ('parameters.st_signature', 'parameters.language_expression'),
    'fbd_call': ('parameters.fbd_signature', 'parameters.fbd_pins', 'parameters.language_expression'),
}
_PREFIXES = {'parameters': ('parameters.',), 'memory': ('memory.',), 'effects': ('effects.', 'memory.'), 'execution': ('execution.',),
    'constraints': ('constraints.',), 'same_scan': ('execution.same_scan', 'effects.same_scan'),
    'first_execution': ('execution.first_execution', 'execution.startup', 'execution.mode_change'),
    'jump': ('execution.jump',), 'timing_state': ('execution.',), 'disabled': ('execution.', 'effects.')}
_FACETS = {'purpose': 'purpose', 'unit': 'unit', 'encoding': 'encoding',
           'operand_range': 'range', 'operand_condition': 'condition'}


def _wanted(fact, aspects, *, include_mandatory=True):
    dimension = fact.get('dimension', '')
    # Identity/availability and capability limits must survive narrowing.
    if include_mandatory and (dimension.startswith('identity.') or dimension in {'constraints.cpu_availability', 'execution.core_execution_capability'}):
        return True
    if not aspects:
        return True
    if include_mandatory and set(aspects).intersection(_FACETS) and dimension in {'parameters.arity', 'parameters.order', 'parameters.source_order', 'parameters.typed_operands'}:
        return True
    for aspect in aspects:
        if aspect == 'programming_semantics' and dimension.split('.', 1)[0] in DEFINITION_DIMENSIONS:
            return True
        if dimension == aspect or dimension.startswith(aspect + '.') or dimension in _ALIASES.get(aspect, ()) or any(dimension.startswith(p) for p in _PREFIXES.get(aspect, ())):
            return True
        if aspect in _FACETS and (dimension.endswith('.' + _FACETS[aspect]) or
                aspect == 'operand_range' and dimension == 'constraints.numeric_ranges'):
            return True
    return False


def _since_first_release(fact, condition, *, model, opcode, language, context):
    """A missing installed version cannot disqualify an all-releases identity.

    JY997D16601-R pp.918-920 give each CPU's first release. This implication
    is for a positive model admission only. A change of flag behaviour (e.g.
    MUL at 2.30), a later feature or an explicit version request stays guarded.
    """
    if (language != 'ladder' or context.get('project_mode') not in ('native_ladder_instruction', 'native_ladder')
            or 'cpu_version' in context or context.get('check_cpu_version') or context.get('$CHECK_CPU_VERSION')
            or fact.get('dimension') != 'identity.applicability' or fact.get('status') != 'source_verified'
            or fact.get('verification') != 'source_checked'
            or not isinstance(condition, Mapping) or set(condition) != {'context', 'minimum_by_model'}
            or condition['context'] != 'cpu_version'):
        return False
    scope = fact.get('scope') or {}
    value = fact.get('value')
    if (scope.get('models') != [model] or scope.get('forms') != [opcode] or scope.get('languages') != ['ladder']
            or not isinstance(value, Mapping) or value.get('available') is not True
            or value.get('minimum_cpu_versions') != condition['minimum_by_model']):
        return False
    from plc.instruction_constraints import version_condition_bounds, documented_version_parts
    from plc.fx_native import fx3_form_since_release
    from plc.runtime_semantics import _control_facts
    domain = _control_facts().get('cpu_version_domain', {}).get(model)
    if not domain or not fx3_form_since_release(opcode, model):
        return False
    edition = {(s['manual_id'], s['revision']) for s in domain['sources']}
    if not any((s.get('manual_id'), s.get('revision')) in edition
               and (s.get('pdf_page') or s.get('pdf_pages')) for s in fact.get('sources', ())):
        return False
    try:
        bounds = version_condition_bounds(condition, model=model)
        return bounds == ('cpu_version', documented_version_parts(domain['first_release']), None, False)
    except (DefinitionError, TypeError, ValueError, KeyError):
        return False


def _applicability(fact, *, opcode, model, language, version, context):
    unknown = bool(set(fact.get('scope', {})) - {'forms', 'models', 'languages', 'versions'})
    for key, actual in (('forms', opcode), ('models', model), ('languages', language), ('versions', version)):
        choices = fact.get('scope', {}).get(key)
        if choices:
            if actual is None: unknown = True
            elif actual not in choices: return 'not_applicable'
    from plc.instruction_constraints import _condition
    values = context.get('parameter_values', {})
    values = values if isinstance(values, Mapping) else {}
    for condition in fact.get('conditions', ()):
        try:
            if not _condition(condition, values, context): return 'not_applicable'
        except (DefinitionError, TypeError, ValueError, KeyError):
            if _since_first_release(fact, condition, model=model, opcode=opcode, language=language, context=context):
                continue
            unknown = True
    # Source-level conditions must not disappear through a projection.
    if any(source.get('conditions') or source.get('applicability') for source in fact.get('sources', ())):
        unknown = True
    return 'unverified' if unknown else 'applicable'


def _ladder_query_operands(query, *, opcode, model):
    """One literal native instruction. Do not bind prose, labels or another owner's query."""
    from plc.validation import parse_device_address, parse_indexed_device_address

    if not isinstance(query, str) or not query.isascii() or '\n' in query or '\r' in query:
        return None
    fields = query.upper().split()
    if len(fields) < 2 or fields[0] != opcode:
        return None
    # An unqualified S device may select an SFC step in these forms.
    # A matching count alone cannot determine the enclosing block.
    if (opcode in {'OUT', 'SET', 'RST'} and model in {'FX5S', 'FX5UJ', 'FX5U', 'FX5UC'}
            and re.match(r'(?:S|BL)[0-9]', fields[1])):
        return None
    for token in fields[1:]:
        if re.fullmatch(r'K[+-]?[0-9]{1,10}|H[0-9A-F]{1,8}', token):
            continue
        if (len(token) > 48 or not re.fullmatch(r'[A-Z][A-Z0-9.]*', token)
                or not (parse_device_address(token, model) or parse_indexed_device_address(token, model))):
            return None
    return fields[1:]


def _other_ladder_form(fact, *, opcode, model, tokens):
    """A matched table can rule out other counts, never prove a range or machine state."""
    if fact.get('status') != 'source_verified' or fact.get('verification') != 'source_checked':
        return False
    value = fact.get('value') or {}
    if isinstance(value, Mapping) and value.get('representation') == 'native_ladder_instruction':
        dimension = fact.get('dimension')
        if dimension == 'parameters.arity' and value.get('minimum') == value.get('maximum'):
            count = value.get('maximum')
        elif dimension == 'parameters.order' and isinstance(value.get('symbols'), list):
            count = len(value['symbols'])
        elif dimension == 'parameters.typed_operands':
            count = value.get('operand_count')
        else:
            count = None
        if type(count) is int and count >= 0 and count != len(tokens):
            return True
    # FX5 JY997D55801-AC pp.981-982,987-992: the SFC forms take BL or S.
    # This does not decide whether the enclosing *program* is an SFC.
    if (model in {'FX5U', 'FX5UC', 'FX5UJ', 'FX5S'} and opcode in {'OUT', 'SET', 'RST'}
            and {'context': 'program_context', 'equals': 'sfc'} in fact.get('conditions', ())):
        from plc.validation import parse_device_address, parse_indexed_device_address
        direct = parse_device_address(tokens[0], model)
        if not direct:
            indexed = parse_indexed_device_address(tokens[0], model)
            direct = indexed['base'] if indexed else None
        return bool(direct and direct[0] not in {'BL', 'S'})
    return False


def _owner_key(packet):
    value = packet.get('value') or {}
    scope = packet.get('scope') or {}
    model = value.get('target_model') or scope.get('model')
    models = (model,) if model else tuple(sorted(scope.get('models') or ()))
    return (str(packet.get('target') or value.get('opcode') or '').upper(), models)


def _packet_nodes(packet):
    yield packet
    for related in (packet.get('value') or {}).get('related_instructions', ()):
        if isinstance(related, dict):
            yield from _packet_nodes({'target': related.get('opcode'), 'value': related})


def project_packet(packet, *, plc_model, language=None, aspects=None, project_mode=None,
                   instance_context=None, version=None, query=None, _dependency_pool=None):
    """Return a detached, explicitly partial packet with complete root closures."""
    result = copy.deepcopy(packet)
    value = result.get('value')
    if not isinstance(value, dict) or not isinstance(value.get('facts'), list):
        return result
    from plc.target_identity import target_members
    members = target_members(plc_model)
    owner_models = (packet.get('scope') or {}).get('models', ())
    model = (packet.get('scope') or {}).get('model') or value.get('target_model') or (
        next((member for member in members if member in owner_models), None) if owner_models else None) or plc_model
    owner_mismatch = (model not in members and model != plc_model) or bool(owner_models and not set(owner_models).intersection(members))
    opcode = str(packet.get('target') or value.get('opcode') or '').upper()
    context = copy.deepcopy(dict(instance_context)) if isinstance(instance_context, Mapping) else {}
    context.pop('memory_reader', None)  # Retrieval never executes a caller-supplied memory reader.
    context['$PLC_MODEL'] = model
    context['$LANGUAGE'] = language
    if project_mode is not None: context['project_mode'] = project_mode
    aspects = list(dict.fromkeys([aspects] if isinstance(aspects, str) else aspects or ()))
    facts = value['facts']
    from plc.instruction_constraints import bind_operand_signature
    context.pop('$OPERAND_ROLES', None)
    tokens = None
    if (not owner_mismatch and language == 'ladder' and 'parameter_values' not in context
            and context.get('project_mode') in ('native_ladder', 'native_ladder_instruction')):
        tokens = _ladder_query_operands(query, opcode=opcode, model=model)
        if tokens:
            context['parameter_values'] = {'$OPERANDS': tokens}
    try:
        inputs = context.get('parameter_values')
        signature = bind_operand_signature(facts, target=opcode, plc_model=model, language=language,
                                           version=version, context=context,
                                           operand_tokens=inputs.get('$OPERANDS') if isinstance(inputs, Mapping) else None)
    except DefinitionError:
        signature = None  # The dependency selector below reports malformed graphs.
    if signature is not None:
        context['$OPERAND_ROLES'] = signature
    by_id = {f.get('id'): f for f in facts}
    gaps, roots, selected = [], [], set()
    if len(by_id) != len(facts):
        result.setdefault('gaps', []).append('fact_selection_duplicate_identity')
        result['fact_selection'] = {'whole_instruction_complete': False, 'gaps': [{'reason': 'duplicate_identity'}]}
        return result  # Do not arbitrarily choose an ambiguous fact.
    applicability = {identity: _applicability(f, opcode=opcode, model=model, language=language,
        version=version, context=context) for identity, f in by_id.items()}
    if tokens and signature is not None and len(signature) == len(tokens):
        for identity, fact in by_id.items():
            if _other_ladder_form(fact, opcode=opcode, model=model, tokens=tokens):
                applicability[identity] = 'not_applicable'
    signature_pool = (_dependency_pool or {}).get(_owner_key(packet), {})
    def signature_complete(identity):
        closure_facts, seen, active = {}, set(), set()
        def visit(key):
            if key in active: return False
            if key in seen: return True
            fact = by_id.get(key)
            if fact is None:
                candidates = {json.dumps(f, sort_keys=True): f for f in signature_pool.get(key, ())}
                if len(candidates) != 1: return False
                fact = next(iter(candidates.values()))
            if _applicability(fact, opcode=opcode, model=model, language=language,
                    version=version, context=context) != 'applicable': return False
            active.add(key)
            if not all(visit(dep) for dep in fact.get('depends_on', ())): return False
            active.remove(key)
            seen.add(key)
            closure_facts[key] = fact
            return True
        if not visit(identity): return False
        try:
            closure = select_fact_dependencies(list(closure_facts.values()), [identity],
                opcode=opcode, model=model, language=language, version=version)
            return not closure['gaps'] and closure.get('source_verification_complete', False)
        except (DefinitionError, TypeError, ValueError, KeyError):
            return False
    signatures, unsafe_signature = set(), False
    for identity, fact in by_id.items():
        if fact.get('dimension') not in {'parameters.order', 'parameters.source_order'}:
            continue
        if applicability[identity] == 'not_applicable' or not fact.get('value', {}).get('symbols'):
            continue
        if not signature_complete(identity):
            unsafe_signature = True
            gaps.append({'fact_id': identity, 'reason': 'operand_order_dependency_unresolved'})
        else:
            signatures.add(tuple(fact['value']['symbols']))
    positions = set()
    if len(signatures) > 1:
        gaps.append({'reason': 'ambiguous_operand_order'})
    elif signatures and not unsafe_signature and 'programming_semantics' not in aspects:
        for index, symbol in enumerate(next(iter(signatures)), start=1):
            if isinstance(symbol, str) and re.search(r'(?<![A-Za-z0-9_])' + re.escape(symbol) + r'(?![A-Za-z0-9_])', str(query or ''), re.I):
                positions.add(index)
    for identity, fact in by_id.items():
        position = re.match(r'parameters\.(\d+)\.', fact.get('dimension', ''))
        selected_position = not positions or not position or int(position[1]) in positions
        if not owner_mismatch and selected_position and _wanted(fact, aspects) and applicability[identity] != 'not_applicable':
            roots.append(identity)
    for aspect in aspects:
        if not any(_wanted(by_id[identity], [aspect], include_mandatory=False) for identity in roots):
            gaps.append({'reason': 'requested_aspect_not_selected', 'aspect': aspect})
    if signature is not None and any(
            condition.get('kind') == 'operand_form'
            for identity in roots for condition in by_id[identity].get('conditions', ())
            if isinstance(condition, Mapping)):
        # A narrow effects query still needs the signature used to resolve a
        # structural operand-form condition. Include its original closure;
        # do not manufacture a new source dependency or discard the condition.
        for identity, fact in by_id.items():
            if (fact.get('dimension') == 'parameters.typed_operands'
                    and tuple(str(p.get('name', '')).upper() for p in fact.get('value', {}).get('operands', [])) == signature
                    and fact.get('verification') == 'source_checked' and signature_complete(identity)
                    and identity not in roots):
                roots.append(identity)
    if owner_mismatch: gaps.append({'reason': 'owner_model_not_requested'})
    # Complete prerequisites from this retrieval's same-owner pool only.
    # Added prerequisites never become extra task roots.
    pool = (_dependency_pool or {}).get(_owner_key(packet), {})
    visited = set()
    def gather(identity):
        if identity in visited: return
        visited.add(identity)
        if identity not in by_id:
            candidates = pool.get(identity, ())
            unique = {json.dumps(f, sort_keys=True): f for f in candidates}
            if len(unique) == 1:
                fact = copy.deepcopy(next(iter(unique.values())))
                by_id[identity] = fact
                facts.append(fact)
                applicability[identity] = _applicability(fact, opcode=opcode, model=model,
                    language=language, version=version, context=context)
            elif len(unique) > 1:
                gaps.append({'fact_id': identity, 'reason': 'ambiguous_dependency_identity'})
        for dependency in by_id.get(identity, {}).get('depends_on', ()):
            gather(dependency)
    for identity in roots: gather(identity)
    # Use the shared atomic closure checker for diagnostics. Unknown/conflicting
    # roots are deliberately still delivered below, with their original status.
    try:
        closure = select_fact_dependencies(facts, roots, opcode=opcode, model=model,
            language=language, version=version, allow_unknown_scope=True)
        gaps.extend(closure['gaps'])
    except (DefinitionError, TypeError, KeyError, ValueError):
        gaps.append({'reason': 'fact_selection_graph_invalid'})
    def include(identity, stack=()):
        if identity in stack:
            gaps.append({'fact_id': identity, 'reason': 'cyclic_dependency'}); return
        if identity in selected: return
        fact = by_id.get(identity)
        if fact is None:
            gaps.append({'fact_id': identity, 'reason': 'missing_dependency'}); return
        selected.add(identity)
        if applicability[identity] != 'applicable':
            gaps.append({'fact_id': identity, 'reason': 'dependency_' + applicability[identity]})
        for dep in fact.get('depends_on', ()): include(dep, (*stack, identity))
    for identity in roots: include(identity)
    value['facts'] = [f for f in facts if f.get('id') in selected]
    if isinstance(value.get('related_instructions'), list):
        related_values = []
        for related in value['related_instructions']:
            if not isinstance(related, dict): continue
            projected = project_packet({'kind': 'instruction', 'target': related.get('opcode'),
                'value': related}, plc_model=plc_model, language=language, aspects=aspects,
                project_mode=project_mode, instance_context=instance_context, version=version, query=query,
                _dependency_pool=_dependency_pool)
            related_values.append(projected['value'])
            gaps.extend(projected.get('fact_selection', {}).get('gaps', ()))
        value['related_instructions'] = related_values
    for fact in value['facts']:
        fact['selection_applicability'] = applicability[fact['id']]
    # A selected empty packet is still explicit evidence of a coverage gap.
    if not roots: gaps.append({'reason': 'no_applicable_requested_facts'})
    result['fact_selection'] = {'policy': 'task_roots_with_full_dependencies_v1',
        'language': language, 'project_mode': project_mode, 'version': version,
        'aspects': aspects, 'root_ids': roots, 'selected_count': len(selected),
        'available_count': len(facts), 'partial_projection': len(selected) != len(facts),
        'gaps': list({json.dumps(g, sort_keys=True): g for g in gaps}.values()),
        'whole_instruction_complete': False}
    if gaps:
        result['gaps'] = list(dict.fromkeys([*result.get('gaps', []), 'task_selection_unresolved']))
    return result


def project_instruction_records(records, **options):
    """Narrow authored JSON envelopes only; leave legacy evidence unmodified."""
    records = list(records)
    dependency_pool = {}
    for record in records:
        for line in str(record.get('text', '')).splitlines():
            if not line.startswith('{'): continue
            try: packet = json.loads(line)
            except ValueError: continue
            if not isinstance(packet, dict) or packet.get('content_origin') != 'authored_fact' or packet.get('kind') != 'instruction': continue
            for node in _packet_nodes(packet):
                key = _owner_key(node)
                # No explicit owner identity means no safe cross-record join.
                if not key[0] or not key[1]: continue
                pool = dependency_pool.setdefault(key, {})
                for fact in (node.get('value') or {}).get('facts', ()):
                    pool.setdefault(fact.get('id'), []).append(fact)
    results = []
    for record in records:
        row = copy.deepcopy(record)
        lines = str(row.get('text', '')).splitlines()
        for index, line in enumerate(lines):
            if not line.startswith('{'): continue
            try: packet = json.loads(line)
            except ValueError: continue
            if not isinstance(packet, dict) or packet.get('content_origin') != 'authored_fact' or packet.get('kind') != 'instruction': continue
            projected = project_packet(packet, _dependency_pool=dependency_pool, **options)
            lines[index] = json.dumps(projected, ensure_ascii=False, separators=(',', ':'))
            row['text'] = '\n'.join(lines)
            row['fact_selection'] = copy.deepcopy(projected.get('fact_selection', {}))
            break
        results.append(row)
    return results
