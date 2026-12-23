# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Locate a Windows GX Works3 installation and read the two binary versions."""

from __future__ import annotations

from collections.abc import Iterator
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import re


@dataclass(frozen=True)
class GxWorks3Installation:
    executable: Path
    call_dll: Path
    executable_version: str
    call_dll_version: str

    @property
    def root(self) -> Path:
        return self.executable.parent


def _file_version(path: Path) -> str | None:
    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]
    size = version.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, buffer):
        return None
    value, length = ctypes.c_void_p(), wintypes.UINT()
    if not version.VerQueryValueW(buffer, "\\", ctypes.byref(value), ctypes.byref(length)) or length.value < 16:
        return None
    info = ctypes.cast(value, ctypes.POINTER(wintypes.DWORD))
    if info[0] != 0xFEEF04BD:
        return None
    return ".".join(str(part) for word in (info[2], info[3]) for part in (word >> 16, word & 0xFFFF))


def _root_candidates(root: Path) -> Iterator[Path]:
    yield root / "GXW3.exe"
    yield root / "GPPW3" / "GXW3.exe"


def _registered_executables() -> Iterator[Path]:
    import winreg

    def read(hive, path, name="", view=0):
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                value = winreg.QueryValueEx(key, name)[0]
                return os.path.expandvars(value.strip()) if isinstance(value, str) else ""
        except OSError:
            return ""

    classes = winreg.HKEY_CLASSES_ROOT
    com_server = read(classes, r"CLSID\{b8fb0f14-3102-4c45-bc50-ddd931402475}\InprocServer32",
                      view=winreg.KEY_WOW64_32KEY)
    if com_server:
        yield Path(com_server.strip('"')).parent / "GXW3.exe"
    association = read(classes, r".gx3")
    if association:
        command = read(classes, association + r"\shell\open\command")
        match = re.match(r'^\s*"?([^"]*?\bGXW3\.exe)(?:"|\s|$)', command, re.IGNORECASE)
        if match:
            yield Path(match[1])
    app_paths = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\GXW3.exe"
    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            executable = read(hive, app_paths, view=view)
            if executable:
                yield Path(executable.strip('"'))
            try:
                with winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view) as entries:
                    for index in range(winreg.QueryInfoKey(entries)[0]):
                        entry = uninstall + "\\" + winreg.EnumKey(entries, index)
                        if "gx works3" in read(hive, entry, "DisplayName", view).casefold():
                            location = read(hive, entry, "InstallLocation", view)
                            if location:
                                yield from _root_candidates(Path(location.strip('"')))
            except OSError:
                continue


def _fixed_drive_executables() -> Iterator[Path]:
    kernel = ctypes.windll.kernel32
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    drives = kernel.GetLogicalDrives()
    relative_roots = ("gxworks3", "MELSOFT", "MELSEC", "Program Files (x86)/MELSOFT", "Program Files/MELSOFT")
    for index in range(26):
        drive = f"{chr(65 + index)}:\\"
        if drives & (1 << index) and kernel.GetDriveTypeW(drive) == 3:
            for relative in relative_roots:
                yield from _root_candidates(Path(drive) / relative)
            yield Path(drive) / "GPPW3" / "GXW3.exe"


def _candidates() -> Iterator[Path]:
    executable = os.path.expandvars(os.environ.get("GXWORKS3_EXE", "").strip().strip('"'))
    root = os.path.expandvars(os.environ.get("GXWORKS3_ROOT", "").strip().strip('"'))
    if executable:
        yield Path(executable)
    if root:
        yield from _root_candidates(Path(root))
    yield from _registered_executables()
    yield from _fixed_drive_executables()


def find_gxworks3() -> GxWorks3Installation | None:
    """Return a complete, versioned installation when GX Works3 is available."""
    if os.name != "nt":
        return None
    seen = set()
    for candidate in _candidates():
        try:
            if candidate.name.casefold() != "gxw3.exe" or "\0" in str(candidate):
                continue
            executable = candidate.expanduser().resolve(strict=True)
            key = os.path.normcase(str(executable))
            if key in seen:
                continue
            seen.add(key)
            dll = executable.with_name("GXW3Call.dll")
            if executable.is_file() and dll.is_file():
                exe_version, dll_version = _file_version(executable), _file_version(dll)
                if exe_version and dll_version:
                    return GxWorks3Installation(executable, dll, exe_version, dll_version)
        except (OSError, RuntimeError, ValueError):
            continue
    return None
