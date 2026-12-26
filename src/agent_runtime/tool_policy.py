# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Tool exposure and context requirements shared by every transport."""
from __future__ import annotations
import re


REQUEST_KEY_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128,
                      "description": "同一请求原样恢复时沿用。修改任何参数或修正被拒绝的请求都用新值。结果未知先查询原请求。"}
GX2_REQUEST_TOOLS = frozenset({
    "create_program_candidate", "patch_program", "edit_gxw_project",
    "create_st_candidate", "create_fbd_candidate", "create_sfc_candidate",
    "import_current_program_to_gxworks2", "execute_native_engineering",
})


GX3_INSPECTION_TOOL_NAMES = (
    "inspect_gx3_project", "read_gx3_source", "trace_gx3_device", "read_gx3_simulator_devices", "lint_gx3_project",
)
GX3_FILE_TOOL_NAMES = ("create_gx3_project", "edit_gx3_project", "compile_gx3_project", "author_gx3_fbd")
GX3_SCENARIO_TOOL = "run_gx3_simulator_scenario"
GX3_COMPILE_STATUS_TOOL = "get_gx3_compile_status"
GX3_LOCAL_TOOL_NAMES = (*GX3_FILE_TOOL_NAMES, GX3_SCENARIO_TOOL, GX3_COMPILE_STATUS_TOOL)
SIMULATOR2_WRITE_TOOLS = ("write_simulator_devices", "run_simulator_scenario")
LIVE_EDITOR_READ_TOOL_NAMES = ("read_live_ladder", "read_active_st", "read_gxworks2_active_st")
LIVE_EDITOR_WRITE_TOOL_NAMES = ("edit_st_selection", "apply_live_ladder_diff", "replace_active_st")
LIVE_EDITOR_TOOL_NAMES = (*LIVE_EDITOR_READ_TOOL_NAMES, *LIVE_EDITOR_WRITE_TOOL_NAMES)
BUS_MOTION_READ_TOOLS = ("audit_plc_communication", "diagnose_cam_curve", "inspect_motion_project")
CAM_OUTPUT_TOOLS = ("create_pcw_project", "create_gx3_cam_project", "adjust_cam_curve")
CANCELLABLE_MOTION_TOOLS = (*CAM_OUTPUT_TOOLS, "configure_motion_project")
CANCELLABLE_LOCAL_TOOLS = (*CANCELLABLE_MOTION_TOOLS, "run_simulator_scenario")
BUS_MOTION_FILE_TOOLS = ("rewrite_plc_ethernet", *CAM_OUTPUT_TOOLS, "rewrite_pcw_axis_parameters",
                         "rewrite_gx3_axis_parameters", "configure_motion_project")
BUS_MOTION_TOOLS = (*BUS_MOTION_READ_TOOLS, *BUS_MOTION_FILE_TOOLS)
LOCAL_TOOL_NAMES = (*GX3_LOCAL_TOOL_NAMES, *SIMULATOR2_WRITE_TOOLS, *LIVE_EDITOR_TOOL_NAMES, *BUS_MOTION_TOOLS)
GX3_VALIDATION_TOOL_NAMES = ("get_gx3_st_context", "validate_gx3_st", "validate_gx3_ladder", "get_gx3_fbd_context")
GX3_AUTHORING_TOOL_NAMES = (*GX3_VALIDATION_TOOL_NAMES, *GX3_FILE_TOOL_NAMES)
GX3_TOOL_NAMES = (*GX3_INSPECTION_TOOL_NAMES, *GX3_AUTHORING_TOOL_NAMES, GX3_SCENARIO_TOOL, GX3_COMPILE_STATUS_TOOL)


SAFE_TOOL_NAMES = (
    "get_current_project",
    "get_project_spec",
    "update_project_spec",
    "confirm_project_spec",
    "get_operation_status",
    "get_native_engineering_session",
    "pause_native_engineering_session",
    "get_generation_context",
    "create_program_candidate",
    "get_current_program_info",
    "read_network",
    "search_plc_manual",
    "read_official_manual_pages",
    "get_diagnostics",
    "validate_project",
    "compile_project",
    "patch_program",
    "validate_current_program",
    "import_current_program_to_gxworks2",
    "execute_native_engineering",
    "get_fbd_catalog",
    "read_fbd_project",
    "read_fbd_libraries",
    "read_fbd_definition",
    "create_fbd_candidate",
    "read_st_project",
    "create_st_candidate",
    "read_sfc_project",
    "create_sfc_candidate",
    "read_gxw_source",
    "edit_gxw_project",
    "inspect_native_environment",
    "configure_native_environment",
    "inspect_gxw_project",
    "list_gxworks2_sessions",
    "inspect_gxworks2_ui",
    "save_gxworks2_ui_profile",
    "read_gxworks2_snapshot",
    "inspect_gxworks2_csv_files",
    "list_simulator_targets",
    "get_simulator_status",
    "read_simulator_devices",
    "connect_simulator",
    "prepare_simulator_scenario",
    *SIMULATOR2_WRITE_TOOLS,
    "start_simulator_trace",
    "get_simulator_trace",
    "stop_simulator_trace",
    "read_native_device_assignments",
    "compare_native_compiled_code",
    "locate_native_code_steps",
    *GX3_TOOL_NAMES,
    *BUS_MOTION_TOOLS,
    *LIVE_EDITOR_TOOL_NAMES,
)


READ_ONLY_TOOL_NAMES = frozenset({
    'read_gxw_source', 'get_project_spec',
    "get_current_project", "get_operation_status", "get_native_engineering_session", "get_current_program_info", "read_network",
    "search_plc_manual", "read_official_manual_pages", "get_diagnostics", "validate_project",
    "read_native_device_assignments", "compare_native_compiled_code", "locate_native_code_steps",
    "compile_project", "validate_current_program", "get_fbd_catalog",
    "read_fbd_project",
    "read_fbd_libraries",
    "read_fbd_definition",
    "read_sfc_project",
    "read_st_project",
    "list_gxworks2_sessions", "inspect_gxworks2_ui", "inspect_native_environment", "read_gxworks2_snapshot", "inspect_gxw_project",
    "inspect_gxworks2_csv_files",
    "list_simulator_targets", "get_simulator_status", "read_simulator_devices",
    "connect_simulator", "prepare_simulator_scenario", "start_simulator_trace",
    "get_simulator_trace", "stop_simulator_trace",
    *GX3_INSPECTION_TOOL_NAMES,
    *GX3_VALIDATION_TOOL_NAMES,
    GX3_COMPILE_STATUS_TOOL,
    *BUS_MOTION_READ_TOOLS,
})


SOURCE_TOOL_NAMES = frozenset({"get_current_program_info", "read_network", "get_diagnostics",
                              "validate_current_program", "validate_project", 'read_fbd_project',
                              'read_st_project', 'read_sfc_project', 'read_fbd_definition'})


DISCOVERY_TOOL_NAMES = frozenset({"get_current_project", "list_gxworks2_sessions",
                                "inspect_gxworks2_ui", "save_gxworks2_ui_profile",
                                "read_official_manual_pages",
                                "inspect_native_environment", "configure_native_environment",
                                "inspect_gxw_project", "inspect_gxworks2_csv_files",
                                "read_gxworks2_snapshot", "list_simulator_targets",
                                "get_simulator_status", "read_simulator_devices",
                                "connect_simulator", "prepare_simulator_scenario", "start_simulator_trace",
                                "get_simulator_trace", "stop_simulator_trace", *GX3_TOOL_NAMES, *LIVE_EDITOR_TOOL_NAMES,
                                *SIMULATOR2_WRITE_TOOLS, *BUS_MOTION_TOOLS})


NATIVE_INSPECTION_TOOL_NAMES = frozenset({"read_native_device_assignments", "compare_native_compiled_code", "locate_native_code_steps"})


FORBIDDEN_TOOL_NAMES = frozenset(
    {
        "mouse_click",
        "keyboard_input",
        "delete_file",
        "write_plc",
        "force_device",
    }
)


_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
