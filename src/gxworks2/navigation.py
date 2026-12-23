# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Resolve exact paths using the accessibility provider of the bound HWND."""

from .engineering_errors import NativeEngineeringDriverError
from .engineering_observations import _window_dpi_context

def accessible_children(node):
    from pywinauto.uia_defines import NoPatternInterfaceError

    try:
        pattern = node.iface_expand_collapse
    except NoPatternInterfaceError:
        return node.children(control_type="TreeItem")
    if pattern.CurrentExpandCollapseState in (0, 2):  # Collapsed, PartiallyExpanded
        pattern.Expand()
    return node.children(control_type="TreeItem")


def uia_window(handle, process_id):
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=handle).wrapper_object()
    if window.handle != handle or window.process_id() != process_id:
        raise RuntimeError("GX Works2辅助功能窗口身份已改变。")
    return window


def _bound_tree(tree, owner, process_id):
    import win32gui
    import win32process

    handle, owner_handle = tree.handle, owner.handle
    if (not win32gui.IsWindow(owner_handle) or not win32gui.IsWindow(handle)
            or win32process.GetWindowThreadProcessId(owner_handle)[1] != process_id
            or win32process.GetWindowThreadProcessId(handle)[1] != process_id
            or not win32gui.IsChild(owner_handle, handle)
            or win32gui.GetClassName(handle) != "SysTreeView32"
            or win32gui.GetDlgCtrlID(handle) != tree.control_id()
            or not win32gui.IsWindowEnabled(handle)):
        raise RuntimeError("GX Works2原生导航树身份已改变或不可操作。")
    return handle


def tree_item(tree, path, *, owner, process_id):
    handle = _bound_tree(tree, owner, process_id)
    parent = uia_window(handle, process_id)
    for index, name in enumerate(path):
        _bound_tree(tree, owner, process_id)
        children = accessible_children(parent) if index else parent.children(control_type="TreeItem")
        matches = [child for child in children if child.element_info.name == name]
        if not matches:
            raise IndexError(f"GX Works2原生导航路径缺失：{path!r}")
        if len(matches) != 1:
            raise RuntimeError(f"GX Works2原生导航路径不唯一：{path!r}")
        parent = matches[0]
        if parent.process_id() != process_id:
            raise RuntimeError("GX Works2原生导航节点不属于当前进程。")
    return parent


def verify_tree_item(tree, item, *, owner, process_id):
    handle = _bound_tree(tree, owner, process_id)
    root = uia_window(handle, process_id).element_info
    node = item.element_info
    while node is not None and node.process_id == process_id:
        node = node.parent
        if node is not None and node == root:
            return
    raise RuntimeError("GX Works2原生导航节点不属于当前树。")


def select_tree_item(tree, item, *, owner, process_id):
    verify_tree_item(tree, item, owner=owner, process_id=process_id)
    selection = item.iface_selection_item
    selection.Select()
    verify_tree_item(tree, item, owner=owner, process_id=process_id)
    if not selection.CurrentIsSelected:
        raise RuntimeError("GX Works2原生导航未确认节点选择。")


def open_tree_item(tree, item, *, owner, process_id, open_selected, check_window):
    binding = dict(owner=owner, process_id=process_id)
    select_tree_item(tree, item, **binding)
    check_window()
    verify_tree_item(tree, item, **binding)
    if not item.iface_selection_item.CurrentIsSelected:
        raise RuntimeError("原生树节点在打开前发生变化。")
    open_selected(tree)


def tree_item_client_point(tree, item):
    import ctypes
    from ctypes import wintypes
    import win32gui
    from pywinauto.uia_defines import NoPatternInterfaceError

    try:
        item.iface_scroll_item.ScrollIntoView()
    except NoPatternInterfaceError:
        pass  # Some visible native tree items omit the scroll pattern.
    rect = item.rectangle()
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        raise NativeEngineeringDriverError('目标任务当前没有可见的原生树节点。')

    handle = tree.handle
    with _window_dpi_context(handle) as api:
        to_logical = api.PhysicalToLogicalPointForPerMonitorDPI
        to_physical = api.LogicalToPhysicalPointForPerMonitorDPI
        for convert in (to_logical, to_physical):
            convert.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            convert.restype = wintypes.BOOL
        hit_window = api.WindowFromPhysicalPoint
        hit_window.argtypes = [wintypes.POINT]
        hit_window.restype = wintypes.HWND

        def map_point(convert, x, y):
            point = wintypes.POINT(x, y)
            if not convert(handle, ctypes.byref(point)):
                raise NativeEngineeringDriverError('无法确认原生导航节点的 DPI 坐标。')
            return point.x, point.y

        # UIA reports physical screen coordinates. The TreeView button
        # messages consume coordinates in the target's logical client area.
        left, top = win32gui.ScreenToClient(handle, map_point(to_logical, rect.left, rect.top))
        right, bottom = win32gui.ScreenToClient(handle, map_point(to_logical, rect.right, rect.bottom))
        client_left, client_top, client_right, client_bottom = win32gui.GetClientRect(handle)
        left, top = max(left, client_left), max(top, client_top)
        right, bottom = min(right, client_right), min(bottom, client_bottom)
        if left >= right or top >= bottom:
            raise NativeEngineeringDriverError('所选任务不在可见的工程树内。')
        point = ((left + right) // 2, (top + bottom) // 2)
        physical = map_point(to_physical, *win32gui.ClientToScreen(handle, point))
        if hit_window(wintypes.POINT(*physical)) != handle:
            raise NativeEngineeringDriverError('所选任务不在可见的工程树内。')
    return point
