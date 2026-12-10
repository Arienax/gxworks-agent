# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Local MCP contracts for offline communication files and cam CSVs."""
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
    cam = {"path": path, "motor": motor, "sync": _array(sync, 128),
           "cycle_advance": {"type": "integer", "minimum": -4294967295, "maximum": 4294967295},
           "include_svg": flag}
    definitions = (
        (bus_motion.audit_plc_communication,
         "只读解析本机 GXW/GX3 通信参数并审计软元件刷新和工程间冲突。"
         "用 bus_windows 声明预留总线地址区，用 station_domains 为各网络指定物理总线。",
         {"projects": {**_array(project, 32), "minItems": 1}, "include_sources": flag}, ("projects",)),
        (bus_motion.diagnose_cam_curve,
         "只读分析本机坐标凸轮 CSV 的周期闭合、连续性、同步速比和电机限值。"
         "同步区间与速比使用 CSV 原始坐标单位。可返回诊断 SVG。",
         cam, ("path",)),
        (bus_motion.rewrite_plc_ethernet,
         "离线写入一个全新的 .gxw 或 .gx3 文件。Q03UDV 需已有 MC TCP 槽位，可改 IP 和已有端口。"
         "FX5U 需七处显式 IP 一致，再同步改写。返回保存前后字段与离线回读结果。",
         {"path": path, "output_path": path, "ip": label,
          "tcp_port": {"type": "integer", "minimum": 1, "maximum": 65535},
          "slot": {"type": "integer", "minimum": 1, "maximum": 16}}, ("path", "output_path")),
        (bus_motion.adjust_cam_curve,
         "在指定同步区间与每周期位移约束下平滑凸轮，输出新 CSV。"
         "用 point_count 指定总点数，或用 subdivisions 指定每个过渡段的分段数。"
         "返回设计曲线、导出表诊断及差分加速度估计。",
         {**cam, "output_path": path, "subdivisions": {"type": "integer", "minimum": 2, "maximum": 256},
          "point_count": {"type": "integer", "minimum": 2, "maximum": MAX_COORDINATE_POINTS}},
         ("path", "output_path")),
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
