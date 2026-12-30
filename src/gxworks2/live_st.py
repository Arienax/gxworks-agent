# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Edit a uniquely anchored ST fragment in an engineer's open GX Works2 project."""
from contextlib import contextmanager
from hashlib import sha256
import re

from .engineering_driver import NativeEngineeringDriver
from .engineering_errors import NativeEngineeringDriverError
from .rich_edit import editor_handle, read_text, require_writable_editor
from .ui_observations import live_editor_version_tier


def source_digest(source):
    return sha256(source.encode('utf-8')).hexdigest()


def page_st_source(result, *, start_line=None, max_lines=None):
    from application.read_delivery import MAX_READ_BYTES, MAX_READ_TOKENS, serialized_size
    from agent_runtime.tool_errors import ToolPreconditionError

    source = result['source']
    offsets = [0, *(match.end() for match in re.finditer(r'\r\n|\r|\n', source))]
    if offsets[-1] != len(source):
        offsets.append(len(source))
    total = len(offsets) - 1
    start = 1 if start_line is None else start_line
    if (type(start) is not int or not 1 <= start <= max(total, 1)
            or (max_lines is not None and (type(max_lines) is not int or max_lines < 1))):
        raise ToolPreconditionError('INVALID_ST_PAGE', 'ST 页起始行或行数超出范围。')
    digest = source_digest(source)

    def page(end):
        return {**result, 'source': source[offsets[start - 1]:offsets[end]],
                'total_lines': total, 'returned_range': {'start_line': start, 'end_line': end} if total else None,
                'source_sha256': digest, 'truncated': start > 1 or end < total,
                'next_start_line': end + 1 if end < total else None}

    def fits(data):
        size = serialized_size(data)
        return size['utf8_bytes'] <= MAX_READ_BYTES and size['estimated_tokens'] <= MAX_READ_TOKENS

    end = total if max_lines is None else min(total, start + max_lines - 1)
    result_page = page(end)
    if fits(result_page):
        return result_page
    if start_line is not None or max_lines is not None:
        left, right = start, end - 1
        best = None
        while left <= right:
            middle = (left + right) // 2
            partial = page(middle)
            if fits(partial):
                best, left = partial, middle + 1
            else:
                right = middle - 1
        if best is not None:
            return best
        raise ToolPreconditionError('READ_OBJECT_TOO_LARGE', '单行 ST 正文超出工具读取上限。')
    raise ToolPreconditionError('READ_OBJECT_TOO_LARGE', '完整 ST 正文超出工具读取上限。请指定 start_line 或 max_lines。')


def validate_selection_options(expected_sha256=None, syntax_check=False):
    if (type(syntax_check) is not bool
            or (expected_sha256 is not None and (not isinstance(expected_sha256, str)
                or not re.fullmatch(r'[0-9a-f]{64}', expected_sha256)))):
        raise NativeEngineeringDriverError('ST 正文校验值或语法预检参数格式不正确。')


def check_st_syntax(source):
    from plc.st_frontend import STParseError, STUncovered, parse_body

    try:
        parse_body(source, gx3=False)
    except STUncovered as error:
        raise NativeEngineeringDriverError(f'ST 静态预检无法覆盖此正文。{error}',
            observation={'code': 'GX2_ST_SYNTAX_UNAVAILABLE', 'validation_scope': 'syntax_only'}) from error
    except STParseError as error:
        raise NativeEngineeringDriverError(f'ST 正文语法预检失败。{error}',
            observation={'code': 'GX2_ST_SYNTAX_ERROR', 'validation_scope': 'syntax_only'}) from error


@contextmanager
def _open_editor(process_id, project_path, cpu, target_session):
    from application.execution import DesktopResourceLock
    from gxw.protection import check_project_access

    check_project_access(project_path)
    with DesktopResourceLock():
        driver = NativeEngineeringDriver.attach(process_id, project_path, cpu, _live_st=True)
        try:
            if target_session is not None and any(getattr(driver.session, key) != getattr(target_session, key)
                    for key in ('process_id', 'window_handle', 'process_started', 'executable', 'software_version')):
                raise NativeEngineeringDriverError('所选 GX Works2 进程或窗口已经改变。')
            yield driver
        finally:
            driver.close()


def read_st_source(process_id, project_path, cpu, owner, *, kind='program', target_session=None):
    if kind not in ('program', 'fb', 'function') or not isinstance(owner, str) or not owner:
        raise NativeEngineeringDriverError('需要明确的 ST 程序、FB 或函数名称。')
    with _open_editor(process_id, project_path, cpu, target_session) as driver:
        identity = driver.inspect()
        document = driver._program_page(owner, kind, 'st')
        title = document.window_text()
        editor = editor_handle(document)
        if driver.live_st_adapted:
            require_writable_editor(document, editor, driver.session.process_id)
        source = read_text(editor)
        driver._verify_read_page(identity, document, title)
        if driver.live_st_adapted:
            require_writable_editor(document, editor, driver.session.process_id)
        if editor_handle(document) != editor or read_text(editor) != source:
            raise NativeEngineeringDriverError('目标 ST 正文在读取期间改变。')
        return dict(status='read', owner=owner, owner_kind=kind, source=source, project_path=str(driver.path),
                    document_handle=document.handle, editor_handle=editor, read_source='active_richedit',
                    save_performed=False, **_version_receipt(driver))


def edit_st_selection(process_id, project_path, cpu, owner, expected, replacement, *,
                      prefix, suffix, kind='program', target_session=None,
                      expected_sha256=None, syntax_check=False):
    validate_selection_options(expected_sha256, syntax_check)
    with _open_editor(process_id, project_path, cpu, target_session) as driver:
        result = driver.edit_st_selection(owner, expected, replacement, prefix=prefix, suffix=suffix, kind=kind,
                                          expected_sha256=expected_sha256, syntax_check=syntax_check)
        return {**result, **_version_receipt(driver)}


def _version_receipt(driver):
    version = driver.session.software_version
    return {'software_version': version, 'version_support_tier': live_editor_version_tier(version)}
