# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Bus and cam tools are local, project-independent and never overwrite inputs."""
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

import anyio
from jsonschema import Draft202012Validator
from mcp import Client
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from agent_runtime.tool_policy import BUS_MOTION_FILE_TOOLS, BUS_MOTION_READ_TOOLS, LOCAL_TOOL_NAMES, READ_ONLY_TOOL_NAMES
from application.engineering_session import EngineeringSession
from gxw.communication import rewrite_ethernet
from integrations.mcp.server import create_local_server
from mcp_test_support import isolated_mcp_command, isolated_mcp_environment
from tests.test_communication_parameters import r04_project, sample
from tests.test_gx3_offline import archive
from tests.test_motion_projects import _coordinate, _harmonic, motion_iut, pcw_project


def test_bus_motion_local_tools_and_file_delivery(tmp_path):
    names = {*BUS_MOTION_READ_TOOLS, *BUS_MOTION_FILE_TOOLS}
    assert set(BUS_MOTION_FILE_TOOLS) <= set(LOCAL_TOOL_NAMES) - READ_ONLY_TOOL_NAMES
    assert set(BUS_MOTION_READ_TOOLS) <= set(LOCAL_TOOL_NAMES) & READ_ONLY_TOOL_NAMES

    original = b"1\r\n101\r\n3\r\n0\r\n0\r\n0\r\n0\r\n500\r\n250\r\n1000\r\n0\r\n0.000000\r\n"
    path, output = tmp_path / "source.csv", tmp_path / "derived.csv"
    path.write_bytes(original)

    async def exercise():
        session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
        try:
            async with Client(create_local_server(session)) as client:
                listed = {item.name for item in (await client.list_tools()).tools}
                assert names <= listed
                inspected = await client.call_tool("diagnose_cam_curve", {"path": str(path)})
                assert not inspected.is_error
                assert inspected.structured_content["data"]["point_count"] == 3
                args = dict(path=str(path), output_path=str(output), include_svg=True)
                adjusted = await client.call_tool("adjust_cam_curve", args)
                assert not adjusted.is_error
                assert adjusted.structured_content["data"]["point_count"] == 33
                assert adjusted.structured_content["data"]["svg"].startswith("<svg")
                conflict = await client.call_tool("adjust_cam_curve", args)
                assert conflict.is_error
                assert conflict.structured_content["error"]["code"] == "OUTPUT_EXISTS"
                assert path.read_bytes() == original
                assert output.is_file()
                assert session.project_id is None
        finally:
            session.close()

    anyio.run(exercise)


def test_bus_motion_native_samples_over_real_stdio(tmp_path, sample):
    q, fx, cam = (tmp_path / name for name in ("source.gxw", "source.gx3", "source.csv"))
    q.write_bytes(rewrite_ethernet(sample("G2-1.gxw"), ip="192.0.2.47"))
    fx.write_bytes(sample("G3-1-ip.gx3"))
    cam.write_bytes(sample("G2-cam.csv"))
    pcw, rd, r04 = (tmp_path / name for name in ("motion.pcw", "motion.gx3", "ethernet.gx3"))
    member = "123456789abcdef0_RD77GF4_202600000000001.iut"
    pcw.write_bytes(pcw_project(cam=_coordinate()))
    rd.write_bytes(archive({member: motion_iut("RD77GF4", 4, _harmonic())}))
    r04.write_bytes(r04_project("192.0.2.47"))
    inputs = {path: path.read_bytes() for path in (q, fx, cam, pcw, rd, r04)}
    output, adjusted = tmp_path / "derived.gxw", tmp_path / "adjusted.csv"
    executable, *args = isolated_mcp_command("--mode", "local", "--workspace", str(tmp_path / "workspace"),
                                             "--state-dir", str(tmp_path / "state"))
    parameters = StdioServerParameters(
        command=executable, args=args, cwd=tmp_path,
        env=isolated_mcp_environment(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
                                     PYTHONIOENCODING="utf-8"),
    )
    receipts = {}

    async def exercise():
        with anyio.fail_after(40), (tmp_path / "stdio-stderr.txt").open("w", encoding="utf-8") as errors:
            async with stdio_client(parameters, errlog=errors) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                    for name in (*BUS_MOTION_READ_TOOLS, *BUS_MOTION_FILE_TOOLS):
                        assert tools[name].annotations.model_dump(by_alias=True)["readOnlyHint"] == (
                            name in BUS_MOTION_READ_TOOLS)

                    async def invoke(name, arguments, *, error=False, label=None):
                        schema = tools[name].model_dump(mode="json", by_alias=True)
                        Draft202012Validator(schema["inputSchema"]).validate(arguments)
                        result = await client.call_tool(name, arguments)
                        body = result.structured_content
                        assert body == json.loads(result.content[0].text)
                        assert result.is_error == error and body["ok"] != error and body["tool"] == name
                        Draft202012Validator(tools[name].output_schema).validate(body)
                        receipts[label or name] = result.model_dump(by_alias=True, mode="json")
                        return body["error" if error else "data"]

                    inventory = await invoke("audit_plc_communication", {"projects": [
                        {"id": "q", "path": str(q)}, {"id": "fx", "path": str(fx)},
                    ]})
                    assert inventory["projects"]["q"]["configuration"]["cpu"] == "Q03UDV"
                    assert inventory["projects"]["fx"]["configuration"]["cpu"] == "FX5U"
                    conflict, = inventory["network_findings"]
                    assert (conflict["code"], conflict["address"], conflict["projects"]) == (
                        "duplicate_ip", "192.0.2.47", ["fx", "q"])
                    assert [(loc["member"], loc["offset"]) for loc in conflict["locations"]] == [
                        ("145a829b6cf0d4d8.w3pa", 0x64), ("Param.wpa", 0xec)]
                    write = {"path": str(q), "output_path": str(output), "ip": "192.0.2.62", "tcp_port": 50171}
                    rejected = await invoke("rewrite_plc_ethernet", {**write, "slot": 1}, error=True,
                                            label="rewrite_plc_ethernet_refusal")
                    assert rejected["code"] == "OFFLINE_FILE_ERROR" and "Slot 1" in rejected["message"]
                    assert not output.exists()
                    saved = await invoke("rewrite_plc_ethernet", {**write, "slot": 2})
                    assert saved["validation"] == "offline_readback"
                    assert saved["after"]["listeners"][0]["port"] == 50171
                    diagnosis = await invoke("diagnose_cam_curve", {"path": str(cam)})
                    assert diagnosis["point_count"] == 3 and not diagnosis["diagnostics"]["continuity"]["C1"]
                    result = await invoke("adjust_cam_curve", {
                        "path": str(cam), "output_path": str(adjusted), "point_count": 256,
                    })
                    assert result["point_count"] == 256 and result["design"]["continuity"]["C2"]
                    assert result["sampled_dynamics"]["max_acceleration_change"] > 0

                    motion = await invoke("diagnose_cam_curve", {"path": str(rd), "module_member": member},
                                          label="diagnose_rd77")
                    assert motion["interpolation"] == "standard_stroke_curve"
                    assert motion["cam"]["stroke_intervals"][0]["end_percent"] == 60
                    pcw_out = tmp_path / "adjusted.pcw"
                    adjustment = await invoke("adjust_cam_curve", {
                        "path": str(pcw), "output_path": str(pcw_out), "cam_number": 1, "point_count": 17,
                    }, label="adjust_pcw")
                    assert adjustment["point_count"] == 17 and adjustment["cam_number"] == 1
                    axis = await invoke("rewrite_pcw_axis_parameters", {
                        "path": str(pcw_out), "output_path": str(tmp_path / "axis.pcw"), "axis": 1,
                        "speed_limit": 135000,
                    })
                    assert axis["after"]["speed_limit_raw"] == 135000
                    ethernet = await invoke("rewrite_plc_ethernet", {
                        "path": str(r04), "output_path": str(tmp_path / "r04.gx3"), "ip": "192.0.2.63",
                    }, label="rewrite_r04")
                    assert ethernet["after"]["ethernet"]["ip"] == "192.0.2.63"
                    await _gx3_copies(invoke, tmp_path, member)

    anyio.run(exercise)
    assert output.is_file() and adjusted.is_file()
    assert all(path.read_bytes() == original for path, original in inputs.items())
    (tmp_path / "stdio-receipts.json").write_text(json.dumps(receipts, ensure_ascii=False, indent=2),
                                                 encoding="utf-8")


async def _gx3_copies(invoke, root, member):
    motion = motion_iut("RD77GF4", 4, _coordinate() + bytes(1693), axis_unit=0)
    cases = [
        ("adjust_cam_curve", archive({member: motion}), dict(point_count=256, module_member=member),
         dict(cam_number=4)),
        ("rewrite_gx3_axis_parameters", archive({member: motion}), dict(axis=1, speed_limit=123000),
         dict(axis=1)),
    ]
    for tool, raw, changes, invalid in cases:
        source, output = root / (tool + ".gx3"), root / (tool + "-copy.gx3")
        source.write_bytes(raw)
        paths = dict(path=str(source), output_path=str(output))
        refused = await invoke(tool, {**paths, **invalid}, error=True, label=tool + "_refused")
        assert refused["code"] == "OFFLINE_FILE_ERROR" and not output.exists()
        result = await invoke(tool, {**paths, **changes}, label=tool + "_copy")
        assert source.read_bytes() == raw and output.read_bytes() != raw
        assert result["validation"] == "offline_readback"
        if tool == "adjust_cam_curve":
            assert result["point_count"] == 256 and result["module_member"] == member
        else:
            assert result["changed"] and result["before"] != result["after"]
