# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read visible GX Works2 metadata using Win32 and UI Automation."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import os

from gxw.models import GXWFormatError
from gxw.native_locale import LANGUAGES, project_codepage_status, ui_text
from .project_profiles import native_project_profile


MAX_DIALOGS = 8
MAX_CONTROLS = 16
MAX_STATUS_TEXTS = 16
MAX_TEXT = 512
_CONTROL_CLASSES = {'Button', 'Edit', 'ComboBox', 'ComboBoxEx32', 'SysTreeView32'}


def host_locale():
    if os.name != 'nt':
        return dict.fromkeys(('system_acp', 'system_ui_language', 'user_ui_language'))
    kernel = ctypes.windll.kernel32
    kernel.GetSystemDefaultUILanguage.restype = wintypes.WORD
    kernel.GetUserDefaultUILanguage.restype = wintypes.WORD
    return {'system_acp': kernel.GetACP(),
            'system_ui_language': kernel.GetSystemDefaultUILanguage(),
            'user_ui_language': kernel.GetUserDefaultUILanguage()}


def language_from_title(title):
    for language in LANGUAGES:
        application = ui_text('application', language)
        if title == application or title.startswith(application + ' '):
            return language
    return None


def live_editor_layout(session):
    """Identify the bound MDI container and project tree from public HWND metadata."""
    import win32gui as gui
    import win32process

    frame, pid = session.window_handle, session.process_id

    def owned(handle):
        return gui.IsWindow(handle) and win32process.GetWindowThreadProcessId(handle)[1] == pid

    if not owned(frame) or gui.GetClassName(frame) != 'GXW2FrameWnd':
        raise RuntimeError('GX Works2 活编辑主窗口身份无法确认。')
    mdi = gui.FindWindowEx(frame, 0, 'MDIClient', None)
    if not mdi or not owned(mdi) or gui.FindWindowEx(frame, mdi, 'MDIClient', None):
        raise RuntimeError('GX Works2 活编辑需要唯一的原生 MDIClient。')
    trees = []

    def child(handle, _):
        if (owned(handle) and gui.GetClassName(handle) == 'SysTreeView32'
                and gui.GetDlgCtrlID(handle) == 12051):
            trees.append(handle)
        return True

    gui.EnumChildWindows(frame, child, None)
    if len(trees) != 1 or not gui.IsWindowEnabled(trees[0]):
        raise RuntimeError('GX Works2 活编辑需要唯一、可操作的原生工程树。')
    return mdi, trees[0]


def _status_sample(handle, language):
    import pythoncom

    pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    try:
        from pywinauto import Desktop

        bar = Desktop(backend='uia').window(handle=handle)
        children = bar.children()[:MAX_STATUS_TEXTS]
        texts = list(dict.fromkeys(item.element_info.name[:MAX_TEXT] for item in children
                                  if item.element_info.name))
    finally:
        pythoncom.CoUninitialize()
    profiles = {profile.cpu for text in texts if (profile := native_project_profile(text))}
    try:
        encoding = project_codepage_status(texts, language=language) if language else None
    except GXWFormatError:
        encoding = None
    return {'status': 'observed' if texts else 'unavailable', 'texts': texts,
            'cpu_candidates': sorted(profiles),
            'codepage_candidates': encoding['codepage_candidates'] if encoding else []}


def read_live_ui(session, *, include_controls=True, include_uia_statusbar=True):
    import win32gui as gui
    import win32process

    get_text = ctypes.windll.user32.SendMessageTimeoutW
    get_text.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPWSTR,
                        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    get_text.restype = wintypes.LPARAM
    text_budget = 64

    def text(hwnd):
        nonlocal text_budget
        if not text_budget:
            return None
        text_budget -= 1
        buffer = ctypes.create_unicode_buffer(MAX_TEXT + 1)
        length = ctypes.c_size_t()
        if get_text(hwnd, 0x000D, len(buffer), buffer, 2, 75, ctypes.byref(length)):
            return buffer.value
        return None

    pid, frame = session.process_id, session.window_handle

    def visible_owned(hwnd):
        return (gui.IsWindowVisible(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] == pid)

    def record(hwnd, *, owned=True):
        return {'handle': hwnd, 'process_id': win32process.GetWindowThreadProcessId(hwnd)[1],
                'class_name': gui.GetClassName(hwnd)[:128], 'title': text(hwnd) if owned else None}

    if not visible_owned(frame) or gui.GetClassName(frame) != 'GXW2FrameWnd':
        raise OSError('GX Works2 frame disappeared before UI inspection')
    main = record(frame)
    language = language_from_title(main['title'] or '')
    main.update(project_open=bool(session.project_open), native_ui_language=language)
    foreground = gui.GetForegroundWindow()
    foreground_info = None
    if foreground:
        try:
            foreground_info = record(foreground, owned=visible_owned(foreground))
        except gui.error:
            pass  # A foreground window may vanish during a read-only sample.

    dialogs, bars = [], []

    def visit_dialog(hwnd, *, embedded=False):
        if len(dialogs) >= MAX_DIALOGS or not visible_owned(hwnd) or gui.GetClassName(hwnd) != '#32770':
            return
        if not embedded and gui.GetAncestor(hwnd, 3) != frame:
            return
        dialog = record(hwnd)
        if embedded and not dialog['title']:
            return  # Navigation and label panes can be modeless child dialogs.
        dialog.update(static_text=[], controls=[], enabled=bool(gui.IsWindowEnabled(hwnd)))

        def child(handle, _):
            if not visible_owned(handle):
                return True
            kind = gui.GetClassName(handle)
            if kind == 'Static' and len(dialog['static_text']) < MAX_CONTROLS:
                value = text(handle)
                if value and value.strip():
                    dialog['static_text'].append(value)
            elif include_controls and kind in _CONTROL_CLASSES and len(dialog['controls']) < MAX_CONTROLS:
                password = kind == 'Edit' and gui.GetWindowLong(handle, -16) & 0x20  # ES_PASSWORD
                dialog['controls'].append({'control_id': gui.GetDlgCtrlID(handle), 'class_name': kind,
                    'text': None if password else text(handle), 'enabled': bool(gui.IsWindowEnabled(handle)),
                    'visible': True})
            return True

        gui.EnumChildWindows(hwnd, child, None)
        if visible_owned(hwnd):
            dialogs.append(dialog)

    def visit_top(hwnd, _):
        try:
            visit_dialog(hwnd)
        except gui.error:
            if gui.IsWindow(hwnd):
                raise
        return True

    def visit_frame_child(hwnd, _):
        try:
            if (include_uia_statusbar and len(bars) < 2 and visible_owned(hwnd)
                    and gui.GetClassName(hwnd) == 'msctls_statusbar32' and gui.GetDlgCtrlID(hwnd) == 59393):
                bars.append(hwnd)
            visit_dialog(hwnd, embedded=True)
        except gui.error:
            if gui.IsWindow(hwnd):
                raise
        return True

    gui.EnumWindows(visit_top, None)
    gui.EnumChildWindows(frame, visit_frame_child, None)
    statusbar = None
    if include_uia_statusbar:
        statusbar = {'status': 'unavailable', 'texts': [], 'cpu_candidates': [], 'codepage_candidates': []}
        if len(bars) == 1:
            handle, = bars
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    sample = pool.submit(_status_sample, handle, language).result()
                if visible_owned(handle) and gui.IsChild(frame, handle) and gui.GetDlgCtrlID(handle) == 59393:
                    statusbar = sample
            except Exception as error:
                statusbar['reason'] = str(error)[:MAX_TEXT]
    return {'foreground': foreground_info, 'session': main, 'dialogs': dialogs, 'statusbar': statusbar}
