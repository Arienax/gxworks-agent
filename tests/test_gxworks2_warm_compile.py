# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import csv
from dataclasses import replace
import os
from pathlib import Path
from pprint import pprint
import subprocess
import sys
import tempfile
import threading
from time import perf_counter
from types import SimpleNamespace

import pytest

from application import gxw2_batch_compile as batch
from application import gxw2_ui_profile as ui_profile
from agent_runtime.tool_errors import ToolPreconditionError
from gxw.models import GXWFormatError
from gxw.native_locale import rebuild_completion_markers, ui_text
from gxworks2 import engineering_driver as engineering
from gxworks2 import warm_compile_session as warm
from gxworks2.engineering_window import EngineeringWindow
from gxworks2.finder import GXWorks2Finder
from gxworks2.models import GXWorks2Session


CPU = 'FX3U/FX3UC'


class Control:
    def __init__(self, handle, title=''):
        self.handle = handle
        self.title = title

    def window_text(self):
        return self.title

    def is_enabled(self):
        return True

    def control_id(self):
        return 1152

    def set_edit_text(self, value):
        self.title = value

    def get_check_state(self):
        return 0

    def is_visible(self):
        return True


class Dialog(Control):
    def __init__(self, handle, title, message=''):
        super().__init__(handle, title)
        self.message = message
        self.editor = Control(handle + 100)

    def children(self, *, class_name):
        assert class_name == 'Edit'
        return [self.editor]

    def child_window(self, *, control_id, class_name):
        assert class_name == 'Button'
        if control_id in (6, 7):
            return Control(self.handle + control_id, ui_text('yes' if control_id == 6 else 'no', 'zh-CN'))
        return Control(self.handle + control_id)


class Desktop:
    def __init__(self, language):
        self.language = language
        self.directory = None
        self.launches = []
        self.commands = []
        self.closed = threading.Event()
        self.dialogs = []
        self.opened = None
        self.focus = 0
        self.failure = None
        self.open_focus_transition = 0
        self.close_focus_transition = 0
        self.progress_polls = 0
        self.offer_save_on_close = False
        self.drift = False
        self.pid_drift = False
        self.error_count = 0
        self.summary = Control(900)
        self.check_options = False

    def start(self, finder, path, cpu, timeout):
        self.directory = path.parent
        self.pid = 701 + len(self.launches)
        self.launches.append(self.pid)
        self.thread = threading.get_ident()
        self.executable = str(path.parent / 'GD2.exe')
        self.process = SimpleNamespace(pid=self.pid, returncode=None, poll=lambda: self.process.returncode,
                                       wait=self.wait_exit)
        finder.started_process = self.process
        finder.find_running = self.frame
        self.opened = None
        self.dialogs = []
        self.focus = 100
        driver = engineering.NativeEngineeringDriver(self.frame(self.pid), path, cpu, timeout=timeout,
            finder=finder, automation=SimpleNamespace(_application=lambda _: SimpleNamespace(window=lambda **_: self.summary),
                project_status=lambda *_: (engineering.native_project_profile(cpu),
                    {'codepage_candidates': [936, 54936] if self.check_options else [936]}),
                select_project_options=lambda driver, dialog, handle: driver._assert_warm_target(dialog)),
            owned=True)
        driver._warm_compile = True
        driver._dialogs = self.list_dialogs
        driver._window = lambda: Control(100)
        driver._dialog_text = lambda dialog: dialog.message
        driver._owned_control_handles = lambda *_, **__: [self.summary.handle]
        driver._visible = lambda *args, **kwargs: {'completed': True}
        driver._read_compile_diagnostics = lambda *args: (
            {'status': 'observed', 'rows': [{'severity': 'Error'}] if self.error_count else []})
        driver.snapshot = lambda: driver.path.read_bytes()
        return driver

    def frame(self, process_id):
        assert process_id == self.pid and threading.get_ident() == self.thread
        if self.process.returncode is not None:
            return None
        return SimpleNamespace(process_id=self.pid + int(self.pid_drift), window_handle=101 if self.drift else 100,
            process_started='time-' + str(self.pid), executable=self.executable,
            software_version=engineering.NativeEngineeringDriver.VERSION,
            project_open=self.opened is not None, project_name=str(self.opened or ''),
            project_state_known=self.opened is None, title=ui_text('application', self.language))

    def foreground(self):
        if self.opened is not None and self.open_focus_transition:
            self.open_focus_transition -= 1
            return 600
        if self.opened is None and self.close_focus_transition:
            self.close_focus_transition -= 1
            return 600
        return self.focus

    def list_dialogs(self):
        if self.progress_polls:
            self.progress_polls -= 1
            if not self.progress_polls:
                self.dialogs = []
                self.focus = 100
        return self.dialogs

    def post(self, target, message, command, lparam):
        self.commands.append((self.pid, target, message, command))
        if message == 0x0010:
            self.process.returncode = 0
            self.closed.set()
        elif command == 0x400:
            self.dialogs = [Dialog(200, ui_text('dialog_open', self.language))]
            self.focus = 200
        elif command == 0x401:
            if self.failure == 'close_modal':
                self.dialogs = [Dialog(400, 'Save changes?', 'unexpected project changes')]
                self.focus = 400
            elif self.offer_save_on_close:
                self.dialogs = [Dialog(400, ui_text('application', self.language),
                                       'Do you want to save the project?')]
                self.focus = 400
            else:
                self.opened = None
        elif command == 0x467:
            dialog = Dialog(500, ui_text('dialog_options', self.language) + ' - ' + self.opened.stem)
            tree = Control(510)
            tree.control_id = lambda: 11000
            checkbox = Control(511, ui_text('options_gb18030', self.language))
            checkbox.control_id = lambda: 15317
            checkbox.style = lambda: 3
            checkbox.send_message = lambda *args: 0
            dialog.descendants = lambda *, class_name: [tree if class_name == 'SysTreeView32' else checkbox]
            self.dialogs = [dialog]
            self.focus = 500
        elif command == 0x4A1:
            self.dialogs = [Dialog(300, ui_text('application', self.language),
                                   ui_text('compile_confirm', self.language))]
            self.focus = 300
            if self.failure == 'modal':
                self.dialogs.append(Dialog(400, 'Unexpected', 'operator action needed'))
            elif self.failure == 'foreground':
                self.focus = 600
            elif self.failure == 'exit':
                self.process.returncode = 1
            elif self.failure == 'drift':
                self.drift = True
            elif self.failure == 'pid_drift':
                self.pid_drift = True
        elif message == 0x00F5 and target == 201:
            self.opened = Path(self.dialogs[0].editor.title)
            self.focus = 100
            self.dialogs = []
        elif message == 0x00F5 and target == 301:
            self.summary.title = rebuild_completion_markers(self.language)[0] + f' Error: {self.error_count} Warning: 0'
            self.focus = 100
            self.dialogs = []
            if self.failure in ('progress', 'gone_progress', 'unexpected_progress'):
                message = ('Checking global label definition...\n99 %' if self.failure == 'progress'
                           else 'Unable to compile the project.')
                self.dialogs = [Dialog(450, ui_text('compile_rebuild', self.language), message)]
                self.progress_polls = 3
                self.focus = 450
        elif message == 0x00F5 and target == 407:
            self.opened = None
            self.focus = 100
            self.dialogs = []
        elif message == 0x00F5 and target == 502:
            self.focus = 100
            self.dialogs = []
        else:
            pytest.fail(f'Unexpected window message {message:x} to {target}, command {command:x}')

    def wait_exit(self, *, timeout):
        if self.process.returncode is None:
            raise subprocess.TimeoutExpired('GD2.exe', timeout)

    def snapshot(self, pid):
        return dict(process_id=pid, system_acp=936, user_ui_language=2052,
            foreground={'handle': self.focus}, windows=[
                {'title': dialog.title, 'static_text': [dialog.message]} for dialog in self.dialogs])

    def set_control_text(self, hwnd, message, wparam, text, *args):
        assert message == 0x000C
        control = self.summary if hwnd == self.summary.handle else self.dialogs[0].editor
        assert control.handle == hwnd
        control.set_edit_text(text)


@pytest.fixture
def mock_desktop(monkeypatch):
    def install(language='zh-CN'):
        desktop = Desktop(language)
        monkeypatch.setattr(warm, 'GXWorks2Finder', SimpleNamespace)
        monkeypatch.setattr(warm, '_start_driver', desktop.start)
        monkeypatch.setattr(warm, 'read_window_snapshot', desktop.snapshot)
        monkeypatch.setattr(engineering, 'inspect_native_language', lambda *_: language)
        monkeypatch.setattr(EngineeringWindow, '_foreground', lambda self: None)
        monkeypatch.setitem(sys.modules, 'win32gui', SimpleNamespace(
            PostMessage=desktop.post, GetForegroundWindow=desktop.foreground,
            IsWindowEnabled=lambda *_: True,
            IsWindowVisible=lambda hwnd: hwnd != 450 or desktop.failure != 'gone_progress',
            GetWindowText=lambda hwnd: next((dialog.title for dialog in desktop.dialogs if dialog.handle == hwnd), ''),
            IsChild=lambda dialog, child: child - dialog in (1, 2, 7, 100),
            GetAncestor=lambda hwnd, flag: 100,
            SendMessageTimeout=desktop.set_control_text,
            SendMessage=lambda *args: setattr(desktop.summary, 'title', '')))
        monkeypatch.setitem(sys.modules, 'win32con', SimpleNamespace(WM_CLOSE=0x0010))
        monkeypatch.setitem(sys.modules, 'win32process', SimpleNamespace(
            GetWindowThreadProcessId=lambda hwnd: (1, -1 if hwnd == 600 else desktop.pid)))
        return desktop
    return install


@pytest.fixture(scope='module')
def baseline():
    return (Path(__file__).resolve().parents[1] / 'src/gxw/templates/fx3u.gxw').read_bytes()


def test_batches_prepare_once_each_and_reuse_one_pid(mock_desktop, monkeypatch, baseline):
    desktop = mock_desktop()
    transactions = []
    final_writes = []

    def prepare(raw, edits, *, declaration_edits, save_policy, target_model):
        transactions.append((edits, declaration_edits, save_policy))
        assert raw == baseline
        assert target_model == CPU
        return raw, {'source_checks': [], 'edited_sources': edits}

    def write(prepared):
        final_writes.append(prepared)
        return SimpleNamespace(data=prepared)

    monkeypatch.setattr(batch, 'prepare_offline_edit', prepare)
    monkeypatch.setattr(batch, 'write_prepared_project', write)
    edits = [{'source_name': name, 'command': {'operation': 'edit'}}
             for name in ('Main', 'Aux', 'Alarm')]
    declarations = {'Global1.gh': {'upserts': [{'name': 'Ready', 'data_type': 'BOOL'}]}}
    with warm.WarmCompileSession() as session:
        receipts = [batch.batch_edit_and_compile(baseline, edits=edits, declaration_edits=declarations,
                    cpu=CPU, session=session, save_compiled=True) for _ in range(3)]
        assert desktop.launches == [701]
        assert [receipt['compile']['pid'] for receipt in receipts] == [701] * 3
        assert [receipt['reused_warm_window'] for receipt in receipts] == [False, True, True]
        paths = [Path(receipt['revision_path']) for receipt in receipts]
        assert [path.name for path in paths] == ['rev-0001.gxw', 'rev-0002.gxw', 'rev-0003.gxw']
        assert all(path.read_bytes() == baseline for path in paths)
        assert all(receipt['compiled_snapshot'] == baseline for receipt in receipts)
        assert all(receipt['status'] == 'compiled' and receipt['diagnostics']['status'] == 'observed'
                   for receipt in receipts)
        cold, hot = (receipt['phase_timings_ms'] for receipt in receipts[:2])
        assert set(cold) == set(hot) == {
            'stage_revision_ms', 'launch_ms', 'pre_switch_check_ms', 'close_inspect_ms',
            'close_project_ms', 'open_dialog_ms', 'open_wait_ms', 'post_open_inspect_ms',
            'codepage_verify_ms', 'rebuild_ms', 'save_snapshot_ms',
        }
        assert cold['launch_ms'] > 0 and cold['close_inspect_ms'] == cold['close_project_ms'] == 0
        assert hot['launch_ms'] == 0 and hot['close_inspect_ms'] > 0 and hot['close_project_ms'] > 0
        assert all(value > 0 for key, value in hot.items() if key != 'launch_ms')
        assert [item[3] for item in desktop.commands if item[2] == 0x0111] == [
            0x400, 0x4A1, 0x401, 0x400, 0x4A1, 0x401, 0x400, 0x4A1]
    assert not desktop.directory.exists() and desktop.closed.is_set()
    assert transactions == [(edits, declarations, 'checked')] * 3
    assert final_writes == [baseline] * 3


def test_real_offline_edit_and_declaration_are_saved_before_gui(mock_desktop, baseline):
    from gxw.ladder_lowering import fbd_topology_from_context
    from gxw.object_model import read_project_context

    desktop = mock_desktop()
    context = read_project_context(baseline)
    model = fbd_topology_from_context(context)
    model['program'] = context.program.logical_name
    model['networks'].append(dict(nodes=[dict(id='batch_contact', template='contact', symbol='M120')]))
    edits = [dict(source_name=context.program.logical_name, command=dict(model=model))]
    declarations = {context.sources.local_table: {'upserts': [dict(name='BatchFlag', data_type='BOOL')]}}
    with warm.WarmCompileSession() as session:
        receipt = batch.batch_edit_and_compile(baseline, edits=edits, declaration_edits=declarations,
                                               cpu=CPU, session=session, save_compiled=True)
        assert receipt['status'] == 'compiled', receipt
        changed = read_project_context(receipt['compiled_snapshot'])
        assert any(node.symbol == 'M120' for node in changed.program.nodes)
        assert any(row.name == 'BatchFlag'
                   for row in changed.sources.declarations[context.sources.local_table].rows)
        assert desktop.launches == [701]


@pytest.mark.parametrize('raises', [False, True])
def test_failed_offline_check_has_no_gui_or_staging(mock_desktop, monkeypatch, baseline, raises):
    desktop = mock_desktop()

    def reject(*args, **kwargs):
        if raises:
            raise GXWFormatError('invalid program')
        return None, {'source_checks': [{'status': 'failed', 'syntax': 'failed'}]}

    monkeypatch.setattr(batch, 'prepare_offline_edit', reject)
    with warm.WarmCompileSession() as session:
        result = batch.batch_edit_and_compile(baseline, edits=[], cpu=CPU, session=session)
        assert result['status'] == 'precheck_failed'
        assert result['switch_ms'] == result['compile_ms'] == 0
        assert result['phase_timings_ms'] and all(value == 0.0 for value in result['phase_timings_ms'].values())
        assert session._thread is None
    assert not desktop.launches and not desktop.commands and desktop.directory is None


@pytest.mark.parametrize('mode', ['modal', 'foreground', 'exit', 'drift', 'pid_drift', 'close_modal'])
def test_inflight_failures_do_not_replay_and_next_batch_can_recover(mock_desktop, baseline, mode):
    desktop = mock_desktop()
    with warm.WarmCompileSession() as session:
        session.compile_prechecked(baseline, cpu=CPU)
        desktop.failure = mode
        with pytest.raises(engineering.NativeEngineeringDriverError) as failure:
            session.compile_prechecked(baseline, cpu=CPU)
        observation = failure.value.observation
        assert observation['stage'] == ('switch_project' if mode == 'close_modal' else 'compile')
        assert observation['reused_warm_window'] and observation['native_operation_may_have_run']
        assert observation['ui_snapshot']['system_acp'] == 936
        if mode in ('modal', 'close_modal'):
            assert observation['ui_snapshot']['windows'][-1]['static_text']
        assert desktop.launches == [701]
        commands = desktop.commands[:]
        assert sum(message == 0x00F5 and target == 301 for _, target, message, _ in commands) == 1
        if mode != 'exit':
            with pytest.raises(engineering.NativeEngineeringDriverError):
                session.compile_prechecked(baseline, cpu=CPU)
            assert desktop.commands == commands and desktop.launches == [701]
            desktop.process.returncode = 0
        desktop.failure = None
        desktop.drift = False
        desktop.pid_drift = False
        recovered = session.compile_prechecked(baseline, cpu=CPU)
        assert recovered['compile']['pid'] == 702
        assert recovered['reused_warm_window'] is False


@pytest.mark.parametrize('language,open_title,confirm', [
    ('zh-CN', '打开工程', '是否执行全部编译？'),
    ('en', 'Open', 'Are you sure you want to Rebuild All?'),
    ('ja', 'プロジェクトを開く', '全コンパイルを実行してもよろしいですか？'),
], ids=['zh-CN', 'en-US', 'ja-JP'])
def test_localized_blank_open_and_compile_dialogs(mock_desktop, baseline, language, open_title, confirm):
    desktop = mock_desktop(language)
    desktop.check_options = True
    assert GXWorks2Finder._project_name_from_title(ui_text('application', language)) == ''
    assert engineering.native_caption('打开工程', language) == open_title
    assert ui_text('compile_confirm', language) == confirm
    with warm.WarmCompileSession() as session:
        assert session.compile_prechecked(baseline, cpu=CPU)['status'] == 'compiled'
        assert any(message == 0x00F5 and target == 502 for _, target, message, _ in desktop.commands)
    assert desktop.closed.is_set()


def test_empty_filename_after_picker_initialization_retries_field_only(mock_desktop, baseline, monkeypatch):
    desktop = mock_desktop()
    writes = []

    def set_text(hwnd, message, wparam, text, *args):
        if hwnd != desktop.summary.handle:
            writes.append(text)
            if len(writes) == 1:
                return
        desktop.set_control_text(hwnd, message, wparam, text, *args)

    monkeypatch.setattr(sys.modules['win32gui'], 'SendMessageTimeout', set_text)
    with warm.WarmCompileSession() as session:
        assert session.compile_prechecked(baseline, cpu=CPU)['status'] == 'compiled'
    assert len(writes) == 2 and writes[0] == writes[1]


def test_idle_close_and_pre_dispatch_exit_recover_without_replay(mock_desktop, baseline):
    desktop = mock_desktop()
    with warm.WarmCompileSession(idle_timeout=.1, timeout=1) as session:
        first = session.compile_prechecked(baseline, cpu=CPU)
        assert desktop.closed.wait(2)
        second = session.compile_prechecked(baseline, cpu=CPU)
        desktop.process.returncode = 1
        third = session.compile_prechecked(baseline, cpu=CPU)
        assert [entry['compile']['pid'] for entry in (first, second, third)] == [701, 702, 703]
        assert all(not entry['reused_warm_window'] for entry in (first, second, third))


@pytest.mark.parametrize('return_saved', [False, True])
def test_ladder_fb_zero_summary_cannot_override_pending_sources(mock_desktop, return_saved):
    from tests.test_gxw_offline_project import _new_ladder_fb, _simple_labelled_copy
    from gxw.offline_edit import edit_offline_project
    mock_desktop()
    raw = edit_offline_project(_simple_labelled_copy(), [_new_ladder_fb()]).data
    with warm.WarmCompileSession() as session:
        receipt = session.compile_prechecked(raw, cpu=CPU, save_compiled=return_saved)
    assert receipt['summary_counts']['Error'] == receipt['summary_counts']['Warning'] == 0
    assert receipt['status'] == 'compile_failed' and 'pending' in receipt['error']
    assert receipt['compiled_snapshot'] is None


def test_structured_fbd_zero_summary_cannot_override_pending_sources(mock_desktop):
    from tests.test_gxw_offline_project import _dual_fbd_project
    mock_desktop()
    with warm.WarmCompileSession() as session:
        receipt = session.compile_prechecked(_dual_fbd_project(), cpu='Q04UDV', save_compiled=False)
    assert receipt['summary_counts']['Error'] == receipt['summary_counts']['Warning'] == 0
    assert receipt['status'] == 'compile_failed' and 'pending' in receipt['error']
    assert receipt['compiled_snapshot'] is None


def test_ladder_fb_batch_keeps_uncalled_creation_distinct_from_converted_calls(mock_desktop):
    from tests.test_gxw_offline_project import _new_ladder_fb, _simple_labelled_copy
    mock_desktop()
    edit = _new_ladder_fb()
    edit['command'].pop('calls')
    with warm.WarmCompileSession() as session:
        result = batch.batch_edit_and_compile(_simple_labelled_copy(), edits=[edit], cpu=CPU, session=session)
    assert result['status'] == 'compiled'
    assert result['compiled_snapshot'] is None
    report = result['ladder_fb_conversion']
    row, = report['uncalled']
    assert row['change'] == 'created' and row['status'] == 'pending'
    assert report['converted'] == [] and report['matched_calls'] == 0


def test_native_compile_errors_return_real_rows_and_never_request_save(mock_desktop, baseline):
    desktop = mock_desktop()
    desktop.error_count = 1
    with warm.WarmCompileSession() as session:
        receipt = session.compile_prechecked(baseline, cpu=CPU, save_compiled=True)
        assert receipt['status'] == 'compile_failed'
        assert receipt['summary_counts']['Error'] == 1
        assert receipt['diagnostics']['rows'] == [{'severity': 'Error'}]
        assert receipt['compiled_snapshot'] is None
        assert receipt['phase_timings_ms']['save_snapshot_ms'] == 0


@pytest.mark.parametrize('returns', [True, False])
def test_open_waits_passively_for_file_picker_focus_handoff(mock_desktop, baseline, returns):
    desktop = mock_desktop()
    desktop.open_focus_transition = 2 if returns else 100
    with warm.WarmCompileSession(timeout=.3) as session:
        if returns:
            assert session.compile_prechecked(baseline, cpu=CPU)['status'] == 'compiled'
        else:
            with pytest.raises(engineering.NativeEngineeringDriverError) as raised:
                session.compile_prechecked(baseline, cpu=CPU)
            assert raised.value.observation['stage'] == 'switch_project'
            assert 0x4A1 not in [command for _, _, _, command in desktop.commands]
            desktop.process.returncode = 0


@pytest.mark.parametrize('mode', ['progress', 'gone_progress', 'unexpected_progress'])
def test_only_bound_rebuild_progress_is_observed_without_clicking(mock_desktop, baseline, mode):
    desktop = mock_desktop('en')
    desktop.failure = mode
    with warm.WarmCompileSession() as session:
        if mode != 'unexpected_progress':
            assert session.compile_prechecked(baseline, cpu=CPU)['status'] == 'compiled'
        else:
            with pytest.raises(engineering.NativeEngineeringDriverError) as raised:
                session.compile_prechecked(baseline, cpu=CPU)
            assert raised.value.observation['stage'] == 'compile'
            assert raised.value.observation['unexpected_dialogs'][0]['message'] == 'Unable to compile the project.'
            desktop.process.returncode = 0
        assert [target for _, target, message, _ in desktop.commands if message == 0x00F5] == [201, 301]


def test_close_prompt_discards_only_the_completed_managed_revision(mock_desktop, baseline):
    desktop = mock_desktop('en')
    desktop.offer_save_on_close = True
    with warm.WarmCompileSession() as session:
        for _ in range(2):
            assert session.compile_prechecked(baseline, cpu=CPU)['status'] == 'compiled'
    assert [target for _, target, message, _ in desktop.commands if message == 0x00F5] == [
        201, 301, 407, 201, 301, 407,
    ]
    assert desktop.closed.is_set()


def test_cold_readback_close_accepts_only_matching_bytes_in_the_owned_copy(mock_desktop, baseline, tmp_path):
    desktop = mock_desktop('en')
    desktop.offer_save_on_close = True
    path = tmp_path / 'cold.gxw'
    path.write_bytes(baseline)
    driver = desktop.start(SimpleNamespace(), path, CPU, 1)
    desktop.opened = path
    driver._warm_compile = False
    driver._foreground = lambda *_: None

    def close_project(command, **_options):
        desktop.post(100, 0x0111, command, 0)
        return {'window_handle': 100}

    driver._command = close_project
    with pytest.raises(engineering.NativeEngineeringDriverError, match='冷重开关闭'):
        driver.close_owned_window(cold_readback=b'foreign bytes')
    assert not desktop.commands

    driver.close_owned_window(cold_readback=baseline)
    assert [target for _, target, message, _ in desktop.commands if message == 0x00F5] == [407]
    assert desktop.closed.is_set()


def test_project_switch_waits_for_native_close_focus_handoff(mock_desktop, baseline):
    desktop = mock_desktop()
    with warm.WarmCompileSession() as session:
        session.compile_prechecked(baseline, cpu=CPU)
        desktop.close_focus_transition = 2
        result = session.compile_prechecked(baseline, cpu=CPU)
        assert result['reused_warm_window'] and result['status'] == 'compiled'


@pytest.fixture
def ui_profile_env(tmp_path, monkeypatch):
    exe = tmp_path / 'GD2.exe'
    exe.touch()
    target = GXWorks2Session(701, 100, 'MELSOFT Series GX Works2 C:/tmp/demo.gxw',
        str(exe), True, 'C:/tmp/demo.gxw', True, '12345', '1.635.0.1')
    state = SimpleNamespace(version=target.software_version, targets=[target], live_calls=[],
        title=target.title, dialogs=[dict(handle=200, process_id=701, class_name='#32770', title='Open',
            enabled=True, static_text=['Choose C:\\tmp\\demo.gxw'], controls=[
                dict(control_id=1, class_name='Button', text='Open', visible=True, enabled=True),
                dict(control_id=1152, class_name='Edit', text='C:\\tmp\\demo.gxw', visible=True, enabled=True)])])

    class Finder:
        def list_running(self, *, process_id=None):
            return [item for item in state.targets if process_id is None or item.process_id == process_id]

        def find_executable(self, *, sessions, remember):
            assert sessions == () and remember is False
            return exe

        def _file_version(self, executable):
            assert Path(executable) == exe
            return state.version

    def live(session, *, include_controls, include_uia_statusbar):
        state.live_calls.append(session.process_id)
        dialogs = state.dialogs if include_controls else [{**row, 'controls': []} for row in state.dialogs]
        return dict(foreground={'handle': 200},
            session=dict(title=state.title, project_open=True, native_ui_language='en'),
            dialogs=dialogs, statusbar=dict(status='observed', texts=[CPU, 'Chinese (Simplified)'],
                cpu_candidates=[CPU], codepage_candidates=[936, 54936]) if include_uia_statusbar else None)

    monkeypatch.setattr(ui_profile, 'GXWorks2Finder', Finder)
    monkeypatch.setattr(ui_profile, 'host_locale', lambda: dict(system_acp=936, system_ui_language=2052,
                                                              user_ui_language=2052))
    monkeypatch.setattr(ui_profile, 'read_live_ui', live)
    monkeypatch.setattr(ui_profile, 'user_data_dir', lambda: tmp_path / 'user')
    return state


def test_ui_profile_cache_miss_hit_and_stale_without_desktop_access(ui_profile_env, monkeypatch):
    state = ui_profile_env
    assert ui_profile.inspect_gxworks2_ui(mode='cache')['cache_status'] == 'miss'
    assert not ui_profile._profile_path().parent.exists()
    saved = ui_profile.save_gxworks2_ui_profile()
    assert Path(saved['profile_path']).is_file() and state.live_calls == [701]

    def no_desktop(*args, **kwargs):
        pytest.fail('cache mode accessed the desktop')

    monkeypatch.setattr(ui_profile.GXWorks2Finder, 'list_running', no_desktop)
    monkeypatch.setattr(ui_profile, 'read_live_ui', no_desktop)
    cached = ui_profile.inspect_gxworks2_ui(mode='cache')
    assert cached['cache_status'] == 'hit' and cached['live_snapshot'] is None
    assert cached['native_ui_language_observed_live'] is False
    state.version = '1.636.0.0'
    assert ui_profile.inspect_gxworks2_ui(mode='cache')['cache_status'] == 'stale'
    state.version = '1.635.0.1'
    monkeypatch.setattr(ui_profile, 'host_locale', lambda: dict(system_acp=1252, system_ui_language=2052,
                                                              user_ui_language=2052))
    assert ui_profile.inspect_gxworks2_ui(mode='cache')['cache_status'] == 'stale'


def test_ui_profile_live_target_ambiguity_and_explicit_diagnostics(ui_profile_env):
    state = ui_profile_env
    second = replace(state.targets[0], process_id=702, window_handle=101)
    state.targets.append(second)
    for call in (lambda: ui_profile.inspect_gxworks2_ui(mode='live'), ui_profile.save_gxworks2_ui_profile):
        with pytest.raises(ToolPreconditionError) as raised:
            call()
        assert raised.value.code == 'AMBIGUOUS_NATIVE_TARGET'
        assert not ui_profile._profile_path().exists()

    observed = ui_profile.inspect_gxworks2_ui(mode='live', process_id=701)
    assert observed['cache_status'] == 'miss' and observed['mode_used'] == 'live'
    assert observed['live_snapshot']['dialogs'][0]['controls'][0]['control_id'] == 1
    assert observed['live_snapshot']['statusbar']['codepage_candidates'] == [936, 54936]
    assert not ui_profile._profile_path().exists()

    ui_profile.save_gxworks2_ui_profile(process_id=701)
    explicit = ui_profile.inspect_gxworks2_ui(process_id=701, include_controls=False, include_uia_statusbar=False)
    assert explicit['cache_status'] == 'hit' and explicit['mode_used'] == 'live'
    assert explicit['live_snapshot']['dialogs'][0]['controls'] == []
    assert explicit['live_snapshot']['statusbar'] is None
    state.targets.pop()
    assert ui_profile.inspect_gxworks2_ui()['mode_used'] == 'cache'
    state.targets.clear()
    assert ui_profile.inspect_gxworks2_ui()['cache_status'] == 'hit'
    with pytest.raises(ToolPreconditionError) as raised:
        ui_profile.save_gxworks2_ui_profile()
    assert raised.value.code == 'NATIVE_NOT_RUNNING'


def test_ui_profile_save_merges_deduplicates_and_resets_only_stable_samples(ui_profile_env):
    state = ui_profile_env
    first = ui_profile.save_gxworks2_ui_profile(note='initial sample')
    second = ui_profile.save_gxworks2_ui_profile()
    assert first['sample_counts'] == second['sample_counts'] == {
        'title_patterns': 1, 'dialog_samples': 1, 'statusbar_samples': 1,
    }
    state.dialogs = [{**state.dialogs[0], 'title': 'Close'}]
    third = ui_profile.save_gxworks2_ui_profile()
    assert third['sample_counts']['dialog_samples'] == 2
    profile = ui_profile.inspect_gxworks2_ui(mode='cache')['cached_profile']
    assert profile['note'] == 'initial sample'
    assert profile['dialog_samples'][0] == {'title': 'Open', 'static_text': ['Choose <path>'],
                                            'buttons': [{'control_id': 1, 'text': 'Open'}]}
    assert 'foreground' not in profile and 'session' not in profile
    assert ui_profile.save_gxworks2_ui_profile(reset=True)['sample_counts']['dialog_samples'] == 1


@pytest.mark.skipif(
    os.name != 'nt' or os.environ.get('GXWORKS2_WARM_LIVE_TEST') != '1',
    reason='set GXWORKS2_WARM_LIVE_TEST=1 on the interactive Windows desktop',
)
def test_live_warm_compile(baseline, monkeypatch, tmp_path):
    from application.program_inspection import ProgramInspectionService
    from gxw.ladder_lowering import fbd_topology_from_context
    from gxw.object_model import read_project_context

    def gd2_pids():
        result = subprocess.check_output(
            ('tasklist', '/FI', 'IMAGENAME eq GD2.exe', '/FO', 'CSV', '/NH'),
            encoding='oem', errors='replace',
        )
        return {int(row[1]) for row in csv.reader(result.splitlines())
                if row and row[0].casefold() == 'gd2.exe'}

    def workdirs():
        return set(Path(tempfile.gettempdir()).glob('gxw2-compile-*'))

    def run_batch(number, input_device, output_device, *, save_compiled):
        model = fbd_topology_from_context(context)
        model['networks'].append(dict(
            nodes=[dict(id='input', template='input', symbol=input_device),
                   dict(id='output', template='output', symbol=output_device)],
            wires=[{'from': 'input.OUT', 'to': 'output.IN'}],
        ))
        receipt = batch.batch_edit_and_compile(baseline,
            edits=[dict(source_name=context.program.logical_name, command=dict(model=model))],
            declaration_edits={context.sources.local_table: {
                'upserts': [dict(name=f'WarmFlag{number}', data_type='BOOL')]}},
            cpu=CPU, session=session, save_compiled=save_compiled)
        print(f'Batch {number}')
        pprint({**{key: receipt[key] for key in ('status', 'revision_path', 'offline_ms', 'switch_ms',
                                                'compile_ms', 'phase_timings_ms', 'reused_warm_window')},
                'pid': (receipt.get('compile') or {}).get('pid'),
                'identity': (receipt.get('compile') or {}).get('identity'),
                'summary_counts': receipt.get('summary_counts'),
                'diagnostics': receipt.get('diagnostics'),
                'compiled_snapshot_bytes': len(receipt.get('compiled_snapshot') or b'')})
        assert receipt['status'] == 'compiled', receipt.get('compile') or receipt
        assert receipt['summary_counts']['Error'] == 0, receipt['compile']
        assert Path(receipt['revision_path']).name == f'rev-{number:04d}.gxw'
        return receipt

    assert not gd2_pids(), 'close the existing GX Works2 instance before the live test'
    monkeypatch.setenv('PLC_AI_DATA_DIR', str(tmp_path / 'user-data'))
    finder = GXWorks2Finder()
    executable = finder.find_executable(sessions=(), remember=False)
    assert executable is not None and finder._file_version(str(executable)) == '1.635.0.1'
    print(f'GX Works2 executable {executable}')
    existing_workdirs = workdirs()
    context = read_project_context(baseline)
    session = warm.WarmCompileSession()
    inspection = ProgramInspectionService()
    try:
        with session:
            rejected = batch.batch_edit_and_compile(baseline, edits=[dict(
                source_name=context.program.logical_name, command=dict(model={'program': 'wrong-source'}))],
                cpu=CPU, session=session)
            assert rejected['status'] == 'precheck_failed', rejected
            assert rejected['reused_warm_window'] is False
            assert not gd2_pids() and workdirs() == existing_workdirs
            print(f'Offline rejection {rejected["error"]}')

            cold = run_batch(1, 'M120', 'M122', save_compiled=True)
            process = session._process()
            pid = cold['compile']['pid']
            assert gd2_pids() == {pid}
            assert process.pid == pid and cold['reused_warm_window'] is False
            assert cold['compiled_snapshot']
            saved = read_project_context(cold['compiled_snapshot'])
            assert any(node.symbol == 'M120' for node in saved.program.nodes)
            assert any(row.name == 'WarmFlag1'
                       for row in saved.sources.declarations[context.sources.local_table].rows)

            live = inspection.inspect_gxworks2_ui(mode='live', process_id=pid)
            profile_receipt = inspection.save_gxworks2_ui_profile()
            cached = inspection.inspect_gxworks2_ui(mode='cache')
            print('Live and cached UI diagnostics')
            pprint(dict(live=live, profile_receipt=profile_receipt, cached=cached))
            assert live['cache_status'] == 'miss' and live['live_snapshot']['session']['process_id'] == pid
            statusbar = live['live_snapshot']['statusbar']
            assert statusbar['status'] == 'observed' and CPU in statusbar['cpu_candidates']
            assert 936 in statusbar['codepage_candidates']
            assert Path(profile_receipt['profile_path']).parent == tmp_path / 'user-data'
            assert cached['cache_status'] == 'hit' and cached['live_snapshot'] is None
            assert cached['fingerprint'] == live['fingerprint'] == profile_receipt['fingerprint']

            reused = run_batch(2, 'M121', 'M123', save_compiled=False)
            assert reused['reused_warm_window'] is True
            assert reused['compile']['pid'] == pid and gd2_pids() == {pid}
            assert Path(reused['revision_path']).parent == Path(cold['revision_path']).parent
            closing = perf_counter()
        print(f'close_session_ms {((perf_counter() - closing) * 1000):.3f}')
    except engineering.NativeEngineeringDriverError as error:
        print('GX Works2 native failure observation')
        pprint(error.observation)
        raise
    finally:
        print(f'Post-session GD2 PIDs {gd2_pids()}')
        print(f'Post-session workdirs {workdirs() - existing_workdirs}')
    assert process.poll() == 0
    assert not gd2_pids() and workdirs() == existing_workdirs
