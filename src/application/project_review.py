# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Stable, one-way review of a single saved PLC project."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher, unified_diff
from functools import cached_property
from hashlib import blake2s
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .offline_project import detect_project_container


def _json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def _stem(value):
    text = unicodedata.normalize('NFC', str(value))
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', text).strip(' .') or '_'
    if re.fullmatch(r'(?i:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])', text.split('.')[0].rstrip()):
        text = '_' + text
    return text[:60].rstrip(' .')


def _suffix(identity):
    return blake2s(identity.encode('utf-8'), digest_size=6).hexdigest()


def _names(items):
    """Resolve collisions as a set, independent of archive traversal order and host OS."""
    stems = {key: _stem(name) for key, name in items}
    counts = Counter(name.casefold() for name in stems.values())
    result, used = {}, set()
    for key in sorted(stems):
        stem = stems[key]
        name = stem if counts[stem.casefold()] == 1 else stem + '--' + _suffix(key)
        while name.casefold() in used:
            name += '_'
        result[key] = name
        used.add(name.casefold())
    return result


class ProjectReview:
    def __init__(self, format_name, cpu, programs, *, project=None):
        self.format = format_name
        self.cpu = cpu
        self._project = project
        self.programs = sorted(programs, key=lambda item: item['source'])
        self.directories = _names((p['source'], p['name']) for p in self.programs)
        self.objects = {}
        self.notes = []
        self.content = {}

    def program_dir(self, source):
        return 'programs/' + self.directories[source]

    @cached_property
    def _declarations(self):
        if self.format == 'gxw':
            from gxw.st_program import project_context_snapshot
            return project_context_snapshot(self._project.raw, include_graphs=False)
        if self.format == 'gx3':
            from gx3.st_context import GX3STContext
            return GX3STContext(self._project)

    def analyze(self, source, kind, text):
        from plc.st_references import STAnalysis
        context = None
        if self.format == 'gxw':
            context = dict(self._declarations, selected_source=source)
        elif self.format == 'gx3':
            pou = next(p for p in self._project['sources'] if p['member'] == source)
            context = self._declarations.for_source(pou)
        return STAnalysis(text, self.cpu, language=kind, project_context=context)

    def blocks(self, source, blocks):
        keys = [str(block['id']) for block in blocks]
        if len(keys) != len(set(keys)):
            self.note(source, 'unreadable', 'ambiguous_block_id')
            return
        names = _names((key, key) for key in keys)
        for key, block in zip(keys, blocks):
            yield key, names[key], block

    def note(self, source, status, reason):
        self.notes.append(dict(source=source, status=status, reason=reason))

    def add(self, source, kind, path, value, *, part='', partial=None):
        key = (source, kind, str(part))
        if key in self.objects or path in self.content:
            raise ValueError(f'Duplicate review object: {source} / {kind} / {part}')
        self.objects[key] = dict(source=source, kind=kind, part=str(part), path=path)
        if kind in ('st', 'inline_st'):
            self.content[path] = value.replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')
        else:
            self.content[path] = _json(value)
        if partial:
            self.note(source, 'partial', partial)

    def table(self, category, items):
        names = _names((key, name) for key, name, _, _ in items)
        for key, _, value, reason in items:
            self.add(key, category, f'{category}/{names[key]}.json', value, partial=reason)

    def files(self):
        objects = [self.objects[key] for key in sorted(self.objects)]
        if len({path.casefold() for path in self.content}) != len(self.content):
            raise ValueError('Conflicting review paths')
        manifest = dict(schema_version=1, format=self.format, cpu=self.cpu, programs=self.programs, objects=objects)
        coverage = dict(exported=sorted(self.content), exceptions=sorted(self.notes, key=_json))
        return {**self.content, 'project.json': _json(manifest), 'coverage.json': _json(coverage)}

    def archive(self):
        buffer = BytesIO()
        with ZipFile(buffer, 'w') as archive:
            for path, value in sorted(self.files().items()):
                entry = ZipInfo(path)  # fixed ZIP epoch, regardless of export time
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, value, compress_type=ZIP_DEFLATED)
        return buffer.getvalue()


def review_bytes(raw):
    kind = detect_project_container(raw)
    if kind == 'gxw':
        from gxw.offline_project import read_offline_project
        from gxw.review import project_objects
        project = read_offline_project(raw)
        sources = project.sources()
        programs = [dict(source=s['source_name'], name=s['name'], kind=s['unit_kind'], language=s['language'])
                    for s in sources]
        review = ProjectReview('gxw', project.context['cpu'], programs, project=project)
        project_objects(review, project, sources)
    elif kind == 'gx3':
        from gx3.offline_project import read_gx3_project
        from gx3.review import project_objects
        project = read_gx3_project(raw)
        programs = [dict(source=s['member'], name=s['name'], kind=s.get('kind'), language=s['language'])
                    for s in project['sources']]
        review = ProjectReview('gx3', project['cpu'], programs, project=project)
        project_objects(review, project)
    else:
        raise ValueError('Expected a saved GXW or GX3 project')
    return review


def review_path(path):
    source = Path(path).expanduser()
    if source.suffix.casefold() not in {'.gxw', '.gx3'} or not source.is_file():
        raise ValueError('请选择已有的 .gxw 或 .gx3 工程文件。')
    review = review_bytes(source.read_bytes())
    if source.suffix.casefold() != '.' + review.format:
        raise ValueError('工程文件扩展名与实际容器格式不符。')
    return review


def review_version(projects, project_id, version_id):
    version = projects.raw_version(project_id, version_id)
    artifacts = version.get('artifacts') or {}
    if 'gxw' in artifacts:
        return review_bytes(projects.artifact(project_id, version_id, 'gxw').read_bytes())
    if 'st' in artifacts:
        name = version.get('program_name') or 'MAIN'
        review = ProjectReview('st', version.get('plc_model'), [
            dict(source=name, name=name, kind='program', language='st')])
        text = projects.artifact(project_id, version_id, 'st').read_text(encoding='utf-8-sig')
        review.add(name, 'st', review.program_dir(name) + '/body.st', text)
        review.note(name, 'partial', 'source_only_no_native_tables')
        return review
    raise ValueError('该版本没有保存 GXW 工程或 ST 源文件。')


def _st_change(before, after, key):
    from plc.st_references import reference_impact

    left, right = (r.content[r.objects[key]['path']].decode() for r in (before, after))
    diff = unified_diff(left.splitlines(), right.splitlines(), n=1, lineterm='')
    lines = []
    for line in diff:
        if len(lines) >= 10:
            break
        lines.append(line[:160])
    result = dict(diff=lines)
    if not after.cpu or before.cpu != after.cpu:
        return dict(result, reference_impact=dict(status='unverified'))
    try:
        previous, current = (r.analyze(key[0], key[1], text) for r, text in ((before, left), (after, right)))
        result['reference_impact'] = reference_impact(previous, current, limit=3)
        changed = set()
        for tag, _, _, start, end in SequenceMatcher(None, left.splitlines(), right.splitlines()).get_opcodes():
            if tag != 'equal':
                changed.update(range(start + 1, end + 1))
        # Include a destination when only the right-hand side changed, including multiline assignments.
        def touched(ref):
            end = ref.get('statement_end', ref['end_offset'])
            count = right.count('\n', ref['offset'], end)
            return any(line in changed for line in range(ref['line'], ref['line'] + count + 1))
        writes = [ref for ref in current.references if ref['access'] in {'write', 'read_write'}
                  and touched(ref)]
        result['changed_writes'] = [dict(symbol=ref['symbol'], line=ref['line'], binding=current.resolve(ref))
                                    for ref in writes[:6]]
        result['changed_write_count'] = len(writes)
    except (ValueError, RecursionError):
        result['reference_impact'] = dict(status='unverified')
    return result


def compare_reviews(before, after, *, limit=30):
    if before.format != after.format:
        raise ValueError('请比较相同格式的工程。')
    changes = []
    gaps = {n['source'] for review in (before, after) for n in review.notes
            if n['status'] != 'excluded' or n['reason'] == 'source_language_outside_review'}
    for key in sorted(before.objects.keys() | after.objects.keys()):
        left, right = before.objects.get(key), after.objects.get(key)
        if left == right and before.content[left['path']] == after.content[right['path']]:
            continue
        if left is None or right is None:
            uncertain = key[0] in gaps or key[0].partition('::')[0] in gaps
            action = 'unverified' if uncertain else 'added' if right else 'removed'
        else:
            action = 'modified' if before.content[left['path']] != after.content[right['path']] else 'renamed'
        row = dict(right or left, change=action)
        if left and right and left['path'] != right['path']:
            row['previous_path'] = left['path']
        if action == 'modified' and key[1] in ('st', 'inline_st') and len(changes) < limit:
            row.update(_st_change(before, after, key))
        changes.append(row)
    return dict(changes=changes[:limit], change_count=len(changes), truncated=len(changes) > limit,
                cpu_changed=before.cpu != after.cpu, programs_changed=before.programs != after.programs,
                coverage_changed=sorted(before.notes, key=_json) != sorted(after.notes, key=_json),
                unverified_count=sum(row['change'] == 'unverified' for row in changes))
