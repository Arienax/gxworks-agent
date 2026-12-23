# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read and edit the program currently active in a bound GX Works3 window."""
from __future__ import annotations

from dataclasses import dataclass
import ntpath
from pathlib import Path
import re


_FRAME_CAPTION = re.compile(
    r"MELSOFT GX Works3(?P<leading_dirty>\s*\*)?\s+"
    r"(?P<path>.+?\.gx3)(?P<dirty>\s*\*)?(?:\s+-\s+\[.*\])?",
    re.IGNORECASE,
)
_PROGRAM_CAPTION = re.compile(
    r"(?P<name>.+?)\s+\[(?P<kind>PRG|FB|FUN)\]\s+"
    r"\[(?P<language>ST|LD|FBD/LD|FBD|SFC)\](?:\s+.*)?"
)
_EDITOR_CLASS_PREFIX = "WindowsForms10.Window.8."
_MAX_SELECTION_KEYS = 512


class GX3LiveError(RuntimeError):
    def __init__(self, code: str, message: str, *, edit_dispatched: bool = False):
        super().__init__(message)
        self.code = code
        self.edit_dispatched = edit_dispatched


@dataclass(frozen=True)
class ActiveProgram:
    handle: int
    name: str
    kind: str
    language: str


def _program(handle, title):
    match = _PROGRAM_CAPTION.fullmatch(title.strip())
    if not match:
        return None
    name, kind, language = match.groups()
    if language == "FBD/LD":
        name = re.sub(r"^(?:程序本体|Program Body)\s*[:：]\s*", "", name)
    return ActiveProgram(handle, name.removesuffix("*").rstrip(), kind, language)


def _project_caption(title, path, owns):
    from gxworks2.engineering_files import _abbreviated_project_path

    match = _FRAME_CAPTION.fullmatch(title.strip())
    if match is None:
        return None
    caption_path = match["path"]
    dirty = bool(match["dirty"] or match["leading_dirty"])
    if ntpath.isabs(caption_path) and ntpath.normcase(ntpath.normpath(caption_path)) == ntpath.normcase(str(path)):
        return "full_caption", dirty
    if _abbreviated_project_path(caption_path, path) and owns():
        return "file_owner_and_abbreviated_caption", dirty
    return None


def _normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _replacement_span(source, old, new, expected_source):
    if (not isinstance(old, str) or not old or not isinstance(new, str)
            or any("\x00" in value for value in (old, new))):
        raise GX3LiveError("GX3_ST_INVALID_REPLACEMENT", "须提供非空选区原文及有效替换文本。")
    source, old, new = map(_normalize, (source, old, new))
    if expected_source is not None and source != _normalize(expected_source):
        raise GX3LiveError("GX3_ST_SOURCE_CHANGED", "活动 ST 正文与预期正文不同。")
    start = source.find(old)
    if start < 0:
        raise GX3LiveError("GX3_ST_SPAN_NOT_FOUND", "活动 ST 正文中没有匹配的选区原文。")
    if source.find(old, start + 1) >= 0:
        raise GX3LiveError("GX3_ST_SPAN_AMBIGUOUS", "活动 ST 正文中有多个匹配，请扩大选区并包含唯一上下文。")
    prefix = source[:start]
    return prefix, old, new, prefix + new + source[start + len(old):]


def read_active_st(*, process_id: int, project_path: str | Path, program: str) -> dict:
    """Read unsaved ST from the active editor's UI Automation Name."""
    from .live_windows import GxWorks3Window

    with GxWorks3Window(process_id, project_path, program, "ST") as window:
        source = window.st_editor().source()
        return dict(status="read", source=_normalize(source), **window.receipt())


def _replace_st(window, old, new, expected_source):
    editor = window.st_editor()
    before = _normalize(editor.source())
    prefix, old, new, after = _replacement_span(before, old, new, expected_source)
    if old == new:
        return dict(status="unchanged", edit_dispatched=False, **window.receipt())

    anchor = prefix.rsplit("\n", 1)[-1]
    line = prefix.count("\n") + 1
    if len(anchor) + len(old) > _MAX_SELECTION_KEYS:
        raise GX3LiveError("GX3_ST_SELECTION_TOO_FAR", "行内列偏移或选区过长，无法安全定位。")
    editor.focus()
    with editor.clipboard() as clipboard:
        if line == 1:
            editor.keys("^{HOME}")
        else:
            editor.jump_line(line, before.count("\n") + 1)
        if anchor:
            editor.select_right(len(anchor))
            if _normalize(clipboard.copy()) != anchor:
                raise GX3LiveError("GX3_ST_ANCHOR_MISMATCH", "编辑器选区上下文与活动 ST 正文不同。")
            editor.keys("{RIGHT}")
        editor.select_right(len(old))
        if _normalize(clipboard.copy()) != old:
            raise GX3LiveError("GX3_ST_SELECTION_MISMATCH", "编辑器选区与本次指定原文不同。")
        if _normalize(editor.source()) != before:
            raise GX3LiveError("GX3_ST_SOURCE_CHANGED", "选择替换范围期间活动 ST 正文已改变。")
        clipboard.replace(new)
        try:
            editor.confirm_source(after)
            result = dict(status="verified", edit_dispatched=True, **window.receipt())
        except GX3LiveError as exc:
            if exc.edit_dispatched:
                raise
            raise GX3LiveError(exc.code, str(exc), edit_dispatched=True) from exc
        except Exception as exc:
            raise GX3LiveError("GX3_ST_READBACK_UNCONFIRMED", "ST 操作后无法确认活动正文。",
                               edit_dispatched=True) from exc
    result["clipboard_status"] = clipboard.restore_status
    return result


def replace_active_st(*, process_id: int, project_path: str | Path, program: str, old: str, new: str,
                      expected_source: str | None = None) -> dict:
    """Replace one verified selection without saving the project."""
    from .live_windows import GxWorks3Window

    with GxWorks3Window(process_id, project_path, program, "ST") as window:
        return _replace_st(window, old, new, expected_source)
