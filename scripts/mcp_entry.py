# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Product launcher entry for GXWorks Agent MCP.

This file makes source checkouts invokable without PYTHONPATH or knowledge of the
internal module path.  Packagers may use the same entry for GXWorks-Agent-MCP.exe.
"""
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from integrations.mcp.__main__ import main  # noqa: E402


if __name__ == "__main__":
    if sys.argv[1:] == ['--self-test-knowledge']:
        import json
        from knowledge.scope import runtime_status
        status = runtime_status()
        print(json.dumps(status, ensure_ascii=True))
        raise SystemExit(0 if status['status'] == 'available' else 1)
    if sys.argv[1:] == ['--self-test-st']:
        import json
        from runtime_st_smoke import check_st_runtime
        print(json.dumps(check_st_runtime()))
        raise SystemExit(0)
    raise SystemExit(main())
