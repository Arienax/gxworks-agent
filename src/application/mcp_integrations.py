# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Operator-triggered local MCP onboarding.

This service never receives arbitrary commands from the browser. It binds the
current GXWorks project to the private local MCP credential, exercises the real
product launcher, and updates only the fixed `mcp_servers.gxworks` Codex config
section. PLC engineering operations remain in ToolRuntime.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from integrations.mcp.service_credentials import bind_project, load_service_binding
from integrations.mcp.service_client import validate_service_url


class MCPIntegrationError(RuntimeError):
    pass


def _root() -> Path:
    return Path(__file__).resolve().parents[2]


def launcher_invocation() -> list[str]:
    """Return a fixed launcher command; users never need its Python internals."""
    if getattr(sys, "frozen", False):
        companion = Path(sys.executable).resolve().with_name("gxworks-agent-mcp.exe")
        if companion.is_file():
            return [str(companion)]
        configured = os.environ.get("GXWORKS_MCP_EXE", "").strip()
        if configured:
            path = Path(configured).expanduser().resolve()
            if path.name.lower() == "gxworks-agent-mcp.exe" and path.is_file():
                return [str(path)]
        raise MCPIntegrationError("未找到 MCP 启动器；请完整解压 Full 包，或安装 MCP 独立下载包并将 GXWORKS_MCP_EXE 指向 gxworks-agent-mcp.exe 后重启 Web。")
    script = _root() / "scripts" / "mcp_entry.py"
    if not script.is_file():
        raise MCPIntegrationError("源码 MCP launcher 不完整。")
    return [str(Path(sys.executable).resolve()), str(script)]


def _run(parts: list[str], *, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    command = parts
    if os.name == "nt" and Path(parts[0]).suffix.lower() in {".cmd", ".bat"}:
        command = ["cmd.exe", "/d", "/s", "/c", subprocess.list2cmdline(parts)]
    try:
        return subprocess.run(
            command,
            text=True,
            capture_output=True,
            timeout=timeout,
            creationflags=flags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MCPIntegrationError("本机集成命令无法启动或超时。") from error


def _codex_executable() -> str | None:
    for name in ("codex", "codex.exe", "codex.cmd"):
        value = shutil.which(name)
        if value:
            return value
    return None


def _codex_config_path() -> Path:
    home = os.environ.get("CODEX_HOME", "").strip()
    return Path(home).expanduser() / "config.toml" if home else Path.home() / ".codex" / "config.toml"


def _toml_string(value: str) -> str:
    # JSON quoted strings are valid TOML basic strings for the path characters
    # used here and correctly escape Windows backslashes and quotes.
    return json.dumps(str(value), ensure_ascii=False)


def _gxworks_codex_block(invocation: list[str]) -> str:
    command, *args = invocation
    # A single compile call can include cold reopen and eight 300 s scenarios.
    timeout = os.environ.get("GXWORKS_MCP_TOOL_TIMEOUT_SEC", "").strip() or "3600"
    if not timeout.isascii() or not timeout.isdecimal() or len(timeout) > 9 or int(timeout) < 1:
        raise MCPIntegrationError("GXWORKS_MCP_TOOL_TIMEOUT_SEC 须为正整数秒（最多 9 位）。")
    lines = [
        "[mcp_servers.gxworks]",
        "command = " + _toml_string(command),
    ]
    if args:
        lines.append("args = [" + ", ".join(_toml_string(value) for value in args) + "]")
    if os.name == "nt":
        # GXW3Call's x86 OpenProject needs this Windows shared component path.
        # Forward the variable by name so the config is portable across hosts.
        lines.append('env_vars = ["CommonProgramFiles(x86)"]')
    lines.extend(("startup_timeout_sec = 30", f"tool_timeout_sec = {int(timeout)}"))
    return "\n".join(lines) + "\n"


def _toml_statements(text):
    """Yield whole statements of a validated document, including multiline values."""
    from io import StringIO
    lines = iter(StringIO(text))
    for line in lines:
        while True:
            try:
                statement = tomllib.loads(line)
                break
            except tomllib.TOMLDecodeError:
                # A header-looking line inside an array or string is data.
                more = next(lines, None)
                if more is None:
                    raise
                line += more
        yield line, statement


def _replace_gxworks_table(text: str, block: str) -> tuple[str, bool]:
    """Preserve source text outside the target and verify the entire resulting document."""
    try:
        expected = tomllib.loads(text)
    except (ValueError, RecursionError) as error:
        raise MCPIntegrationError("Codex config.toml 语法错误，原文件未修改。") from error
    servers = expected.setdefault("mcp_servers", {})
    if not isinstance(servers, dict) or not isinstance(servers.get("gxworks", {}), dict):
        raise MCPIntegrationError("Codex 的 mcp_servers 和 gxworks 必须是表，原文件未修改。")
    replaced = "gxworks" in servers
    try:
        servers["gxworks"] = tomllib.loads(block)["mcp_servers"]["gxworks"]
        keep = []
        scope = "root"
        for line, entry in _toml_statements(text):
            if line.lstrip().startswith("["):
                # Parsing a header alone gives its decoded path, including
                # quoted keys, subtables and arrays of tables.
                root = entry.get("mcp_servers")
                scope = "servers" if root == {} else "other"
                if isinstance(root, dict) and "gxworks" in root:
                    scope = "target"
            elif scope == "servers" and "gxworks" in entry:
                continue
            elif scope == "root" and "mcp_servers" in entry:
                # Dotted keys before the first header are root assignments.
                if "." not in line.partition("=")[0]:
                    raise MCPIntegrationError("无法安全更新内联 mcp_servers，请先将它展开为独立表。")
                if "gxworks" in entry["mcp_servers"]:
                    continue
            if scope != "target":
                keep.append(line)
        prefix = "".join(keep)
        newline = "\r\n" if "\r\n" in text else "\n"
        if prefix and not prefix.endswith("\n"):
            prefix += newline
        updated = prefix + block.replace("\n", newline)
        if tomllib.loads(updated) != expected:
            raise MCPIntegrationError("Codex 配置更新会改变其他设置，原文件未修改。")
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise MCPIntegrationError("无法安全替换 Codex 的 mcp_servers.gxworks 表，原文件未修改。") from error
    return updated, replaced


def _write_codex_config(invocation: list[str]) -> bool:
    path = _codex_config_path()
    try:
        before = path.read_bytes() if path.is_file() else None
        original = (before or b"").decode("utf-8-sig")
    except (OSError, UnicodeError) as error:
        raise MCPIntegrationError("无法读取 Codex 配置文件。") from error
    updated, replaced = _replace_gxworks_table(original, _gxworks_codex_block(invocation))
    temporary = path.with_name(path.name + ".gxworks-agent-" + uuid.uuid4().hex + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                       "w", encoding="utf-8", newline="\n") as output:
            output.write(updated)
        if (path.read_bytes() if path.is_file() else None) != before:
            raise MCPIntegrationError("Codex 配置已在其他位置更改，请重新连接。")
        os.replace(temporary, path)
    except OSError as error:
        raise MCPIntegrationError("无法原子更新 Codex MCP 配置。") from error
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return replaced


def status(project_id: str, service_url: str) -> dict[str, Any]:
    service_url = validate_service_url(service_url)
    binding = load_service_binding() or {}
    codex = _codex_executable()
    config_path = _codex_config_path()
    configured = False
    try:
        if config_path.is_file():
            servers = tomllib.loads(config_path.read_text(encoding="utf-8-sig")).get("mcp_servers")
            configured = isinstance(servers, dict) and isinstance(servers.get("gxworks"), dict)
    except (OSError, ValueError, RecursionError):
        configured = False
    return {
        "service_url": service_url,
        "project_id": project_id,
        "bound_project_id": binding.get("project_id") if binding.get("service_url") == service_url else None,
        "credential_ready": bool(binding and binding.get("service_url") == service_url),
        "launcher_ready": _launcher_ready(),
        "codex_configured": configured,
        "codex_cli_available": bool(codex),
        "codex_command": Path(codex).name if codex else None,
    }


def _launcher_ready() -> bool:
    try:
        launcher_invocation()
        return True
    except MCPIntegrationError:
        return False


def test_connection(project_id: str, service_url: str) -> dict[str, Any]:
    service_url = validate_service_url(service_url)
    # A different running service must not overwrite the saved project binding.
    saved_binding = load_service_binding()
    if saved_binding and saved_binding.get("service_url") != service_url:
        raise MCPIntegrationError("当前浏览器连接的 Web 服务与本机 MCP 凭据不一致，请重启当前 Web 工作台。")
    binding = bind_project(project_id)
    if binding["service_url"] != service_url:
        raise MCPIntegrationError("当前浏览器连接的 Web 服务与本机 MCP 凭据不一致，请重启当前 Web 工作台。")
    result = _run([*launcher_invocation(), "--service", "--check"], timeout=20.0)
    if result.returncode != 0:
        raise MCPIntegrationError("MCP launcher 无法通过当前 Web 服务认证。")
    try:
        payload = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as error:
        raise MCPIntegrationError("MCP launcher 返回了无效的连接检查结果。") from error
    if payload.get("ok") is not True or payload.get("project_id") != project_id:
        raise MCPIntegrationError("MCP launcher 未绑定到当前工程。")
    return {
        "status": "connected",
        "project_id": project_id,
        "service_url": service_url,
        "tool_count": int(payload.get("tool_count") or 0),
        "message": "MCP 服务检查通过。客户端是否已加载连接，请以实际工具调用记录为准。",
    }


def connect_codex(project_id: str, service_url: str) -> dict[str, Any]:
    """Check the service and save MCP config without claiming client activity."""
    check = test_connection(project_id, service_url)
    invocation = [*launcher_invocation(), "--service"]
    read_budget = os.environ.get("GXWORKS_MCP_READ_BUDGET_TOKENS", "").strip()
    if read_budget:
        invocation.extend(("--read-budget-tokens", read_budget))
    try:
        replaced = _write_codex_config(invocation)
    except OSError as error:
        raise MCPIntegrationError("Codex 连接配置未完成。请检查配置目录的写入权限后重试连接。") from error
    return {
        **check,
        "status": "connected",
        "codex_connected": True,
        "replaced_existing": replaced,
        "message": "Codex MCP 连接配置已写入。请重启 Codex App 并创建新任务，用 gxworks 描述工程需求。实际连接使用情况请查看客户端工具调用记录。",
    }


def install_local_codex(session, *, read_budget_tokens=None, tool_mode="direct") -> dict[str, Any]:
    """Explicit operator CLI setup; never a tool exposed to an Agent."""
    diagnostics = session.check()
    invocation = [*launcher_invocation(), "--local", "--workspace", str(session.workspace)]
    if session.project_id:
        invocation.extend(("--project", session.project_id))
    if session.version_id:
        invocation.extend(("--version", session.version_id))
    invocation.extend(("--state-dir", str(session.service.state_dir)))
    if read_budget_tokens is not None:
        invocation.extend(("--read-budget-tokens", str(read_budget_tokens)))
    if tool_mode == "compact":
        invocation.extend(("--tool-mode", "compact"))
    if session.approval_mode:
        invocation.extend(("--approval-mode", session.approval_mode))
    if session.confirm_full_access:
        invocation.append("--confirm-full-access")
    replaced = _write_codex_config(invocation)
    message = ("独立 MCP 已写入 Codex 配置。刷新 MCP 连接后可直接创建、选择和修改工程，无需启动工作台。"
               if diagnostics["ok"] else "独立 MCP 已写入 Codex 配置。工作区暂不可写，请查看 warnings。")
    return {**diagnostics, "status": "configured", "codex_configured": True,
            "replaced_existing": replaced,
            "message": message}
