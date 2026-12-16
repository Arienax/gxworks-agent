# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Register a project FB as a new declaration/body pair in a GXW copy."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import re
import struct
from xml.sax.saxutils import escape

from .cfb_allocator import append_history_streams
from .container_writer import replace_project_stream, validate_cfb_streams
from .declarations import _string, check_label_name
from .fb_authoring import _name
from .integrity import read_project_hdb, rebuild_project_integrity
from .models import GXWFormatError
from .offline_project import read_offline_project
from .project_metadata import current_rows, md5_base64, read_project_settings
from .project_writer import ProjectWriteResult, sha256, write_project_replacements
from .source_header import source_payload_offset


def project_settings(project):
    info = [v for k, v in project.streams.items() if k.endswith('.pji')]
    if len(info) != 1:
        raise GXWFormatError('FB registration requires unambiguous project label settings')
    return read_project_settings(next(v for k, v in project.streams.items() if k.endswith('.prj')), info[0])


def require_fb_target(project, language, name):
    from .callable_sources import ProjectCallableSources
    settings = project_settings(project)
    kind = 'simple' if language == 'ladder' else 'structured'
    if settings['native_project_type'] != kind or settings['use_labels'] is not True:
        raise GXWFormatError(f'Create {language} FB in a {kind} project with labels enabled. '
                             'Enable labels in GX Works2, save and import the labelled copy.')
    name = _name(name, project.context['codepage'])
    candidates = [s for s in project.sources() if s['unit_kind'] == 'program' and
                  s['language'] == ('ladder' if language == 'ladder' else 'fbd') and s['offline_editable']]
    if not candidates:
        raise GXWFormatError('FB registration requires an editable project Program')
    caller = candidates[0]['source_name']
    sources = ProjectCallableSources.from_project(project.raw, caller)
    key = name.casefold()
    if (key in sources.catalog or key in sources.project_structures or
            any(s['name'].casefold() == key for s in project.sources()) or
            any(k.casefold().startswith(key + '.') for k in project.mapping)):
        raise GXWFormatError('project definition already exists: ' + name)
    return caller


def _append_rows(raw, rows, encoding, kind, values):
    """Append to the current dataset without reserializing existing or historical XML."""
    text = raw.decode(encoding)
    identities = [int(n) for n in re.findall(r'diffgr:id="' + kind + r'(\d+)"', text)]
    orders = [int(n) for n in re.findall(r'<' + kind + r'\s[^>]*msdata:rowOrder="(\d+)"', text)]
    if not rows or not identities or not orders:
        raise GXWFormatError('FB registration needs a current GXW project diffgram')
    added = []
    for i, fields in enumerate(values, 1):
        added.append(f'<{kind} diffgr:id="{kind}{max(identities)+i}" msdata:rowOrder="{max(orders)+i}" '
                     'diffgr:hasChanges="inserted">')
        added.extend(f'<{k}>{escape(str(v))}</{k}>' for k, v in fields.items())
        added.append(f'</{kind}>')
    pos = rows[-1].end
    return raw[:pos] + ''.join(added).encode(encoding) + raw[pos:]


def _register(project, streams):
    outer = dict(project.outer)
    envelope = read_project_hdb(outer)
    if envelope.opaque_suffix:
        raise GXWFormatError('cannot grow a GXW with an opaque history suffix')
    data, history = outer['projectdatalist.xml'], outer['history.xml']
    objects, enc = current_rows(data, 'DSPROJECTDATA', 'D_Projectdata')
    files, henc = current_rows(history, 'DSHISTORY', 'D_History')
    # History IDs need not equal object IDs. Allocate above both namespaces.
    ids = set(envelope.payloads)
    folders = [0]
    for row in objects + files:
        fields = {k: v.text.strip() for k, v in row.fields().items()}
        ids.update(fields[k] for k in ('iID', 'iProjectdataID') if k in fields)
        if fields.get('ucFolderType') == '7':
            if not fields.get('uiFolderNo', '').isdecimal():
                raise GXWFormatError('invalid FB folder identity')
            folders.append(int(fields['uiFolderNo']))
    if not ids or any(not str(key).isdecimal() for key in ids):
        raise GXWFormatError('invalid GXW project or history identity')
    new_id = max(map(int, ids)) + 1
    folder = max(folders) + 1
    if new_id >= 0x7fffffff or folder > 0xffffffff:
        raise GXWFormatError('no available FB object or folder identities')
    stamp = datetime.now().astimezone().isoformat(timespec='milliseconds')
    additions, directory, storage = {}, [], []
    for role, (name, payload) in enumerate(streams.items(), 1):
        key = str(new_id + role - 1)
        additions[key] = payload
        directory.append(dict(iID=key, szName=name, dtCreateDate=stamp, dtUpdateDate=stamp,
            bScrapFlag='false', bStructuredStorage='true', iCreaterID=0, ucProductType=1,
            ucFolderType=7, uiFolderNo=folder, ucReserve=0, ucFileType=role))
        storage.append(dict(iID=key, iProjectdataID=key, szComment='', iEditor=0, dtUpdateDate=stamp,
            dtFileTimeStamp=stamp, dtFileUpdateDate=stamp, iFileSize=len(payload),
            szMD5val=md5_base64(payload), szProjectdataName=name))
    outer['projectdatalist.xml'] = _append_rows(data, objects, enc, 'D_Projectdata', directory)
    outer['history.xml'] = _append_rows(history, files, henc, 'D_History', storage)
    hdb = append_history_streams(envelope.data, additions)
    expected = {**envelope.payloads, **additions}
    updated = rebuild_project_integrity(replace(envelope, payloads=expected), outer, hdb)
    raw = project.raw
    for name, value in updated.items():
        if project.outer[name] != value:
            raw, _ = replace_project_stream(raw, name, value)
    if validate_cfb_streams(raw) != updated or read_project_hdb(updated).payloads != expected:
        raise GXWFormatError('FB registration changed unrelated project data')
    saved = read_offline_project(raw)
    if saved.streams != {**project.streams, **streams}:
        raise GXWFormatError('FB registration changed project stream bindings')
    return saved


def _blank_fb(raw, name, language):
    """Create an empty owner. Populate it through the existing checked editors."""
    project = read_offline_project(raw)
    caller = require_fb_target(project, language, name)
    labels, body = name + '.Labels.lh', name + '.Program.pou'
    # Two empty descriptions, source version, blank timestamp and compile pending.
    prefix = _string('') * 2 + struct.pack('<HI2x3I2x16xI', 1, 10, 2, 1, 1, 1)
    table = (prefix + _string(name) + struct.pack('<II', 0x1000002, int(language == 'ladder')) +
             _string('') * 2 + struct.pack('<I16xII', 0, 255, 0))
    if language == 'st':
        payload = struct.pack('<B4I', 193, 18, 18, 1, 1) + bytes(30)
    elif language == 'ladder':
        payload = struct.pack('<B6I', 1, 20, 20, 1, 12, 0, 0xffffffff) + bytes(24)
    elif language == 'fbd':
        from .project_templates import blank_fbd_baseline
        blank = read_offline_project(blank_fbd_baseline(project.context['cpu']))
        source = blank.streams[blank.select()['source_name']]
        payload = source[source_payload_offset(source):]
    else:
        raise GXWFormatError('unknown FB body language')
    saved = _register(project, {labels: table, body: prefix + payload})
    owner = saved.select(body)
    if (owner['name'] != name or owner['unit_kind'] != 'function_block' or
            owner['language'] != language or not owner['offline_editable']):
        raise GXWFormatError('could not read back the registered FB and declarations')
    return ProjectWriteResult(saved.raw, dict(schema_version=1, operation='offline_fb_registration', caller=caller,
        created_program=body, modified_objects=[labels, body], write_backend='offline', compile_state='stale',
        baseline_sha256=sha256(raw), output_sha256=sha256(saved.raw), old_length=len(raw), new_length=len(saved.raw),
        invalidated_results=dict(scope='project_version', compilation='stale', addresses='stale', diagnostics='stale'),
        native_compile='not_run', execution='not_run', validation=dict(offline_write='passed', native_save='not_run',
            compile_state='stale', gxworks_compile='not_run', gxworks_save_reload='not_run')))


def _with_call_tree(registration, name, **wiring):
    from .compiler_call_tree import register_call_tree_fb
    project = read_offline_project(registration.data)
    key = 'CallTree.dat'
    if key not in project.streams:
        return registration
    before = project.streams[key]
    updated = register_call_tree_fb(before, name=name, encoding=project.context['text_encoding'], **wiring)
    result = write_project_replacements(project.raw, {key: (project.mapping[key], before, updated)})
    report = registration.report
    return ProjectWriteResult(result.data, {**report, 'modified_objects': [*report['modified_objects'], key],
        'new_length': len(result.data), 'output_sha256': sha256(result.data)})


def register_fb(raw, name, language):
    return _with_call_tree(_blank_fb(raw, name, language), name)


def registration_report(registration, result):
    """Report the full edit against the caller's input, excluding the intermediate blank copy."""
    new, edit = registration.report, result.report
    return {**edit, **new, 'output_sha256': sha256(result.data), 'new_length': len(result.data),
            'modified_objects': sorted(set(new['modified_objects']) | set(edit.get('modified_objects', []))),
            'validation': {**edit.get('validation', {}), **new['validation']},
            'limitations': ['GX Works2 compilation is a separate operation']}


def create_st_fb(raw, command, *, save_policy):
    from .offline_authoring import write_existing_definition
    if set(command) != {'operation', 'source_name', 'declarations', 'st_text'} or not isinstance(command['declarations'], list):
        raise GXWFormatError('ST FB creation requires a name, declarations and ST body')
    new = register_fb(raw, command['source_name'], 'st')
    result = write_existing_definition(new.data, {**command, 'operation': 'edit_st_fb'}, save_policy=save_policy)
    return ProjectWriteResult(result.data, {**registration_report(new, result), 'definition_before': None,
        'authoring_operation': 'create_st_fb'})


def _insert(logical, rows, index, expected):
    edit = dict(operation='insert_before', record_index=index, expected=expected, instructions=rows)
    return dict(source_name=logical, command=dict(instruction_edits=[edit] if rows else []))


def _bit_call(name, instance, formals, arguments, sources):
    """Encode the explicit bit transfers surrounding a simple Ladder call."""
    from plc.fbd_semantics import FBDSemanticError
    if not formals or not isinstance(arguments, dict) or set(arguments) != {r['name'] for r in formals}:
        raise GXWFormatError('supply one argument per FB input and output')
    def statement(text):
        return dict(kind='statement', text=';' + text)
    before = [statement(f'FB BLK START {name}({instance})')]
    pins = [statement('FB START'), statement('FB_NAME ' + name), statement('INSTANCE_NAME ' + instance)]
    after = []
    for row in formals:
        port = row['name']
        actual = arguments[port]
        incoming = row['class_name'] == 'VAR_INPUT'
        if row['data_type'] != 'BOOL' or row['class_name'] not in ('VAR_INPUT', 'VAR_OUTPUT'):
            raise GXWFormatError('automatic Ladder call wiring requires BOOL inputs and outputs')
        if not isinstance(actual, str) or not actual or actual != actual.strip():
            raise GXWFormatError('expected a bit device or BOOL label for ' + port)
        try:
            value = sources.actual_value(actual.removeprefix("'"))
        except FBDSemanticError as exc:
            raise GXWFormatError('invalid Ladder bit argument for ' + port + ': ' + str(exc)) from exc
        if (value['kind'] not in ('label', 'device') or actual.startswith("'") and value['kind'] != 'label'
                or 'BOOL' not in value['types'] or
                not value['readable' if incoming else 'writable'] or value.get('shape')):
            raise GXWFormatError('incompatible Ladder bit argument: ' + port)
        arg = ("'" + value['text'] if value['kind'] == 'label' else value['text'].upper())
        alias = "'_" + port
        pins.append(statement('FB IN_B:' + port if incoming else 'FB OUT_' + port + ':B'))
        (before if incoming else after).extend([
            dict(op='LD', args=[arg if incoming else alias]),
            dict(op='OUT', args=[alias if incoming else arg])])
    return [*before, *pins, statement('FB END'), *after, statement('FB BLK END')]


def prepare_ladder_fb(raw, edit):
    """Expand one new definition and optional caller into bound ordinary edits."""
    from .callable_sources import ProjectCallableSources
    from .fb_authoring import _definition_rows
    from .offline_project import read_ordered_program
    if set(edit) != {'source_name', 'command'} or not isinstance(edit['source_name'], str) or not edit['source_name']:
        raise GXWFormatError('FB creation requires a source_name and command')
    command = edit['command']
    if (set(command) - {'operation', 'name', 'declarations', 'instructions', 'calls'} or
            not isinstance(command.get('declarations'), list)):
        raise GXWFormatError('invalid Ladder FB definition')
    name = command.get('name')
    instructions = command.get('instructions', [])
    calls = command.get('calls', [])
    if (not isinstance(instructions, list) or len(instructions) > 8192 or
            any(not isinstance(r, dict) or set(r) != {'op', 'args'} or not isinstance(r['op'], str)
                or r['op'].upper() in ('END', 'FEND') or not isinstance(r['args'], list) for r in instructions) or
            not isinstance(calls, list) or len(calls) > 256):
        raise GXWFormatError('invalid Ladder FB instructions or calls')
    registration = _blank_fb(raw, name, 'ladder')
    project = read_offline_project(registration.data)
    owner = project.select(edit['source_name'])
    if owner['language'] != 'ladder' or owner['unit_kind'] != 'program':
        raise GXWFormatError('select an existing Ladder Program as caller')
    caller = owner['source_name']
    sources = ProjectCallableSources.from_project(project.raw, caller)
    table, definition = sources.definition(name, 'FUNCTION_BLOCK')
    rows = _definition_rows(project.context, sources, definition['declarations'], command['declarations'])
    patches = {table: {'upserts': command['declarations']}}
    edits = [_insert(registration.report['created_program'], instructions, 0, {'kind': 'end_boundary'})]
    wiring = {}
    if calls:
        if not instructions:
            raise GXWFormatError('supply the Ladder FB body before wiring instances')
        formals = [r for r in rows if r['class_name'] in {'VAR_INPUT', 'VAR_OUTPUT', 'VAR_IN_OUT'}]
        records = read_ordered_program(project, caller)['source_records']
        if not records or records[-1].get('op') != 'END' or any(
                r.get('op') in {'FEND', 'END'} for r in records[:-1]):
            raise GXWFormatError('automatic Ladder calls require one terminal END and no FEND')
        instances, transfers, seen = [], [], {name.casefold()}
        for call in calls:
            if not isinstance(call, dict) or set(call) != {'instance', 'arguments'}:
                raise GXWFormatError('each Ladder FB call requires instance and arguments')
            instance = check_label_name(call['instance'], project.context['codepage'], ladder=True, short=True)
            if sources.label(instance) or instance.casefold() in seen:
                raise GXWFormatError('FB instance name is already in use: ' + instance)
            seen.add(instance.casefold())
            instances.append(dict(name=instance, data_type=name, kind='function_block', class_name='VAR'))
            transfers.extend(_bit_call(name, instance, formals, call['arguments'], sources))
        patches[sources.local_table] = {'upserts': instances}
        edits.append(_insert(caller, transfers, len(records) - 1, dict(op='END', args=[])))
        wiring = dict(caller=owner['name'], instances=[row['name'] for row in instances],
                      pins=[row['name'] for row in formals])
    return _with_call_tree(registration, name, **wiring), edits, patches
