# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Enforce public native integration restrictions with pytest or directly."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from publication.native_boundary import check_native_compliance
from tools.check_public_boundary import names_in_index


def test_public_native_compliance_boundary():
    problems = check_native_compliance(ROOT, names_in_index(root=ROOT))
    assert not problems, "\n".join(problems)


def test_rules_reject_retired_paths_and_native_source_patterns(tmp_path):
    files = {
        'native_adapters/ActiveDocument.cs': 'class Removed {}',
        'native_adapters/GxWorks3ComBridge.cs': 'com.Method<Rebuild>(41);',
        'src/forbidden.py': 'ReadProcessMemory()\npattern = "11 22 ?? 44"',
        'src/gxworks2/workspace_observations.py': 'address = 0x73e5',
        'packaging/pyinstaller/release.spec': '"PlcAi.WorkspaceSourceSave.exe"',
    }
    for name, contents in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding='utf-8')
    problems = check_native_compliance(tmp_path, {'native_adapters/NativeUiLease.cs'}, require_documents=False)
    for marker in ('retired native file present', 'NativeUiLease.cs', 'packages retired executable',
                   'forbidden native symbol', 'wildcard machine-code signature',
                   'hard-coded COM vtable slot', 'hard-coded internal RVA'):
        assert any(marker in problem for problem in problems)


if __name__ == '__main__':
    test_public_native_compliance_boundary()
    print('Public native compliance checks passed.')
