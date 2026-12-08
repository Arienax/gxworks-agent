# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Edit a uniquely anchored ST fragment in an engineer's open GX Works2 project."""
from contextlib import contextmanager

from .engineering_driver import NativeEngineeringDriver
from .engineering_errors import NativeEngineeringDriverError
from .rich_edit import editor_handle, read_text


@contextmanager
def _open_editor(process_id, project_path, cpu, target_session):
    from application.execution import DesktopResourceLock

    with DesktopResourceLock():
        driver = NativeEngineeringDriver.attach(process_id, project_path, cpu)
        try:
            if target_session is not None and any(getattr(driver.session, key) != getattr(target_session, key)
                    for key in ('process_id', 'window_handle', 'process_started', 'executable', 'software_version')):
                raise NativeEngineeringDriverError('所选 GX Works2 进程或窗口已经改变。')
            yield driver
        finally:
            driver.close()


def read_st_source(process_id, project_path, cpu, owner, *, kind='program', target_session=None):
    if kind not in ('program', 'fb') or not isinstance(owner, str) or not owner:
        raise NativeEngineeringDriverError('需要明确的 ST 程序或 FB 名称。')
    with _open_editor(process_id, project_path, cpu, target_session) as driver:
        identity = driver.inspect()
        document = driver._program_page(owner, kind, 'st')
        title = document.window_text()
        editor = editor_handle(document)
        source = read_text(editor)
        driver._verify_read_page(identity, document, title)
        if editor_handle(document) != editor or read_text(editor) != source:
            raise NativeEngineeringDriverError('目标 ST 正文在读取期间改变。')
        return dict(status='read', owner=owner, owner_kind=kind, source=source, project_path=str(driver.path),
                    document_handle=document.handle, editor_handle=editor, read_source='active_richedit',
                    save_performed=False)


def edit_st_selection(process_id, project_path, cpu, owner, expected, replacement, *,
                      prefix, suffix, kind='program', target_session=None):
    with _open_editor(process_id, project_path, cpu, target_session) as driver:
        return driver.edit_st_selection(owner, expected, replacement, prefix=prefix, suffix=suffix, kind=kind)
