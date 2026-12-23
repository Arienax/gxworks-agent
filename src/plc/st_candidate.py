# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Versioned ST generation intentions; project identities are bound by Core."""
from __future__ import annotations

from copy import deepcopy
from plc.st_frontend import MissingStructureTerminator, parse_source, STUncovered

DECLARATION_FIELDS = frozenset({'name', 'data_type', 'class_name', 'kind', 'initial_value', 'comment', 'device', 'iec_address', 'member_devices'})
UPSERT_FIELDS = DECLARATION_FIELDS | {'scope'}


def validate_shape(data):
    if not isinstance(data, dict):
        raise ValueError('ST candidate must be an object')
    if set(data) == {'st_code'}:
        if not isinstance(data['st_code'], str) or not data['st_code'].strip():
            raise ValueError('st_code must be a nonempty string')
        return data
    if set(data) != {'schema_version', 'language', 'program', 'declaration_edits', 'task_binding'}:
        raise ValueError('ST candidate v2 has unknown or missing fields')
    if type(data['schema_version']) is not int or data['schema_version'] != 2 or data['language'] != 'st':
        raise ValueError('Expected ST candidate schema_version 2')
    program = data['program']
    if not isinstance(program, dict) or set(program) != {'name', 'kind', 'body'} or program['kind'] != 'program':
        raise ValueError('ST candidate requires one ordinary Program')
    if any(not isinstance(program[k], str) or not program[k].strip() for k in ('name', 'body')):
        raise ValueError('Program name and body must be nonempty')
    edits = data['declaration_edits']
    if not isinstance(edits, dict) or set(edits) != {'upserts'} or not isinstance(edits['upserts'], list) or len(edits['upserts']) > 4096:
        raise ValueError('declaration_edits requires a bounded upserts list')
    names = set()
    for row in edits['upserts']:
        if not isinstance(row, dict) or set(row) - UPSERT_FIELDS or not {'name', 'data_type'} <= set(row):
            raise ValueError('Invalid ST declaration upsert')
        scope = row.get('scope')
        if scope is not None and (not isinstance(scope, dict) or set(scope) != {'kind', 'source'} or scope['kind'] != 'global'
                or not isinstance(scope['source'], str) or not scope['source']):
            raise ValueError('Global declaration scope requires a current global-table source')
        identity = (scope['source'] if scope else '', row['name'].upper() if isinstance(row['name'], str) else '')
        if any(not isinstance(row[k], str) or not row[k].strip() for k in ('name', 'data_type')) or identity in names:
            raise ValueError('Missing or duplicate declaration identity')
        names.add(identity)
    task = data['task_binding']
    if not isinstance(task, dict) or set(task) != {'resource', 'task'} or any(not isinstance(v, str) or not v.strip() for v in task.values()):
        raise ValueError('Explicit resource and task identities are required')
    return data


def normalize_candidate(data, *, project_context=None):
    validate_shape(data)
    legacy = 'st_code' in data
    context = project_context or {}
    selected = [p for p in context.get('pous', []) if p['program'] == context.get('selected_source')]
    if legacy:
        name = selected[0]['name'] if len(selected) == 1 else None
        bindings = selected[0].get('task_bindings', []) if len(selected) == 1 else []
        task = {k: bindings[0][k] for k in ('resource', 'task')} if len(bindings) == 1 else None
        body, edits = data['st_code'], []
    else:
        name, body, edits, task = data['program']['name'], data['program']['body'], deepcopy(data['declaration_edits']['upserts']), deepcopy(data['task_binding'])
    parsed = parse_source(body)
    programs = [p for p in parsed.units if p.kind == 'program']
    if len(programs) != 1:
        raise STUncovered('Candidate requires one selected ordinary ST Program')
    program = programs[0]
    if program.name != '__BODY__' and name and program.name.casefold() != name.casefold():
        raise ValueError('ST source owner differs from candidate Program name')
    if program.name != '__BODY__':
        name = program.name
    def scoped(row):
        global_ = row.get('class_name', '').startswith('VAR_GLOBAL') or row.get('scope') is not None
        if global_:
            scope = row.get('scope')
            tables = [g for g in context.get('globals', []) if scope is None or g['source'] == scope['source']]
            if len(tables) != 1:
                raise STUncovered('Global declarations require one explicitly bound current global table')
            row['scope'] = dict(kind='global', source=tables[0]['source'])
            row.setdefault('class_name', 'VAR_GLOBAL')
            if not row['class_name'].startswith('VAR_GLOBAL'):
                raise ValueError('Global declaration scope conflicts with its class')
        return (row.get('scope', {}).get('source', ''), row['name'].upper())
    by_name = {scoped(row): row for row in edits}
    for declaration in [*program.declarations, *parsed.declarations]:
        if declaration.class_name in {'VAR_EXTERNAL', 'VAR_TEMP'}:
            raise STUncovered('Native declaration editing is not covered for ' + declaration.class_name)
        row = declaration.native_row()
        key = scoped(row)
        if key in by_name and any(by_name[key].get(k, row[k]) != row[k] for k in ('data_type', 'initial_value', 'class_name') if row[k]):
            raise ValueError('Source declaration conflicts with declaration_edits: ' + row['name'])
        by_name[key] = {**row, **by_name.get(key, {})}
    if context:
        if task is None or not any(t.get('resource') == task['resource'] and t.get('task') == task['task'] for t in context.get('tasks', [])):
            raise ValueError('Task binding is absent from the current GXW context')
        matching = [p for p in context.get('pous', []) if name and p['name'].casefold() == name.casefold()]
        if len(matching) > 1:
            raise ValueError('Ambiguous Program identity')
        if matching and (matching[0]['kind'] != 'program' or matching[0]['language'] != 'st'):
            raise ValueError('Candidate Program identity belongs to another source kind/language')
        if matching:
            bindings = matching[0].get('task_bindings', [])
            if len(bindings) != 1 or any(bindings[0][k] != task[k] for k in ('resource', 'task')):
                raise ValueError('Candidate differs from current Program task membership')
    candidate = dict(schema_version=2, language='st', program=dict(name=name, kind='program', body=program.body_text),
        declaration_edits={'upserts': list(by_name.values())}, task_binding=task)
    return candidate, parsed


def parse_generated_source(text):
    """Correct only missing structure terminators in a newly generated GX2 bundle."""
    try:
        return text, parse_source(text, gx3=False), []
    except MissingStructureTerminator as error:
        parts, changes, start = [], [], 0
        for pos in error.positions:
            parts.extend((text[start:pos.start], ';'))
            changes.append(dict(code='ST_END_STRUCT_SEMICOLON', line=pos.line, column=pos.column))
            start = pos.start
        text = ''.join([*parts, text[start:]])
    return text, parse_source(text, gx3=False), changes


def prepare_source_candidate(text, declarations=None, *, plc_model, confirmed_spec=None):
    """Bind a source bundle to one entry Program, keeping its type and callable definitions."""
    from plc.st_feedback import format_st_finding
    from plc.st_validation import inspect_st_program
    from gxw.declarations import _type_parts, check_label_name
    supplied = deepcopy(declarations or [])
    seen = set()
    for row in supplied:
        check_label_name(row['name'])
        if row['name'].casefold() in seen:
            raise ValueError('Duplicate declaration: ' + row['name'])
        seen.add(row['name'].casefold())
        _base, bounds = _type_parts(row['data_type'])
        if any(not -2**31 <= low <= high < 2**31 for low, high in bounds):
            raise ValueError('Declaration bounds require signed 32-bit integers')
    text, parsed, changes = parse_generated_source(text)
    programs = [unit for unit in parsed.units if unit.kind == 'program']
    if len(programs) != 1:
        raise ValueError('New ST source requires one ordinary Program')
    bundle = not parsed.body_only
    if bundle:
        from .gx2_st_dialect import lower_generated
        text, parsed = lower_generated(text, parsed, supplied, changes, plc_model=plc_model)
    program, = [unit for unit in parsed.units if unit.kind == 'program']
    names = set(parsed.types)
    for members in parsed.types.values():
        if isinstance(members, list):
            for member in members:
                check_label_name(member.name)
    for unit in parsed.units:
        for declaration in unit.declarations:
            check_label_name(declaration.name)
        if unit.name.upper() in names:
            raise ValueError('Duplicate ST type or POU: ' + unit.name)
        names.add(unit.name.upper())
    rows = {row['name'].casefold(): row for row in supplied}
    source_names = set()
    for declaration in parsed.declarations:
        check_label_name(declaration.name)
    for declaration in [*parsed.declarations, *program.declarations]:
        row = declaration.native_row()
        key = row['name'].casefold()
        if key in source_names:
            raise ValueError('Duplicate source declaration: ' + row['name'])
        source_names.add(key)
        if key in rows:
            old = rows[key]
            if any(old.get(field, row[field]) != row[field] for field in
                   ('data_type', 'class_name', 'initial_value', 'device') if row[field] or bundle):
                raise ValueError('Source declaration conflicts with declarations: ' + row['name'])
        rows[key] = {**row, **rows.get(key, {})}
    labels = [row for key, row in rows.items() if not bundle or key not in source_names]
    globals_ = [row for row in labels if row.get('class_name', '').startswith('VAR_GLOBAL')]
    context = {'selected_source': '__candidate__', 'pous': [{'name': program.name,
        'program': '__candidate__', 'kind': 'program', 'language': 'st',
        'declarations': [row for row in labels if not row.get('class_name', '').startswith('VAR_GLOBAL')],
        'st_text': program.body_text}],
        'globals': [{'source': 'Global1', 'declarations': globals_}] if globals_ else [],
        'structures': [], 'tasks': []}
    checked = inspect_st_program(text if bundle else program.body_text, plc_model=plc_model,
        project_context=context, confirmed_spec=confirmed_spec,
        hardware_context=(confirmed_spec or {}).get('hardware_profile'))
    if checked['status'] == 'failed':
        raise ValueError('ST candidate failed local checks: ' + '; '.join(
            format_st_finding(f, source=program.name)
            for f in checked['findings'] if f['severity'] == 'error'))
    if changes:
        checked['source_corrections'] = changes
    candidate = {'st_text': program.body_text, 'declarations': list(rows.values())}
    if bundle:
        candidate.update(source_text=text, program_name=program.name, inline_locals=[
            d.name for d in program.declarations if not d.class_name.startswith('VAR_GLOBAL')])
    return candidate, checked
