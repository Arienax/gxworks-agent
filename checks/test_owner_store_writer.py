# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Incremental producer and exact shared-field regressions, synthetic only."""
from contextlib import closing
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import pytest
from unittest.mock import patch
from checks.test_instruction_owner_store import fixture
from knowledge.runtime_fact_publication import OwnerStoreWriter,write_runtime_sqlite,write_owner_manifest
from knowledge.runtime_fact_projection import intern_runtime_sources
from plc.instruction_owner_store import OwnerDefinitionStore


def _st_entry(model, op, name):
    entry = fixture()['entries'][0]
    entry.update(target_model=model, opcode=op)
    first, second = entry['facts']
    first.update(dimension='identity.form', value={'st_name': name},
                 scope={'models': [model], 'forms': [op]})
    second.update(dimension='parameters.st_signature', value={'call_form': name.lower()},
                  scope={'models': [model], 'forms': [op], 'languages': ['st']})
    return entry


def _names(path):
    with closing(sqlite3.connect(path)) as db:
        return set(db.execute("""SELECT f.plc_model,e.entity,f.target FROM entity_index e
                                 JOIN facts f ON f.id=e.chunk_id WHERE f.kind='instruction'"""))


@pytest.mark.parametrize('method', ['source', 'pooled', 'incremental'])
def test_st_aliases_share_the_declared_owner(tmp_path, method):
    raw = fixture()
    raw['entries'] = [_st_entry('FX5U', 'TEST.ONE', 'TEST_CALL'),
                      _st_entry('FX5UC', 'TEST.TWO', 'TEST_CALL')]
    raw['entries'][1]['facts'][1]['value'].update(printed_st_name='Test_Call', call_form='TEST.TWO')
    db = tmp_path / 'owners.sqlite'
    manifest = tmp_path / 'owners.json'
    meta = {k: v for k, v in raw.items() if k != 'entries'}
    if method == 'incremental':
        with closing(OwnerStoreWriter(db, meta)) as writer:
            for entry in raw['entries']:
                writer.add_entry(entry)
            assert writer.finalize(manifest)['sqlite']['owners'] == 2
    else:
        pooled = intern_runtime_sources(raw, intern_values=method == 'pooled')
        assert write_runtime_sqlite(pooled, db)['owners'] == 2
    assert _names(db) == {('FX5U', 'TEST.ONE', 'TEST.ONE'), ('FX5U', 'TEST_CALL', 'TEST.ONE'),
                          ('FX5UC', 'TEST.TWO', 'TEST.TWO'), ('FX5UC', 'TEST_CALL', 'TEST.TWO')}
    if method == 'incremental':
        updated = tmp_path / 'updated.sqlite'
        with closing(OwnerStoreWriter(updated, meta, seed_database=db)) as writer:
            writer.replace_entry(_st_entry('FX5U', 'TEST.ONE', 'TEST_RENAMED'))
            assert writer.finalize(tmp_path / 'updated.json')['sqlite']['owners'] == 2
        assert _names(updated) == (_names(db) - {('FX5U', 'TEST_CALL', 'TEST.ONE')} |
                                   {('FX5U', 'TEST_RENAMED', 'TEST.ONE')})


@pytest.mark.parametrize('name', ['TEST_CALL', 'OTHER', 'other'])
@pytest.mark.parametrize('reverse', [True, False])
def test_same_model_alias_collision_is_order_independent(tmp_path, name, reverse):
    entries = [_st_entry('FX5U', 'TEST.ONE', name),
               _st_entry('FX5U', 'other' if name == 'other' else 'OTHER', 'TEST_CALL')]
    metadata = {k: v for k, v in fixture().items() if k != 'entries'}
    with closing(OwnerStoreWriter(tmp_path / 'invalid.sqlite', metadata)) as writer:
        for entry in reversed(entries) if reverse else entries:
            writer.add_entry(entry)
        with pytest.raises(ValueError, match='Ambiguous instruction alias'):
            writer.finalize(tmp_path / 'invalid.json')
        assert not (tmp_path / 'invalid.json').exists()


@pytest.mark.parametrize('reason', ['disagreement', 'not_verified', 'foreign_language', 'non_ascii',
                                    'foreign_identity', 'inconsistent_call'])
def test_alias_requires_confirmed_identity_and_st_declaration(tmp_path, reason):
    entry = _st_entry('FX5U', 'TEST.ONE', 'TEST_CALL' if reason != 'non_ascii' else 'TEſT_CALL')
    sig = entry['facts'][1]
    if reason == 'disagreement':
        sig['value']['call_form'] = 'Different'
    elif reason == 'not_verified':
        sig.update(status='declared_unverified', verification='not_performed')
    elif reason == 'foreign_language':
        sig['scope']['languages'] = ['ladder']
    elif reason == 'foreign_identity':
        entry['facts'][0]['scope']['languages'] = ['ladder']
    elif reason == 'inconsistent_call':
        sig['value'].update(printed_st_name='TEST_CALL', call_form='Unrelated')
    db = tmp_path / 'owners.sqlite'
    meta = {k: v for k, v in fixture().items() if k != 'entries'}
    with closing(OwnerStoreWriter(db, meta)) as writer:
        writer.add_entry(entry)
        writer.finalize(tmp_path / 'owners.json')
    assert _names(db) == {('FX5U', 'TEST.ONE', 'TEST.ONE')}


class WriterTests(unittest.TestCase):
    def test_incremental_exact_roundtrip_and_technical_index(self):
        raw=fixture();raw['entries'][0]['facts'][0]['value']={'rule':'UNIQUE_TECHNICAL_SIGNAL','duration':9973,'unit':'microseconds'}
        raw['entries'][0]['facts'][0]['conditions']=[{'context':'UNIQUE_CONDITIONAL_CONTEXT','equals':True}]
        before=copy.deepcopy(raw)
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'facts.sqlite';manifest=Path(tmp)/'instruction_definitions.manifest.json'
            writer=OwnerStoreWriter(db,{k:v for k,v in raw.items() if k!='entries'})
            for entry in raw['entries']:writer.add_entry(entry)
            receipt=writer.finalize(manifest);self.assertEqual(receipt['sqlite']['owners'],2)
            self.assertGreater(receipt['sqlite']['exact_field_objects'],0)
            store=OwnerDefinitionStore(manifest)
            for entry in raw['entries']:self.assertEqual(store.get_entry(entry['opcode'],cpu=entry['target_model']),entry)
            store.close()
            with closing(sqlite3.connect(db)) as read, read:
                for token in ('UNIQUE_TECHNICAL_SIGNAL','9973','microseconds','UNIQUE_CONDITIONAL_CONTEXT'):
                    self.assertGreater(read.execute('SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH ?',(token,)).fetchone()[0],0)
                self.assertNotIn('source_refs',read.execute('SELECT text FROM chunks LIMIT 1').fetchone()[0])
                self.assertNotIn('value_ref',read.execute('SELECT text FROM chunks LIMIT 1').fetchone()[0])
        self.assertEqual(raw,before)

    def test_stream_writer_rejects_unknown_provenance_and_dangling_dependency(self):
        for change in ('private','dependency'):
            raw=fixture();entry=raw['entries'][0]
            if change=='private':entry['facts'][0]['value']['manual_text']='private original'
            else:entry['facts'][0]['depends_on']=['missing']
            with tempfile.TemporaryDirectory() as tmp:
                writer=OwnerStoreWriter(Path(tmp)/'facts.sqlite',{k:v for k,v in raw.items() if k!='entries'})
                try:
                    with self.assertRaises(ValueError):writer.add_entry(entry)
                finally:writer.close()
                self.assertFalse((Path(tmp)/'instruction_definitions.manifest.json').exists())

    def test_field_hash_collision_is_rejected(self):
        class ConstantHash:
            def hexdigest(self):return 'a'*64
        raw=fixture();pooled=intern_runtime_sources(raw,intern_values=True)
        with tempfile.TemporaryDirectory() as tmp:
            with patch('knowledge.runtime_fact_publication.hashlib.sha256',return_value=ConstantHash()):
                with self.assertRaises(ValueError):write_runtime_sqlite(pooled,Path(tmp)/'facts.sqlite',field_pooling=True)

    def test_missing_shared_field_rejected(self):
        raw=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'facts.sqlite';manifest=Path(tmp)/'instruction_definitions.manifest.json'
            writer=OwnerStoreWriter(db,{k:v for k,v in raw.items() if k!='entries'})
            writer.add_entry(raw['entries'][0]);writer.finalize(manifest)
            with closing(sqlite3.connect(db)) as edit, edit:edit.execute('DELETE FROM runtime_fact_fields')
            m=json.loads(manifest.read_text());m['database'].update(bytes=db.stat().st_size,sha256=hashlib.sha256(db.read_bytes()).hexdigest());manifest.write_text(json.dumps(m))
            store=OwnerDefinitionStore(manifest)
            try:
                with self.assertRaises(ValueError):store.get_entry('PWM',cpu='FX5U')
            finally:store.close()

if __name__=='__main__':unittest.main()


@pytest.mark.parametrize('layout', ['current', 'source-pool', 'field-pool', 'fact-rows'])
def test_new_owner_builder_keeps_semantic_revision_independent_of_storage(tmp_path, layout):
    from scripts.build_instruction_owner_store import _build_owner_store
    raw=fixture();raw['fact_bundle_version']='programming-semantics-v5'
    source=tmp_path/'reviewed.json';source.write_text(json.dumps(raw),encoding='utf-8')
    output=tmp_path/'output'
    _build_owner_store(source,output,storage_layout=layout)
    assert (output/'instruction_owners.sqlite').is_file()
    assert not (output/'plc_facts.sqlite').exists()
    store=OwnerDefinitionStore(output/'instruction_definitions.manifest.json')
    try:
        assert store.fact_bundle_version=='programming-semantics-v5'
        for entry in raw['entries']:
            assert store.get_entry(entry['opcode'],cpu=entry['target_model'])==entry
    finally:
        store.close()
