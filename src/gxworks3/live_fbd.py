# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""GX Works3 FBD/LD network navigation and verified single-value replacement."""
from __future__ import annotations

import re

from .live import GX3LiveError
from .live_commands import FIND_MENU, NETWORK_LIST, LiveCommands
from .live_windows import GxWorks3Window


_REPLACE_STRING = ("Replace Character String", "Replace String", "替换字符串", "替换字符", "文字列置換")
_NETWORK_NAME = re.compile(r"(?:(?:Network(?: Block)?|网络块|网络|ネットワーク)[ No.：:#]*\s*)?(\d+)", re.IGNORECASE)
_TOKEN = re.compile(r"[A-Za-z0-9_]+")


def _number(value):
    match = _NETWORK_NAME.fullmatch(value.strip())
    return int(match[1]) if match else None


def _network_rows(dialog, number):
    for row in dialog.descendants():
        if row.element_info.control_type not in ("ListItem", "DataItem"):
            continue
        values = row.children()
        name = values[0].element_info.name if values else row.element_info.name
        if _number(name) == number and row.is_visible() and row.is_enabled():
            yield row


def _double_click_network_row(commands, dialog, row):
    from pywinauto.mouse import double_click

    def target_at(point):
        hwnd = commands.gui.WindowFromPoint(point)
        if (not hwnd or commands.window._pid(hwnd) != commands.window.pid
                or (hwnd != dialog.handle and not commands.gui.IsChild(dialog.handle, hwnd))):
            return False
        expected = tuple(row.element_info.element.GetRuntimeId())
        hit = commands.uia.from_point(*point)
        while hit is not None:
            if expected and tuple(hit.element_info.element.GetRuntimeId()) == expected:
                return True
            if hit.handle == dialog.handle:
                break
            hit = hit.parent()
        return False

    commands.window.assert_target(allow_modal=True)
    commands.require_foreground()
    if commands._owned_windows() != [dialog.handle] or not row.is_visible() or not row.is_enabled():
        raise GX3LiveError("GX3_FBD_NETWORK_LIST_CHANGED", "网络列表对话框或目标行已更换。")
    bounds = row.rectangle()
    point = (bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2
    if bounds.left >= bounds.right or bounds.top >= bounds.bottom or not target_at(point):
        raise GX3LiveError("GX3_FBD_NETWORK_ROW_OCCLUDED", "目标网络行的原生位置被遮挡或未通过窗口命中检查。")
    commands.require_foreground()
    double_click(coords=point)


def _network_jump(commands, network):
    if type(network) is not int or network < 0:
        raise GX3LiveError("GX3_FBD_NETWORK_INVALID", "须指定原生列表中的非负网络编号。")
    commands.menu(FIND_MENU, NETWORK_LIST)
    program = commands.window.program_name
    dialog = commands.dialog((*NETWORK_LIST, f"梯形图块一览[程序本体 : {program}]",
                              f"FBD Network Block List[Program Body : {program}]"))
    rows = list(_network_rows(dialog, network))
    if len(rows) != 1:
        raise GX3LiveError("GX3_FBD_NETWORK_ROW_UNCONFIRMED", "原生列表中没有唯一可见且名称匹配的网络行。")
    # The manual specifies a double-click on the matching list row (PDF page 462).
    _double_click_network_row(commands, dialog, rows[0])
    return dialog


def _network_element(window, commands, network):
    page = window.assert_target(allow_modal=True)
    pane = commands.uia.window(handle=page.handle)
    items = [one for one in pane.descendants()
             if one.element_info.control_type in ("Group", "TreeItem", "DataItem")
             and _number(one.element_info.name) == network]
    return items[0] if len(items) == 1 else None


def jump_active_fbd(*, process_id, project_path, program, network):
    with GxWorks3Window(process_id, project_path, program, "FBD/LD") as window:
        commands = LiveCommands(window)
        state = window.receipt()
        _network_jump(commands, network)
        item = _network_element(window, commands, network)
        verified = bool(item and item.has_keyboard_focus())
        return dict(status="verified" if verified else "dispatched", network=network, jump_dispatched=True,
                    network_focus_verified=verified, **state)


def _selected_token(network_element, token):
    from pywinauto.uia_defines import NoPatternInterfaceError

    selected = []
    for item in network_element.descendants():
        if item.element_info.name != token:
            continue
        try:
            if item.iface_selection_item.CurrentIsSelected:
                selected.append(item)
        except NoPatternInterfaceError:
            continue
    return selected[0] if len(selected) == 1 else None


def replace_active_fbd_value(*, process_id, project_path, program, network, old, new):
    """Use the editor's single Replace action only after witnessing its selected item."""
    if not all(isinstance(value, str) and _TOKEN.fullmatch(value) for value in (old, new)) or old == new:
        raise GX3LiveError("GX3_FBD_VALUE_INVALID", "须提供两个不同的简单设备、标签或字面值。")
    with GxWorks3Window(process_id, project_path, program, "FBD/LD") as window:
        commands = LiveCommands(window)
        state = window.receipt()
        _network_jump(commands, network)
        element = _network_element(window, commands, network)
        if element is None or _selected_token(element, old) is None:
            raise GX3LiveError("GX3_FBD_VALUE_READBACK_UNAVAILABLE",
                               "FBD/LD 编辑器未公开该网络内已选中旧值的可回读单元。")
        if commands._owned_windows():
            raise GX3LiveError("GX3_FBD_NETWORK_LIST_OPEN", "网络列表仍打开，未取得活动编辑器的替换作用域。")
        commands.menu(FIND_MENU, _REPLACE_STRING)
        dialog = commands.dialog(_REPLACE_STRING)
        before_field = commands.control(dialog, "Edit", names=("Find String", "查找字符串", "検索文字列"))
        after_field = commands.control(dialog, "Edit", names=("Replace String", "替换字符串", "置換文字列"))
        scope = commands.control(dialog, "RadioButton", names=("Current Editor", "Active Editor", "当前编辑器"))
        whole = commands.control(dialog, "CheckBox", names=("Match Whole Word Only", "全字匹配", "完全一致"))
        find = commands.control(dialog, "Button", names=("Find Next", "查找下一个", "次を検索"))
        replace = commands.control(dialog, "Button", names=("Replace", "替换", "置換"))
        scope.iface_selection_item.Select()
        if whole.iface_toggle.CurrentToggleState == 0:
            whole.iface_toggle.Toggle()
        before_field.iface_value.SetValue(old)
        after_field.iface_value.SetValue(new)
        if (before_field.iface_value.CurrentValue != old or after_field.iface_value.CurrentValue != new
                or not scope.iface_selection_item.CurrentIsSelected or whole.iface_toggle.CurrentToggleState != 1):
            raise GX3LiveError("GX3_FBD_REPLACE_SCOPE_UNCONFIRMED", "原生替换对话框未保留当前编辑器和全词设置。")
        element = _network_element(window, commands, network)
        item = _selected_token(element, old) if element is not None else None
        if item is None:
            raise GX3LiveError("GX3_FBD_REPLACE_TARGET_CHANGED", "替换前已选中的旧值或网络归属改变。")
        original_identity = tuple(item.element_info.element.GetRuntimeId())
        if not original_identity:
            raise GX3LiveError("GX3_FBD_REPLACE_TARGET_CHANGED", "选中的 FBD 元素没有可核对的 UIA 身份。")
        commands.click_button(dialog, find, synchronous=True)
        element = _network_element(window, commands, network)
        match = _selected_token(element, old) if element is not None else None
        if match is None or tuple(match.element_info.element.GetRuntimeId()) != original_identity:
            raise GX3LiveError("GX3_FBD_FIND_TARGET_MISMATCH", "原生查找结果没有停在指定网络的原值单元。")
        commands.click_button(dialog, replace)

        def changed():
            active = _network_element(window, commands, network)
            target = _selected_token(active, new) if active is not None else None
            return target is not None and tuple(target.element_info.element.GetRuntimeId()) == original_identity

        try:
            commands.wait(changed, "GX3_FBD_REPLACE_READBACK_MISMATCH", "未能确认同一 FBD 网络单元的新值。")
        except GX3LiveError as exc:
            raise GX3LiveError(exc.code, str(exc), edit_dispatched=True) from exc
        except Exception as exc:
            raise GX3LiveError("GX3_FBD_REPLACE_READBACK_UNAVAILABLE", "无法回读替换后的 FBD 网络单元。",
                               edit_dispatched=True) from exc
        return dict(status="verified", network=network, edit_dispatched=True, **state)
