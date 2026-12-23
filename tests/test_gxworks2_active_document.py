# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from pathlib import Path
from types import SimpleNamespace

import pytest

from gxworks2 import active_document as module
from gxworks2.engineering_errors import NativeEngineeringDriverError


@pytest.mark.parametrize(('method', 'args', 'kwargs'), [
    ('read_graph', (), {'owner': 'Main'}),
    ('read_label_table', (), {'owner': 'Global', 'scope': 'global'}),
    ('select_node', ({},), {}),
    ('select_wire', ({},), {}),
    ('apply_graph_action', ({}, {}), {}),
])
def test_public_adapter_rejects_live_access_before_touching_the_driver(method, args, kwargs):
    adapter = module.ActiveDocumentAdapter('unused.exe')
    with pytest.raises(NativeEngineeringDriverError, match='进程内存读写') as caught:
        getattr(adapter, method)(object(), *args, **kwargs)
    assert caught.value.observation['status'] == 'unsupported'
    assert adapter.pending_operations() == []


def test_graph_focus_checks_the_transport_before_navigation():
    from gxworks2.engineering_graph import GraphEditor

    with pytest.raises(NativeEngineeringDriverError, match='进程内存读写'):
        GraphEditor(object()).focus_graph_network(module.ActiveDocumentAdapter(), 'Main', 'program', 0)


@pytest.mark.parametrize('keep_evidence', [False, True])
@pytest.mark.parametrize('failure', [None, 'write', 'command', 'dialog', 'file', 'confirm', 'wait', 'page', 'visible'])
def test_label_transfer_directory_is_scoped_on_success_and_failure(tmp_path, monkeypatch, keep_evidence, failure):
    from gxworks2 import engineering_labels as owner
    import gxworks2.engineering_driver as native
    driver = object.__new__(native.NativeEngineeringDriver)
    driver.evidence_directory = tmp_path / 'evidence' if keep_evidence else None
    driver._transfers = 0
    driver.ui = SimpleNamespace(READ_CSV_COMMAND=123)
    driver._export_label_csv = lambda *args: {'raw_bytes': b'current table'}
    monkeypatch.setattr(owner, '_merge_label_csv', lambda *args, **kwargs: b'prepared import')
    directories = []
    original_temp = owner.tempfile.TemporaryDirectory
    def temporary(**kwargs):
        directory = original_temp(dir=tmp_path, **kwargs)
        directories.append(Path(directory.name))
        return directory
    monkeypatch.setattr(owner.tempfile, 'TemporaryDirectory', temporary)
    original_write = Path.write_bytes
    def write(self, data):
        if self.name == 'change.csv' and failure == 'write':
            raise OSError('injected write failure')
        return original_write(self, data)
    monkeypatch.setattr(Path, 'write_bytes', write)
    def stage(name, value=None):
        if failure == name:
            raise NativeEngineeringDriverError('injected ' + name)
        return value
    driver._command = lambda *args: stage('command')
    driver._dialog = lambda *args: stage('dialog', object())
    def filename(dialog, path):
        assert path.read_bytes() == b'prepared import'
        stage('file')
    driver._file_name = filename
    driver._confirm = lambda *args: stage('confirm')
    driver._wait = lambda *args: stage('wait')
    driver._labels_page = lambda *args: stage('page')
    driver._visible = lambda *args, **kwargs: stage('visible', kwargs)
    if failure:
        with pytest.raises((OSError, NativeEngineeringDriverError), match='injected'):
            driver._csv_labels('Main', 'program', [])
    else:
        result = driver._csv_labels('Main', 'program', [])
        assert Path(result['transfer_file']).exists() is keep_evidence
    if keep_evidence:
        assert (driver.evidence_directory / 'labels-001').is_dir()
    else:
        assert len(directories) == 1 and not directories[0].exists()

