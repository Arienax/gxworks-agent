# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Managed FBD candidates. GXW engineering stays in gxw; approval stays shared."""
from __future__ import annotations

import base64
import copy
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from difflib import unified_diff
import hashlib
import json
import re
from pathlib import Path
import tempfile
import time

from gxw.object_model import (export_object_model,
                              prepare_object_project, read_project_context, source_checks)
from gxw.project_writer import write_prepared_project
from gxw.protection import GXWProtectionError, open_unprotected_hdb
from gxw.render import render_structured_svg
from .workspace import ConflictError, atomic_json, canonical_hash, contained, read_json, record_id


class FBDValidationError(ValueError):
    """A source/model validation problem safe to explain in the operator UI."""


def require_fbd_reuse(program, sources, constraints):
    from gxw.fbd_lint import FBDReuseError, check_reuse_constraints
    report = check_reuse_constraints(program, sources, constraints)
    if report['findings']:
        error = FBDReuseError('；'.join(row['message'] + '。' + row['suggestion'] for row in report['findings']))
        error.findings = report['findings']
        raise error
    return report


def check_fbd_implementation_plan(confirmed_spec, models):
    """Check explicit FBD type/instance allocations in complete candidate graphs.

    ``models`` maps logical POU names to read-back object/parameter models. Only
    exact bound locations and explicit instances/templates are checked; method
    prose and process behavior remain outside this static check.
    """
    from .fbd_context import graph_items, _template_reference
    findings, checked, gaps = [], [], []
    def location_key(name):
        return str(name or '').strip().casefold().removesuffix('.pou')
    by_location = {}
    for name, graph in models.items():
        # A read-back native logical name owns the binding; the transport's
        # source filename is only a fallback when that projection lacks it.
        key = location_key(graph.get('program') or name)
        if key:
            by_location.setdefault(key, []).append(graph)
    allocations = {}
    for item in (confirmed_spec or {}).get('implementation_items') or ():
        if not isinstance(item, dict) or str(item.get('language', '')).casefold() != 'fbd':
            continue
        identity = item.get('id')
        location = location_key(item.get('location'))
        matches = by_location.get(location, ())
        if len(matches) != 1:
            gaps.append({'item_id': identity, 'code': 'fbd_plan_location_unbound',
                         'location': item.get('location')})
            continue
        graph = matches[0]
        template = str(item.get('template') or '').strip()
        instances = item.get('instances')
        if not template or not isinstance(instances, list) or not instances:
            gaps.append({'item_id': identity, 'code': 'fbd_plan_allocation_unspecified'})
            continue
        calls = {}
        for _, carrier, node in graph_items(graph):
            reference = _template_reference(carrier, node)
            instance = str(node.get('instance') or node.get('symbol') or '').casefold()
            if reference and instance:
                calls.setdefault(instance, set()).add(reference.casefold())
        expected = template if ':' in template else 'function_block:' + template
        owner = str(item.get('state_owner') or '').strip().casefold()
        independent = bool(re.search(r'独立|independent|separate', owner))
        named_owner = bool(re.fullmatch(r'[\w.]+', owner))
        shared = bool(re.search(r'共享|shared|无状态|stateless', owner))
        if expected.casefold().startswith('function_block:'):
            for instance in instances:
                key = (location, str(instance).casefold())
                for prior in allocations.get(key, ()):
                    separate_owners = (named_owner and prior['named_owner'] and owner != prior['owner'])
                    if (not shared and not prior['shared'] and owner and prior['owner']
                            and (independent or prior['independent'] or separate_owners)):
                        findings.append({'item_id': identity, 'other_item_id': prior['item_id'],
                            'code': 'fbd_plan_independent_state_conflict', 'severity': 'error',
                            'instance': instance, 'state_owners': [prior['owner'], owner]})
                allocations.setdefault(key, []).append({'item_id': identity, 'owner': owner,
                    'named_owner': named_owner, 'independent': independent, 'shared': shared})
        normalized = [str(instance).casefold() for instance in instances]
        if len(normalized) != len(set(normalized)):
            findings.append({'item_id': identity, 'code': 'fbd_plan_reused_instance',
                             'severity': 'error', 'instances': instances})
        for instance in instances:
            actual = calls.get(str(instance).casefold())
            code = ('fbd_plan_instance_missing' if not actual else
                    'fbd_plan_type_conflict' if actual != {expected.casefold()} else None)
            if code:
                findings.append({'item_id': identity, 'code': code, 'severity': 'error',
                                 'instance': instance, 'expected_template': expected,
                                 'actual_templates': sorted(actual or ())})
        checked.append(identity)
    return {'kind': 'fbd_implementation_plan_static',
            'status': 'failed' if findings else 'partial' if gaps else 'passed' if checked else 'not_applicable',
            'findings': findings, 'gaps': gaps, 'checked_items': checked,
            'runtime_semantics': 'not_checked'}


def attach_plan_check(validation, confirmed_spec, models):
    """Attach the shared static allocation check and reject proven conflicts."""
    report = check_fbd_implementation_plan(confirmed_spec, models)
    validation['implementation_plan'] = report
    if report['status'] == 'failed':
        raise FBDValidationError('FBD 候选图与已确认的类型/实例分配冲突：' +
            json.dumps(report['findings'], ensure_ascii=False))
    return report


AUTHORING_OPERATIONS = frozenset({'create_structure', 'create_st_fb', 'edit_st_fb', 'edit_st_function', 'edit_st_source', 'edit_global_labels', 'create_global_labels', 'edit_pou_labels', 'configure_project', 'remove_empty_program'})


def authoring_command(arguments):
    operation = arguments['operation']
    if operation not in AUTHORING_OPERATIONS or not isinstance(arguments.get('source_name'), str):
        raise ValueError('编写项目定义需要操作和 source_name。')
    if operation != 'configure_project' and arguments.get('options') is not None:
        raise ValueError('options 只用于工程配置。')
    if arguments.get('return_type') is not None and operation not in ('edit_st_function','edit_st_source','edit_pou_labels'):
        raise ValueError('return_type 只用于已有 FUNCTION。')
    if any(arguments.get(key) is not None for key in ('model', 'data_base64', 'program', 'native_save',
            'library_name', 'resource', 'task', 'scope_mode')):
        raise ValueError('项目定义操作不接受工程导入、图形模型或任务选择。')
    if operation=='remove_empty_program':
        if any(arguments.get(key) is not None for key in ('st_text','members','declarations','options')):
            raise ValueError('移除空白程序只接受 source_name。')
        keys=()
    elif operation=='configure_project':
        if not isinstance(arguments.get('options'),dict) or any(arguments.get(k) is not None for k in ('st_text','members','declarations')):
            raise ValueError('工程配置需要 options，不接受 FB 正文或声明。')
        keys=('options',)
    elif operation == 'create_structure':
        if not isinstance(arguments.get('members'), list) or any(arguments.get(key) is not None for key in ('st_text', 'declarations')):
            raise ValueError('新建结构需要 members，不接受 FB 正文或声明。')
        keys = ('members',)
    elif operation in ('edit_global_labels','create_global_labels','edit_pou_labels'):
        if not isinstance(arguments.get('declarations'),list) or any(arguments.get(k) is not None for k in ('st_text','members')):
            raise ValueError('全局声明编辑需要 declarations，不接受 ST 正文或结构定义。')
        keys=('declarations', 'remove_declarations', 'return_type')
    else:
        if (arguments.get('members') is not None
                or arguments.get('st_text') is not None and not isinstance(arguments['st_text'],str)
                or operation=='create_st_fb' and not isinstance(arguments.get('st_text'),str)
                or operation!='create_st_fb' and not any(arguments.get(key) is not None for key in
                    ('st_text','declarations','return_type','remove_declarations'))):
            raise ValueError('编写 ST FB 需要 st_text，不接受结构成员。')
        if operation == 'create_st_fb' and not isinstance(arguments.get('declarations'), list):
            raise ValueError('新建 ST FB 需要显式 declarations。')
        keys = ('st_text', 'declarations', 'remove_declarations', 'return_type')
    return {'operation': operation, 'source_name': arguments['source_name'],
            **{key: arguments[key] for key in keys if arguments.get(key) is not None}}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def decode_upload(value):
    if not isinstance(value, str) or len(value) > 4 * ((30 * 1024 * 1024 + 2) // 3):
        raise ValueError("GXW upload must contain 1 byte to 30 MiB")
    data = base64.b64decode(value, validate=True)
    if not data or len(data) > 30 * 1024 * 1024:
        raise ValueError("GXW upload must contain 1 byte to 30 MiB")
    return data


def inspect_upload(data_base64):
    from gxw.offline_project import read_offline_project
    sources = read_offline_project(decode_upload(data_base64)).sources()
    candidates = [source for source in sources if source['language'] == 'fbd' and source['readable']]
    candidates.sort(key=lambda source: (source['unit_kind'] != 'program', source['source_name'].casefold()))
    return {"programs": [source['source_name'] for source in candidates]}


def decode_candidate_upload(value):
    """Reject protected uploads before creating candidate directories."""
    from gxw.container import CompoundFile

    raw = decode_upload(value)
    open_unprotected_hdb(CompoundFile(raw))
    return raw


def read_snapshot(raw, program_name=None, *, target_model=None):
    """One shared source projection for Web and tool clients; no native calls."""
    context = read_project_context(raw, program_name, target_model=target_model)
    return {'programs': list(context.fbd_programs), 'model': context.object_model(),
            'svg': context.svg(), 'gx_compile': 'not_run'}


def catalog_snapshot(raw, program_name=None, *, target_model=None):
    from gxw.editor import editor_catalog
    return editor_catalog(read_project_context(raw, program_name, target_model=target_model))


def libraries_snapshot(raw, library_name=None, *, include_source=False):
    from gxw.library_transfer import library_inventory
    return library_inventory(raw, library_name, include_source=include_source)


def editor_snapshot(raw, program_name=None):
    """Read a candidate's own source context for its read-only editor view."""
    from gxw.editor import presentation
    context = read_project_context(raw, program_name)
    model = context.object_model()
    templates = context.catalog()
    return {'model': model, 'catalog': templates, 'programs': list(context.fbd_programs),
            'task_scopes': context.task_scopes(),
            'presentation': presentation(model, templates=templates, context=context),
            'source_svg': context.svg(), 'gx_compile': 'not_run'}


_local_artifacts = ContextVar("local_artifacts", default=False)


@contextmanager
def in_process_artifacts():
    """The workbench consumes private bytes synchronously in the same process."""
    token = _local_artifacts.set(True)
    try:
        yield
    finally:
        _local_artifacts.reset(token)


def pack_candidate(payload, root):
    """Keep prepared artifacts private when a runtime has no managed staging."""
    files = staged_bytes(payload, root)
    if not _local_artifacts.get():
        files = {name: base64.b64encode(data).decode('ascii') for name, data in files.items()}
    return {key: copy.deepcopy(payload[key]) for key in ('target_mode', 'plc_model', 'artifacts', 'metadata')} | {
        'files': files}


def unpack_candidate(snapshot, output):
    """Restore the already prepared candidate into the existing proposal flow."""
    files = {name: data if isinstance(data, bytes) else base64.b64decode(data, validate=True)
             for name, data in snapshot['files'].items()}
    if set(files) != set(snapshot['artifacts']):
        raise ValueError('FBD candidate artifact manifest differs from its files')
    if 'gxw' not in files:
        from application.gxw_delivery import validate_source_artifacts
        validate_source_artifacts(files, snapshot['target_mode'])
    elif snapshot['target_mode'] == 'sfc':
        from .sfc import validate_candidate as validate_sfc_candidate
        validate_sfc_candidate(files)
    elif snapshot['target_mode'] == 'st':
        from .native_st import validate_candidate as validate_st_candidate
        validate_st_candidate(files, plc_model=snapshot['plc_model'],
            program_name=snapshot['metadata'].get('program_name'), metadata=snapshot['metadata'])
    elif snapshot['target_mode'] == 'ladder':
        from .gxw_files import validate_ladder_candidate
        validate_ladder_candidate(files)
    else:
        validate_candidate(files, target_model=snapshot.get('plc_model'))
    output = Path(output)
    for name, data in files.items():
        path = contained(output / snapshot['artifacts'][name]['path'], output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return {key: copy.deepcopy(snapshot[key]) for key in ('target_mode', 'plc_model', 'artifacts', 'metadata')} | {
        'staging_dir': str(output)}


def staged_bytes(payload, root):
    directory = contained(Path(payload["staging_dir"]), Path(root))
    result = {}
    for name, entry in payload["artifacts"].items():
        data = contained(directory / entry["path"], directory).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ConflictError("Staged FBD artifact changed")
        result[name] = data
    return result


def validate_candidate(artifacts, *, target_model=None):
    """The reviewed graph/SVG must describe the exact GXW being accepted."""
    if not {"gxw", "fbd", "svg", "write_report"}.issubset(artifacts):
        raise ValueError("FBD candidate is missing required artifacts")
    model = json.loads(artifacts["fbd"])
    if json.loads(artifacts["write_report"]).get("operation") == "import":
        target_model = None
    context = read_project_context(artifacts['gxw'], model.get('program'), target_model=target_model)
    sources = context.sources if model.get('schema_version') == 2 else None
    if export_object_model(context.program, context.declarations, sources=sources) != model:
        raise ValueError("FBD projection does not match the GXW project")
    if artifacts['svg'] != render_structured_svg(context.program, sources=sources).encode('utf-8'):
        raise ValueError("FBD preview does not match the GXW project")


@contextmanager
def _native_workspace():
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave
    from .execution import DesktopResourceLock, ExecutionUnavailableError
    try:
        with DesktopResourceLock():
            yield NativeWorkspaceSourceSave()
    except ExecutionUnavailableError as error:
        raise ConflictError('GX 原生资源正被其他操作占用，本次未生成候选工程。') from error


def _native_candidate(operation, *arguments, **keywords):
    with _native_workspace() as workspace:
        return getattr(workspace, operation)(*arguments, **keywords)


def _native_program_candidate(baseline, name, *, resource, task, scope_mode):
    from gxw.native_write import native_program_creation_plan
    from gxw.project_writer import ProjectWriteResult
    plan = native_program_creation_plan(baseline, name, resource=resource, task=task, scope_mode=scope_mode)
    raw, stages = baseline, []
    with _native_workspace() as workspace:
        if plan['create_resource']:
            result = workspace.create_resource(raw, resource, timeout=None)
            raw = result.data; stages.append(result.report)
        if plan['create_task']:
            result = workspace.create_task(raw, task, resource=resource, timeout=None)
            raw = result.data; stages.append(result.report)
        created = workspace.create(raw, name, pou_kind='program', timeout=None)
        stages.append(created.report)
        program = created.report['created_program']
        bound = workspace.bind_program(created.data, program, resource=resource, task=task, timeout=None)
        stages.append(bound.report)
    report = {**bound.report, 'operation': 'native_program_creation',
        'created_program': bound.saved_object_name(program), 'scope_mode': scope_mode, 'stages': stages}
    return ProjectWriteResult(bound.data, report)


def version_requires_native_save(version):
    """Saved preferences/validation never authorize a later native write.

    Each edit is offline. ``prepare_candidate(native_save=True)`` and the
    explicit compile operation still select their native operation themselves.
    """
    return False


def _write_candidate(model, baseline=None, *, native_save=False, device_comments=None, comment_table=None,
                     save_policy='checked', target_model=None, reuse_constraints=None):
    prepared = prepare_object_project(model, baseline=baseline, save_policy=save_policy, target_model=target_model)
    if reuse_constraints and native_save:
        program, = prepared.programs.values()
        base = read_project_context(baseline, program.logical_name, target_model=target_model)
        require_fbd_reuse(program, base.sources.with_declarations({**base.declarations, **prepared.declarations}),
                          reuse_constraints)
    changed = any(old != new for _, old, new in prepared.replacements.values())
    if native_save and changed:
        if device_comments:
            raise FBDValidationError('联合注释修改使用离线保存；原生编译请另行显式执行。')
        return _native_candidate('save', prepared)
    return write_prepared_project(prepared, device_comments=device_comments, comment_table=comment_table)


def _target_baseline(baseline, plc_model):
    """Check CPU identity without choosing a POU or invoking native writes."""
    from gxw.integrity import read_outer_streams, read_project_hdb
    from gxw.project_metadata import project_stream_mapping, read_project_text_context
    from gxworks2.project_profiles import native_project_profile
    from gxw.models import GXWFormatError
    from gxw.project_templates import require_fbd_generation_support
    if baseline is None:
        from gxw.project_templates import blank_fbd_baseline, require_fbd_generation_support
        try:
            require_fbd_generation_support(plc_model)
            baseline = blank_fbd_baseline(plc_model)
        except GXWFormatError as error:
            raise FBDValidationError(str(error)) from error
    outer = read_outer_streams(baseline)
    payloads = read_project_hdb(outer).payloads
    mapping = project_stream_mapping(outer)
    contexts = [read_project_text_context(payloads[key]) for name, key in mapping.items() if name.endswith('.prj')]
    if len(contexts) != 1:
        raise FBDValidationError('FBD project requires one CPU configuration')
    cpu = contexts[0]['cpu']
    requested = native_project_profile(plc_model)
    actual = native_project_profile(cpu)
    if requested is None or actual is None or not requested.program_supported or requested.cpu != actual.cpu:
        raise FBDValidationError(f'FBD project CPU {cpu!r} does not match selected CPU {plc_model!r}')
    return baseline


def _target_context(baseline, plc_model, program_name=None):
    """Bind generation/edit interfaces to the selected native CPU menu range."""
    return read_project_context(_target_baseline(baseline, plc_model), program_name,
                                target_model=plc_model)


def prepare_candidate(output, *, model=None, baseline=None, imported=None, program_name=None,
                      summary="FBD 候选工程", source_ladder=None, plc_model="FX3U", source_name=None,
                      native_save=False, pou_kind='function_block', resource=None, task=None, scope_mode=None,
                      library_source=None, library_name=None, authoring=None, compile_save=False,
                      _prepared_result=None, device_comments=None, comment_table=None, save_policy='checked',
                      create_new=False, reuse_constraints=None):
    if save_policy not in ('draft', 'checked'):
        raise ValueError('save_policy must be draft or checked')
    if create_new:
        if baseline is not None or authoring is None or authoring.get('operation') != 'create_st_fb':
            raise ValueError('A new FBD project starts with its first ST function block.')
        from .gxw_delivery import create_blank
        baseline = create_blank(output, 'fbd', plc_model)
    if compile_save and baseline is None:
        raise ValueError('编译保存需要当前已保存的 FBD 基础版本。')
    scoped = any(value is not None for value in (resource, task, scope_mode))
    if (source_name is None and (scoped or pou_kind != 'function_block')
            or source_name is not None and pou_kind not in ('function_block', 'program', 'function')
            or pou_kind in ('function_block', 'function') and scoped):
        raise ValueError('资源和任务选择只用于新建普通 FBD Program。')
    if imported is None and source_name is None:
        baseline = _target_baseline(baseline, plc_model)
    if compile_save:
        if baseline is None or any(value is not None for value in (model, imported, source_name, source_ladder, library_source, library_name,authoring)) or scoped:
            raise ValueError('编译保存只接受当前已保存的 FBD 工程。')
        result = _native_candidate('compile_project',baseline)
        raw, report = result.data, result.report
    elif authoring is not None:
        if baseline is None or any(value is not None for value in (model, imported, source_name, source_ladder, library_source, library_name)) or scoped:
            raise ValueError('项目定义操作需要当前 FBD 基础版本。')
        if authoring['operation'] in ('edit_global_labels','create_global_labels'):
            authoring={**authoring,'device_profile':plc_model}
        from gxw.offline_authoring import EXISTING_DEFINITION_OPERATIONS, write_existing_definition
        if authoring['operation'] == 'create_st_fb':
            from gxw.fb_registration import create_st_fb
            result = create_st_fb(baseline, authoring, save_policy=save_policy)
        elif authoring['operation'] in EXISTING_DEFINITION_OPERATIONS:
            result = write_existing_definition(baseline, authoring, save_policy=save_policy)
        else:
            result = _native_candidate('author', baseline, authoring)
        raw, report = result.data, result.report
        program_name = report['caller'] if authoring['operation']=='remove_empty_program' else result.saved_object_name(program_name or report['caller'])
    elif library_source is not None or library_name is not None:
        if (baseline is None or library_source is None or not isinstance(library_name, str)
                or any(value is not None for value in (model, imported, source_name, source_ladder)) or scoped):
            raise ValueError('库导入需要已有 FBD 基础版本、来源 GXW 和 library_name。')
        result = _native_candidate('import_library', baseline, library_source, library_name)
        raw, report = result.data, result.report
        program_name = result.saved_object_name(program_name)
    elif source_name is not None:
        if baseline is None or any(value is not None for value in (model, imported, program_name, source_ladder)):
            raise ValueError('新建 FBD POU 需要已有 GXW 基础版本和 source_name。')
        baseline = _target_baseline(baseline, plc_model)
        if pou_kind == 'function_block':
            from gxw.fb_registration import register_fb
            result = register_fb(baseline, source_name, 'fbd')
        elif pou_kind == 'program':
            result = _native_program_candidate(baseline, source_name, resource=resource, task=task, scope_mode=scope_mode)
        else:
            result = _native_candidate('create', baseline, source_name, pou_kind=pou_kind)
        raw, report = result.data, result.report
        program_name = report['created_program']
    elif imported is None:
        result = (_prepared_result if _prepared_result is not None else
                  _write_candidate(model, baseline=baseline, native_save=native_save,
                                   device_comments=device_comments, comment_table=comment_table,
                                   save_policy=save_policy, target_model=plc_model, reuse_constraints=reuse_constraints))
        raw, report = result.data, result.report
        program_name = result.saved_object_name(model.get("program"))
    else:
        raw = imported
        report = {"operation": "import", "gxw_sha256": hashlib.sha256(raw).hexdigest(),
                  "modified_objects": [], "metadata_changes": []}
    context = read_project_context(raw, program_name,
                                   target_model=plc_model if imported is None else None)
    graph = context.object_model()
    original = None
    if imported is None and model is not None:
        original = read_project_context(baseline, model.get('program'),
                                        target_model=plc_model)
    checked_source = source_checks(context, lint_before=original.program if original else None,
                                   lint_edit=original is not None)
    if original is not None:
        from gxw.fbd_validation import inspect_graph, require_graph_checks
        from gxw.fbd_lint import require_lint
        prior = source_checks(original, semantic=inspect_graph(original.program, original.sources))
        require_graph_checks(prior['findings'], checked_source['findings'],
                             save_policy=save_policy)
        require_lint(checked_source['fbd_lint'], save_policy=save_policy)
    if authoring is not None and authoring['operation'] == 'create_st_fb':
        from gxw.fbd_lint import definition_advisory
        advisory = definition_advisory(report['definition_after'])
        if advisory:
            checked_source['fbd_lint']['findings'].append(advisory)
            checked_source['fbd_lint']['edited_definitions'].append(advisory['definition'])
    by_source = {check['source']: check['fbd_lint'] for check in report.get('source_checks', ())
                 if isinstance(check, dict) and 'fbd_lint' in check}
    if context.program.logical_name in by_source:
        checked_source['fbd_lint'] = by_source[context.program.logical_name]
    report = {**report, 'fbd_lint': checked_source['fbd_lint']}
    if reuse_constraints:
        report['fbd_reuse'] = require_fbd_reuse(context.program, context.sources, reuse_constraints)
    files = {"gxw": ("program.gxw", raw), "fbd": ("fbd.json", json_bytes(graph)),
             "svg": ("fbd.svg", context.svg().encode("utf-8")),
             "write_report": ("write_report.json", json_bytes(report))}
    if authoring is not None:
        files['definition'] = ('definition.json', json_bytes(report['definition_after']))
    messages = ["工程结构和源码检查结果已保留；GX Works2 编译尚未执行。"]
    if imported is not None:
        messages.append("导入文件的 CPU 设置保持原样，尚未校验与工作台机型一致。")
    if source_ladder is not None:
        files["source_ladder"] = ("source_ladder.json", json_bytes(source_ladder))
        messages.append("原梯形图及注释保存在 source_ladder.json；未生成尚未验证的 GXW 注释记录。")
    if isinstance(model, dict) and 'networks' in model:
        files['source_fbd'] = ('source_fbd.json', json_bytes(model))
        messages.append('接口和图形由当前源码生成；原始参数保存在 source_fbd.json。')
    validate_candidate({key: value[1] for key, value in files.items()}, target_model=plc_model)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    artifacts = {}
    for key, (name, data) in files.items():
        (output / name).write_bytes(data)
        artifacts[key] = {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
    from gxw.fbd_lint import blocking_findings
    source_errors = (any(row.get('severity') == 'error' for row in checked_source['findings'])
                     or bool(blocking_findings(checked_source['fbd_lint'])))
    source_gaps = checked_source['status'] == 'unverified'
    status = 'draft_saved' if source_errors and save_policy == 'draft' else (
        'failed' if source_errors else 'unverified' if source_gaps else 'validated')
    metadata = {"target_mode": "fbd", "plc_model": plc_model, "program_name": context.program.logical_name,
                "summary": summary, "validation": {"status": status, "messages": messages,
                "gx_compile": "not_run", "object_issues": graph["issues"],
                'native_save': report.get('validation', {}).get('native_save', 'not_run'),
                'native_source_save_required': False,
                'native_save_requested': native_save,
                'write_backend': report.get('write_backend', 'offline' if imported is not None else 'native'),
                'compile_state': report.get('compile_state', 'unverified')}}
    if 'invalidated_results' in report:
        metadata['validation']['invalidated_results'] = copy.deepcopy(report['invalidated_results'])
    metadata['validation']['save_policy'] = save_policy
    metadata['validation']['source_checks'] = checked_source
    metadata['validation']['fbd_lint'] = checked_source['fbd_lint']
    if 'fbd_reuse' in report:
        metadata['validation']['fbd_reuse'] = report['fbd_reuse']
    if by_source:
        metadata['validation']['fbd_lint_by_source'] = by_source
    if save_policy == 'draft' and (checked_source['findings'] or source_errors):
        metadata['validation']['status'] = 'draft_saved'
        messages[:] = ['工程草稿已离线保存并回读；源码检查结果保留，编译尚未执行。']
    if compile_save:
        metadata['validation'].update(report['validation'])
        metadata['native_compilation'] = {'build':report['native_validation'],'cold_reopen':report['cold_validation']}
        messages[:] = ['当前源码已原生编译、完整检查并保存；独立冷重开后的保存代码与重新编译一致。运行验证尚未执行。']
        if report['validation'].get('gui_configuration') != 'matched':
            metadata['validation']['status'] = 'unverified'
            messages.append('GUI 自动分配配置尚未完整验证；已验证的编译、源码检查和保存代码记录分别保留，不能视为可见原生会话通过。')
    if library_source is not None:
        metadata['library_import'] = copy.deepcopy(report['library_import'])
        for definition in metadata['library_import']['definitions']:
            definition.pop('source_text', None)
        metadata['validation']['library_definitions'] = report['validation']['library_definitions']
        metadata['validation']['library_source_text'] = report['validation']['source_text']
        metadata['validation']['initial_value_semantics'] = report['validation']['initial_value_semantics']
        metadata['validation']['native_initial_value_changes'] = report.get('native_initial_value_changes', [])
        messages.append('已通过原生库格式导入定义、结构和库全局表；来源工程的调用者和项目全局声明未导入。')
        if report.get('native_initial_value_changes'):
            messages.append('原生导入改变了声明表中的初始值字段，差异已保留；源码文本一致不表示初值运行语义已验证。')
    if authoring is not None:
        metadata['definition'] = {'name': report['definition_after']['name'], 'kind': report['definition_after']['kind']}
        metadata['validation']['definition_readback'] = 'matched'
        metadata['validation']['source_checks'] = report.get('source_checks', [])
        messages.append('项目定义及实现已保存并回读，编译和运行验证分别执行。')
    if pou_kind == 'program':
        metadata['validation']['native_program_registration'] = 'passed'
        metadata['validation']['program_scope'] = {'resource': resource, 'task': task, 'scope_mode': scope_mode}
    from plc.maintainability import review_maintainability
    metadata["maintainability_review"] = review_maintainability(graph, target_mode="fbd")
    return {"target_mode": "fbd", "plc_model": plc_model, "staging_dir": str(output),
            "artifacts": artifacts, "metadata": metadata}


def graph_diff(before, after):
    def projection(model):
        if model is None:
            return {"nodes": [], "wires": [], "labels": {}, "cpu": None}
        return {"nodes": [{k: v for k, v in n.items() if k not in ("id", "source_offset")} for n in model["nodes"]],
                "wires": [{k: v for k, v in w.items() if k != "source_offset"} for w in model["wires"]],
                "labels": model["labels"], "program": model["program"], "cpu": model.get('cpu'),
                "unknown_record_count": model["unknown_record_count"]}
    a, b = projection(before), projection(after)
    text = "".join(unified_diff(json_bytes(a).decode().splitlines(True), json_bytes(b).decode().splitlines(True),
                                fromfile="base/fbd", tofile="candidate/fbd"))
    return {"kind": "fbd", "has_changes": a != b, "unified_diff": text,
            "before_object_count": len(a["nodes"]), "after_object_count": len(b["nodes"]),
            "before_wire_count": len(a["wires"]), "after_wire_count": len(b["wires"]),
            "declarations_changed": a["labels"] != b["labels"]}


def prepare_topology_candidate(output, topology, *, baseline, plc_model, program_name=None,
                               summary="FBD 语义连接候选", native_save=False):
    """Internal additive adapter into the existing candidate/save transaction.

    No Web/MCP protocol extension or implicit type/Program creation is involved.
    Caller authorization for native_save remains the existing operation boundary.
    """
    from gxw.topology import assemble_topology, verify_topology
    from application.engineering_acceptance import acceptance_record
    context = read_project_context(baseline, program_name)
    model, receipt = assemble_topology(context, topology, plc_model=plc_model)
    payload = prepare_candidate(output, model=model, baseline=baseline, plc_model=plc_model,
                                summary=summary, native_save=native_save)
    raw = (Path(output) / payload["artifacts"]["gxw"]["path"]).read_bytes()
    saved = read_project_context(raw, payload["metadata"]["program_name"])
    receipt["cold_read"] = verify_topology(saved.program, model, topology["connections"])
    payload["metadata"]["topology_receipt"] = receipt
    payload["metadata"]["engineering_acceptance"] = acceptance_record(
        cpu=context.sources.cpu, source=context.program.logical_name,
        results={"identity_interface": {"status": "passed", "evidence": receipt["binding"]},
                 "save_cold_read": {"status": "passed", "evidence": receipt["cold_read"]}})
    return payload


def build_fbd_generation_context(request, *, plc_model, confirmed_spec=None, catalog,
                                 previous=None, model_profile=None, catalog_scope=None,
                                 templates=None, device_comments=None, comment_tables=None,
                                 images=(), image_count=None, source_baseline=None,
                                 instances_model=None, task_type=None):
    """Expose one request-scoped, dependency-closed and compiler-measured FBD request.

    `fbd_context.compose_fbd_context` owns the engineering facts, the catalog
    selection and the budget, so the API and MCP entries cannot drift apart.  The
    returned `wire_messages` are exactly what the budget was measured on; callers
    send those messages instead of re-serializing the payload.
    """
    from application.capability_context import augment_generation_knowledge
    from application.fbd_context import compose_fbd_context, handoff_entry, source_program_context
    from application.generation_support import public_generation_specification, public_generation_value
    from application.model_api import bound_provider_profile
    from knowledge.evidence import context_manifest
    from plc.specification.provenance import handoff_snapshot

    requirement = public_generation_value(str(request or ""))
    specification = public_generation_specification(confirmed_spec)
    # The external MCP client's window is unknown. Only Web callers supply
    # their actual provider profile; transport paging has its own fixed cap.
    profile = copy.deepcopy(model_profile) if isinstance(model_profile, dict) else {}
    from knowledge.mode import is_references_only
    from shared.model_context import technical_context_units, technical_knowledge_coverage
    from application.generation_support import _build_knowledge_query
    source = source_program_context(source_baseline, selected_program=catalog.get('program'), request=requirement,
                                    templates=templates or ()) if source_baseline is not None else None
    query = _build_knowledge_query(requirement, previous,
        (source or {}).get('st_sources'), (source or {}).get('fbd_callers'))
    if is_references_only():
        from knowledge.manual_locator import manual_reference_context
        base_knowledge = manual_reference_context(query, plc_model=plc_model, language='fbd', top_k=3)
    else:
        from knowledge.retriever import build_knowledge_context
        from knowledge.structured_facts import generation_aspects
        base_knowledge = build_knowledge_context(query, plc_model=plc_model,
            task_type='edit' if previous is not None else 'generate', language='fbd', top_k=3,
            aspects=generation_aspects(query, language='fbd'))
    knowledge = augment_generation_knowledge(requirement, base_knowledge, plc_model=plc_model, target_mode="fbd",
        confirmed_spec=specification, catalog=catalog)
    manifest = context_manifest(knowledge, stage="generate" if previous is None else "edit")
    handoff = handoff_snapshot(specification, evidence=manifest, stage=manifest["stage"])
    if "capability_discovery" in manifest:
        handoff["capability_discovery"] = copy.deepcopy(manifest["capability_discovery"])
    origins = {}
    knowledge_units = technical_context_units(knowledge, origins=origins)
    composed = compose_fbd_context(request=requirement, plc_model=plc_model,
        confirmed_spec=confirmed_spec, catalog=catalog, previous=previous,
        instances_model=instances_model, model_profile=profile,
        catalog_scope=catalog_scope, templates=templates, device_comments=device_comments,
        comment_tables=comment_tables, knowledge_units=knowledge_units,
        knowledge_coverage=technical_knowledge_coverage(knowledge),
        discovery=manifest.get("capability_discovery"),
        manual_references=manifest.get("manual_references"),
        image_count=len(images or ()) if image_count is None else int(image_count or 0),
        source_baseline=source_baseline, source_context=source,
        task_type=task_type or ("edit" if previous is not None else "generate"))
    receipt = handoff_entry(composed)
    handoff.update(receipt)
    return {"generation_instructions": composed.instructions,
            "generation_input": composed.payload,
            "_fact_origins": origins,
            "generation_handoff": handoff, "context_receipt": receipt,
            "wire_messages": composed.wire_messages}


def prepare_generated_graph(model, source_context, *, reuse_constraints=None):
    """Validate and describe the graph before a generated source is delivered."""
    prepared = prepare_object_project(model, baseline=source_context.raw,
                                      target_model=source_context.sources.target_model)
    program = prepared.programs[source_context.program.logical_name]
    declarations = {**source_context.declarations, **prepared.declarations}
    from gxw.fbd_validation import inspect_graph
    sources = source_context.sources.with_declarations(declarations)
    semantic = inspect_graph(program, sources, include_quality=True)
    from gxw.fbd_lint import quality_receipt
    receipt = quality_receipt(semantic['fbd_lint'], before=source_context.program, after=program)
    if reuse_constraints:
        receipt['reuse'] = require_fbd_reuse(program, sources, reuse_constraints)
    return receipt


def generate_candidate(output, snapshot, images, ctx):
    """Ask the existing provider for the supported object contract, then validate it."""
    from application.model_api import _request_model, _user_message_with_images
    from model_runtime.responses import ResponseContract
    project = snapshot["project"]
    baseline = base64.b64decode(snapshot["fbd_baseline"]) if snapshot.get("fbd_baseline") else None
    source_context = _target_context(baseline, project.get('plc_model', 'FX3U'), snapshot.get('fbd_program'))
    previous = source_context.object_model() if baseline is not None else None
    from gxw.editor import editor_catalog
    from gxw.offline_project import read_offline_project
    from application.model_api import bound_provider_profile
    comments, tables, _ = read_offline_project(source_context.raw).comments()
    catalog = editor_catalog(source_context)
    generation = build_fbd_generation_context(snapshot.get("text", ""),
        plc_model=project.get("plc_model", "FX3U"), confirmed_spec=project.get("confirmed_spec"),
        catalog=catalog, previous=catalog.get('parameter_model'),
        instances_model=previous,
        model_profile=bound_provider_profile(), catalog_scope=snapshot.get('catalog_scope'),
        templates=snapshot.get('catalog_templates'), device_comments=comments, comment_tables=tables,
        images=images or (), source_baseline=baseline)
    ctx.emit("progress", {"message": "正在生成 FBD 对象、连线及声明"})
    messages = list(generation["wire_messages"])
    messages[-1] = _user_message_with_images(messages[-1]["content"], images)
    response = _request_model(messages,
        model_name=snapshot.get("model", {}).get("model"), effort=None, stream=True,
        on_reasoning_chunk=lambda t: ctx.emit("reasoning", {"text": t}),
        on_content_chunk=lambda t: ctx.emit("content", {"text": t}),
        response_contract=ResponseContract("fbd", "json", human_paths=("summary", "unsupported")))
    text = response.message.content.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    answer = json.loads(text)
    if isinstance(answer, dict) and set(answer) == {'unsupported'} and isinstance(answer['unsupported'], str):
        raise FBDValidationError('当前 FBD 生成能力存在缺口：' + answer['unsupported'])
    if isinstance(answer, dict) and 'arguments' in answer:
        # A joint source transaction belongs to the shared existing-version path;
        # this entry builds a new graph and has no saved source to join.
        raise FBDValidationError(
            '新建 FBD 图形只能返回 {"summary","model"}；既有多源码事务请使用已保存版本入口。')
    if (not isinstance(answer, dict) or not {'summary', 'model'} <= set(answer)
            or set(answer) - {'summary', 'model', 'device_comments', 'comment_table'}
            or not isinstance(answer['summary'], str)):
        raise ValueError("FBD generation did not produce a supported object candidate")
    ctx.checkpoint()
    if baseline is None:
        from application.gxw_delivery import fallback
        quality = prepare_generated_graph(answer['model'], source_context)
        result = fallback(output, 'fbd', project['plc_model'],
            {key: answer[key] for key in ('model', 'device_comments', 'comment_table') if key in answer}, None)
        result['metadata']['summary'] = answer['summary']
        result['metadata']['validation']['fbd_lint'] = quality
        result['metadata']['generation_handoff'] = generation['generation_handoff']
        return result
    result = prepare_candidate(output, model=answer["model"], baseline=source_context.raw,
                               summary=answer["summary"], plc_model=project.get("plc_model", "FX3U"),
                               native_save=snapshot.get('native_save') is True,
                               device_comments=answer.get('device_comments'), comment_table=answer.get('comment_table'))
    result["metadata"]["generation_handoff"] = generation["generation_handoff"]
    candidate_graph = read_json(Path(output) / 'fbd.json')
    attach_plan_check(result['metadata']['validation'], project.get('confirmed_spec'),
                      {candidate_graph.get('program'): candidate_graph})
    return result


class FBDService:
    def __init__(self, workbench):
        self.workbench = workbench
        # One bounded, private artifact. It is reusable only for the exact
        # source/model/policy that produced the already checked preview.
        self._prepared_preview = None

    def _preview_result(self, project_id, version_id, baseline, model, native_save, *, create=False,
                        save_policy='checked', target_model=None):
        model_key = json.dumps(model, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        key = (project_id, version_id, baseline, model_key, native_save, save_policy, target_model)
        cached = self._prepared_preview
        if cached is not None and time.monotonic() < cached['expires'] and cached['key'] == key:
            return copy.deepcopy(cached['result'])
        if not create:
            return None
        result = _write_candidate(model, baseline=baseline, native_save=native_save, save_policy=save_policy,
                                  target_model=target_model)
        # Baseline and output are immutable bytes; the model/report need their
        # own copies so caller edits cannot change this artifact's binding.
        self._prepared_preview = (dict(key=copy.deepcopy(key), result=copy.deepcopy(result),
            expires=time.monotonic() + 300) if len(baseline or b'') + len(result.data) <= 64 * 1024 * 1024 else None)
        return result

    def _context(self, project_id, version_id=None, program_name=None):
        wb = self.workbench
        project = wb.projects.raw_project(project_id)
        if version_id:
            version = wb.projects.raw_version(project_id, version_id)
            if 'gxw' not in (version.get('artifacts') or {}):
                raise FBDValidationError('所选版本没有 GXW 工程。')
            raw = wb.projects.artifact(project_id, version_id, 'gxw').read_bytes()
            if program_name is None and version.get('target_mode')=='fbd':
                program_name=version.get('program_name') or wb.projects.program(project_id,version_id)['program']
            if program_name is None:
                from gxw.offline_project import read_offline_project
                candidates=[row['source_name'] for row in read_offline_project(raw).sources() if row['language']=='fbd']
                if len(candidates)!=1:
                    raise FBDValidationError('请选择工程中的一个 FBD 源码对象。')
                program_name=candidates[0]
        else:
            if project.get('active_version_id'):
                raise ConflictError('Select the current base version before editing an FBD draft')
            raw = None
        return _target_context(raw, project.get('plc_model', 'FX3U'), program_name)

    def catalog(self, project_id=None, version_id=None, program=None):
        from gxw.editor import editor_catalog
        wb = self.workbench
        with wb.lock.thread_lock if wb.lock else nullcontext():
            if project_id is None:
                if version_id is not None or program is not None:
                    raise FBDValidationError('Project is required when selecting a saved FBD source')
                return editor_catalog()
            return editor_catalog(self._context(project_id, version_id, program))

    def editor(self, project_id, model=None, command=None, version_id=None, program=None):
        from gxw.editor import edit_draft, presentation
        from gxw.models import GXWFormatError
        wb = self.workbench
        with wb.lock.thread_lock if wb.lock else nullcontext():
            try:
                if program is not None and model is not None and model.get('program') != program:
                    raise FBDValidationError('所选 POU 与草稿的源码对象不一致。')
                context = self._context(project_id, version_id, program or (model or {}).get('program'))
                model = model if model is not None else context.object_model() if version_id else context.empty_model()
                templates = context.catalog(declaration_edits=model.get('declaration_edits'))
                result = edit_draft(model, command, templates=templates, context=context)
                templates = context.catalog(declaration_edits=result['model'].get('declaration_edits'))
                result['presentation'] = presentation(result['model'], templates=templates, context=context)
                result['catalog'] = templates
                result['programs'] = list(context.fbd_programs)
                result['task_scopes'] = context.task_scopes()
                result['source_svg'] = context.svg()
                return result
            except GXWProtectionError:
                raise
            except (GXWFormatError, KeyError, TypeError) as error:
                raise FBDValidationError(str(error)) from error

    def preview(self, project_id, model, version_id=None, *, save_policy='checked'):
        """Validate/render the current draft without saving a proposal or version."""
        from gxw.models import GXWFormatError
        wb = self.workbench
        with wb.lock.thread_lock if wb.lock else nullcontext():
            try:
                original = self._context(project_id, version_id, model.get('program'))
                target_model = original.sources.target_model
                version = wb.projects.raw_version(project_id, version_id) if version_id else None
                result = self._preview_result(project_id, version_id, original.raw, model,
                    version_requires_native_save(version), create=True, save_policy=save_policy, target_model=target_model)
                context = read_project_context(result.data, result.saved_object_name(model.get('program')),
                                               target_model=target_model)
                checked = source_checks(context, lint_before=original.program, lint_edit=True)
                return {"model_sha256": canonical_hash(model),
                        "gxw_sha256": hashlib.sha256(result.data).hexdigest(),
                        "svg": context.svg(), "model": context.object_model(),
                        "gx_compile": "not_run", 'save_policy': save_policy,
                        'source_checks': checked, 'fbd_lint': checked['fbd_lint']}
            except GXWProtectionError:
                self._prepared_preview = None
                raise
            except GXWFormatError as error:
                self._prepared_preview = None
                failure = FBDValidationError(str(error))
                if hasattr(error, 'findings'):
                    failure.findings = error.findings
                raise failure from error
            except Exception:
                self._prepared_preview = None
                raise

    def propose(self, command):
        from gxw.models import GXWFormatError
        try:
            return self._propose(command)
        except GXWProtectionError:
            raise
        except GXWFormatError as error:
            failure = FBDValidationError(str(error))
            if hasattr(error, 'findings'):
                failure.findings = error.findings
            raise failure from error

    def _propose(self, command):
        wb = self.workbench
        wb.writable()
        record_id(command["request_id"])
        digest = canonical_hash(command)
        key = hashlib.sha256(command["request_id"].encode()).hexdigest()
        saved_path = wb.state_dir / "fbd_commands" / (key + ".json")
        with wb.lock.thread_lock:
            if saved_path.exists():
                saved = read_json(saved_path)
                if saved["command_hash"] != digest:
                    raise ConflictError("Request ID is already bound to another FBD command")
                return wb.proposals.get(saved["proposal_id"])
            project_id = command["project_id"]
            project = wb.projects.raw_project(project_id)
            base_id = command.get("version_id")
            if base_id is None and project.get("active_version_id") is not None:
                raise ConflictError("Select the current base version before creating an FBD candidate")
            version = wb.projects.raw_version(project_id, base_id) if base_id else None
            baseline = None
            if version and 'gxw' in (version.get('artifacts') or {}):
                baseline = wb.projects.artifact(project_id, base_id, "gxw").read_bytes()
            operation = command["operation"]
            if operation not in ('edit', 'generate') and command.get('reuse_constraints') is not None:
                raise ValueError('reuse_constraints 只用于 FBD 主图生成或编辑。')
            save_policy = command.get('save_policy', 'checked')
            if save_policy not in ('draft', 'checked'):
                raise ValueError('save_policy must be draft or checked')
            from gxw.offline_authoring import EXISTING_DEFINITION_OPERATIONS
            if operation in EXISTING_DEFINITION_OPERATIONS and version and 'gxw' in (version.get('artifacts') or {}):
                from .gxw_files import definition_candidate
                context = wb.projects.tool_context(project_id, base_id)
                response = definition_candidate(context, authoring_command(command),
                    device_comments=command.get('device_comments'), comment_table=command.get('comment_table'),
                    save_policy=save_policy)
                proposal = wb.proposal_workflow.pending_proposal(response['pending_action'], 'fbd_' + key,
                    base_version_id=base_id, direct_request=True)
                atomic_json(saved_path, {'command_hash': digest, 'proposal_id': proposal['id']})
                return proposal
            if command.get('native_save') is not None and (operation not in ('import', 'edit', 'generate')
                    or type(command['native_save']) is not bool):
                raise ValueError('native_save 只用于导入记录或当前编辑/生成候选的显式原生保存。')
            if operation not in ('create_fb', 'create_program', *AUTHORING_OPERATIONS) and command.get('source_name') is not None:
                raise ValueError('source_name 只用于新建 FBD POU。')
            if operation != 'import_library' and command.get('library_name') is not None:
                raise ValueError('library_name 只用于导入用户库。')
            if operation != 'create_program' and any(command.get(key) is not None for key in ('resource', 'task', 'scope_mode')):
                raise ValueError('资源和任务选择只用于新建普通 FBD Program。')
            if operation not in AUTHORING_OPERATIONS and any(command.get(key) is not None for key in ('members', 'declarations', 'st_text', 'options','return_type')):
                raise ValueError('members、declarations、st_text 和 options 只用于编写项目定义或配置。')
            args = {"plc_model": project.get("plc_model", "FX3U"), 'save_policy': save_policy}
            if operation in AUTHORING_OPERATIONS:
                if baseline is None and (operation != 'create_st_fb' or version):
                    raise ValueError('编写项目定义需要已保存的 FBD 基础版本。')
                args.update(baseline=baseline, create_new=baseline is None, authoring=authoring_command(command),
                            program_name=(version or {}).get('program_name'),
                            summary='编写项目定义：' + command['source_name'])
            elif operation == 'compile':
                if baseline is None or any(command.get(key) is not None for key in ('model','data_base64','program')):
                    raise ValueError('编译保存需要当前 FBD 基础版本，不接受源码修改。')
                args.update(baseline=baseline,compile_save=True,program_name=version.get('program_name'),summary='原生编译保存 FBD 工程')
            elif operation == "import":
                args.update(imported=decode_candidate_upload(command.get("data_base64", "")),
                            program_name=command.get("program"), summary="导入 GXW 工程中的结构化梯形图/FBD",
                            native_save=command.get('native_save') is True)
            elif operation == 'import_library':
                if baseline is None or not isinstance(command.get('library_name'), str):
                    raise ValueError('库导入需要已保存的 FBD 基础版本和 library_name。')
                if any(command.get(key) is not None for key in ('model', 'program', 'source_name')):
                    raise ValueError('库导入只接受来源 GXW、库名和基础版本。')
                args.update(baseline=baseline, library_source=decode_candidate_upload(command.get('data_base64')),
                            library_name=command['library_name'], program_name=version.get('program_name'),
                            summary='导入用户库：' + command['library_name'])
            elif operation == "convert":
                from gxw.ladder_lowering import ladder_to_object_model
                if not version or version["target_mode"] != "ladder":
                    raise ValueError("Select a ladder version for FBD conversion")
                source = wb.projects.program(project_id, base_id)
                converted = ladder_to_object_model(source)
                converted['program'] = _target_context(None, project.get('plc_model', 'FX3U')).program.logical_name
                args.update(model=converted, source_ladder=source,
                            summary="将现有梯形图转换为 GXW 结构化梯形图")
            elif operation == "edit":
                if not baseline:
                    raise ValueError("FBD editing requires an existing GXW version")
                if not isinstance(command.get('model'),dict):
                    raise FBDValidationError('FBD editing requires its selected source model')
                self._context(project_id,base_id,command['model'].get('program'))
                args.update(model=command.get("model"), baseline=baseline, summary="修改 FBD 对象、连接或声明",
                            native_save=command.get('native_save') is True,
                            device_comments=command.get('device_comments'), comment_table=command.get('comment_table'),
                            reuse_constraints=command.get('reuse_constraints'))
            elif operation in ('create_fb', 'create_program'):
                if baseline is None or not isinstance(command.get('source_name'), str):
                    raise ValueError('新建 FBD POU 需要已有 FBD 基础版本和 source_name。')
                if any(command.get(key) is not None for key in ('model', 'data_base64', 'program')):
                    raise ValueError('新建 FBD POU 只接受名称、目标任务和基础版本。')
                args.update(baseline=baseline, source_name=command['source_name'],
                            summary=('新建 FBD Program：' if operation == 'create_program' else '新建 FBD FB：') + command['source_name'])
                if operation == 'create_program':
                    args.update(pou_kind='program', **{key: command.get(key) for key in ('resource', 'task', 'scope_mode')})
            elif operation == "generate":
                if version is not None:
                    raise ValueError("Use edit or convert when a base version is selected")
                args.update(model=command.get("model"), summary="直接生成 GXW 结构化梯形图/FBD",
                            native_save=command.get('native_save') is True, reuse_constraints=command.get('reuse_constraints'))
            else:
                raise ValueError("Unsupported FBD operation")
            wb.state_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=wb.state_dir, prefix="fbd-") as directory:
                if operation in ('edit', 'generate') and not (command.get('device_comments') or args.get('reuse_constraints')):
                    source = baseline if baseline is not None else _target_baseline(None, args['plc_model'])
                    prepared = self._preview_result(project_id, base_id, source, command.get('model'),
                                                    args.get('native_save') is True, save_policy=save_policy,
                                                    target_model=args['plc_model'])
                    if prepared is not None:
                        args['_prepared_result'] = prepared
                payload = prepare_candidate(directory, **args)
                if args.get('model') is not None:
                    candidate_graph = read_json(Path(directory) / 'fbd.json')
                    attach_plan_check(payload['metadata']['validation'], project.get('confirmed_spec'),
                                      {candidate_graph.get('program'): candidate_graph})
                payload["_confirmed_spec"] = copy.deepcopy(project.get("confirmed_spec"))
                payload = wb._with_candidate_diff(project_id, base_id, payload)
                proposal = wb.proposals.create("accept_local", project_id, payload,
                    public_summary={"summary": payload["metadata"]["summary"],
                                    "validation": payload["metadata"]["validation"],
                                    "diff": wb._diff_summary(payload["_preview_diff"])},
                    base_version_id=base_id, request_id="fbd_" + key)
            proposal = wb._save_local_proposal(proposal)
            atomic_json(saved_path, {"command_hash": digest, "proposal_id": proposal["id"]})
            return proposal
