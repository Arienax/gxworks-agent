# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Compatibility entry points for the retired GX Works2 headless workspace."""

from gxw.models import GXWFormatError


HEADLESS_WORKSPACE = 'gxw2_headless_workspace'
HEADLESS_REASON = (
    '公开发行版已停用 GX Works2 无头内部 COM。请使用离线 GXW、官方 CSV 导入导出，'
    '或在可见 GX Works2 窗口通过 CompileInspector 编译。'
)


def workspace_unsupported():
    return {'status': 'unsupported', 'code': 'CAPABILITY_UNSUPPORTED',
            'capability': HEADLESS_WORKSPACE, 'message': HEADLESS_REASON}


class WorkspaceAdapterError(GXWFormatError):
    def __init__(self, message, observation=None):
        super().__init__(message)
        self.observation = observation


class WorkspaceSaveError(WorkspaceAdapterError):
    pass


class WorkspaceValidationError(WorkspaceAdapterError):
    pass


class _NativeWorkspaceAdapter:
    def __init__(self, executable=None, installation=None):
        # Keep these attributes for callers reporting prior delivery failures.
        self.executable = None
        self.installation = None


class NativeWorkspaceSourceSave(_NativeWorkspaceAdapter):
    """Preserve the public interface while rejecting headless execution."""

    def create_project(self, cpu, language, *, block=None, project_name='GXWProject', timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def compile_project(self, raw, *, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def author(self, raw, command, *, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def import_library(self, raw, donor, library_name, *, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def read_sfc_graph(self, raw, program_name=None, *, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def create(self, raw, name, *, pou_kind='function_block', timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def create_resource(self, raw, name, *, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def create_task(self, raw, name, *, resource, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def bind_program(self, raw, program, *, resource, task, timeout=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())

    def save(self, prepared, *, timeout=None, graph_edits=None):
        raise WorkspaceSaveError(HEADLESS_REASON, workspace_unsupported())


class NativeWorkspaceValidation(_NativeWorkspaceAdapter):
    def validate(self, raw, *, timeout=90, inspection=None, _save_output=False, _evidence=None):
        return workspace_unsupported()
