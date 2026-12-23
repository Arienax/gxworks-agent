# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Build GX IEC Developer ASCII data and verify the resulting GXW independently."""

from __future__ import annotations

import re
from dataclasses import dataclass

from gxw.compiler_assignment import iec_device_address
from gxw.declarations import CLASS_CODES
from gxw.st_program import project_context_snapshot
from plc.st_frontend import parse_source
from plc.target_identity import SERIES_FX, target_series


class ASCError(ValueError):
    """Unrepresentable source or a material difference after native import."""


def _iec(cpu, row):
    device = (row.get('device') or '').upper()
    explicit = (row.get('iec_address') or '').upper()
    if device.startswith('%'):
        if explicit and explicit != device:
            raise ASCError(f'{row["name"]} 的 AT 地址与 IEC 地址冲突。')
        explicit, device = device, ''
    if explicit and not re.fullmatch(r'%(?:[IQ]X\d+|M[XW]0\.\d+)', explicit):
        raise ASCError(f'{row["name"]} 的 IEC 地址 {explicit} 无法在 ASC 中核对。')
    if not device:
        return explicit
    try:
        family = device[0]
        radix = (
            (8 if (target_series(cpu) or (None,))[0] == SERIES_FX else 16) if family in ('X', 'Y') else 10
        )
        calculated = iec_device_address(family, int(device[1:], radix))
    except ValueError as exc:
        raise ASCError(f'{row["name"]} 的软元件 {device} 无法转换成可核对的 IEC 地址。') from exc
    if explicit and explicit != calculated:
        raise ASCError(f'{row["name"]} 的 {device} 与 {explicit} 地址不一致。')
    return calculated


def _type(value):
    return re.sub(r'\s+', '', value or '').upper()


def _body(text):
    return '\n'.join(line.rstrip() for line in text.strip().splitlines())


def _labels(rows, cpu):
    return [
        (
            r['name'].upper(),
            r.get('class_name', 'VAR'),
            _type(r['data_type']),
            (r.get('initial_value') or '').strip(),
            _iec(cpu, r),
        )
        for r in rows
    ]


def _interface(kind, ret, rows, body, cpu):
    return (kind, _type(ret), _labels(rows, cpu), _body(body))


@dataclass
class ASCPlan:
    data: bytes
    cpu: str
    program: str
    task: str
    units: dict
    structures: dict
    globals: list

    def verify(self, raw):
        ctx = project_context_snapshot(raw)
        if target_series(ctx['cpu']) != target_series(self.cpu):
            raise ASCError('GXW 回读 CPU 与 ASC 目标不一致。')

        def check(label, expected, actual):
            if expected != actual:
                raise ASCError(f'ASC 回读不一致，检查 {label}。')

        pous = ctx['pous']
        check('ST 程序单元', sorted(self.units), sorted(p['name'] for p in pous))
        for p in pous:
            name = p['name']
            check(name + ' 语言', 'st', p['language'])
            actual = _interface(
                p['kind'], p.get('return_type'), p['declarations'], p.get('st_text', ''), self.cpu
            )
            for label, expected, value in zip(
                ('种类', '返回类型', '声明、初值及地址', '正文'), self.units[name], actual
            ):
                check(name + ' ' + label, expected, value)
        check(
            '结构体及成员',
            self.structures,
            {s['name']: _labels(s['members'], self.cpu) for s in ctx['structures']},
        )
        check(
            '全局声明及地址',
            sorted(self.globals),
            sorted(_labels([r for g in ctx['globals'] for r in g['declarations']], self.cpu)),
        )
        check(
            '任务登记',
            [('MAIN', self.task, 'TRUE', 'T#0ms', 31, [self.program])],
            [
                (
                    t['resource'],
                    t['task'],
                    t['event_name'],
                    t['interval'],
                    t['priority'],
                    [p['name'] for p in t['programs']],
                )
                for t in ctx['tasks']
            ],
        )
        return next(p['program'] for p in pous if p['name'] == self.program)


def _declarations(rows, cpu):
    previous = None
    for row in rows:
        kind = row.get('class_name', 'VAR')
        if kind not in CLASS_CODES or row.get('member_devices'):
            raise ASCError(f'{row["name"]} 的 {kind} 或成员地址不能无损写入 ASC。')
        if kind != previous:
            if previous:
                yield 'END_VAR'
            yield kind.replace('_CONSTANT', ' CONSTANT').replace('_RETAIN', ' RETAIN')
            previous = kind
        address = _iec(cpu, row)
        initial = row.get('initial_value') or ''
        if any(
            re.search(r'[\r\n;\x00]|\(\*|\*\)|//', field)
            for field in (row['name'], row['data_type'], initial)
        ):
            raise ASCError(f'{row["name"]} 的声明含 ASC 行分隔符或注释。')
        yield (
            '    '
            + row['name']
            + (' AT ' + address if address else '')
            + ': '
            + row['data_type']
            + (' := ' + initial if initial else '')
            + ';'
        )
    if previous:
        yield 'END_VAR'


def plan_asc(candidate, cpu):
    parsed = parse_source(candidate['source_text'], gx3=False)
    programs = [p for p in parsed.units if p.kind == 'program']
    if len(programs) != 1 or parsed.body_only or programs[0].name != candidate['program_name']:
        raise ASCError('ASC 需要一个明确的入口 PROGRAM。')
    program = programs[0]
    rows = candidate['declarations']
    globals_ = [r for r in rows if r.get('class_name', '').startswith('VAR_GLOBAL')]
    lines = ['(*SOFTCONTROL:          VERSION:7.04.01*)', '']
    structs, units = {}, {}
    for key, members in parsed.types.items():
        name = parsed.type_names[key]
        if not isinstance(members, list):
            raise ASCError(f'ASC 类型 {name} 需为 STRUCT，已保留原始类型源码。')
        fields = [d.native_row() for d in members]
        structs[name] = _labels(fields, cpu)
        lines += ['TYPE', '\t' + name + ':', '\t\tSTRUCT']
        lines += ['\t\t\t' + line.strip() for line in list(_declarations(fields, cpu))[1:-1]]
        lines += ['\t\tEND_STRUCT;', 'END_TYPE']
    for u in parsed.units:
        locals_ = (
            [r for r in rows if r not in globals_]
            if u is program
            else [d.native_row() for d in u.declarations]
        )
        if any(r.get('class_name', '').startswith('VAR_GLOBAL') for r in locals_):
            raise ASCError('请将全局标签移至全局声明表。')
        body = u.body_text.strip()
        if re.search(r'(?im)^\s*END_BODY\b|\x00', body):
            raise ASCError(f'{u.name} 正文含 ASC 保留的 END_BODY 或空字符。')
        units[u.name] = _interface(u.kind, u.return_type, locals_, body, cpu)
        lines.append(u.kind.upper() + ' ' + u.name + (': ' + u.return_type if u.return_type else ''))
        lines.extend(_declarations(locals_, cpu))
        lines += ["'ST'", 'BODY', body, 'END_BODY', 'END_' + u.kind.upper()]
    task = 'TaskScan'
    lines += ['CONFIGURATION scConfiguration', '\tRESOURCE scResource ON scResourceType']
    lines.extend('\t\t' + line for line in _declarations(globals_, cpu))
    lines += [
        '\t\tTASK',
        f'\t\t\t{task}(SINGLE:=TRUE, INTERVAL:=T#0ms, PRIORITY:=31)',
        f'\t\tPROGRAM {program.name} WITH {task}: scProgramType',
        '\tEND_RESOURCE',
        'END_CONFIGURATION',
        '',
    ]
    try:
        data = '\n'.join(lines).replace('\r\n', '\n').replace('\n', '\r\n').encode('gbk')
    except UnicodeEncodeError as exc:
        raise ASCError('ASC 需要可由工程代码页 936 表示的字符，请检查名称、注释及字符串。') from exc
    return ASCPlan(data, cpu, program.name, task, units, structs, _labels(globals_, cpu))
