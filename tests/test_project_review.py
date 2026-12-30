# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""The same single-version review is used by local exports and ZIP downloads."""
from io import BytesIO
import json
import sqlite3
from zipfile import ZipFile

import pytest

pytestmark = pytest.mark.usefixtures("synthetic_gx3_access")

from application.project_review import ProjectReview, compare_reviews, review_bytes, review_path
from application.review_export import export_review
from gx3.container import read_container
from gx3.writer import edit_device_comments, edit_inline_st_source, edit_st_source
from gxw.project_templates import blank_ladder_baseline
from tests.test_gx3_offline import archive, synthetic, ST_MEMBER, LD_MEMBER, INLINE, ST


def _changed(before, after):
    left, right = before.files(), after.files()
    return {key for key in left.keys() | right.keys() if left.get(key) != right.get(key)}


def _modify(source, member, sql):
    members = dict(read_container(source).members)
    db = sqlite3.connect(':memory:')
    try:
        db.deserialize(members[member])
        db.executescript(sql)
        members[member] = db.serialize()
    finally:
        db.close()
    return archive(members)


@pytest.mark.parametrize('kind', ['gxw', 'gx3'])
def test_stable_review_and_zip_without_session_data(tmp_path, kind):
    raw = blank_ladder_baseline('FX3U') if kind == 'gxw' else synthetic(tmp_path / 'input').read_bytes()
    a, b = tmp_path / ('one.' + kind), tmp_path / ('two.' + kind)
    a.write_bytes(raw)
    b.write_bytes(raw)
    first, second = review_path(a), review_path(b)
    assert first.files() == second.files() and first.archive() == second.archive()
    folder = tmp_path / 'review'
    assert export_review(first, folder)['status'] == 'created'
    assert export_review(second, folder)['status'] == 'unchanged'
    with ZipFile(BytesIO(first.archive())) as zipped:
        assert set(zipped.namelist()) == set(first.files())
        for path, value in first.files().items():
            assert zipped.read(path) == value == (folder / path).read_bytes()
            assert b'\r' not in value and str(tmp_path) not in value.decode()
    manifest = json.loads(first.files()['project.json'])
    assert manifest['format'] == kind and manifest['cpu']
    assert {item['kind'] for item in manifest['objects']} >= {'ladder', 'comments', 'labels'}
    assert {item['path'] for item in manifest['objects']} == set(first.content)
    assert a.read_bytes() == b.read_bytes() == raw


def test_gx3_local_changes_keep_other_objects_identical(tmp_path):
    src = synthetic(tmp_path)
    original = review_path(src)
    path = 'programs/Sequence/body.st'
    before = original.content[path].decode()
    edited = review_bytes(edit_st_source(src, ST, before.replace('INT#2', 'INT#5')).raw)
    assert _changed(original, edited) == {path}
    change, = compare_reviews(original, edited)['changes']
    write, = change['changed_writes']
    assert write['symbol'] == 'OUTPUTWORD' and write['binding']['device'] == 'D100'
    assert change['reference_impact']['added_count'] == 0
    assert any(line.startswith('+outputWord') for line in change['diff'])
    inline = review_bytes(edit_inline_st_source(src, INLINE, 'D90 := D10 + 7;').raw)
    assert _changed(original, inline) == {f'programs/Logic/inline/{INLINE}.st'}
    comment = review_bytes(edit_device_comments(src, {'W0.F': '変更'}).raw)
    assert _changed(original, comment) == {'comments/tag.json'}
    labels = review_bytes(_modify(src, 'LabelData.db',
        "UPDATE ColumnDataTbl SET ColumnStrValue='newWord' WHERE ColumnStrValue='outputWord';"))
    assert _changed(original, labels) == {'labels/global-g.json'}
    swapped = review_bytes(_modify(src, LD_MEMBER, 'UPDATE LadderBlocks SET pos=3-pos WHERE pos IN (1,2);'))
    assert _changed(original, swapped) == {'programs/Logic/ladder.json'}
    assert json.loads(swapped.content['programs/Logic/ladder.json'])[0]['id'] == INLINE


def test_gx3_layout_is_separate_from_connections(tmp_path):
    src = synthetic(tmp_path, partial=True)
    def diagram(x):
        xml = (f'<FBD><inVariable localId="1"><position x="{x}" y="3"/><expression>D0</expression>'
               '</inVariable><outVariable localId="2"><connectionPointIn><connection refLocalId="1"/>'
               '</connectionPointIn><expression>D1</expression></outVariable></FBD>')
        return review_bytes(_modify(src, 'view_FBDDB.db', f"UPDATE worksheet SET data='{xml}';"))
    first, second = diagram(5), diagram(9)
    assert _changed(first, second) == {'programs/view_FBDDB.db/mock/layout.json'}
    links = json.loads(first.content['programs/view_FBDDB.db/mock/logic.json'])['connections']
    assert links[0]['source'] == '1' and links[0]['target'] == '2'
    assert any(note['source'].endswith('_SFCDB.db') for note in first.notes)


def test_missing_decoder_result_is_not_a_deletion(tmp_path):
    src = synthetic(tmp_path / 'inputs')
    old = review_path(src)
    members = dict(read_container(src).members)
    members[ST_MEMBER] = b'unreadable'
    current = review_bytes(archive(members))
    change, = compare_reviews(old, current)['changes']
    assert change['change'] == 'unverified'
    assert any(n['source'] == ST_MEMBER and n['status'] == 'unreadable' for n in current.notes)
    out = tmp_path / 'review'
    export_review(old, out)
    with pytest.raises(ValueError, match='未读出'):
        export_review(current, out, before=old)
    assert all((out / k).read_bytes() == v for k, v in old.files().items())


def test_update_protects_user_files_and_git_and_rejects_undeclared_replacements(tmp_path):
    src = synthetic(tmp_path / 'inputs')
    old, new = review_path(src), review_bytes(edit_st_source(src, ST, 'D0 := 10;').raw)
    out = tmp_path / 'review'
    (out / '.git').mkdir(parents=True)
    (out / '.git/index').write_bytes(b'untouched')
    (out / 'notes.txt').write_text('owner')
    export_review(old, out)
    with pytest.raises(ValueError):
        export_review(new, out)
    assert export_review(new, out, before=old)['status'] == 'updated'
    assert export_review(new, out, before=old)['status'] == 'unchanged'
    assert (out / '.git/index').read_bytes() == b'untouched' and (out / 'notes.txt').read_text() == 'owner'
    body = out / 'programs/Sequence/body.st'
    body.write_bytes(b'local edits')
    with pytest.raises(ValueError, match='本地修改'):
        export_review(old, out, before=new)
    assert body.read_bytes() == b'local edits'
    with pytest.raises(ValueError):
        export_review(old, out / '.git' / 'objects')


def test_names_are_portable_and_order_independent():
    names = ['MAIN', 'Main', 'Main', 'NUL', 'A:B', 'A/B', '..', '.git', 'con.txt', '測' * 300]
    programs = [dict(source=f'{i}.db', name=name) for i, name in enumerate(names)]
    review = ProjectReview('gx3', 'R04CPU', programs)
    assert review.directories == ProjectReview('gx3', 'R04CPU', programs[::-1]).directories
    paths = [key.casefold() for key in review.directories.values()]
    assert len(set(paths)) == len(paths)
    assert not {'nul', '.', '..', '.git', 'con.txt'} & set(paths)
    assert all('/' not in path and ':' not in path and len(path) < 90 for path in paths)


def test_gxw_comment_only_changes_one_table():
    from gxw.project_writer import write_project_replacements
    raw = blank_ladder_baseline('FX3U')
    edited = write_project_replacements(raw, {}, device_comments={'M20': 'ready'}).data
    original, changed = review_bytes(raw), review_bytes(edited)
    assert _changed(original, changed) == {'comments/COMMENT.qcd.json'}
    assert any(c['device'] == 'M20' and c['text'] == 'ready'
               for c in json.loads(changed.content['comments/COMMENT.qcd.json']))


def test_saved_text_version_without_gxw_keeps_newlines_and_reports_missing_tables(tmp_path):
    from types import SimpleNamespace
    from application.project_review import review_version
    file = tmp_path / 'saved.st'
    file.write_bytes('(* 说明 *)\r\nD20 := 7;'.encode('utf-8-sig'))
    projects = SimpleNamespace(
        raw_version=lambda p, v: dict(artifacts={'st': 'saved.st'}, program_name='Main', plc_model='FX3U'),
        artifact=lambda p, v, key: file)
    snapshot = review_version(projects, 'p1', 'v1')
    assert snapshot.content == {'programs/Main/body.st': '(* 说明 *)\nD20 := 7;'.encode()}
    assert snapshot.notes[0]['reason'] == 'source_only_no_native_tables'


def test_update_rolls_back_an_interrupted_publication(tmp_path, monkeypatch):
    import os
    from application import review_export
    original = synthetic(tmp_path / 'input')
    old = review_path(original)
    st = edit_st_source(original, ST, 'PROGRAM Sequence D10 := 2; END_PROGRAM').raw
    new = review_bytes(edit_device_comments(st, {'W0.F': 'changed'}).raw)
    out = tmp_path / 'out'
    export_review(old, out)
    replace = os.replace
    def interrupt(src, dst):
        if dst.name == 'body.st':
            raise OSError('busy')
        return replace(src, dst)
    monkeypatch.setattr(review_export.os, 'replace', interrupt)
    with pytest.raises(OSError, match='busy'):
        export_review(new, out, before=old)
    assert all((out / path).read_bytes() == content for path, content in old.files().items())


def test_rename_retains_the_same_source_identity_and_preserves_unrelated_files(tmp_path):
    def snapshot(name):
        review = ProjectReview('gx3', 'R04CPU', [dict(source='body.db', name=name)])
        review.add('body.db', 'st', review.program_dir('body.db') + '/body.st', 'M0 := X0;')
        return review
    old, new = snapshot('Before'), snapshot('After')
    root = tmp_path / 'out'
    export_review(old, root)
    note = root / 'programs/Before/readme.md'
    note.write_text('owner')
    updated = export_review(new, root, before=old)
    row, = updated['comparison']['changes']
    assert row['change'] == 'renamed' and row['source'] == 'body.db'
    assert not (root / row['previous_path']).exists()
    assert (root / row['path']).read_text() == 'M0 := X0;' and note.read_text() == 'owner'


def test_gxw_refuses_unknown_container_and_mismatched_extension(tmp_path):
    fake = tmp_path / 'unknown.gxw'
    fake.write_bytes(b'not a GXW')
    with pytest.raises(ValueError):
        review_path(fake)
    fake.write_bytes(synthetic(tmp_path / 'inputs').read_bytes())
    with pytest.raises(ValueError, match='扩展名'):
        review_path(fake)
