# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Names shared by workbench dispatch, job events and benchmark reports."""

DSH = "dsh"
PYTHON_WORKFLOW = "python_workflow"
GENERATION_RUNTIMES = (DSH, PYTHON_WORKFLOW)


def canonical_runtime_name(name):
    """Accept the original configuration spelling without emitting it in new runs."""
    return PYTHON_WORKFLOW if name == "legacy" else name
