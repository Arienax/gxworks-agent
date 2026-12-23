# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read back project FB conversion after save, separately for graph and instruction bodies."""
from __future__ import annotations

from collections import defaultdict
from typing import NamedTuple

from .models import GXWFormatError, NodeKind
from .offline_project import read_offline_project
from .source_header import source_payload_offset


def graph_fb_definitions(sources):
    """Project POU bodies usable by an FBD caller. Library bodies use .lnb."""
    return [s for s in sources if s['unit_kind'] == 'function_block'
            and s['language'] in ('st', 'fbd') and s['source_name'].endswith('.pou')]


def has_fb_definitions(data):
    sources = read_offline_project(data).sources()
    return (any(s['unit_kind'] == 'function_block' and s['language'] == 'ladder' for s in sources)
            or (any(s['unit_kind'] == 'program' and s['language'] == 'fbd' for s in sources)
                and bool(graph_fb_definitions(sources))))


def conversion_state(project, name):
    raw = project.streams.get(name)
    if not raw:
        raise GXWFormatError(f'Missing saved FB source or declaration: {name}')
    offset = source_payload_offset(raw)
    return 'converted' if raw[offset-4:offset] == bytes(4) else 'pending'


def declaration_fields(project, name):
    from .declarations import parse_declarations

    if name not in project.streams:
        raise GXWFormatError(f'Missing saved FB declaration: {name}')
    doc = parse_declarations(project.streams[name], logical_name=name)
    return (doc.owner_name, doc.owner_pou_type,
            tuple((r.name, r.class_code, r.data_type, r.type_reference, r.record_id, r.device, r.iec_address,
                   r.initial_value, r.array_marker, r.value_extension) for r in doc.rows))


def check_structured_registration(original, current, calls):
    """Require the saved pool, forward calls and reverse references. Never repair a failed save."""
    from .compiler_call_tree import register_call_tree_fb
    from .fb_registration import project_settings
    from .native_write import native_task_scope_context

    if not calls:
        return
    settings = project_settings(original)
    if settings['native_project_type'] != 'structured':
        return
    if (current.context['cpu'] != original.context['cpu']
            or project_settings(current) != settings
            or not original.streams.get('Param.wpa')
            or current.streams.get('Param.wpa') != original.streams.get('Param.wpa')):
        raise GXWFormatError('Structured FB project CPU, label settings, project type or parameters changed')
    tasks = native_task_scope_context(original.raw)
    if tasks['status'] != 'available' or native_task_scope_context(current.raw) != tasks:
        raise GXWFormatError('Structured FB task registration changed or is unresolved')
    tree = current.streams.get('CallTree.dat')
    if not tree:
        raise GXWFormatError('Missing structured FB CallTree.dat')
    for (caller, definition), (instances, pins) in calls.items():
        # Reuse the same required selectors as registration. An intact index
        # needs no additions, independently of the native map ordering.
        if register_call_tree_fb(tree, encoding=current.context['text_encoding'], name=definition,
                                 caller=caller, instances=sorted(instances), pins=sorted(pins)) != tree:
            raise GXWFormatError(f'Incomplete structured FB registration in CallTree.dat: {caller} / {definition}')


class _GraphCall(NamedTuple):
    caller_source: str
    node_index: int
    caller: str
    definition: str
    instance: str
    fb_source: str
    fb_language: str
    caller_table: str
    fb_table: str
    instance_table: str


def _graph_calls(project):
    """Select direct FBD Program calls to project-defined FBD and ST blocks."""
    from .callable_sources import ProjectCallableSources
    from .structured_pou import parse_structured_pou

    sources = project.sources()
    definitions = defaultdict(list)
    for source in graph_fb_definitions(sources):
        definitions[source['name'].casefold()].append(source)
    if not definitions:
        return []
    calls = []
    for owner in sources:
        if owner['unit_kind'] != 'program' or owner['language'] != 'fbd':
            continue
        logical = owner['source_name']
        body = parse_structured_pou(project.streams[logical], logical_name=logical, preserve_unsupported_records=True)
        context = None
        for index, node in enumerate(body.nodes):
            if node.kind != NodeKind.FUNCTION_BLOCK:
                continue
            matches = definitions.get((node.type_name or '').casefold())
            if not matches:
                continue
            if len(matches) != 1 or not node.symbol:
                raise GXWFormatError(f'Ambiguous FBD FB definition or instance in {logical}')
            definition = matches[0]
            if context is None:
                context = ProjectCallableSources.from_project(project.raw, logical)
            instance = context.label(node.symbol)
            table, resolved = context.definition(definition['name'], 'FUNCTION_BLOCK')
            fb = definition['source_name']
            if (not instance or instance[1].data_type.casefold() != definition['name'].casefold()
                    or context.declaration_kind(instance[1]) != 'function_block'
                    or not table or context.source_groups.get(fb, {}).get('labels') != table or not context.local_table
                    or resolved.get('library') or resolved['source_kind'] != 'project_labels'):
                raise GXWFormatError(f'Unresolved FBD FB instance in {logical}: {node.symbol}')
            calls.append(_GraphCall(logical, index, owner['name'], definition['name'], node.symbol,
                                    fb, definition['language'], context.local_table, table, instance[0]))
    return calls


def verify_fbd_conversion(original, current):
    """Compare the graph bytes (including wires), declarations, owners and per-POU status."""
    from .native_write import workspace_body

    calls = _graph_calls(original)
    if not calls:
        return {}
    if calls != _graph_calls(current):
        raise GXWFormatError('Saved FBD FB call sites, instances or definition owners changed')
    bodies, labels, registered = {}, set(), {}
    for call in calls:
        bodies[call.caller_source] = 'fbd'
        bodies[call.fb_source] = call.fb_language
        labels.update((call.caller_table, call.fb_table, call.instance_table))
        instances, _ = registered.setdefault((call.caller, call.definition), (set(), set()))
        instances.add(call.instance)
    for name in sorted(bodies.keys() | labels):
        if conversion_state(current, name) != 'converted':
            raise GXWFormatError(f'GX Works2 left an FBD FB source or declaration pending: {name}')
        if name in bodies:
            if workspace_body(original.streams[name]) != workspace_body(current.streams[name]):
                kind = 'ST FB body' if bodies[name] == 'st' else 'FBD graph'
                raise GXWFormatError(f'Native {kind} changed: {name}')
        elif declaration_fields(original, name) != declaration_fields(current, name):
            raise GXWFormatError(f'Native FBD label declarations changed: {name}')
    check_structured_registration(original, current, registered)
    return dict(converted=sorted(bodies.keys() | labels), matched_calls=len(calls),
                callee_languages=sorted({call.fb_language for call in calls}),
                instance_count=sum(len(instances) for instances, _ in registered.values()))


def verify_fb_conversions(before, saved, *, edit_base=None):
    from .ladder_fb import verify_ladder_conversion

    result = {}
    original = read_offline_project(before)
    sources = original.sources()
    if any(s['unit_kind'] == 'function_block' and s['language'] == 'ladder' for s in sources):
        result['ladder_fb_conversion'] = verify_ladder_conversion(before, saved, edit_base=edit_base)
    if graph_fb_definitions(sources) and any(s['unit_kind'] == 'program' and s['language'] == 'fbd' for s in sources):
        fbd = verify_fbd_conversion(original, read_offline_project(saved))
        if fbd:
            result['fbd_fb_conversion'] = fbd
    return result
