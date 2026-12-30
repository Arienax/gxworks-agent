# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Windows bindings for the active GX Works3 MDI document."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import time

from plc.gx3_support import gx3_previously_verified

from .live import GX3LiveError, _EDITOR_CLASS_PREFIX, _normalize, _program, _project_caption


def _windows():
    if os.name != "nt":
        raise GX3LiveError("GX3_LIVE_WINDOWS_REQUIRED", "活动 GX Works3 编辑器需要 Windows 桌面。")
    try:
        import win32gui
        import win32process
        import win32con
        import win32event
        import pywinauto
    except ImportError as exc:
        raise GX3LiveError("GX3_LIVE_DEPENDENCIES_UNAVAILABLE", "活动编辑器需要 pywin32 和 pywinauto。") from exc
    return win32gui, win32process, win32con, win32event, pywinauto


class GxWorks3Window:
    def __init__(self, process_id, project_path, program, language):
        from gx3.container import check_project_access
        from gx3.models import GX3FormatError, GX3ProtectionError

        if type(process_id) is not int or process_id <= 0 or not isinstance(program, str) or not program.strip():
            raise GX3LiveError("GX3_LIVE_TARGET_REQUIRED", "须指定 GX Works3 进程 PID 和活动程序名。")
        path = Path(project_path)
        if not path.is_absolute() or path.suffix.casefold() != ".gx3" or not path.is_file():
            raise GX3LiveError("GX3_LIVE_PATH_REQUIRED", "须指定存在的 .gx3 工程绝对路径。")
        self.path = path.resolve()
        try:
            check_project_access(self.path)
        except GX3ProtectionError as error:
            raise GX3LiveError(error.code, str(error)) from None
        except GX3FormatError:
            raise GX3LiveError("GX3_PROTECTION_UNKNOWN", "无法确认活动工程的块口令状态。") from None
        self.pid, self.program_name, self.language = process_id, program, language
        self.gui, self.process, self.con, self.event, self.pywinauto = _windows()
        self._file_use = None
        self._bound_page = None
        self._lock = None
        self._owns_lock = False

    def __enter__(self):
        import pywintypes
        from gxworks2.finder import GXWorks2Finder

        try:
            self._lock = self.event.CreateMutex(None, False, "Local\\GXWorksAgent.GXWorks3.LiveEditor")
            self._owns_lock = self.event.WaitForSingleObject(self._lock, 0) in (
                self.event.WAIT_OBJECT_0, self.event.WAIT_ABANDONED)
            if not self._owns_lock:
                raise GX3LiveError("GX3_LIVE_BUSY", "已有一个 GX Works3 活动编辑器操作正在执行。")
            kernel = ctypes.windll.kernel32
            image = GXWorks2Finder._process_image(kernel, self.pid)
            self.started = GXWorks2Finder._process_started(kernel, self.pid)
            if not self.started or Path(image).name.casefold() != "gxw3.exe":
                raise GX3LiveError("GX3_LIVE_PROCESS_MISMATCH", "指定 PID 无法绑定到 GXW3.exe。")
            self.software_version = GXWorks2Finder._file_version(image) or None
            frames = []

            def collect(hwnd, _):
                if (self.gui.IsWindowVisible(hwnd) and self.gui.GetClassName(hwnd) == "GXW3FrameWnd"
                        and self._pid(hwnd) == self.pid):
                    frames.append(hwnd)
                return True

            self.gui.EnumWindows(collect, None)
            if len(frames) != 1:
                raise GX3LiveError("GX3_LIVE_FRAME_UNCONFIRMED", "指定进程没有唯一可见的 GX Works3 主窗口。")
            self.frame = frames[0]
            clients = [hwnd for hwnd in self._children(self.frame) if self.gui.GetClassName(hwnd) == "MDIClient"]
            if len(clients) != 1:
                raise GX3LiveError("GX3_LIVE_MDI_UNCONFIRMED", "主窗口没有唯一的 MDIClient 程序文档容器。")
            self.client = clients[0]
            self._bound_page = self.assert_target()
            return self
        except pywintypes.error as exc:
            self.__exit__(None, None, None)
            raise GX3LiveError("GX3_LIVE_WINDOW_UNAVAILABLE", "无法访问指定的 GX Works3 主窗口。") from exc
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        if self._file_use is not None:
            self._file_use.close()
            self._file_use = None
        if self._lock is not None:
            if self._owns_lock:
                self.event.ReleaseMutex(self._lock)
            self._lock.Close()
            self._lock = None

    def _pid(self, hwnd):
        return self.process.GetWindowThreadProcessId(hwnd)[1]

    def _children(self, parent):
        hwnd = self.gui.GetWindow(parent, self.con.GW_CHILD)
        while hwnd:
            yield hwnd
            hwnd = self.gui.GetWindow(hwnd, self.con.GW_HWNDNEXT)

    def _owns_path(self):
        from gxworks2.engineering_errors import NativeEngineeringDriverError
        from gxworks2.engineering_files import _NativeFileUse

        try:
            if self._file_use is None:
                self._file_use = _NativeFileUse(self.path)
            return self._file_use.owns(self.pid, self.started)
        except (OSError, NativeEngineeringDriverError) as exc:
            raise GX3LiveError("GX3_LIVE_FILE_OWNER_UNAVAILABLE", "缩略标题需要核对 Windows 工程文件占用。") from exc

    def assert_target(self, *, allow_modal=False):
        from gxworks2.finder import GXWorks2Finder

        if (not self.gui.IsWindow(self.frame) or self._pid(self.frame) != self.pid
                or GXWorks2Finder._process_started(ctypes.windll.kernel32, self.pid) != self.started
                or not self.gui.IsWindow(self.client) or self.gui.GetParent(self.client) != self.frame):
            raise GX3LiveError("GX3_LIVE_WINDOW_CHANGED", "GX Works3 进程或主窗口已改变。")
        caption = _project_caption(self.gui.GetWindowText(self.frame), self.path, self._owns_path)
        if caption is None:
            raise GX3LiveError("GX3_LIVE_PROJECT_UNCONFIRMED", "无法确认活动窗口对应指定的工程绝对路径。")
        self.path_binding, self.dirty_caption = caption
        if not allow_modal and not self.gui.IsWindowEnabled(self.frame):
            raise GX3LiveError("GX3_LIVE_MODAL_DIALOG", "GX Works3 主窗口有模态对话框或正忙。")
        try:
            _, hwnd = self.gui.SendMessageTimeout(self.client, 0x0229, 0, 0, self.con.SMTO_ABORTIFHUNG, 1000)
        except Exception as exc:
            raise GX3LiveError("GX3_LIVE_ACTIVE_PAGE_UNAVAILABLE", "无法读出 MDI 活动程序页。") from exc
        active = (_program(hwnd, self.gui.GetWindowText(hwnd))
                  if hwnd and self.gui.GetParent(hwnd) == self.client and self._pid(hwnd) == self.pid else None)
        if active is None or active.name != self.program_name or active.language != self.language:
            raise GX3LiveError("GX3_LIVE_ACTIVE_PAGE_MISMATCH", "活动程序页与指定程序名、语言不符。")
        if self._bound_page is not None and active != self._bound_page:
            raise GX3LiveError("GX3_LIVE_ACTIVE_PAGE_CHANGED", "活动程序页的原生窗口已改变。")
        return active

    def receipt(self):
        page = self.assert_target()
        version_info = {"software_version": self.software_version}
        if page.language == "ST":
            version_info["previously_verified"] = gx3_previously_verified(self.software_version, "live_st")
        return dict(process_id=self.pid, process_started=self.started, window_handle=self.frame, **version_info,
                    project_path=str(self.path), program=page.name, program_kind=page.kind,
                    language=page.language, program_handle=page.handle, path_binding=self.path_binding,
                    dirty_caption=self.dirty_caption, project_saved=False, plc_downloaded=False)

    def st_editor(self):
        page = self.assert_target()
        desktop = self.pywinauto.Desktop(backend="uia")
        handles = []

        def collect(hwnd, _):
            handles.append(hwnd)
            return True

        # A covered MDI page can expose only its caption buttons in the UIA
        # subtree. The physical child HWNDs still identify the live editor.
        self.gui.EnumChildWindows(page.handle, collect, None)
        editors, hosts = [], set()
        for hwnd in handles:
            if not self.gui.IsWindow(hwnd) or self._pid(hwnd) != self.pid:
                continue
            try:
                pane = desktop.window(handle=hwnd).wrapper_object()
                info = pane.element_info
                if pane.handle != hwnd:
                    continue
                if info.automation_id == "TextEditCtrl":
                    hosts.add(hwnd)
                elif (info.automation_id == "m_editor" and info.control_type == "Pane"
                      and info.class_name.startswith(_EDITOR_CLASS_PREFIX)):
                    editors.append(pane)
            except Exception:
                # A child can disappear or have no provider; only the unique
                # witnessed editor under the bound document can be selected.
                continue
        candidates = []
        for pane in editors:
            host = _text_editor_host(self.gui, pane.handle, page.handle, hosts)
            if host is not None:
                candidates.append((pane, host))
        if len(candidates) != 1:
            raise GX3LiveError("GX3_ST_EDITOR_UNCONFIRMED", "活动 ST 页没有唯一可用的正文窗格。")
        return _StEditor(self, *candidates[0])


def _text_editor_host(gui, editor, page, hosts):
    ancestor = gui.GetParent(editor)
    host = None
    while ancestor and ancestor != page:
        if host is None and ancestor in hosts:
            host = ancestor
        ancestor = gui.GetParent(ancestor)
    return host if ancestor == page else None


class _StEditor:
    def __init__(self, window, pane, host):
        self.window, self.pane, self.handle = window, pane, pane.handle
        self.host = host

    def _verify(self, *, for_input=False, focused=False):
        page = self.window.assert_target()
        gui = self.window.gui
        if (not gui.IsWindow(self.handle) or self.window._pid(self.handle) != self.window.pid
                or _text_editor_host(gui, self.handle, page.handle, {self.host}) != self.host):
            raise GX3LiveError("GX3_ST_EDITOR_CHANGED", "ST 正文窗格已更换或离开活动页。")
        if (for_input or focused) and (not gui.IsWindowVisible(self.handle) or not gui.IsWindowEnabled(self.handle)
                                      or not self.pane.element_info.element.CurrentIsKeyboardFocusable):
            raise GX3LiveError("GX3_ST_EDITOR_NOT_EDITABLE", "ST 正文窗格当前不可编辑。")
        if focused and not self._owns_focus():
            raise GX3LiveError("GX3_ST_FOCUS_CHANGED", "焦点未保持在已绑定的 ST 正文窗格。")

    def _owns_focus(self):
        from gxworks2.engineering_observations import _native_focus

        gui = self.window.gui
        return (gui.GetForegroundWindow() == self.window.frame and gui.IsWindow(self.handle)
                and _native_focus(self.handle) == self.handle)

    def source(self):
        self._verify()
        # Name is the complete buffer on the witnessed GX Works3 ST editor.
        return self.pane.element_info.element.CurrentName or ""

    def focus(self):
        if self.window.gui.GetForegroundWindow() != self.window.frame:
            raise GX3LiveError("GX3_LIVE_FOREGROUND_REQUIRED", "活动编辑需要已绑定的 GX Works3 主窗口处于前台。")
        self._verify(for_input=True)
        self.pane.set_focus()
        self._verify(focused=True)

    def keys(self, payload, *, edit_dispatched=False):
        from pywinauto.keyboard import send_keys

        self._verify(focused=True)
        try:
            send_keys(payload, pause=0)
        except Exception as exc:
            raise GX3LiveError("GX3_ST_KEY_DISPATCH_FAILED", "向已绑定的 ST 正文窗格发送键盘操作失败。",
                               edit_dispatched=edit_dispatched) from exc

    def select_right(self, length):
        while length:
            count = min(length, 16)
            self.keys(f"+({{RIGHT {count}}})")
            length -= count

    def jump_line(self, line, line_count):
        from pywintypes import error as Win32Error

        window = self.window
        gui, con = window.gui, window.con
        self.keys("^g")
        failure = GX3LiveError("GX3_ST_JUMP_UNCONFIRMED", "无法确认原生行跳转对话框、行数或焦点。")
        deadline = time.monotonic() + 2
        dialog = None
        while time.monotonic() < deadline:
            window.assert_target(allow_modal=True)
            active = gui.GetForegroundWindow()
            if active != window.frame:
                if (not active or window._pid(active) != window.pid or gui.GetWindow(active, con.GW_OWNER) != window.frame
                        or gui.GetWindowText(active) not in {"跳转", "Jump", "Jump to Line"}
                        or not gui.GetClassName(active).startswith("WindowsForms10.Window.")):
                    raise failure
                dialog = active
                break
            time.sleep(.02)
        if dialog is None:
            raise failure
        controls = tuple(window._children(dialog))
        edits = [h for h in controls if gui.GetClassName(h).startswith("WindowsForms10.EDIT.")]
        labels = [h for h in controls if gui.GetClassName(h).startswith("WindowsForms10.STATIC.")]
        buttons = [h for h in controls if gui.GetClassName(h).startswith("WindowsForms10.BUTTON.")]
        ranges = [re.fullmatch(r"(?:行号|Line (?:Number|number))\s*\(\s*1\s*-\s*(\d+)\s*\)\s*[:：]?",
                               gui.GetWindowText(h).strip()) for h in labels]
        confirm = [h for h in buttons if gui.GetWindowText(h).replace("&", "") in {"确定", "OK"}]
        if (len(edits) != 1 or len(confirm) != 1 or len(ranges) != 1 or not ranges[0]
                or int(ranges[0][1]) != line_count or not 1 <= line <= line_count):
            raise failure

        edit = edits[0]
        try:
            ok, _ = gui.SendMessageTimeout(edit, con.WM_SETTEXT, 0, str(line), con.SMTO_ABORTIFHUNG, 600)
            get_text = ctypes.WinDLL("user32").SendMessageTimeoutW
            get_text.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                 wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
            get_text.restype = wintypes.LPARAM
            actual = ctypes.create_unicode_buffer(32)
            length = ctypes.c_size_t()
            read = get_text(edit, con.WM_GETTEXT, len(actual), ctypes.addressof(actual),
                            con.SMTO_ABORTIFHUNG, 600, ctypes.byref(length))
            if (not ok or not read or actual.value != str(line) or gui.GetForegroundWindow() != dialog
                    or not gui.IsWindowEnabled(confirm[0]) or gui.GetParent(confirm[0]) != dialog):
                raise failure
            gui.PostMessage(confirm[0], con.BM_CLICK, 0, 0)
        except (OSError, Win32Error) as exc:
            raise failure from exc
        deadline = time.monotonic() + 2
        while gui.IsWindowVisible(dialog) and time.monotonic() < deadline:
            time.sleep(.02)
        self._verify(focused=True)

    def confirm_source(self, expected):
        try:
            for _ in range(30):
                if _normalize(self.source()) == expected:
                    return
                time.sleep(.05)
        except Exception as exc:
            raise GX3LiveError("GX3_ST_READBACK_UNCONFIRMED", "ST 操作后无法重新确认活动正文。",
                               edit_dispatched=True) from exc
        raise GX3LiveError("GX3_ST_READBACK_MISMATCH", "ST 操作后的完整正文与预期不一致。",
                           edit_dispatched=True)

    @contextmanager
    def clipboard(self):
        import win32clipboard

        # Restore only formats that can be round-tripped as local text data.
        gui = self.window.gui
        owner = gui.CreateWindowEx(0, "Static", "", 0, 0, 0, 0, 0, -3, 0, 0, None)
        try:
            clipboard = _Clipboard(self, win32clipboard, owner)
            original = clipboard.snapshot()
            try:
                yield clipboard
            finally:
                clipboard.restore_status = clipboard.restore(original)
        finally:
            gui.DestroyWindow(owner)


class _Clipboard:
    def __init__(self, editor, api, owner):
        self.editor, self.api, self.owner = editor, api, owner
        self.sequence = None
        self.modified = False
        self.restore_status = None

    def _read_formats(self):
        allowed = {self.api.CF_TEXT, self.api.CF_UNICODETEXT, self.api.CF_OEMTEXT, self.api.CF_LOCALE}
        contents = {}
        fmt = self.api.EnumClipboardFormats(0)
        while fmt:
            if fmt not in allowed:
                raise GX3LiveError("GX3_ST_CLIPBOARD_FORMAT_UNSUPPORTED", "剪贴板含无法完整恢复的非纯文本格式。")
            value = self.api.GetClipboardData(fmt)
            if not isinstance(value, (str, bytes)):
                raise GX3LiveError("GX3_ST_CLIPBOARD_FORMAT_UNSUPPORTED", "无法保存当前剪贴板内容。")
            contents[fmt] = value
            fmt = self.api.EnumClipboardFormats(fmt)
        return contents

    def snapshot(self):
        with self._open():
            original = self._read_formats()
            sequence = self.api.GetClipboardSequenceNumber()
        if self.api.GetClipboardSequenceNumber() != sequence:
            raise GX3LiveError("GX3_ST_CLIPBOARD_CHANGED", "读取时剪贴板发生了外部变化。")
        self.sequence = sequence
        return original

    def restore(self, original):
        if not self.modified:
            return "unchanged"
        try:
            if not self.editor._owns_focus():
                return "foreground_changed"
            with self._open():
                if self.api.GetClipboardSequenceNumber() != self.sequence:
                    return "changed_externally"
                self.api.EmptyClipboard()
                for fmt, data in original.items():
                    if isinstance(data, str):
                        self.api.SetClipboardText(data, fmt)
                    else:
                        self.api.SetClipboardData(fmt, data)
            with self._open():
                if original and self.api.GetClipboardOwner() != self.owner:
                    return "changed_externally"
                return "restored" if self._read_formats() == original else "unconfirmed"
        except Exception:
            return "unconfirmed"

    def copy(self):
        self._assert_sequence()
        self.editor.keys("^c")
        for _ in range(30):
            if self.api.GetClipboardSequenceNumber() != self.sequence:
                with self._open():
                    owner = self.api.GetClipboardOwner()
                    if not owner or self.editor.window._pid(owner) != self.editor.window.pid:
                        raise GX3LiveError("GX3_ST_CLIPBOARD_CHANGED", "剪贴板更新并非来自已绑定的 GX Works3。")
                    self.modified = True
                    value = (self.api.GetClipboardData(self.api.CF_UNICODETEXT)
                             if self.api.IsClipboardFormatAvailable(self.api.CF_UNICODETEXT) else None)
                self.sequence = self.api.GetClipboardSequenceNumber()
                if self.api.GetClipboardOwner() != owner:
                    raise GX3LiveError("GX3_ST_CLIPBOARD_CHANGED", "关闭读取时系统剪贴板发生了外部变化。")
                if value is not None:
                    return value
                break
            time.sleep(.025)
        raise GX3LiveError("GX3_ST_SELECTION_UNREADABLE", "无法从活动正文选区读出 Unicode 文本。")

    @contextmanager
    def _open(self):
        from pywintypes import error as Win32Error

        deadline = time.monotonic() + 0.75
        while True:
            try:
                self.api.OpenClipboard(self.owner)
                break
            except Win32Error as exc:
                if exc.winerror != 5 or time.monotonic() >= deadline:
                    raise GX3LiveError("GX3_ST_CLIPBOARD_UNAVAILABLE", "编辑器剪贴板尚不可读取。") from exc
                self.editor._verify(focused=True)
                time.sleep(.02)
        try:
            yield
        finally:
            self.api.CloseClipboard()

    def _assert_sequence(self):
        if self.api.GetClipboardSequenceNumber() != self.sequence:
            raise GX3LiveError("GX3_ST_CLIPBOARD_CHANGED", "操作期间系统剪贴板发生了外部变化。")

    def replace(self, new):
        self._assert_sequence()
        if not new:
            self.editor.keys("{DEL}", edit_dispatched=True)
            return
        self.editor._verify(focused=True)
        emptied = False
        try:
            with self._open():
                self._assert_sequence()
                self.api.EmptyClipboard()
                emptied = self.modified = True
                self.api.SetClipboardText(new.replace("\n", "\r\n"), self.api.CF_UNICODETEXT)
        finally:
            if emptied and self.api.GetClipboardOwner() == self.owner:
                self.sequence = self.api.GetClipboardSequenceNumber()
        if self.api.GetClipboardOwner() != self.owner:
            raise GX3LiveError("GX3_ST_CLIPBOARD_CHANGED", "关闭写入时系统剪贴板发生了外部变化。")
        self._assert_sequence()
        self.editor.keys("^v", edit_dispatched=True)
