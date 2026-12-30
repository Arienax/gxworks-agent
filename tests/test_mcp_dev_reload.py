# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Exercise the developer gateway over one real stdio connection."""
from contextlib import AsyncExitStack
import os
from pathlib import Path
import shutil
import sys

import pytest

pytest.importorskip("mcp", reason="Install requirements/mcp.txt for MCP integration tests")

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.subscriptions import listen

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def dev_server(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(ROOT / "src", src, ignore=shutil.ignore_patterns("__pycache__"))
    entry = tmp_path / "scripts" / "mcp_entry.py"
    entry.parent.mkdir()
    shutil.copy(ROOT / "scripts/mcp_entry.py", entry)
    resources = tmp_path / "resources"
    resources.mkdir()
    for file in (ROOT / "resources").glob("*.json"):
        shutil.copy(file, resources)
    (resources / "instructions").mkdir()
    shutil.copy(ROOT / "resources/instructions/control_runtime.json", resources / "instructions")
    return StdioServerParameters(command=sys.executable, args=[
        str(entry), "--local", "--dev", "--workspace", str(tmp_path / "projects"),
        "--state-dir", str(tmp_path / "state")], env={"PYTHONIOENCODING": "utf-8", **{
            key: os.environ[key] for key in ("PYTHONNOUSERSITE", "GXW2_KNOWLEDGE_MODE") if key in os.environ}})


@pytest.mark.parametrize("modern", [False, True], ids=["initialize", "discover"])
def test_reload_between_calls(tmp_path, dev_server, modern):
    module = tmp_path / "src/application/engineering_session.py"
    source = module.read_text(encoding="utf-8")
    before = "List saved PLC projects and this MCP session's explicit selection."
    after = "List saved PLC projects from the updated runtime."
    start = tmp_path / "started"
    release = tmp_path / "finish"
    # Hold a real tool call open while its replacement is being saved.
    slow = f"""
        from pathlib import Path
        import time
        Path({str(start)!r}).touch()
        for _ in range(400):
            if Path({str(release)!r}).exists():
                break
            time.sleep(.05)
"""
    signature = "    def _list_projects(self, _context, _arguments):"
    module.write_text(source.replace(signature, signature + slow), encoding="utf-8")

    async def exercise():
        changed = anyio.Event()
        notices = []

        async def receive(message):
            if getattr(message, "method", None) == "notifications/tools/list_changed":
                notices.append(message)
                changed.set()

        with anyio.fail_after(90):
            async with AsyncExitStack() as stack:
                streams = await stack.enter_async_context(stdio_client(dev_server))
                client = await stack.enter_async_context(ClientSession(*streams, message_handler=receive))
                if modern:
                    init = await client.discover()
                    await stack.enter_async_context(listen(client, tools_list_changed=True))
                else:
                    init = await client.initialize()
                assert init.capabilities.tools.list_changed

                def description(tools):
                    return next(tool.description for tool in tools.tools if tool.name == "list_projects")

                assert description(await client.list_tools()) == before
                created = await client.call_tool("create_project", {"name": "Dev reload", "plc_model": "FX3U"})
                assert not created.is_error, created.content
                selected = created.structured_content["data"]["selected_project_id"]

                async def active_call():
                    result = await client.call_tool("list_projects", {})
                    assert not result.is_error, result.content
                    assert result.structured_content["data"]["selected_project_id"] == selected

                async with anyio.create_task_group() as group:
                    group.start_soon(active_call)
                    while not start.exists():
                        await anyio.sleep(.1)
                    module.write_text(source.replace(before, after), encoding="utf-8")
                    await anyio.sleep(3)
                    assert not changed.is_set()
                    release.touch()
                await changed.wait()
                assert description(await client.list_tools()) == after
                await active_call()
                cam = tmp_path / "input.csv"
                cam.write_bytes(b"7\n101\n3\n0\n0\n0\n0\n50\n25\n100\n0\n0.000000\n")
                preview = await client.call_tool("adjust_cam_curve", {"path": str(cam), "output_policy": "preview"})
                assert not preview.is_error and not preview.structured_content["data"]["published"]

                # A broken edit keeps the validated worker serving. Repair the
                # implementation alone and observe its effect without a list update.
                attempted = tmp_path / "attempted"
                module.write_text(f"from pathlib import Path\nPath({str(attempted)!r}).touch()\n"
                                  "raise ValueError('unfinished edit')\n", encoding="utf-8")
                while not attempted.exists():
                    await anyio.sleep(.1)
                await active_call()
                marker = tmp_path / "new-implementation"
                module.write_text(source.replace(before, after).replace(signature, signature +
                    f"\n        from pathlib import Path\n        Path({str(marker)!r}).touch()"), encoding="utf-8")
                while not marker.exists():
                    await anyio.sleep(.5)
                    await active_call()
                assert len(notices) == 1

    anyio.run(exercise)


@pytest.mark.parametrize("args", [
    ["--check"], ["--install-codex"], ["--mode", "service"], ["--standalone"],
    ["--workspace", "snapshot"], ["--local", "--approval-mode", "full"],
])
def test_dev_rejects_invalid_startup_before_connecting(args, monkeypatch, capsys):
    from integrations.mcp.__main__ import main

    monkeypatch.delenv("GXWORKS_AGENT_SERVICE_URL", raising=False)
    with pytest.raises(SystemExit) as rejected:
        main(["--dev", *args])
    assert rejected.value.code == 2
    streams = capsys.readouterr()
    assert not streams.out
    assert ("--confirm-full-access" if "full" in args else "--dev requires") in streams.err


def test_dev_rejects_frozen_launcher(monkeypatch, capsys):
    from integrations.mcp.__main__ import main

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(SystemExit) as rejected:
        main(["--local", "--dev"])
    assert rejected.value.code == 2
    assert "--dev requires" in capsys.readouterr().err


def test_handoff_waits_for_recording_and_retains_session_state(tmp_path, monkeypatch):
    import threading

    from application import simulator_view
    from integrations.mcp.runtime_manager import _Worker

    monkeypatch.setattr(_Worker, "cam_cancelled", threading.Event(), raising=False)
    options = dict(workspace=tmp_path / "projects", state_dir=tmp_path / "state", approval_mode="ask")
    worker = _Worker(options, None, "direct", None)
    try:
        result = worker.call_tool("create_project", {"name": "Reload", "plc_model": "FX3U"}, "create")
        assert not result.is_error
        selected = result.structured_content["data"]["selected_project_id"]
        worker.adapter.read_units.units["unit"] = {"doc": "known"}
        worker.session._manual_reads[selected] = {"doc"}
        monkeypatch.setattr(simulator_view, "simulation_recording", lambda: True)
        assert worker.checkpoint() is None
        monkeypatch.setattr(simulator_view, "simulation_recording", lambda: False)
        state = worker.checkpoint()
    finally:
        worker.close()

    restored = _Worker(options, None, "direct", state)
    try:
        assert restored.adapter._call_ids["create"] == worker.adapter._call_ids["create"]
        assert restored.session._consent_initialized
        assert restored.session._manual_reads[selected] == {"doc"}
        assert restored.adapter.read_units.units["unit"] == {"doc": "known"}
    finally:
        restored.close()


def test_compact_reloads_search_and_preserves_pinned_version(dev_server, tmp_path):
    from application.session import ProjectSession
    from tests.test_gx3_offline import synthetic

    gx3 = synthetic(tmp_path)
    # The dev server imports its own disposable source tree after every reload.
    (tmp_path / "src/shared/gx3_access.py").write_text(
        f"from pathlib import Path\ndef locked_pous(raw):\n    return raw != Path({str(gx3)!r}).read_bytes()\n",
        encoding="utf-8")
    store = ProjectSession(base_dir=tmp_path / "projects", legacy_dir=tmp_path / "legacy")
    project = store.create_project("ST", target_mode="st", plc_model="FX3U")
    versions = []
    for address in ("X0", "X1"):
        version, directory = store.prepare_version(project["id"])
        (directory / "program.st").write_text(f"Y0 := {address};", encoding="utf-8")
        store.complete_version(project["id"], version, {"target_mode": "st", "plc_model": "FX3U",
                               "program_name": "MAIN", "artifacts": {"st": "program.st"}})
        versions.append(version)
    dev_server.args.extend(["--tool-mode", "compact", "--read-budget-tokens", "16000"])
    source = tmp_path / "src/agent_runtime/tool_discovery.py"

    async def exercise():
        async with stdio_client(dev_server) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def lookup(operation):
                reply = await client.call_tool("gxworks_discover", {"name": operation})
                assert not reply.is_error, reply.content
                return reply.structured_content["data"]

            async def read(tool, **args):
                return await client.call_tool("gxworks_read", {"name": tool, "arguments": args})

            selection = {"name": "select_project", "arguments": {
                "project_id": project["id"], "version_id": versions[0]}}
            assert "reloadtest" not in (await lookup("list_projects"))["search_terms"]
            selected = await client.call_tool("gxworks_apply", selection)
            assert not selected.is_error, selected.content
            inventory = await read("inspect_gx3_project", path=str(gx3))
            assert not inventory.is_error, inventory.content
            old_ref = inventory.structured_content["data"]["gx3_ref"]
            source.write_text(source.read_text(encoding="utf-8").replace(
                "list projects saved projects", "list projects saved reloadtest"), encoding="utf-8")
            with anyio.fail_after(45):
                while "reloadtest" not in (await lookup("list_projects"))["search_terms"]:
                    await anyio.sleep(.4)
            assert {tool.name for tool in (await client.list_tools()).tools} == {
                "gxworks_discover", "gxworks_read", "gxworks_apply"}
            assert (await lookup("create_program_candidate"))["effect"] == "save_version"
            assert (await lookup("compile_gx3_project"))["via"] == "gxworks_apply"
            assert "read_budget_tokens" not in (await lookup("get_generation_context"))["inputSchema"]["properties"]
            rejected = await client.call_tool("gxworks_read", selection)
            assert rejected.is_error and rejected.structured_content["error"]["code"] == "WRONG_TOOL_ROUTE"
            result = await read("list_projects")
            assert result.structured_content["data"]["selected_project_id"] == project["id"]
            assert result.structured_content["data"]["pinned_version_id"] == versions[0]
            stale = await read("trace_gx3_device", gx3_ref=old_ref, device="D100")
            assert stale.is_error and stale.structured_content["error"]["code"] == "STALE_GX3_REF"
            refreshed = await read("inspect_gx3_project", path=str(gx3))
            trace = await read("trace_gx3_device", gx3_ref=refreshed.structured_content["data"]["gx3_ref"],
                               device="D100")
            assert trace.structured_content["data"]["writers"][0]["symbol"] == "OUTPUTWORD"

    anyio.run(exercise)
