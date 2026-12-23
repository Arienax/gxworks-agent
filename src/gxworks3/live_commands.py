# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Documented GX Works3 menu commands with owned-dialog binding."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import time

from .live import GX3LiveError


EDIT_MENU = ("Edit", "编辑", "編集")
FIND_MENU = ("Find/Replace", "查找/替换", "搜索/替换", "検索/置換")
EXPORT_FILE = ("Export to File", "导出至文件", "导出到文件", "导出文件", "ファイルへエクスポート")
IMPORT_FILE = ("Import File", "导入文件", "ファイルのインポート")
NETWORK_LIST = ("FBD Network Block List", "FBD网络块列表", "梯形图块一览", "FBD ネットワークブロック一覧")
_CSV_TYPE = re.compile(r".*\(\*\.csv\)\s*$", re.IGNORECASE)
_EMPTY_MENU_LAYER = re.compile(r"Afx:[0-9A-F]{8}:820:00010003:00000000:00000000", re.IGNORECASE)
_MENU_POPUP_CLASSES = {"XTPPopupBar", "#32768"}
_ONLINE_STATUS = re.compile(
    r"\b(?:Monitor(?:ing)?|Simulating|(?:System )?Simulation(?: in Progress)?)\b"
    r"|监视中|正在监视|仿真中|正在仿真|模拟中|正在模拟|モニタ中|シミュレーション中", re.IGNORECASE
)


def _menu_text(value):
    clean = value.split("\t", 1)[0].replace("&", "").strip()
    clean = re.sub(r"(?:\s*(?:\.\.\.|…|\([A-Za-z]\)))+$", "", clean).rstrip()
    return clean.casefold().replace(" ", "")


def _is_named(value, names):
    return _menu_text(value) in {_menu_text(name) for name in names}


class LiveCommands:
    def __init__(self, window):
        self.window = window
        self.gui, self.con = window.gui, window.con
        self.uia = window.pywinauto.Desktop(backend="uia")

    def _menu_command(self, path):
        # GetMenuStringW asks the window manager for menu labels using a local buffer.
        # pywinauto's Win32 menu text helper can inspect owner-drawn process memory.
        query = ctypes.windll.user32.GetMenuStringW
        query.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
        query.restype = ctypes.c_int
        menu = self.gui.GetMenu(self.window.frame)
        for level, names in enumerate(path):
            if not menu:
                break
            indices = []
            for index in range(self.gui.GetMenuItemCount(menu)):
                buffer = ctypes.create_unicode_buffer(512)
                if query(menu, index, buffer, len(buffer), self.con.MF_BYPOSITION) and _is_named(buffer.value, names):
                    indices.append(index)
            if len(indices) != 1:
                break
            index = indices[0]
            if level + 1 < len(path):
                menu = self.gui.GetSubMenu(menu, index)
                if menu:
                    self.gui.SendMessageTimeout(self.window.frame, self.con.WM_INITMENUPOPUP, menu, index,
                                                self.con.SMTO_ABORTIFHUNG, 1000)
                continue
            state = self.gui.GetMenuState(menu, index, self.con.MF_BYPOSITION)
            command_id = self.gui.GetMenuItemID(menu, index)
            if state < 0 or state & (self.con.MF_GRAYED | self.con.MF_DISABLED):
                raise GX3LiveError("GX3_LIVE_MENU_DISABLED", f"活动编辑器禁用了 {names[0]} 命令。")
            if 0 < command_id <= 0xFFFF:
                return command_id
        raise GX3LiveError("GX3_LIVE_MENU_UNCONFIRMED", f"找不到唯一的原生菜单命令 {path[-1][0]}。")

    def menu(self, *path):
        self.window.assert_target()
        self.require_foreground()
        if self._owned_windows():
            raise GX3LiveError("GX3_LIVE_DIALOG_PRESENT", "主窗口已有打开的原生对话框。")
        frame = self.uia.window(handle=self.window.frame)
        roots = [item for item in frame.descendants(control_type="MenuItem")
                 if _is_named(item.element_info.name, path[0]) and item.is_visible() and item.is_enabled()]
        if len(path) == 2 and len(roots) == 1:
            self._uia_menu(path, roots[0])
        elif self.gui.GetMenu(self.window.frame):
            command = self._menu_command(path)
            self.window.assert_target()
            self.require_foreground()
            self.gui.PostMessage(self.window.frame, self.con.WM_COMMAND, command, 0)
        else:
            raise GX3LiveError("GX3_LIVE_MENU_UNCONFIRMED", "活动主窗口没有唯一可访问的原生顶级菜单。")

    def require_foreground(self):
        foreground = self.gui.GetForegroundWindow()
        if (not foreground or self.window._pid(foreground) != self.window.pid
                or (foreground != self.window.frame
                    and self.gui.GetWindow(foreground, self.con.GW_OWNER) != self.window.frame
                    and self.gui.GetAncestor(foreground, self.con.GA_ROOTOWNER) != self.window.frame)):
            raise GX3LiveError("GX3_LIVE_FOREGROUND_REQUIRED", "活动菜单操作需要已绑定的 GX Works3 主窗口处于前台。")

    @staticmethod
    def _expand_uia_menu(item):
        from pywinauto.uia_defines import NoPatternInterfaceError, expand_state_leaf_node, get_elem_interface

        try:
            pattern = item.iface_expand_collapse
        except NoPatternInterfaceError:
            pass
        else:
            if pattern.CurrentExpandCollapseState != expand_state_leaf_node:
                pattern.Expand()
                return
        try:
            invoke = item.iface_invoke
        except NoPatternInterfaceError:
            pass
        else:
            invoke.Invoke()
            return
        try:
            legacy = get_elem_interface(item.element_info.element, "LegacyIAccessible")
        except NoPatternInterfaceError:
            pass
        else:
            if legacy.CurrentDefaultAction:
                legacy.DoDefaultAction()
                return
        raise GX3LiveError("GX3_LIVE_MENU_ACTION_UNAVAILABLE", "原生菜单项未公开可执行的语义操作。")

    def _uia_menu(self, path, root):
        self.window.assert_target()
        self.require_foreground()
        self._expand_uia_menu(root)

        def command_items():
            self.window.assert_target()
            found, popups = [], []

            def collect(hwnd, _):
                if self._owns_menu_popup(hwnd, path[0]):
                    popups.append(hwnd)
                return True

            self.gui.EnumWindows(collect, None)
            for popup_hwnd in popups:
                popup = self.uia.window(handle=popup_hwnd)
                for item in popup.descendants(control_type="MenuItem"):
                    if item.is_visible() and _is_named(item.element_info.name, path[-1]):
                        runtime_id = tuple(item.element_info.element.GetRuntimeId())
                        found.append((popup_hwnd, runtime_id, item))
            if len(found) == 1:
                return found[0]
            return None

        popup, runtime_id, command = self.wait(command_items, "GX3_LIVE_MENU_UNCONFIRMED",
                                              f"已展开的 GX Works3 菜单中没有唯一命令 {path[-1][0]}。")
        self._click_popup_command(popup, runtime_id, command, path)

    def _owns_menu_popup(self, hwnd, root_names):
        return bool(hwnd and self.gui.IsWindowVisible(hwnd) and self.window._pid(hwnd) == self.window.pid
                    and self.gui.GetAncestor(hwnd, self.con.GA_ROOTOWNER) == self.window.frame
                    and self.gui.GetClassName(hwnd) in _MENU_POPUP_CLASSES
                    and _is_named(self.gui.GetWindowText(hwnd), root_names))

    def _click_popup_command(self, popup, runtime_id, command, path):
        from pywinauto.mouse import click

        self.window.assert_target()
        self.require_foreground()
        if not command.is_enabled() or not command.is_visible():
            raise GX3LiveError("GX3_LIVE_MENU_DISABLED", f"活动编辑器禁用了 {path[-1][0]} 命令。")
        bounds = command.rectangle()
        point = ((bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2)
        if bounds.left >= bounds.right or bounds.top >= bounds.bottom:
            raise GX3LiveError("GX3_LIVE_MENU_HIT_UNCONFIRMED", "原生菜单命令没有可核验的屏幕区域。")
        hit = self.uia.from_point(*point)
        if ((runtime_id and tuple(hit.element_info.element.GetRuntimeId()) != runtime_id)
                or (not runtime_id and (hit.rectangle() != bounds or hit.element_info.control_type != "MenuItem"))
                or not _is_named(hit.element_info.name, path[-1]) or not hit.is_enabled()):
            raise GX3LiveError("GX3_LIVE_MENU_HIT_UNCONFIRMED", "屏幕命中项与已确认的菜单命令不一致。")
        self.require_foreground()
        hwnd = self.gui.WindowFromPoint(point)
        if (not self._owns_menu_popup(popup, path[0]) or self._owned_windows()
                or not hwnd or self.window._pid(hwnd) != self.window.pid
                or (hwnd != popup and not self.gui.IsChild(popup, hwnd))):
            raise GX3LiveError("GX3_LIVE_MENU_HIT_UNCONFIRMED", "原生弹出菜单已更换、被遮挡或出现对话框。")
        # XTP Invoke can block its UIA provider until the resulting modal dialog
        # closes. Click the physically revalidated menu item once instead.
        click(coords=point)

    def assert_ld_offline(self, *, allow_modal=False):
        page = self.window.assert_target(allow_modal=allow_modal)
        texts = [self.gui.GetWindowText(page.handle).partition("[LD]")[2]]
        for bar in self.uia.window(handle=self.window.frame).descendants(control_type="StatusBar"):
            if bar.is_visible():
                texts.append(bar.element_info.name)
                texts.extend(item.element_info.name for item in bar.descendants(control_type="Text") if item.is_visible())
        if any(_ONLINE_STATUS.search(text or "") for text in texts):
            raise GX3LiveError("GX3_LD_MONITORING_OR_SIMULATING", "检测到活动程序正在监视或仿真，未确认 CSV 导入。")

    def _owned_windows(self):
        handles = []

        def collect(hwnd, _):
            if (self.gui.IsWindowVisible(hwnd) and self.window._pid(hwnd) == self.window.pid
                    and self.gui.GetWindow(hwnd, self.con.GW_OWNER) == self.window.frame):
                kind = self.gui.GetClassName(hwnd)
                if (kind not in _MENU_POPUP_CLASSES
                        and not (_EMPTY_MENU_LAYER.fullmatch(kind) and not self.gui.GetWindowText(hwnd)
                                 and not self.gui.GetWindow(hwnd, self.con.GW_CHILD))):
                    handles.append(hwnd)
            return True

        self.gui.EnumWindows(collect, None)
        return handles

    def wait(self, condition, code, message):
        for _ in range(60):
            result = condition()
            if result:
                return result
            time.sleep(.05)
        raise GX3LiveError(code, message)

    def dialog(self, names=None):
        def ready():
            self.window.assert_target(allow_modal=True)
            handles = self._owned_windows()
            if len(handles) != 1:
                return None
            if names and not _is_named(self.gui.GetWindowText(handles[0]), names):
                return None
            return self.uia.window(handle=handles[0]).wrapper_object()

        return self.wait(ready, "GX3_LIVE_DIALOG_UNCONFIRMED", "未找到与已绑定主窗口对应的原生命令对话框。")

    def _controls(self, dialog, role, *, automation_id=None, names=None):
        return [item for item in dialog.descendants(control_type=role)
                if item.is_visible() and item.is_enabled()
                and (automation_id is None or item.element_info.automation_id == automation_id)
                and (names is None or _is_named(item.element_info.name, names))]

    def control(self, dialog, role, **selector):
        controls = self._controls(dialog, role, **selector)
        if len(controls) != 1:
            raise GX3LiveError("GX3_LIVE_CONTROL_UNCONFIRMED", f"原生对话框没有唯一的 {role} 字段或按钮。")
        return controls[0]

    def click_button(self, dialog, button, *, synchronous=False):
        self.window.assert_target(allow_modal=True)
        self.require_foreground()
        hwnd = button.handle
        if (self._owned_windows() != [dialog.handle] or not hwnd or not self.gui.IsChild(dialog.handle, hwnd)
                or self.window._pid(hwnd) != self.window.pid or not self.gui.IsWindowEnabled(hwnd)):
            raise GX3LiveError("GX3_LIVE_CONTROL_CHANGED", "原生按钮或其对话框已经更换。")
        if synchronous:
            try:
                self.gui.SendMessageTimeout(hwnd, self.con.BM_CLICK, 0, 0, self.con.SMTO_ABORTIFHUNG, 1000)
            except Exception as exc:
                raise GX3LiveError("GX3_LIVE_CONTROL_UNCONFIRMED", "原生对话框未返回按钮操作结果。") from exc
        else:
            self.gui.PostMessage(hwnd, self.con.BM_CLICK, 0, 0)

    def file_dialog(self, path, *, export):
        action = EXPORT_FILE if export else IMPORT_FILE
        self.menu(EDIT_MENU, action)
        if export:
            prompt = self.dialog(("MELSOFT GX Works3",))
            text = self.control(prompt, "Text", automation_id="65535")
            message = " ".join(text.element_info.name.split())
            if message.startswith(("程序未转换。 要继续执行导出处理", "The program is not converted.")):
                self.click_button(prompt, self.control(prompt, "Button", automation_id="2", names=("OK", "确定")))
                raise GX3LiveError("GX3_LD_EXPORT_UNAVAILABLE", "活动梯形图尚未转换，暂无法导出。")
            if message not in {
                    "导出正在显示的梯形图。 确定吗？",
                    "The currently displayed ladder will be exported. Are you sure you want to continue?"}:
                raise GX3LiveError("GX3_LD_EXPORT_CONFIRMATION_UNCONFIRMED", "无法确认导出当前梯形图提示。")
            self.click_button(prompt, self.control(prompt, "Button", automation_id="6", names=("Yes", "是")))
            self.wait(lambda: not self.gui.IsWindowVisible(prompt.handle), "GX3_LD_EXPORT_PENDING",
                      "导出确认提示尚未关闭。")
        dialog = self.dialog((*action, "Open", "Save As", "打开", "另存为", "開く", "名前を付けて保存"))
        combos = self._controls(dialog, "ComboBox", automation_id="1136")
        if len(combos) != 1:
            combos = self._controls(dialog, "ComboBox", automation_id="FileTypeControlHost")
        if len(combos) != 1:
            raise GX3LiveError("GX3_LD_CSV_FORMAT_UNCONFIRMED", "文件对话框中没有唯一的普通梯形图 CSV 文件类型。")
        combo = combos[0]
        from pywinauto.uia_defines import NoPatternInterfaceError

        try:
            if not _CSV_TYPE.fullmatch(combo.selected_text()):
                combo.iface_expand_collapse.Expand()
                try:
                    matches = [item for item in combo.descendants(control_type="ListItem")
                               if _CSV_TYPE.fullmatch(item.element_info.name)]
                    if len(matches) != 1:
                        raise GX3LiveError("GX3_LD_CSV_FORMAT_UNCONFIRMED", "文件对话框没有唯一的纯 CSV 类型。")
                    matches[0].iface_selection_item.Select()
                finally:
                    combo.iface_expand_collapse.Collapse()
            if not _CSV_TYPE.fullmatch(combo.selected_text()):
                raise GX3LiveError("GX3_LD_CSV_FORMAT_UNCONFIRMED", "原生文件类型未保持为纯 CSV。")
        except NoPatternInterfaceError as exc:
            raise GX3LiveError("GX3_LD_CSV_FORMAT_UNCONFIRMED", "原生文件类型没有可回读的选择接口。") from exc
        candidates = [item for item in self._controls(dialog, "Edit")
                      if item.element_info.automation_id in {"1001", "1148", "1152"}]
        if len(candidates) != 1:
            raise GX3LiveError("GX3_LIVE_FILE_FIELD_UNCONFIRMED", "原生文件对话框没有唯一的文件名输入框。")
        filename = candidates[0]
        filename.set_edit_text(str(path))
        if filename.get_value() != str(path):
            raise GX3LiveError("GX3_LIVE_FILENAME_MISMATCH", "输入框没有保留选定的 CSV 绝对路径。")
        names = ("Save", "保存") if export else ("Open", "打开", "開く")
        button = self.control(dialog, "Button", automation_id="1", names=names)
        self.click_button(dialog, button)
        self.wait(lambda: not self.gui.IsWindowVisible(dialog.handle), "GX3_LIVE_FILE_DIALOG_PENDING",
                  "文件对话框尚未接受 CSV 路径。")

    def import_confirm(self):
        self.assert_ld_offline(allow_modal=True)
        dialog = self.dialog(("MELSOFT GX Works3", *IMPORT_FILE, "Confirm Import", "Import Confirmation"))
        message = self.control(dialog, "Text", automation_id="m_lblImportExMessage").element_info.name
        if not message.startswith(("读取指定的文件内容。是否读取？", "Read from the specified file.")):
            raise GX3LiveError("GX3_LD_IMPORT_CONFIRMATION_UNCONFIRMED", "无法确认当前程序的原生 CSV 导入提示。")
        combo = self.control(dialog, "ComboBox", automation_id="m_comboConversionMethod")
        names = ("Convert to line statement", "转换为行间声明", "转换为行声明", "行間ステートメントに変換")
        self._select_native_combo(combo, dialog, names)
        button = self.control(dialog, "Button", names=("Yes", "是", "はい"))
        self.assert_ld_offline(allow_modal=True)
        self.click_button(dialog, button)

    def _select_native_combo(self, combo, dialog, names):
        hwnd = combo.handle
        self.require_foreground()
        if (not hwnd or self._owned_windows() != [dialog.handle] or not self.gui.IsChild(dialog.handle, hwnd)
                or self.window._pid(hwnd) != self.window.pid
                or not self.gui.GetClassName(hwnd).startswith("WindowsForms10.COMBOBOX.")):
            raise GX3LiveError("GX3_LD_IMPORT_CONFIRMATION_UNCONFIRMED", "原生转换选项控件身份不符。")
        # CB_GETLBTEXT is a marshaled system message.
        send = ctypes.WinDLL("user32").SendMessageTimeoutW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                         wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        send.restype = wintypes.LPARAM
        failure = GX3LiveError("GX3_LD_IMPORT_CONFIRMATION_UNCONFIRMED", "未确认异常指令转换选项。")

        def message(code, wparam=0, lparam=0):
            result = ctypes.c_size_t()
            if not send(hwnd, code, wparam, lparam, self.con.SMTO_ABORTIFHUNG, 800, ctypes.byref(result)):
                raise failure
            return ctypes.c_ssize_t(result.value).value

        count = message(0x146)  # CB_GETCOUNT
        if count != 2:
            raise failure
        options = []
        for index in range(count):
            length = message(0x149, index)  # CB_GETLBTEXTLEN
            if not 0 < length < 128:
                raise failure
            label = ctypes.create_unicode_buffer(length + 1)
            if message(0x148, index, ctypes.addressof(label)) != length:  # CB_GETLBTEXT
                raise failure
            if _is_named(label.value, names):
                options.append(index)
        if len(options) != 1 or message(0x14E, options[0]) != options[0]:  # CB_SETCURSEL
            raise failure
        owner = self.gui.GetParent(hwnd)
        if not owner or (owner != dialog.handle and not self.gui.IsChild(dialog.handle, owner)):
            raise failure
        command = (1 << 16) | (self.gui.GetDlgCtrlID(hwnd) & 0xFFFF)  # CBN_SELCHANGE
        self.gui.SendMessageTimeout(owner, self.con.WM_COMMAND, command, hwnd, self.con.SMTO_ABORTIFHUNG, 800)
        if message(0x147) != options[0] or not _is_named(combo.selected_text(), names):  # CB_GETCURSEL
            raise failure
