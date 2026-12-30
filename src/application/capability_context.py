# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Task-relevant capability hints and explicit facts shared by context adapters."""
from __future__ import annotations

import copy
import json
import re

from knowledge.evidence import KnowledgeContext, estimate_tokens
from plc.maintainability import SELECTION_POLICY, SELECTION_POLICY_VERSION
from shared.model_context import technical_block, technical_value, project_knowledge_context


_BLOCK = re.compile(r"(?ms)(?:^Reference role:[^\n]*\n)?^\[KNOWLEDGE ([^\n]*)\]\n.*?^\[/KNOWLEDGE\]")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _candidate_brief(candidate, target_mode):
    brief = {k: copy.deepcopy(candidate[k]) for k in
             ("kind", "name", "purpose", "interface", "execution", "unknown", "functions")}
    if candidate['kind'] == 'instruction':
        # Registry coverage describes Core call support. Keep it separate from
        # the source-backed programming semantics delivered by the retriever.
        brief['kind'] = 'instruction_capability'
        for key in ('interface', 'execution', 'unknown'):
            brief['core_' + key] = brief.pop(key)
    if candidate.get("st_call"):
        brief["st_call"] = copy.deepcopy(candidate["st_call"])
    if candidate.get("target_call"):
        brief["target_call"] = copy.deepcopy(candidate["target_call"])
    if target_mode == "fbd" and candidate["kind"] == "project_callable":
        brief["interface"] = {"catalog_reference": candidate["sources"][0]["identity"]}
    return technical_value(brief)


def _call_contract_units(records, *, plc_model, explicit):
    """Prioritize complete declarations already relevant to this retrieval.

    The Core catalogue owns signatures; the application selects whole units.
    No reference program, device allocation or expected result is inserted.
    """
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    names = [str(t.get("opcode") or "") for t in explicit]
    # Only declared evidence targets qualify. Incidental mnemonics in examples,
    # navigation or comparisons must not expand the implementation catalogue.
    names += [str(row.get("instruction_opcode") or "") for row in records]
    contracts = {name: DEFAULT_INSTRUCTION_REGISTRY.describe_call(name, cpu=plc_model)
                 for name in dict.fromkeys(names) if name}
    st_names = {}
    for name, contract in contracts.items():
        if not contract:
            # Resolve aliases through catalogue metadata. Hydrating every
            # registered form for an absent signature retains a CPU's owners.
            form = DEFAULT_INSTRUCTION_REGISTRY.resolve_st_call(name, cpu=plc_model)
            if form and form.spec.st_call and form.spec.st_call['name'] == name:
                st_names[name] = form.opcode
    units, seen = [], set()
    for name in names:
        opcode = st_names.get(name, name)
        if opcode in seen:
            continue
        seen.add(opcode)
        contract = contracts.get(name) or (
            DEFAULT_INSTRUCTION_REGISTRY.describe_call(opcode, cpu=plc_model) if name in st_names else {})
        if contract:
            identity = "call-contract:" + plc_model + ":" + opcode
            units.append((identity, technical_block(contract)))
    return units


def public_discovery(value):
    """One compact projection for Web and MCP; full retrieval stays in records."""
    if not isinstance(value, dict):
        return None
    keys = ("version", "target_mode", "functions", "policy_version", "selection_scope", "repair_scope", "included_candidates", "recall_lanes",
            "omitted_candidates", "included_evidence", "omitted_evidence", "replaced_evidence",
            "gaps", "tokens", "model_calls", "deduplicated_units", "experiment_arm",
            "composition", "relations", "composition_units", "included_composition_units", "omitted_composition_units", "expansion",
            "relation_omissions", "included_call_contracts", "omitted_call_contracts")
    result = {k: copy.deepcopy(value[k]) for k in keys if k in value}
    included = set(value.get("included_candidates", []))
    result["candidates"] = [{k: copy.deepcopy(c[k]) for k in
        ("id", "kind", "name", "purpose", "execution", "unknown", "functions", "sources") if k in c}
        for c in value.get("candidates", []) if c.get("id") in included]
    delivered = set(value.get("included_composition_units", []))
    if "composition_units" in result:
        result["composition_units"] = [r for r in result["composition_units"] if r.get("id") in delivered]
    if "relations" in result:
        result["relations"] = [r for r in result["relations"] if "relation:" + r["id"] in delivered]
    from application.generation_support import public_generation_value
    return public_generation_value(result)


def augment_generation_knowledge(requirement, knowledge="", *, plc_model="FX3U", target_mode="ladder",
                                 confirmed_spec=None, catalog=(), token_budget=None, repair_scope=None,
                                 selected_plan_query=None, for_analysis=False, check_cpu_version=None):
    """Deliver relevant complete discovery units; legacy token_budget is ignored."""
    from knowledge.mode import is_references_only, manual_fact_gap
    from knowledge.motion_intent import LITERAL_NAMES, motion_intent, rejects_motion_control
    motion = motion_intent(requirement)
    withdrawn = rejects_motion_control(requirement)
    if is_references_only() or manual_fact_gap(plc_model):
        if "manual_references" in getattr(knowledge, "manifest", {}) or repair_scope is not None:
            return knowledge
        from knowledge.manual_locator import manual_reference_context
        from application.generation_support import _build_knowledge_query
        query = requirement if motion.active or withdrawn else _build_knowledge_query(
            requirement, selected_plan_query, confirmed_spec)
        return manual_reference_context(query, plc_model=plc_model, language=target_mode)
    from knowledge.structured_facts import structured_fact_targets
    from knowledge.instruction_facts import retrieve_instruction_facts
    from shared.cpu_version_projection import cpu_version_requested, project_cpu_version_text
    manifest = copy.deepcopy(getattr(knowledge, "manifest", {}))
    if check_cpu_version is None:
        check_cpu_version = cpu_version_requested(requirement, confirmed_spec)
    from knowledge.analysis_router import excluded_instruction_names
    structured = manifest.get("structured_facts") or {}
    from knowledge.query_vocabulary import exact_instruction_targets
    targets = structured.get("targets") or structured_fact_targets(
        requirement, confirmed_spec, plc_model=plc_model, language=target_mode)
    origins = (structured or targets).get('_instruction_origins', {})
    targets = exact_instruction_targets({**targets, "_instruction_origins": origins})
    if not repair_scope and target_mode == "ladder":
        from knowledge.query_vocabulary import literal_targets
        targets = literal_targets(targets, requirement)
    excluded = set((structured or targets).get('_excluded_instructions', ())) | excluded_instruction_names(requirement)
    if withdrawn:
        excluded.update(LITERAL_NAMES)
    explicit = [{**target, "_origin": origins.get(target["opcode"], "selected")}
                for target in targets.get("instructions", ()) if target["opcode"] not in excluded]
    from application.composition_context import composition_experiment
    experiment = composition_experiment()
    selected = None if for_analysis else (confirmed_spec or {}).get("selected_approach")
    selection_scope = ("analysis_options" if for_analysis else "repair_baseline" if repair_scope
                       else "selected_approach" if selected else "task_options")
    discovery_query = (selected_plan_query or "") if selected and not motion.roles and not withdrawn else requirement
    from knowledge.query_vocabulary import selection_requested
    comparison = not repair_scope and (for_analysis or selection_requested(requirement))
    try:
        from knowledge.retriever import discover_capabilities
        options = ({"relation_limit": experiment.relation_limit,
                    "relation_records": manifest.get("records", [])} if experiment.arm in {"C", "D"} else {})
        if excluded:
            options['excluded_instructions'] = excluded
        if comparison:
            options['for_analysis'] = True
        discovery = discover_capabilities("" if repair_scope else discovery_query, plc_model=plc_model, target_mode=target_mode,
                                          explicit_targets=explicit, catalog=catalog,
                                          retrieved_records=manifest.get("records", []), **options)
    except Exception as error:
        # Discovery is advisory; existing exact facts and acceptance stay usable.
        discovery = {"version": "functional-discovery-v1", "functions": [], "candidates": [],
                     "queries": [], "gaps": [{"reason": "discovery_unavailable", "error_type": type(error).__name__}],
                     "model_calls": 0}
    discovery.update(policy_version=SELECTION_POLICY_VERSION, selection_scope=selection_scope,
                     included_candidates=[], omitted_candidates=[],
                     included_evidence=[], omitted_evidence=[], replaced_evidence=[])
    if repair_scope:
        discovery["repair_scope"] = copy.deepcopy(repair_scope)
    # Coverage-first ordering, then alternatives in the existing retrieval order.
    candidates = discovery["candidates"]
    # A complete project catalogue is a lookup table, not task evidence. Select
    # before rendering; explicit calls are unlimited, advisory alternatives use
    # the same cap as the FBD catalogue selector.
    from application.fbd_context import DISCOVERY_CALLABLE_LIMIT
    relevant = [c for c in candidates if set(c['functions']) - {'project_catalog'}
                and not (c['kind'] == 'instruction' and c['name'] in excluded)]
    required = {'explicit', 'selected'}
    mandatory = [c for c in relevant if required.intersection(c['functions'])]
    named_roles = {function for c in mandatory if c['kind'] == 'instruction'
                   for function in c['functions']} - {'queue', 'loop', *required}
    satisfied = set() if comparison else named_roles
    for candidate in relevant:
        candidate['_origin'] = (origins.get(candidate['name'], 'selected')
                                if required.intersection(candidate['functions']) else 'candidate')
    advisory, advisory_ids = [], set()
    lanes = [[c for c in relevant if function in c['functions'] and not required.intersection(c['functions'])]
             for function in discovery['functions'] if function not in satisfied]
    open_ladder = selection_scope == "task_options" and target_mode == "ladder"
    if not repair_scope and (comparison or open_ladder or selected and selected_plan_query is not None):
        # Keep distinct families per operation without spending the planning
        # or generation budget on multiple variants of the same operation.
        for lane in lanes:
            families = {}
            for candidate in lane:
                effect = candidate.get('_effect_match') or {}
                variant = (effect.get('bits'), effect.get('direction'), effect.get('trigger') if comparison else None)
                families.setdefault((candidate.get("family") or candidate["id"], variant), candidate)
            lane[:] = list(families.values())[:2]
    limit = 8 if target_mode == "ladder" else DISCOVERY_CALLABLE_LIMIT
    while any(lanes) and len(advisory) < limit:
        for lane in lanes:
            while lane and lane[0]['id'] in advisory_ids:
                lane.pop(0)
            if lane and len(advisory) < limit:
                candidate = lane.pop(0)
                advisory.append(candidate)
                advisory_ids.add(candidate['id'])
    retained_ids = {c['id'] for c in [*mandatory, *advisory]}
    discovery['omitted_candidates'] = [c['id'] for c in candidates if c['id'] not in retained_ids]
    candidates = [*mandatory, *advisory]
    # Same-role alternatives in a comparison need a card, not full call
    # contracts and every transitive resource in the first delivery.
    brief_only = {c['name'] for c in advisory if comparison and c['kind'] == 'instruction'
                  and set(c['functions']) <= named_roles}
    if open_ladder:
        # Distinct width/direction requests have separate selection keys.
        # Only alternatives for an already covered request can share a brief.
        delivered_roles = set()
        for candidate in advisory:
            if candidate.get('_effect_match'):
                roles = set(candidate['functions'])
                if roles <= delivered_roles:
                    brief_only.add(candidate['name'])
                delivered_roles.update(roles)

    base = str(knowledge)
    if (discovery['functions'] or explicit or excluded) and target_mode in {'ladder', 'st'}:
        # The primary query also recalls broad instruction hits. They must not
        # bypass the same purpose selection used by functional discovery.
        exact_ids = set((manifest.get('structured_facts') or {}).get('record_ids', ()))
        allowed = {c['name'] for c in candidates if c['kind'] == 'instruction'} - brief_only
        allowed.update(str(t.get('opcode') or '').upper() for t in explicit)
        kept, dropped = [], []
        for record in manifest.get('records', []):
            opcode = str(record.get('instruction_opcode') or '').upper()
            dependency = (record.get('_origin') == 'required_dependency'
                          or '_origin' not in record and str(record['id']) in exact_ids)
            if opcode and (opcode in excluded or opcode not in allowed and not dependency):
                dropped.append(record)
            else:
                kept.append(record)
    else:
        kept, dropped = list(manifest.get('records', [])), []
    from knowledge.capability_discovery import coverage_order
    ordered = coverage_order(candidates, discovery["functions"])
    # A functional hit identifies an option, not its programming semantics.
    # Resolve retained options through the same CPU/language-scoped fact path
    # as explicit calls, without promoting them into user requirements. The
    # discovery card's authored family view can contain other CPU scopes.
    covered = {str(r.get("fact_target") or r.get("instruction_opcode") or "").upper()
               for r in kept}
    additional = []
    for target in [*explicit, *({"opcode": c["name"], "base_opcode": c.get("family") or c["name"]}
                               for c in ordered if c["kind"] == "instruction" and c["name"] not in brief_only)]:
        opcode = str(target.get("opcode") or "").upper()
        if opcode and opcode not in covered:
            additional.append(target)
            covered.add(opcode)
    facts_tokens = 0
    related_seeds = []
    explicit_names = {target['opcode'] for target in explicit}
    for target in additional:
        rows, report = retrieve_instruction_facts(requirement, plc_model=plc_model, task_type="generate",
            targets=[target], compact_sources=True, language=target_mode,
            instance_context=(confirmed_spec or {}).get('hardware_profile') or None)
        for view in report.get("definition_views", []):
            for gap in view.get("gaps", []):
                item = {"target": target["opcode"], **copy.deepcopy(gap)}
                if item not in discovery["gaps"]:
                    discovery["gaps"].append(item)
        if not rows:
            discovery["omitted_evidence"].append(target["opcode"])
            discovery["gaps"].append({"target": target["opcode"], "reason": "no_complete_fact_unit"})
        for row in rows:
            row = {**row, '_origin': (origins.get(target['opcode'], 'selected')
                                      if target['opcode'] in explicit_names else 'candidate')}
            if targets.get("positioning"):
                from knowledge.motion_evidence import instruction_rules
                if rules := instruction_rules(row, targets["positioning"], plc_model=plc_model, language=target_mode):
                    row["motion_rules"] = rules
            related_seeds.append(row)
    from knowledge.fact_dependencies import related_device_facts
    functions = set(discovery['functions'])
    functions.update(query['semantic_function'] for query in discovery.get('queries', ())
                     if query.get('semantic_function'))
    timer_counter_families = [family for family, uses in (
        ('T', {'timer', 'off_delay'}), ('C', {'counter', 'counter_read', 'counter_range_write'}),
    ) if explicit or uses & functions]
    dependencies = related_device_facts(related_seeds, plc_model=plc_model,
                                        timer_counter_families=timer_counter_families)
    # A functional resource hit can be incidental (e.g. a clock on a timeout
    # query). Resolve the chosen instructions before deciding which to keep.
    from knowledge.device_presentation import select_device_evidence
    supporting = [{'_origin': 'supporting', **row} for row in discovery.pop('supporting_evidence', [])]
    selected_rows = select_device_evidence([*kept, *related_seeds, *dependencies, *supporting],
        query=requirement, confirmed_spec=confirmed_spec, plc_model=plc_model, task_type='generate')
    selected_ids = {id(row) for row in selected_rows}
    dropped.extend(row for row in kept if id(row) not in selected_ids)
    retained = [row for row in kept if id(row) in selected_ids]
    original = {id(row) for row in [*kept, *related_seeds]}
    supplements = [row for row in selected_rows if id(row) not in original]
    retained_blocks = {row.get('model_text') for row in retained}
    for record in dropped:
        if record.get('model_text') and record['model_text'] not in retained_blocks:
            base = base.replace(record['model_text'], '')
        manifest.setdefault('omitted_ids', []).append(record['id'])
    manifest['records'] = retained
    manifest['plc_model'] = plc_model
    from application.context_compiler import deduplicate_evidence_text
    base, duplicate_units = deduplicate_evidence_text(base)
    base = project_knowledge_context(KnowledgeContext(base, manifest), cpu_version=check_cpu_version)
    manifest = base.manifest
    discovery["deduplicated_units"] = duplicate_units
    source_tokens = estimate_tokens(base)
    call_units = _call_contract_units(manifest.get("records", []), plc_model=plc_model, explicit=explicit)
    discovery.update(included_call_contracts=[], omitted_call_contracts=[])
    parts, model_units = [], {}
    for identity, block in call_units:
        block = project_cpu_version_text(block, requested=check_cpu_version)
        if not block:
            discovery["omitted_call_contracts"].append(identity)
            continue
        parts.append(block)
        model_units[identity] = block
        discovery["included_call_contracts"].append(identity)
    if base:
        parts.append(base)

    candidates_tokens = 0
    for candidate in ordered:
        # Audit identities remain in the manifest, outside model text.
        brief = _candidate_brief(candidate, target_mode)
        call_identity = "call-contract:" + plc_model + ":" + candidate["name"]
        if call_identity in discovery["included_call_contracts"]:
            brief.pop("target_call", None)
        block = project_cpu_version_text(technical_block(brief), requested=check_cpu_version)
        if not block:
            discovery["omitted_candidates"].append(candidate['id'])
            continue
        model_units['capability:' + candidate['id']] = block
        cost = estimate_tokens(block + "\n\n")
        parts.append(block)
        candidates_tokens += cost
        discovery["included_candidates"].append(candidate["id"])
    included = set(discovery["included_candidates"])
    present = {str(record.get('id')) for record in manifest.get('records', [])}
    for row in [*related_seeds, *supplements]:
        if str(row['id']) in present and row.get('fact_kind') != 'instruction':
            continue
        from knowledge.retriever import format_knowledge_reference
        from knowledge.evidence import evidence_record
        block = project_cpu_version_text(format_knowledge_reference(row), requested=check_cpu_version)
        if not block:
            discovery["omitted_evidence"].append(row['id'])
            continue
        parts.append(block)
        facts_tokens += estimate_tokens(block + '\n\n')
        model_units[str(row['id'])] = block
        discovery['included_evidence'].append(row['id'])
        manifest.setdefault('records', []).append({**evidence_record(row, include_origin=True),
            '_origin': row.get('_origin', 'required_dependency'), 'model_text': block})
        present.add(str(row['id']))
    if discovery['included_evidence'] and manifest.get('status') == 'excluded':
        manifest.update(status='included', reason='functional_instruction_facts')
    # Suggestions retain their status and provenance after exact source facts.
    if experiment.arm != "A" and not for_analysis:
        from plc.composition import derive_composition
        view = derive_composition({**(confirmed_spec or {}), "plc_model": plc_model}, input_version=dict(experiment.input_version),
                                  relations=discovery.get("relations", []))
        discovery.update(experiment_arm=experiment.arm, included_composition_units=[], omitted_composition_units=[], composition_units=[])
        units = [(g["id"], g) for g in view["equipment_groups"]]
        if experiment.arm in {"C", "D"}:
            for relation in discovery.get("relations", []):
                identity = "relation:" + relation["id"]
                if relation["from"] not in included or relation["to"] not in included:
                    discovery["omitted_composition_units"].append({"id": identity, "reason": "endpoint_not_delivered"})
                else:
                    # The unit retains endpoint meanings even if a downstream
                    # context omits the separate option briefs.
                    units.append((identity, {**relation, "endpoint_briefs": [_candidate_brief(
                        next(c for c in candidates if c["id"] == endpoint), target_mode)
                        for endpoint in (relation["from"], relation["to"])]}))
        if experiment.arm == "D":
            # Atomic plan references already confirmed constraints; the view does
            # not duplicate their expressions or allocate additional state cells.
            plan = {k: v for k, v in view.items() if k != "equipment_groups"}
            plan["equipment_refs"] = [{k: copy.deepcopy(group[k]) for k in
                ("id", "binding_ids", "confirmation", "source_status", "binding_status", "state_ownership", "gaps")}
                for group in view["equipment_groups"]]
            units.append(("composition:plan", plan))
        for identity, unit in units:
            block = project_cpu_version_text(technical_block(unit), requested=check_cpu_version)
            if not block:
                discovery["omitted_composition_units"].append({"id": identity, "reason": "final_context_omission"})
                continue
            model_units['composition-unit:' + identity] = block
            parts.append(block)
            discovery["included_composition_units"].append(identity)
            discovery["composition_units"].append({"id": identity, "value": copy.deepcopy(unit)})
        discovery["composition"] = {"version": view["version"], "input_version": view["input_version"],
                                     "counts": view["counts"], "gaps": view["gaps"], "authority": view["authority"]}
    text = "\n\n".join(parts)
    manifest["records"] = [r for r in manifest.get("records", [])
                           if str(r.get("id")) not in discovery["replaced_evidence"]]
    if motion.roles and not repair_scope:
        from knowledge.motion_evidence import with_delivered_rules
        report = manifest.get("motion_retrieval")
        if not report:
            from knowledge.manual_locator import locate_manuals
            report = locate_manuals(requirement, plc_model=plc_model, language=target_mode).get("motion_retrieval")
        if report:
            manifest["motion_retrieval"] = with_delivered_rules(report, manifest["records"])
    discovery["tokens"] = {"basis": "deterministic_heuristic_estimate",
                          "baseline_evidence": source_tokens, "final_evidence": estimate_tokens(text),
                          "net_delta": estimate_tokens(text) - source_tokens,
                          "candidate_briefs": candidates_tokens, "new_facts": facts_tokens,
                          "selection_policy": 0}
    discovery['model_units'] = model_units
    manifest["capability_discovery"] = discovery
    return KnowledgeContext(text, manifest)


def reconcile_discovery(discovery, evidence, *, system_prompt=""):
    """The final compiler determines what actually reached the model."""
    from knowledge.device_presentation import device_unit_covered
    from shared.model_context import technical_context_units
    result = copy.deepcopy(discovery)
    model_units = result.get('model_units', {})
    delivered_units = technical_context_units(evidence)
    def delivered(block, *, capability=False):
        if not block:
            return False
        if block in evidence:
            return True
        expected = technical_context_units(block)
        if capability:
            # The wire keeps the functional discovery link after complete
            # semantics replace the redundant Core signature in its brief.
            return bool(expected) and all(value in delivered_units or any(
                unit.get('kind') == value.get('kind') == 'instruction_capability'
                and unit.get('name') == value.get('name')
                and set(value.get('functions', ())) <= set(unit.get('functions', ()))
                for unit in delivered_units) for value in expected)
        return bool(expected) and all(value in delivered_units or device_unit_covered(value, delivered_units)
                                      for value in expected)
    for included_key, omitted_key, prefix in (("included_call_contracts", "omitted_call_contracts", ""),
                                              ("included_candidates", "omitted_candidates", "capability:"),
                                              ("included_evidence", "omitted_evidence", "")):
        retained = []
        for identity in result.get(included_key, []):
            block = model_units.get(prefix + str(identity))
            if delivered(block, capability=prefix == 'capability:') or '"id":' + _json(prefix + str(identity)) in evidence:
                retained.append(identity)
            else:
                result.setdefault(omitted_key, []).append(identity)
        result[included_key] = retained
    result.setdefault("tokens", {})["delivered_evidence"] = estimate_tokens(evidence)
    retained = []
    complete_units = {}
    for match in _BLOCK.finditer(evidence):
        try:
            identity = json.loads(match.group(1)).get("id")
            if not isinstance(identity, str) or not identity.startswith("composition-unit:"):
                continue
            block = match.group(0)
            header_end = block.index("\n", block.index("[KNOWLEDGE ")) + 1
            complete_units[identity] = json.loads(block[header_end:block.rfind("[/KNOWLEDGE]")].strip())
        except (ValueError, TypeError, AttributeError):
            continue
    expected_units = {r["id"]: json.loads(_json(r["value"])) for r in result.get("composition_units", [])}
    for identity in result.get("included_composition_units", []):
        marker = "composition-unit:" + identity
        block = model_units.get(marker)
        if (block and block in evidence) or (marker in complete_units and complete_units[marker] == expected_units.get(identity)):
            retained.append(identity)
        else:
            result.setdefault("omitted_composition_units", []).append({"id": identity, "reason": "final_context_omission"})
    if "included_composition_units" in result:
        result["included_composition_units"] = retained
    result["tokens"]["selection_policy_delivered"] = SELECTION_POLICY in system_prompt
    return result
