# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Saved native project queries and approved engineering intents."""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from agent_runtime.tool_errors import ToolPreconditionError, PROJECT_ACTIONS, SOURCE_ACTIONS
from agent_runtime.tool_context import (
    ToolContext,
    _generation_spec,
)


def _inspect_native_environment(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from gxworks2.native_environment import inspect_native_environment

    return inspect_native_environment(arguments.get('installation'))


def _configure_native_environment(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from gxworks2.native_environment import configure_native_environment

    return configure_native_environment(arguments.get('installation'), verify_project=arguments.get('verify_project'))


def _request_native_engineering(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.native_engineering import background_engineering_unavailable, normalize_native_plan, validate_native_baseline
    from application.native_providers import LIVE_DOCUMENT, build_default_registry
    background = arguments.get('plan', {}).get('mode') == 'background'
    from application.native_engineering import native_plan_modes
    modes = native_plan_modes(arguments.get('plan'))
    if not isinstance(context.version, Mapping) or context.version.get('target_mode') not in modes:
        raise ValueError('请绑定与命令匹配的已保存版本。可见批次的 create_ladder_fb 需要带标签的简单梯形图工程。')
    baseline = context.native_snapshot or context.fbd_baseline
    if not baseline:
        raise ValueError('原生工程执行需要当前版本保存的 GXW 工程。')
    selected_cpu = context.version.get('plc_model') or context.project.get('plc_model')
    if not isinstance(selected_cpu, str) or not selected_cpu.strip():
        raise ToolPreconditionError('PLC_MODEL_REQUIRED', 'Native engineering requires the selected saved project CPU model.')
    try:
        if arguments.get('plan', {}).get('mode') == 'live':
            from application.live_engineering import normalize_live_plan
            plan = normalize_live_plan(arguments['plan'], plc_model=selected_cpu)
        else:
            plan = normalize_native_plan(arguments.get('plan'), plc_model=selected_cpu)
    except ValueError as error:
        raise ToolPreconditionError('INVALID_ARGUMENTS', str(error)) from error
    unavailable = None
    if background:
        unavailable = background_engineering_unavailable()
    elif plan.get('mode') == 'live':
        unavailable = build_default_registry().unsupported(LIVE_DOCUMENT)
    if unavailable is not None:
        raise ToolPreconditionError(unavailable['code'], unavailable['message'],
                                    details={key: unavailable[key] for key in
                                             ('status', 'capability', 'availability', 'alternatives')})
    validate_native_baseline(baseline, plc_model=selected_cpu, live=plan.get('mode') == 'live')
    if modes == {'ladder'}:
        from gxw.visible_engineering import prepare_authoring
        for command in plan['commands']:
            if command['operation'] == 'create_ladder_fb':
                prepare_authoring(baseline, command)
    if context.version['target_mode'] == 'st':
        from gxw.fb_authoring import st_program_snapshot
        from gxw.visible_engineering import normalized_st
        selected = [row for row in st_program_snapshot(baseline)['programs']
                    if row['program'] == context.version.get('program_name')]
        if (len(selected) != 1 or len(selected[0]['task_bindings']) != 1
                or not isinstance(context.st_text, str)
                or normalized_st(selected[0]['st_text']) != normalized_st(context.st_text)):
            raise ValueError('ST 版本正文、当前 Program 及唯一任务绑定不一致。')
    return {'requires_confirmation': True,
        'message': ('工程步骤已冻结，获准后沿同一原生会话执行；保存步骤单独交付版本。'
                    if plan.get('mode') == 'live' else
                    '工程方案已冻结。获准后会在独立 GX Works2 工程副本中执行，核对所请求的验证层后保存新版本。'),
        'pending_action': {'type': 'execute_native_engineering', 'project_id': context.project_id,
                           'version_id': context.version_id, 'plan': plan}}


def _request_gxworks2_import(
    context: ToolContext, arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    from gxworks2.import_service import normalize_import_project_path
    try:
        project_path = normalize_import_project_path(arguments.get("project_path"))
    except ValueError as error:
        raise ToolPreconditionError("INVALID_ARGUMENTS", str(error)) from error
    version = context.version
    if not isinstance(version, Mapping):
        raise ValueError("当前没有选中的已生成版本。")
    if str(version.get("target_mode") or "") != "ladder":
        raise ValueError("只有梯形图版本可导入 GX Works2。")
    artifacts = version.get("artifacts") or {}
    missing = [
        label
        for key, label in (
            ("program_csv", "程序 CSV"),
            ("comment_csv", "软元件注释 CSV"),
        )
        if not isinstance(artifacts, Mapping) or not artifacts.get(key)
    ]
    if missing:
        raise ValueError("当前版本缺少" + "、".join(missing) + "。")
    return {
        "requires_confirmation": True,
        "message": "需要用户确认后，才能调用现有的一键导入服务。",
        "pending_action": {
            "type": "import_current_program_to_gxworks2",
            "project_id": context.project_id,
            "project_name": str(context.project.get("name") or "未命名项目"),
            "version_id": context.version_id,
            "revision": version.get("revision"),
            "program_name": str(version.get("program_name") or "MAIN"),
            "plc_model": context.plc_model,
            **({"project_path": project_path} if project_path is not None else {}),
        },
    }


def _get_fbd_catalog(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.fbd import _target_baseline, catalog_snapshot
    from application.fbd_context import CATALOG_SCOPES, has_graph, select_task_catalog

    raw = _target_baseline(context.native_snapshot or context.fbd_baseline, context.plc_model)
    program = arguments.get('program') or (context.version or {}).get('program_name')
    if not arguments.get('program') and context.native_snapshot is not None and (context.version or {}).get('target_mode') != 'fbd':
        from gxw.offline_project import read_offline_project
        candidates = [row['source_name'] for row in read_offline_project(raw).sources()
                      if row.get('language') == 'fbd' and row.get('unit_kind') == 'program']
        if program not in candidates:
            if len(candidates) != 1:
                raise ValueError('Select an existing FBD Program for this project; available: ' + ', '.join(candidates))
            program = candidates[0]
    snapshot = catalog_snapshot(raw, program, target_model=context.plc_model)
    scope = str(arguments.get('catalog_scope') or 'full')
    if scope not in CATALOG_SCOPES:
        raise ValueError('catalog_scope must be task or full')
    templates = arguments.get('templates')
    previous = snapshot.get('parameter_model') if scope == 'task' else None
    if not has_graph(previous):
        # A graph without objects carries no dependency information; task scope
        # then selects from the request and the base primitives instead of
        # inlining the whole directory.
        previous = None
    discovery = None
    requirement = str(arguments.get('user_requirement') or '').strip()
    if not templates and scope == 'task':
        from application.capability_context import augment_generation_knowledge
        from knowledge.evidence import context_manifest
        try:
            knowledge = augment_generation_knowledge(requirement, plc_model=context.plc_model,
                target_mode='fbd', confirmed_spec=None, catalog=snapshot)
            discovery = context_manifest(knowledge, stage='generate').get('capability_discovery')
        except Exception:  # discovery is an optimisation here, not a requirement
            discovery = None
    selection = select_task_catalog(snapshot, templates=templates, scope=scope, previous=previous,
                                    request=requirement, discovery=discovery)
    limitations = ['Fresh projects use CPU-matched blank templates for 56 enabled Q/L/FX menu identities; '
                   'FX1 is unsupported by the current FBD reproduction workflow; parameter-only targets '
                   'have no FBD Program.',
                   'Callable ports are bound to this project CPU and source declarations.',
                   'GX Works2 compilation is a separate validation step.']
    if selection['missing_templates']:
        limitations.append('Requested templates absent from this saved project are reported in '
                           'missing_templates; the catalog is not widened as a fallback.')
    if scope == 'task':
        limitations.append('catalog_scope=task keeps only the connection primitives, common operators, '
                           'discovered callables and the current graph references. Pass templates=[...] '
                           'or catalog_scope=full to widen it; no unrecognised request falls back to the '
                           'full directory.')
    return {**snapshot, 'nodes': selection['nodes'], 'catalog_scope': selection['catalog_scope'],
            'requested_templates': selection['requested_templates'],
            'missing_templates': selection['missing_templates'],
            'dependency_closure': {key: value for key, value in selection.items()
                                   if key in ('unresolved_references', 'structure_gaps', 'expansion')},
            'structured_types': selection.get('structured_types') or {},
            'available_template_count': selection['available_template_count'],
            'limitations': limitations}


def _read_fbd_project(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.fbd import decode_upload, inspect_upload, read_snapshot

    uploaded = arguments.get('data_base64')
    raw = decode_upload(uploaded) if uploaded is not None else context.fbd_baseline
    if raw is None:
        raise ValueError('当前没有绑定的 FBD 工程；请提供 GXW 文件的 data_base64。')
    if uploaded is not None and arguments.get('program') is None:
        names = inspect_upload(uploaded)['programs']
        if len(names) != 1:
            return {'available': False, 'programs': names, 'message': '请指定要读取的 Program.pou。'}
    program = arguments.get('program') or (((context.version or {}).get('program_name')
        or (context.analysis_source or {}).get('program_name')) if uploaded is None else None)
    return {'available': True, 'version_id': context.version_id or None,
            **read_snapshot(raw, program, target_model=context.plc_model if uploaded is None else None)}


def _read_fbd_libraries(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.fbd import decode_upload, libraries_snapshot
    uploaded = arguments.get('data_base64')
    raw = decode_upload(uploaded) if uploaded is not None else context.fbd_baseline
    if raw is None:
        raise ValueError('请提供来源 GXW 的 data_base64 或选择已保存的 FBD 工程。')
    return libraries_snapshot(raw, arguments.get('library_name'), include_source=arguments.get('include_source') is True)


def _read_fbd_definition(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from gxw.fb_authoring import definition_snapshot
    raw = context.native_snapshot or context.fbd_baseline
    if raw is None:
        raise ValueError('请选择已保存的 GXW 工程版本。')
    return {'version_id': context.version_id, **definition_snapshot(raw, arguments.get('source_name'), require_fbd=False)}


def _create_fbd_candidate(context: ToolContext, arguments: Mapping[str, Any], *, generation_handoff=None) -> Dict[str, Any]:
    bindings = (context.version or {}).get('source_program_bindings') or {}
    if arguments.get('operation') == 'edit' and isinstance(arguments.get('model'), Mapping):
        program = arguments['model'].get('program')
        if program in bindings:
            arguments = copy.deepcopy(arguments)
            arguments['model']['program'] = bindings[program]
    if arguments.get('operation') == 'generate':
        from agent_runtime.tool_context import _require_generation_plan
        _require_generation_plan(context, arguments, generation_handoff=generation_handoff)
    from pathlib import Path
    import tempfile
    from application.fbd import (AUTHORING_OPERATIONS, authoring_command, decode_candidate_upload, pack_candidate,
                                 prepare_candidate)

    from gxw.offline_authoring import EXISTING_DEFINITION_OPERATIONS
    if arguments.get('operation') in EXISTING_DEFINITION_OPERATIONS and context.native_snapshot is not None:
        from application.gxw_files import definition_candidate
        return definition_candidate(context, authoring_command(arguments),
            device_comments=arguments.get('device_comments'), comment_table=arguments.get('comment_table'),
            save_policy=arguments.get('save_policy', 'checked'))
    if context.project.get('target_mode') != 'fbd' and (context.version or {}).get('target_mode') != 'fbd':
        raise ValueError('FBD 候选需要绑定 FBD 目标工程。')
    operation = arguments['operation']
    if operation == 'generate':
        if context.version_id and 'gxw' in (context.version or {}).get('artifacts', {}):
            raise ValueError('New fbd generation requires a project without a saved version; use operation="edit" on saved projects')
        if 'declarations' in arguments:
            raise ValueError(
                "generate 不接受顶层 declarations；请放入 model.declaration_edits（如 'Global1.gh' / 局部 '.Labels.lh' 的 upserts）。"
            )
        if 'data_base64' in arguments or 'program' in arguments:
            raise ValueError('generate 的源码由 model 提供，不接受顶层 data_base64 或 program（请在 model 内填写 networks/declaration_edits）。')
        from application.gxw_delivery import source_candidate_action
        return source_candidate_action(context, arguments, 'fbd')
    if 'native_save' in arguments and (operation not in {'import', 'edit', 'generate'}
                                       or type(arguments['native_save']) is not bool):
        raise ValueError('native_save 仅接受布尔值，用于本次 FBD import、edit 或 generate 的原生保存选择。')
    if operation not in ('create_fb', 'create_program', *AUTHORING_OPERATIONS) and 'source_name' in arguments:
        raise ValueError('source_name 只用于新建 FBD POU 或项目定义操作（如 edit_global_labels/create_st_fb）。')
    if operation != 'import_library' and 'library_name' in arguments:
        raise ValueError('library_name 只用于导入用户库。')
    if operation != 'create_program' and any(key in arguments for key in ('resource', 'task', 'scope_mode')):
        raise ValueError('资源和任务选择只用于新建普通 FBD Program。')
    if operation not in AUTHORING_OPERATIONS and any(key in arguments for key in ('members', 'declarations', 'st_text', 'options')):
        if operation == 'edit' and 'declarations' in arguments:
            raise ValueError(
                "edit 不接受顶层 declarations；请使用 model.declaration_edits，或单独调用 operation='edit_global_labels'/'edit_pou_labels'。"
            )
        raise ValueError('members、declarations、st_text 和 options 只用于编写项目定义或配置。')
    if operation in AUTHORING_OPERATIONS:
        if not context.version_id or context.fbd_baseline is None:
            if operation != 'create_st_fb' or context.version_id or context.fbd_baseline is not None:
                raise ValueError('编写项目定义需要已保存的 FBD 基础版本（空工程仅可先执行 create_st_fb 或 generate）。')
            kwargs = {'authoring': authoring_command(arguments), 'create_new': True}
        else:
            kwargs = {'baseline': context.fbd_baseline, 'authoring': authoring_command(arguments),
                      'program_name': context.version.get('program_name')}
    elif operation == 'compile':
        if not context.version_id or context.fbd_baseline is None or any(key in arguments for key in ('model','data_base64','program')):
            raise ValueError('编译保存需要当前 FBD 基础版本，不接受源码修改。')
        kwargs = {'baseline':context.fbd_baseline,'compile_save':True,'program_name':context.version.get('program_name')}
    elif operation == 'edit':
        if not context.version_id or context.fbd_baseline is None:
            raise ValueError('edit 需要绑定已保存的 FBD 基础版本；全新空工程请使用 operation="generate"（或先用 create_st_fb 创建功能块）。')
        if 'data_base64' in arguments or 'program' in arguments:
            raise ValueError('edit 不接受顶层 program 或 data_base64；目标 Program.pou 请由 model.program 指定。')
        kwargs = {'model': arguments.get('model'), 'baseline': context.fbd_baseline,
                  'native_save': arguments.get('native_save') is True,
                  'device_comments': arguments.get('device_comments'), 'comment_table': arguments.get('comment_table'),
                  'reuse_constraints': arguments.get('reuse_constraints')}
    elif operation == 'import_library':
        if not context.version_id or context.fbd_baseline is None:
            raise ValueError('库导入需要绑定已保存的 FBD 基础版本。')
        if not isinstance(arguments.get('library_name'), str) or any(key in arguments for key in ('model', 'program', 'source_name')):
            raise ValueError('库导入只接受来源 GXW 的 data_base64、library_name 和 summary。')
        kwargs = {'baseline': context.fbd_baseline, 'library_source': decode_candidate_upload(arguments.get('data_base64')),
                  'library_name': arguments['library_name'], 'program_name': context.version.get('program_name')}
    elif operation in ('create_fb', 'create_program'):
        if not context.version_id or context.fbd_baseline is None:
            raise ValueError('新建 FBD POU 需要绑定已保存的 FBD 基础版本。')
        if any(key in arguments for key in ('model', 'data_base64', 'program')):
            raise ValueError('新建 FBD POU 只接受名称、目标任务和 summary。')
        if not isinstance(arguments.get('source_name'), str):
            raise ValueError('新建 FBD POU 需要 source_name。')
        kwargs = {'baseline': context.fbd_baseline, 'source_name': arguments['source_name']}
        if operation == 'create_program':
            kwargs.update(pou_kind='program', **{key: arguments.get(key) for key in ('resource', 'task', 'scope_mode')})
    elif operation == 'import':
        if 'model' in arguments:
            raise ValueError('import 使用原始 GXW，不接受 model。')
        kwargs = {'imported': decode_candidate_upload(arguments.get('data_base64')),
                  'program_name': arguments.get('program'), 'native_save': arguments.get('native_save') is True}
    else:
        raise ValueError('Unsupported FBD operation')
    with tempfile.TemporaryDirectory(prefix='gxw-fbd-candidate-') as directory:
        payload = prepare_candidate(directory, **kwargs, plc_model=context.plc_model,
                                    summary=arguments.get('summary') or 'Agent 提出的 FBD 候选',
                                    save_policy=arguments.get('save_policy', 'checked'))
        if generation_handoff is not None:
            payload['metadata']['generation_handoff'] = copy.deepcopy(generation_handoff)
        elif operation in {'generate', 'edit'}:
            payload['metadata']['generation_handoff'] = {'stage': operation,
                'external_model_use': 'not_observed', 'trace_gaps': ['generation_context_not_observed']}
        graph = json.loads((Path(directory) / 'fbd.json').read_bytes())
        if operation in {'generate', 'edit'}:
            from application.fbd import attach_plan_check
            models = {graph.get('program'): graph}
            models.update({original: graph for original, actual in bindings.items() if actual == graph.get('program')})
            attach_plan_check(payload['metadata']['validation'], _generation_spec(context), models)
        svg = (Path(directory) / 'fbd.svg').read_text(encoding='utf-8')
        authored_definition = json.loads((Path(directory) / 'definition.json').read_bytes()) if 'definition' in payload['artifacts'] else None
        snapshot = pack_candidate(payload, directory)
    action = {'type': 'accept_fbd_candidate', 'project_id': context.project_id,
              'base_version_id': context.version_id or None, 'target_mode': 'fbd',
              'summary': payload['metadata']['summary'], 'validation': payload['metadata']['validation'],
              '_confirmed_spec': copy.deepcopy(_generation_spec(context)), '_fbd_candidate': snapshot}
    return {'requires_confirmation': True, 'model': graph, 'svg': svg,
            **({'definition': authored_definition} if authored_definition is not None else {}),
            **({'library_import': copy.deepcopy(payload['metadata']['library_import'])}
               if 'library_import' in payload['metadata'] else {}),
            'generation_handoff': copy.deepcopy(payload['metadata'].get('generation_handoff')),
            'maintainability_review': copy.deepcopy(payload['metadata'].get('maintainability_review')),
            'verification': {'structural_checks_passed': True,
                             'native_verified': operation=='compile' and payload['metadata']['validation'].get('gui_configuration') == 'matched',
                             'gx_compile': payload['metadata']['validation']['gx_compile'],
                             **({'fbd_reuse': payload['metadata']['validation']['fbd_reuse']}
                                if 'fbd_reuse' in payload['metadata']['validation'] else {}),
                             **({key: payload['metadata']['validation'][key] for key in
                                 ('gui_configuration', 'saved_code', 'public_check', 'cold_reopen')
                                 if key in payload['metadata']['validation']} if operation == 'compile' else {}),
                             **({key: copy.deepcopy(payload['metadata']['validation'][key])
                                 for key in ('library_definitions', 'native_initial_value_changes')}
                                if 'library_import' in payload['metadata'] else {})},
            'message': ('FBD 编译保存候选已完成独立冷读和代码对应检查，等待工程确认。'
                        + ('GUI 自动分配配置尚未完整验证，不能视为可见原生会话通过。'
                           if payload['metadata']['validation'].get('gui_configuration') != 'matched' else ''))
                        if operation=='compile' else 'FBD 候选已完成结构、声明与预览校验，等待工程确认；GX Works2 编译尚未执行。',
            'pending_action': action}


def _read_sfc_project(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.fbd import decode_upload
    from application.sfc import read_snapshot

    uploaded = arguments.get('data_base64')
    raw = decode_upload(uploaded) if uploaded is not None else context.native_snapshot
    if raw is None:
        raise ValueError('请选择带 GXW 快照的版本或提供已有 SFC 工程。')
    program = arguments.get('program') or (((context.version or {}).get('program_name')
        or (context.analysis_source or {}).get('program_name')) if uploaded is None else None)
    graph = context.sfc_graph if uploaded is None else None
    if arguments.get('native') and read_snapshot(raw, program, native_graph=graph)['model']['graph']['position_resolution'] != 'native-source-bound':
        from application.fbd import _native_workspace
        with _native_workspace() as workspace:
            graph = workspace.read_sfc_graph(raw, program, timeout=None)
    return {'available': True, 'version_id': context.version_id or None,
            **read_snapshot(raw, program, native_graph=graph)}


def _create_sfc_candidate(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from pathlib import Path
    import tempfile
    from application.fbd import decode_candidate_upload, pack_candidate
    from application.sfc import prepare_candidate

    operation = arguments['operation']
    if operation == 'generate':
        if context.version_id and 'gxw' in (context.version or {}).get('artifacts', {}):
            raise ValueError('New sfc generation requires a project without a saved version')
        from application.gxw_delivery import source_candidate_action
        return source_candidate_action(context, arguments, 'sfc')
    if operation == 'import':
        if {'child_edits', 'graph_edits', 'declaration_edits', 'device_comments', 'comment_table'} & arguments.keys():
            raise ValueError('SFC 导入不接受子程序编辑。')
        keywords = {'imported': decode_candidate_upload(arguments.get('data_base64', ''))}
    elif operation == 'edit':
        if not context.version_id or context.native_snapshot is None or 'data_base64' in arguments:
            raise ValueError('SFC 编辑需要当前版本的 GXW 快照，不接受导入字节。')
        keywords = {'baseline': context.native_snapshot, 'child_edits': arguments.get('child_edits'),
                    'graph_edits': arguments.get('graph_edits'), 'native_graph': context.sfc_graph,
                    'declaration_edits': arguments.get('declaration_edits'),
                    'device_comments': arguments.get('device_comments'), 'comment_table': arguments.get('comment_table'),
                    'save_policy': arguments.get('save_policy', 'checked')}
    else:
        raise ValueError('SFC 目前支持已有工程的导入及子程序编辑。')
    with tempfile.TemporaryDirectory(prefix='gxw-sfc-candidate-') as directory:
        payload = prepare_candidate(directory, **keywords,
            program_name=arguments.get('program') or ((context.version or {}).get('program_name') if operation == 'edit' else None),
            summary=arguments.get('summary') or 'Agent 提出的 SFC 子程序候选')
        model = json.loads((Path(directory) / 'sfc.json').read_bytes())
        snapshot = pack_candidate(payload, directory)
    return {'requires_confirmation': True, 'model': model,
            'verification': {'structural_checks_passed': True, 'gx_compile': 'not_run',
                             'native_save': payload['metadata']['validation']['native_save']},
            'pending_action': {'type': 'accept_sfc_candidate', 'project_id': context.project_id,
                'base_version_id': context.version_id or None, 'target_mode': 'sfc',
                'summary': payload['metadata']['summary'], 'validation': payload['metadata']['validation'],
                '_confirmed_spec': copy.deepcopy(_generation_spec(context)), '_sfc_candidate': snapshot}}


def _st_reference_page(programs, cpu, offset, raw=None, project=None):
    from itertools import islice
    from plc.st_references import STAnalysis

    if len(programs) != 1:
        raise ValueError('请用 program 选择唯一的 ST 来源后查看引用。')
    program = programs[0]
    sources = None
    if raw is not None:
        from gxw.callable_sources import ProjectCallableSources
        from gxw.st_program import project_context_snapshot
        project = project or project_context_snapshot(raw, program['program'], include_graphs=False)
        sources = ProjectCallableSources.from_project(raw, project['selected_source'])
        cpu = project['cpu']
    analysis = STAnalysis(program['st_text'], cpu, project_context=project, callable_sources=sources)
    page = dict(program=program['program'], cpu=analysis.cpu, offset=offset)
    try:
        total = len(analysis.references)
        rows = list(islice(analysis.reference_rows(), offset, offset + 32))
    except (ValueError, RecursionError) as error:
        return dict(page, available=False, reason=str(error), items=[])
    return dict(page, available=True, items=rows, total=total, truncated=offset + len(rows) < total)


def _read_st_project(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from application.fbd import decode_upload
    from gxw.fb_authoring import st_program_snapshot
    include = arguments.get('include_references', False)
    offset = arguments.get('reference_offset', 0)
    if offset and not include:
        raise ValueError('reference_offset 需要 include_references=true。')
    raw = decode_upload(arguments['data_base64']) if 'data_base64' in arguments else context.native_snapshot
    if raw is None:
        if 'data_base64' not in arguments and isinstance(context.st_text, str):
            selected = (context.version or {}).get('program_name') or 'MAIN'
            if arguments.get('program') not in (None, selected):
                raise ValueError('所选 ST 源码版本不包含请求的 Program。')
            snapshot = {'available': True, 'version_id': context.version_id, 'source_kind': 'generated_st_source',
                'activation_blocked': bool((context.version or {}).get('activation_blocked')),
                'declarations': list(context.st_declarations or ()),
                'programs': [{'program': selected, 'name': selected, 'kind': 'program',
                    'language': 'st', 'st_text': context.st_text}],
                'limitations': ['源码及独立声明，未确认 GXW 的任务绑定。修正源码使用 operation=generate。']}
            if include:
                snapshot['references'] = _st_reference_page(snapshot['programs'], context.plc_model, offset)
            return snapshot
        raise ValueError('请选择带 GXW 快照的版本或提供已有 ST 工程。')
    snapshot = st_program_snapshot(raw)
    version = context.version or {}
    saved = version.get('validation') or {}
    if ('data_base64' not in arguments and (version.get('delivery') or {}).get('route') == 'gx2_asc'
            and saved.get('compile_state') == 'current' and saved.get('source_readback') == 'matched'
            and saved.get('gx_compile') == 'passed' and saved.get('cold_reopen') == 'passed'):
        snapshot.update(compilation='passed', compilation_source='saved_version', cold_reopen='passed')
        if saved.get('task_path'):
            snapshot['task_path'] = list(saved['task_path'])
        if saved.get('execution_type'):
            snapshot['execution_type'] = saved['execution_type']
    project = None
    selected = arguments.get('program') or (context.analysis_source or {}).get('program_name')
    if selected is not None:
        programs = snapshot['programs']
        snapshot['programs'] = [row for row in programs if row['program'] == selected]
        if not snapshot['programs']:
            snapshot['programs'] = [row for row in programs if row['name'].casefold() == selected.casefold()]
        if not snapshot['programs']:
            from gxw.st_program import project_context_snapshot
            project = project_context_snapshot(raw, selected)
            snapshot['programs'] = [row for row in project['pous'] if row['program'] == project['selected_source']
                                    and row['kind'] in {'function_block', 'function'} and row['language'] == 'st']
        if len(snapshot['programs']) != 1:
            raise ToolPreconditionError('ST_SOURCE_NOT_FOUND',
                '没有唯一匹配的 ST 来源。请先省略 program 读取清单，再用返回的完整 program 字段。',
                details={'available_programs': [row['program'] for row in programs[:16]]})
    if include:
        snapshot['references'] = _st_reference_page(snapshot['programs'], snapshot['cpu'], offset, raw, project)
    return {'available': True, 'version_id': context.version_id or None, **snapshot}


def _create_st_candidate(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    import tempfile
    from application.fbd import _native_candidate, decode_candidate_upload, pack_candidate
    from application.native_st import prepare_candidate
    operation = arguments['operation']
    if operation == 'generate':
        if context.version_id and 'gxw' in (context.version or {}).get('artifacts', {}):
            raise ValueError('New st generation requires a project without a saved version')
        from application.gxw_delivery import source_candidate_action
        return source_candidate_action(context, arguments, 'st')
    if operation == 'from_candidate':
        from application.native_st import candidate_native_plan
        baseline = context.native_snapshot or context.fbd_baseline
        if baseline is None:
            raise ValueError('ST candidate engineering requires a current saved GXW baseline')
        prepared = candidate_native_plan(arguments['candidate'], baseline=baseline, plc_model=context.plc_model,
                                         program_name=(context.version or {}).get('program_name'), confirmed_spec=_generation_spec(context))
        result = _request_native_engineering(context, {'plan': prepared['plan']})
        result['inspection'] = prepared['inspection']
        result['pending_action'].update(st_program_name=prepared['candidate']['program']['name'], validation=prepared['inspection'])
        return result
    authored = None
    if operation == 'import':
        raw, selected = decode_candidate_upload(arguments['data_base64']), arguments['program']
    else:
        from gxw.st_program import background_st_program_plan
        baseline = context.native_snapshot or context.fbd_baseline
        if baseline is None:
            raise ValueError('普通 ST Program 后台创建和编辑需要当前版本的完整 GXW 工程。')
        command = {key: value for key, value in arguments.items()
                   if key not in {'summary', 'device_comments', 'comment_table', 'save_policy'}}
        if operation in {'edit_st_program', 'edit_st_fb', 'edit_st_function', 'edit_st_source'}:
            from gxw.offline_authoring import write_existing_definition
            authored = write_existing_definition(baseline, command,
                device_comments=arguments.get('device_comments'), comment_table=arguments.get('comment_table'),
                save_policy=arguments.get('save_policy', 'checked'))
        else:
            background_st_program_plan(baseline, command)
            authored = _native_candidate('author', baseline, command)
        raw = authored.data
        selected = authored.report['definition_after']['program']
    with tempfile.TemporaryDirectory(prefix='gxw-st-candidate-') as directory:
        payload = prepare_candidate(directory, imported=raw, program_name=selected,
            plc_model=context.plc_model, summary=arguments.get('summary') or '普通 ST Program 工程候选')
        if authored is not None:
            payload['metadata']['delivery_requested'] = True
            payload['metadata']['validation'].update(
                native_save=authored.report.get('validation', {}).get('native_save', 'not_run'),
                definition_readback='matched', write_backend=authored.report.get('write_backend', 'native'),
                compile_state=authored.report.get('compile_state', 'unverified'),
                source_checks=authored.report.get('source_checks', []),
                save_policy=arguments.get('save_policy', 'checked'),
                artifact_state=authored.report.get('artifact_state', 'draft'))
            payload['metadata']['validation']['messages'] = [
                '普通 ST Program 源码及声明已写入并回读，任务注册保持原样；编译和运行分别验证。']
            from application.fbd import json_bytes
            report_bytes = json_bytes(authored.report)
            (Path(directory) / 'offline_write_report.json').write_bytes(report_bytes)
            payload['artifacts']['offline_write_report'] = {'path': 'offline_write_report.json',
                'sha256': hashlib.sha256(report_bytes).hexdigest()}
        snapshot = pack_candidate(payload, directory)
    return {'requires_confirmation': True, 'verification': payload['metadata']['validation'],
        'pending_action': {'type': 'accept_st_candidate', 'project_id': context.project_id,
            'base_version_id': context.version_id or None, 'target_mode': 'st',
            'summary': payload['metadata']['summary'], 'validation': payload['metadata']['validation'],
            '_confirmed_spec': copy.deepcopy(_generation_spec(context)), '_st_candidate': snapshot}}
