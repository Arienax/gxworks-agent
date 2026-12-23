# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Local Agent tools for semantic diffs against a bound active program."""
from __future__ import annotations

from agent_runtime.tool_errors import ToolPreconditionError
from agent_runtime.tool_registry import ToolDefinition


def _local_editor(context):
    if not context.allow_live_editor:
        raise ToolPreconditionError('PERMISSION_DENIED', '活动编辑器工具需要 MCP --mode local。')


def _gx2_target(context, session_id):
    _local_editor(context)
    if context.inspection is None:
        raise ToolPreconditionError('INSPECTION_UNAVAILABLE', '当前主机未提供 GX Works2 会话发现。')
    return context.inspection.live_gxworks2_session(session_id)


def _complete_read(data):
    from application.read_delivery import MAX_READ_BYTES, MAX_READ_TOKENS, serialized_size

    size = serialized_size(data)
    if size['utf8_bytes'] > MAX_READ_BYTES or size['estimated_tokens'] > MAX_READ_TOKENS:
        raise ToolPreconditionError('READ_OBJECT_TOO_LARGE', '完整活动程序超出工具读取上限。请选择更小的活动程序。')
    return data


def _read_ladder(context, arguments):
    from gxworks2.api import read_live_ladder
    from gxworks2.live_ladder import LiveLadderDiffError

    target = _gx2_target(context, arguments['session_id'])
    try:
        return _complete_read(read_live_ladder(target, project_path=arguments['project_path'],
                                                program_name=arguments['program_name']))
    except LiveLadderDiffError as error:
        details = {'outcome': error.outcome}
        if error.work_directory:
            details['work_directory'] = error.work_directory
        raise ToolPreconditionError(error.code, str(error)[:500], details=details) from error


def _edit_ladder(context, arguments):
    from gxworks2.api import apply_live_ladder_diff
    from gxworks2.live_ladder import LiveLadderDiffError

    target = _gx2_target(context, arguments['session_id'])
    try:
        result = apply_live_ladder_diff(target, project_path=arguments['project_path'],
                                        program_name=arguments['program_name'], edits=arguments['edits'],
                                        **({'write_mode': arguments['write_mode']} if 'write_mode' in arguments else {}))
    except LiveLadderDiffError as error:
        readback = {'unknown': 'unavailable', 'original_observed': 'original_observed',
                    'different_content_observed': 'different_content_observed'}.get(error.outcome)
        details = {'outcome': error.outcome}
        if error.work_directory:
            details['work_directory'] = error.work_directory
        if readback is not None:
            details.update(write_scope='active_program_csv',
                           readback={'source': 'independent_csv_export', 'status': readback})
        details.update(error.receipt)
        raise ToolPreconditionError(error.code, str(error)[:500], details=details) from error
    receipt = {key: result.get(key) for key in ('status', 'submitted', 'verified')}
    if receipt['status'] == 'applied' and receipt['submitted'] is True and receipt['verified'] is True:
        receipt.update(write_scope='active_program_csv',
                       readback={'source': 'independent_csv_export', 'status': 'matched'})
    elif receipt['status'] == 'unchanged' and receipt['submitted'] is False and receipt['verified'] is True:
        receipt.update(write_scope='none', readback={'status': 'not_required'})
    else:
        raise ToolPreconditionError('GX2_LADDER_UNCONFIRMED', '无法确认活动梯形图编辑回执。')
    fields = ('write_scope', 'readback', 'software_version', 'version_support_tier', 'atomic_undo', 'clipboard_status',
              'elapsed_ms', 'completed_phases', 'pending_phase', 'current_state', 'last_verified_block',
              'csv_exports', 'csv_imports', 'donor_pid', 'donor_exited', 'donor_exit')
    return {**receipt, 'project_saved': False,
            **{key: result[key] for key in fields if key in result},
            **({'work_directory': result['work_directory']} if result.get('work_directory') else {}),
            **({'import_diagnostic': result['import_diagnostic'][:500]} if 'import_diagnostic' in result else {})}


def _read_gx2_st(context, arguments):
    from gxworks2.engineering_errors import NativeEngineeringDriverError
    from gxworks2.live_st import page_st_source, read_st_source

    target = _gx2_target(context, arguments['session_id'])
    try:
        result = read_st_source(target.process_id, arguments['project_path'], arguments['cpu'], arguments['owner'],
                                kind=arguments.get('kind', 'program'), target_session=target)
    except NativeEngineeringDriverError as error:
        raise ToolPreconditionError(error.observation.get('code', 'GX2_ST_READ_UNAVAILABLE'),
                                    str(error)[:500]) from error
    if result.get('status') != 'read' or not isinstance(result.get('source'), str):
        raise ToolPreconditionError('GX2_ST_READ_UNAVAILABLE', '无法确认 GX Works2 活动 ST 正文。')
    return page_st_source(result, start_line=arguments.get('start_line'), max_lines=arguments.get('max_lines'))


def _edit_gx2_st(context, arguments):
    from gxworks2.api import edit_st_selection
    from gxworks2.engineering_errors import NativeEngineeringDriverError

    target = _gx2_target(context, arguments['session_id'])
    try:
        result = edit_st_selection(target.process_id, arguments['project_path'], arguments['cpu'], arguments['owner'],
            arguments['expected'], arguments['replacement'], prefix=arguments['prefix'], suffix=arguments['suffix'],
            kind=arguments.get('kind', 'program'), target_session=target,
            expected_sha256=arguments.get('expected_sha256'), syntax_check=arguments.get('syntax_check', False))
    except NativeEngineeringDriverError as error:
        observation = error.observation
        dispatched = observation.get('edit_dispatched') is True
        details = {key: observation[key] for key in ('status', 'write_scope', 'read_source', 'validation_scope')
                   if key in observation}
        details['edit_dispatched'] = dispatched
        code = 'GX2_ST_READBACK_UNCONFIRMED' if dispatched else observation.get('code', 'GX2_ST_EDIT_REJECTED')
        raise ToolPreconditionError(code, str(error)[:500], details=details) from error
    if result.get('status') != 'matched':
        raise ToolPreconditionError('GX2_ST_READBACK_UNCONFIRMED', '无法确认活动 ST 与预期结果一致。')
    return {key: result[key] for key in ('status', 'owner', 'owner_kind', 'write_scope', 'read_source',
                                        'save_performed', 'validation_scope', 'software_version',
                                        'version_support_tier') if key in result}


def _gx3_st(context, arguments, *, write=False):
    from application.execution import DesktopResourceLock
    from gxworks3.live import GX3LiveError, read_active_st, replace_active_st

    _local_editor(context)
    try:
        with DesktopResourceLock():
            result = replace_active_st(**arguments) if write else read_active_st(**arguments)
    except GX3LiveError as error:
        raise ToolPreconditionError(error.code, str(error)[:500],
                                    details={'edit_dispatched': error.edit_dispatched}) from error
    return result if write else _complete_read(result)


def live_editor_definitions():
    def obj(properties, *required):
        return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}

    path = {'type': 'string', 'minLength': 1, 'maxLength': 4096, 'pattern': r'[^\x00]+',
            'description': '与当前原生窗口一致的本机工程绝对路径。'}
    name = {'type': 'string', 'minLength': 1, 'maxLength': 512, 'pattern': r'[^\x00]+'}
    source = {'type': 'string', 'maxLength': 512000, 'pattern': r'[^\x00]*'}
    gx2 = {'session_id': {'type': 'string', 'pattern': '[a-f0-9]{32}',
                         'description': '在同一本地会话调用 list_gxworks2_sessions 获得的目标标识。'},
           'project_path': path}
    gx2_st = {**gx2, 'cpu': {'type': 'string', 'minLength': 1, 'maxLength': 100}, 'owner': name,
              'kind': {'enum': ['program', 'fb', 'function'], 'default': 'program'}}
    gx2_st_required = (*gx2, 'cpu', 'owner')
    ladder = {**gx2, 'program_name': name}
    instruction = obj({'op': name, 'args': {'type': 'array', 'items': name}}, 'op', 'args')
    neighbor = {**instruction, 'type': ['object', 'null']}
    step = {'type': 'integer', 'minimum': 0, 'maximum': 2147483647}
    expected_block = {**source, 'minLength': 1, 'description': '完整原生梯块列表的 Unicode TSV 文本。'}
    instruction_anchor = {'step': step, 'expected': instruction, 'before': neighbor, 'after': neighbor}
    replace_instruction = obj({**instruction_anchor, 'replacement': instruction, 'expected_block': expected_block},
                              *instruction_anchor, 'replacement')
    local_instruction = [obj({**instruction_anchor, 'operation': {'enum': [mode]},
                              'expected_block': expected_block,
                              **({'replacement': instruction} if mode == 'insert_instruction' else {})},
                             *instruction_anchor, 'operation', *(['replacement'] if mode == 'insert_instruction' else []))
                         for mode in ('insert_instruction', 'delete_instruction')]
    rung = {'type': 'array', 'minItems': 2, 'items': instruction,
            'description': '按原生指令顺序提供完整梯级，须包含条件和输出或应用指令。'}
    adjacent_rung = {**rung, 'type': ['array', 'null'], 'minItems': 1}
    rung_anchor = {'step': step, 'before': adjacent_rung, 'after': adjacent_rung}
    annotations = {'statement': {**source, 'minLength': 1},
                   'notes': {'type': 'array', 'items': {**source, 'type': ['string', 'null'], 'minLength': 1}}}
    insert_rung = obj({**rung_anchor, 'operation': {'enum': ['insert_rung']}, 'expected_block': expected_block,
                      'replacement': rung, **annotations}, *rung_anchor, 'operation', 'replacement')
    delete_rung = obj({**rung_anchor, 'operation': {'enum': ['delete_rung']}, 'expected_block': expected_block,
                      'expected': rung}, *rung_anchor, 'operation', 'expected')
    replace_rung = obj({**rung_anchor, 'operation': {'enum': ['replace_rung']}, 'expected_block': expected_block,
                       'expected': rung, 'replacement': rung, **annotations},
                      *rung_anchor, 'operation', 'expected', 'replacement')
    batch = {'type': 'array', 'minItems': 1, 'maxItems': 128}
    edits = {**batch, 'oneOf': [{**batch, 'items': replace_instruction},
                               {**batch, 'items': {'oneOf': [insert_rung, delete_rung]}},
                               {**batch, 'maxItems': 1, 'items': {'oneOf': [*local_instruction, replace_rung]}}]}
    gx3 = {'process_id': {'type': 'integer', 'minimum': 1, 'maximum': 4294967295},
           'project_path': path, 'program': name}

    yield ToolDefinition('read_live_ladder',
        '定位本地 GX Works2 离线写入的简单梯形图，读取指令、可识别梯级及其声明和注解。'
        '选择原生 session_id 和 .gxw 工程，按原始 step 及相邻指令或梯级准备修改。',
        obj(ladder, *ladder), _read_ladder)
    yield ToolDefinition('read_active_st',
        '读取本地 GX Works3 活动 ST 正文，包含尚未保存的内容，换行统一为 LF。'
        '指定 GXW3.exe PID、.gx3 路径和活动程序名。',
        obj(gx3, *gx3), _gx3_st)
    yield ToolDefinition('read_gxworks2_active_st',
        '读取本地 GX Works2 的活动 ST Unicode 正文，可用从 1 开始的 start_line 和 max_lines 分页。'
        '跨页核对 source_sha256，沿 next_start_line 读取并直接拼接 source。',
        obj({**gx2_st, 'start_line': {'type': 'integer', 'minimum': 1},
             'max_lines': {'type': 'integer', 'minimum': 1}}, *gx2_st_required), _read_gx2_st)
    yield ToolDefinition('edit_st_selection',
        '按 read_gxworks2_active_st 的 source 用唯一的 prefix、expected、suffix 锚定 GX Works2 活动 ST 选区，替换片段并回读。结果保留在编辑器中待保存。',
        obj({**gx2_st, 'prefix': source, 'expected': source, 'suffix': source, 'replacement': source,
             'expected_sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'},
             'syntax_check': {'type': 'boolean', 'default': False, 'description': '写入前检查候选正文语法。'}},
            *gx2_st_required, 'prefix', 'expected', 'suffix', 'replacement'),
        _edit_gx2_st)
    yield ToolDefinition('apply_live_ladder_diff',
        '按 read_live_ladder 的原始 step 替换受支持的指令，或增删可确定范围与步宽的完整梯级。'
        '替换批次提供原指令、替换指令和相邻指令的 op 与 args。梯级批次提供相邻完整梯级，程序首尾缺少锚点时用 null。'
        'insert_rung 的 step 指向随后梯级首条指令或 END，可附单行 statement。delete_rung 的 step 指向被删梯级首条指令。'
        '用户明确要求前台编辑时使用。auto 优先独立回读的物理局部编辑，local_block 限定局部写入，csv 使用活动程序 CSV。'
        'replace_rung 先插入回读再剪切旧块。任何物理局部写入都要求全程序已转换，且不可原子撤销。工程保留在编辑器中待保存。',
        obj({**ladder, 'edits': edits,
             'write_mode': {'enum': ['auto', 'local_block', 'csv'], 'default': 'auto'}}, *ladder, 'edits'), _edit_ladder)
    yield ToolDefinition('replace_active_st',
        '替换本地 GX Works3 活动 ST 中唯一匹配的旧片段并回读。可提供 read_active_st 的完整 source 作为 expected_source。结果保留在编辑器中待保存。',
        obj({**gx3, 'old': {**source, 'minLength': 1}, 'new': source, 'expected_source': source}, *gx3, 'old', 'new'),
        lambda context, arguments: _gx3_st(context, arguments, write=True))
