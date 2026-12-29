# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Local MCP onboarding stays model-free and never exposes the Agent secret."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def isolated_codex_config(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.delenv("GXWORKS_MCP_TOOL_TIMEOUT_SEC", raising=False)


def test_local_check_probes_the_existing_directory_and_lock_without_creating_files(tmp_path, monkeypatch, capsys):
    from application.engineering_session import EngineeringSession
    from application.workspace import WorkspaceWriterLock
    from integrations.mcp.__main__ import main

    workspace = tmp_path / "new" / "workspace"
    state = tmp_path / "state"
    args = ["--local", "--check", "--workspace", str(workspace), "--state-dir", str(state)]
    assert main(args) == 0
    checked = json.loads(capsys.readouterr().out)
    assert not checked["workspace_exists"] and checked["workspace_writable"]
    assert checked["writer_lock_status"] == "available" and checked["ready_for_writes"] and not checked["warnings"]
    assert WorkspaceWriterLock.probe(workspace, tmp_path / "absent-lock-dir") == "available"
    assert not (tmp_path / "absent-lock-dir").exists()
    assert not workspace.parent.exists() and not state.exists()
    with WorkspaceWriterLock(workspace) as lock:
        before = lock.lock_path.read_bytes() if sys.platform != 'win32' else None
        assert main(args) == 1
        checked = json.loads(capsys.readouterr().out)
        assert not checked["ok"] and checked["writer_lock_status"] == "busy" and not checked["ready_for_writes"]
        assert checked["warnings"] and not workspace.parent.exists() and not state.exists()
        if before is not None:
            assert lock.lock_path.read_bytes() == before
    before = lock.lock_path.read_bytes()
    assert WorkspaceWriterLock.probe(workspace) == "available" and lock.lock_path.read_bytes() == before
    workspace.parent.write_text("not a directory", encoding="utf-8")
    assert main(args) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    with EngineeringSession(workspace, state_dir=state) as session:
        checked = session.check()
        assert not checked["workspace_writable"] and not checked["ready_for_writes"]
        assert checked["writer_lock_status"] == "unwritable" and checked["warnings"]
    assert not state.exists()


def test_local_install_reports_busy_workspace_separately_from_config_write(tmp_path, monkeypatch, capsys):
    from application.workspace import WorkspaceWriterLock
    from integrations.mcp.__main__ import main

    monkeypatch.setattr("application.mcp_integrations.launcher_invocation", lambda: ["gxworks-agent-mcp"])
    workspace = tmp_path / "workspace"
    args = ["--local", "--install-codex", "--workspace", str(workspace), "--state-dir", str(tmp_path / "state")]
    with WorkspaceWriterLock(workspace):
        code = main(args)
        result = json.loads(capsys.readouterr().out)
        assert not result["ok"] and code == 1 and result["writer_lock_status"] == "busy"
        assert result["codex_configured"] and not result["ready_for_writes"] and result["warnings"]
        assert "[mcp_servers.gxworks]" in (tmp_path / "codex" / "config.toml").read_text(encoding="utf-8")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["ok"]


def test_windows_service_binding_roundtrip(monkeypatch):
    from integrations.mcp import service_credentials as credentials

    store = {}
    fake = SimpleNamespace(
        write_secret=lambda value, target: store.__setitem__(target, value),
        read_secret=lambda target: store.get(target, ""),
        delete_secret=lambda target: store.pop(target, None),
    )
    monkeypatch.setitem(sys.modules, 'storage.windows_credentials', fake)
    monkeypatch.setattr(credentials, "_is_windows", lambda: True)

    assert credentials.save_service_binding("http://127.0.0.1:8765", "agent-secret")
    saved = credentials.load_service_binding()
    assert saved == {
        "version": 1,
        "service_url": "http://127.0.0.1:8765",
        "agent_token": "agent-secret",
        "project_id": None,
    }
    public = credentials.bind_project("project_123")
    assert public == {"service_url": "http://127.0.0.1:8765", "project_id": "project_123"}
    assert credentials.load_service_binding()["project_id"] == "project_123"
    credentials.clear_service_binding("http://127.0.0.1:8765", "wrong")
    assert credentials.load_service_binding() is not None
    credentials.clear_service_binding("http://127.0.0.1:8765", "agent-secret")
    assert credentials.load_service_binding() is None


def test_frozen_web_can_use_separately_installed_mcp(monkeypatch, tmp_path):
    from application import mcp_integrations as integrations
    web = tmp_path / "web" / "GXWorks-Agent-Web.exe"
    mcp = tmp_path / "mcp" / "gxworks-agent-mcp.exe"
    mcp.parent.mkdir()
    mcp.write_bytes(b"test launcher")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(web))
    monkeypatch.delenv("GXWORKS_MCP_EXE", raising=False)
    with pytest.raises(integrations.MCPIntegrationError, match="独立下载包"):
        integrations.launcher_invocation()
    monkeypatch.setenv("GXWORKS_MCP_EXE", str(mcp))
    assert integrations.launcher_invocation() == [str(mcp.resolve())]
    monkeypatch.setattr(sys, "executable", str(mcp))
    monkeypatch.delenv("GXWORKS_MCP_EXE")
    assert integrations.launcher_invocation() == [str(mcp.resolve())]


def test_full_package_prefers_its_bundled_mcp(monkeypatch, tmp_path):
    from application import mcp_integrations as integrations
    package = tmp_path / 'GXWorks-Agent-Full'
    package.mkdir()
    mcp = package / 'gxworks-agent-mcp.exe'
    mcp.write_bytes(b'packaged launcher')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(package / 'GXWorks-Agent-Web.exe'))
    monkeypatch.setenv('GXWORKS_MCP_EXE', str(tmp_path / 'obsolete' / mcp.name))
    assert integrations.launcher_invocation() == [str(mcp.resolve())]


def test_launcher_check_uses_saved_service_and_bound_project(monkeypatch, capsys):
    from integrations.mcp import __main__ as launcher
    import integrations.mcp.service_credentials as credentials
    import integrations.mcp.service_client as service_client

    monkeypatch.delenv("PLC_WEB_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("GXWORKS_AGENT_SERVICE_URL", raising=False)
    monkeypatch.delenv("GXWORKS_AGENT_TOKEN_ENV", raising=False)

    monkeypatch.setattr(credentials, "load_service_binding", lambda: {
        "version": 1,
        "service_url": "http://127.0.0.1:8765",
        "agent_token": "private-agent-token",
        "project_id": "project_abc",
    })

    class Client:
        def __init__(self, url, token):
            assert url == "http://127.0.0.1:8765"
            assert token == "private-agent-token"

        def list_tools(self):
            return [{"function": {"name": "get_current_project", "parameters": {"type": "object"}}}]

    monkeypatch.setattr(service_client, "ApplicationServiceClient", Client)
    assert launcher.main(["--service", "--check"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "ok": True,
        "service_url": "http://127.0.0.1:8765",
        "project_id": "project_abc",
        "tool_count": 1,
    }


@pytest.mark.parametrize("option", ["--service-url", "environment"])
def test_launcher_never_sends_saved_token_to_another_origin(monkeypatch, option):
    from integrations.mcp import __main__ as launcher
    from integrations.mcp import service_credentials as credentials

    monkeypatch.setattr(credentials, "load_service_binding", lambda: {
        "service_url": "http://127.0.0.1:8765", "agent_token": "saved-secret", "project_id": "saved-project",
    })
    monkeypatch.delenv("PLC_WEB_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("GXWORKS_AGENT_TOKEN_ENV", raising=False)
    monkeypatch.delenv("GXWORKS_AGENT_SERVICE_URL", raising=False)
    args = ["--check"]
    if option == "environment":
        monkeypatch.setenv("GXWORKS_AGENT_SERVICE_URL", "http://127.0.0.1:8766")
    else:
        args.append("--service-url=http://127.0.0.1:8766")
    with pytest.raises(SystemExit) as error:
        launcher.main(args)
    assert error.value.code == 2


def test_launcher_does_not_reuse_project_from_another_origin(monkeypatch):
    from integrations.mcp import __main__ as launcher
    from integrations.mcp import service_credentials as credentials

    monkeypatch.setattr(credentials, "load_service_binding", lambda: {
        "service_url": "http://127.0.0.1:8765", "agent_token": "saved-secret", "project_id": "saved-project",
    })
    monkeypatch.setenv("ISOLATED_MCP_AGENT_TOKEN", "explicit-token")
    args = SimpleNamespace(service_url="http://127.0.0.1:8766", service_token_env="ISOLATED_MCP_AGENT_TOKEN", project=None, check=False)
    url, token, project = launcher._service_connection(args, [], launcher._StderrParser())
    assert (url, token, project) == ("http://127.0.0.1:8766", "explicit-token", None)


def test_explicit_connection_check_never_reads_local_credentials(monkeypatch, capsys):
    from integrations.mcp import __main__ as launcher
    from integrations.mcp import service_credentials as credentials
    from integrations.mcp import service_client

    def forbidden():
        pytest.fail("An explicit connection must not read local credentials")

    monkeypatch.setattr(credentials, "load_service_binding", forbidden)
    monkeypatch.setenv("ISOLATED_MCP_AGENT_TOKEN", "explicit-token")
    monkeypatch.setattr(service_client, "ApplicationServiceClient", lambda url, token: SimpleNamespace(list_tools=lambda: []))
    assert launcher.main(["--check", "--service-url=http://127.0.0.1:8766", "--service-token-env=ISOLATED_MCP_AGENT_TOKEN"]) == 0
    assert json.loads(capsys.readouterr().out)["project_id"] is None


def test_equals_workspace_option_still_selects_standalone(monkeypatch, tmp_path):
    from integrations.mcp import __main__ as launcher
    from integrations.mcp import service_credentials as credentials

    monkeypatch.setattr(credentials, "load_service_binding", lambda: pytest.fail("Standalone must not discover a service"))
    with pytest.raises(SystemExit) as error:
        launcher.main(["--workspace=" + str(tmp_path / "missing"), "--project=p1"])
    assert error.value.code == 2


def test_codex_connect_replaces_only_gxworks_table(monkeypatch, tmp_path):
    import application.mcp_integrations as integrations

    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        "model = 'deepseek-v4-flash'\n\n"
        "[mcp_servers.keep]\ncommand = 'keep-me'\n\n"
        "[mcp_servers.gxworks]\ncommand = 'old-launcher'\n"
        "env = { PLC_WEB_AGENT_TOKEN = 'old-secret' }\n\n"
        "[projects.'D:/trusted']\ntrust_level = 'trusted'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(integrations, "_codex_config_path", lambda: config)
    monkeypatch.setenv("GXWORKS_MCP_READ_BUDGET_TOKENS", "32000")
    monkeypatch.setattr(
        integrations,
        "launcher_invocation",
        lambda: [r"C:\GXWorks Agent\gxworks-agent-mcp.exe"],
    )
    monkeypatch.setattr(integrations, "test_connection", lambda project_id, service_url: {
        "status": "connected", "project_id": project_id, "service_url": service_url, "tool_count": 12,
    })

    result = integrations.connect_codex("project_abc", "http://127.0.0.1:8765")
    text = config.read_text(encoding="utf-8")
    assert result["codex_connected"] is True and result["replaced_existing"] is True
    assert "deepseek-v4-flash" in text and "keep-me" in text and "trust_level = 'trusted'" in text
    assert text.count("[mcp_servers.gxworks]") == 1
    assert "gxworks-agent-mcp.exe" in text
    assert "old-secret" not in text and "PLC_WEB_AGENT_TOKEN" not in text
    assert "127.0.0.1" not in text and "project_abc" not in text
    assert '"--service"' in text
    assert '"--read-budget-tokens", "32000"' in text


def test_independent_codex_install_preserves_other_config_without_web_credentials(monkeypatch, tmp_path):
    from application.engineering_session import EngineeringSession
    import application.mcp_integrations as integrations
    from integrations.mcp import service_credentials

    config = tmp_path / "codex" / "config.toml"
    config.parent.mkdir()
    config.write_text("model='test-model'\n[mcp_servers.other]\ncommand='keep'\n[mcp_servers.gxworks]\ncommand='old'\n[projects.'D:/trusted']\ntrust_level='trusted'\n", encoding="utf-8")
    monkeypatch.setattr(integrations, "_codex_config_path", lambda: config)
    monkeypatch.setattr(integrations, "launcher_invocation", lambda: [r"C:\GXWorks Agent\gxworks-agent-mcp.exe"])
    monkeypatch.setattr(service_credentials, "load_service_binding", lambda: pytest.fail("Independent install must not discover Web"))
    session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
    result = integrations.install_local_codex(session, read_budget_tokens=28000)
    text = config.read_text(encoding="utf-8")
    assert result["status"] == "configured" and result["mode"] == "local"
    assert '"--local"' in text and '"--workspace"' in text
    assert '"--read-budget-tokens", "28000"' in text
    assert "'keep'" in text and "'test-model'" in text and "trust_level='trusted'" in text
    assert "--service" not in text and "TOKEN" not in text and "--confirm-full-access" not in text
    assert not session.workspace.exists() and not session.service.state_dir.exists()


@pytest.mark.parametrize("action", ["test_connection", "connect_codex"])
def test_onboarding_rejects_another_service_without_changing_its_binding(monkeypatch, action):
    import application.mcp_integrations as integrations
    from integrations.mcp import service_credentials as credentials

    saved = json.dumps({
        "version": 1,
        "service_url": "http://127.0.0.1:8765",
        "agent_token": "isolated-agent-token",
        "project_id": "original_project",
    })
    store = {credentials.SERVICE_CREDENTIAL_TARGET: saved}
    monkeypatch.setitem(sys.modules, 'storage.windows_credentials', SimpleNamespace(
        write_secret=lambda value, target: store.__setitem__(target, value),
        read_secret=lambda target: store.get(target, ""),
    ))
    monkeypatch.setattr(credentials, "_is_windows", lambda: True)
    monkeypatch.setattr(integrations, "_run", lambda *args, **kwargs: pytest.fail("Wrong service must not launch MCP"))
    monkeypatch.setattr(integrations, "_write_codex_config", lambda *args: pytest.fail("Wrong service must not update Codex"))

    with pytest.raises(integrations.MCPIntegrationError, match="Web 服务与本机 MCP 凭据不一致"):
        getattr(integrations, action)("another_service_project", "http://127.0.0.1:8766")

    assert store == {credentials.SERVICE_CREDENTIAL_TARGET: saved}


def test_codex_table_replacement_preserves_following_server():
    import application.mcp_integrations as integrations

    original = (
        "# keep preamble\n[mcp_servers.gxworks]\n# stale command\ncommand='old'\n\n"
        "[mcp_servers.gxworks.env]\nOLD='1'\n# stale env\n\n"
        "[mcp_servers.other]\n# keep other\ncommand='other'\n"
    )
    updated, replaced = integrations._replace_gxworks_table(
        original, "[mcp_servers.gxworks]\ncommand='new'\n"
    )
    assert replaced
    assert "OLD='1'" not in updated
    assert "# stale" not in updated and "# keep preamble" in updated and "# keep other" in updated
    assert "command='other'" in updated
    assert updated.count("[mcp_servers.gxworks]") == 1


@pytest.mark.parametrize("declaration", [
    '[mcp_servers.gxworks]\ncommand="old"',
    '[mcp_servers."gxworks"]\ncommand="old"',
    "[mcp_servers.'gxworks']\ncommand='old'",
    '[ mcp_servers . gxworks ] # old\ncommand="old"',
    '[mcp_servers]\ngxworks = { command = "old" }\nkeep.command = "keep"',
    '[mcp_servers]\ngxworks.command = "old"\nkeep.command = "keep"\ngxworks.args = [\n"arg",\n]',
    'mcp_servers.gxworks.command = "old"\nmcp_servers.keep.command = "keep"',
    '[mcp_servers.gxworks]\ncommand="old"\n[mcp_servers.gxworks.env]\nA="x"',
    '[mcp_servers.gxworks]\ncommand="old"\n[other]\nx=3\n[mcp_servers.gxworks.env]\nA="x"',
    '[mcp_servers.gxworks]\ncommand="old"\n[[mcp_servers.gxworks.nested]]\na=2',
])
def test_codex_replaces_decoded_server_without_changing_other_toml(declaration, monkeypatch):
    import application.mcp_integrations as integrations
    from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT_RANGE
    from simulator.models import MAX_TEST_DURATION_MS
    config = integrations._codex_config_path()
    config.parent.mkdir()
    original = ('notes = """ignore\n[mcp_servers.gxworks]\n[[skills.config]]\n"""\n'
                + declaration + '\n[[skills.config]]\npath="k"\nenabled=true\n'
                '[[skills.config]]\npath="other"\n[mcp_servers."keep.other"]\ncommand="unchanged"\n')
    config.write_bytes(original.replace("\n", "\r\n").encode())
    monkeypatch.setattr(integrations, 'load_service_binding', lambda: None)
    assert integrations.status('pid', 'http://127.0.0.1:8765')['codex_configured']
    expected = integrations.tomllib.loads(original)
    del expected['mcp_servers']['gxworks']
    for _ in range(2):
        assert integrations._write_codex_config(['new', '--local'])
        raw = config.read_bytes()
        assert b'[[skills.config]]\r\npath="k"' in raw
        updated = integrations.tomllib.loads(raw.decode())
        server = updated['mcp_servers'].pop('gxworks')
        assert updated == expected
        assert server['command'] == 'new' and server['args'] == ['--local'] and 'env' not in server
        if integrations.os.name == 'nt':
            assert server['env_vars'] == ['CommonProgramFiles(x86)']
        assert server['tool_timeout_sec'] >= max(180 * 3 + 8 * SIMULATOR_SCENARIO_TIMEOUT_RANGE[1],
                                                 MAX_TEST_DURATION_MS // 1000)


@pytest.mark.parametrize('original', [
    '[mcp_servers.gxworks]\ncommand = "broken',
    'mcp_servers = {gxworks = {command="old"}, other = {command="keep"}}',
    'mcp_servers = 42', '[mcp_servers]\ngxworks = "bad"',
    '[mcp_servers.gxworks]\n[mcp_servers."gxworks"]',
])
def test_codex_rejects_unsafe_update_before_writing(original):
    import application.mcp_integrations as integrations
    config = integrations._codex_config_path()
    config.parent.mkdir()
    config.write_bytes(original.encode())
    with pytest.raises(integrations.MCPIntegrationError):
        integrations._write_codex_config(['new'])
    assert config.read_bytes() == original.encode() and list(config.parent.iterdir()) == [config]


def test_codex_status_ignores_comments_and_validates_timeout(monkeypatch):
    import application.mcp_integrations as integrations
    config = integrations._codex_config_path()
    config.parent.mkdir()
    config.write_text('# [mcp_servers.gxworks]\n', encoding='utf-8')
    monkeypatch.setattr(integrations, 'load_service_binding', lambda: None)
    assert not integrations.status('pid', 'http://127.0.0.1:8765')['codex_configured']
    monkeypatch.setenv('GXWORKS_MCP_TOOL_TIMEOUT_SEC', '900')
    assert not integrations._write_codex_config(['new'])
    before = config.read_bytes()
    assert integrations.tomllib.loads(before.decode())['mcp_servers']['gxworks']['tool_timeout_sec'] == 900
    monkeypatch.setenv('GXWORKS_MCP_TOOL_TIMEOUT_SEC', '0')
    with pytest.raises(integrations.MCPIntegrationError, match='GXWORKS_MCP_TOOL_TIMEOUT_SEC'):
        integrations._write_codex_config(['new'])
    assert config.read_bytes() == before


def test_integrations_ui_does_not_require_token_copy():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "web" / "src" / "features" / "Settings.tsx").read_text(encoding="utf-8")
    assert "<paste PLC_WEB_AGENT_TOKEN>" not in text
    assert "连接 Codex" in text and "/integrations/mcp/codex/connect" in text
    assert "测试 MCP 连接" in text and "/integrations/mcp/test" in text
