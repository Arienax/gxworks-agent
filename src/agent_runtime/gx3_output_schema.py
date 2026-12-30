# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public output contracts for compact GX3 MCP evidence."""

_COUNT = {"type": "integer", "minimum": 0}
_NULLABLE_COUNT = {"type": ["integer", "null"], "minimum": 0}
_TEXT = {"type": "string"}
_TEXTS = {"type": "array", "items": _TEXT}
_NULLABLE_TEXT = {"type": ["string", "null"]}
_FLAG = {"type": "boolean"}
_NULLABLE_FLAG = {"type": ["boolean", "null"]}
_OBJECT = {"type": "object"}
_OBJECTS = {"type": "array", "items": _OBJECT}
_LANG_COUNTS = {"type": "object", "additionalProperties": _COUNT}
_COVERAGE = {"type": "object", "required": ["status", "reasons", "total_reasons"], "properties": {
    "status": {"enum": ["checked", "partial", "unsupported", "unreadable"]},
    "reasons": {**_TEXTS, "maxItems": 15}, "total_reasons": _COUNT,
}}
_PAGE = {"offset": _COUNT, "next_offset": _NULLABLE_COUNT, "truncated": _FLAG}
_PROJECT = {"compile_state": _TEXT, "dirty_rung_count": _NULLABLE_COUNT}
_INSPECT = {**_PROJECT, **_PAGE, "archive_format": {"enum": ["zip", "7z", None]},
            "visible_member_count": _NULLABLE_COUNT, "unit_id": {"type": ["integer", "null"]}, "target_platform": {"const": "gx3"},
            "sources": _OBJECTS, "total_sources": _NULLABLE_COUNT, "languages": _TEXTS,
            "execution_programs": _TEXTS, "total_execution_programs": _NULLABLE_COUNT,
            "counts": {"type": ["object", "null"], "additionalProperties": _COUNT},
            "xref_summary_by_language": _LANG_COUNTS, "next_actions": _OBJECTS}
_READ = {**_PAGE, "source_id": _TEXT, "pou": _TEXT, "kind": {"enum": ["ld", "st", "inline_st", "fbd"]},
         "compile_state": _TEXT, "project_compile_state": _TEXT, "items": _OBJECTS, "total_items": _COUNT}
_TRACE = {**_PAGE, "device": _TEXT, "comment": _NULLABLE_TEXT, "xref_counts_by_language": _OBJECT,
          "target_references": _OBJECT, "writer_count": _COUNT, "writers": _OBJECTS,
          "unresolved_path_count": _COUNT, "truncated": _FLAG}
_LINT_FINDING = {"type": "object", "required": ["code", "device", "reference_count", "references"],
                 "properties": {"code": _TEXT, "device": _TEXT, "reference_count": _COUNT, "references": _OBJECTS,
                                "severity": {"enum": ["info", "warning"]}, "first_read_pos": {"type": "number"},
                                "first_write_pos": {"type": "number"}, "note": _TEXT, "message": _TEXT,
                                "interlock": _TEXT, "comment": _TEXT, "rungs": _OBJECTS, "rung_count": _COUNT,
                                "guarded_branches": {"type": "array", "items": _COUNT},
                                "unguarded_branches": {"type": "array", "items": _COUNT},
                                "states": {"type": "array", "items": {"type": "integer"}},
                                "cleared_words": _TEXTS, "reset_latches": _TEXTS,
                                "downstream_outputs": _TEXTS, "downstream_output_count": _COUNT},
                 "allOf": [{"if": {"properties": {"code": {"const": "read_before_write_scan_delay"}}},
                            "then": {"required": ["severity", "first_read_pos", "first_write_pos", "note"]}}]}
_LINT = {**_PROJECT, **_PAGE, "absence_checks": {"enum": ["checked", "partial"]}, "finding_count": _COUNT,
         "findings": {"type": "array", "items": _LINT_FINDING}, "truncated": _FLAG}

_AUTHORING_COMMON = {"evidence_boundary": _TEXTS, "next_actions": {"type": "array", "items": {
    "type": "object", "required": ["tool", "arguments"],
    "properties": {"tool": _TEXT, "arguments": _OBJECT, "required_arguments": _TEXTS},
}}}
_DIAGNOSTIC = {"type": "object", "required": ["code", "severity", "line", "column", "message", "manual_ref", "suggestion"],
               "properties": {"code": _TEXT, "severity": {"enum": ["error", "warning", "unverified"]},
                              "line": _NULLABLE_COUNT, "column": _NULLABLE_COUNT, "message": _TEXT,
                              "manual_ref": _NULLABLE_TEXT, "suggestion": _TEXT, "source_id": _TEXT,
                              "block_id": _TEXT, "language": _TEXT, "observed_in_project": _FLAG,
                              "offset": _COUNT, "end_offset": _COUNT, "access": _TEXT, "binding": _OBJECT,
                              "repair_scope": _TEXT, "pou": _TEXT}}
_STATIC_COUNTS = {key: _COUNT for key in ("error_count", "warning_count", "unverified_count")}
_DIAGNOSTICS = {"dialect": {"const": "gx3_strict"}, **_STATIC_COUNTS, "truncated": _FLAG,
                "diagnostics": {"type": "array", "items": _DIAGNOSTIC, "maxItems": 30}}
_ST_STATUS = {"enum": ["passed", "failed", "unverified"]}
_STATIC_SUMMARY = {"status": _ST_STATUS, "errors": _COUNT, "warnings": _COUNT, "unverified": _COUNT,
                   "checked_blocks": _COUNT, "details_truncated": _FLAG}
_STATIC_CHECK = {**_DIAGNOSTICS, "plc_model": _TEXT, "status": _ST_STATUS, "syntax": _ST_STATUS,
                 "language": {"enum": ["st", "inline_st"]}, "diagnostic_count": _COUNT}
_WRITE_REVIEW = {"type": "object", "required": ["target_count", "targets", "truncated", "message"],
                 "properties": {"target_count": _COUNT, "targets": _OBJECTS, "truncated": _FLAG, "message": _TEXT}}
_STATIC_PROPERTIES = {**_STATIC_CHECK, "bit_write_review": _WRITE_REVIEW, "source_corrections": _OBJECTS}
_LD_DIAGNOSTIC = {"type": "object", "required": ["rung_index", "path", "code", "message", "suggestion"],
                  "properties": {"rung_index": _NULLABLE_COUNT, "path": _TEXT, "code": _TEXT,
                                 "severity": {"enum": ["warning", "error"]}, "addresses": _TEXTS,
                                 "network_refs": _TEXTS, "evidence": _TEXTS,
                                 "message": _TEXT, "suggestion": _TEXT}}
_LD_SUMMARY = {"type": "object", "required": ["rung_index", "output_count"],
               "properties": {key: _COUNT for key in ("rung_index", "width", "height", "output_count")} | {"comment": _TEXT}}
_LD_CHECK = {"plc_model": _TEXT, "status": {"enum": ["passed", "failed"]},
             "write_path": {"enum": ["lddb", "bodyMLD"]},
             "error_count": _COUNT, "warning_count": _COUNT, "rung_count": _COUNT, "truncated": _FLAG,
             "diagnostics": {"type": "array", "items": _LD_DIAGNOSTIC, "maxItems": 12},
             "rung_summaries": {"type": "array", "items": _LD_SUMMARY, "maxItems": 12},
             "supported_ops": {"type": "object", "required": ["conditions", "outputs"],
                               "properties": {"conditions": _TEXTS, "outputs": _TEXTS}}}
_LD_CHECK_PROPERTIES = {**_LD_CHECK, "body_mld_capabilities": {**_TEXTS, "maxItems": 8}}
_LD_CHECK_OBJECT = {"type": "object", "required": list(_LD_CHECK),
                    "properties": {**_LD_CHECK_PROPERTIES, "source_id": _TEXT}}
_ARTIFACT = {"output_path": _NULLABLE_TEXT, "gx3_ref": _NULLABLE_TEXT, "compile_state": _NULLABLE_TEXT}
_STAGE_STATUS = {"enum": ["passed", "failed", "skipped", "unsupported"]}
_COMMENT_REGISTRATION = {"enum": ["native_registered", "existing_registered_dc"]}
_COMMENT_COUNTS = {"rung_comment_count": _COUNT, "device_comment_count": _COUNT, "comment_warnings": _TEXTS}
_COMMENT_VISIBILITY = {"type": "object", "required": ["status", "requested", "read", "matched"],
                       "properties": {"status": {"enum": ["skipped", "verified", "mismatch", "unverified"]},
                                      "requested": _COUNT, "read": _COUNT, "matched": _COUNT}}
_POU_DOWNLOAD = {"type": "object", "properties": {
    "definition_only": _TEXTS, "definition_only_count": _COUNT,
    "status": _STAGE_STATUS, "code": _NULLABLE_TEXT, "missing": _TEXTS,
    "missing_count": _COUNT, "required_count": _COUNT, "method": _NULLABLE_TEXT,
    "hresult": {"type": ["integer", "null"]}, "return_code": {"type": ["integer", "null"]},
}}
_LD_READBACK_DIFF = {"type": "object",
                     "oneOf": [{"required": ["index", "comparison", "expected", "actual", "warm_equals_cold"]},
                               {"required": ["reason"]}],
                     "properties": {"index": _COUNT, "comparison": {"enum": ["expected_vs_cold", "warm_vs_cold"]},
                                    "expected": {**_NULLABLE_TEXT, "maxLength": 120},
                                    "actual": {**_NULLABLE_TEXT, "maxLength": 120},
                                    "reason": {**_TEXT, "maxLength": 240},
                                    "phase": {"enum": ["referenced", "detached", "retained"]},
                                    "warm_equals_cold": _FLAG}}
_FB_PHASE = {"type": "object", "required": ["errors", "warnings", "check_warnings", "cold_reopen"],
             "properties": {"errors": _NULLABLE_COUNT, "warnings": _NULLABLE_COUNT,
                            "check_warnings": _NULLABLE_COUNT, "cold_reopen": _STAGE_STATUS}}
_FB_CONVERSION = {"type": "object", "required": ["final_method"], "properties": {
    "final_method": {"enum": ["BuildProject", "RebuildProject"]},
    "registered_files": _TEXTS, "temporary_files": _TEXTS, "caller": _TEXT,
    "existing_instance": _FLAG, "temporary_symbol_count": _COUNT,
    "referenced_rebuild": _FB_PHASE, "retained_rebuild": _FB_PHASE, "detached_build": _FB_PHASE}}
_LD_FB_CALLS = {"type": "object", "properties": {
    "caller": _TEXT, "call_count": _COUNT, "connected_pins": _COUNT, "truncated": _FLAG,
    "sites": {**_OBJECTS, "maxItems": 8}, "native_xml": _TEXT, "compile": _TEXT,
    "cold_reopen": _TEXT, "offline": _TEXT}}
_LD_IMPORT_DIAGNOSTIC = {"type": "object", "required": ["instruction_count", "native_message", "sample"],
                         "properties": {"instruction_count": _COUNT,
                                        "native_message": {**_NULLABLE_TEXT, "maxLength": 160},
                                        "sample": {"type": "array", "maxItems": 4, "items": {
                                            "type": "object", "required": ["index", "instruction"],
                                            "properties": {"index": _COUNT,
                                                           "instruction": {**_TEXT, "maxLength": 80}}}}}}
_IMPORT_VERSION = {"type": "object", "required": ["version", "previously_verified"],
                   "properties": {"version": _TEXT, "previously_verified": _FLAG}}
_COMPILE = {"status": {"enum": ["passed", "failed"]}, "code": _NULLABLE_TEXT,
            "import_version": _IMPORT_VERSION,
            "compile": {"type": "object", "required": ["status", "compiled_before", "compiled_after",
                                                       "errors", "warnings", "check_warnings", "check_program_enabled"],
                        "properties": {"status": _STAGE_STATUS, "compiled_before": _NULLABLE_FLAG,
                                       "compiled_after": _NULLABLE_FLAG, "check_program_enabled": _NULLABLE_FLAG,
                                       "errors": _NULLABLE_COUNT, "warnings": _NULLABLE_COUNT,
                                       "check_warnings": _NULLABLE_COUNT}},
            "cold_reopen": {"type": "object", "required": ["status", "compiled", "cpu", "pous", "comment_visibility"],
                            "properties": {"status": _STAGE_STATUS, "compiled": _NULLABLE_FLAG, "cpu": _NULLABLE_TEXT,
                                           "pous": _TEXTS, "total_pous": _COUNT, "comment_visibility": _COMMENT_VISIBILITY}},
            "xml_export": _OBJECT, "xml_import": _OBJECT, "pou_download": _POU_DOWNLOAD,
            "warm_pou_download": _OBJECT, "message": _TEXT,
            "fb_conversion": _FB_CONVERSION, "ladder_fb_calls": _LD_FB_CALLS,
            "readback_diff": _LD_READBACK_DIFF, "ladder_import_diagnostic": _LD_IMPORT_DIAGNOSTIC}
_REQUEST = {"type": "object", "required": ["request_key", "task_id", "state", "replayed", "cpu", "save_output_path"],
            "properties": {"request_key": _TEXT, "task_id": _TEXT, "cpu": _TEXT, "save_output_path": _TEXT,
                           "created_at": _TEXT, "updated_at": _TEXT, "native_status": _TEXT, "native_code": _NULLABLE_TEXT,
                           "replayed": _FLAG, "state": {"enum": ["accepted", "dispatched", "returned", "verifying", "completed",
                                                                  "failed", "interrupted", "outcome_unknown"]}}}
_AUTHORING = {
    "get_gx3_st_context": (
        {"status": {"const": "ready"}, "cpu": _TEXT, "declaration_import": _FLAG,
         "example_guidance": _TEXT, "st_examples": {"type": "array", "maxItems": 2, "items": {
             "type": "object", "required": ["id", "title", "usage", "example"],
             "properties": {"id": _TEXT, "title": _TEXT, "usage": _TEXT, "example": _OBJECT}}}},
        ["status", "cpu", "declaration_import", "example_guidance", "st_examples"]),
    "get_gx3_fbd_context": (
        {"status": {"const": "ready"}, "cpu": _TEXT, "version": _NULLABLE_TEXT, "gx3_ref": _NULLABLE_TEXT,
         "target": _OBJECT, "context": _OBJECT},
        ["status", "cpu", "version", "gx3_ref", "target", "context"]),
    "author_gx3_fbd": (
        {"status": {"enum": ["passed", "failed", "needs_repair"]}, "code": _NULLABLE_TEXT,
         "cpu": _TEXT, "version": _NULLABLE_TEXT, "previously_verified": _FLAG, **_ARTIFACT,
         "diagnostic_count": _COUNT, "diagnostics": _OBJECTS,
         "local_repair_count": _COUNT, "local_repairs": _OBJECTS,
         "truncated": _FLAG, "layout_metrics": _OBJECT, "topology": _OBJECT, "comparison": _OBJECT,
         "worksheet_id": _TEXT, "canvas_index": _COUNT, "source_id": _TEXT, "program": _NULLABLE_TEXT,
         "worker_process_ids": {"type": "object", "required": ["compile", "cold_reopen"],
                                "properties": dict.fromkeys(("compile", "cold_reopen"), _NULLABLE_COUNT)},
         "compile": {"type": "object", "required": ["status", "code", "compile", "cold_reopen"], "properties": _COMPILE}},
        ["status", "code", "cpu", "version", "previously_verified", *list(_ARTIFACT), "diagnostic_count", "diagnostics"]),
    "validate_gx3_st": ({**_STATIC_PROPERTIES, "migration_findings": {"type": "array", "items": _DIAGNOSTIC, "maxItems": 12},
                         "migration_finding_count": _COUNT, "source_id": _TEXT}, list(_STATIC_CHECK)),
    "validate_gx3_ladder": (_LD_CHECK_PROPERTIES, list(_LD_CHECK)),
    "create_gx3_project": (
        {"status": _STAGE_STATUS, "code": _NULLABLE_TEXT, **_ARTIFACT, "cpu": _TEXT, "language": _TEXT,
         "comment_registration": _COMMENT_REGISTRATION, **_COMMENT_COUNTS,
         "declaration_import_version": _IMPORT_VERSION,
         "st_member": _TEXT, "st_block_id": _TEXT, "ld_member": _TEXT, "ladder_static_check": _LD_CHECK_OBJECT,
         "static_check": {"type": "object", "required": list(_STATIC_CHECK), "properties": _STATIC_PROPERTIES},
         "compile": {"type": "object", "required": ["status", "code", "compile", "cold_reopen"], "properties": _COMPILE}},
        ["status", "code", *list(_ARTIFACT), "cpu", "language"]),
    "edit_gx3_project": (
        {"status": _STAGE_STATUS, "code": _NULLABLE_TEXT, **_ARTIFACT, "changed_members": _TEXTS,
         "ladder_fb_calls": _LD_FB_CALLS, "ladder_fb_readback": _OBJECT,
         "declaration_import_version": _IMPORT_VERSION,
         "comment_registration": _COMMENT_REGISTRATION, **_COMMENT_COUNTS,
         "ladder_static_check": _LD_CHECK_OBJECT,
         "compile": {"type": "object", "required": ["status", "code", "compile", "cold_reopen"], "properties": _COMPILE},
         "changed_member_count": _COUNT, "applied_edits": _COUNT, "static_check_count": _COUNT,
         "static_summary": {"type": "object", "required": list(_STATIC_SUMMARY), "properties": _STATIC_SUMMARY},
         "static_checks_truncated": _FLAG, "static_checks": {"type": "array", "items": {"type": "object",
             "required": [*list(_STATIC_CHECK), "source_id", "block_id"],
             "properties": {**_STATIC_PROPERTIES, "source_id": _TEXT, "block_id": _TEXT, "reference_impact": _OBJECT}}}},
        ["status", "code", *list(_ARTIFACT), "changed_members", "applied_edits", "static_checks",
         "static_check_count", "static_checks_truncated", "static_summary"]),
    "compile_gx3_project": (
        {**_COMPILE, **_ARTIFACT, "request": _REQUEST, "static_diagnostics": {"type": "object",
             "required": [*list(_DIAGNOSTICS), "checked_blocks"],
             "properties": {**_DIAGNOSTICS, "checked_blocks": _COUNT, "bit_write_review": _WRITE_REVIEW,
                            "diagnostics": {**_DIAGNOSTICS["diagnostics"], "maxItems": 15}}}},
        ["status", "code", "compile", "cold_reopen", "output_path", "gx3_ref", "static_diagnostics"]),
}


_CPU_DIAGNOSTICS = {**dict.fromkeys(("sd0", "sd203", "k4sm0", "k4sm400"), {"type": "integer", "minimum": 0, "maximum": 65535}),
                    **dict.fromkeys(("sm0", "sm1", "sm403"), _FLAG)}
_SIMULATION = {
    "cpu": _TEXT, "status": {"enum": ["passed", "failed"]}, "code": _NULLABLE_TEXT,
    "values": {"type": "object", "maxProperties": 64, "additionalProperties": _COUNT},
    "device_details": {"type": "object", "maxProperties": 64, "additionalProperties": {
        "type": "object", "required": ["comment", "value_encoding"],
        "properties": {"comment": _NULLABLE_TEXT, "value_encoding": {"enum": ["uint16", "bit_0_or_1"]}}}},
    "simulation": {"type": "object", "required": ["active", "already_running", "stopped", "run_status", "error_code", "diagnostics"],
                   "properties": {"active": _NULLABLE_FLAG, "already_running": _FLAG, "stopped": _FLAG,
                                  "run_status": {"enum": ["RUN", "STOP", "PAUSE", "UNKNOWN", None]},
                                  "error_code": _NULLABLE_TEXT,
                                  "diagnostics": {"type": ["object", "null"], "required": list(_CPU_DIAGNOSTICS),
                                                  "properties": _CPU_DIAGNOSTICS}}},
    "evidence_boundary": _TEXTS,
}
_SIMULATOR_NATIVE_DIAGNOSTIC = {"type": "object", "properties": {
    "message": _NULLABLE_TEXT, "method": _NULLABLE_TEXT,
    "hresult": {"type": ["integer", "null"]}, "return_code": {"type": ["integer", "null"]},
}}
_SCENARIO_STEP = {
    "index": _COUNT, "label": _NULLABLE_TEXT, "passed": _FLAG, "values": _SIMULATION["values"],
    "writes": _OBJECT, "assertions": _OBJECTS, "requested_wait_ms": _COUNT,
    "milliseconds": {"type": ["number", "null"], "minimum": 0},
    "actual_elapsed_ms": {"type": ["number", "null"], "minimum": 0},
    "mismatches": {"type": "object", "maxProperties": 64, "additionalProperties": {
        "type": "object", "required": ["expected", "actual"], "properties": {"expected": _COUNT, "actual": _COUNT}}},
    "diagnostics": _SIMULATION["simulation"]["properties"]["diagnostics"],
}
_SCENARIO_COVERAGE = dict.fromkeys(("exercised_inputs", "constant_inputs", "unexercised_inputs",
                                  "unexercised_outputs", "coverage_warnings", "written_outputs",
                                  "self_written_assertions", "independent_assertions"), _TEXTS)
_SCENARIO_COVERAGE.update(dict.fromkeys(("assertion_count", "invariant_count", "self_written_assertion_count",
                                         "independent_assertion_count"), _COUNT))


def gx3_output_schema(name):
    if name == "get_gx3_compile_status":
        result = gx3_output_schema("compile_gx3_project")["properties"]["data"]
        return _envelope(name, {"type": "object", "required": ["request", "result"],
                                "properties": {"request": _REQUEST, "result": {"anyOf": [result, {"type": "null"}]},
                                               "error": _OBJECT, "scenario": _OBJECT}})
    if name == "read_gx3_simulator_devices":
        return _envelope(name, {"type": "object", "required": list(_SIMULATION),
                               "properties": {**_SIMULATION, "native_diagnostic": _SIMULATOR_NATIVE_DIAGNOSTIC}})
    if name == "run_gx3_simulator_scenario":
        detail = {key: _SIMULATION[key] for key in ("cpu", "status", "code", "simulation", "evidence_boundary")}
        detail.update(passed=_FLAG, verified=_FLAG, verification_status=_TEXT,
                      status={"enum": ["passed", "failed", "executed"]},
                      failed_step={"type": ["integer", "null"], "minimum": 0, "maximum": 31},
                      coverage={"type": "object", "required": list(_SCENARIO_COVERAGE),
                                "properties": _SCENARIO_COVERAGE},
                      steps={"type": "array", "maxItems": 32, "items": {
                          "type": "object", "required": list(_SCENARIO_STEP), "properties": _SCENARIO_STEP}})
        return _envelope(name, {"type": "object", "required": list(detail),
                               "properties": {**detail, "native_diagnostic": _SIMULATOR_NATIVE_DIAGNOSTIC}})
    if name in _AUTHORING:
        detail, required = _AUTHORING[name]
        if "compile" in detail:
            summary = {"errors": _NULLABLE_COUNT, "warnings": _NULLABLE_COUNT, "check_warnings": _NULLABLE_COUNT,
                       "check_program_enabled": _NULLABLE_FLAG, "warning_total": _NULLABLE_COUNT, "message": _TEXT}
            detail = {**detail, "native_summary": {"type": "object", "properties": summary, "required": list(summary)}}
        if "output_path" in detail:
            detail = {**detail, "output_check": _OBJECT, "engineering_delivery": {
                "type": "object", "required": ["artifact", "checks", "required_checks", "goal_status", "scenarios"],
                "properties": {"artifact": _OBJECT, "checks": _OBJECT, "required_checks": _TEXTS,
                               "goal_status": {"enum": ["passed", "failed", "unverified", "blocked", "pending", "running"]},
                               "scenarios": _OBJECTS, "activation_blocked": _FLAG, "scenario_details_truncated": _FLAG}}}
        return _envelope(name, {"type": "object", "required": [*required, *_AUTHORING_COMMON],
                                "properties": {**_AUTHORING_COMMON, **detail}})
    detail = {"inspect_gx3_project": _INSPECT, "read_gx3_source": _READ,
              "trace_gx3_device": _TRACE, "lint_gx3_project": _LINT}[name]
    common = {"gx3_ref": _NULLABLE_TEXT, "cpu": _NULLABLE_TEXT,
              "status": {"enum": ["inspected", "protected", "unreadable", "unrecognized_container"]},
              "analysis_state": _COVERAGE, "evidence_boundary": _TEXTS}
    if name == "inspect_gx3_project":
        common.update(detail)
    payload = {"type": "object", "required": list(common), "properties": {**common, **detail, "st_validation": _OBJECT},
               "allOf": [{"if": {"properties": {"status": {"const": "inspected"}}},
                          "then": {"required": list(detail)}}]}
    if name == "inspect_gx3_project":
        payload["properties"].update(declarations=_OBJECTS, total_declarations=_COUNT, code={
            "enum": ["GX3_PROTECTED", "GX3_BLOCK_PASSWORD_PROTECTED", "GX3_PROTECTION_UNKNOWN"]})
    return _envelope(name, payload)


def _envelope(name, payload):
    return {"type": "object", "required": ["ok", "tool"], "properties": {
        "tool": {"const": name}, "ok": _FLAG, "data": payload, "error": {"type": "object",
            "required": ["code", "message", "next_actions"], "properties": {
                "code": _TEXT, "message": _TEXT, "next_actions": _OBJECTS}}},
        "allOf": [{"if": {"properties": {"ok": {"const": True}}},
                   "then": {"required": ["data"]}, "else": {"required": ["error"]}}]}
