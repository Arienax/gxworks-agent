# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Confirmed generation context and candidate preparation tools."""
from __future__ import annotations
from shared.privacy import credential_field, filesystem_field
import copy
from pathlib import Path
import json
from application.generation_wire import expand_context_document
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from agent_runtime.tool_context import (
    ToolContext,
    _decision_receipt_id,
    _generation_spec,
    _ladder_user_facts,
)
from agent_runtime.native_tools import (
    _get_fbd_catalog,
    _read_fbd_project,
    _read_sfc_project,
)


def _source_knowledge(context, arguments, source, language, confirmed_spec, *, task_type='edit'):
    from application.generation_context import _build_knowledge_context
    from application.generation_support import _build_knowledge_query
    from knowledge.evidence import KnowledgeQuery
    from shared.model_context import technical_context_units, technical_knowledge_coverage
    selected_query = None
    if task_type == 'generate' and isinstance(confirmed_spec, Mapping):
        from plc.specification.approach import selected_implementation_text
        selected_query = selected_implementation_text(confirmed_spec.get('selected_approach') or {}) or None
    summary = confirmed_spec.get('summary') if task_type == 'generate' and isinstance(confirmed_spec, Mapping) else None
    requirement = arguments.get('user_requirement') or summary
    query = _build_knowledge_query(arguments.get('user_requirement'), summary, selected_query, source)
    knowledge = _build_knowledge_context(KnowledgeQuery(query, precompiled=True,
        metadata={'target_mode': language, 'capability_requirement': str(query), 'motion_requirement': requirement,
                  'selected_plan_query': selected_query,
                  'hardware_context': copy.deepcopy((confirmed_spec or {}).get('hardware_profile') or {})}),
        plc_model=context.plc_model, task_type=task_type, confirmed_context=confirmed_spec)
    extra = {}
    if task_type == 'generate':
        from application.capability_context import augment_generation_knowledge
        from knowledge.evidence import context_manifest
        from plc.specification.provenance import handoff_snapshot
        if not (getattr(knowledge, 'manifest', {}) or {}).get('capability_discovery'):
            knowledge = augment_generation_knowledge(str(query), knowledge, plc_model=context.plc_model,
                target_mode=language, confirmed_spec=confirmed_spec, selected_plan_query=selected_query)
        manifest = context_manifest(knowledge, stage='generate')
        handoff = handoff_snapshot(confirmed_spec, evidence=manifest)
        if 'capability_discovery' in manifest:
            handoff['capability_discovery'] = copy.deepcopy(manifest['capability_discovery'])
        extra['generation_handoff'] = handoff
    if 'manual_references' in getattr(knowledge, 'manifest', {}):
        extra['manual_references'] = knowledge.manual_references
    origins = {}
    units = technical_context_units(knowledge, origins=origins)
    return {'knowledge': units, **({'_fact_origins': origins} if origins else {}),
            'knowledge_coverage': technical_knowledge_coverage(knowledge), **extra}


def _get_generation_context(
    context: ToolContext, arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    from plc.specification.implementation import planning_instructions
    if arguments.get("program"):
        from application.gxw_files import source_context
        if context.native_snapshot is None:
            raise ValueError("选择程序需要已有 GXW。")
        context = source_context(context, arguments["program"])
    mode = (context.version or {}).get("target_mode") or context.project.get("target_mode", "ladder")
    doc = context.project.get("_spec_document")
    workflow = arguments.get("workflow")
    review = bool(doc and workflow == "plan_review")
    params = {**arguments, "workflow": "detailed"} if review and mode == "ladder" else arguments
    result = _engineering_generation_context(context, params)
    if doc and result.get("execution_mode") != "live":
        result["specification_status"] = {
            "base_revision": doc["base_revision"], "draft_revision": doc["draft_revision"],
            "pending_changes": bool(doc["differences"]), "source_version_id": context.version_id or None,
            "basis": "current_confirmed_project_spec",
        }
        if review:
            result["workflow_mode"] = "plan_review"
            result.setdefault("generation_handoff", {})["mode"] = "plan_review"
            result["generation_instructions"] = planning_instructions(mode)
            result["working_spec"] = doc["draft"]
            result["pending_differences"] = doc["differences"]
            result["output_contract"] = {"tool": "update_project_spec", "expected_revision": doc["draft_revision"],
                                         "next": "present_plan_for_user_confirmation"}
        elif not context.version_id and not _generation_spec(context) and workflow != "detailed":
            result["workflow_mode"] = "direct_generation"
            result.setdefault("generation_handoff", {})["mode"] = "direct_generation"
        elif not result.get("generation_input") and _generation_spec(context):
            from application.confirmed_generation_context import project_confirmed_specification
            result["confirmed_spec"] = project_confirmed_specification(_generation_spec(context))
    return result


def _engineering_generation_context(context, arguments):
    # A saved version is authoritative after changing a project's language.
    target_mode = str((context.version or {}).get('target_mode')
                      or context.project.get('target_mode') or 'ladder')
    selection = arguments.get('execution_mode')
    if context.project_id and selection != 'background' and callable(context.native_session_status):
        native = context.native_session_status(context.project_id, None)
        if native.get('mode') == 'live' and native.get('status') not in ('ended', 'closed'):
            contract = {'tool': 'execute_native_engineering', 'mode': 'live',
                'session_action': 'continue', 'session_id': native['session_id'],
                'expected_revision': native['revision'], 'schema_version': 1,
                'controls': {'expected_revision': native['revision']}}
            state = native.get('status')
            if state in ('running', 'busy', 'pause_requested'):
                contract = {'tool': 'get_native_engineering_session', 'session_id': native['session_id']}
            elif state in ('unconfirmed', 'failed'):
                contract.update(session_action='rebind', commands=[])
            elif state == 'paused' and native.get('pending_commands', 0):
                contract['controls']['resume_pending'] = True
                contract['commands'] = []
            return {'project_id': context.project_id, 'plc_model': context.plc_model,
                'execution_mode': 'live', 'target_mode': target_mode,
                'current_version_id': context.version_id or None, 'native_session': native,
                'current_context': native.get('current_context'),
                'generation_request': str(arguments.get('user_requirement') or ''),
                'output_contract': contract,
                'limitations': ['Current context is the last confirmed native source revision; an in-progress operation remains separate.',
                    'Query a running session; reconcile unconfirmed or failed operations without replay; resume an existing paused sequence before submitting new commands.',
                    'Save is an explicit stage boundary. Compilation and actual variable addresses have separate revision bindings.']}
    if selection == 'live':
        raise ValueError('Start a native engineering session before requesting its live generation context')
    from application.confirmed_generation_context import acceptance_cases_prompt
    from application.spec_document import project_acceptance_cases
    cases = (project_acceptance_cases(context.project, context.plc_model)[0]
             if target_mode == 'ladder' else None)
    from plc.generation_contract import generation_output_contract
    from application.generation_context import (
        _build_knowledge_context, build_generation_instructions, generation_user_input,
        public_generation_ladder, public_generation_specification, public_generation_value,
    )
    confirmed_spec = _generation_spec(context)
    from application.confirmed_generation_context import (
        CONFIRMED_GENERATION_REQUEST, project_confirmed_specification,
    )
    public_spec = public_generation_specification(confirmed_spec)
    if target_mode in ('st', 'sfc') and context.native_snapshot is None:
        from application.gxw_delivery import new_generation_context
        return new_generation_context(context, arguments)
    if target_mode == 'sfc':
        snapshot = _read_sfc_project(context, {})
        return {'project_id': context.project_id, 'plc_model': snapshot['model']['cpu'], 'target_mode': 'sfc',
                'current_version_id': context.version_id, 'current_model': snapshot['model'],
                'generation_request': str(arguments.get('user_requirement') or ''),
                'generation_instructions': 'Edit only the requested existing SFC graph or child source through '
                    'the returned capabilities. Keep other children, registrations and task bindings.',
                'output_contract': {'tool': 'create_sfc_candidate', 'operation': 'edit'},
                'limitations': ['Existing SFC POU only; internal step/action/condition records may change jointly; no new engineering POU or task.',
                                'Native compilation, checking and PLC execution are separate results.']}
    if target_mode == 'st' and context.native_snapshot is not None:
        from application.st_guidance import ST_GUIDANCE
        from gxw.declarations import CLASS_CODES
        from gxw.st_program import project_context_snapshot
        from gxw.visible_engineering import normalized_st
        from gxworks2.project_profiles import native_project_profile
        from shared.public_results import public_result_field

        selected_name = (context.version or {}).get('program_name')
        if not isinstance(selected_name, str) or not selected_name:
            raise ValueError('Saved ST generation context requires its exact current logical Program')
        snapshot = project_context_snapshot(context.native_snapshot, selected_name)
        profile = native_project_profile(context.plc_model)
        if profile is None or profile != native_project_profile(snapshot['cpu']):
            raise ValueError('Saved ST generation context CPU differs from its selected PLC model')
        selected = [row for row in snapshot['pous'] if row['program'] == selected_name]
        if (len(selected) == 1 and selected[0]['kind'] in {'function_block', 'function'}
                and selected[0]['language'] == 'st' and selected[0]['source_status'] == 'available'):
            from application.native_st import model_project_context
            operation = 'edit_st_function' if selected[0]['kind'] == 'function' else 'edit_st_fb'
            return {'project_id': context.project_id, 'plc_model': context.plc_model,
                'target_mode': 'st', 'execution_mode': 'offline', 'current_version_id': context.version_id,
                'current_context': model_project_context(snapshot), 'selected_program': selected[0]['name'],
                **_source_knowledge(context, arguments, selected[0]['st_text'], 'st', confirmed_spec),
                'generation_request': str(arguments.get('user_requirement') or ''),
                'generation_instructions': 'Edit the selected existing ST callable with operation ' + operation + '. '
                    'Provide its complete st_text body. Omitted declarations retain the current table; '
                    'if changed, declarations is the complete ordered list. Keep callers and task registration. '
                    'Unsafe interface changes are rejected by the shared source checks.\n' + ST_GUIDANCE,
                'output_contract': {
                    'tool': 'create_st_candidate', 'operation': operation,
                    'required_fields': ['operation', 'source_name', 'st_text'],
                    'source_name': selected_name, 'editable_fields': ['st_text', 'declarations'],
                    **({'alternatives': [{'tool': 'create_fbd_candidate', 'operation': operation,
                                          'source_name': selected_name}]}
                       if selected[0]['kind'] == 'function_block' else {})}}
        if (len(selected) != 1 or selected[0]['kind'] != 'program' or selected[0]['language'] != 'st'
                or selected[0]['source_status'] != 'available' or len(selected[0]['task_bindings']) != 1
                or not isinstance(context.st_text, str)
                or normalized_st(selected[0]['st_text']) != normalized_st(context.st_text)):
            raise ValueError('Saved ST generation context differs from its current ordinary Program, text or task')

        # Core owns the source interpretation. This projection removes native
        # storage/layout evidence before either raw or model tool results exist.
        private_fields = {'storage', 'raw', 'vendor', 'bytes', 'source_stream', 'source_offset',
            'definition_offset', 'node_offset', 'unknown_record_count', 'codepage', 'type_code',
            'record_id', 'record_ids', 'offset', 'class_code', 'record', 'records',
            'snapshot', 'observation', 'data_id', 'control_id', 'hwnd', 'pointer', 'ptr'}
        class_names = {value: key for key, value in CLASS_CODES.items()}
        def engineering_value(value):
            if isinstance(value, Mapping):
                result = {key: engineering_value(item) for key, item in value.items()
                    if public_result_field(key) and str(key).lower() not in private_fields
                    and not str(key).lower().startswith(('raw_', 'vendor_', 'native_'))
                    and not str(key).lower().endswith(('_offset', '_handle', '_pointer')) and not filesystem_field(key)
                    and 'base64' not in str(key).lower()
                    and not credential_field(key, fragments=True, any_token=True)
                    and not isinstance(item, (bytes, bytearray, memoryview))}
                if value.get('class_code') in class_names and 'class_name' not in result:
                    result['class_name'] = class_names[value['class_code']]
                return result
            if isinstance(value, (list, tuple)):
                return [engineering_value(item) for item in value if not isinstance(item, (bytes, bytearray, memoryview))]
            return public_generation_value(value)

        current = public_generation_value(engineering_value({key: snapshot[key] for key in (
            'status', 'origin', 'cpu', 'selected_source', 'globals', 'pous', 'structures',
            'configuration', 'resources', 'tasks', 'issues', 'compilation', 'execution')}))
        program, = [row for row in current['pous'] if row['program'] == selected_name]
        return {'project_id': context.project_id, 'plc_model': context.plc_model,
            'target_mode': 'st', 'execution_mode': 'background',
            'workflow_mode': str(context.project.get('workflow_mode') or 'generate'),
            'current_version_id': context.version_id, 'has_confirmed_spec': isinstance(confirmed_spec, Mapping),
            'confirmed_spec': public_spec, 'current_context': current,
            'selected_program_ref': '#/current_context/pous/' + str(current['pous'].index(program)),
            **_source_knowledge(context, arguments, program.get('st_text'), 'st', confirmed_spec),
            'generation_request': public_generation_value(str(arguments.get('user_requirement') or '')),
            'generation_instructions': 'Edit the selected ordinary ST Program in the current saved project. '
                'Preserve external interfaces, device mappings, task binding and unrelated sources. '
                'Include local declarations needed for the requested implementation. '
                'Return create_st_candidate arguments using operation edit_st_program and the selected logical source_name. '
                'st_text replaces the executable body. Omit PROGRAM, END_PROGRAM, VAR blocks and implementation_review. '
                'Omitted declarations retain the current declarations. '
                'When changing declarations, provide the complete current list with the requested changes; '
                'do not replace this project with a template.\n' + ST_GUIDANCE,
            'output_contract': {'tool': 'create_st_candidate', 'operation': 'edit_st_program',
                'source_name': selected_name, 'input_shape': 'arguments',
                'required_fields': ['operation', 'source_name', 'st_text'],
                'editable_fields': ['st_text', 'declarations'],
                'declarations': 'complete list; omission preserves current rows'},
            'limitations': ['This context is read from the selected saved GXW version, not the unsaved active IDE.',
                'The candidate uses the shared proposal flow and offline source writer.',
                'Native compilation, current device allocation and PLC execution remain separate results.']}
    if target_mode == 'fbd':
        from application.fbd import build_fbd_generation_context
        scope = str(arguments.get('catalog_scope') or 'task')
        # The full table is only the selection *input* here: the shared builder
        # narrows it for this request, so the returned nodes stay task-scoped.
        catalog = _get_fbd_catalog(context, {'catalog_scope': 'full',
                                            'templates': arguments.get('templates'),
                                            'program': arguments.get('program')})
        from application.fbd_context import has_graph
        instances = _read_fbd_project(context, {})['model'] if context.fbd_baseline is not None else None
        previous = catalog.get('parameter_model')
        if not (has_graph(previous) or has_graph(instances)):
            # An empty saved graph preserves nothing, so it is generated as a new graph
            # instead of pretending to be an edit with a dependency closure.
            previous, instances = None, None
        from gxw.offline_project import read_offline_project
        comments, tables, _ = (read_offline_project(context.fbd_baseline).comments()
                               if context.fbd_baseline is not None else ({}, [], []))
        generation = build_fbd_generation_context(str(arguments.get('user_requirement') or ''),
            plc_model=context.plc_model, confirmed_spec=confirmed_spec, catalog=catalog, previous=previous,
            instances_model=instances,
            catalog_scope=scope, templates=arguments.get('templates'),
            device_comments=comments, comment_tables=tables,
            source_baseline=context.fbd_baseline)
        is_new_fbd = not (context.version_id and context.fbd_baseline is not None)
        from application.gxw_delivery import gxw_delivery_capability
        graph_contract = {
            'tool': 'create_fbd_candidate', 'schema_version': 2,
            'fb_creation': generation['generation_input']['supported_paths']['create_pou'],
            'input_shape': 'parameters', 'model_schema_ref': '#/generation_input/parameter_schema',
            'operation': 'generate' if is_new_fbd else 'edit',
            'required_fields': ['operation', 'model'],
            'optional_fields': ['reuse_constraints'],
            **({'gxw_delivery': gxw_delivery_capability(context.plc_model),
                'review_contract': {'argument': 'implementation_review',
                                    'required_fields': []}}
               if is_new_fbd else {}),
            'instructions': (
                'Pass the parameter_schema object ({"schema_version": 2, "networks": [...]}) directly as the '
                'top-level model argument and summary as the top-level summary argument; do not wrap another '
                '{summary, model} object inside model. For explicitly requested project FB reuse, pass '
                'reuse_constraints to enforce the minimum independent instances and named main-graph paths.'
                + (' For operation="generate", use the current context reference if multiple tasks are open.'
                   if is_new_fbd else '')),
        }
        joint = generation['generation_input']['supported_paths']['joint_multi_source_transaction']
        output_contract = graph_contract
        if context.version_id and joint['supported']:
            output_contract = {
                'tool': 'edit_gxw_project', 'input_shape': 'arguments',
                'version_id': context.version_id, 'program': catalog['program'],
                'required_fields': ['version_id'],
                'requires_any': ['edits', 'declaration_edits', 'device_comments'],
                'editable_sources': joint['editable_sources'], 'save_policy': 'draft',
                'alternatives': [graph_contract],
                'instructions': 'Submit ST bodies, interfaces, declarations and all affected FBD callers '
                    'together using the existing language-specific commands in edits. '
                    'For a single graph without dependent source edits, the alternative contract is also available. '
                    'Use each tool\'s tools/list schema; generation_context_id belongs only to tools that accept it.',
            }
        data = {'project_id': context.project_id, 'plc_model': context.plc_model, 'cpu': catalog['cpu'],
                'target_mode': 'fbd',
                'workflow_mode': str(context.project.get('workflow_mode') or 'generate'),
                'has_confirmed_spec': isinstance(confirmed_spec, Mapping), 'confirmed_spec': public_spec,
                'current_version_id': context.version_id or None,
                'generation_instructions': generation['generation_instructions'],
                'generation_handoff': generation['generation_handoff'],
                'generation_request': str(arguments.get('user_requirement') or ''),
                'generation_input': generation['generation_input'],
                '_fact_origins': generation.get('_fact_origins', {}),
                'output_contract': output_contract,
                'catalog_ref': '#/generation_input/catalog',
                'current_model_ref': '#/generation_input/previous',
                'catalog_scope': scope,
                'missing_templates': (generation['generation_handoff'].get('catalog_report') or {}).get('missing_templates') or [],
                }
        return data
    source = context.ladder
    if isinstance(context.program_ir, Mapping):
        from plc.ir import ir_to_ladder
        source = ir_to_ladder(context.program_ir)
    from plc.ordered_source import is_ordered_ladder
    if is_ordered_ladder(source) and context.native_snapshot is not None:
        from application.confirmed_generation_context import direct_requirements_view
        from application.prompts import BEHAVIOR_STATE_PROMPT, LADDER_CONTACT_PROMPT
        from gxw.offline_project import read_offline_project, read_ordered_program
        from plc.ir import canonical_sha256
        project = read_offline_project(context.native_snapshot)
        current = read_ordered_program(project,
            context.program_ir['program_name'], revision=context.program_ir['revision'])
        from application.generation_context import _current_version_context
        raw_networks = current['raw_networks']
        comments = current['device_comments']
        requirement = str(arguments.get('user_requirement') or '')
        _, edit_context = _current_version_context(requirement, public_generation_ladder(source))
        scope = {}
        if requirement.strip() and edit_context:
            from plc.ir import _network_id
            selected_ids = {_network_id(row['rung_id']) for row in edit_context['rungs']}
            selected = [row for row in raw_networks if row['id'] in selected_ids]
            if selected and len(selected) < len(raw_networks):
                scope = {'network_index': [
                    {key: copy.deepcopy(row[key]) for key in ('id', 'reads', 'writes') if key in row}
                    for row in context.program_ir['networks']],
                    'source_scope': 'selected_networks'}
                raw_networks = selected
                comments = edit_context['device_comments']
        from application.compact_bindings import CompactBindings, instruction_form_units
        knowledge = (_source_knowledge(context, arguments, raw_networks, 'ladder', confirmed_spec)
                     if arguments.get('instruction_details') else {})
        units = knowledge.setdefault('knowledge', [])
        current_opcodes = {row['op'] for network in raw_networks for row in network['raw_instructions'] if 'op' in row}
        units.extend(instruction_form_units(context.plc_model, units, targets=current_opcodes))
        handoff = copy.deepcopy((context.version or {}).get('generation_handoff') or {})
        prior_input = direct_requirements_view(handoff)
        handoff.update(mode='edit', change_request=requirement)
        conditions = CompactBindings(context.plc_model, _ladder_user_facts(context)).conditions
        return {'project_id': context.project_id, 'plc_model': context.plc_model,
            'target_mode': 'ladder', 'execution_mode': 'offline',
            'current_version_id': context.version_id, 'confirmed_spec': public_spec,
            **({'prior_user_input': prior_input} if prior_input else {}),
            'input_conditions': conditions,
            'generation_handoff': handoff, **knowledge,
            'current_model': {'program': context.program_ir['program_name'],
                'networks': raw_networks, 'device_comments': comments, 'coverage': current['coverage'],
                'fb_calls': current['fb_calls'], **scope,
                **({} if scope else {'comment_tables': current['comment_tables'],
                                      'declaration_tables': project.declaration_tables()})},
            'generation_request': public_generation_value(str(arguments.get('user_requirement') or '')),
            'generation_instructions': 'Edit the existing GXW with patch_program. The source instruction order is '
                'authoritative, including outputs before contacts or MPS/MRD/MPP. Do not reconstruct graphical rungs. '
                'Use patch.instruction_edits with original record_index; each index is edited once. '
                'The host binds the original source version and reads the old record. Omit expected. '
                'When present, prior_user_input records the earlier request and answers. '
                'Question text only identifies the answer. Apply the current explicit changes first. '
                'Put new records in instructions [{op,args}] for replace or insert_before. Delete has no instructions. '
                'New instructions may use form_ref with named parameters, or {timer,duration_ms,tick_ms} for a timed OUT. '
                + ('For an input condition use {op,condition_ref,when}. Core applies the confirmed polarity to LD, AND or OR. '
                   if conditions['level_predicates'] else '')
                + 'New P/I source labels use op="P0" or "I0" and args=[]. '
                'Preserve all unrelated instructions and comments. Do not edit END; insert before it if needed. '
                'device_comments maps device addresses to complete comment text, null deletes an existing row. '
                'declaration_edits maps existing logical table names to upserts, renames and remove; '
                'source and declaration changes are checked and saved together. Do not create a declaration table. '
                'Use read_network for additional indexed networks, and read_gxw_source for full tables when needed. '
                'For a new Ladder FB use fb_creation with a labelled simple project. If labels are disabled, '
                'enable labels in GX Works2 and import the saved copy. Keep the selected CPU. '
                'Use only the requested edits. Compilation and execution remain separate checks.'
                + '\n\n' + LADDER_CONTACT_PROMPT + '\n\n' + BEHAVIOR_STATE_PROMPT + acceptance_cases_prompt(cases),
            'output_contract': {'tool': 'patch_program', 'input_shape': 'arguments',
                'fb_creation': current['selected']['capabilities'].get('fb_creation'),
                'base_revision': context.program_ir['revision'],
                'base_ir_sha256': canonical_sha256(context.program_ir),
                'editable_fields': ['instruction_edits', 'device_comments', 'comment_table', 'declaration_edits'],
                'requires_any': ['instruction_edits', 'device_comments', 'declaration_edits']},
            'limitations': ['Unchanged instruction records retain original bytes.',
                'New instruction forms require established encodings for this CPU.',
                'Source checks, compilation and PLC execution are separate results.']}
    current_ladder = public_generation_ladder(source)
    user_requirement = public_generation_value(str(arguments.get("user_requirement") or ""))
    is_edit_mode = target_mode == "ladder" and current_ladder is not None
    if is_edit_mode:
        return _compact_edit_context(context, arguments, current_ladder, confirmed_spec, cases)
    receipt_id = _decision_receipt_id(context)
    direct = (arguments.get('workflow') != 'detailed' and bool(user_requirement.strip()) and
              (not confirmed_spec or arguments.get('workflow') == 'direct_generation'))
    design = bool(confirmed_spec) and (
        arguments.get('workflow') == 'detailed'
        or (
            arguments.get('workflow') is None
            and bool(receipt_id)
            and (bool(user_requirement.strip()) or str(context.project.get('generation_mode') or '') == 'design')
        )
    )
    gxw_delivery = None
    if target_mode == 'ladder' and not is_edit_mode:
        from application.gxw_delivery import gxw_delivery_capability
        gxw_delivery = gxw_delivery_capability(context.plc_model)
        import re
        if re.search(r'功能块|功能塊|ファンクションブロック|function\s*block|(?<![A-Za-z])FBs?(?![A-Za-z])',
                     user_requirement, re.IGNORECASE):
            gxw_delivery = {**gxw_delivery, 'fb_creation': {
                'tool': 'edit_gxw_project', 'operation': 'create_ladder_fb',
                'requires': 'saved labelled simple or Q/L structured GXW with an editable Ladder Program',
                'instructions': 'Import the labelled project for this CPU, then submit the new FB and optional '
                    'BOOL, INT, DINT or REAL calls in one edit. Use wire_ladder_fb at the scan boundary or '
                    'rewire_ladder_fb at an existing call with its prior pin arguments.'}}
    if target_mode == 'ladder' and not is_edit_mode and (direct or design):
        from application.confirmed_generation_context import build_direct_generation_context, build_confirmed_generation_context
        from application.generation_agent import _compact_wire_renderer
        from application.construction_examples import prepare_construction_examples
        from application.compact_protocol import PROTOCOL_VERSION
        projected = project_confirmed_specification(confirmed_spec)
        examples = prepare_construction_examples(context.plc_model, None, projected)
        direct_input = (context.direct_input or {}) if direct else {}
        options = dict(knowledge_builder=_build_knowledge_context, model_profile={},
                       wire_renderer=_compact_wire_renderer(context.plc_model, direct=direct, example_block=examples,
                                                           acceptance_cases=cases, answers=direct_input.get('answers'),
                                                           structured_facts=True))
        if direct:
            packet = build_direct_generation_context(str(arguments['user_requirement']), context.plc_model,
                                                     confirmed_spec=confirmed_spec, user_facts=direct_input.get('facts'), **options)
        else:
            packet = build_confirmed_generation_context(projected, context.plc_model,
                         decision_receipt_id=receipt_id, **options)
        handoff = {**packet.handoff, 'construction_examples': examples.manifest(),
                   'output_contract': {'protocol': PROTOCOL_VERSION}}
        generation_input = expand_context_document(json.loads(packet.wire_packet['messages'][1]['content']))
        from shared.model_context import knowledge_origins
        return {'project_id': context.project_id, 'plc_model': context.plc_model, 'target_mode': target_mode,
                'workflow_mode': 'direct_generation' if direct else 'detailed', 'has_confirmed_spec': bool(confirmed_spec),
                'confirmed_spec_ref': '#/generation_input/confirmed_spec', 'generation_input': generation_input,
                '_fact_origins': knowledge_origins(packet.knowledge_context),
                'current_version_id': None, 'generation_request': packet.generation_request,
                'generation_instructions': packet.wire_packet['messages'][0]['content'], 'generation_handoff': handoff,
                'output_contract': {
                    'tool': 'create_program_candidate', 'protocol': PROTOCOL_VERSION,
                    'argument': 'ladder', 'schema_ref': '#/generation_input/output_schema',
                    'required_fields': ['ladder'],
                    'review_contract': {'argument': 'implementation_review',
                                        'required_fields': []},
                    'gxw_delivery': gxw_delivery,
                }}
    if target_mode == "ladder" and isinstance(confirmed_spec, Mapping) and confirmed_spec:
        public_spec = project_confirmed_specification(confirmed_spec)
        if not is_edit_mode:
            user_requirement = CONFIRMED_GENERATION_REQUEST
    model_request = generation_user_input(
        user_requirement, is_edit_mode=is_edit_mode, target_mode=target_mode,
    )
    generation_handoff = {}
    def capture_context(value):
        generation_handoff.update(value)
    instructions = build_generation_instructions(
        model_request,
        plc_model=context.plc_model,
        target_mode=target_mode,
        is_edit_mode=is_edit_mode,
        confirmed_context=public_spec,
        current_version_json=current_ladder,
        # Clean retrieved text before assembly; generic path matching must
        # never rewrite application-owned schema patterns in the prompt.
        knowledge_builder=_build_knowledge_context,
        on_context=capture_context,
        model_profile={},
        additional_rules=acceptance_cases_prompt(cases),
    )
    if receipt_id:
        generation_handoff["decision_receipt_id"] = receipt_id
    return {
        "project_id": context.project_id,
        "plc_model": context.plc_model,
        "target_mode": target_mode,
        "workflow_mode": str(context.project.get("workflow_mode") or "generate"),
        "has_confirmed_spec": isinstance(confirmed_spec, Mapping),
        "confirmed_spec_ref": '#/generation_input/confirmed_spec',
        "generation_input": (expand_context_document(json.loads(instructions.wire_packet['messages'][1]['content']))
                             if hasattr(instructions, 'wire_packet') else {}),
        "_fact_origins": getattr(instructions, 'fact_origins', {}),
        "output_contract": {**{key: value for key, value in generation_output_contract(
            allow_partial=is_edit_mode, plc_model=context.plc_model, target_mode=target_mode).items() if key != 'schema'},
            **({'tool': 'create_program_candidate', 'argument': 'ladder',
                'review_contract': {'argument': 'implementation_review',
                                    'required_fields': []},
                'gxw_delivery': gxw_delivery}
               if target_mode == 'ladder' and not is_edit_mode else {}),
            'schema_ref': '#/generation_input/output_schema'},
        "current_version_id": context.version_id or None,
        "generation_instructions": instructions,
        "generation_handoff": public_generation_value(generation_handoff),
        "generation_request": model_request,
    }


def _compact_edit_context(context, arguments, current_ladder, confirmed_spec, cases):
    """Refresh only the saved source and edit contract, reusing conversation facts."""
    from application.generation_support import public_generation_value
    from application.compact_protocol import (
        PROTOCOL_VERSION, compact_response_schema, compact_generation_prompt, compact_repair_rungs,
    )
    from application.compact_bindings import CompactBindings, instruction_form_units
    from application.generation_context import _current_version_context
    from application.confirmed_generation_context import direct_requirements_view, project_confirmed_specification
    from shared.model_context import technical_value
    request = public_generation_value(str(arguments.get('user_requirement') or ''))
    _, selected = _current_version_context(request, current_ladder)
    selected = selected or current_ladder
    compact = compact_repair_rungs(selected['rungs'])
    source = ({'r': compact, 'device_comments': selected.get('device_comments', {})}
              if compact is not None else selected)
    handoff = copy.deepcopy((context.version or {}).get('generation_handoff') or {})
    prior_input = direct_requirements_view(handoff)
    handoff.update(mode='edit', change_request=request, output_contract={'protocol': PROTOCOL_VERSION})
    spec = project_confirmed_specification(confirmed_spec)
    knowledge = (_source_knowledge(context, arguments, source, 'ladder', confirmed_spec)
                 if request.strip() and arguments.get('instruction_details') else {})
    if knowledge:
        units = knowledge['knowledge']
        units.extend(instruction_form_units(context.plc_model, units))
    conditions = CompactBindings(context.plc_model, _ladder_user_facts(context)).conditions
    condition_refs = bool(conditions['level_predicates'])
    return {'project_id': context.project_id, 'plc_model': context.plc_model, 'target_mode': 'ladder',
        'workflow_mode': 'edit', 'current_version_id': context.version_id,
        **({'prior_user_input': prior_input} if prior_input else {}),
        'has_confirmed_spec': bool(confirmed_spec), 'generation_request': request,
        'generation_handoff': handoff, **knowledge,
        'generation_instructions': compact_generation_prompt(partial=True, condition_refs=condition_refs)
            + '\n沿用会话中已读的型号资料和已选方案，只说明本次新增取舍。缺少实际采用指令的写法时批量查询 search_plc_manual。'
              ' prior_user_input 保存原题和答复，问题文字只用于对应答复。本次明确修改优先。',
        'generation_input': {'plc_model': context.plc_model, 'request': request,
            'confirmed_spec': technical_value(spec),
            'input_conditions': conditions,
            'current_program': source,
            'network_index': [{'network_id': row['id'], 'rung_id': row.get('rung_id'),
                               'reads': row.get('reads', []), 'writes': row.get('writes', [])}
                              for row in (context.program_ir or {}).get('networks', [])],
            'behavior_cases': public_generation_value(cases),
            'output_schema': compact_response_schema(partial=True, condition_refs=condition_refs)},
        'output_contract': {'tool': 'create_program_candidate', 'argument': 'ladder',
            'protocol': PROTOCOL_VERSION, 'mode': 'partial',
            'schema_ref': '#/generation_input/output_schema',
            'review_contract': {'argument': 'implementation_review',
                                'required_fields': []},
            'instructions': 'Use original rung_id values. Omitted rungs and comments are preserved locally. '
                            'Do not repeat selection records. Read additional saved networks with read_network.'}}


_HARDWARE_REASONS = {'cpu_serial_below_minimum', 'cpu_version_below_minimum', 'cpu_version_retired'}


def _hardware_error(opcode, applicability):
    from agent_runtime.tool_errors import ToolPreconditionError

    if 'cpu_version_maximum_exclusive' in applicability:
        code = 'CPU_VERSION_RETIRED'
        detail = f'{opcode} 从 CPU 版本 {applicability["cpu_version_maximum_exclusive"]} 起已取消。'
    elif 'cpu_version_minimum' in applicability:
        code = 'CPU_VERSION_BELOW_MINIMUM'
        detail = f'{opcode} 要求 CPU 版本至少为 {applicability["cpu_version_minimum"]}。'
    else:
        code = 'CPU_SERIAL_BELOW_MINIMUM'
        detail = f'{opcode} 要求 CPU 序列号前五位至少为 {applicability["cpu_serial_first_five_minimum"]:05d}，当前已确认值低于要求。'
    return ToolPreconditionError(code, detail +
        '请核对硬件或确认替代方案，不要重复提交同一指令。',
        details={'opcode': opcode, 'applicability': applicability, 'retryable': False})


def _create_program_candidate(
    context: ToolContext, arguments: Mapping[str, Any], *, generation_handoff=None,
) -> Dict[str, Any]:
    from agent_runtime.tool_context import _require_generation_plan
    _require_generation_plan(context, arguments, generation_handoff=generation_handoff)
    from plc.core import PLCCore
    from plc.ir import canonical_sha256

    if str(context.project.get("target_mode") or "ladder") != "ladder":
        raise ValueError("只有 ladder 目标模式可以创建新程序候选。")
    core = PLCCore()
    confirmed_spec = copy.deepcopy(_generation_spec(context))
    candidate_spec = confirmed_spec
    ladder = copy.deepcopy(arguments["ladder"])
    if isinstance(ladder, Mapping) and not ({'r', 'root', 'rungs', 'result', 'program'} & set(ladder)):
        if 'ladder' in ladder:
            raise ValueError(
                "Pass the ladder program object directly as the 'ladder' argument; "
                "do not wrap another {'ladder': ...} object inside 'ladder'."
            )
        if 'networks' in ladder:
            raise ValueError(
                "create_program_candidate expects compact {'r': [...]} (or the Direct "
                "result envelope from output_schema, with decisions, program and open_items) "
                "or ladder_v1 {'rungs': [...]}; 'networks' belongs to patch_program / create_fbd_candidate."
            )
        if 'content' in ladder:
            raise ValueError(
                "Pass the ladder program object directly as 'ladder' without an outer {'content': ...} wrapper."
            )
    from application.compact_alias import _hybrid_to_compact
    from application.generation_agent import direct_response_parts, prepare_model_candidate
    is_direct = (generation_handoff or {}).get('mode') == 'direct_generation'
    notes = None
    if is_direct and generation_handoff.get('raw_requirement'):
        from application.confirmed_generation_context import project_direct_user_facts
        facts = (context.direct_input or {}).get('facts')
        candidate_spec = (facts if isinstance(facts, Mapping) else
                          project_direct_user_facts(generation_handoff['raw_requirement'], context.plc_model, confirmed_spec))
    if arguments.get('_added_devices'):
        from application.candidate_edits import check_edit_devices
        check_edit_devices(arguments['_added_devices'], (generation_handoff or {}).get('raw_requirement'), candidate_spec)
    wrapped = set(ladder) == {'result'} or ('program' in ladder and set(ladder) <= {'program', 'decisions', 'open_items'})
    if is_direct or wrapped:
        from plc.specification.decision_basis import DecisionSources
        from shared.model_context import technical_value
        research = arguments.get('_instruction_research') or {}
        sources = DecisionSources((generation_handoff or {}).get('raw_requirement', ''),
            technical_value(candidate_spec), {'knowledge': json.dumps(research.get('model_facts', []), ensure_ascii=False)},
            answers=(context.direct_input or {}).get('answers'), citations=research.get('citations', {}))
        ladder, notes = direct_response_parts(ladder, decision_sources=sources)
    if isinstance(ladder, Mapping):
        raw_comments = ladder.get('device_comments')
        if ('r' in ladder or 'root' in ladder) and isinstance(raw_comments, Mapping) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw_comments.items()
        ):
            ladder['device_comments'] = [{'address': k, 'comment': v} for k, v in raw_comments.items()]
        elif 'rungs' in ladder and isinstance(raw_comments, list) and all(
            isinstance(row, Mapping) and set(row) == {'address', 'comment'}
            and isinstance(row.get('address'), str) and isinstance(row.get('comment'), str)
            for row in raw_comments
        ):
            ladder['device_comments'] = {row['address']: row['comment'] for row in raw_comments}
    fragment_receipt = None
    prepared = None
    if ladder.get('mode') == 'partial' and 'r' in ladder:
        from application.compact_protocol import expand_compact_partial
        ladder = expand_compact_partial(ladder, _ladder_user_facts(context) or {}, plc_model=context.plc_model)
    elif ('r' in ladder or 'root' in ladder or _hybrid_to_compact(ladder) is not None
            or (is_direct and set(ladder) <= {'rungs', 'device_comments'})):
        from application.confirmed_generation_context import project_confirmed_specification
        from application.instruction_fragments import materialize_instruction_fragments
        ladder, fragment_receipt = materialize_instruction_fragments(
            ladder, arguments.get('_instruction_research') or {}, plc_model=context.plc_model,
            confirmed_spec=candidate_spec)
        projected = candidate_spec if is_direct else project_confirmed_specification(candidate_spec)
        prepared = prepare_model_candidate(ladder, projected or {}, context.plc_model)
        ladder = prepared['ladder']
        if generation_handoff is not None:
            generation_handoff = {**generation_handoff, **{key: prepared[key] for key in (
                'operation_binding', 'construction_binding', 'confirmed_predicate_binding')}}
    local_repairs = []
    applicability = {}
    if arguments.get('_instruction_research') is not None:
        from application.compact_bindings import CompactBindings, positional_form_issues
        from application.field_repair import repair_duplicate_modifiers
        from agent_runtime.tool_errors import ToolPreconditionError
        bindings = CompactBindings(context.plc_model, candidate_spec)
        issues = positional_form_issues(ladder, candidate_spec or {}, bindings)
        if issues and not fragment_receipt:
            ladder, local_repairs = repair_duplicate_modifiers(ladder, issues, context.plc_model,
                requirement=(generation_handoff or {}).get('raw_requirement', ''), specification=candidate_spec)
            if local_repairs:
                issues = positional_form_issues(ladder, candidate_spec or {}, bindings)
        if is_direct and not fragment_receipt and not issues:
            from application.field_repair import repair_zone_order
            local_repairs.extend(repair_zone_order(ladder.get('rungs', []), context.plc_model,
                                                   generation_handoff.get('raw_requirement')))
        applicability = bindings.applicability
        for issue in issues:
            if issue['reason'] in _HARDWARE_REASONS:
                raise _hardware_error(issue['opcode'], applicability[issue['opcode']])
        if issues:
            missing = list(dict.fromkeys(row['opcode'] for row in issues
                                         if row['reason'] == 'instruction_form_unresolved'))
            raise ToolPreconditionError('INSTRUCTION_BINDING_FAILED',
                '检查列出的梯级和指令形式，并在当前程序上修正。',
                details={'binding_issues': issues},
                next_actions=[{'tool': 'search_plc_manual', 'arguments': {
                    'query': ' '.join(missing), 'plc_model': context.plc_model, 'language': 'ladder',
                    'aspects': ['arity', 'order', 'roles', 'devices', 'constraints']}}] if missing else [])
    from plc.validation import PLCJsonValidationError

    def prepare(value):
        try:
            return core.create_program_candidate(
                value, plc_model=context.plc_model,
                program_name=arguments.get("program_name", (context.program_ir or {}).get("program_name", "MAIN")),
                confirmed_spec=candidate_spec, previous_program=context.program_ir)
        except PLCJsonValidationError as error:
            from application.candidate_edits import validation_sources
            error.source_network_indexes = validation_sources(error, prepared, fragment_receipt)
            raise

    try:
        candidate = prepare(ladder)
    except PLCJsonValidationError as error:
        from plc.candidate_repair import validation_diagnostic
        from application.field_repair import plan, apply, deterministic_response
        diagnostic = validation_diagnostic(error)
        if not diagnostic['path'].endswith(('.branch_id', '.y_offset_level')):
            raise
        repair = plan(ladder, [diagnostic], context.plc_model)
        if not repair or repair['target']['strategy'] != 'deterministic':
            raise
        target = repair['target']
        ladder = apply(ladder, deterministic_response({'repair_mode': 'field_patch', **repair}), repair)
        candidate = prepare(ladder)
        local_repairs.append({'path': target['path'], 'after': target['deterministic_value']})
    if applicability:
        candidate['diagnostics']['instruction_applicability'] = applicability
    from simulator.io_example import check_independent_acceptance, check_io_example
    from application.spec_document import project_acceptance_cases, project_behavior_cpu
    from plc.ir import ir_to_ladder
    from agent_runtime.tool_errors import ToolPreconditionError
    replay_ladder = ir_to_ladder(candidate['candidate_ir'])
    behavior_result = check_independent_acceptance(replay_ladder, project_behavior_cpu(context.project, context.plc_model),
        project_id=context.project_id, confirmed_spec=confirmed_spec,
        loaded_cases=project_acceptance_cases(context.project, context.plc_model))
    if behavior_result['status'] == 'mismatch':
        source_indexes = (fragment_receipt or {}).get('source_network_indexes')
        witnesses = behavior_result.get('counterexamples') or [behavior_result]
        output_indexes = {}
        for witness in witnesses:
            indexes = witness.get('network_indexes', [])
            if candidate['normalization'].get('changes'):
                # Equivalent networks may be merged or split by Core. Locate
                # each observed output in the model's pre-normalization program.
                from simulator.io_example import source_networks_for_output
                address = witness.get('address')
                if address not in output_indexes:
                    output_indexes[address] = source_networks_for_output(ladder, context.plc_model, address)
                indexes = output_indexes[address]
            if source_indexes is not None:
                indexes = (sorted({source_indexes[i] for i in indexes})
                    if len(source_indexes) == len(ladder['rungs']) and
                    all(0 <= i < len(source_indexes) for i in indexes) else [])
            witness['network_indexes'] = indexes
        behavior_result['network_indexes'] = sorted({i for witness in witnesses for i in witness['network_indexes']})
        if behavior_result.get('counterexamples'):
            for case in behavior_result.get('cases', []):
                if case.get('case_id') == behavior_result.get('case_id'):
                    case['network_indexes'] = behavior_result['network_indexes']
                    case['counterexamples'] = copy.deepcopy(behavior_result['counterexamples'])
        raise ToolPreconditionError('CANDIDATE_BEHAVIOR_MISMATCH', '独立用户验收用例发现确定反例。',
                                    details={'behavior_result': behavior_result})
    example_result = None
    if 'io_example' in arguments:
        example_result = {'source': 'generator_self_check',
                          **check_io_example(replay_ladder, context.plc_model, arguments['io_example'])}
    import tempfile
    from application.fbd import pack_candidate
    from application.session import ProjectSession
    from application.source_plan import attach_source_check
    validation = {}
    motion_failed = candidate["diagnostics"].get("status") == "failed"
    attach_source_check(validation, confirmed_spec, "ladder", model=candidate["candidate_ir"])
    with tempfile.TemporaryDirectory(prefix="ladder-candidate-") as directory:
        compiled = core.compile_project(candidate["candidate_ir"], directory, validation_profile=candidate["validation_profile"])
        metadata = ProjectSession._ir_metadata(candidate["candidate_ir"])
        metadata.update(target_mode="ladder", plc_model=context.plc_model,
                        validation_profile=candidate["validation_profile"], validation={**candidate["diagnostics"], **validation},
                        delivery_requested=True, behavior_result=copy.deepcopy(behavior_result),
                        io_example_result=copy.deepcopy(example_result),
                        fragment_review=copy.deepcopy((fragment_receipt or {}).get('interference_review')))
        if motion_failed:
            metadata.update(activation_blocked=True, lifecycle_status="diagnostic")
        if "program_size" in compiled:
            metadata["program_size"] = compiled["program_size"]
        payload = dict(target_mode="ladder", plc_model=context.plc_model, staging_dir=directory, metadata=metadata,
                       artifacts={key: {"path": value, "sha256": compiled["hashes"][key]}
                                  for key, value in compiled["artifacts"].items()})
        frozen_candidate = pack_candidate(payload, directory)
    if not isinstance(generation_handoff, dict):
        from application.confirmed_generation_context import project_confirmed_specification
        from plc.specification.provenance import handoff_snapshot
        generation_handoff = handoff_snapshot(
            project_confirmed_specification(confirmed_spec), stage="external_generate",
            decision_receipt_id=_decision_receipt_id(context),
            evidence={"stage": "external_generate", "status": "not_recorded", "records": [],
                      "reason": "external_context_not_correlated"},
        )
    generation_handoff = copy.deepcopy(generation_handoff)
    from application.confirmed_generation_context import direct_history_fields
    if is_direct:
        generation_handoff['direct_user_facts'] = copy.deepcopy(candidate_spec)
        saved_input = (context.direct_input or {}).get('requirements')
        if saved_input is None and generation_handoff.get('raw_requirement'):
            saved_input = {'original_request': generation_handoff['raw_requirement'], 'answers': []}
        if saved_input is not None:
            generation_handoff['direct_requirements'] = copy.deepcopy(saved_input)
        if answers := (context.direct_input or {}).get('answers'):
            generation_handoff['direct_answers'] = copy.deepcopy(answers)
    elif context.version_id:
        for key, value in direct_history_fields((context.version or {}).get('generation_handoff')).items():
            generation_handoff.setdefault(key, value)
    if fragment_receipt:
        generation_handoff['instruction_fragments'] = fragment_receipt
    if arguments.get('_implementation_assumptions'):
        generation_handoff['implementation_assumptions'] = copy.deepcopy(arguments['_implementation_assumptions'])
    if notes is not None:
        generation_handoff['generator_notes'] = {'source': 'generator', **notes}
    generation_handoff["confirmed_spec_sha256"] = (
        canonical_sha256(confirmed_spec) if confirmed_spec is not None else None)
    generation_handoff["external_model_use"] = "not_observed"
    if local_repairs:
        generation_handoff['local_repairs'] = local_repairs
    if applicability:
        generation_handoff['instruction_applicability'] = applicability
    action = {
        "type": "accept_generated_program",
        "project_id": context.project_id,
        "project_name": str(context.project.get("name") or "未命名项目"),
        "program_name": candidate["candidate_ir"]["program_name"],
        "candidate_id": candidate["candidate_id"],
        "revision": candidate["revision"],
        "candidate_ir_sha256": candidate["candidate_ir_sha256"],
        "ladder_sha256": candidate["ladder_sha256"],
        "confirmed_spec_hash": (
            canonical_sha256(confirmed_spec) if confirmed_spec is not None else None
        ),
        "diagnostics": copy.deepcopy(candidate["diagnostics"]),
        "validation": copy.deepcopy(metadata["validation"]),
        "maintainability_review": copy.deepcopy(candidate.get("maintainability_review")),
        "summary": copy.deepcopy(candidate["summary"]),
        "artifact_hashes": copy.deepcopy(compiled.get("hashes") or {}),
        "_candidate_ir": copy.deepcopy(candidate["candidate_ir"]),
        "_confirmed_spec": confirmed_spec,
        "_validation_profile": candidate["validation_profile"],
        "normalization": copy.deepcopy(candidate["normalization"]),
        "_generation_handoff": generation_handoff,
        "_behavior_result": copy.deepcopy(behavior_result),
        "_fragment_review": copy.deepcopy((fragment_receipt or {}).get('interference_review')),
        "_io_example_result": copy.deepcopy(example_result),
    }
    action.update(target_mode="ladder", _prepared_candidate=frozen_candidate)
    if context.program_ir is not None:
        action.update(base_version_id=context.version_id, base_ir_sha256=canonical_sha256(context.program_ir))
    return {
        "requires_confirmation": True,
        **({'local_repairs': local_repairs} if local_repairs else {}),
        "message": ("运动输出与已确认条件冲突，候选可保存为诊断草稿，修正后才能激活。" if motion_failed else
                    "程序候选已通过结构检查和临时编译，等待工程确认；有限行为回放见独立结果，原生验证尚未执行。"),
        **({"activation_blocked": True} if motion_failed else {}),
        "candidate_id": candidate["candidate_id"],
        "revision": candidate["revision"],
        "summary": copy.deepcopy(candidate["summary"]),
        "diagnostics": copy.deepcopy(candidate["diagnostics"]),
        **({"program_size": compiled["program_size"]} if "program_size" in compiled else {}),
        "validation_profile": candidate["validation_profile"],
        "normalization": copy.deepcopy(candidate["normalization"]),
        "generation_handoff": copy.deepcopy(generation_handoff),
        "maintainability_review": copy.deepcopy(candidate.get("maintainability_review")),
        "verification": {
            **validation,
            "structural_checks_passed": True,
            "deterministic_checks_passed": not motion_failed,
            "behavior_verified": False,
            "native_verified": False,
            "scope": "API structural acceptance, IR consistency and temporary artifact compilation only. Static findings are diagnostics. "
                     "Input sequences, timing and requirement coverage still need independent verification.",
        },
        **({'io_example_result': example_result} if example_result is not None else {}),
        'behavior_result': behavior_result,
        'fragment_review': copy.deepcopy((fragment_receipt or {}).get('interference_review')),
        "pending_action": action,
    }


class GenerationToolHandlers:
    """One registry's discovery receipts and explicitly bound candidate builders."""

    def __init__(self, context_builder, candidate_builder, fbd_builder, patch_builder, *, receipt_store=None):
        from application.generation_receipts import GenerationReceiptCache
        self.receipts = GenerationReceiptCache(store=receipt_store)
        self.context_builder = context_builder
        self.candidate_builder = candidate_builder
        self.fbd_builder = fbd_builder
        self.patch_builder = patch_builder

    @staticmethod
    def _binding(context):
        from application.confirmed_generation_context import project_confirmed_specification
        from application.generation_support import public_generation_ladder
        from plc.ir import canonical_sha256, ir_to_ladder
        program = ir_to_ladder(context.program_ir) if isinstance(context.program_ir, Mapping) else context.ladder
        return canonical_sha256({
            "project_id": context.project_id, "version_id": context.version_id,
            "plc_model": context.plc_model,
            "target_mode": str((context.version or {}).get("target_mode")
                               or context.project.get("target_mode") or "ladder"),
            "confirmed_spec": project_confirmed_specification(_generation_spec(context)),
            "program": public_generation_ladder(program),
            **({'direct_input': context.direct_input} if context.direct_input is not None else {}),
        })

    def context(self, context, arguments):
        result = self.context_builder(context, arguments)
        if result.get("generation_handoff"):
            result["generation_context_id"] = self.receipts.remember(
                self._binding(context), result["generation_handoff"])
        return result

    def _handoff(self, context, arguments):
        receipt_id = arguments.get("generation_context_id")
        handoff = self.receipts.resolve(receipt_id, self._binding(context)) if receipt_id else None
        if receipt_id and handoff is None:
            from agent_runtime.tool_errors import ToolPreconditionError
            raise ToolPreconditionError('INSTRUCTION_REVIEW_REQUIRED',
                '本地无法确认提交对应的工程任务。请从原任务继续，保留已提交的程序。')
        if handoff is not None:
            handoff["external_context_id"] = receipt_id
        return handoff

    def candidate(self, context, arguments):
        from application.compact_protocol import CompactProtocolError
        from agent_runtime.tool_errors import ToolPreconditionError
        try:
            return self.candidate_builder(context, arguments, generation_handoff=self._handoff(context, arguments))
        except CompactProtocolError as error:
            diagnostic = getattr(error, 'binding_diagnostic', None)
            if diagnostic:
                if diagnostic.get('reason') in _HARDWARE_REASONS:
                    raise _hardware_error(diagnostic['opcode'], diagnostic['expected']) from error
                actions = []
                if diagnostic.get('opcode') and diagnostic.get('reason') == 'instruction_form_unresolved':
                    actions.append({'tool': 'search_plc_manual', 'arguments': {
                        'query': diagnostic['opcode'], 'plc_model': context.plc_model, 'language': 'ladder',
                        'aspects': ['arity', 'order', 'roles', 'devices', 'constraints']}})
                raise ToolPreconditionError('INVALID_COMPACT_LADDER',
                    f'{error.path} 的参数与当前工程不符，请根据 binding_diagnostic 核对实际值和要求。',
                    details={'path': error.path, 'binding_diagnostic': diagnostic}, next_actions=actions) from error
            raise ToolPreconditionError('INVALID_COMPACT_LADDER',
                f'{error} 请检查 ladder 内的程序。r 是梯级数组，b 是分支数组，i 和 o 各为数组。'
                '触点、线圈和位置指令可写成字符串。Direct 可直接传 r、device_comments，选型记录放在同级 decisions。',
                details={'path': error.path, 'reason': error.reason, 'keyword': error.schema_keyword}) from error

    def fbd(self, context, arguments):
        handoff = self._handoff(context, arguments)
        if handoff is not None:
            handoff["external_model_use"] = "not_observed"
        return self.fbd_builder(context, arguments, generation_handoff=handoff)

    def patch(self, context, arguments):
        return self.patch_builder(context, arguments, generation_handoff=self._handoff(context, arguments))
