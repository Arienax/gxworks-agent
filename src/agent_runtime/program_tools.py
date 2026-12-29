# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Project inspection, deterministic validation and patch intents."""
from __future__ import annotations
import copy
import re
from typing import Any, Dict, Mapping
from agent_runtime.tool_errors import ToolPreconditionError, PROJECT_ACTIONS, SOURCE_ACTIONS
from agent_runtime.tool_context import (
    ToolContext,
    _require_program_ir,
    _confirmed_spec,
    _generation_spec,
)
from agent_runtime.native_tools import (
    _read_sfc_project,
)


def _get_operation_status(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    if not context.project_id:
        raise ToolPreconditionError('NO_PROJECT_SELECTED', '请先明确选择需要查询执行回执的工程。',
                                    next_actions=PROJECT_ACTIONS)
    if sum(key in arguments for key in ('request_key', 'proposal_id', 'execution_job_id', 'version_id')) != 1:
        raise ToolPreconditionError('INVALID_ARGUMENTS', '请提供一种查询标识。')
    if not callable(context.operation_status):
        raise ToolPreconditionError('OPERATION_STATUS_UNAVAILABLE', '当前接入方式没有绑定应用执行回执查询。')
    return context.operation_status(context.project_id, **arguments)


def _get_native_engineering_session(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    if not context.project_id:
        raise ToolPreconditionError('NO_PROJECT_SELECTED', 'Select the intended engineering project first.',
                                    next_actions=PROJECT_ACTIONS)
    if not callable(context.native_session_status):
        return {'mode': 'background', 'status': 'not_started', 'project_id': context.project_id}
    return context.native_session_status(context.project_id, arguments.get('session_id'))


def _pause_native_engineering_session(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    if not context.project_id or not callable(context.native_session_pause):
        raise ValueError('No native engineering session is available in this selected project')
    return context.native_session_pause(context.project_id, arguments['session_id'])


def _get_current_project(context: ToolContext, _arguments: Mapping[str, Any]) -> Dict[str, Any]:
    project = context.project
    if not context.project_id:
        return {"selection_status": "none", "project": None, "next_actions": list(PROJECT_ACTIONS)}
    versions = [item for item in project.get("versions", []) or [] if isinstance(item, Mapping)]
    result = {
        "project_id": context.project_id,
        "name": str(project.get("name") or "未命名项目"),
        "plc_model": context.plc_model,
        "target_mode": str((context.version or {}).get('target_mode') or project.get("target_mode") or "ladder"),
        "workflow_mode": str(project.get("workflow_mode") or "generate"),
        "selected_version_id": context.version_id or None,
        "active_version_id": project.get("active_version_id"),
        "version_count": len(versions),
        "has_confirmed_spec": isinstance(project.get("confirmed_spec"), Mapping),
        "has_pending_review": bool(project.get("pending_review")),
    }
    return {**result, "selection_status": "selected", "project": dict(result), "next_actions": []}


def _device_summary(program_ir: Mapping[str, Any]) -> Dict[str, Any]:
    devices = program_ir.get("devices") or {}
    if not isinstance(devices, Mapping):
        return {"count": 0, "by_type": {}, "addresses": []}
    by_type: Dict[str, int] = {}
    for address, data in devices.items():
        kind = ""
        if isinstance(data, Mapping):
            kind = str(data.get("kind") or data.get("type") or "").upper()
        if not kind:
            match = re.match(r"^[A-Z]+", str(address).upper())
            kind = match.group(0) if match else "OTHER"
        by_type[kind] = by_type.get(kind, 0) + 1
    addresses = [str(value) for value in devices.keys()]
    return {
        "count": len(addresses),
        "by_type": dict(sorted(by_type.items())),
        "addresses": addresses[:120],
        "truncated": len(addresses) > 120,
    }


def _get_current_program_info(
    context: ToolContext, _arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    if context.analysis_source is not None:
        source = context.analysis_source
        raw = source["raw_networks"]
        if source.get('target_mode') not in (None, 'ladder'):
            return {'available': True, 'editable': False, 'source_ref': source['source_ref'],
                'target_mode': source['target_mode'], 'plc_model': source['plc_model'],
                'program_name': source['program_name'], 'programs': source.get('programs', []),
                'device_comments': copy.deepcopy(source.get('device_comments', {})),
                **({'st_text': context.st_text} if context.st_text is not None else {}),
                **({'model': copy.deepcopy(source['source_model'])} if source.get('source_model') else {}),
                'runtime_verified': False}
        return {"available": True, "version_id": None, "editable": False,
                "source_ref": source["source_ref"], "plc_model": source["plc_model"],
                "program_name": source["program_name"], "coverage": source["coverage"],
                **({'fb_calls': source['fb_calls']} if source.get('fb_calls') else {}),
                "network_count": len(raw), "networks_truncated": len(raw) > 100,
                "networks": [{key: value for key, value in row.items()
                              if key not in {"raw_instructions", "source_map", "statements"}}
                             | {"instruction_count": len(row["raw_instructions"])} for row in raw[:100]],
                "devices": _device_summary(context.program_ir) if context.program_ir else {},
                'device_comments': copy.deepcopy(source.get('device_comments', {})),
                "artifacts": {}, "runtime_verified": False}
    version = context.version
    if not isinstance(version, Mapping):
        return {"available": False, "reason": "NO_PROGRAM_SOURCE", "next_actions": list(SOURCE_ACTIONS),
                "message": "当前没有选中的已生成版本。"}

    artifacts = version.get("artifacts") or {}
    artifact_flags = {
        name: bool(value)
        for name, value in artifacts.items()
        if name in {"json", "ir", "program_csv", "comment_csv", "svg", "st", "st_from_ir", "fbd", "gxw", "write_report"}
    } if isinstance(artifacts, Mapping) else {}
    result: Dict[str, Any] = {
        "available": True,
        "version_id": context.version_id,
        "target_mode": str(version.get("target_mode") or context.project.get("target_mode") or "ladder"),
        "plc_model": context.plc_model,
        "program_name": str(version.get("program_name") or "MAIN"),
        "revision": version.get("revision"),
        "ir_schema_version": version.get("ir_schema_version"),
        "ir_sha256": version.get("ir_sha256"),
        "ladder_sha256": version.get("ladder_sha256"),
        "artifacts": artifact_flags,
    }
    program_ir = context.program_ir
    if isinstance(program_ir, Mapping):
        from plc.ir import canonical_sha256
        from plc.static_analysis import dependency_edge_count
        result['ir_sha256'] = canonical_sha256(program_ir)
        networks = [
            {
                "id": str(network.get("id") or ""),
                "comment": str(network.get("comment") or "")[:200],
                "instruction_count": len(network.get("instructions") or []),
                "reads": list(network.get("reads") or [])[:40],
                "writes": list(network.get("writes") or [])[:40],
            }
            for network in (program_ir.get("networks") or [])[:100]
            if isinstance(network, Mapping)
        ]
        result.update(
            {
                "network_count": len(program_ir.get("networks") or []),
                "networks": networks,
                "networks_truncated": len(program_ir.get("networks") or []) > 100,
                "devices": _device_summary(program_ir),
                "timing": copy.deepcopy(program_ir.get("timing") or {}),
                "static_analysis": {
                    "counts": copy.deepcopy(
                        (program_ir.get("analysis") or {}).get("counts") or {}
                    ),
                    "rules_checked": list(
                        (program_ir.get("analysis") or {}).get("rules_checked") or []
                    ),
                    "dependency_node_count": len(
                        (program_ir.get("analysis") or {})
                        .get("dependency_graph", {})
                        .get("nodes", [])
                    ),
                    "dependency_edge_count": dependency_edge_count(program_ir.get("analysis")),
                    "findings": copy.deepcopy(
                        ((program_ir.get("analysis") or {}).get("findings") or [])[:30]
                    ),
                },
            }
        )
        current = _saved_ordered_program(context)
        if current is not None:
            result.update(coverage=current['coverage'], fb_calls=current['fb_calls'])
            details = {n['id']: n for n in current['raw_networks']}
            for network in networks:
                source = details.get(network['id'], {})
                network.update({key: source[key] for key in ('parse_status', 'unknown_record_indices',
                                'decoded_instruction_count', 'fb_call_indices') if key in source})
    return result


def _validate_current_program(
    context: ToolContext, _arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    mode = (context.version or {}).get('target_mode') or (context.analysis_source or {}).get('target_mode')
    if mode in {'fbd', 'sfc'} and context.native_snapshot is not None:
        from agent_runtime.native_tools import _read_fbd_project
        snapshot = (_read_fbd_project if mode == 'fbd' else _read_sfc_project)(context, {})
        issues = snapshot['model'].get('issues', [])
        return {'available': True, 'valid': False, 'status': 'unverified', 'target_mode': mode,
            'structural_checks_passed': not issues, 'issues': issues, 'gx_compile': 'not_run',
            'semantic_status': 'unverified', 'runtime_verified': False,
            'message': '已读取源码结构和接口；编译及执行语义需独立验证。'}
    if context.st_text is not None:
        from plc.st_validation import inspect_st_program
        st_context, sources = None, None
        if context.native_snapshot is not None:
            from gxw.st_program import project_context_snapshot
            from gxw.callable_sources import ProjectCallableSources
            selected = (context.version or {}).get('program_name') or (context.analysis_source or {}).get('program_name')
            st_context = project_context_snapshot(context.native_snapshot, selected)
            if selected:
                sources = ProjectCallableSources.from_project(context.native_snapshot, selected)
        return {**inspect_st_program(context.st_text, plc_model=context.plc_model,
                    hardware_context=(_confirmed_spec(context) or {}).get('hardware_profile'),
                    confirmed_spec=_confirmed_spec(context), project_context=st_context, callable_sources=sources),
                "version_id": context.version_id}
    # The ordered instruction IR is authoritative; a drawing model may be absent
    # when a rung cannot be drawn, and that must not disable the static checks.
    if context.program_ir is not None and (context.program_ir.get('source') or {}).get('format') in {
            'instruction_sequence_v1', 'instruction_sequence_v2'}:
        from plc.core import PLCCore
        report = dict(PLCCore().validate_project(context.program_ir, _confirmed_spec(context)))
        report.setdefault('status', 'passed' if report.get('valid') else 'failed')
        return {**report, 'version_id': context.version_id, 'plc_model': context.plc_model,
                'source_format': context.program_ir['source']['format'], 'native_compile': 'not_run',
                'runtime_verified': False}
    if not isinstance(context.ladder, Mapping):
        return {
            "available": False,
            "valid": False,
            "message": "当前没有可校验的梯形图版本。",
        }

    from inspection.engine import run_local_inspection

    report = run_local_inspection(
        context.ladder,
        report_type="program_review",
        request={"review_focus": "Agent 请求校验当前程序"},
        confirmed_spec=_confirmed_spec(context),
        plc_model=context.plc_model,
        base_version_id=context.version_id or None,
        trigger="agent_tool",
        depth="basic",
    )
    findings = []
    from plc.scan_diagnostics import SCAN_RULES
    for finding in (report.get("findings") or [])[:30]:
        if not isinstance(finding, Mapping):
            continue
        findings.append(
            {
                key: copy.deepcopy(finding.get(key))
                for key in (
                    "finding_id",
                    "id",
                    "code",
                    "severity",
                    "title",
                    "message",
                    "suggestion",
                    "rung_ids",
                    "devices",
                    *(("motion_diagnostic", "json_paths") if "motion_diagnostic" in finding else ()),
                    *(("addresses", "network_refs", "json_paths", "evidence")
                      if finding.get("code") in SCAN_RULES else ()),
                )
                if finding.get(key) not in (None, "", [])
            }
        )
    counts = {"error": 0, "warning": 0, "info": 0, "unverified": 0}
    motion = []
    for finding in report.get("findings") or []:
        severity = str((finding or {}).get("severity") or "").lower()
        if diagnostic := finding.get("motion_diagnostic"):
            motion.append(diagnostic)
            severity = diagnostic["severity"]
        if severity in counts:
            counts[severity] += 1
    from plc.validation import SUPPORTED_PLC_MODELS
    profile_available = context.plc_model in SUPPORTED_PLC_MODELS
    conditions_unverified = any(
        item.get('category') in {'device_applicability_unverified', 'instruction_constraints_unverified'} or
        item.get('constraint_status') == 'unverified' for item in report.get('findings', []))
    available = report.get("status") != "unsupported"
    status = ('failed' if counts['error'] else 'unverified'
              if counts['unverified'] or not profile_available or conditions_unverified or not available else 'passed')
    return {
        "available": available,
        "valid": status == 'passed',
        "status": status,
        "version_id": context.version_id,
        "plc_model": context.plc_model,
        "summary": str(report.get("summary") or ""),
        "counts": counts,
        "finding_count": len(report.get("findings") or []),
        "motion_diagnostics": motion,
        "findings": findings,
        "findings_truncated": len(report.get("findings") or []) > len(findings),
        "base_json_hash": report.get("base_json_hash")
        or (report.get("base") or {}).get("json_sha256"),
    }


def _saved_ordered_program(context):
    if context.native_snapshot is None or (context.program_ir.get('source') or {}).get('format') not in {
            'instruction_sequence_v1', 'instruction_sequence_v2'}:
        return None
    from gxw.offline_project import read_offline_project, read_ordered_program
    return read_ordered_program(read_offline_project(context.native_snapshot), context.program_ir['program_name'])


def _ladder_network_details(source, network):
    if 'unknown_record_indices' not in network:
        return {}
    return {'network_parse_status': network['parse_status'],
            'unknown_record_indices': network['unknown_record_indices'],
            'fb_calls': [source['fb_calls'][i] for i in network.get('fb_call_indices', [])]}


def _read_network(context: ToolContext, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    from plc.core import PLCCore
    if context.analysis_source is not None:
        raw = next((row for row in context.analysis_source["raw_networks"]
                    if row["id"] == arguments["network_id"]), None)
        if raw is None:
            raise ToolPreconditionError("NETWORK_NOT_FOUND", "快照中没有此 Network。",
                next_actions=({"tool": "get_current_program_info", "arguments": {"source_ref": arguments["source_ref"]}},))
        if context.program_ir is None:
            return {"network": copy.deepcopy(raw), "coverage": "raw_instructions_only"}
        network = PLCCore().read_network(context.program_ir, arguments["network_id"])
        payload = {"network": network, "raw_instructions": copy.deepcopy(raw["raw_instructions"]),
                   **_ladder_network_details(context.analysis_source, raw),
                   "coverage": copy.deepcopy(context.analysis_source["coverage"])}
        if raw.get("source_map"):
            # CSV-sourced networks keep their original row/step binding here; the
            # ordered IR itself carries execution order without native offsets.
            payload["source_map"] = copy.deepcopy(raw["source_map"])
        if raw.get("statements"):
            # Interline statement rows that preceded the first instruction.
            payload["statements"] = copy.deepcopy(raw["statements"])
        return payload
    network = PLCCore().read_network(
        _require_program_ir(context),
        str(arguments.get("network_id") or ""),
    )
    current = _saved_ordered_program(context)
    if current is not None:
        source = next(row for row in current['raw_networks'] if row['id'] == arguments['network_id'])
        return {'network': network, 'raw_instructions': source['raw_instructions'],
                **_ladder_network_details(current, source),
                'device_comments': {key: value for key, value in current['device_comments'].items()
                                    if key in set(network.get('reads', []) + network.get('writes', []))}}
    return {"network": network}


def _get_diagnostics(
    context: ToolContext, _arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    if context.st_text is not None or ((context.version or {}).get('target_mode')
            or (context.analysis_source or {}).get('target_mode')) in {'fbd', 'sfc'}:
        return _validate_current_program(context, {})
    from plc.core import PLCCore

    return {**dict(PLCCore().validate_project(_require_program_ir(context), _confirmed_spec(context))),
            "evidence_kind": "static_program_check", "runtime_verified": False}


def _validate_project(
    context: ToolContext, arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    if arguments.get('native') is True:
        from application.native_validation import validate_native_snapshot
        snapshot = context.native_snapshot if context.native_snapshot is not None else context.fbd_baseline
        if snapshot is None or not context.version_id:
            raise ValueError('原生检查需要绑定当前版本已保存的 GXW 快照；仅有源码或 CSV 不足以启动原生检查。')
        result = validate_native_snapshot(snapshot,
            project_id=context.project_id, version_id=context.version_id,
            program=arguments.get('program') or (context.version or {}).get('program_name'),
            expected_cpu=context.plc_model if (context.version or {}).get('target_mode') in {'ladder','st','sfc'} else None,
            target_mode=(context.version or {}).get('target_mode'), st_text=context.st_text,
            program_ir=context.program_ir, sfc_graph=context.sfc_graph)
        if result.get('status') == 'unsupported':
            from agent_runtime.tool_errors import ToolPreconditionError
            raise ToolPreconditionError(result['code'], result['message'],
                                        details={key: result[key] for key in
                                                       ('status', 'capability', 'availability', 'alternatives') if key in result})
        return result
    if 'program' in arguments:
        raise ValueError('program 仅用于 native=true 的原生检查上下文。')
    if context.st_text is not None or ((context.version or {}).get('target_mode')
            or (context.analysis_source or {}).get('target_mode')) in {'fbd', 'sfc'}:
        return _validate_current_program(context, {})
    from plc.core import PLCCore

    return dict(
        PLCCore().validate_project(
            _require_program_ir(context),
            _confirmed_spec(context),
        )
    )


def _compile_project(
    context: ToolContext, _arguments: Mapping[str, Any]
) -> Dict[str, Any]:
    if (context.version or {}).get('target_mode') == 'sfc':
        return {'compiled': False, 'status': 'not_run',
                'message': 'SFC 子程序使用原生 validate_project(native=true) 编译与检查。'}
    if context.st_text is not None:
        return {"compiled": False, "status": "unverified", "artifacts": ["st"],
                "message": "ST 源码已保存；本地静态检查不能替代 GX Works2 编译。",
                "validation": _validate_current_program(context, {})}
    from plc.core import PLCCore
    from plc.validation import ValidationProfileUnavailableError

    core = PLCCore()
    program = _require_program_ir(context)
    if (program.get('source') or {}).get('format') in {'instruction_sequence_v1', 'instruction_sequence_v2'}:
        return {'compiled': False, 'status': 'not_run', 'artifacts': ['ir', 'json', 'svg', 'gxw'],
                'message': '有序指令源码可离线检查和写回；GX Works2 编译需显式原生验证。',
                'validation': core.validate_project(program, _confirmed_spec(context))}
    try:
        compiled = core.compile_project(program)
    except ValidationProfileUnavailableError:
        return {"compiled": False, "status": "unverified", "artifacts": [],
                "message": "当前型号缺少本地校验规则，未执行本地编译；需要独立的原生工程检查。",
                "validation": core.validate_project(program, _confirmed_spec(context))}
    return {
        "compiled": True,
        "artifacts": sorted(compiled.get("artifacts") or {}),
        "hashes": copy.deepcopy(compiled.get("hashes") or {}),
    }


def _patch_program(context: ToolContext, arguments: Mapping[str, Any], *, generation_handoff=None) -> Dict[str, Any]:
    from plc.core import PLCCore
    from plc.ir import canonical_sha256

    program = _require_program_ir(context)
    patch = arguments.get("patch")
    if not isinstance(patch, Mapping):
        raise ValueError("patch 必须是 JSON 对象。")
    if "save_policy" in arguments:
        policy = arguments["save_policy"]
        if "save_policy" in patch and patch["save_policy"] != policy:
            raise ToolPreconditionError("INVALID_ARGUMENTS",
                "save_policy 与 patch.save_policy 的值冲突，请只提供一处或使两处相同。")
        patch = {**patch, "save_policy": policy}
    if (program.get('source') or {}).get('format') in {'instruction_sequence_v1', 'instruction_sequence_v2'}:
        from application.gxw_files import ladder_patch_candidate
        return ladder_patch_candidate(context, patch, generation_handoff=generation_handoff)
    if not isinstance(context.version, Mapping):
        raise ValueError("当前没有绑定候选补丁的基础版本。")
    patch = copy.deepcopy(dict(patch))
    patch.setdefault("base_revision", program.get("revision"))
    patch.setdefault("base_ir_sha256", canonical_sha256(program))
    patch.setdefault("target_revision", int(program.get("revision") or 0) + 1)
    core = PLCCore()
    confirmed_spec = copy.deepcopy(_generation_spec(context))
    candidate = dict(core.patch_program(program, patch, confirmed_spec))
    from application.spec_document import project_acceptance_cases, project_behavior_cpu
    from plc.ir import ir_to_ladder
    from simulator.io_example import check_independent_acceptance
    behavior = check_independent_acceptance(ir_to_ladder(candidate["candidate_ir"]),
        project_behavior_cpu(context.project, context.plc_model),
        project_id=context.project_id, confirmed_spec=confirmed_spec,
        loaded_cases=project_acceptance_cases(context.project, context.plc_model))
    from application.source_plan import attach_source_check
    validation = {}
    attach_source_check(validation, confirmed_spec, "ladder", model=candidate["candidate_ir"])
    compiled = core.compile_project(candidate["candidate_ir"])
    from application.confirmed_generation_context import direct_history_fields
    handoff = direct_history_fields((context.version or {}).get('generation_handoff'))
    handoff.update(copy.deepcopy(generation_handoff or {}))
    action = {
        "type": "accept_candidate_patch",
        "project_id": context.project_id,
        "project_name": str(context.project.get("name") or "未命名项目"),
        "base_version_id": context.version_id,
        "candidate_id": candidate["candidate_id"],
        "base_revision": candidate["base_revision"],
        "base_ir_sha256": candidate["base_ir_sha256"],
        "target_revision": candidate["target_revision"],
        "candidate_ir_sha256": candidate["candidate_ir_sha256"],
        "confirmed_spec_hash": (
            canonical_sha256(confirmed_spec) if confirmed_spec is not None else None
        ),
        "diff": copy.deepcopy(candidate["diff"]),
        "diagnostics": copy.deepcopy(candidate["diagnostics"]),
        "artifact_hashes": copy.deepcopy(compiled.get("hashes") or {}),
        "_candidate_ir": copy.deepcopy(candidate["candidate_ir"]),
        "_confirmed_spec": confirmed_spec,
        "_behavior_result": behavior,
        "maintainability_review": copy.deepcopy(candidate.get("maintainability_review")),
        "_generation_handoff": handoff or None,
    }
    return {
        "requires_confirmation": True,
        "message": "候选补丁已通过确定性校验和临时编译，等待用户查看差异。",
        **validation,
        "maintainability_review": copy.deepcopy(candidate.get("maintainability_review")),
        "generation_handoff": copy.deepcopy(generation_handoff),
        "behavior_result": behavior,
        **({"program_size": compiled["program_size"]} if "program_size" in compiled else {}),
        "candidate_id": candidate["candidate_id"],
        "diff": copy.deepcopy(candidate["diff"]),
        "diagnostics": copy.deepcopy(candidate["diagnostics"]),
        "pending_action": action,
    }
