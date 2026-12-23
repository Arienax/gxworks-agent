# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public product identity shared by the launchers and MCP metadata."""

import json
from pathlib import Path
import sys

PROJECT_URL = "https://github.com/Arienax/gxworks-agent"
PROJECT_VERSION = "0.6.1"


def _runtime_version() -> str:
    """Frozen packages may have been built with an explicit --version."""
    if not getattr(sys, "frozen", False):
        return PROJECT_VERSION
    try:
        manifest = Path(sys.executable).resolve().with_name("release.json")
        release = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return PROJECT_VERSION
    version = release.get("version") if isinstance(release, dict) else None
    return version.strip() if isinstance(version, str) and version.strip() else PROJECT_VERSION


# The MCP SDK adds this identity to tool results. Delivery accounting uses the
# same value so the final client-visible envelope stays within the read limit.
MCP_SERVER_INFO = {
    'name': 'gxworks-agent', 'title': 'GXWorks Agent', 'version': _runtime_version(),
    'description': f'Local PLC engineering tools. Project source and releases: {PROJECT_URL}',
    'websiteUrl': PROJECT_URL,
}
