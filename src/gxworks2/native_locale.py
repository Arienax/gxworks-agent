# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bind an IDE language to its actually loaded native resource modules."""
from __future__ import annotations

from pathlib import Path
import re

from gxw.models import GXWFormatError
from gxw.native_locale import ui_text


class NativeLanguageNotReadyError(GXWFormatError):
    """A coherent startup snapshot is still missing required satellites."""


def language_from_satellites(paths, executable):
    directory = str(Path(executable).resolve().parent).casefold()
    required = {'gd2', 'gd2mainfrmnavigation', 'gd2shared'}
    # Optional pages load lazily. They must agree with the frame as soon as
    # loaded; a coherent initial frame does not make a later mixed page safe.
    operational = required | {'gd2datamng', 'gd2ctrl', 'gd2wndoprheader', 'gd2wndoprld', 'gd2wndoprmld',
        'gd2comuiproject', 'gd2comuidata', 'gd2comuidevrange', 'gd2comuifbinstance',
        'gd2comuiapp', 'gd2comuioption', 'gd2mainfrmcompileresult', 'gd2mainfrmcrossref',
        'ed_st', 'ed_fbd', 'basiclib'}
    languages = {1252: 'en', 932: 'ja', 936: 'zh-CN'}
    observed = {}
    for path in paths:
        path = Path(path)
        if str(path.resolve().parent).casefold() != directory:
            continue
        match = re.fullmatch(r'(.+)_rc_([0-9]+)\.dll', path.name, re.IGNORECASE)
        if match and match[1].lower() in operational:
            language = languages.get(int(match[2]))
            if language is None:
                raise GXWFormatError('Loaded native resource language has no verified vocabulary')
            previous = observed.setdefault(match[1].lower(), language)
            if previous != language:
                raise GXWFormatError('Multiple native UI resource languages are loaded')
    if len(set(observed.values())) > 1:
        raise GXWFormatError('Native UI resource language is missing, mixed, or ambiguous')
    if not required <= observed.keys():
        raise NativeLanguageNotReadyError('Required native UI resource satellites are not loaded yet')
    return next(iter(observed.values()))


def _loaded_resource_paths(process_id):
    import ctypes
    from ctypes import wintypes

    class ModuleEntry(ctypes.Structure):
        _fields_ = [
            ('dwSize', wintypes.DWORD), ('th32ModuleID', wintypes.DWORD),
            ('th32ProcessID', wintypes.DWORD), ('GlblcntUsage', wintypes.DWORD),
            ('ProccntUsage', wintypes.DWORD), ('modBaseAddr', ctypes.c_void_p),
            ('modBaseSize', wintypes.DWORD), ('hModule', wintypes.HMODULE),
            ('szModule', wintypes.WCHAR * 256), ('szExePath', wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot.restype = wintypes.HANDLE
    first, following = kernel.Module32FirstW, kernel.Module32NextW
    for read in (first, following):
        read.argtypes = [wintypes.HANDLE, ctypes.POINTER(ModuleEntry)]
        read.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # Include the x86 IDE when the controller runs under 64-bit Windows.
    for _ in range(4):
        handle = snapshot(0x08 | 0x10, process_id)  # TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32
        if handle != ctypes.c_void_p(-1).value:
            break
        if ctypes.get_last_error() != 24:  # ERROR_BAD_LENGTH during loader activity
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        raise NativeLanguageNotReadyError('Native resource module snapshot is unstable')
    try:
        entry = ModuleEntry(dwSize=ctypes.sizeof(ModuleEntry))
        paths = []
        read = first
        while read(handle, ctypes.byref(entry)):
            paths.append(entry.szExePath)
            read = following
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return paths
    finally:
        kernel.CloseHandle(handle)


def inspect_native_language(process_id, executable):
    return language_from_satellites(_loaded_resource_paths(process_id), executable)


def native_resource_path(process_id, executable, stem):
    """Resolve a satellite actually loaded by the bound IDE, never a nearby DLL."""
    paths = _loaded_resource_paths(process_id)
    language = language_from_satellites(paths, executable)
    codepage = {'en': 1252, 'ja': 932, 'zh-CN': 936}[language]
    expected = Path(executable).resolve().parent / (stem + '_RC_' + str(codepage) + '.dll')
    matches = {Path(path).resolve() for path in paths if str(Path(path).resolve()).casefold() == str(expected).casefold()}
    if len(matches) != 1:
        raise GXWFormatError('The bound IDE has no unique loaded native resource module')
    return matches.pop()


def native_menu_command(session, captions):
    """Resolve a localized command path from the active frame or its loaded menu resources."""
    import ctypes
    from ctypes import wintypes
    import win32api
    import win32gui

    def canonical(text):
        caption = text.split('\t', 1)[0].strip().removesuffix('...').removesuffix('…')
        return re.sub(r'\s*\(&[A-Za-z]\)$', '', caption).replace('&', '').strip()

    lookup = ctypes.windll.user32.GetMenuStringW
    lookup.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
    lookup.restype = ctypes.c_int

    def find(menu, path):
        for index in range(win32gui.GetMenuItemCount(menu)):
            label = ctypes.create_unicode_buffer(256)
            if not lookup(menu, index, label, len(label), 0x0400) or canonical(label.value) != path[0]:
                continue
            command = win32gui.GetMenuItemID(menu, index)
            child = win32gui.GetSubMenu(menu, index)
            if len(path) == 1 and 0 < command < 65536 and not child:
                yield command
            elif child and len(path) > 1:
                yield from find(child, path[1:])

    active = win32gui.GetMenu(session.window_handle)
    if active:
        commands = set(find(active, captions))
    else:
        resource = native_resource_path(session.process_id, session.executable, 'GD2')
        module = win32api.LoadLibraryEx(str(resource), 0, 0x2 | 0x20)
        try:
            commands = set()
            for name in win32api.EnumResourceNames(module, 4):
                menu = win32gui.LoadMenu(module, name)
                try:
                    commands.update(find(menu, captions))
                finally:
                    win32gui.DestroyMenu(menu)
        finally:
            win32api.FreeLibrary(module)
    if len(commands) != 1:
        raise GXWFormatError('GX Works2 原生菜单中没有唯一匹配的命令路径。')
    return commands.pop()


def native_edit_menu_commands(session, language, expected):
    """Confirm exact Edit labels and IDs in the active frame or its loaded RT_MENU."""
    import ctypes
    from ctypes import wintypes
    import win32api
    import win32gui

    def canonical(caption):
        caption = caption.split('\t', 1)[0].strip().removesuffix('...').removesuffix('…')
        return re.sub(r'\s*\(&[A-Za-z]\)$', '', caption).replace('&', '').strip()

    user32 = ctypes.windll.user32
    menu_text = user32.GetMenuStringW
    menu_text.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
    menu_text.restype = ctypes.c_int

    def caption(menu, index):
        buffer = ctypes.create_unicode_buffer(256)
        if menu_text(menu, index, buffer, len(buffer), 0x0400) >= len(buffer) - 1:
            raise GXWFormatError('GX Works2 菜单文本超出已确认范围。')
        return canonical(buffer.value)

    edit = {'en': 'Edit', 'zh-CN': '编辑', 'ja': '編集'}[language]
    expected = {canonical(label): identifier for label, identifier in expected.items()}

    def observations(root):
        for index in range(win32gui.GetMenuItemCount(root)):
            if caption(root, index) != edit:
                continue
            menu = win32gui.GetSubMenu(root, index)
            if not menu:
                continue
            for position in range(win32gui.GetMenuItemCount(menu)):
                text = caption(menu, position)
                identifier = win32gui.GetMenuItemID(menu, position)
                if text in expected or identifier in expected.values():
                    yield text, identifier

    frame_menu = win32gui.GetMenu(session.window_handle)
    if frame_menu:
        observed = list(observations(frame_menu))
    else:
        resource_path = native_resource_path(session.process_id, session.executable, 'GD2')
        module = win32api.LoadLibraryEx(str(resource_path), 0, 0x2 | 0x20)
        observed = []
        read_label = canonical(ui_text('dialog_csv_read', language))
        read_id = expected[read_label]
        try:
            for name in win32api.EnumResourceNames(module, 4):  # RT_MENU
                menu = win32gui.LoadMenu(module, name)
                try:
                    items = list(observations(menu))
                    # Sampling/label-only editors can have a CSV export under
                    # Edit as well. The ladder menu has the CSV read action.
                    if any(text == read_label or identifier == read_id for text, identifier in items):
                        if len(items) != len(expected) or set(items) != set(expected.items()):
                            raise GXWFormatError('GX Works2 CSV 读写菜单对的语义或命令 ID 不匹配。')
                        observed.extend(items)
                finally:
                    win32gui.DestroyMenu(menu)
        finally:
            win32api.FreeLibrary(module)
    if set(observed) != set(expected.items()) or (frame_menu and len(observed) != len(expected)):
        raise GXWFormatError('GX Works2 CSV 菜单语义或命令 ID 不匹配。')


_CAPTIONS = {
    '新建': 'dialog_new', '新建数据': 'dialog_new_data', '打开工程': 'dialog_open',
    '工程另存为': 'dialog_save_as', '写入至CSV文件': 'dialog_csv_write',
    '从CSV文件读取': 'dialog_csv_read', '标签登录/选择': 'dialog_label',
    '自动分配软元件设置': 'dialog_allocation', 'FB实例选择': 'dialog_instance',
    '结构化工程': 'project_structured', '结构化梯形图/FBD': 'language_fbd', '梯形图': 'language_ladder',
    '<全部>': 'chooser_all', '程序': 'nav_programs', '全局标签': 'nav_globals',
    '结构体': 'nav_structures', 'MELSOFT系列 GX Works2': 'application',
    '删除光标行。确定吗？': 'delete_cursor_row', '是否执行全部编译？': 'compile_confirm',
    '将当前显示的标签信息写入至CSV文件。': 'csv_write_confirm',
    '读取指定的文件内容。': 'csv_read_confirm',
    '交叉参照': 'cross_reference', '指令输入': 'dialog_instruction', '确定': 'ok', '取消': 'cancel',
    '跳转': 'dialog_jump', '梯形图块号': 'ladder_block_no', '解除选择(&C)': 'instance_clear',
    '梯形图图形重叠。是否继续处理？': 'graph_overlap', '是(&Y)': 'yes', '否(&N)': 'no',
}


def native_caption(chinese, language):
    if chinese in _CAPTIONS:
        return ui_text(_CAPTIONS[chinese], language)
    if language == 'zh-CN' or not re.search(r'[\u3400-\u9fff]', chinese):
        return chinese
    raise GXWFormatError('Native operational caption has no verified localized resource identity')


def standard_yes_no_captions(yes, no):
    """A Windows message box may use the host UI language inside another IDE UI.

    The caller must bind the exact message, owner and affirmative/negative
    controls. Both captions must be one coherent supported language pair.
    """
    return (yes, no) in {
        (ui_text('yes', language), ui_text('no', language))
        for language in ('zh-CN', 'en', 'ja')
    }


def native_accelerator(key, language):
    """Read one accelerator from the selected native resource caption."""
    keys = re.findall(r'(?<!&)&([A-Za-z0-9])', ui_text(key, language))
    if len(keys) != 1:
        raise GXWFormatError('Native menu accelerator is missing or ambiguous')
    return keys[0].lower()


def native_menu_selection(menu_key, item_key, language):
    """Use each native menu's own accelerator and Codejock display caption."""
    menu = ui_text(menu_key, language)
    caption = menu.replace('&&', '\0').replace('&', '').replace('\0', '&')
    return [('%' + native_accelerator(menu_key, language), caption)], native_accelerator(item_key, language)


def native_tree_path(path, language):
    """Translate structural slots only; user-owned object names stay exact."""
    result = list(path)
    if not result:
        return tuple(result)
    first = {'全局标签': 'nav_globals', '程序部件': 'nav_pous', '程序设置': 'nav_settings'}
    if result[0] not in first:
        raise GXWFormatError('Unsupported native navigation root')
    root = result[0]
    result[0] = ui_text(first[root], language)
    if root == '程序部件' and len(result) > 1:
        second = {'程序': 'nav_programs', '结构体': 'nav_structures'}
        if result[1] in second:
            result[1] = ui_text(second[result[1]], language)
        elif result[1] != 'FB/FUN':
            raise GXWFormatError('Unsupported native POU folder')
        if len(result) > 3:
            key = {'程序本体': 'nav_body', '局部标签': 'nav_labels'}.get(result[3])
            if key is None:
                raise GXWFormatError('Unsupported native POU page')
            result[3] = ui_text(key, language)
    elif root == '程序设置' and len(result) > 1:
        buckets = {'执行程序': 'nav_execution', '初始程序': 'nav_initial_program',
            '扫描程序': 'nav_scan_program', '待机程序': 'nav_standby_program',
            '恒定周期程序': 'nav_fixed_scan_program', '无执行类型指定': 'nav_no_execution_type'}
        if result[1] not in buckets:
            raise GXWFormatError('Unsupported native task folder')
        result[1] = ui_text(buckets[result[1]], language)
    return tuple(result)
