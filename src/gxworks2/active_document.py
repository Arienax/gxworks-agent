# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Compatibility entry points for the retired GX Works2 live transport."""

from .engineering_errors import NativeEngineeringDriverError


class ActiveDocumentAdapter:
    def __init__(self, executable=None, *, timeout=8):
        pass

    def _require_ready(self):
        raise NativeEngineeringDriverError(
            '公开发行版已停用 GX Works2 进程内存读写。请使用离线 GXW、官方 CSV 导入导出或标准 GUI 编译。',
            observation={'status': 'unsupported', 'capability': 'gxw2_live_active_document'},
        )

    def read_graph(self, driver, *, owner, kind='program', data_id=None):
        self._require_ready()

    def read_label_table(self, driver, *, owner, scope):
        self._require_ready()

    def select_node(self, driver, anchor):
        self._require_ready()

    def select_wire(self, driver, anchor):
        self._require_ready()

    def apply_graph_action(self, driver, observation, prepared):
        self._require_ready()

    def pending_operations(self):
        return []
