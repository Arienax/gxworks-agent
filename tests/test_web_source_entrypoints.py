# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source Web entrypoints and isolated settings diagnostics without npm or GX."""
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_source_build_script_prepares_python_runtime_by_default():
    text = (ROOT / "scripts" / "build_web_source.ps1").read_text(encoding="utf-8-sig")
    assert ".venv\\Scripts\\python.exe" in text
    assert '"-3"' in text
    assert "-m venv" in text
    assert "requirements\\web.txt" in text
    assert "-m pip install -r" in text
    assert "import fastapi, uvicorn, openai, numpy, mcp" in text
    assert "npm ci failed" in text
    assert "npm run types failed" in text
    assert "npm run build failed" in text
    assert 'scripts\\build_web_launcher.py' in text
    assert "Source Web runtime is ready. Double-click GXWorks-Agent-Launcher.exe." in text


def test_start_web_resolves_source_or_locally_built_package():
    text = (ROOT / "scripts" / "start_web.ps1").read_text(encoding="utf-8-sig")
    assert '.venv\\Scripts\\python.exe' in text
    assert 'dist\\GXWorks-Agent-Web\\GXWorks-Agent-Web.exe' in text
    assert 'dist\\GXWorks-Agent-Full\\GXWorks-Agent-Web.exe' in text
    assert '$backendKind = "source"' in text
    assert '$backendKind = "built-package"' in text
    assert '请先在 PowerShell 运行 scripts/build_web_source.ps1' in text


def test_packaged_sdk_diagnostic_never_starts_web_or_gx(monkeypatch):
    from scripts import web_entry
    import model_runtime.provider as provider
    monkeypatch.setattr(web_entry.sys, "argv", ["GXWorks-Agent-Web.exe", "--self-test-openai-sdk"])
    calls = []
    monkeypatch.setattr(provider, "sdk_runtime_self_test", lambda: calls.append("sdk") or True)
    assert web_entry.run() == 0
    assert calls == ["sdk"]



def test_source_build_checks_knowledge_in_the_venv_not_global_python():
    text = (ROOT/"scripts/build_web_source.ps1").read_text(encoding="utf-8-sig")
    assert '& $venvPython (Join-Path $root "scripts\\web_entry.py") --self-test-knowledge' in text


def test_knowledge_self_test_is_not_a_server_or_model_call(monkeypatch, capsys):
    from scripts import web_entry
    import knowledge.scope as scope
    import model_runtime.provider as provider
    monkeypatch.setattr(web_entry.sys, "argv", ["web", "--self-test-knowledge"])
    monkeypatch.setattr(scope, "runtime_status", lambda:{"status":"available", "engine":"fixture"})
    monkeypatch.setattr(provider, "get_active_provider", lambda: (_ for _ in ()).throw(AssertionError("no provider")))
    assert web_entry.run() == 0
    assert '"available"' in capsys.readouterr().out


def test_settings_path_diagnostic_does_not_migrate_or_start_provider(tmp_path, monkeypatch, capsys):
    import json
    from scripts import web_entry
    from storage import config
    monkeypatch.setenv("PLC_AI_CONFIG_PATH", str(tmp_path / "untouched" / "config.json"))
    monkeypatch.setattr(config, "migrate_user_settings", lambda **kw: (_ for _ in ()).throw(AssertionError("no migration")))
    monkeypatch.setattr(web_entry.sys, "argv", ["web", "--settings-path-info"])
    assert web_entry.run() == 0
    report = json.loads(capsys.readouterr().out)
    assert not report["migration_performed"] and not report["model_called"]
    assert not (tmp_path / "untouched").exists()


def test_settings_selftest_uses_only_disposable_state(monkeypatch, capsys):
    import json
    from scripts import web_entry
    monkeypatch.setattr(web_entry.sys, "argv", ["web", "--self-test-settings"])
    assert web_entry.run() == 0
    assert json.loads(capsys.readouterr().out)["user_state_modified"] is False


@pytest.mark.parametrize('component', ['mcp', 'full'])
def test_release_notices_keep_working_demos_and_component_launchers(tmp_path, monkeypatch, component):
    from scripts import release_notices
    source = tmp_path / 'source'
    (source / 'docs').mkdir(parents=True)
    notices = ('LICENSE', 'NOTICE', 'ADDITIONAL-TERMS.md', 'LICENSE-SCOPE.md', 'THIRD_PARTY_NOTICES.md',
               'docs/INTEROPERABILITY.md', 'docs/INTERFACE-PROVENANCE.md')
    for name in (*notices, 'CHANGELOG.md'):
        (source / name).write_text(f'{name}\nCopyright 2026 Arienax · 原作者\n', encoding='utf-8')
    for name in ('README.md', 'README.zh-CN.md', 'README.ja.md'):
        (source / name).write_text(
            '![Demo](resources/assets/demo.gif)\n<img src="resources/assets/support.jpg">\n'
            '[Terms](ADDITIONAL-TERMS.md) [Development](CONTRIBUTING.md#development-environment)',
            encoding='utf-8')
    (source / 'CONTRIBUTING.md').touch()
    (source / 'docs/guide.md').touch()
    (source / 'docs/NATIVE-CAPABILITIES.md').write_text(
        '[Guide](guide.md#声明登记边界) [Scope](../LICENSE-SCOPE.md) `Word[Signed](0..1)`', encoding='utf-8')
    (source / 'resources/assets').mkdir(parents=True)
    (source / 'resources/assets/demo.gif').write_bytes(b'GIF89a')
    (source / 'resources/assets/support.jpg').write_bytes(b'JPG')
    (source / 'web').mkdir()
    (source / 'web/package-lock.json').write_text('{"packages": {}}', encoding='utf-8')
    package = tmp_path / 'package'
    package.mkdir()
    monkeypatch.setattr(release_notices, 'ROOT', source)
    monkeypatch.setattr(release_notices.metadata, 'distributions', lambda: [])
    release_notices.stage(package, component, source_commit='abc123')
    assert not tuple(package.glob('*.cmd'))
    for name in notices:
        assert (package / name).read_bytes() == (source / name).read_bytes()
    base = 'https://github.com/Arienax/gxworks-agent/blob/abc123/'
    guide = (package / 'docs/NATIVE-CAPABILITIES.md').read_text(encoding='utf-8')
    assert base + 'docs/guide.md#声明登记边界' in guide
    assert '[Scope](../LICENSE-SCOPE.md) `Word[Signed](0..1)`' in guide
    for name in ('README.md', 'README.zh-CN.md', 'README.ja.md'):
        readme = (package / name).read_text(encoding='utf-8')
        assert '[Terms](ADDITIONAL-TERMS.md)' in readme
        assert base + 'CONTRIBUTING.md#development-environment' in readme
        if component == 'mcp':
            assert '(resources/assets/' not in readme
            raw = 'https://raw.githubusercontent.com/Arienax/gxworks-agent/abc123/resources/assets/'
            assert raw + 'demo.gif' in readme
            assert f'src="{raw}support.jpg"' in readme
        else:
            assert (package / 'resources/assets/demo.gif').read_bytes() == b'GIF89a'
            assert (package / 'resources/assets/support.jpg').read_bytes() == b'JPG'
            assert '![Demo](resources/assets/demo.gif)' in readme
            assert 'src="resources/assets/support.jpg"' in readme
    assert (package / 'resources/assets').exists() == (component == 'full')


def test_frontend_notices_require_installed_licenses_and_fill_known_npm_omission(tmp_path, monkeypatch):
    import json
    from scripts import release_notices
    monkeypatch.setattr(release_notices, 'ROOT', tmp_path)
    web = tmp_path / 'web'
    web.mkdir()
    output = tmp_path / 'licenses'
    name = 'react-remove-scroll-bar'
    item = {'name': name, 'version': '2.3.8', 'license': 'MIT'}
    path = 'node_modules/' + name
    lock = web / 'package-lock.json'
    lock.write_text(json.dumps({'packages': {path: item}}), encoding='utf-8')
    with pytest.raises(FileNotFoundError, match='npm ci'):
        release_notices._stage_frontend(output)
    (web / path).mkdir(parents=True)
    manifest = web / path / 'package.json'
    manifest.write_text(json.dumps(item), encoding='utf-8')
    upstream = Path('packaging/licenses/react-remove-scroll-bar-2.3.8.LICENSE')
    (tmp_path / upstream.parent).mkdir(parents=True)
    (tmp_path / upstream).write_bytes((ROOT / upstream).read_bytes())
    release_notices._stage_frontend(output)
    license_file = output / 'frontend' / name / 'LICENSE'
    assert license_file.read_bytes() == (ROOT / upstream).read_bytes()
    assert 'Copyright (c) 2025 Anton Korzunov' in license_file.read_text(encoding='utf-8')
    item['version'] = '2.3.9'
    manifest.write_text(json.dumps(item), encoding='utf-8')
    with pytest.raises(ValueError, match='npm ci'):
        release_notices._stage_frontend(output)
    lock.write_text(json.dumps({'packages': {path: item}}), encoding='utf-8')
    with pytest.raises(FileNotFoundError, match='Missing frontend license'):
        release_notices._stage_frontend(output)
    (web / path / 'LICENSE').write_bytes(b'New release license')
    (web / path / 'CopyrightNotice.txt').write_bytes(b'Credits')
    release_notices._stage_frontend(output)
    assert license_file.read_bytes() == b'New release license'
    assert (license_file.parent / 'CopyrightNotice.txt').read_bytes() == b'Credits'
