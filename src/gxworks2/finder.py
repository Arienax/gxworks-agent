# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import ctypes
import json
import os
from itertools import chain
from pathlib import Path
import subprocess

from storage.session import SessionStore
from storage.user_data import legacy_user_data_dir, user_data_dir
from .models import GXWorks2Session
from gxw.native_locale import LANGUAGES, ui_text


_EMPTY_TITLES = {ui_text('application', language) for language in LANGUAGES}


class GXWorks2Finder:
    PROCESS_NAMES = {"gd2.exe"}
    INSTALL_CANDIDATES = (
        Path(r"C:\Program Files (x86)\MELSOFT\GPPW2\GD2.exe"),
        Path(r"C:\MELSEC\GPPW2\GD2.exe"),
        Path(r"D:\GXWORKS2\GPPW2\GD2.exe"),
    )

    def find_executable(self, *, sessions=None, remember=True):
        configured = os.path.expandvars(os.environ.get("GXWORKS2_EXE", "").strip().strip('"'))
        if configured and Path(configured).is_file() and Path(configured).name.casefold() == 'gd2.exe':
            return Path(configured).resolve()
        cache_file = user_data_dir() / "gxworks2-installation.json"
        adapted = self._cached_executable(cache_file.with_name("gxworks2-native-profile.json"))
        if adapted is not None and adapted.name.casefold() == 'gd2.exe' and adapted.is_file():
            return adapted.resolve()
        cached = self._cached_executable(cache_file)
        legacy_cached = None
        if cached is None and (legacy_dir := legacy_user_data_dir()) is not None:
            legacy_cached = self._cached_executable(legacy_dir / cache_file.name)
        if sessions is None:
            sessions = self.list_running()
        running = (Path(session.executable) for session in sessions if session.executable)
        candidates = chain(running, filter(None, (cached, legacy_cached)), self._installation_candidates())
        seen = set()
        for candidate in candidates:
            key = str(candidate).casefold()
            if key not in seen:
                seen.add(key)
                if candidate.name.casefold() == 'gd2.exe' and candidate.is_file():
                    executable = candidate.resolve()
                    if remember and executable != cached:
                        try:
                            SessionStore._write_json(cache_file, {"gx_works2_executable": str(executable)})
                        except OSError:
                            pass  # A read-only user data directory must still support discovery.
                    return executable
        return None

    def inspect_native_environment(self, installation=None, *, executable=None, include_metadata=False):
        """Return read-only installation and compatibility metadata."""
        from .native_environment import inspect_native_environment

        return inspect_native_environment(installation, executable=executable, include_metadata=include_metadata, finder=self)

    @staticmethod
    def installation_root(executable):
        parent = Path(executable).parent
        return parent.parent if parent.name.casefold() == 'gppw2' else parent

    @staticmethod
    def _cached_executable(cache_file):
        try:
            record = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        value = record.get("gx_works2_executable") if isinstance(record, dict) else None
        return Path(value) if isinstance(value, str) and Path(value).is_absolute() else None

    def _installation_candidates(self):
        yield from self._registered_executables()
        yield from self.INSTALL_CANDIDATES
        for root in self._fixed_drives():
            for suffix in ('Program Files (x86)/MELSOFT/GPPW2/GD2.exe', 'Program Files/MELSOFT/GPPW2/GD2.exe',
                           'MELSOFT/GPPW2/GD2.exe', 'MELSEC/GPPW2/GD2.exe', 'GXWORKS2/GPPW2/GD2.exe'):
                yield root / suffix

    @staticmethod
    def _fixed_drives():
        if os.name != 'nt':
            return []
        kernel = ctypes.windll.kernel32
        mask = kernel.GetLogicalDrives()
        return [Path(f'{chr(65 + index)}:\\') for index in range(26)
                if mask & (1 << index) and kernel.GetDriveTypeW(f'{chr(65 + index)}:\\') == 3]

    @staticmethod
    def _registered_executables():
        if os.name != 'nt':
            return []
        import winreg
        candidates = []
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                def value(key, name):
                    try:
                        return str(winreg.QueryValueEx(key, name)[0]).strip().strip('"')
                    except OSError:
                        return ''
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\GD2.exe',
                                        0, winreg.KEY_READ | view) as key:
                        path = value(key, '')
                        if path:
                            candidates.append(Path(os.path.expandvars(path)))
                except OSError:
                    pass
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
                                        0, winreg.KEY_READ | view) as uninstall:
                        for index in range(winreg.QueryInfoKey(uninstall)[0]):
                            try:
                                with winreg.OpenKey(uninstall, winreg.EnumKey(uninstall, index)) as key:
                                    if value(key, 'DisplayName').strip().casefold() != 'gx works2':
                                        continue
                                    location = value(key, 'InstallLocation')
                                    if location:
                                        root = Path(os.path.expandvars(location))
                                        candidates.extend((root / 'GPPW2/GD2.exe', root / 'GD2.exe'))
                            except OSError:
                                continue
                except OSError:
                    pass
        return candidates

    def list_running(self, *, process_id=None):
        if process_id is not None and (type(process_id) is not int or process_id <= 0):
            raise ValueError("An explicit GX Works2 process id must be a positive integer")
        requested_pid = process_id
        if os.name != "nt":
            return []
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        matches = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def visit(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            # Native warnings use the same MELSOFT/GX title as the frame.
            # Never bind the engineering session to a #32770 modal dialog.
            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))
            if class_buffer.value != "GXW2FrameWnd":
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            title_buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buffer, length + 1)
            title = title_buffer.value.strip()
            if "GX Works2" not in title:
                return True
            process_id = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            if requested_pid is not None and process_id.value != requested_pid:
                return True
            executable = self._process_image(kernel32, process_id.value)
            if executable and Path(executable).name.casefold() not in self.PROCESS_NAMES:
                return True
            project_name = self._project_name_from_title(title)
            matches.append(
                GXWorks2Session(
                    process_id=int(process_id.value),
                    window_handle=int(hwnd),
                    title=title,
                    executable=executable,
                    project_open=bool(project_name),
                    project_name=project_name,
                    project_state_known=(title in _EMPTY_TITLES),
                    process_started=self._process_started(kernel32, process_id.value),
                    software_version=self._file_version(executable),
                )
            )
            return True

        user32.EnumWindows(callback_type(visit), 0)
        return matches

    def find_running(self, *, process_id=None):
        matches = self.list_running(process_id=process_id)
        if len(matches) > 1:
            from agent_runtime.tool_errors import ToolPreconditionError
            raise ToolPreconditionError(
                "AMBIGUOUS_NATIVE_TARGET", "多个 GX Works2 工程已打开，请明确选择目标。",
                next_actions=({"tool": "list_gxworks2_sessions"},))
        return matches[0] if matches else None

    @staticmethod
    def _process_image(kernel32, process_id):
        from ctypes import wintypes
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                       wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        query_limited_information = 0x1000
        handle = kernel32.OpenProcess(query_limited_information, False, process_id)
        if not handle:
            return ""
        try:
            size = ctypes.c_ulong(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return buffer.value
            return ""
        finally:
            kernel32.CloseHandle(handle)

    @staticmethod
    def _process_started(kernel32, process_id):
        from ctypes import wintypes
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME) for _ in range(4))]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(0x1000, False, process_id)
        if not handle:
            return ""
        try:
            values = [wintypes.FILETIME() for _ in range(4)]
            if kernel32.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                return str((values[0].dwHighDateTime << 32) | values[0].dwLowDateTime)
            return ""
        finally:
            kernel32.CloseHandle(handle)

    @staticmethod
    def _file_version(path):
        try:
            import win32api
            value = win32api.GetFileVersionInfo(path, "\\")
            return ".".join(str(part) for word in (value["FileVersionMS"], value["FileVersionLS"])
                            for part in (word >> 16, word & 0xffff))
        except Exception:
            return ""

    @staticmethod
    def _project_name_from_title(title):
        normalized = str(title or "").strip()
        if not normalized or normalized in _EMPTY_TITLES:
            return ""

        # A GX Works2 MDI title is normally shaped like:
        #   MELSOFT系列 GX Works2 (工程未设置) - [[PRG]写入 MAIN 84步]
        # The final bracketed part is the active editor, not the project.  It
        # changes when the user opens MAIN, device comments, parameters, etc.
        # Binding overwrite protection to that child title would therefore
        # create a different baseline for every editor.  Prefer the stable
        # text carried by the GX Works2 frame itself.
        for separator in (" - ", " — ", " – "):
            parts = [
                part.strip()
                for part in normalized.split(separator)
                if part.strip()
            ]
            for index, part in enumerate(parts):
                marker = part.find("GX Works2")
                if marker < 0:
                    continue
                suffix = part[marker + len("GX Works2") :].strip()
                if suffix:
                    return suffix
                # Retain compatibility with titles such as
                # ``Fixture - GX Works2`` used by older installations, but
                # never use a segment after GX Works2: that is the MDI child.
                if index > 0:
                    candidate = parts[index - 1]
                    if "MELSOFT" not in candidate and not candidate.startswith("["):
                        return candidate
                return ""
        return ""

    def start(self):
        executable = self.find_executable()
        if executable is None:
            return None
        # Keep the launched PID so an automatic import cannot adopt a window
        # opened by someone else while GX is starting.
        self._started_process = subprocess.Popen(
            [str(executable)], cwd=executable.parent,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.started_process_id = self._started_process.pid
        return executable

    @property
    def started_process(self):
        return getattr(self, '_started_process', None)
