# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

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
from plc import cam_sampling
from mcp_test_support import isolated_mcp_command, isolated_mcp_environment
from tests.test_communication_parameters import r04_project, sample
from tests.test_gx3_offline import archive
from tests.test_motion_projects import _coordinate, _harmonic, motion_iut, pcw_project, shear_request
from tests.test_pcw_creation import coordinates, design


@pytest.mark.parametrize("compact", [False, True])
def test_motion_project_mcp(tmp_path, compact, synthetic_gx3_access):
    from tests.test_motion_settings import CONFIG, CAM, project

    source, target, copy = [tmp_path / name for name in ("template.pcw", "out.pcw", "copy.pcw")]
    source.write_bytes(project("QD77MS2"))

    async def exercise():
        with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
            options = {"tool_mode": "compact"} if compact else {}
            async with Client(create_local_server(session, **options)) as client:
                if compact:
                    for query, expected in (("PCW 修改定位数据", "configure_motion_project"),
                                            ("多轴插补 圆弧插补", "configure_motion_project"),
                                            ("helical interpolation", "configure_motion_project"),
                                            ("GX3 检查定位数据", "inspect_motion_project")):
                        response = await client.call_tool("gxworks_discover", dict(query=query))
                        assert response.structured_content["data"]["matches"][0]["name"] == expected

                async def invoke(name, **args):
                    if compact:
                        info = (await client.call_tool("gxworks_discover", {"name": name})).structured_content["data"]
                        Draft202012Validator(info["inputSchema"]).validate(args)
                        result = await client.call_tool(info["via"], dict(name=name, arguments=args))
                    else:
                        result = await client.call_tool(name, args)
                    assert not result.is_error, result.structured_content
                    return result.structured_content["data"]

                built = await invoke("create_pcw_project", template_path=str(source), output_path=str(target),
                                     cams=[CAM], motion=CONFIG)
                assert built["motion"]["synchronous_axes"][1]["cam_number"] == 2
                partner = dict(axis=2, address=0, arc_address=500)
                rows = [dict(axis=1, number=2, address=-1350),
                        dict(axis=1, number=4, method="jump", jump_to=5),
                        dict(axis=1, number=5, method="arc_incremental_via", speed=5000,
                             address=1000, arc_address=500, partners=[partner])]
                edited = await invoke("configure_motion_project", path=str(target), output_path=str(copy),
                                      motion=dict(positions=rows))
                assert edited["published"]
                saved = await invoke("inspect_motion_project", path=str(copy), axes=[1],
                                     sections=["positions"], first=2, count=4)
                positions = saved["motion"]["positions"]
                assert positions[0]["address"] == -1350
                assert positions[2]["jump_to"] == 5
                assert positions[3]["partners"] == [partner]

    anyio.run(exercise)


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


async def _run_stdio(tmp_path, exercise, synthetic_gx3=False):
    executable, *args = isolated_mcp_command("--mode", "local", "--workspace", str(tmp_path / "workspace"),
                                             "--state-dir", str(tmp_path / "state"), synthetic_gx3=synthetic_gx3)
    parameters = StdioServerParameters(
        command=executable, args=args, cwd=tmp_path,
        env=isolated_mcp_environment(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
                                     PYTHONIOENCODING="utf-8"),
    )
    receipts = {}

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

                await exercise(invoke)
    (tmp_path / "stdio-receipts.json").write_text(json.dumps(receipts, ensure_ascii=False, indent=2),
                                                 encoding="utf-8")


def _creation_paths(tmp_path, name):
    if name == "create_pcw_project":
        original, suffix = pcw_project(), ".pcw"
    else:
        member = "123456789abcdef0_RD77GF4_202600000000001.iut"
        original, suffix = archive({member: motion_iut("RD77GF4", 4, None)}), ".gx3"
    source = tmp_path / ("blank" + suffix)
    source.write_bytes(original)
    return source, tmp_path / ("generated" + suffix)


@pytest.mark.parametrize("name", ["create_pcw_project", "create_gx3_cam_project"])
def test_create_cam_project_over_stdio(tmp_path, name, synthetic_gx3_access):
    source, output = _creation_paths(tmp_path, name)
    original = source.read_bytes()
    args = dict(template_path=str(source), cams=[design()], axes=[dict(axis=1, speed_limit=200000)])

    async def exercise(invoke):
        preview = await invoke(name, dict(args, output_policy="preview"))
        assert not preview["published"] and preview["cams"][0]["point_count"] == 16
        write = dict(args, output_path=str(output))
        second = dict(coordinates(), motor=dict(master_rpm=60, position_units_per_load_rev=1000,
                                                motor_to_load_ratio=1, max_rpm=1))
        failed = await invoke(name, dict(write, cams=[design(), second]), error=True)
        assert failed["code"] == "CAM_LIMIT_EXCEEDED" and not output.exists()
        assert {v["cam_number"] for v in failed["motion_check"]["violations"]} == {12}
        stopped = design()
        stopped["sampling"]["max_points"] = 5
        error = await invoke(name, dict(write, cams=[stopped], output_policy="draft"), error=True)
        assert error["code"] == "CAM_INFEASIBLE" and not output.exists()
        assert error["cam_number"] == 1 and error["sampling"]["reason"]
        result = await invoke(name, write)
        assert result["published"] and result["axes"][0]["speed_limit_raw"] == 200000
        inspected = await invoke("diagnose_cam_curve", dict(path=str(output)))
        assert inspected["point_count"] == 16 and inspected["cam"]["stroke"] == 300
        duplicate = await invoke(name, write, error=True)
        assert duplicate["code"] == "OUTPUT_EXISTS" and source.read_bytes() == original

    anyio.run(_run_stdio, tmp_path, exercise, name == "create_gx3_cam_project")


@pytest.mark.parametrize("name,queries", [
    ("create_pcw_project", ("空白模板生成PCW多凸轮", "PCW 生成电子凸轮", "PCW 新規作成 複数カム", "create PCW from blank template")),
    ("create_gx3_cam_project", ("GX3 RD77GF4 追加凸轮", "GX3 生成电子凸轮", "GX3 カム新規 複数カム", "create GX3 multiple cams")),
])
def test_compact_create_cam_project(tmp_path, name, queries, synthetic_gx3_access):
    source, output = _creation_paths(tmp_path, name)

    async def exercise():
        with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
            async with Client(create_local_server(session, tool_mode="compact")) as client:
                for query in queries:
                    reply = await client.call_tool("gxworks_discover", dict(query=query))
                    match = reply.structured_content["data"]["matches"][0]
                    assert match["name"] == name and match["via"] == "gxworks_apply"
                entry = await client.call_tool("gxworks_discover", dict(name=name))
                validate = Draft202012Validator(entry.structured_content["data"]["inputSchema"])
                args = dict(template_path=str(source), output_path=str(output), cams=[coordinates(1), coordinates()])
                validate.validate(args)
                limit = 16384 if name == "create_pcw_project" else 65535
                assert validate.is_valid(dict(args, cams=[dict(coordinates(), point_count=limit)]))
                assert not validate.is_valid(dict(args, cams=[dict(coordinates(), point_count=limit + 1)]))
                assert not validate.is_valid(dict(args, cams=[dict(coordinates(), csv_path="x.csv")]))
                assert not validate.is_valid(dict(args, axes=[dict(axis=1)]))
                response = await client.call_tool("gxworks_apply", dict(name=name, arguments=args))
                assert not response.is_error, response.structured_content
                assert response.structured_content["data"]["published"] and output.is_file()
                assert session.project_id is None

    anyio.run(exercise)


def test_cam_limits_and_constrained_export_over_stdio(tmp_path):
    args, sampling = shear_request(tmp_path / "source.pcw")
    output = tmp_path / "selected.pcw"

    async def exercise(invoke):
        preview = await invoke("adjust_cam_curve", dict(args, output_policy="preview", point_count=64))
        assert not preview["published"] and preview["motion_check"]["status"] == "failed"
        write = dict(args, output_path=str(output))
        blocked = await invoke("adjust_cam_curve", dict(write, point_count=64), error=True)
        assert blocked["code"] == "CAM_LIMIT_EXCEEDED" and blocked["motion_check"] == preview["motion_check"]
        missing = await invoke("adjust_cam_curve", dict(path=args["path"], output_path=str(output),
                                                        output_policy="checked"), error=True)
        assert missing["code"] == "CAM_LIMITS_REQUIRED"
        for update, code in ((dict(divisions=8), "CAM_GRID_EXHAUSTED"), (dict(max_points=5), "CAM_INFEASIBLE"),
                             (dict(budget={"max_candidates": 8}), "CAM_BUDGET_EXHAUSTED")):
            error = await invoke("adjust_cam_curve", dict(write, sampling=dict(sampling, **update)), error=True)
            assert error["code"] == code and not error["published"] and not output.exists()
        smooth = await invoke("adjust_cam_curve", dict(args, output_policy="preview",
                                                       sampling=dict(sampling, objective="min_velocity_jump")))
        assert smooth["sampling"]["objective"] == "min_velocity_jump" and smooth["sampling"]["divisions"] == 64
        assert smooth["point_count"] == 32 and not output.exists()
        result = await invoke("adjust_cam_curve", dict(write, sampling=sampling))
        assert result["point_count"] == 20 and result["published"] and output.is_file()
        assert result["sampled_dynamics"]["max_velocity_jump"] > smooth["sampled_dynamics"]["max_velocity_jump"]
        assert result["motion_check"]["status"] == "passed"

    anyio.run(_run_stdio, tmp_path, exercise)


def test_compact_cam_discovery_and_execution(tmp_path, synthetic_gx3_access):
    args, sampling = shear_request(tmp_path / "source.gx3")
    output = tmp_path / "optimized.gx3"

    async def exercise():
        with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
            async with Client(create_local_server(session, tool_mode="compact")) as client:
                for query in ("GX2 电子凸轮约束采样", "GX3 RD77GF4 修改凸轮", "GX3 電子カム 制約付きサンプリング",
                              "flying shear constrained sampling"):
                    reply = await client.call_tool("gxworks_discover", dict(query=query))
                    top = reply.structured_content["data"]["matches"][0]
                    assert top["name"] == "adjust_cam_curve" and top["via"] == "gxworks_apply"
                entry = await client.call_tool("gxworks_discover", {"name": "adjust_cam_curve"})
                schema = entry.structured_content["data"]["inputSchema"]
                arguments = dict(args, output_policy="preview", sampling=sampling)
                Draft202012Validator(schema).validate(arguments)
                call = dict(name="adjust_cam_curve", arguments=arguments)
                preview = await client.call_tool("gxworks_apply", call)
                data = preview.structured_content["data"]
                assert data["point_count"] == 20 and not data["published"]
                arguments.update(output_path=str(output), output_policy="checked")
                checked = await client.call_tool("gxworks_apply", call)
                assert checked.structured_content["data"]["published"] and output.is_file()
                assert checked.structured_content["data"]["motion_check"] == data["motion_check"]

    anyio.run(exercise)


@pytest.mark.parametrize("operation,model", [
    ("adjust_cam_curve", None),
    ("create_pcw_project", None),
    ("create_gx3_cam_project", None),
    ("configure_motion_project", "QD77MS2"),
    ("configure_motion_project", "RD77GF4"),
])
def test_cancelled_mcp_cam_call_releases_slot_after_worker_stops(tmp_path, monkeypatch, operation, model,
                                                               synthetic_gx3_access):
    from application import bus_motion
    from tests.test_motion_settings import project

    owner, method = cam_sampling._Search, "check"
    if operation == "configure_motion_project":
        suffix = ".gx3" if model == "RD77GF4" else ".pcw"
        source, output = [tmp_path / (name + suffix) for name in ("input", "output")]
        source.write_bytes(project(model))
        args = dict(path=str(source), motion=dict(axis_parameters=[dict(axis=1, acceleration_ms=310)]))
        owner, method = bus_motion, "_settings_report"
    elif operation == "adjust_cam_curve":
        args, sampling = shear_request(tmp_path / "source.csv")
        args["sampling"] = sampling
        output = tmp_path / "output.csv"
    else:
        blank, output = _creation_paths(tmp_path, operation)
        args = dict(template_path=str(blank), cams=[design()])
    request = dict(name=operation, arguments=dict(args, output_path=str(output)))

    async def exercise():
        started, stopped = anyio.Event(), anyio.Event()
        check = getattr(owner, method)
        with EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state") as session:
            def wait_for_cancel(*args, **kwargs):
                anyio.from_thread.run_sync(started.set)
                if session.cam_cancelled.wait(3):
                    anyio.from_thread.run_sync(stopped.set)
                return check(*args, **kwargs)

            async with Client(create_local_server(session, tool_mode="compact")) as client:
                with anyio.fail_after(6), monkeypatch.context() as patch:
                    patch.setattr(owner, method, wait_for_cancel)
                    async with anyio.create_task_group() as group:
                        group.start_soon(client.call_tool, "gxworks_apply", request)
                        await started.wait()
                        group.cancel_scope.cancel()
                    await stopped.wait()
                assert not output.exists()
                retry = await client.call_tool("gxworks_apply", request)
                assert not retry.is_error and retry.structured_content["data"]["published"] and output.exists()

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

    async def exercise(invoke):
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

    anyio.run(_run_stdio, tmp_path, exercise)
    assert output.is_file() and adjusted.is_file()
    assert all(path.read_bytes() == original for path, original in inputs.items())


def test_rd77_copies_over_real_stdio(tmp_path, synthetic_gx3_access):
    member = "123456789abcdef0_RD77GF4_202600000000001.iut"
    motion = motion_iut("RD77GF4", 4, _coordinate() + bytes(1693), axis_unit=0)
    cases = [
        ("adjust_cam_curve", archive({member: motion}), dict(point_count=256, module_member=member),
         dict(cam_number=4)),
        ("rewrite_gx3_axis_parameters", archive({member: motion}), dict(axis=1, speed_limit=123000),
         dict(axis=1)),
    ]

    async def exercise(invoke):
        for tool, raw, changes, invalid in cases:
            source, output = tmp_path / (tool + ".gx3"), tmp_path / (tool + "-copy.gx3")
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

    anyio.run(_run_stdio, tmp_path, exercise, True)
