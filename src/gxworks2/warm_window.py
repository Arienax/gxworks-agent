# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public Windows accessibility and window operations for the owned compiler."""
from __future__ import annotations

from gxw.native_locale import project_codepage_status
from .engineering_errors import NativeEngineeringDriverError
from .project_profiles import native_project_profile
from .ui_automation import PywinautoGXWorks2UIAutomation


class WarmWindowAutomation(PywinautoGXWorks2UIAutomation):
    def _application(self, session, backend='win32'):
        from pywinauto import Desktop

        # These callers select the already checked HWND. No process attachment
        # or Win32 common-control payload wrappers are needed.
        return Desktop(backend=backend)

    def project_status(self, session, language):
        import win32gui
        import win32process

        bars = [bar for bar in self._main_window(session).descendants(class_name='msctls_statusbar32')
                if bar.control_id() == 59393 and bar.is_visible()]
        if len(bars) != 1:
            raise NativeEngineeringDriverError('GX Works2 工程状态栏缺失或不唯一。')
        handle = bars[0].handle

        def bound():
            return (win32gui.IsChild(session.window_handle, handle)
                    and win32process.GetWindowThreadProcessId(handle)[1] == session.process_id
                    and win32gui.GetDlgCtrlID(handle) == 59393)

        if not bound():
            raise NativeEngineeringDriverError('GX Works2 工程状态栏身份已改变。')
        status = self._application(session, backend='uia').window(handle=handle)
        names = (item.element_info.name for item in status.descendants())
        texts = list(dict.fromkeys(name for name in names if name))
        if not bound():
            raise NativeEngineeringDriverError('GX Works2 工程状态栏身份已改变。')
        profiles = {profile for text in texts if (profile := native_project_profile(text)) is not None}
        profile = next(iter(profiles)) if len(profiles) == 1 else None
        return profile, project_codepage_status(texts, language=language)

    def select_project_options(self, driver, dialog, tree_handle):
        tree = self._application(driver.session, backend='uia').window(handle=tree_handle)
        parent = tree
        for key in ('options_project', 'options_common_setting'):
            items = [item for item in parent.children(control_type='TreeItem')
                     if item.element_info.name == driver._text(key)]
            if len(items) != 1:
                raise NativeEngineeringDriverError('GX Works2 工程选项的辅助功能树节点不唯一。')
            driver._assert_warm_target(dialog)
            parent = items[0]
            if key == 'options_project':
                parent.expand()
            else:
                parent.iface_selection_item.Select()


def read_window_snapshot(process_id=None):
    import ctypes
    from ctypes import wintypes
    import win32gui
    import win32process

    get_text = ctypes.windll.user32.SendMessageTimeoutW
    get_text.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPWSTR,
                        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    get_text.restype = wintypes.LPARAM

    def window(hwnd):
        return {'handle': hwnd, 'process_id': win32process.GetWindowThreadProcessId(hwnd)[1],
                'class_name': win32gui.GetClassName(hwnd), 'title': win32gui.GetWindowText(hwnd)[:512]}

    kernel = ctypes.windll.kernel32
    kernel.GetSystemDefaultUILanguage.restype = wintypes.WORD
    kernel.GetUserDefaultUILanguage.restype = wintypes.WORD
    snapshot = {
        'foreground': None,
        'system_acp': kernel.GetACP(),
        'system_ui_language': kernel.GetSystemDefaultUILanguage(),
        'user_ui_language': kernel.GetUserDefaultUILanguage(),
        'windows': [],
    }
    foreground = win32gui.GetForegroundWindow()
    if foreground:
        try:
            snapshot['foreground'] = window(foreground)
        except win32gui.error:
            snapshot['foreground'] = {'handle': foreground, 'status': 'disappeared'}
    if process_id is None:
        return snapshot

    def owned_visible(hwnd):
        return (win32gui.IsWindowVisible(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] == process_id)

    text_budget = 16

    def record(hwnd, *, modal):
        nonlocal text_budget
        if len(snapshot['windows']) >= 16:
            return
        row = {**window(hwnd), 'modal': modal}
        if modal:
            texts = []

            def read_static(child, _):
                nonlocal text_budget
                if text_budget and owned_visible(child) and win32gui.GetClassName(child) == 'Static':
                    text_budget -= 1
                    buffer = ctypes.create_unicode_buffer(1024)
                    length = ctypes.c_size_t()
                    # WM_GETTEXT uses the documented Win32 message marshaller.
                    if get_text(child, 0x000D, len(buffer), buffer, 2, 100, ctypes.byref(length)):
                        texts.append(buffer.value)
                return True

            win32gui.EnumChildWindows(hwnd, read_static, None)
            row['static_text'] = texts
        snapshot['windows'].append(row)

    def child_dialog(hwnd, _):
        if owned_visible(hwnd) and win32gui.GetClassName(hwnd) == '#32770':
            record(hwnd, modal=True)
        return True

    def visit(hwnd, _):
        if owned_visible(hwnd):
            record(hwnd, modal=win32gui.GetClassName(hwnd) == '#32770')
            if win32gui.GetClassName(hwnd) == 'GXW2FrameWnd':
                win32gui.EnumChildWindows(hwnd, child_dialog, None)
        return True

    win32gui.EnumWindows(visit, None)
    return snapshot
