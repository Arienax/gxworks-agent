# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Process examples as delivered to the two ST authoring contracts."""
import json

import pytest

from application.st_examples import gx2_process_context, process_examples


PROCESSES = [
    ("采集八路湿度并统计达标数量", "channel_stats"),
    ("送货时选可用且排队最短的卸货点", "least_load"),
    ("每台机连续三次检测到来料才确认", "channel_streak"),
    ("找指定区域中第一个空闲库位", "first_slot"),
    ("两条线各自保持上次检测状态", "independent_fb"),
    ("给定值需要限幅", "pure_function"),
    ("到位持续 3 秒后完成", "timed_step"),
    ("把托盘的 3 行 5 列转为坐标", "grid"),
    ("记录最近十次检验值", "sample_history"),
    ("八路液位开关报警锁存，统计数量并找首个报警", "alarm_bank"),
    ("三台风机轮换运行，故障跳过，正常运行保持", "duty_rotation"),
    ("任务按先进先出排列，队满要拒绝，同一个任务不能重复入队", "task_fifo"),
    ("按请求优先级分配工位，工作中禁止抢占", "task_priority"),
    ("自动步序要等工件到位，超时进入故障步", "auto_sequence"),
    ("手自动模式切换后需要重新给出运行请求", "mode_transfer"),
    ("气缸伸出和缩回均需检查反馈并区分超时", "cylinder"),
    ("相邻输送段交接，下游允许后送出，有料应答", "handoff"),
    ("配方切换时检查参数范围，执行中禁止改写", "recipe"),
    ("多段温控，禁用的保温段要跳过，执行完自动循环", "profile"),
    ("把 4～20 mA 换算成压力，滤波后加回差报警", "analog"),
    ("换批时封存件数，对完工信号计数并防止溢出", "batch"),
    ("用位掩码筛选报警字，将运行和报警合成状态字", "status_word"),
    ("保存最近四次读数，计算滑动平均", "ring_mean"),
    ("剔除孤立尖峰，用五点中值滤波", "median_sort"),
    ("货架按行列存取，仓位编号和坐标互换", "rack_map"),
    ("嵌套结构体保存设备参数，校验后整体复制并传给检测块", "device_struct"),
    ("两个工位共享库存，需要多层 FB 调用和 VAR_IN_OUT 回写", "shared_fb"),
    ("通信握手检查应答序号，超时重发两次", "link_retry"),
    ("高低字节打包，收到数据后解包", "word_codec"),
    ("毛重和皮重的浮点运算，转换显示值时注意精度和溢出", "real_scale"),
    ("大数组分扫描处理，完成时发布统计", "chunk_scan"),
]

# The GX2 registry may not have a reviewed call form for these CPU/function pairs.
GX2_UNVERIFIED_CALLS = {
    "ring_mean": {"INT_TO_DINT", "DINT_TO_INT"},
    "word_codec": {"SHL", "SHR", "INT_TO_WORD", "WORD_TO_INT"},
    "fixed_scale": {"INT_TO_DINT", "DINT_TO_INT"},
    "real_scale": {"INT_TO_REAL", "REAL_TO_INT"},
}


@pytest.mark.parametrize("requirement, key", PROCESSES)
def test_process_snippets_fit_both_authoring_interfaces(requirement, key):
    from application.gx3_authoring import GX3Authoring
    from gxworks2.st_asc import plan_asc
    from plc.st_candidate import prepare_source_candidate

    gx3, = process_examples(requirement, gx3=True)
    assert gx3["id"] == key and "PROGRAM " not in gx3["example"]["st_text"]
    for cpu in ("FX1N", "L02"):
        gx2, = process_examples(requirement, plc_model=cpu)
        expected = "fixed_scale" if key == "real_scale" and cpu == "FX1N" else key
        assert gx2["id"] == expected
        code = gx2["example"]["st_text"]
        assert "PROGRAM ExampleMain" in code
        candidate, checked = prepare_source_candidate(code, [], plc_model=cpu)
        for finding in checked["findings"]:
            assert (finding["code"], finding["severity"]) == ("ST_CALL_COVERAGE", "unverified"), finding
            call = code[finding["offset"]:].split("(", 1)[0]
            assert call in GX2_UNVERIFIED_CALLS.get(expected, ()), finding
        assert plan_asc(candidate, cpu).program == "ExampleMain"
    for cpu in ("FX5U", "R04CPU"):
        check = GX3Authoring(None).validate_gx3_st(plc_model=cpu, **gx3["example"])
        assert check["status"] == "passed" and not check["diagnostics"], check


def test_matching_respects_trigger_and_selection_semantics():
    assert not process_examples("启动按钮控制一台风机，停止优先。")
    assert not gx2_process_context("三秒后切换指示灯颜色，记录累计次数")
    assert not process_examples("统计单台设备每天的启动次数")
    assert not process_examples("第一个扫描周期清零，按钮连续两个扫描周期有效时计数")
    paired = process_examples("两条线独立控制，连续采样两次确认到料")
    assert [x["id"] for x in paired] == ["independent_fb", "channel_streak"]
    first, = process_examples("分配首个空位")
    best, = process_examples("分配负载最低的设备，按负载均衡选择")
    assert "EXIT;" in first["example"]["st_text"] and "EXIT;" not in best["example"]["st_text"]
    delay, = process_examples("单路就位延时确认", gx3=True)
    assert "FOR " not in delay["example"]["st_text"] and "tonSettle.Q" in delay["example"]["st_text"]
    assert "TON" not in process_examples("单路就位延时确认")[0]["example"]["st_text"]
    chosen = gx2_process_context("增加工位计数和超时", {"summary": "多路连续采样，统计总数"})
    assert [x["id"] for x in chosen["st_examples"]] == ["channel_streak", "channel_stats"]
    assert "OF BOOL" not in chosen["st_examples"][0]["example"]["st_text"]


@pytest.mark.parametrize("request_text, expected", [
    ("从报警字逐位拆分，四路报警分别锁存并记录首个报警", ["status_word", "alarm_bank"]),
    ("环形缓冲区存采样值，既做移动平均也做排序取中位数", ["ring_mean", "median_sort"]),
    ("二维数组管理仓位，数据量较大要分多次扫描", ["chunk_scan", "rack_map"]),
    ("设备参数传递给公共功能模块，用 VAR_IN_OUT 回写", ["device_struct", "shared_fb"]),
    ("通讯握手超时重试，数据打包与解包", ["link_retry", "word_codec"]),
    ("模拟量按满量程换算，精度和溢出需要处理", ["real_scale", "analog"]),
    ("任务按优先级排序，工位忙时不抢占", ["task_priority"]),
    ("物料打包后与下游交接，允许后放行", ["handoff"]),
    ("首个扫描周期启动计数，完成亮灯", []),
    ("A rolling average followed by a median filter", ["ring_mean", "median_sort"]),
    ("大数组分扫描读状态字，另有超时重试和配方", ["chunk_scan", "status_word"]),
    ("任务队列按优先级抢占，队满报警", ["task_fifo", "task_priority"]),
    ("按到站顺序处理，先处理最早的货单，每批统计件数", ["task_fifo", "batch"]),
    ("按登记先后领取物料，封存本批数量", ["task_fifo", "batch"]),
    ("生产数据统计，记录本班合格件数", ["batch"]),
    ("多段保温曲线按配方运行，切换时检查范围", ["profile", "recipe"]),
    ("按配方设置三段目标温度，各段分别保温", ["profile", "recipe"]),
    ("三段输送带与下游交接物料", ["handoff"]),
    ("气缸手动和自动切换，双反馈诊断", ["cylinder", "mode_transfer"]),
    ("四个工位连续超限要锁存报警，统计当前报警总数", ["alarm_bank", "channel_streak"]),
    ("三台轮选，在可用设备中选小时数最少的", ["duty_rotation", "least_load"]),
    ("八路模拟量采集并统计峰值", ["analog", "channel_stats"]),
    ("多台设备选排队最短的队列", ["least_load"]),
    ("轮换风机，故障跳过，报警复位", ["duty_rotation"]),
    ("输送带堵料延时报警，要求手动复位", ["timed_step"]),
    ("三秒延时熄灯", ["timed_step"]),
    ("两个风机故障时切换到备用机", ["duty_rotation"]),
    ("对单台设备就地启动，停止优先", []),
])
def test_combined_processes_prefer_the_requested_operation(request_text, expected):
    for gx3 in (False, True):
        rows = process_examples(request_text, gx3=gx3)
        assert [row["id"] for row in rows] == expected


@pytest.mark.parametrize("text, expected", [
    ("八个工位轮流申请共用机械手，保持请求的继续等候，撤销则取消", ["port_requests", "port_grant"]),
    ("工位 1 至 8 轮换，未获供给的申请等待到取消", ["port_requests", "port_grant"]),
    ("Station requests remain pending. Dispatch stations round-robin.", ["port_requests", "port_grant"]),
    ("三台泵轮换，运行保持，故障跳过", ["duty_rotation"]),
    ("三个工位轮流申请，未获准需重新请求，不保留等待", ["duty_rotation"]),
    ("三台包装机分别锁存报警，独立复位", ["unit_bank"]),
    ("多台气缸各自计时，独立监视伸出缩回", ["unit_bank", "cylinder"]),
    ("十台设备共用一个功能块，每台有独立限值和复位", ["unit_bank"]),
    ("四台搅拌机共用一个 FB，各自保存运行状态", ["unit_bank"]),
    ("温度开关持续 3 秒后对设备发出报警，复位时重新计时", ["timed_step"]),
    ("两个工位共享库存，公共功能块通过 VAR_IN_OUT 回写", ["shared_fb"]),
    ("Several motors with a shared function block and independent resets", ["unit_bank"]),
    ("八台机组每台记录运行状态、故障码、累计工时，统计可用数量", ["device_table"]),
    ("从结构体数组查找第一个空位", ["first_slot"]),
    ("两套三段配方，各段目标温度、时长独立，结束即停机", ["phase_snapshot", "phase_run"]),
    ("三组配方多段保压，逐段设定目标和保持时间，不自动循环", ["phase_snapshot", "phase_run"]),
    ("Multi-stage recipe with target setpoint and hold time per stage", ["phase_snapshot", "phase_run"]),
    ("两套三段配方，各段目标温度、时长独立，结束后循环运行", ["profile", "recipe"]),
    ("三台风机共用一个运行请求，保持当前运行设备，故障时轮换", ["duty_rotation"]),
    ("队列可容纳二十件产品，按先到先出安排，换批计数", ["task_fifo", "batch"]),
    ("单台送料机运行保持，释放请求即停", []),
])
def test_match_equipment_and_stage_behavior(text, expected):
    for gx3 in (False, True):
        assert [row["id"] for row in process_examples(text, gx3=gx3)] == expected


@pytest.mark.parametrize("text, expected", [
    ("三个申请口轮流服务，请求须保持，取消时撤销", ["port_requests", "port_grant"]),
    ("多段配方分别填写目标值和保持时间，到末尾自动停止", ["phase_snapshot", "phase_run"]),
    ("每台设备各自锁存超限，独立复位", ["unit_bank"]),
    ("用结构体数组汇总设备工时和故障码", ["device_table"]),
])
def test_composed_programs_preflight_individually_and_with_shared_declarations(text, expected):
    from dataclasses import replace

    from application.gx3_authoring import GX3Authoring
    from application.st_examples import _select
    from gxworks2.st_asc import plan_asc
    from plc.st_candidate import prepare_source_candidate

    parts = list(_select(text, gx3=False))
    assert [ex.key for ex in parts] == expected
    samples = list(parts)
    if len(parts) == 2:
        first, second = parts
        assert first.gx2_definitions.startswith(second.gx2_definitions)
        assert first.gx3_structs == second.gx3_structs
        variables = tuple(dict.fromkeys(first.variables + second.variables))
        assert len(dict(variables)) == len(variables)
        samples.append(replace(first, variables=variables, body=first.body + "\n" + second.body,
                               gx3_body=first.gx3()["st_text"] + "\n" + second.gx3()["st_text"]))
    for sample in samples:
        for cpu in ("L02", "FX1N"):
            candidate, check = prepare_source_candidate(sample.gx2()["st_text"], plc_model=cpu)
            assert check["status"] == "passed" and not check["findings"]
            assert plan_asc(candidate, cpu).program == "ExampleMain"
        for cpu in ("FX5U", "R04CPU"):
            check = GX3Authoring(None).validate_gx3_st(plc_model=cpu, **sample.gx3())
            assert check["status"] == "passed" and not check["diagnostics"], check


def test_fresh_example_declarations_for_each_request():
    example, = process_examples("自定义函数限幅", gx3=True)
    example["example"]["new_pous"][0]["local_labels"].clear()
    fresh, = process_examples("自定义函数限幅", gx3=True)
    assert len(fresh["example"]["new_pous"][0]["local_labels"]) == 2
    recipe, = process_examples("启用配方", gx3=True)
    recipe["example"]["structs"][0]["fields"].clear()
    fresh, = process_examples("启用配方", gx3=True)
    assert len(fresh["example"]["structs"][0]["fields"]) == 2
    blocks, = process_examples("公共功能块", gx3=True)
    blocks["example"]["new_pous"][1]["local_labels"].clear()
    fresh, = process_examples("公共功能块", gx3=True)
    assert any(d.get("class") == "VAR_IN_OUT" for d in fresh["example"]["new_pous"][1]["local_labels"])


def test_advanced_examples_respect_native_label_types():
    gx2, = process_examples("嵌套结构体传参", plc_model="L02")
    gx3, = process_examples("嵌套结构体传参", gx3=True)
    assert "stBand" not in gx2["example"]["st_text"] and "stRunning := stEdit;" in gx2["example"]["st_text"]
    assert [s["name"] for s in gx3["example"]["structs"]] == ["T_Band", "T_Device"]
    assert "stEdit.stBand.iMinValue" in gx3["example"]["st_text"]
    for cpu in ("FX1N", "FX1NC", "FX1N/FX1NC", "FX1S"):
        scale, = process_examples("浮点换算", plc_model=cpu)
        code = scale["example"]["st_text"]
        assert "INT_TO_DINT(10000)" in code and "REAL" not in code and "DINT#" not in code
    assert "INT_TO_REAL" in process_examples("浮点换算", plc_model="L02")[0]["example"]["st_text"]


@pytest.mark.parametrize("cpu, requirement, keys", [
    ("L02", "三台风机轮换，在可用设备中优先选择累计时间最少的", ["duty_rotation", "least_load"]),
    ("L02", "使用嵌套结构体传递上下限，多层 FB 调用", ["device_struct", "shared_fb"]),
    ("L02", "四个工位请求共用小车，轮流分配，等待时允许撤销", ["port_requests", "port_grant"]),
    ("FX1N", "多段配方按段号设置目标值和时长，执行一次", ["phase_snapshot", "phase_run"]),
    ("FX1N", "毛重、皮重按浮点精度换算百分比，防止溢出", ["fixed_scale"]),
    ("L02", "毛重、皮重按浮点精度换算百分比，防止溢出", ["real_scale"]),
])
def test_gx2_web_and_mcp_new_st_receive_the_same_examples(tmp_path, cpu, requirement, keys):
    from application.engineering_session import EngineeringSession
    from application.generation_context import build_generation_instructions
    from application.read_delivery import assemble_read_pages
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    with EngineeringSession(tmp_path / "ws", state_dir=tmp_path / "state") as session:
        adapter = LocalMCPToolAdapter(session)
        created = adapter.call_tool("create_project", dict(name="Sorting", plc_model=cpu, target_mode="st",
                                                           generation_mode="direct"), "new")
        assert not created.is_error
        reply = adapter.call_tool("get_generation_context", {"user_requirement": requirement}, "get")
        pages = []
        while True:
            assert not reply.is_error, reply.content[0].text
            pages.append(json.loads(reply.content[0].text))
            follow = pages[-1]["data"]["delivery"]["next"]
            if not follow:
                break
            reply = adapter.call_tool(follow["tool"], follow["arguments"], f"page-{len(pages)}")
        doc = assemble_read_pages(pages)
        shown = doc["generation_input"]["st_examples"]
        assert [item["id"] for item in shown] == keys
        assert doc["target_mode"] == "st" and "operation=generate" in doc["generation_instructions"]
    web = build_generation_instructions(requirement, plc_model=cpu, target_mode="st")
    packet = json.loads(web.wire_packet["messages"][1]["content"])
    assert [item["id"] for item in packet["st_examples"]] == [item["id"] for item in shown]
    assert packet["example_guidance"] == doc["generation_input"]["example_guidance"]
    if "port_requests" in keys:
        assert "结构体数组" in packet["example_guidance"] and "FUNCTION_BLOCK" in packet["example_guidance"]
    for item, original in zip(packet["st_examples"], shown):
        assert item["example"] == {"st_code": original["example"]["st_text"]}
    edit = build_generation_instructions(requirement, plc_model=cpu, target_mode="st", is_edit_mode=True)
    assert "st_examples" not in json.dumps(edit.wire_packet)
