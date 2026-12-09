# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Bus and cam tools are local, project-independent and never overwrite inputs."""
import pytest

pytest.importorskip("mcp")

import anyio
from mcp import Client

from agent_runtime.tool_policy import BUS_MOTION_FILE_TOOLS, BUS_MOTION_READ_TOOLS, LOCAL_TOOL_NAMES, READ_ONLY_TOOL_NAMES
from application.engineering_session import EngineeringSession
from integrations.mcp.server import create_local_server
from tests.test_communication_parameters import sample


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


def test_bus_motion_mcp_audit_and_rewrite_native_project(tmp_path, sample):
    source, output = tmp_path / "source.gxw", tmp_path / "derived.gxw"
    raw = sample("G2-1.gxw")
    source.write_bytes(raw)

    async def exercise():
        session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
        try:
            async with Client(create_local_server(session)) as client:
                result = await client.call_tool("audit_plc_communication", {
                    "projects": [{"id": "one", "path": str(source)}],
                })
                assert not result.is_error
                config = result.structured_content["data"]["projects"]["one"]["configuration"]
                assert config["ethernet"]["ip"] == "192.168.3.47"
                result = await client.call_tool("rewrite_plc_ethernet", {
                    "path": str(source), "output_path": str(output), "ip": "192.0.2.62",
                    "tcp_port": 50171, "slot": 2,
                })
                assert not result.is_error
                assert result.structured_content["data"]["after"]["listeners"][0]["port"] == 50171
                assert output.is_file() and source.read_bytes() == raw
        finally:
            session.close()

    anyio.run(exercise)
