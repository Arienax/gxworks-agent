# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Win32 CSV transport for the currently active GX Works2 ladder document."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import time

from gxw.native_locale import ui_text

from .engineering_files import _NativeFileUse, _abbreviated_project_path
from .live_ladder import LiveLadderDiffError, _session_identity
from .native_locale import inspect_native_language, native_edit_menu_commands
from .ui_automation import PywinautoGXWorks2UIAutomation
from .ui_observations import live_editor_version_tier, require_adapted_live_layout
from .warm_window import WarmWindowAutomation


@dataclass(frozen=True)
class _ProgramEditorText:
    write_mode: str
    read_modes: tuple[str, ...]
    step_suffix: str
    export_prompt: str
    import_prompt: str
    import_notice: str
    settings_notices: tuple[str, ...]
    export_progress: str
    import_progress: str


_EDITOR_TEXT = {
    "zh-CN": _ProgramEditorText(
        "写入", ("读出", "读取"), "步",
        "将当前显示的梯形图写入至CSV文件。 确定吗？",
        "读取指定的文件内容。 确定吗？",
        "注意 ·当前程序编辑器的设置内容将被放弃。 "
        "·当前打开的窗口过多，读取可能会花费较长时间。 ·读取后请执行程序检查。",
        ("·必要时进行扩展设置。", "·必要时进行扩展设置。(默认)", "·必要时进行扩展设置。（默认）"),
        "程序写入中...",
        "文件读入中...",
    ),
    "en": _ProgramEditorText(
        "Write", ("Read",), "Step",
        "Currently displayed ladder will be written to CSV file. Are you sure you want to continue?",
        "Read from the specified file. Are you sure you want to continue?",
        "Caution - Current setting contents for program editor will be discarded. "
        "- It may take several minutes to read if many windows are open. - Please check program after reading.",
        ("- Set Extension Setting as required.", "- Set Extension Setting as required. (Default)"),
        "Writing program to CSV file...",
        "Reading from file...",
    ),
    "ja": _ProgramEditorText(
        "書込", ("読出",), "ステップ",
        "表示中の回路をCSVファイルへ書き込みます。 よろしいですか？",
        "指定されたファイルの内容を読み出します。 よろしいですか?",
        "注意 ・現在のプログラムエディタの設定内容は破棄されます。 "
        "・開いているウィンドウが多い場合、読み出しに時間がかかる場合があります。 "
        "・読み出し後にプログラムチェックを行ってください。",
        (),
        "プログラム書込中...",
        "ファイル読込中...",
    ),
}
_PROGRESS_TRANSITION = object()
_BLOCKED_STATES = (
    ("run_write_active", r"RUN\s*中(?:写入|書込)|Write\s+during\s+RUN", "工程处于 RUN 中写入状态。"),
    ("simulation_active", r"模拟中|仿真中|シミュレーション中|\(Simulating\)|\[PRG\]\s*Simulat", "工程处于模拟状态。"),
    ("monitoring_active", r"监视中|モニタ中|\(Monitoring\)|\[PRG\]\s*(?:监视|Monitor|モニタ)", "工程处于监视状态。"),
    ("unconverted_program", r"(?:未转换|未変換)\s*[:：]|Unconverted\s*:", "工程存在未转换梯形图。"),
)
_COMMENT_PAGE = re.compile(r"^(?:Device Comment\s+|软元件注释\s*|デバイスコメント\s+).+\s*$", re.I)
_UNCONVERTED_NOTICE = re.compile(r"未转换|未変換|\bunconverted\b|\bnot (?:been )?converted\b", re.I)


def editor_blocked_state(titles):
    for code, pattern, message in _BLOCKED_STATES:
        if any(re.search(pattern, title, re.I) for title in titles):
            return code, message
    return None


@dataclass(frozen=True)
class _Target:
    project_path: Path
    program_name: str
    cpu: str
    document: int
    language: str
    codepages: tuple[int, ...] = ()
    software_version: str = ""
    version_support_tier: str = ""


class LiveLadderWindow(WarmWindowAutomation):
    def __init__(self, finder, *, program):
        super().__init__(program=program)
        self._finder = finder

    def local_ladder(self, session, target):
        from gxw.offline_project import read_offline_project
        from gxw.models import GXWFormatError
        from gxw.protection import GXWProtectionError
        from gxw.project_metadata import read_project_settings
        from .live_ladder_local import LocalLadderUnsupported
        from .live_ladder_local_ui import LocalLadderWindow

        try:
            project = read_offline_project(target.project_path.read_bytes())
            metadata, = (value for name, value in project.streams.items() if name.endswith(".prj"))
            info, = (value for name, value in project.streams.items() if name.endswith(".pji"))
            context = read_project_settings(metadata, info)
            source, = (source for source in project.sources()
                       if source["name"] == target.program_name and source["language"] == "ladder")
        except GXWProtectionError:
            raise
        except (GXWFormatError, OSError, ValueError) as error:
            raise LocalLadderUnsupported("无法从已绑定工程确认简单 LD 工程类型。") from error
        if (context.get("native_project_type") != "simple" or context.get("use_labels") is not False
                or source["unit_kind"] != "program"):
            raise LocalLadderUnsupported("物理局部编辑要求无标签的简单 LD 工程。")
        return LocalLadderWindow(self, session, target, project=project)

    def _frame(self, session, path):
        current = self._finder.find_running(process_id=session.process_id)
        if current is None or _session_identity(current) != _session_identity(session):
            raise LiveLadderDiffError("stale_session", "GX Works2 窗口身份已经改变。")
        actual_path = Path(current.project_name)
        matches = actual_path.is_absolute() and actual_path.resolve() == path
        if not matches and _abbreviated_project_path(current.project_name, path):
            owner = _NativeFileUse(path)
            try:
                matches = owner.owns(current.process_id, current.process_started)
            finally:
                owner.close()
        if not current.project_open or not matches:
            raise LiveLadderDiffError("unbound_project", "活动窗口无法绑定到指定 GXW 工程路径。")
        return current

    @staticmethod
    def _send_with_timeout(handle, message, wparam=0, lparam=0):
        import ctypes
        from ctypes import wintypes

        send = ctypes.windll.user32.SendMessageTimeoutW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                         wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        send.restype = wintypes.LPARAM
        result = ctypes.c_size_t()
        if not send(handle, message, wparam, lparam, 0x0003, 1000, ctypes.byref(result)):
            raise TimeoutError("读取 GX Works2 原生窗口状态超时。")
        return result.value

    def _mdi_state(self, session):
        import win32gui
        import win32process

        frame = session.window_handle
        mdi = win32gui.FindWindowEx(frame, 0, "MDIClient", None)
        if not mdi or win32gui.FindWindowEx(frame, mdi, "MDIClient", None):
            raise LiveLadderDiffError("unbound_document", "GX Works2 的编辑器容器缺失或不唯一。")
        document = self._send_with_timeout(mdi, 0x0229)  # WM_MDIGETACTIVE
        if document and (win32gui.GetParent(document) != mdi or (
                win32process.GetWindowThreadProcessId(document)[1] != session.process_id)):
            raise LiveLadderDiffError("unbound_document", "无法确认活动文档属于指定会话。")
        return mdi, document

    def _require_offline(self, session):
        if state := editor_blocked_state([session.title, *self._child_window_titles(session)]):
            raise LiveLadderDiffError(*state)

    @staticmethod
    def _page_pattern(program, language, *, writable):
        labels = _EDITOR_TEXT[language]
        modes = (labels.write_mode,) if writable else labels.read_modes
        mode_pattern = "|".join(re.escape(mode) for mode in modes)
        read_only_suffix = "" if writable else r"(?:\s+\((?:Read Only|只读|読み取り専用)\))?"
        return re.compile(r"\[PRG\]\s*(?:" + mode_pattern + r")\s+" + program
                          + read_only_suffix + r"\s+[0-9]+\s*" + re.escape(labels.step_suffix) + r"s?", re.I)

    def _active_document_handle(self, session, program, language):
        import win32gui

        self._require_offline(session)
        _, document = self._mdi_state(session)
        caption = win32gui.GetWindowText(document).strip() if document else ""
        if self._page_pattern(r".+", language, writable=False).fullmatch(caption):
            raise LiveLadderDiffError("read_only_mode", "活动程序处于读出模式，请在 IDE 中确认所需模式。")
        if not self._page_pattern(re.escape(program), language, writable=True).fullmatch(caption):
            raise LiveLadderDiffError("document_not_writable", "未确认目标程序处于活动的离线写入模式。")
        return document

    def _dialogs(self, session):
        import win32gui
        import win32process

        handles = set(self._native_dialog_handles(session))

        def visit(handle, _):
            if (win32gui.IsWindowVisible(handle) and win32gui.GetClassName(handle) == "#32770"
                    and win32process.GetWindowThreadProcessId(handle)[1] == session.process_id):
                handles.add(handle)
            return True

        win32gui.EnumWindows(visit, None)
        win32gui.EnumChildWindows(session.window_handle, visit, None)
        # The comment table embeds a modeless child dialog. It remains visible
        # while the CSV popup disables the frame, so identify it by MDI ancestry.
        mdi = win32gui.FindWindowEx(session.window_handle, 0, "MDIClient", None)
        if mdi:
            for handle in tuple(handles):
                if not win32gui.GetWindowLong(handle, -16) & 0x40000000:  # WS_CHILD
                    continue
                child = handle
                while win32gui.GetParent(child) not in (0, mdi, session.window_handle):
                    child = win32gui.GetParent(child)
                if (win32gui.GetParent(child) == mdi
                        and _COMMENT_PAGE.fullmatch(win32gui.GetWindowText(child).strip())):
                    handles.remove(handle)
        return sorted(handles)

    def inspect_live_ladder_target(self, session, *, project_path, program_name, activate=False):
        from gxw.protection import check_project_access

        path = Path(project_path).expanduser()
        if not path.is_absolute() or path.suffix.casefold() != ".gxw" or not path.is_file():
            raise LiveLadderDiffError("unbound_project", "请指定当前工程文件的绝对 GXW 路径。")
        path = path.resolve()
        check_project_access(path)
        import win32gui

        current = self._frame(session, path)
        try:
            language = inspect_native_language(current.process_id, current.executable)
        except (OSError, ValueError) as error:
            raise LiveLadderDiffError("unsupported_window", "当前 GX Works2 界面资源语言无法确认。") from error
        tier = live_editor_version_tier(current.software_version)
        if tier is None or language not in _EDITOR_TEXT:
            raise LiveLadderDiffError("unsupported_window", "当前软件版本或界面语言超出活编辑范围。")
        if self._dialogs(current) or not win32gui.IsWindowEnabled(current.window_handle):
            raise LiveLadderDiffError("window_busy", "GX Works2 当前有未完成的操作或原生对话框。")
        self._require_offline(current)
        layout = None
        if tier == "adapted":
            try:
                layout = require_adapted_live_layout(current, language)
                self._verify_csv_menu(current, language)
            except (OSError, RuntimeError, ValueError) as error:
                raise LiveLadderDiffError("unsupported_window", str(error)) from error
        window = self._main_window(current)
        root, group = ui_text("nav_pous", language), ui_text("nav_programs", language)
        paths = ((root, group, program_name), (group, program_name)) if language != "en" else (
            (root, group, program_name),)
        try:
            tree, item = self._find_project_tree_item(window, current.process_id, paths)
        except (RuntimeError, IndexError) as error:
            raise LiveLadderDiffError("unbound_document", "无法在原生工程导航中唯一定位目标程序。") from error
        if layout is not None and (self._mdi_state(current)[0], tree.handle) != layout:
            raise LiveLadderDiffError("unbound_document", "活编辑容器或工程树身份已改变。")
        try:
            document = self._active_document_handle(current, program_name, language)
        except LiveLadderDiffError as error:
            if not activate or error.code != "document_not_writable":
                raise
            document = self._open_program_page(current, path, language, program_name, window, tree, item)
        profile, project_language = self.project_status(current, language)
        if profile is None or not profile.program_supported:
            raise LiveLadderDiffError("unknown_cpu", "无法从原生状态栏确认梯形图 CPU。")
        return _Target(path, program_name, profile.cpu, document, language,
                       tuple(project_language["codepage_candidates"]), current.software_version, tier)

    def _verify_csv_menu(self, session, language):
        native_edit_menu_commands(session, language, {
            ui_text("dialog_csv_read", language): self.READ_CSV_COMMAND,
            ui_text("dialog_csv_write", language): self.WRITE_CSV_COMMAND,
        })

    def _open_program_page(self, session, path, language, program, window, tree, item):
        import win32gui
        from .navigation import open_tree_item

        def ready():
            current = self._frame(session, path)
            if self._dialogs(current) or not win32gui.IsWindowEnabled(current.window_handle):
                raise LiveLadderDiffError("window_busy", "目标程序切换期间出现原生对话框。")
            self._require_offline(current)
            return current

        current = ready()
        mdi, active = self._mdi_state(current)
        escaped = re.escape(program)
        read = self._page_pattern(escaped, language, writable=False)
        write = self._page_pattern(escaped, language, writable=True)
        matches = []
        child = win32gui.FindWindowEx(mdi, 0, None, None)
        while child:
            caption = win32gui.GetWindowText(child).strip()
            if read.fullmatch(caption):
                raise LiveLadderDiffError("read_only_mode", "目标程序处于读出模式。")
            if write.fullmatch(caption):
                matches.append(child)
            child = win32gui.FindWindowEx(mdi, child, None, None)
        if len(matches) > 1:
            raise LiveLadderDiffError("unbound_document", "有多个同名的写入程序页。")
        current = ready()
        if self._mdi_state(current) != (mdi, active):
            raise LiveLadderDiffError("stale_target", "定位目标程序前活动页面已经改变。")
        if matches:
            self._send_with_timeout(mdi, 0x0222, matches[0])  # WM_MDIACTIVATE
        else:
            try:
                open_tree_item(tree, item, owner=window, process_id=current.process_id,
                               open_selected=self._send_tree_enter, check_window=ready)
            except RuntimeError as error:
                if isinstance(error, LiveLadderDiffError):
                    raise
                raise LiveLadderDiffError("unbound_document", "无法打开原生工程导航中的目标程序。") from error
        deadline = time.monotonic() + min(self.timeout, 4)
        while True:
            current = ready()
            try:
                document = self._active_document_handle(current, program, language)
                if matches and document != matches[0]:
                    raise LiveLadderDiffError("stale_target", "定位后程序窗口身份发生变化。")
                return document
            except LiveLadderDiffError as error:
                if error.code != "document_not_writable" or time.monotonic() >= deadline:
                    raise
            time.sleep(.05)

    def _bound(self, session, target):
        current = self._frame(session, target.project_path)
        if self._active_document_handle(current, target.program_name, target.language) != target.document:
            raise LiveLadderDiffError("stale_target", "活动编辑页面已发生变化。")

    def _only_dialog(self, session, target, handle):
        import win32gui

        self._bound(session, target)
        if (self._dialogs(session) != [handle] or not win32gui.IsWindowEnabled(handle)
                or win32gui.GetAncestor(handle, 3) != session.window_handle):
            raise LiveLadderDiffError("unexpected_dialog", "原生对话框变化或不属于该工程窗口。")

    def _wait_dialog_for_csv(self, session, target):
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            handles = self._dialogs(session)
            if len(handles) > 1:
                raise LiveLadderDiffError("unexpected_dialog", "出现多个原生对话框。")
            if handles:
                self._only_dialog(session, target, handles[0])
                return handles[0]
            time.sleep(0.05)
        raise TimeoutError("GX Works2 未显示所需的 CSV 对话框。")

    @staticmethod
    def _children_with_class(dialog, name):
        import win32gui

        return [child for child in PywinautoGXWorks2UIAutomation._native_descendants(dialog)
                if win32gui.GetClassName(child).casefold() == name.casefold()
                and win32gui.IsWindowVisible(child)]

    def _click_known(self, session, target, dialog, captions):
        import win32gui
        import win32process

        self._only_dialog(session, target, dialog)
        buttons = [child for child in self._children_with_class(dialog, "Button")
                   if win32gui.GetDlgCtrlID(child) in (1, 6) and win32gui.IsWindowEnabled(child)
                   and win32process.GetWindowThreadProcessId(child)[1] == session.process_id
                   and _caption_matches(win32gui.GetWindowText(child), captions)]
        if len(buttons) != 1:
            raise LiveLadderDiffError("unexpected_dialog", "CSV 对话框的确认按钮缺失或不唯一。")
        win32gui.PostMessage(buttons[0], 0x00F5, 0, 0)  # BM_CLICK

    def _confirm_csv(self, session, target, dialog, *, importing):
        import win32gui

        title = win32gui.GetWindowText(dialog).strip()
        labels = _EDITOR_TEXT[target.language]
        caption = ui_text("dialog_csv_read" if importing else "dialog_csv_write", target.language)
        texts = [(child, " ".join(self._read_control_text(child).split()))
                 for child in self._children_with_class(dialog, "Static")]
        content = " ".join(value for _, value in texts if value)
        if _UNCONVERTED_NOTICE.search(content):
            raise LiveLadderDiffError("unconverted_program", "GX Works2 提示存在未转换的梯形图。")
        permitted = {labels.export_prompt}
        if importing:
            permitted = {labels.import_prompt + " " + labels.import_notice}
            for settings in labels.settings_notices:
                permitted.add(" ".join((labels.import_prompt, settings, labels.import_notice)))
                permitted.add(" ".join((labels.import_prompt, labels.import_notice, settings)))
        recognized = content in permitted or (
            importing and self._is_split_import_confirmation(dialog, texts, labels, target.language)
        )
        if title not in {ui_text("application", target.language), caption} or not recognized:
            raise LiveLadderDiffError("unexpected_dialog", f"GX Works2 显示了不同的 CSV 提示：{title} {content}")
        captions = {"确定", "是", "Yes", "OK"}
        if target.language == "ja":
            captions.add("はい")
        self._click_known(session, target, dialog, captions)

    def _is_split_import_confirmation(self, dialog, texts, labels, language):
        import win32gui

        settings, default, changed, extension_label = {
            "zh-CN": ("·必要时进行扩展设置。(", "默认", "有更改", "扩展设置..."),
            "ja": ("・拡張設定は必要に応じ設定してください。(", "デフォルト", "変更あり", "拡張設定..."),
            "en": ("- Set Extension Setting as required. (", "Default", "Changed", "Extension Setting..."),
        }[language]
        expected = {40007: labels.import_prompt, 40008: settings,
                    40009: default, 40010: "/", 40011: changed, 40012: ")",
                    40013: labels.import_notice}
        visible = [(win32gui.GetDlgCtrlID(handle), value) for handle, value in texts if value]
        # Some Windows configurations hide the alternative-setting indicator.
        without_alternative = {key: text for key, text in expected.items() if key not in (40010, 40011)}
        if len(visible) != len(dict(visible)) or dict(visible) not in (expected, without_alternative):
            return False
        extension = win32gui.GetDlgItem(dialog, 40014)
        return (extension in self._children_with_class(dialog, "Button")
                and _caption_matches(win32gui.GetWindowText(extension), {extension_label}))

    def _read_control_text(self, handle):
        import ctypes

        buffer = ctypes.create_unicode_buffer(4096)
        count = self._send_with_timeout(handle, 0x000D, len(buffer), ctypes.addressof(buffer))  # WM_GETTEXT
        if count >= len(buffer) - 1:
            raise LiveLadderDiffError("unexpected_dialog", "CSV 对话框包含超出已知长度的提示。")
        return buffer.value

    def _choose_csv(self, session, target, dialog, path, *, importing):
        import ctypes
        import win32gui
        import win32process

        captions = {"打开", "Open"} if importing else {"另存为", "Save As", "保存", "Save"}
        titles = {ui_text("dialog_csv_read" if importing else "dialog_csv_write", target.language), *captions}
        title = win32gui.GetWindowText(dialog).strip()
        if title not in titles:
            self._only_dialog(session, target, dialog)
            content = " ".join(" ".join(self._read_control_text(child).split())
                               for child in self._children_with_class(dialog, "Static")).strip()
            if _UNCONVERTED_NOTICE.search(content):
                raise LiveLadderDiffError("unconverted_program", "GX Works2 提示存在未转换的梯形图。")
            raise LiveLadderDiffError("unexpected_dialog", f"GX Works2 显示了不同的 CSV 文件选择提示：{title} {content}")
        edits = [child for child in self._children_with_class(dialog, "Edit")
                 if win32gui.IsWindowEnabled(child)
                 and win32process.GetWindowThreadProcessId(child)[1] == session.process_id
                 and self._is_filename_edit(dialog, child)]
        if len(edits) != 1:
            raise LiveLadderDiffError("unexpected_dialog", "CSV 文件名输入框缺失或不唯一。")
        self._only_dialog(session, target, dialog)
        filename = ctypes.create_unicode_buffer(str(path))
        actual = ctypes.create_unicode_buffer(len(filename))
        edit = edits[0]
        if (not self._send_with_timeout(edit, 0x000C, 0, ctypes.addressof(filename))  # WM_SETTEXT
                or not self._send_with_timeout(edit, 0x000D, len(actual), ctypes.addressof(actual))  # WM_GETTEXT
                or actual.value != str(path)):
            raise LiveLadderDiffError("file_dialog_path", "CSV 文件选择窗口未保留指定路径。")
        self._click_known(session, target, dialog, {"打开", "Open", "确定", "OK"} if importing
                          else {"保存", "Save", "确定", "OK"})

    @staticmethod
    def _is_filename_edit(dialog, edit):
        import win32gui

        if win32gui.GetDlgCtrlID(edit) in (0x480, 0x47C):  # edt1, or direct filename Edit
            return True
        parent = win32gui.GetParent(edit)
        while parent and parent != dialog:
            if win32gui.GetClassName(parent) not in {"ComboBox", "ComboBoxEx32"}:
                return False
            if win32gui.GetDlgCtrlID(parent) == 0x47C:  # cmb13
                return True
            parent = win32gui.GetParent(parent)
        return False

    def _open_csv(self, session, target, *, importing):
        import win32gui

        if self.inspect_live_ladder_target(session, project_path=target.project_path,
                                           program_name=target.program_name) != target:
            raise LiveLadderDiffError("stale_target", "发出 CSV 命令前目标程序已经改变。")
        command = self.READ_CSV_COMMAND if importing else self.WRITE_CSV_COMMAND
        win32gui.PostMessage(session.window_handle, 0x0111, command, 0)  # WM_COMMAND
        return self._wait_dialog_for_csv(session, target)

    def _next_dialog(self, session, target, previous):
        import win32gui

        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if not win32gui.IsWindowVisible(previous):
                return self._wait_dialog_for_csv(session, target)
            time.sleep(0.05)
        raise TimeoutError("上一个 GX Works2 CSV 对话框尚未关闭。")

    def _progress_count(self, session, target, dialog, *, importing):
        import win32gui
        import win32process

        expected_title = ui_text("dialog_csv_read" if importing else "dialog_csv_write", target.language)
        title = win32gui.GetWindowText(dialog).strip()
        if (title not in ("", expected_title)
                or win32gui.GetAncestor(dialog, 3) != session.window_handle):
            return None
        children = [win32gui.GetDlgItem(dialog, control_id) for control_id in (10001, 10002, 10003, 10004)]
        classes = ("Button", "Static", "Static", "msctls_progress32")
        if any(not child or not win32gui.IsChild(dialog, child) or win32gui.GetClassName(child) != class_name
               or win32process.GetWindowThreadProcessId(child)[1] != session.process_id
               for child, class_name in zip(children, classes)):
            return None
        labels = _EDITOR_TEXT[target.language]
        prefix = labels.import_progress if importing else labels.export_progress
        label = self._read_control_text(children[1]).strip()
        percent_label = self._read_control_text(children[2]).strip()
        counts = re.fullmatch(re.escape(prefix) + r"\s*\[([0-9]{1,12})/([0-9]{1,12})\]", label)
        percent = re.fullmatch(r"([0-9]{1,3})\s*%", percent_label)
        if (label and not counts) or (percent_label and (not percent or int(percent[1]) > 100)):
            return None
        if not title or not label or not percent_label:
            return _PROGRESS_TRANSITION
        current, total = map(int, counts.groups())
        if current == total == 0:
            return _PROGRESS_TRANSITION
        return current if 0 <= current <= total and total > 0 else None

    def _finish(self, session, target, submitted_dialog, destination=None):
        import win32gui

        deadline = time.monotonic() + self.timeout
        stable = None
        last_count = -1
        transition = None
        while time.monotonic() < deadline:
            dialogs = self._dialogs(session)
            new_dialogs = sorted(set(dialogs) - {submitted_dialog})
            if new_dialogs:
                handle = new_dialogs[0]
                try:
                    count = self._progress_count(session, target, handle, importing=destination is None)
                except (TimeoutError, win32gui.error):
                    if win32gui.IsWindowVisible(handle):
                        raise
                    continue
                if not win32gui.IsWindowVisible(handle):
                    continue
                if len(new_dialogs) != 1 or count is None:
                    title = self._native_window_title(handle)
                    raise LiveLadderDiffError("unexpected_dialog", f"CSV 操作期间出现不同的原生对话框：{title}")
                if count is _PROGRESS_TRANSITION:
                    now = time.monotonic()
                    if not transition or transition[0] != handle:
                        transition = handle, now
                    elif now - transition[1] >= 0.5:
                        raise LiveLadderDiffError("unexpected_dialog", "CSV 进度框没有显示已确认的状态文字。")
                    time.sleep(0.05)
                    continue
                transition = None
                if count > last_count:
                    last_count = count
                    deadline = time.monotonic() + self.timeout
            if not dialogs and win32gui.IsWindowEnabled(session.window_handle):
                if destination is None:
                    self._bound(session, target)
                    return
                if destination.is_file():
                    stat = destination.stat()
                    signature = stat.st_size, stat.st_mtime_ns
                    now = time.monotonic()
                    if stable and stable[0] == signature and now - stable[1] >= 0.1 and stat.st_size > 2:
                        self._bound(session, target)
                        return
                    if not stable or stable[0] != signature:
                        stable = signature, now
            time.sleep(0.05)
        raise TimeoutError("未确认 GX Works2 CSV 操作已结束。")

    def export_live_ladder_program(self, session, destination, *, target):
        if destination.exists():
            raise ValueError("CSV 导出目标必须是新的文件。")
        confirmation = self._open_csv(session, target, importing=False)
        self._confirm_csv(session, target, confirmation, importing=False)
        dialog = self._next_dialog(session, target, confirmation)
        self._choose_csv(session, target, dialog, destination, importing=False)
        self._finish(session, target, dialog, destination)

    def import_live_ladder_program(self, session, source, *, target):
        dialog = self._open_csv(session, target, importing=True)
        self._choose_csv(session, target, dialog, source, importing=True)
        confirmation = self._next_dialog(session, target, dialog)
        self._confirm_csv(session, target, confirmation, importing=True)
        try:
            self._finish(session, target, confirmation)
        except LiveLadderDiffError as error:
            error.outcome = "unknown"
            raise


def _caption_matches(caption, accepted):
    return re.sub(r"\s*\(&[A-Za-z]\)(?=\s*(?:\.\.\.)?$)", "", caption.strip()).replace("&", "") in accepted
