# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Foreground Win32 transport for the verified GX Works2 physical ladder editor."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

from gxw.native_locale import ui_text

from .engineering_observations import _native_focus
from .live_ladder import LiveLadderDiffError
from .live_ladder_local import Block, BlockLayout, ListRow, LocalLadderUnsupported
from .live_ladder_ui import _EDITOR_TEXT, _UNCONVERTED_NOTICE
from .native_locale import native_menu_command, standard_yes_no_captions


MID_DATA = "SWnDN-GPPW2 MLDWnd::MidData"
SPREAD = "SPR32AU70_SpreadSheet"
_CAPTIONS = {
    "en": (("Edit", "Easy Edit", "Edit List for Ladder Block"), "Edit List of Ladder Block", "Enter List",
           r"contains END instruction.*display the list"),
    "zh-CN": (("编辑", "简易编辑", "梯形图块列表编辑"), "梯形图块列表编辑", "列表输入",
              r"梯形图块.*包含\s*END.*无法编辑列表.*是否显示列表"),
    "ja": (("編集", "簡易編集", "回路ブロックのリスト編集"), "回路ブロックのリスト編集", "リスト入力",
           r"回路ブロック.*END.*含まれている.*リスト.*編集できません.*リストを表示"),
}
_OPEN_SECURITY_NOTICE = (
    "试图打开的工程为未设置安全性检查的工程。 是否打开该工程？ "
    "※可从以下选项将安全性检查设置为启用。 "
    "[工具]-[选项]的[工程]-[通用设置]内的项目[启用工程的安全性检查]"
)
_SHORTCUT_NOTICE_BITS = (
    "是否更改以下菜单的快捷键？", "F2:写入模式", "Shift+F2:读取模式",
    "F3:监视模式", "Shift+F3:监视(写入模式)",
)


def _fail(code, message):
    raise LiveLadderDiffError(code, message)


def _poll(observe, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = observe()
        if result:
            return result
        time.sleep(.025)
    _fail("local_block_timeout", "GX Works2 未及时确认原生梯块操作。")


def _pid(handle):
    import win32process

    return win32process.GetWindowThreadProcessId(handle)[1] if handle else None


def _new_sequence(before, after):
    return 0 < (after - before) % (2 ** 32) < 2 ** 31


class _Clipboard:
    def __init__(self, owner):
        import win32clipboard as api

        self.api = api
        self.owner = owner
        self.sequence = None
        self.modified = False
        self.mid = api.RegisterClipboardFormat(MID_DATA)
        self.text_formats = {api.CF_TEXT, api.CF_UNICODETEXT, api.CF_OEMTEXT, api.CF_LOCALE}

    @contextmanager
    def open(self):
        from pywintypes import error

        def acquire():
            try:
                self.api.OpenClipboard(self.owner)
            except error as failure:
                if failure.winerror != 5:
                    raise
                return False
            return True

        _poll(acquire, .75)
        try:
            yield
        finally:
            self.api.CloseClipboard()

    def _text(self):
        api = self.api
        fields = {}
        fmt = api.EnumClipboardFormats(0)
        while fmt:
            if fmt not in self.text_formats:
                raise LocalLadderUnsupported("系统剪贴板含无法完整还原的非纯文本格式。")
            fields[fmt] = api.GetClipboardData(fmt)
            fmt = api.EnumClipboardFormats(fmt)
        return fields

    def snapshot(self):
        with self.open():
            original = self._text()
            self.sequence = self.api.GetClipboardSequenceNumber()
        self.require()
        return original

    def require(self, pid=None):
        api = self.api
        if (api.GetClipboardSequenceNumber() != self.sequence
                or (pid is not None and _pid(api.GetClipboardOwner()) != pid)):
            _fail("clipboard_changed", "系统剪贴板序列号或进程归属已变。")

    def capture(self, pid, focused, *, native=False):
        api = self.api
        fmt = self.mid if native else api.CF_UNICODETEXT

        def changed():
            focused()
            return _new_sequence(self.sequence, api.GetClipboardSequenceNumber())

        _poll(changed, .85)
        with self.open():
            focused()
            owner = api.GetClipboardOwner()
            if _pid(owner) != pid:
                _fail("clipboard_changed", "剪贴板更新不属于已绑定的 GX Works2 进程。")
            self.modified = True
            self.sequence = api.GetClipboardSequenceNumber()
            if not api.IsClipboardFormatAvailable(fmt):
                _fail("invalid_clipboard_format", "原生 Copy 的数据格式与当前选区不符。")
            result = True if native else api.GetClipboardData(fmt)
            # Delayed rendering may advance the sequence during GetClipboardData.
            self.sequence = api.GetClipboardSequenceNumber()
        self.require(pid)
        focused()
        return result

    def restore(self, original):
        if not self.modified:
            return ("unchanged" if self.sequence == self.api.GetClipboardSequenceNumber()
                    else "changed_externally")
        api = self.api
        try:
            with self.open():
                if api.GetClipboardSequenceNumber() != self.sequence:
                    return "changed_externally"
                api.EmptyClipboard()
                for fmt, data in original.items():
                    if isinstance(data, str):
                        api.SetClipboardText(data, fmt)
                    else:
                        api.SetClipboardData(fmt, data)
                return "restored" if self._text() == original else "restore_unconfirmed"
        except Exception:
            return "restore_unconfirmed"


def _launch_donor(executable, project):
    # DAO for the x86 IDE resolves CommonProgramFiles from its inherited
    # environment. Set that child's x86 paths without changing system settings.
    env = os.environ.copy()
    for name in ("COMMONPROGRAMFILES", "PROGRAMFILES"):
        if value := env.get(name + "(X86)"):
            env[name] = value
    return subprocess.Popen([str(executable), str(project)], cwd=executable.parent, env=env)


def _acknowledge_owned_open(window, session, dialog):
    """Handle only the observed prompts while opening an owned disposable project."""
    import win32gui as gui

    if (gui.GetClassName(dialog) != "#32770" or _pid(dialog) != session.process_id
            or not gui.IsWindowVisible(dialog) or not gui.IsWindowEnabled(dialog)
            or gui.GetAncestor(dialog, 3) != session.window_handle
            or gui.GetWindowText(dialog).strip() != ui_text("application", "zh-CN")):
        return False
    content = " ".join(" ".join(window._read_control_text(item).split())
                       for item in window._children_with_class(dialog, "Static")).strip()
    opening = content == _OPEN_SECURITY_NOTICE
    shortcut = all(fragment in content for fragment in _SHORTCUT_NOTICE_BITS)
    if not (opening or shortcut):
        return False
    buttons = [(gui.GetDlgCtrlID(item), item) for item in window._children_with_class(dialog, "Button")
               if _pid(item) == session.process_id and gui.IsWindowEnabled(item)]
    pairs = [(yes, no) for affirmative, yes in buttons for negative, no in buttons
             if (shortcut or (affirmative, negative) == (6, 7))
             and standard_yes_no_captions(gui.GetWindowText(yes), gui.GetWindowText(no))]
    if len(pairs) != 1:
        return False
    (yes, no), = pairs
    # Open the isolated file, or decline the optional global shortcut change.
    gui.PostMessage(yes if opening else no, 0x00F5, 0, 0)
    return True


def _wait_owned_project(window, process, project):
    if (len(process.args) != 2 or Path(process.args[1]).resolve() != project.resolve()
            or not project.is_file()):
        _fail("invalid_donor", "受管 GX Works2 未绑定到独立工程文件。")
    acknowledged = set()

    def ready():
        if process.poll() is not None:
            _fail("invalid_donor", "受管 GX Works2 在打开工程前已退出。")
        current = window._finder.find_running(process_id=process.pid)
        if current is None:
            return None
        dialogs = window._dialogs(current)
        if dialogs:
            if len(dialogs) == 1 and dialogs[0] not in acknowledged:
                dialog, = dialogs
                if _acknowledge_owned_open(window, current, dialog):
                    acknowledged.add(dialog)
            return None
        return current if current.project_open else None

    return _poll(ready, 20)


def _wait_owned_editor(window, session, project, program):
    acknowledged = set()
    target, ready_since = None, None

    def ready():
        nonlocal target, ready_since
        dialogs = window._dialogs(session)
        if dialogs:
            ready_since = None
            if len(dialogs) == 1 and dialogs[0] not in acknowledged:
                dialog, = dialogs
                if _acknowledge_owned_open(window, session, dialog):
                    acknowledged.add(dialog)
            return None
        if target is None:
            try:
                target = window.inspect_live_ladder_target(
                    session, project_path=project, program_name=program, activate=True)
            except LiveLadderDiffError as error:
                if error.code != "window_busy":
                    raise
                return None
        now = time.monotonic()
        ready_since = now if ready_since is None else ready_since
        if now - ready_since < .25:
            return None
        window._bound(session, target)
        return target

    return _poll(ready, 12)


def _exit_donor(process, session):
    import win32gui

    if process.poll() is not None:
        return "already_exited"
    if session and _pid(session.window_handle) == process.pid:
        win32gui.PostMessage(session.window_handle, 0x0010, 0, 0)  # WM_CLOSE
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        else:
            return "closed"
    # Only the owned Popen process can be terminated. A donor is read-only
    # from this controller's perspective, and receives no save command.
    process.terminate()
    process.wait(timeout=4)
    return "terminated"


class LocalLadderWindow:
    def __init__(self, window, session, target, *, project=None):
        self.window = window
        self.session = session
        self.target = target
        self.project = project
        self.storage_context = project.token_storage_context() if project else None
        self.clipboard_status = "unchanged"
        self.donor_receipt = {}
        self.clip = None
        self._list_command = None
        self._menu_path, self._list_title, self._enter_title, self._end_prompt = _CAPTIONS[target.language]

    @contextmanager
    def clipboard(self):
        import win32gui

        owner = win32gui.CreateWindowEx(0, "Static", "", 0, 0, 0, 0, 0, -3, 0, 0, None)
        try:
            self.clip = _Clipboard(owner)
            original = self.clip.snapshot()
            try:
                yield
            finally:
                self.clipboard_status = self.clip.restore(original)
        finally:
            win32gui.DestroyWindow(owner)

    def _editor(self):
        import win32gui as gui

        views = [handle for handle in self.window._children_with_class(self.target.document, "AfxFrameOrView70u")
                 if gui.GetDlgCtrlID(handle) == 59648 and _pid(handle) == self.session.process_id]
        if len(views) != 1:
            raise LocalLadderUnsupported("无法唯一确认简单梯形图的原生编辑视图。")
        return views[0]

    def _focus(self, top, control):
        import win32gui as gui

        if (gui.GetForegroundWindow() != top or _native_focus(top) != control
                or _pid(top) != self.session.process_id or _pid(control) != self.session.process_id
                or not gui.IsWindowVisible(control) or not gui.IsWindowEnabled(control)
                or not gui.IsChild(top, control)):
            _fail("focus_changed", "前台焦点已离开已绑定的梯形图控件。")

    def _activate_window(self, top, control=None):
        import ctypes
        import win32gui as gui
        import win32process

        frame = self.session.window_handle
        foreground = gui.GetForegroundWindow()
        if not foreground or _pid(frame) != self.session.process_id or (
                control is not None and not gui.IsChild(self.target.document, control)):
            _fail("focus_changed", "无法确认可用的前台桌面和目标梯形图控件。")
        if top != frame and not self._owned_modal(top):
            _fail("unexpected_dialog", "无法激活未绑定的原生对话框。")
        api = ctypes.windll.user32
        current = ctypes.windll.kernel32.GetCurrentThreadId()
        threads = {win32process.GetWindowThreadProcessId(handle)[0] for handle in (top, foreground)}
        attached = []
        try:
            for thread in threads - {current}:
                if api.AttachThreadInput(current, thread, True):
                    attached.append(thread)
            if gui.IsIconic(frame):
                gui.ShowWindow(frame, 9)  # SW_RESTORE
            if gui.GetForegroundWindow() != top:
                api.SetForegroundWindow(top)
            _poll(lambda: gui.GetForegroundWindow() == top, .5)
            if control is not None:
                api.SetFocus(control)
        finally:
            for thread in reversed(attached):
                api.AttachThreadInput(current, thread, False)
        if control is not None:
            self._focus(top, control)

    def _foreground_editor(self, *, activate=False):
        import win32gui as gui

        self.window._bound(self.session, self.target)
        top = self.session.window_handle
        if self.window._dialogs(self.session) or not gui.IsWindowEnabled(top):
            _fail("window_busy", "活动工程有未完成的原生对话框。")
        view = self._editor()
        if activate and (gui.GetForegroundWindow() != top or _native_focus(top) != view):
            self._activate_window(top, view)
        self._focus(top, view)
        return view

    def _keys(self, top, control, keys):
        from pywinauto.keyboard import send_keys

        self._focus(top, control)
        send_keys(keys, pause=.015, vk_packet=False)

    def _owned_modal(self, handle):
        import win32gui as gui

        if not handle or not gui.IsWindow(handle):
            return False
        try:
            return (gui.GetClassName(handle) == "#32770"
                    and _pid(handle) == self.session.process_id
                    and gui.IsWindowVisible(handle)
                    and gui.IsWindowEnabled(handle)
                    and gui.GetAncestor(handle, 3) == self.session.window_handle)
        except gui.error:
            if not gui.IsWindow(handle):
                return False
            raise

    def _modal_ready(self, handle):
        import win32gui as gui

        return self._owned_modal(handle) and gui.GetForegroundWindow() == handle

    def _modal(self, handle):
        if not self._modal_ready(handle):
            _fail("unexpected_dialog", "无法确认当前原生对话框的工程归属。")

    def _button(self, handle, identifier):
        import win32gui as gui

        self._modal(handle)
        buttons = [child for child in self.window._children_with_class(handle, "Button")
                   if gui.GetDlgCtrlID(child) == identifier and _pid(child) == self.session.process_id
                   and gui.IsWindowEnabled(child)]
        if len(buttons) != 1:
            _fail("unexpected_dialog", "原生对话框缺少唯一的已知操作按钮。")
        return buttons[0]

    def _press(self, handle, identifier, dispatch=None):
        import win32gui as gui

        button = self._button(handle, identifier)
        if dispatch:
            dispatch()
        gui.PostMessage(button, 0x00F5, 0, 0)  # BM_CLICK

    def _active_modal(self, *, allow_end=False):
        import win32gui as gui

        active = gui.GetForegroundWindow()
        if not self._modal_ready(active):
            return None
        title = gui.GetWindowText(active).strip()
        if not title:
            return None
        if title in {ui_text("application", self.target.language), "MELSOFT Series GX Works2", "MELSOFT系列 GX Works2"}:
            text = " ".join(" ".join(self.window._read_control_text(child).split())
                            for child in self.window._children_with_class(active, "Static")).strip()
            if not text:
                return None  # MFC can foreground the modal before creating its message controls.
            if _UNCONVERTED_NOTICE.search(text):
                if not any(gui.GetDlgCtrlID(child) == 7 and gui.IsWindowEnabled(child)
                           for child in self.window._children_with_class(active, "Button")):
                    return None
                self._press(active, 7)  # IDNO, preserve all edits
                _poll(lambda: not gui.IsWindowVisible(active) and gui.IsWindowEnabled(self.session.window_handle))
                _fail("unconverted_program", "程序存在未转换梯形图，已选择 No 保留草稿。")
            if allow_end and re.search(self._end_prompt, text, re.I):
                if not any(gui.GetDlgCtrlID(child) == 6 and gui.IsWindowEnabled(child)
                           for child in self.window._children_with_class(active, "Button")):
                    return None
                self._press(active, 6)  # Read-only list, no program mutation
                _poll(lambda: not gui.IsWindowVisible(active))
                return None
        return active, title

    def _wait_modal(self, titles, *, allow_end=False, closing=None, read_list=False, list_transition=None):
        import win32gui as gui

        def matches(title):
            return title in titles or (read_list and re.fullmatch(
                re.escape(self._list_title) + r"\s*[（(][^）)]+[）)]", title))

        def check():
            result = self._active_modal(allow_end=allow_end)
            if not result:
                # A dialog can finish creation while Windows leaves its
                # owner foreground. Activate only the one expected modal of
                # this exact frame, with no input sent to the former focus.
                candidates = [handle for handle in self.window._dialogs(self.session)
                              if handle != closing and self._owned_modal(handle)
                              and matches(gui.GetWindowText(handle).strip())]
                if len(candidates) == 1 and gui.GetForegroundWindow() != candidates[0]:
                    self._activate_window(candidates[0])
                    result = self._active_modal(allow_end=allow_end)
            if result and result[0] == closing:
                return None
            if result == (list_transition, self._list_title):
                # Enter List can close before the parent updates its dirty title.
                return None
            if result and not matches(result[1]):
                _fail("unexpected_dialog", f"GX Works2 显示了不同的原生对话框：{result[1]}。")
            return result

        return _poll(check)

    def _wait_editor(self, *, closing=None, refocus=False):
        import win32gui as gui

        frame, view = self.session.window_handle, self._editor()
        ready_since = None

        def ready():
            nonlocal ready_since
            active = self._active_modal()
            if active and active[0] != closing:
                _fail("unexpected_dialog", f"梯形图操作后出现原生对话框：{active[1]}。")
            if (active or gui.GetForegroundWindow() != frame or not gui.IsWindowEnabled(frame)
                    or self.window._dialogs(self.session)):
                ready_since = None
                return False
            # Jump can briefly return focus to the frame while creating the
            # unconverted-ladder warning. Wait for the dialog transition.
            now = time.monotonic()
            ready_since = now if ready_since is None else ready_since
            return now - ready_since >= .075 and (refocus or _native_focus(frame) == view)

        _poll(ready)
        if self.window._mdi_state(self.session)[1] != self.target.document:
            _fail("stale_target", "原生操作后活动梯形图文档已改变。")
        if refocus and gui.GetForegroundWindow() == frame and _native_focus(frame) != view:
            self._activate_window(frame, view)
        self._focus(frame, view)
        return view

    def _control(self, dialog, name):
        def ready():
            if not self._modal_ready(dialog):
                return None
            controls = self.window._children_with_class(dialog, name)
            if len(controls) > 1:
                _fail("unexpected_dialog", f"原生对话框的 {name} 控件不唯一。")
            return controls[0] if controls and _native_focus(dialog) == controls[0] else None

        control = _poll(ready)
        self._focus(dialog, control)
        return control

    def _value(self, control):
        return self.window._application(self.session, backend="uia").window(handle=control).wrapper_object().iface_value

    def total_steps(self):
        import win32gui as gui

        self.window._bound(self.session, self.target)
        caption = gui.GetWindowText(self.target.document)
        suffix = re.escape(_EDITOR_TEXT[self.target.language].step_suffix)
        match = re.search(rf"(\d+)\s*{suffix}s?$", caption, re.I)
        if not match:
            _fail("unbound_document", "无法读取目标梯形图的原生程序步数。")
        return int(match[1])

    def assert_total(self, expected):
        if self.total_steps() != expected:
            _fail("program_steps_changed", "原生编辑器步数与预期不一致。")

    def _jump(self, step, *, activate=False):
        import ctypes

        frame = self.session.window_handle
        view = self._foreground_editor(activate=activate)
        self._keys(frame, view, "^g")
        dialog, _ = self._wait_modal({ui_text("dialog_jump", self.target.language)})
        control = self._control(dialog, "Edit")
        value = ctypes.create_unicode_buffer(str(step))
        if (not self.window._send_with_timeout(control, 0x000C, 0, ctypes.addressof(value))
                or self.window._read_control_text(control) != str(step)):
            _fail("unexpected_dialog", "Jump 输入框未保留预期步号。")
        self._keys(dialog, control, "{ENTER}")
        return self._wait_editor(closing=dialog, refocus=True)

    def _open_list(self, step):
        import win32gui as gui

        self._jump(step, activate=True)
        if self._list_command is None:
            from gxw.models import GXWFormatError

            try:
                self._list_command = native_menu_command(self.session, self._menu_path)
            except (OSError, GXWFormatError) as error:
                raise LocalLadderUnsupported("当前梯形图未确认原生梯块列表菜单。") from error
        gui.PostMessage(self.session.window_handle, 0x0111, self._list_command, 0)  # WM_COMMAND
        return self._wait_modal({self._list_title}, allow_end=True, read_list=True)

    def _copy(self, top, control, *, native=False):
        self.clip.require()
        self._keys(top, control, "^c")
        return self.clip.capture(self.session.process_id, lambda: self._focus(top, control), native=native)

    def _read_list(self, dialog, spread):
        self._keys(dialog, spread, "^{HOME}^+{END}")
        return Block.parse(self._copy(dialog, spread))

    @contextmanager
    def _list(self, step):
        import win32gui as gui

        dialog, title = self._open_list(step)
        try:
            yield dialog, self._control(dialog, SPREAD), title
        finally:
            if gui.IsWindowVisible(dialog) and gui.GetForegroundWindow() == dialog:
                self._press(dialog, 2)  # IDCANCEL, discard changes to the list itself
                self._wait_editor(closing=dialog, refocus=True)

    def read(self, step):
        with self._list(step) as (dialog, spread, _):
            block = self._read_list(dialog, spread)
        if not block.start <= step <= block.rows[-1].step:
            # Jump into the operands of a multi-step instruction lands on the
            # containing block. A different earlier/later block is stale.
            layout = BlockLayout(self.target.cpu, self.target.codepages, self.storage_context)
            last = block.rows[-1]
            if step < block.start or step >= last.step + max(layout.width_options(last)):
                _fail("stale_instruction", "Jump 回读的原生梯块未覆盖预期步号。")
        return block

    def edit_list(self, old, offset, operation, replacement, dispatch):
        with self._list(old.start) as (dialog, spread, title):
            if title != self._list_title:
                _fail("unsupported_edit", "目标梯块仅允许读取。")
            old.check(self._read_list(dialog, spread))
            self._keys(dialog, spread, "^{HOME}")
            if offset:
                self._keys(dialog, spread, f"{{DOWN {offset}}}")
            row = old.rows[offset]
            if Block.parse(self._copy(dialog, spread)).rows != (row,):
                _fail("stale_instruction", "待编辑的原生列表行与预期不同。")
            if operation == "delete_instruction":
                self._keys(dialog, spread, "{DELETE}")
            else:
                if operation == "insert_instruction":
                    self._keys(dialog, spread, "+{INSERT}")
                self._keys(dialog, spread, "{ENTER}")
                entry, _ = self._wait_modal({self._enter_title})
                try:
                    control = self._control(entry, "Edit")
                    value = self._value(control)
                    expected = {row.enter_text} if operation == "replace_instruction" else {"", "NOP"}
                    if value.CurrentValue not in expected:
                        _fail("stale_instruction", "Enter List 的原始 Unicode 指令与预期不同。")
                    entered = ListRow(row.step, replacement).enter_text
                    value.SetValue(entered)
                    if value.CurrentValue != entered:
                        _fail("unexpected_dialog", "Enter List 未保留拟提交的 Unicode 指令。")
                    self._press(entry, 1)
                    self._wait_modal({self._list_title + " *"}, closing=entry, list_transition=dialog)
                finally:
                    if self._active_modal() == (entry, self._enter_title):
                        self._press(entry, 2)
                        self._wait_modal({self._list_title, self._list_title + " *"}, closing=entry)
            current, _ = self._wait_modal({self._list_title + " *"}, list_transition=dialog)
            if current != dialog:
                _fail("unexpected_dialog", "梯块列表窗口已改变。")
            self._press(dialog, 1, dispatch)
            self._wait_editor(closing=dialog, refocus=True)

    def _gutter(self, step, *, activate=False):
        view = self._jump(step, activate=activate)
        self._keys(self.session.window_handle, view, "{LEFT}")
        return view

    def copy_block(self, step):
        view = self._gutter(step, activate=True)
        self._copy(self.session.window_handle, view, native=True)

    def cut(self, step, dispatch):
        # Jump must succeed without an unconverted-program dialog, even if a
        # preceding list read already found the program clean.
        view = self._gutter(step)
        frame = self.session.window_handle
        self._copy(frame, view, native=True)
        self.clip.require(self.session.process_id)
        dispatch()
        self._keys(frame, view, "^x")
        self._wait_editor()
        self.clip.capture(self.session.process_id, lambda: self._focus(frame, view), native=True)

    def paste(self, step, donor_pid, expected_total, dispatch):
        view = self._gutter(step, activate=True)
        self.assert_total(expected_total)
        self.clip.require(donor_pid)
        dispatch()
        self._keys(self.session.window_handle, view, "^v")
        self._wait_editor()

    @contextmanager
    def donor(self, expected):
        with TemporaryDirectory(prefix="gxworks-ladder-donor-") as root:
            project = Path(root) / "donor.gxw"
            data, program = self._donor_source(expected)
            project.write_bytes(data)
            process = _launch_donor(Path(self.session.executable), project)
            self.donor_receipt["donor_pid"] = process.pid
            session = None
            try:
                window = type(self.window)(self.window._finder, program=program)
                session = _wait_owned_project(window, process, project)
                target = _wait_owned_editor(window, session, project, program)
                if (target.cpu, target.software_version, target.language) != (
                    self.target.cpu, self.target.software_version, self.target.language
                ):
                    _fail("invalid_donor", "供体和接收端的原生 CPU、版本或语言不同。")
                donor = window.local_ladder(session, target)
                if donor.storage_context != self.storage_context:
                    raise LocalLadderUnsupported("供体与接收端的原生软元件分配不同。")
                donor.clip = self.clip
                expected.shift(-expected.start).check(donor.read(0), normalize_devices=True)
                yield donor
            finally:
                self.donor_receipt["donor_exit"] = _exit_donor(process, session)
                self.donor_receipt["donor_exited"] = process.poll() is not None

    def _donor_source(self, expected):
        from gxw.ladder_program_writer import build_ladder_project
        from gxw.models import GXWFormatError
        from gxw.offline_project import edit_ladder_project, read_ordered_program

        rows, entries = [], []
        for row in expected.rows:
            instruction = row.instruction
            if instruction:
                rows.append(instruction)
                entries.append(SimpleNamespace(mnemonic=instruction["op"], operands=instruction["args"],
                                               note=row.annotation))
            if row.note:
                kind = "note" if instruction else "statement"
                rows.append({"kind": kind, "text": row.annotation, "flag": 0})
                if not instruction:
                    entries.append(SimpleNamespace(kind=kind, text=row.annotation))
        try:
            if len(self.project.sources()) != 1:
                data = build_ladder_project(SimpleNamespace(entries=entries),
                                            plc_model=self.target.cpu, device_comments={})
                return data.data, data.program
            program = self.target.program_name
            listing = read_ordered_program(self.project, program)["listing"]
            ends = [index for index, record in enumerate(listing.records)
                    if getattr(record, "mnemonic", None) == "END"]
            if len(ends) != 1:
                raise GXWFormatError("供体程序没有唯一的 END。")
            end, = ends
            edits = [{"operation": "delete", "record_index": index}
                     for index in range(len(listing.records)) if index != end]
            edits.append({"operation": "insert_before", "record_index": end,
                          "expected": {"op": "END", "args": []}, "instructions": rows})
            result = edit_ladder_project(self.project.raw, program, edits, source_bound=True)
            return result.data, program
        except GXWFormatError as error:
            raise LocalLadderUnsupported(f"无法为该工程构造只有新梯块的隔离供体：{error}") from error
