# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Optional evidence for tests. Keep malformed inputs and missing product files visible."""
from pathlib import Path

import pytest

from tools.offline_inputs import private_path, private_root


def require_private_path(relative):
    path = private_path(relative)
    if not path.exists():
        pytest.skip(f"private material unavailable: {relative}")
    return path


def private_cases(load):
    """Collect an empty parametrization only if an external input is absent."""
    try:
        return load()
    except FileNotFoundError as exc:
        if not exc.filename:
            raise
        missing = Path(exc.filename).resolve()
        root = private_root()
        if not missing.is_relative_to(root) or missing.is_relative_to(root / "local"):
            raise
        return []
