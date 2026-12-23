# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Confirmed full ST source -> ASC transport -> verified GX Works2 project."""

from __future__ import annotations

import hashlib

from gxw.models import GXWFormatError
from gxworks2.st_asc import ASCError, plan_asc

from .engineering_delivery import native_compile_summary
from .execution import DesktopResourceLock, ExecutionUnavailableError
from .fbd import json_bytes


def _diagnostics(report):
    hints = {
        'F0160': '检查目标 CPU 的软元件范围、自动分配区域以及数组下标所用的变址寄存器。错误没有指明具体地址时，先核对工程分配设置。',
        'F1028': '显式软元件地址与工程的自动分配范围冲突。核对程序和全局标签的地址，改用范围外的空闲地址，或让内部标签自动分配。',
        'C1028': '核对声明和形参。自定义函数按位置传参，FB 输出用实例成员读取。',
        'C1010': '检查运算符及 FB 输出关联选项，必要时先调用实例再读取成员。',
        'C1200': '检查报错附近的语法、分号及注释。GX Works2 ASC 使用 (* … *) 注释。',
        'C8029': '按报错位置核对实参类型。MOD 使用整数操作数，避免直接传入 WORD 或 DWORD 位串。',
        'C8030': '检查运算符两端的类型。计数加减使用 INT 或 DINT，同步核对赋值目标及关联变量，避免混用 WORD 位串。',
        'C8032': '检查 CASE 选择量及各分支的整数类型，避免直接使用 WORD 位串。',
        'C9026': '检查返回值使用 WORD 或 DWORD 是否导致生成的指令变化，按用途选择数值类型或保留位串。',
        'C9215': '直接比较字软元件时 GX2 默认按 INT 解释。按有符号值比较可先读入 INT 局部量，按位串比较请显式使用 WORD。',
        'C5054': '使用非保留名称，并同步更新该作用域内的引用。',
        'C9300': '检查同一软元件的各写入位置，必要时用局部量暂存后集中写入。',
        'C4008': '检查任务周期、触发条件和优先级。',
        'C8006': '检查当前行和上一条语句的分号、调用括号及 IF/FOR 等结构的结束符。',
    }
    for row in report.get('diagnostics', {}).get('rows', []):
        if row.get('severity') == 'Information':
            continue
        code = row.get('code') or 'ST_NATIVE'
        yield {
            'code': code,
            'source_name': row.get('data_name', ''),
            'message': row.get('message', ''),
            'severity': 'error' if row.get('severity') == 'Error' else 'warning',
            'native_severity': row.get('severity'),
            'native_row': row.get('native_row'),
            'suggested_fix': hints.get(code, '核对对应 POU、声明及 GX Works2 编译输出。'),
        }


def prepare_asc(output, cpu, candidate):
    from gxworks2.asc_import import ASCUnavailable, generate_asc_project

    from .gxw_delivery import delivery_result, fallback, installation, notify
    from .native_st import prepare_candidate

    payload = fallback(output, 'st', cpu, candidate, None)
    meta = payload['metadata']
    files = payload['artifacts']
    report = {
        'route': 'gx2_asc',
        'phase': 'asc_export',
        'asc_import': 'not_run',
        'gx_compile': 'not_run',
        'native_save': 'not_run',
        'cold_reopen': 'not_run',
    }

    def artifact(key, name, content):
        (output / name).write_bytes(content)
        files[key] = {'path': name, 'sha256': hashlib.sha256(content).hexdigest()}

    reason = None
    try:
        plan = plan_asc(candidate, cpu)
        artifact('asc', 'program.asc', plan.data)
        report.update(phase='availability', asc_export='passed')
        if installation() is None:
            raise ASCUnavailable('未找到可运行的 GX Works2，已保留 ASC、完整 ST 和声明。')
        notify('asc_import', '正在新建结构化工程并通过 GX Works2 读取 ASC')
        with DesktopResourceLock():
            raw = generate_asc_project(plan, report, notify)
        if all(
            report[stage] == 'passed'
            for stage in ('asc_import', 'gx_compile', 'native_save', 'cold_reopen')
        ):
            report['phase'] = 'projection'
            prepared = prepare_candidate(
                output, imported=raw, program_name=report['program'], plc_model=cpu, compile_status='passed'
            )
            files['st_source'] = files['st']
            files.update(prepared['artifacts'])
            meta.update(prepared['metadata'])
            meta['source_program_bindings'] = {plan.program: report['program']}
            report['phase'] = 'completed'
        else:
            artifact('rejected_gxw', 'rejected.gxw', raw)
            if report['gx_compile'] != 'failed':
                raise ASCError('原生操作缺少完整回执，未交付 GXW。')
            reason = 'GX Works2 全部编译未通过，已保留未通过的工程及诊断。'
            report['phase'] = 'compile'
    except (ASCUnavailable, ExecutionUnavailableError) as exc:
        if report.get('session', {}).get('pid'):
            report['error'] = str(exc)
        reason = str(exc)
    except (ASCError, GXWFormatError) as exc:
        reason = str(exc)
        if report['phase'] == 'asc_export':
            report['asc_export'] = 'unavailable'
        elif report['phase'] != 'availability':
            report['error'] = reason
    except Exception as exc:
        # Do not allow a coordinator to re-dispatch an uncertain GUI operation.
        if getattr(exc, 'preserve_delivery', False) or any(
            report.get(k, {}).get('pid') and not report[k].get('exited')
            for k in ('session', 'cold_session')
        ):
            exc.preserve_delivery = True
            raise
        if not report.get('session', {}).get('pid'):
            raise
        report.update(error=str(exc), observation=getattr(exc, 'observation', {}))
        reason = f'GX Works2 {report["phase"]} 未完成：{exc}'
    validation = meta['validation']
    findings = list(_diagnostics(report))
    if report.get('error'):
        phase = report['phase']
        stage = {
            'asc_import': 'asc_import',
            'compile': 'gx_compile',
            'save': 'native_save',
            'cold_reopen': 'cold_reopen',
        }.get(phase)
        if stage and report[stage] == 'not_run':
            report[stage] = 'failed' if phase == 'asc_import' else 'unverified'
        findings.append({'code': 'ST_ASC_' + phase.upper(), 'severity': 'error', 'message': reason})
    validation.update(
        {key: report[key] for key in ('asc_import', 'gx_compile', 'native_save', 'cold_reopen')}
    )
    validation.update(
        native_compile=report['gx_compile'],
        native_compile_findings=findings,
        native_phase=report['phase'],
        asc_export=report.get('asc_export', 'not_run'),
    )
    if 'counts' in report:
        counts = validation['native_counts'] = report['counts']
        validation['native_summary'] = native_compile_summary(
            errors=counts.get('Error'), warnings=counts.get('Warning'),
            check_warnings=counts.get('CheckWarning'), check_program_enabled=True,
        )
    if report['cold_reopen'] == 'passed' and report.get('task_path'):
        validation['task_path'] = list(report['task_path'])
        if report.get('execution_type'):
            validation['execution_type'] = report['execution_type']
    if reason:
        validation['native_compile_message'] = reason
        validation['native_compile_reason'] = reason
        if report.get('error') or report['gx_compile'] == 'failed':
            meta.update(activation_blocked=True, lifecycle_status='diagnostic')
            validation['status'] = 'failed'
            notify('native_compile_failed', reason)
    else:
        validation.update(status='passed', native='passed', compile_state='current', execution='not_run')
        notify('native_compile_passed', '已核对 GX Works2 导入、编译、保存和冷重开')
    if findings or reason:
        artifact(
            'native_diagnostics',
            'native_diagnostics.json',
            json_bytes({'phase': report['phase'], 'message': reason, 'findings': findings}),
        )
    artifact('native_write_report', 'native_write_report.json', json_bytes(report))
    meta['delivery'] = delivery_result('st', files, reason)
    meta['delivery']['route'] = 'gx2_asc'
    return payload


def merge_asc(metadata, prepared, artifacts):
    from plc.st_feedback import format_st_finding

    validation = metadata.setdefault('validation', {})
    old_messages = validation.get('messages', [])
    validation.update(prepared['validation'])
    messages = old_messages + validation.get('messages', [])
    if validation.get('native_summary'):
        messages.insert(0, validation['native_summary']['message'])
    if prepared['delivery'].get('reason'):
        messages.append(prepared['delivery']['reason'])
    messages.extend(format_st_finding(row, severity=True) for row in validation['native_compile_findings'])
    validation['messages'] = list(dict.fromkeys(messages))
    semantic = metadata.setdefault('semantic_validation', prepared.get('semantic_validation', {}))
    semantic['native_compile'] = validation['native_compile']
    semantic['native_findings'] = validation['native_compile_findings']
    validation['source_corrections'] = semantic.get('source_corrections', [])[:32]
    for key in (
        'delivery',
        'program_name',
        'activation_blocked',
        'lifecycle_status',
        'source_program_bindings',
    ):
        if key in prepared:
            metadata[key] = prepared[key]
    metadata['artifacts'] = artifacts
    metadata.setdefault('generation_metadata', {}).update(
        delivery=prepared['delivery'], delivery_finalized=True
    )
