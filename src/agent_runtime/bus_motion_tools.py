# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Local MCP contracts for offline communication files and electronic cams."""
from .tool_errors import ToolPreconditionError
from .tool_policy import BUS_MOTION_TOOLS, CAM_OUTPUT_TOOLS


def _adjustment_result(result):
    status = result["motion_check"]["status"]
    if result["published"] or (result["output_policy"] == "preview"
                               and status in ("passed", "failed", "not_checked")):
        return result
    code, message = {
        "failed": ("CAM_LIMIT_EXCEEDED", "离线运动检查未通过，查看 motion_check.violations。"),
        "not_checked": ("CAM_LIMITS_REQUIRED", "checked 需要至少一项电机或采样限值。"),
        "infeasible": ("CAM_INFEASIBLE", "当前设计、锚点和点数约束下无可行解。"),
        "grid_exhausted": ("CAM_GRID_EXHAUSTED", "当前候选网格未找到解，可增加 divisions。"),
        "budget_exhausted": ("CAM_BUDGET_EXHAUSTED", "搜索触及资源上限，查看 sampling.reason。"),
        "cancelled": ("CAM_CANCELLED", "凸轮计算已取消。"),
    }[status]
    details = {key: result[key] for key in ("output_policy", "published", "output_path", "validation",
                                            "point_count", "motion_check")}
    if "cams" in result:
        failed = next((item for item in result["cams"] if item["motion_check"]["status"] == status), None)
        if failed:
            details.update(cam_number=failed["cam_number"], sampling=failed["sampling"])
        if status == "not_checked":
            message = "checked 要求每张凸轮都提供限值，查看 motion_check.unchecked_cams。"
    else:
        details["sampling"] = result["sampling"]
    raise ToolPreconditionError(code, message + " 未写文件。", details=details)


def _object(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _array(item, limit):
    return {"type": "array", "items": item, "maxItems": limit}


def _motion_schema(path, axis_count, *, full=False):
    from plc.motion_fields import AXIS, CLUTCH, COMMAND, ENCODER, OUTPUT, QD_MARK, RD_MARK, RESOLUTION, SERVO
    from plc.motion_positioning import COMMAND_METHODS, METHODS, PATTERNS, STARTS

    def num(low, high):
        return {"type": "integer", "minimum": low, "maximum": high}

    def enum(mapping):
        return {"type": "string", "enum": list(mapping)}

    def rows(props, maximum, required=("axis",)):
        item = _object(props, required) if full else {"type": "object", "required": list(required)}
        return {**_array(item, maximum), "minItems": 1}

    def fields(mapping):
        return {key: field.schema() for key, field in mapping.items()}

    axis = num(1, axis_count)
    position = num(1, 600)
    signed = num(-2147483648, 2147483647)
    flag = {"type": "boolean"}
    u16 = num(0, 65535)
    step = _object({"position": position, "start": enum(STARTS), "parameter": num(0, 255), "more": flag},
                   ("position",))
    condition = _object({"number": num(1, 10), "target": num(1, 4), "operator": num(1, 8),
                         "address": num(0, 4194303), "p1": signed, "p2": signed},
                        ("number", "target", "operator", "p1"))
    pair = _object({"axis": axis, "position": position}, ("axis", "position"))
    simultaneous = _object({"number": num(1, 10), "simultaneous": {**_array(pair, 3), "minItems": 1}},
                           ("number", "simultaneous"))
    clear_condition = _object({"number": num(1, 10), "clear": {"const": True}}, ("number", "clear"))
    sync = fields({**OUTPUT, **CLUTCH})
    for key in ("main_axis", "secondary_axis", "auxiliary_axis"):
        sync[key]["enum"] = [*range(axis_count + 1), *range(201, 209), *range(801, 805)]
        sync[key]["description"] += "，伺服轴号，801–804 为编码器，201–208 为 QD77MS 指令生成轴。"
    position_fields = {"pattern": enum(PATTERNS), "acceleration": num(0, 3), "deceleration": num(0, 3),
                       "speed": num(1, 2147483647), "address": signed, "dwell_ms": u16, "m_code": u16,
                       "clear": {"const": True}}
    partner = _object({"axis": axis, "address": signed, "arc_address": signed, "speed": num(1, 2147483647),
                       "pitches": num(0, 999)}, ("axis",))
    controls = {
        "partners": {**_array(partner, 3), "description": "同号插补轴，按顺序传轴号和坐标。速度控制传 speed，"
                     "圆弧传 address、arc_address，螺旋的直线轴传 address、pitches。[] 解除插补。"},
        "arc_address": signed, "condition": num(0, 10), "jump_to": position, "repetitions": num(1, 65535),
        "m_code_timing": num(0, 2), "degree_direction": num(0, 3),
        "interpolation_speed": {**num(0, 2), "description": "RD Da.29，0 沿用 Pr.20，1 合成，2 基准轴。"},
    }
    props = {
        "system_path": {**path, "description": "同型号原生工程的整组驱动配置。会替换目标模块全部轴的驱动设置。"},
        "system_member": path,
        "amplifiers": rows({"axis": axis, "virtual": flag}, axis_count, ("axis", "virtual")),
        "marks": rows({"number": num(1, 16), "clear": {"const": True}, **fields({**RD_MARK, **QD_MARK}),
                       "buffer_address": RD_MARK["buffer_address"].schema()}, 16, ("number",)),
        "axis_parameters": rows({"axis": axis, **fields(AXIS)}, axis_count),
        "servo_inputs": rows({"axis": axis, **fields(SERVO)}, axis_count),
        "encoder_inputs": rows({"axis": num(1, 4), **fields(ENCODER), "resolution": RESOLUTION.schema()}, 4),
        "command_axes": rows({"axis": num(1, 8), **fields(COMMAND)}, 8),
        "command_positions": rows({"axis": num(1, 8), "number": num(1, 100), **position_fields,
                                   "method": enum(COMMAND_METHODS)}, 800, ("axis", "number")),
        "synchronous_axes": rows({"axis": axis, **sync}, axis_count),
        "positions": rows({"axis": axis, "number": position, "method": enum(METHODS), **position_fields,
                           "speed": {"oneOf": [num(1, 2147483647), num(-1, -1)],
                                     "description": "正整数，连续定位时 -1 沿用上一段速度。"}, **controls},
                          600 * axis_count, ("axis", "number")),
        "blocks": rows({"axis": axis, "number": num(0, 4), "steps": _array({"oneOf": [position, step]}, 50),
                        "conditions": _array({"oneOf": [condition, simultaneous, clear_condition]}, 10)},
                       5 * axis_count, ("axis", "number")),
    }
    if not full and axis_count == 4:  # RD77GF4 creation
        for key in ("amplifiers", "command_axes", "command_positions"):
            del props[key]
    return {**_object(props), "minProperties": 1,
            "description": "原始整数单位。轴和定位从 1 起，块从 0 起。synchronous_axes 用 axis、main_axis、cam_number 绑定。"
                           "完整字段见 configure_motion_project 的 motion。"}


def register_bus_motion_tools(registry):
    from agent_runtime.plc_tools import ToolDefinition
    from application import bus_motion
    from application.cam_adjustment import LIMIT_NAMES
    from plc.cam_sampling import SearchBudget
    from plc.iut import QD77_LAYOUT, RD77_LAYOUT
    from plc.motion_settings import READ_SECTIONS

    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    label = {"type": "string", "minLength": 1, "maxLength": 128}
    flag = {"type": "boolean"}
    integer = {"type": "integer", "minimum": 0, "maximum": 2147483647}
    window = _object({"network": label, "channel": label, "device": label,
                      "start": integer, "count": {**integer, "minimum": 1}},
                     ("network", "channel", "device", "start", "count"))
    project = _object({
        "id": label, "path": path, "ethernet_domain": label,
        "station_domains": {"type": "object", "additionalProperties": label, "maxProperties": 32},
        "bus_windows": _array(window, 128),
    }, ("id", "path"))
    sync = _object({**dict.fromkeys(("first", "last"), integer), "ratio": {"type": "number"}},
                   ("first", "last", "ratio"))
    motor_keys = ("master_rpm", "position_units_per_load_rev", "motor_to_load_ratio")
    motor = _object(dict.fromkeys((*motor_keys, "max_rpm", "max_accel_rpm_s",
                                   "max_decel_rpm_s", "max_jerk_rpm_s2"),
                                  {"type": "number", "minimum": 1e-12, "maximum": 1e12}), motor_keys)
    cam_number = {"type": "integer", "minimum": 1, "maximum": 65535}
    sampling = _object({
        "strategy": {"enum": ["fixed", "constrained"], "type": "string"},
        "objective": {"type": "string", "enum": ["min_points", "min_velocity_jump"], "default": "min_points",
                      "description": "约束采样默认最少点数。min_velocity_jump 优先压低全周期最大转速跳变，同值时取最少点。"},
        "divisions": {"type": "integer", "minimum": 1,
                      "description": "每个自由区间的候选分段数。默认 32，平滑优先时按 max_points 取值，默认范围 32 至 256。"},
        "budget": _object({key: {"type": "integer", "minimum": 1, "maximum": limit}
                           for key, limit in vars(SearchBudget()).items()}),
        **{key: {"type": "number", "minimum": 0, "description": unit} for key, unit in zip(
            LIMIT_NAMES, ("位置计数", "rpm", "rpm", "rpm/s", "rpm/s²"))},
    })
    sampling["oneOf"] = [
        {"properties": {"strategy": {"enum": ["fixed"]}},
         "not": {"anyOf": [{"required": [key]} for key in ("max_points", "objective", "divisions", "budget")]}},
        {"properties": {"strategy": {"enum": ["constrained"]}}, "required": ["strategy", "max_points", *LIMIT_NAMES]},
    ]
    output = {"path": path, "output_path": path}
    axis_fields = dict.fromkeys(("pulses_per_revolution", "travel_per_revolution", "speed_limit"),
                                {**integer, "minimum": 1})
    cam = {"path": path, "motor": motor, "sync": _array(sync, 128),
           "cycle_advance": {"type": "integer", "minimum": -4294967295, "maximum": 4294967295},
           "include_svg": flag}
    publication = {"output_path": path, "output_policy": {"type": "string", "enum": ["preview", "checked", "draft"]}}
    def sampling_fields(layout):
        count = {"type": "integer", "minimum": 2, "maximum": layout.point_limit}
        options = {**sampling, "properties": {**sampling["properties"], "max_points": count}}
        return {"sampling": options, "point_count": count,
                "subdivisions": {"type": "integer", "minimum": 2, "maximum": 256}}

    pulse = {**integer, "minimum": 1}
    coordinate = _object({"master": integer, "position": {**integer, "minimum": -2147483648}}, ("master", "position"))

    def creation_fields(layout, axis_count):
        new_cam = _object({
            "cam_number": {**cam_number, "maximum": layout.number_limit},
            "points": {**_array(coordinate, layout.point_limit), "minItems": 2},
            "csv_path": path, "cycle_length": pulse, "stroke": pulse,
            "motor": motor, "sync": cam["sync"], "cycle_advance": cam["cycle_advance"], **sampling_fields(layout),
        }, ("cam_number",))
        new_cam["oneOf"] = [{"required": ["points"]}, {"required": ["csv_path"]}]
        axis_edit = _object({**axis_fields, "axis": {**pulse, "maximum": axis_count}}, ("axis",))
        axis_edit["anyOf"] = [{"required": [name]} for name in axis_fields]
        return {"template_path": path, **publication, "append": {**flag, "default": False},
                "cams": {**_array(new_cam, layout.number_limit), "minItems": 1},
                "axes": _array(axis_edit, axis_count), "motion": _motion_schema(path, axis_count)}

    create_help = (
        "每表提供唯一 cam_number 和整数 pulse 坐标 points 或同号 101 型 csv_path。默认保留坐标，"
        "指定 point_count、subdivisions 或 sampling 才采样。已有表时显式 append=true 追加新编号。"
        "可选 motion 同步配置系统、参数、定位、块和同步控制。preview 不写文件，给限值时默认 checked 要求新增表全部通过，否则默认 draft。仅写新路径。")
    definitions = (
        (bus_motion.inspect_motion_project,
         "读取 QD77MS PCW、RD77GF4 GX3 的系统、标记检测、轴、定位、块启动、同步参数和凸轮清单。"
         '只查凸轮清单用 sections=["cams"]。按 motion.cams[].cam_number 选表，再用同一 path 和 cam_number 调用 diagnose_cam_curve。'
         "plc_interface 返回模块相对地址和已配启动号，findings 检查模块引用。axes 筛轴，sections 筛节点，"
         "first 和 count 分页读取非空定位行，默认 1 到 50。",
         {"path": path, "module_member": path, "sections": _array({"type": "string", "enum": list(READ_SECTIONS)}, len(READ_SECTIONS)),
          "axes": _array({**pulse, "maximum": 16}, 16), "first": {**pulse, "maximum": 600},
          "count": {**pulse, "maximum": 600}}, ("path",)),
        (bus_motion.configure_motion_project,
         "编辑 PCW 或 GX3 中已有运动模块。用 motion 设置标记检测、伺服、回原点、定位、块启动、编码器和同步轴。"
         "同号块 steps 整段替换，定位支持切换、跳转、循环和多轴直线、圆弧、RD 螺旋插补。"
         "从基准轴传 partners。新路径保存或 preview=true 预览。先用 inspect_motion_project 核对单位。"
         "新建凸轮用 create_pcw_project 或 create_gx3_cam_project，motion 参数相同。",
         {**output, "module_member": path, "motion": _motion_schema(path, 16, full=True), "preview": flag},
         ("path", "motion")),
        (bus_motion.audit_plc_communication,
         "只读解析本机 GXW/GX3 通信参数并审计软元件刷新和工程间冲突。"
         "用 bus_windows 声明预留总线地址区，用 station_domains 为各网络指定物理总线。",
         {"projects": {**_array(project, 32), "minItems": 1}, "include_sources": flag}, ("projects",)),
        (bus_motion.diagnose_cam_curve,
         "分析原生坐标 CSV、QD77MS PCW 或 RD77GF4 GX3 的凸轮运动。"
         "工程中有多张凸轮时用 cam_number 选择。有多个 RD77GF4 时用 module_member 选择。"
         "同步区间使用凸轮主轴坐标单位，行程比模型的输出单位是百分比。可返回诊断 SVG。",
         {**cam, "cam_number": cam_number, "module_member": path}, ("path",)),
        (bus_motion.rewrite_plc_ethernet,
         "离线写入一个全新的 .gxw 或 .gx3 文件。Q03UDV 需已有 MC TCP 槽位，可改 IP 和已有端口。"
         "FX5U 需七处显式 IP 一致，R04CPU 需三处一致。返回改写前后字段与离线回读结果。",
         {"path": path, "output_path": path, "ip": label,
          "tcp_port": {"type": "integer", "minimum": 1, "maximum": 65535},
          "slot": {"type": "integer", "minimum": 1, "maximum": 16}}, ("path", "output_path")),
        (bus_motion.create_pcw_project,
         "从 QD77MS2/4/16 模板新建 Simple Motion PCW 工程。省略 template_path 用本机默认 QD77MS2 模板。"
         "可更新 pulse ×1 轴参数。" + create_help, creation_fields(QD77_LAYOUT, 16), ("cams",)),
        (bus_motion.create_gx3_cam_project,
         "为 GX Works3 的 RD77GF4 新建多张坐标凸轮，输出新 GX3。template_path 是含模块扩展参数的 GX3，"
         "省略用本机默认 RD77GF4 模板。多模块传 module_member。轴倍率 ×1，Pr.2/3/8 的原始单位"
         "为 pulse、pulse、pulse/s，毫米轴为 pulse、0.1 μm、0.01 mm/min。"
         + create_help, {**creation_fields(RD77_LAYOUT, 4), "module_member": path}, ("cams",)),
        (bus_motion.adjust_cam_curve,
         "在指定同步区间与每周期位移约束下平滑坐标凸轮，输出新 CSV、QD77MS PCW 或 RD77GF4 GX3。"
         "固定采样传 point_count 或 subdivisions。QD77MS 最多 16384 点，RD77GF4 最多 65535 点。"
         "约束采样传 motor、sync、sampling.strategy=constrained、"
         "sampling.max_points 和五项采样限值，保留锚点。平滑优先用 sampling.objective=min_velocity_jump。"
         "preview 不写文件。给定限值时默认 checked，通过后才写入。"
         "未给限值时默认 draft，显式 draft 可导出超限草稿。检查 published 和 motion_check。",
         {**cam, "cam_number": cam_number, "module_member": path, **publication, **sampling_fields(RD77_LAYOUT)}, ("path",)),
        (bus_motion.rewrite_pcw_axis_parameters,
         "在新 PCW 文件中修改 QD77MS 脉冲单位且倍率为 1 的轴。"
         "可写每转脉冲数 Pr.2、每转移动量 Pr.3、速度上限 Pr.8，返回离线回读。",
         {**output, **axis_fields, "axis": {"type": "integer", "minimum": 1, "maximum": 16}},
         ("path", "output_path", "axis")),
        (bus_motion.rewrite_gx3_axis_parameters,
         "在新 GX3 中更新 RD77GF4 脉冲或毫米 ×1 轴的 Pr.2、Pr.3、Pr.8。"
         "脉冲轴用 pulse、pulse、pulse/s，毫米轴用 pulse、0.1 μm、0.01 mm/min。多模块时指定 module_member。",
         {**output, **axis_fields, "module_member": path, "axis": {"type": "integer", "minimum": 1, "maximum": 4}},
         ("path", "output_path", "axis")),
    )
    for operation, description, properties, required in sorted(
            definitions, key=lambda entry: BUS_MOTION_TOOLS.index(entry[0].__name__)):
        def handler(_context, arguments, operation=operation):
            try:
                if operation is bus_motion.configure_motion_project:
                    return operation(**arguments, cancelled=_context.cancelled)
                if operation.__name__ not in CAM_OUTPUT_TOOLS:
                    return operation(**arguments)
                result = operation(**arguments, cancelled=_context.cancelled)
            except FileExistsError as error:
                raise ToolPreconditionError("OUTPUT_EXISTS", str(error)) from error
            except (OSError, ValueError) as error:
                raise ToolPreconditionError(getattr(error, "code", "OFFLINE_FILE_ERROR"), str(error)) from error
            return _adjustment_result(result)

        schema = _object(properties, required)
        if operation is bus_motion.configure_motion_project:
            schema["anyOf"] = [{"required": ["output_path"]},
                               {"required": ["preview"], "properties": {"preview": {"const": True}}}]
        if operation.__name__ in CAM_OUTPUT_TOOLS:
            schema["oneOf"] = [
                {"required": ["output_policy"], "properties": {"output_policy": {"enum": ["preview"]}}},
                {"required": ["output_path"], "properties": {"output_policy": {"enum": ["draft", "checked"]}}},
            ]
        registry.register(ToolDefinition(operation.__name__, description, schema, handler))
