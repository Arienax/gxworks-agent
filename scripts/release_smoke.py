# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Audit and exercise executable distributions in isolated temporary state."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse

URL = "https://github.com/Arienax/gxworks-agent"
SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def package_profile(package):
    corpus = json.loads((Path(package) / "release.json").read_text(encoding="utf-8"))["runtime_corpus"]
    return {"official_manual_locator_v1": "references_only", "authored_plc_facts_v1": "full_facts"}[corpus]


def audit(package, component):
    from runtime_knowledge_resources import audit_packaged_knowledge
    audit_packaged_knowledge(package, profile=package_profile(package))
    required = {"LICENSE", "NOTICE", "ADDITIONAL-TERMS.md", "LICENSE-SCOPE.md", "THIRD_PARTY_NOTICES.md",
                "THIRD_PARTY_LICENSES/frontend/react-remove-scroll-bar/LICENSE",
                "docs/INTEROPERABILITY.md", "docs/INTERFACE-PROVENANCE.md", "docs/NATIVE-CAPABILITIES.md",
                "THIRD_PARTY_LICENSES/README.md", "gxw/templates/fx3u.gxw",
                "gxw/templates/blank-fbd-projects.zip.xz",
    "gxw/templates/blank-ladder-projects.zip.xz",
                "resources/instructions/mitsubishi/fx3u_step_widths.json"}
    for name in required:
        assert (package / name).is_file(), name
    for dependency in ('py7zr', 'tree-sitter', 'tree-sitter-iec61131-3-st'):
        assert any((package / 'THIRD_PARTY_LICENSES' / dependency).glob('*-LICENSE*')), dependency
    # FX5/GX Works3 PWM software contracts remain frozen outside this release.
    for name in ('pwm_contract.generated.json', 'pwm_reviewed_facts.json'):
        assert not (package / 'resources/instructions/mitsubishi' / name).exists(), name
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (package / "LICENSE").read_text(encoding="utf-8")[:500]
    internal_template_keys = {'source_evidence', 'evidence', 'float32_evidence',
                              'dll_sha256', 'instruction_lookup_rva', 'instruction_text_rva', 'operand_text_rva'}
    for path in (package / 'gxw/templates').glob('*.json'):
        assert not internal_template_keys.intersection(json.loads(path.read_text(encoding='utf-8'))), path
    widths = json.loads((package / 'resources/instructions/mitsubishi/fx3u_step_widths.json').read_text(encoding='utf-8'))
    assert 'description' not in widths['step_width_profile']
    assert all(row.get('evidence') in {None, 'native encoding observation'} for row in
               (*widths['step_width_profile'].get('rules', []), *widths['step_width_profile'].get('exact_forms', [])))
    for path in package.rglob("*"):
        if path.is_file():
            assert not path.is_symlink(), path
            assert path.suffix.lower() not in {".pdf", ".pdb", ".map", ".cs", ".ipynb"}, path
            assert not {"research", "reports", "evidence", ".git"} & set(path.relative_to(package).parts), path
    for directory, name in (("hardware-reader", "PlcAi.HardwareReader.exe"),
                            ("simulator-gateway", "PlcAi.GxSimulator2Gateway.exe"),
                            ("gxworks3-adapter", "PlcAi.GxWorks3Adapter.exe"),
                            ("compatibility-inventory", "PlcAi.NativeCompatibility.exe")):
        assert (package / directory / name).is_file()
    from PyInstaller.archive.readers import CArchiveReader
    mcp_exe = package / "gxworks-agent-mcp.exe"
    assert mcp_exe.is_file()
    assert not tuple(package.glob("*.cmd"))
    modules = set(CArchiveReader(str(mcp_exe)).open_embedded_archive('PYZ.pyz').toc)
    forbidden = {'openai', 'jiter', 'fastapi', 'uvicorn', 'pdfplumber', 'pdfminer', 'PIL', 'pymupdf', 'fitz',
                 'haystack_experimental', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'pytest', '_pytest', 'IPython'}
    if package_profile(package) == 'references_only':
        forbidden.add('numpy')
    unexpected = {name.split('.')[0] for name in modules} & forbidden
    assert not unexpected, 'Non-runtime MCP dependencies: ' + repr(sorted(unexpected))
    assert 'integrations.web' not in modules
    assert 'haystack.components.routers.metadata_router' in modules
    assert 'py7zr' in modules, 'GX3 7z archive support must be bundled'
    assert {'pypdfium2', 'pypdfium2_raw'} <= modules, 'Official manual reader must be bundled'
    for path in ('pypdfium2/version.json', 'pypdfium2_raw/version.json', 'pypdfium2_raw/pdfium.dll',
                 'THIRD_PARTY_LICENSES/pypdfium2/LICENSES/Apache-2.0.txt',
                 'THIRD_PARTY_LICENSES/pypdfium2/LICENSES/BSD-3-Clause.txt',
                 'THIRD_PARTY_LICENSES/pypdfium2/data/windows_x64/BUILD_LICENSES/pdfium.txt'):
        assert (package / path).is_file(), path
    exe = package / ("GXWorks-Agent-Web.exe" if component == "full" else "gxworks-agent-mcp.exe")
    assert exe.is_file()
    if component == "mcp":
        assert not (package / "web/dist/index.html").exists()
        assert not (package / "GXWorks-Agent-Web.exe").exists()
        assert not (package / "resources/assets").exists()
        assert (package / "web/dist/simulator.html").is_file()
    else:
        assert (package / "GXWorks-Agent-Launcher.exe").is_file()
        assert (package / "web/dist/index.html").is_file()
        assert (package / "web/dist/simulator.html").is_file()
    return exe


def environment(scratch):
    # No inherited credentials or installed service/workspace configuration.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PLC_", "GXWORKS_", "GXW2_", "GX_", "OPENAI_", "ANTHROPIC_"))
           and key not in {"PYTHONPATH", "PYTHONHOME"}}
    env.update(PLC_AI_CONFIG_PATH=str(scratch / "config.json"),
               PLC_AI_DATA_DIR=str(scratch / "data"), GXWORKS_MCP_WORKSPACE_DIR=str(scratch / "workspace"))
    return env


def smoke_mcp(exe, scratch, *, profile):
    import anyio
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from py7zr import SevenZipFile
    env = environment(scratch)
    st = subprocess.run([str(exe), '--self-test-st'], cwd=scratch, env=env, capture_output=True, timeout=90)
    assert st.returncode == 0, (st.stdout.decode(errors='replace'), st.stderr.decode(errors='replace'))
    assert json.loads(st.stdout)['bounded_behavior'] == 'passed'
    knowledge = subprocess.run([str(exe), '--self-test-knowledge'], cwd=scratch, env=env,
                               capture_output=True, timeout=90)
    assert knowledge.returncode == 0 and json.loads(knowledge.stdout)['mode'] == profile, knowledge
    result = subprocess.run([str(exe), "--help"], cwd=scratch, env=env, capture_output=True, timeout=30)
    assert result.returncode == 0 and not result.stdout and URL.encode() in result.stderr
    gx3 = scratch / 'offline.gx3'
    with SevenZipFile(gx3, 'w') as archive:
        archive.writestr(b'<Project><Config Unit="FX5U" UnitId="528"/></Project>', 'Config.xml')
    params = StdioServerParameters(command=str(exe), args=["--local", "--workspace", str(scratch / "workspace"),
                                  "--state-dir", str(scratch / "state")], cwd=scratch, env=env)
    async def exercise():
        from application.read_delivery import assemble_read_pages, serialized_size
        with anyio.fail_after(120):
            with (scratch / "mcp.log").open("w", encoding="utf-8") as errors:
                async with stdio_client(params, errlog=errors) as streams:
                    async with ClientSession(*streams) as client:
                        initialized = await client.initialize()
                        assert str(initialized.server_info.website_url) == URL
                        assert URL in initialized.instructions
                        tools = (await client.list_tools()).tools
                        count = len(tools)
                        assert any(tool.name == 'read_official_manual_pages' for tool in tools)
                        inspected = await client.call_tool('inspect_gx3_project', {'path': str(gx3)})
                        assert not inspected.is_error, inspected
                        gx3_result = inspected.structured_content['data']
                        assert gx3_result['archive_format'] == '7z' and gx3_result['cpu'] == 'FX5U', inspected
                        async def read(tool, arguments):
                            pages = []
                            budget = arguments.get('read_budget_tokens')
                            while True:
                                response = await client.call_tool(tool, arguments)
                                payload = json.loads(response.content[0].text)
                                error = payload.get('error', {})
                                if response.is_error and error.get('code') == 'READ_BUDGET_TOO_SMALL':
                                    required = error.get('required_read_budget_tokens')
                                    assert type(required) is int and (budget or 6000) < required <= 128000, response
                                    budget = required
                                    arguments = {**arguments, 'read_budget_tokens': budget}
                                    continue
                                assert not response.is_error, response
                                byte_limit = max(32768, budget * 8) if budget else 32768
                                assert serialized_size(response.model_dump(by_alias=True, exclude_none=True))['utf8_bytes'] <= byte_limit
                                pages.append(payload)
                                next_call = payload['data']['delivery']['next']
                                if next_call is None:
                                    return assemble_read_pages(pages)
                                tool, arguments = next_call['tool'], next_call['arguments']
                        created = await client.call_tool("create_project", {"name": "Release smoke", "plc_model": "FX3U", "target_mode": "ladder"})
                        assert not created.is_error, created
                        facts = await read('search_plc_manual', {'query': 'PLSY 操作数', 'plc_model': 'FX3U', 'top_k': 2})
                        assert facts['mode'] == profile
                        if profile == 'references_only':
                            assert facts['results'] == [] and facts['count'] == len(facts['references'])
                            assert any(row['manual_number'] == 'JY997D16601' and row['section_number'] and row['pdf_pages']
                                       for row in facts['references']), facts
                            debug = await read('search_plc_manual', {'query': 'PLSY 操作数', 'plc_model': 'FX3U',
                                                                     'top_k': 1, 'debug': True})
                            assert debug['match_trace']['route_tokens']['opcodes'] == {'PLSY': 'PLSY'}, debug
                        else:
                            fact_rows = facts['results']
                            assert fact_rows and all(row.get('knowledge') and
                                all(isinstance(unit, dict) for unit in row['knowledge']) for row in fact_rows)
                            assert all(not set(row) & {'id', 'source_id', 'manual_id', 'technical_status', 'distribution_status'} for row in fact_rows)
                            assert all('native_compile' not in json.dumps(row['knowledge']) for row in fact_rows)
                            assert all('[PAGE ' not in json.dumps(row['knowledge']) and
                                       '[TABLE page=' not in json.dumps(row['knowledge']) for row in fact_rows)
                            debug_facts = await read('search_plc_manual', {'query': 'AND 操作数', 'plc_model': 'FX3U', 'top_k': 1, 'debug': True})
                            debug_rows = debug_facts['results']
                            assert debug_rows and all(row['id'] and row.get('content_origin') == 'authored_fact' for row in debug_rows)
                        context = await read("get_generation_context", {"user_requirement": "X0 controls Y0", "workflow": "direct_generation"})
                        assert 'generation_handoff' not in context
                        ladder = {"result": {"r": [
                            {"c": ["NO X0"], "b": [{"i": [], "o": ["COIL Y0"]}]},
                            {"h": ["NO X0"], "s": [], "b": [{"i": [], "o": ["COIL M0"]}]},
                        ]}}
                        candidate = await client.call_tool("create_program_candidate", {"ladder": ladder,
                            "generation_context_id": context["generation_context_id"]})
                        assert not candidate.is_error and candidate.structured_content["status"] == "saved", candidate
                        artifacts = await client.call_tool("get_project_artifacts", {})
                        assert not artifacts.is_error, artifacts
                        files = artifacts.structured_content["data"]["artifacts"]
                        assert files and all(Path(item["path"]).is_file() for item in files)
                        return {"tool_count": count, "project_created": True, "candidate_saved": True, "artifacts": len(files),
                                "github_metadata": True, "gx3_7z_read": True}
    try:
        return anyio.run(exercise)
    except Exception as error:
        log = scratch / 'mcp.log'
        if log.is_file():
            details = log.read_text(encoding='utf-8', errors='replace').strip()
            if details:
                error.add_note(details[-4000:])
        raise


def smoke_web(exe, scratch, *, profile):
    env = environment(scratch)
    for flag in ("--self-test-core", "--self-test-st", "--self-test-knowledge",
                 "--self-test-settings", "--self-test-openai-sdk"):
        result = subprocess.run([str(exe), flag], cwd=scratch, env=env, capture_output=True, timeout=90)
        assert result.returncode == 0, (flag, result.stdout.decode(errors="replace"), result.stderr.decode(errors="replace"))
        if flag == '--self-test-knowledge':
            assert json.loads(result.stdout)['mode'] == profile, result.stdout
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0)); port = listener.getsockname()[1]
    agent_token = secrets.token_urlsafe(32)
    env["PLC_WEB_AGENT_TOKEN"] = agent_token
    workspace = scratch / "absent"
    with (scratch / "web.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen([str(exe), "--workspace", str(workspace), "--state-dir", str(scratch / "state"),
             "--read-only", "--no-service-discovery", "--port", str(port)], cwd=scratch, env=env,
             stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            origin = "http://127.0.0.1:" + str(port)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for attempt in range(200):
                if process.poll() is not None:
                    log.seek(0); raise RuntimeError(log.read().replace(agent_token, "[redacted]"))
                try:
                    if json.load(opener.open(origin + "/api/health", timeout=.5))["status"] == "ok": break
                except Exception:
                    time.sleep(.15)
            else: raise RuntimeError("Web startup timeout")
            html = opener.open(origin + "/").read().decode()
            assets = re.findall(r'(?:src|href)="((?:[.]/|/)?assets/[^"]+)"', html)
            assert assets, "No frontend asset references in the served HTML"
            bodies = [opener.open(urllib.parse.urljoin(origin + "/", name)).read() for name in assets]
            assert any(URL.encode() in body for body in bodies)
            assert json.load(opener.open(origin + "/api/workspace"))["read_only"] is True
            assert json.load(opener.open(origin + "/api/projects")) == {"projects": []}
            assert isinstance(json.load(opener.open(origin + "/api/capabilities")), dict)
            bridge = subprocess.run([str(exe.with_name('gxworks-agent-mcp.exe')), '--service',
                '--service-url', origin, '--check'], cwd=scratch, env=env, capture_output=True, timeout=30)
            assert bridge.returncode == 0, bridge.stderr.decode(errors='replace')
            bridge_status = json.loads(bridge.stdout)
            assert bridge_status['ok'] and bridge_status['tool_count'] > 0
            assert not workspace.exists()
            return {"http_started": True, "workspace_ready": True, "assets": len(assets), "github_link": True,
                    "core_and_knowledge": True, "mcp_service_bridge": True}
        finally:
            process.terminate()
            try: process.wait(timeout=8)
            except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=("full", "web", "mcp"))
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    component = 'full' if args.component == 'web' else args.component
    package = args.package.resolve()
    profile = package_profile(package)
    exe = audit(package, component)
    with tempfile.TemporaryDirectory(prefix="gx-release-smoke-") as directory:
        scratch = Path(directory)
        mcp_state = scratch / 'mcp'
        mcp_state.mkdir()
        result = {'mcp': smoke_mcp(exe.with_name('gxworks-agent-mcp.exe'), mcp_state, profile=profile)}
        if component == 'full':
            web_state = scratch / 'web'
            web_state.mkdir()
            result['web'] = smoke_web(exe, web_state, profile=profile)
    print(json.dumps({"component": component, "package_audit": True, **result}))
