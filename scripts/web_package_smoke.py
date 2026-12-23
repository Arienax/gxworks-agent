# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Check a built Web package without creating a project or invoking GX/MX.

Web starts read-only against an absent workspace. MCP runs separately against
disposable project state. The Simulator2 gateway is checked as a file.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from release_smoke import environment, package_profile, smoke_mcp
from runtime_knowledge_resources import audit_packaged_knowledge


def check_package(package, archive_path=None):
    audit_packaged_knowledge(package, profile=package_profile(package))
    required = (
        "GXWorks-Agent-Web.exe", "GXWorks-Agent-Launcher.exe", "gxworks-agent-mcp.exe",
        "web/dist/index.html", "config.default.json",
        "pattern_library.json", "plc_models.json", "resources/instructions/control_runtime.json",
        "knowledge/THIRD_PARTY_NOTICES.md", "resources/locales/en.json",
        "resources/locales/ja.json", "simulator-gateway/PlcAi.GxSimulator2Gateway.exe",
        "README.md", "README.zh-CN.md", "README.ja.md", "LICENSE", "NOTICE", "ADDITIONAL-TERMS.md",
        "LICENSE-SCOPE.md", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_LICENSES/README.md",
        "THIRD_PARTY_LICENSES/frontend/react-remove-scroll-bar/LICENSE",
    )
    for name in required:
        if not (package / name).is_file():
            raise RuntimeError("Missing package resource: " + name)
    if (package / "config.json").exists():
        raise RuntimeError("Do not ship user config.json in a clean release package.")
    help_result = subprocess.run(
        [str(package / "gxworks-agent-mcp.exe"), "--help"],
        cwd=package,
        capture_output=True,
        timeout=15,
    )
    if help_result.returncode != 0 or help_result.stdout or b"GXWorks Agent MCP server" not in help_result.stderr:
        raise RuntimeError("Bundled MCP product launcher did not expose a clean stdio-safe help entry.")
    qt_excluded = None
    if archive_path is not None:
        from PyInstaller.archive.readers import ZlibArchiveReader

        archive = ZlibArchiveReader(str(archive_path))
        forbidden = {"main", "ui", "PyQt5", "PyQt6", "PySide2", "PySide6"}
        qt_excluded = not any(name.split(".")[0] in forbidden for name in archive.toc)
        if not qt_excluded:
            raise RuntimeError("Desktop UI modules were included in the Web archive.")
    return qt_excluded


def smoke(package, archive_path=None):
    package = Path(package).resolve()
    qt_excluded = check_package(package, archive_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    agent_token = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="gx-web-package-smoke-") as scratch:
        scratch = Path(scratch)
        profile = package_profile(package)
        mcp_state = scratch / 'mcp'
        mcp_state.mkdir()
        mcp = smoke_mcp(package / 'gxworks-agent-mcp.exe', mcp_state, profile=profile)
        env = environment(scratch)
        for flag in ('--self-test-st', '--self-test-knowledge'):
            result = subprocess.run([str(package / "GXWorks-Agent-Web.exe"), flag], cwd=scratch,
                                    env=env, capture_output=True, timeout=90, check=True)
            if flag == '--self-test-knowledge' and json.loads(result.stdout)['mode'] != profile:
                raise RuntimeError('Web knowledge profile differs from release.json')
        workspace = scratch / "absent-workspace"
        with (scratch / "server.log").open("w+", encoding="utf-8") as errors:
            process = subprocess.Popen(
                [str(package / "GXWorks-Agent-Web.exe"), "--workspace", str(workspace), "--read-only", "--port", str(port)],
                env={**env, "PLC_WEB_AGENT_TOKEN": agent_token},
                stdout=subprocess.DEVNULL, stderr=errors,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                origin = "http://127.0.0.1:" + str(port)
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                ready = False
                for _ in range(100):
                    if process.poll() is not None:
                        break
                    try:
                        ready = json.load(opener.open(origin + "/api/health", timeout=0.5))["status"] == "ok"
                        if ready:
                            break
                    except Exception:
                        time.sleep(0.1)
                if not ready:
                    errors.flush()
                    errors.seek(0)
                    raise RuntimeError(errors.read().replace(agent_token, "[redacted]"))
                html = opener.open(origin + "/", timeout=3).read().decode("utf-8")
                assets = re.findall(r'(?:src|href)="((?:[.]/|/)?assets/[^"]+)"', html)
                if not assets or not all(opener.open(urllib.parse.urljoin(origin + "/", asset), timeout=3).status == 200
                                         for asset in assets):
                    raise RuntimeError("Packaged static assets are missing.")
                if not json.load(opener.open(origin + "/api/workspace", timeout=3))["read_only"]:
                    raise RuntimeError("Packaged workbench did not report read-only mode.")
                if json.load(opener.open(origin + "/api/projects", timeout=3)) != {"projects": []}:
                    raise RuntimeError("Temporary workspace should have no projects.")
                capabilities = json.load(opener.open(origin + "/api/capabilities", timeout=3))
                if capabilities["operations"]["gx_compile"] is not False or workspace.exists():
                    raise RuntimeError("Read-only or capability boundary failed.")
                return {
                    "ok": True, "packaged_server_started": True, "static_assets_loaded": len(assets),
                    "workspace_ready": True, "read_only_workspace_unchanged": True,
                    "qt_modules_excluded": qt_excluded, "gateway_binary_bundled_not_started": True,
                    "mcp_launcher_bundled": True, "native_gx_not_tested": True,
                    "mcp": mcp, "knowledge_profile": profile,
                }
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def main(argv=None):
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, default=root / "dist/GXWorks-Agent-Full")
    parser.add_argument("--archive", type=Path, help="Optional PYZ archive from this build")
    args = parser.parse_args(argv)
    print(json.dumps(smoke(args.package_dir, args.archive), ensure_ascii=False))


if __name__ == "__main__":
    main()
