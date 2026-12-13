# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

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
