# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from typing import Literal

from fastapi import Query
from application.delivery import delivery_summary
from .responses import DeliverySummary


def register(app, service):
    @app.get("/api/projects/{project_id}/versions/{version_id}/delivery", response_model=DeliverySummary, response_model_exclude_unset=True)
    def delivery(project_id: str, version_id: str, run_ids: list[str] | None = Query(None),
                 required_checks: list[Literal["save", "compile", "native_save", "cold_reopen",
                                               "scenarios", "simulator2"]] | None = Query(None)):
        return delivery_summary(service, project_id, version_id, run_ids=run_ids, required_checks=required_checks)
