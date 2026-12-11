# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Local MCP contracts for offline communication files and electronic cams."""
from .tool_errors import ToolPreconditionError


def _object(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _array(item, limit):
    return {"type": "array", "items": item, "maxItems": limit}


def register_bus_motion_tools(registry):
    from agent_runtime.plc_tools import ToolDefinition
    from application import bus_motion
    from plc.cam import MAX_COORDINATE_POINTS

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
    output = {"path": path, "output_path": path}
    axis_fields = dict.fromkeys(("pulses_per_revolution", "travel_per_revolution", "speed_limit"),
                                {**integer, "minimum": 1})
    cam = {"path": path, "motor": motor, "sync": _array(sync, 128),
           "cycle_advance": {"type": "integer", "minimum": -4294967295, "maximum": 4294967295},
           "include_svg": flag}
    definitions = (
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
        (bus_motion.adjust_cam_curve,
         "在指定同步区间与每周期位移约束下平滑坐标凸轮，输出新 CSV、QD77MS PCW 或 RD77GF4 GX3。"
         "用 point_count 指定总点数，或用 subdivisions 指定每个过渡段的分段数。"
         "返回设计曲线、导出表诊断及差分加速度和跃度估计。",
         {**cam, "cam_number": cam_number, "module_member": path, "output_path": path,
          "subdivisions": {"type": "integer", "minimum": 2, "maximum": 256},
          "point_count": {"type": "integer", "minimum": 2, "maximum": MAX_COORDINATE_POINTS}},
         ("path", "output_path")),
        (bus_motion.rewrite_pcw_axis_parameters,
         "在新 PCW 文件中修改 QD77MS 脉冲单位且倍率为 1 的轴。"
         "可写每转脉冲数 Pr.2、每转移动量 Pr.3、速度上限 Pr.8，返回离线回读。",
         {**output, **axis_fields, "axis": {"type": "integer", "minimum": 1, "maximum": 16}},
         ("path", "output_path", "axis")),
        (bus_motion.rewrite_gx3_axis_parameters,
         "在新 GX3 中更新 RD77GF4 毫米 ×1 轴的 Pr.2、Pr.3、Pr.8。"
         "原始整数单位依次为 pulse、0.1 μm、0.01 mm/min。多模块时指定 module_member。",
         {**output, **axis_fields, "module_member": path, "axis": {"type": "integer", "minimum": 1, "maximum": 4}},
         ("path", "output_path", "axis")),
    )
    for operation, description, properties, required in definitions:
        def handler(_context, arguments, operation=operation):
            try:
                return operation(**arguments)
            except FileExistsError as error:
                raise ToolPreconditionError("OUTPUT_EXISTS", str(error)) from error
            except (OSError, ValueError) as error:
                raise ToolPreconditionError(getattr(error, "code", "OFFLINE_FILE_ERROR"), str(error)) from error

        registry.register(ToolDefinition(operation.__name__, description, _object(properties, required), handler))
