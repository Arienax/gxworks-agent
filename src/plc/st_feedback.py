# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST diagnostics shared by the source and project authoring paths."""


def gx2_array_hint(cpu):
    if str(cpu).strip().upper() in {'FX1N', 'FX1NC', 'FX1N/FX1NC'}:
        return ('FX1N 系列：GX Works2 1.635 在 FX1N 上用变量下标访问 BOOL 数组时曾报 F0160。'
                '固定下标、FOR 和 INT 数组需分别判断。可用 INT 数组存放 0/1 并显式比较，保留原地址和布尔语义。')
    return ''


def operator_hint(cpu, operator, *, unverified=False):
    """Give a form to check, without asserting CPU admission for an overload."""
    if operator == 'NOT':
        hint = 'NOT(expr) 的操作数用 BOOL 或位串，保留原表达式的作用范围。'
    elif operator == 'MOD':
        hint = '用整数表达式 dividend MOD divisor，确认两侧位宽一致且除数非零。'
    elif operator == '**':
        hint = '核对 base ** exponent 的实数底数、指数范围、精度和结果范围。'
    elif operator in {'AND', 'OR', 'XOR', '&'}:
        hint = f'核对 left {operator} right，两侧同为 BOOL 或同宽位串，掩码用对应类型的常量。'
    elif operator in {'=', '<>', '<', '<=', '>', '>='}:
        hint = f'核对 left {operator} right 的类型、符号和位宽，比较结果为 BOOL。'
    else:
        hint = f'核对 {operator} 的操作数类型、位宽和结果范围。'
    if unverified:
        hint += '请查该型号 ST 手册或用原生编译确认此形式。'
    return f'{cpu}：{hint}'


def call_hint(cpu, name):
    source, sep, dest = name.partition('_TO_')
    if sep and source and dest:
        return (f'{cpu}：核对 {name}(value) 的输入类型 {source}、目标类型 {dest} 和可表示范围，'
                '按该型号手册或原生编译确认转换形式。')
    return f'{cpu}：核对 {name} 的工程或库接口、参数顺序与返回类型。内建调用需按该型号 ST 手册或原生编译确认。'


def format_st_finding(finding, *, source='', severity=False):
    position = f"{finding['line']}:{finding['column']}" if 'line' in finding and 'column' in finding else ''
    parts = [finding.get('source_name', source), position,
             finding['code'], finding['message'], finding.get('suggested_fix')]
    if severity:
        parts.insert(0, finding['severity'])
    return ' '.join(part for part in parts if part)


def format_st_messages(report):
    messages = [f"{row['line']}:{row['column']} " + row.get('message', '已在 END_STRUCT 后补分号。')
                for row in report.get('source_corrections', ())]
    messages.extend(format_st_finding(f, severity=True) for f in report['findings'])
    return messages


def st_check_summary(report):
    """Keep actionable diagnostics separate from project internals and rule evidence."""
    summary = {key: report[key] for key in ('syntax', 'semantic') if key in report}
    if report.get('native_findings'):
        summary['native_findings'] = report['native_findings'][:32]
    for key, fields in (
            ('source_corrections', ('code', 'line', 'column', 'message')),
            ('findings', ('source_name', 'line', 'column', 'code', 'severity', 'message', 'suggested_fix'))):
        rows = report.get(key)
        if rows:
            summary[key] = [{field: row[field] for field in fields if field in row} for row in rows[:32]]
            if len(rows) > 32:
                summary[key + '_count'] = len(rows)
    return summary
