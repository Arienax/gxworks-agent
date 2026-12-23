# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Visible GX Works2 ASC import on a new, isolated structured project only."""

from __future__ import annotations

import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from gxw.project_metadata import initialize_created_project_gui
from gxw.project_templates import blank_fbd_baseline
from gxw.st_program import project_context_snapshot
from plc.target_identity import SERIES_FX, target_series

from .engineering_errors import NativeEngineeringDriverError
from .engineering_observations import _compile_summary_counts, _post_native_client_click
from .engineering_window import EngineeringWindow
from .finder import GXWorks2Finder
from .native_locale import standard_yes_no_captions
from .navigation import (
    accessible_children,
    tree_item_client_point,
    uia_window,
    verify_tree_item,
)
from .project_profiles import native_project_profile
from .st_asc import ASCError
from .warm_compile_session import _start_driver

# GD2ComUIProjectDataConvert 10002,10016 and GD2Ctrl 10079,10021,10001.
_CAPTIONS = {
    'zh-CN': (
        '读取ASC格式文件',
        '是否读取ASC格式的数据？',
        '是否删除已选择的数据？',
        '已完成。',
        '保存工程吗？',
    ),
    'en': (
        'Read ASC Format File',
        'Do you want to read the ASC format data?',
        'Do you want to delete the selected file?',
        'Completed.',
        'Do you want to save the project?',
    ),
    'ja': (
        'ASC形式ファイルの読出',
        'ASC形式のデータの読出しを実行してよろしいですか？',
        '選択されたデータを削除してもよろしいですか？',
        '完了しました。',
        'プロジェクトを保存しますか？',
    ),
}


class ASCUnavailable(RuntimeError):
    """No native action was started. Keep the generated sources and ASC."""


def _tree(driver):
    owner = driver._window()
    (tree,) = [
        t
        for t in owner.descendants(class_name='SysTreeView32')
        if t.control_id() == 12051 and t.is_visible() and t.is_enabled()
    ]
    pid = driver.session.process_id
    root = uia_window(tree.handle, pid)

    def visit(node, path):
        for child in accessible_children(node):
            key = path + (child.element_info.name,)
            yield key, child
            if (key[0] == driver._text('nav_settings') and len(key) < 5) or (
                key[0] == driver._text('nav_pous') and len(key) < 3
            ):
                yield from visit(child, key)

    return tree, list(visit(root, ()))


def _modal(driver):
    """Ignore disabled parent pickers and progress windows that disappear mid-read."""
    import win32gui as w

    found = []
    for dlg in driver._dialogs():
        handle = dlg.handle
        if not w.IsWindowVisible(handle) or not w.IsWindowEnabled(handle):
            continue
        try:
            caption = w.GetWindowText(handle)
            body = driver._dialog_text(dlg)
            buttons = {
                b.control_id(): b.window_text()
                for b in dlg.descendants(class_name='Button')
                if b.is_enabled() and b.is_visible()
            }
        except Exception:
            if w.IsWindow(handle):
                raise
            continue
        if 2005 not in buttons and buttons and w.IsWindow(handle):
            found.append((dlg, caption, body, buttons))
    if len(found) > 1:
        raise ASCError('ASC 导入过程中出现多个活动弹窗。')
    return found[0] if found else None


def _answer(driver, modal, control):
    # The file picker remains disabled behind the nested ASC confirmation.
    # Bind the active modal and its button directly, never send global keys.
    import win32gui as w
    import win32process

    dlg, _, _, buttons = modal
    if control in (6, 7) and not standard_yes_no_captions(buttons.get(6), buttons.get(7)):
        raise ASCError('无法确认 GX Works2 是/否按钮。')
    driver._frame_identity()
    button = w.GetDlgItem(dlg.handle, control)
    if (
        control not in buttons
        or w.GetAncestor(dlg.handle, 3) != driver.session.window_handle
        or win32process.GetWindowThreadProcessId(button)[1] != driver.session.process_id
        or not w.IsChild(dlg.handle, button)
        or not w.IsWindowEnabled(button)
    ):
        raise ASCError('ASC 弹窗已脱离本次 GX Works2 进程。')
    EngineeringWindow(driver)._foreground(dlg.handle)
    w.PostMessage(button, 0x00F5, 0, 0)
    driver._wait(lambda: not w.IsWindowVisible(dlg.handle), 'GX Works2 尚未处理 ASC 操作确认。')


def _remove_placeholder(driver, resource, program):
    import win32gui as w

    for name, root in [(resource, 'nav_settings'), (program, 'nav_pous')]:
        tree, entries = _tree(driver)
        matches = [
            (key, item)
            for key, item in entries
            if len(key) == 3 and key[0] == driver._text(root) and key[-1] == name
        ]
        if len(matches) != 1:
            raise ASCError(f'无法定位新建模板中的 {name}。')
        key, item = matches[0]
        binding = {'owner': driver._window(), 'process_id': driver.session.process_id}
        EngineeringWindow(driver)._foreground()
        tree.set_focus()
        driver.ui._select_native_tree_item(tree, item, **binding)
        _post_native_client_click(tree.handle, *tree_item_client_point(tree, item))
        time.sleep(0.25)
        EngineeringWindow(driver)._foreground()
        verify_tree_item(tree, item, **binding)
        if not item.iface_selection_item.CurrentIsSelected or item.element_info.name != name:
            raise ASCError('空白模板的导航选中项已发生变化。')
        w.PostMessage(tree.handle, 0x100, 0x2E, 0x01530001)
        w.PostMessage(tree.handle, 0x101, 0x2E, 0xC1530001)
        modal = driver._wait(lambda: _modal(driver), '未确认空白模板的删除提示。')
        if modal[1] != driver._text('application') or modal[2] != _CAPTIONS[driver.native_ui_language][2]:
            raise ASCError('模板清理遇到未识别提示：' + modal[2])
        _answer(driver, modal, 6)
        driver._wait(
            lambda key=key: driver._window().is_enabled() and key not in dict(_tree(driver)[1]),
            'GX Works2 未移除占位程序。',
        )
        driver._idle()


def _import(driver, path, program):
    picker, question, _, done, _ = _CAPTIONS[driver.native_ui_language]
    EngineeringWindow(driver)._foreground()
    driver._command(0x426)
    dialog = driver._wait(lambda: _modal(driver), '未打开读取 ASC 格式文件窗口。')
    if dialog[1] != picker or 1 not in dialog[3]:
        raise ASCError('未确认 ASC 文件选择窗口。')
    driver._file_name(dialog[0], path)

    def nested():
        active = _modal(driver)
        return active if active and active[0].handle != dialog[0].handle else None

    confirmation = driver._wait(nested, '未收到读取 ASC 格式的确认。')
    if confirmation[1] != driver._text('application') or confirmation[2].split('\n')[0] != question:
        raise ASCError('读取 ASC 格式失败：' + confirmation[2])
    _answer(driver, confirmation, 6)

    def completed():
        result = nested()
        if result:
            return result
        # The completion dialog may already be gone. A newly registered POU
        # lets us proceed to the mandatory full snapshot comparison below.
        if not driver._dialogs() and driver._window().is_enabled():
            try:
                _, entries = _tree(driver)
            except Exception as error:
                # Import rebuilds the tree while the frame is temporarily enabled.
                # Re-read stale UIA elements on the next poll, never repeat import.
                if getattr(error, 'hresult', None) != -2147220992:  # UIA_E_ELEMENTNOTAVAILABLE
                    raise
                return False
            return any(key[0] == driver._text('nav_pous') and len(key) == 3 and key[-1] == program
                       for key, _ in entries)
        return False

    result = driver._wait(completed, '未收到 ASC 导入完成提示，也未找到本次导入的程序。', timeout=90)
    if result is not True:
        if result[1] != driver._text('application') or result[2] != done or set(result[3]) not in ({1}, {2}):
            raise ASCError('GX Works2 未完整导入 ASC：' + result[2])
        _answer(driver, result, next(iter(result[3])))
    driver._wait(lambda: driver._window().is_enabled() and not driver._dialogs(), '等待 ASC 导入完成。')
    EngineeringWindow(driver)._foreground()
    driver._idle()


def _entry_path(driver, paths, plan, *, allow_unassigned=False):
    settings = driver._text('nav_settings')
    expected = driver._text(
        'nav_execution' if target_series(plan.cpu)[0] == SERIES_FX else 'nav_scan_program'
    )
    matches = [key for key in paths if key[0] == settings and key[2:] == ('MAIN', plan.task, plan.program)]
    if len(matches) != 1:
        raise ASCError('工程树中没有唯一的 MAIN 任务和入口程序登记。')
    path = matches[0]
    if path[1] != expected and not (
        allow_unassigned
        and expected == driver._text('nav_scan_program')
        and path[1] == driver._text('nav_no_execution_type')
    ):
        raise ASCError(f'MAIN 执行类型为“{path[1]}”，应为“{expected}”。')
    return path


def _register_scan(driver, plan):
    """Assign the newly imported MAIN by GX Works2's Project view drag and drop."""
    tree, entries = _tree(driver)
    path = _entry_path(driver, [key for key, _ in entries], plan, allow_unassigned=True)
    if path[1] != driver._text('nav_no_execution_type'):
        return path
    import win32gui
    from pywinauto import mouse

    destination = (path[0], driver._text('nav_scan_program'))
    source, target = ([item for key, item in entries if key == k] for k in (path[:3], destination))
    if len(source) != 1 or len(target) != 1:
        raise ASCError('无法唯一定位 MAIN 或扫描程序分组。')
    binding = {'owner': driver._window(), 'process_id': driver.session.process_id}
    EngineeringWindow(driver)._foreground()
    tree.set_focus()
    driver.ui._select_native_tree_item(tree, source[0], **binding)
    for item in (source[0], target[0]):
        verify_tree_item(tree, item, **binding)
        tree_item_client_point(tree, item)

    def point(item):
        # UIA rectangles and mouse input use physical pixels. Client message
        # coordinates are logical on a DPI-scaled Mitsubishi tree.
        rect = item.rectangle()
        coords = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        if win32gui.WindowFromPoint(coords) != tree.handle:
            raise ASCError('程序设置树节点被遮挡，无法登记扫描程序。')
        return coords

    start, end = point(source[0]), point(target[0])
    if not source[0].iface_selection_item.CurrentIsSelected:
        raise ASCError('当前选择不是新导入的 MAIN。')
    x, y = start
    driver._frame_identity()
    mouse.move(coords=start)
    mouse.press(coords=start)
    try:
        for n in range(1, 11):
            pos = (x + (end[0] - x) * n // 10, y + (end[1] - y) * n // 10)
            if win32gui.WindowFromPoint(pos) != tree.handle:
                raise ASCError('程序设置树的拖动路径发生变化。')
            mouse.move(coords=pos)
            time.sleep(0.04)
    finally:
        mouse.release(coords=win32gui.GetCursorPos())
    driver._wait(lambda: destination + path[2:] in dict(_tree(driver)[1]), 'MAIN 未进入扫描程序分组。')
    EngineeringWindow(driver)._foreground()
    driver._idle()
    return _entry_path(driver, [key for key, _ in _tree(driver)[1]], plan)


def _close_readback(driver, saved):
    driver._foreground()
    driver._command(0x401)

    def state():
        return _modal(driver) or (driver._empty_warm_frame(driver._frame_identity()) and 'closed')

    modal = driver._wait(state, '等待冷重开工程关闭。')
    if modal != 'closed':
        if (
            modal[1] != driver._text('application')
            or modal[2] != _CAPTIONS[driver.native_ui_language][4]
            or driver.path.read_bytes() != saved
        ):
            raise ASCError('冷重开后遇到异常提示或文件已变化。')
        _answer(driver, modal, 7)
    driver._wait(
        lambda: (
            driver._empty_warm_frame(driver._frame_identity())
            and not driver._dialogs()
            and driver._window().is_enabled()
        ),
        '未确认只读副本已关闭。',
    )


def _activate_empty_frame(driver):
    """A splash screen can reclaim focus. Never repeat an open or import command."""
    timeout = driver.timeout
    try:
        driver.timeout = min(4.0, timeout)
        window = EngineeringWindow(driver)
        try:
            window._foreground()
        except NativeEngineeringDriverError as exc:
            if (exc.observation or {}).get('dialogs') != [] or not driver._empty_warm_frame(
                driver._frame_identity()
            ):
                raise
            if driver._dialogs() or not driver._window().is_enabled():
                raise
            window._foreground()
    finally:
        driver.timeout = timeout


@contextmanager
def _project(path, cpu, receipt):
    finder = GXWorks2Finder()
    if finder.find_running() is not None:
        raise ASCUnavailable('已有 GX Works2 窗口，未启动新的 ASC 导入。')
    driver = None
    try:
        driver = _start_driver(finder, path, native_project_profile(cpu).cpu, 30)
        process = finder.started_process
        if not driver.owned or process.pid != driver.session.process_id:
            raise ASCError('GX Works2 新进程身份未确认。')
        receipt.update(
            pid=process.pid, version=driver.session.software_version, language=driver.native_ui_language
        )
        time.sleep(0.6)
        _activate_empty_frame(driver)
        driver.switch_project(path, driver.cpu)
        driver._idle()
        yield driver
        driver.close_owned_window()
        process.wait(timeout=driver.timeout)
    finally:
        # This process only ever opens our temporary copy. Never close a pre-existing IDE.
        process = finder.started_process
        if driver is not None:
            driver.close()
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=20)
            receipt['forced_close'] = True
        receipt['exited'] = process is not None and process.poll() is not None


def _compile(driver):
    try:
        return driver.compile_current({'revision': 1, 'public_checks_requested': True})
    except NativeEngineeringDriverError:
        # Some progress frames contain the POU name but no percentage. Recover
        # the original confirmed command's fresh output without dispatching again.
        if not (driver._pending_compile_run or {}).get('confirmation_dispatched'):
            raise
        driver._wait(lambda: not driver._dialogs() and driver._window().is_enabled(), '等待本次编译结束。')
        receipt = driver.read_current_compile_result(revision=1)
        if receipt.get('status') != 'observed':
            raise
        return receipt


def generate_asc_project(plan, report, notify):
    """Caller holds DesktopResourceLock. No user project is accepted as an input."""
    try:
        import pythoncom
        import pywinauto  # noqa: F401 - check before starting the IDE
    except ImportError as exc:
        raise ASCUnavailable(f'本机缺少 GX Works2 桌面自动化依赖 {exc.name}，已保留源码和 ASC。') from exc
    raw = initialize_created_project_gui(blank_fbd_baseline(plan.cpu))
    template = project_context_snapshot(raw)
    if (
        len(template['pous']) != 1
        or len(template['tasks']) != 1
        or template['pous'][0]['language'] != 'fbd'
    ):
        raise ASCUnavailable('新建结构化模板无法确认唯一的占位程序。')
    pythoncom.CoInitialize()
    try:
        with tempfile.TemporaryDirectory(prefix='gxasc-') as folder:
            path = Path(folder) / 'project.gxw'
            path.write_bytes(raw)
            source = path.with_suffix('.asc')
            source.write_bytes(plan.data)
            report.update(phase='open', session={}, cold_session={})
            with _project(path, plan.cpu, report['session']) as driver:
                report['phase'] = 'asc_import'
                _remove_placeholder(driver, template['tasks'][0]['resource'], template['pous'][0]['name'])
                _import(driver, source, plan.program)
                report['program'] = plan.verify(driver.snapshot())
                report.update(asc_import='passed', phase='scan_registration')
                report['registered_task_path'] = _register_scan(driver, plan)
                report.update(phase='compile')
                notify('native_compile', '已核对 ASC 导入内容，正在执行全部编译和程序检查')
                run = _compile(driver)
                counts = _compile_summary_counts(
                    run['output'],
                    public_checks_requested=True,
                    native_ui_language=driver.native_ui_language,
                )
                if not run.get('completed') or not counts:
                    raise ASCError('本次编译结果不完整。')
                report.update(
                    counts=counts,
                    output=run['output'],
                    diagnostics=run['diagnostics'],
                    gx_compile='failed' if counts['Error'] else 'passed',
                    phase='save',
                )
                saved = driver.snapshot()
                if plan.verify(saved) != report['program']:
                    raise ASCError('编译后的主程序身份发生变化。')
                report['native_save'] = 'passed'
            notify('cold_reopen', '正在新进程中打开已保存的 GXW 并核对 ST 单元及任务')
            report['phase'] = 'cold_reopen'
            cold = path.with_name('reopened.gxw')
            cold.write_bytes(saved)
            with _project(cold, plan.cpu, report['cold_session']) as driver:
                if report['session']['pid'] == driver.session.process_id:
                    raise ASCError('冷重开进程与编译进程未分离。')
                reopened = driver.read_saved_project()
                if reopened != saved or plan.verify(reopened) != report['program']:
                    raise ASCError('冷重开回读与保存文件不一致。')
                tree = [key for key, _ in _tree(driver)[1]]
                owners = {k[-1] for k in tree if k[0] == driver._text('nav_pous') and len(k) == 3}
                bound = _entry_path(driver, tree, plan)
                if bound != report['registered_task_path'] or not owners.issuperset(
                    plan.units.keys() | plan.structures.keys()
                ):
                    raise ASCError('重开后工程树缺少程序、结构体或任务登记。')
                report.update(
                    task_path=bound,
                    execution_type='scan' if bound[1] == driver._text('nav_scan_program') else 'execution',
                    units=list(plan.units),
                    structures=list(plan.structures),
                    global_count=len(plan.globals),
                )
                _close_readback(driver, saved)
            report.update(phase='completed', cold_reopen='passed')
            return saved
    finally:
        pythoncom.CoUninitialize()
