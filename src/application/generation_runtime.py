# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Names shared by workbench dispatch, job events and benchmark reports."""

DSH = "dsh"
PYTHON_WORKFLOW = "python_workflow"
GENERATION_RUNTIMES = (DSH, PYTHON_WORKFLOW)


def canonical_runtime_name(name):
    """Accept the original configuration spelling without emitting it in new runs."""
    return PYTHON_WORKFLOW if name == "legacy" else name
