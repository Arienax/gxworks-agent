# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Coordinate static checks, isolated GX3 writes, and headless native receipts."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from agent_runtime.tool_errors import ToolPreconditionError
from application.engineering_delivery import gx3_delivery, gx3_file_id, native_compile_summary
from gx3.fbd_catalog import fbd_capability
from gx3.models import GX3ProtectionError
from application.gx3_inspection import _fbd_node, _part, _select_source, _short, _size
from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT, SIMULATOR_SCENARIO_TIMEOUT_RANGE
from plc.scenario_evidence import assertion_coverage, scenario_outcome, step_assertions


_STATIC = "gx3_strict 静态预检用于定位问题。交付前请用 GX Works3 原生编译并冷重开。"
_LD_STATIC = "静态检查覆盖梯形图 JSON 和 LDDB 回读。原生结果需编译和冷重开确认。"
_MLD_STATIC = "扩展梯级按 bodyMLD 指令流预检。助记符、标签绑定和操作数适用性由 GX Works3 原生编译确认。"
_KEEP_LANGUAGE = "保持工程和各 POU 的指定语言，变更语言须先报告限制并经用户确认。"
LD_CREATE_GUIDANCE = (
    '带声明或自定义 FB 的梯形图工程分两步提交。先用 create_gx3_project(language="ladder") 建空工程，'
    '再用返回的 gx3_ref 和另一个新 output_path 调用 edit_gx3_project，按需传入 structs、global_labels、'
    'local_labels、new_pous（LD FB 保持 language="ladder"）及 ld_rungs。主程序梯级移到 ld_rungs.rungs。')
_STALE = "离线修改后编译态为 stale。请调用 compile_gx3_project 编译并冷重开。"
_NATIVE = "原生编译与冷重开依据回执中的阶段状态。PLC 现场运行尚未验证。"
_FBD_STATIC = "FBD/LD 静态编写上下文使用目标 CPU 的块目录。交付前须通过 GX Works3 原生编译和冷重开。"
_COMMENT_SAMPLE_SIZE = 16
_EDIT_CHECK_BYTES = 4650


def _scenario_coverage(project, xref, receipt):
    from gx3.devices import split_device

    inputs, outputs = set(), set()
    for device, references in xref["devices"].items():
        address = split_device(project["cpu"], device)
        if address is None or address[0] not in {"X", "Y"} or address[2] is not None:
            continue
        accesses = {ref["access"] for ref in references if not ref.get("address_uncertain")}
        if address[0] == "X" and accesses & {"read", "read_write"}:
            inputs.add(device)
        if address[0] == "Y" and accesses & {"write", "read_write"}:
            outputs.add(device)
    stimuli = defaultdict(set)
    for writes in receipt.completed_writes:
        for device in writes.keys() & inputs:
            stimuli[device].add(writes[device])
    observed = {device for step in receipt.steps for device in step.values}

    def ordered(devices):
        return sorted(devices, key=lambda device: split_device(project["cpu"], device)[1])

    exercised = ordered(device for device, values in stimuli.items() if values == {0, 1})
    constant = ordered(device for device, values in stimuli.items() if len(values) == 1)
    unexercised = ordered(inputs - stimuli.keys())
    warnings = []
    if constant:
        warnings.append("以下输入在已完成步骤中只写入一个电平，故障或切换方向尚待验证：" + "、".join(constant))
    if unexercised:
        warnings.append("以下程序输入未在已完成步骤中写入，尚待故障或切换激励：" + "、".join(unexercised))
    if not project["sources"] or any(source["language"] == "FBD" or source["analysis_state"].status != "checked"
                                    for source in project["sources"]):
        warnings.append("部分源码或 I/O 读写方向未能确认，统计仅涵盖已识别的引用。")
    return dict(exercised_inputs=exercised, constant_inputs=constant, unexercised_inputs=unexercised,
                unexercised_outputs=ordered(outputs - observed), coverage_warnings=warnings)


def _native_summary(compiled):
    row = compiled["compile"]
    return native_compile_summary(**{key: row.get(key) for key in
                                    ("errors", "warnings", "check_warnings", "check_program_enabled")})


def _check_warning_evidence(compiled):
    row = compiled["compile"]
    count = row["check_warnings"] if row["check_program_enabled"] else None
    if count:
        return [f"GX Works3 原生程序检查报告了 {count} 条 check_warnings；当前原生接口只返回计数不返回逐行文本，"
                "可结合 static_diagnostics 或各 ST 预检中的 bit_write_review 排查多处赋值，在 GX Works3 中复核原文。"]
    return []


def _comment_sample(rows):
    texts = defaultdict(set)
    for row in rows:
        address, text = row["device"], row["text"]
        if address and not address.startswith("unknown_devcode:") and isinstance(text, str) and text:
            texts[address].add(text)
    return dict(islice(((device, next(iter(values))) for device, values in texts.items() if len(values) == 1),
                       _COMMENT_SAMPLE_SIZE))


def _statement_ids(project):
    return {(source["member"], block["id"]) for source in project["sources"] if source["language"] == "LD"
            for block in source.get("blocks", ()) if block.get("comment")}


def _comment_receipt(project, *, writes_source, old_statements=()):
    orphans = set(project["non_native_comment_members"])
    device_count = sum(bool(row["text"]) for row in project["comments"] if row["member"] not in orphans)
    result = dict(rung_comment_count=len(_statement_ids(project).difference(old_statements)),
                  device_comment_count=device_count)
    if writes_source and device_count == 0:
        result["comment_warnings"] = ["工程没有已登记的软元件注释。交付时请用 device_comments 为用到的软元件填写中文短注释。"]
    return result


@contextmanager
def _native_adapter():
    from filelock import Timeout
    from gxworks3.adapter import GxWorks3Adapter, GxWorks3Error
    from shared.gx3_access import native_operation

    try:
        with native_operation():
            yield GxWorks3Adapter()
    except Timeout as error:
        raise ToolPreconditionError("GXWORKS3_BUSY", "另一个 GX Works3 无头操作仍在运行，请稍后重试。") from error
    except GxWorks3Error as error:
        if error.code in {"installation_unavailable", "adapter_unavailable"}:
            raise ToolPreconditionError("GXWORKS3_UNAVAILABLE", "请安装 GX Works3 并构建无头适配器。") from error
        if error.pou_download is not None:
            raise ToolPreconditionError(error.code, _pou_download_message(error.pou_download),
                                        details={"pou_download": _pou_download_summary(error.pou_download)}) from error
        limit = 1000 if error.code == "invalid_ladder_import" else 220
        raise ToolPreconditionError(error.code, _short(str(error), limit)) from error


def _cpu(model):
    from plc.target_identity import PLATFORM_GXWORKS2, gx3_target_identity, target_platform

    identity = gx3_target_identity(model)
    if identity:
        return identity[1]
    if target_platform(model) == PLATFORM_GXWORKS2:
        raise ToolPreconditionError("GX3_CPU_REQUIRED", "这是 GX Works2 CPU，请使用 create_project 或 inspect_gxw_project。",
                                    next_actions=({"tool": "create_project"}, {"tool": "inspect_gxw_project"}))
    raise ToolPreconditionError("GX3_CPU_REQUIRED", "请指定受支持的 GX Works3 CPU，例如 FX5U 或 R04CPU。")


def _new_destination(path, suffix):
    candidate = path.with_name(path.stem + "." + suffix + ".gx3")
    if len(candidate.name) > 240 or candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(suffix + "-" + uuid4().hex + ".gx3")
    return candidate


def _output_exists(path):
    return ToolPreconditionError("GX3_OUTPUT_EXISTS",
        "输出已存在，未覆盖。请将 output_path 或编译的 save_output_path 改为新路径。"
        "已发布的请求先按原 request_key 查询，重新发布用新 request_key。",
        details={"suggested_output_path": str(_new_destination(path, "new"))})


def _output_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or path.suffix.casefold() != ".gx3":
        raise ToolPreconditionError("GX3_OUTPUT_PATH_INVALID", "请指定一个新的 .gx3 绝对路径。")
    path = path.parent.resolve() / path.name
    if path.exists() or path.is_symlink():
        raise _output_exists(path)
    return path


def _publish_artifact(raw, output):
    from gxworks3.adapter import publish_new_gx3

    try:
        publish_new_gx3(raw, output)
    except FileExistsError as error:
        raise _output_exists(output) from error


def _action(tool, arguments=None, *, required=()):
    action = dict(tool=tool, arguments=arguments or {})
    if required:
        action["required_arguments"] = list(required)
    return action


def _ld_create_actions(cpu, edit_fields):
    model = {"plc_model": cpu} if isinstance(cpu, str) and 0 < len(cpu) <= 100 else {}
    return [_action("create_gx3_project", dict(model, language="ladder"),
                    required=("output_path",) if model else ("plc_model", "output_path")),
            _action("edit_gx3_project", required=("gx3_ref", "output_path", *edit_fields))]


def _ld_create_error(cpu, fields, *, has_rungs=False, reason=""):
    edits = [key for key in ("structs", "global_labels", "local_labels", "new_pous") if key in fields]
    if has_rungs or "ld_rungs" in fields or "initial_rungs" in fields:
        edits.append("ld_rungs")
    return ToolPreconditionError("INVALID_ARGUMENTS", reason + LD_CREATE_GUIDANCE + _KEEP_LANGUAGE,
                                 next_actions=_ld_create_actions(cpu, edits))


def _has_ld_pou(arguments):
    pous = arguments.get("new_pous")
    return isinstance(pous, (list, tuple)) and any(
        isinstance(pou, dict) and pou.get("language") == "ladder" for pou in pous)


def ladder_argument_error(name, arguments, error):
    """Keep LD recovery available even when malformed input never reaches the handler."""
    message = str(error)
    if name == "create_gx3_project" and arguments.get("language") == "ladder":
        if arguments.keys() & {"structs", "global_labels", "local_labels", "new_pous", "ld_rungs"}:
            return _ld_create_error(arguments.get("plc_model"), arguments, reason=message + " ")
        action = _action(name, {"language": "ladder"}, required=("plc_model", "output_path"))
    elif name == "edit_gx3_project" and (_has_ld_pou(arguments) or "ld_rungs" in arguments):
        if message.startswith("arguments.new_pous") and _has_ld_pou(arguments):
            message += (' LD new_pous 只接受普通 FB，需 name、pou_type="function_block"、language="ladder"、'
                        'local_labels 和 rungs。现有 LD Program 的梯级用 ld_rungs。')
        binding = "path" if "path" in arguments else "gx3_ref"
        fields = [key for key in ("new_pous", "ld_rungs") if key in arguments]
        action = _action(name, required=(binding, "output_path", *fields))
    elif name == "validate_gx3_ladder":
        action = _action(name, required=("plc_model", "rungs"))
    else:
        return None
    return ToolPreconditionError("INVALID_ARGUMENTS", f"{message} {_KEEP_LANGUAGE}", next_actions=[action])


def _compile_action(entry, path=None):
    path = path or entry.path
    arguments = dict(gx3_ref=entry.ref)
    if path is not None:
        arguments["save_output_path"] = str(_new_destination(path, "compiled"))
    return _action("compile_gx3_project", arguments, required=() if path else ("save_output_path",))


def _context(entry=None, source=None, device_points=None):
    context = dict(device_points=device_points or {})
    if entry is not None:
        context.update(entry.st_context.for_source(source))
        # A sighting in the source, device memory, or comments is evidence of use.
        # It does not establish valid addresses or extend the CPU allocation.
        context["observed_devices"] = entry.observed_devices
    return context


def _declarations(structs, global_labels, local_labels, new_pous):
    return {key: value for key, value in (
        ("structs", structs), ("global_labels", global_labels), ("local_labels", local_labels), ("new_pous", new_pous)
    ) if value}


def _draft(cpu, context, declarations):
    if not declarations:
        return context
    from gx3.st_context import draft_context
    from gxworks3.project_xml import preflight_st_declarations

    try:
        preflight_st_declarations(cpu, context, **declarations)
        return draft_context(context, **declarations)
    except GX3ProtectionError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        raise ToolPreconditionError("invalid_declarations", _short(str(error), 220)) from error


def _inspect_new_pou(spec, cpu, context):
    if spec.get("language") == "ladder":
        raise ToolPreconditionError("INVALID_ARGUMENTS", "请用 edit_gx3_project.new_pous 新建梯形图 FB。")
    from plc.st_references import STAnalysis
    from plc.st_validation import inspect_analysis

    scope = dict(context, selected_source=spec["name"], unresolved_locals=())
    analysis = STAnalysis(spec["st_text"], cpu, project_context=scope)
    report = inspect_analysis(analysis, require_pou_body=True)
    for row in report["findings"]:
        row["pou"] = spec["name"]
    for row in report["repeated_bit_writes"]:
        row["pou"] = spec["name"]
    return report


def _inspect(text, cpu, language, context, new_pous=()):
    from plc.st_references import STAnalysis
    from plc.st_validation import inspect_analysis

    analysis = STAnalysis(text, cpu, language=language, project_context=context)
    report = inspect_analysis(analysis, native_block=True)
    for spec in new_pous:
        other = _inspect_new_pou(spec, cpu, context)
        report["findings"].extend(other["findings"])
        report["repeated_bit_writes"].extend(other["repeated_bit_writes"])
        for key, count in other["counts"].items():
            report["counts"][key] += count
        for key in ("status", "syntax"):
            if other[key] == "failed" or report[key] == "passed":
                report[key] = other[key]
    return report


def _prepare_st(text, cpu, language, context, declarations, *, fresh, budget=4300):
    """Validate the same executable block and native label tables used by create."""
    from gx3.st_generation import lower_local_writes, split_local_declarations

    changes = []
    if fresh:
        text, declarations = split_local_declarations(text, cpu, declarations, changes)
    draft = _draft(cpu, context, declarations)
    report = _inspect(text, cpu, language, draft, declarations.get("new_pous", ()))
    if fresh and report["status"] == "passed" and report["repeated_bit_writes"]:
        rewrites = []
        lowered, updated = lower_local_writes(text, cpu, declarations, rewrites)
        if lowered != text:
            # A warning reduction is optional. Do not replace a checked program
            # if the CPU cannot bind the generated labels or conversions.
            try:
                revised = _draft(cpu, context, updated)
            except ToolPreconditionError as error:
                if error.code != "invalid_declarations":
                    raise
            else:
                checked = _inspect(lowered, cpu, language, revised, updated.get("new_pous", ()))
                if checked["status"] == "passed" and checked["counts"]["warning"] <= report["counts"]["warning"]:
                    text, declarations, draft, report = lowered, updated, revised, checked
                    changes.extend(rewrites)
    result = _summary(report, draft, budget=budget)
    if changes:
        result["source_corrections"] = changes
    return text, declarations, draft, result


def _import_declarations(raw, cpu, declarations, evidence):
    with TemporaryDirectory(prefix="gx3-declarations-") as work:
        source, saved = Path(work) / "source.gx3", Path(work) / "declarations.gx3"
        source.write_bytes(raw)
        with _native_adapter() as adapter:
            receipt = adapter.import_project_declarations(source, saved, plc_model=cpu, **declarations)
        if receipt.import_version is not None:
            evidence["declaration_import_version"] = asdict(receipt.import_version)
        return saved.read_bytes()


def _diagnostic(row, cpu, context):
    from plc.target_identity import SERIES_IQF, SERIES_IQR, gx3_target_identity

    code = row["code"]
    series = gx3_target_identity(cpu)[0]
    fx5 = series == SERIES_IQF
    citation = row.get("manual_citation")
    fix = row.get("suggested_fix")
    if code in {"GX3_MIXED_WORD_INT", "GX3_ASSIGNMENT_TYPE", "GX3_IMPLICIT_INT_REAL", "GX3_FB_OUTPUT_ASSOCIATION"}:
        citation = citation or {SERIES_IQF: "JY997D55701-M PDF pp. 51–53, 61–62",
                                SERIES_IQR: "SH-081265ENG-R PDF pp. 55–58, 67–68"}.get(series)
    elif code in {"GX3_DEVICE_UNAVAILABLE", "GX3_LST_UNALLOCATED", "GX3_LST_ALLOCATION_COVERAGE"}:
        citation = citation or {SERIES_IQF: "JY997D55401-AG PDF pp. 58–67",
                                SERIES_IQR: "SH-082488ENG-J PDF pp. 422–439"}.get(series)
        device = row.get("device", "").split(".")[0]
        if fx5 and device == "M8000":
            fix = "用 SM400 表示常 ON，或用 SM8000 表示 FX 兼容 RUN 监视。"
        elif fx5 and device == "D8000":
            fix = "核对看门狗功能及 FX 兼容 SD8000 映射。"
        fix = fix or "按目标 CPU 的软元件表选择同功能地址，并检查工程分配。"
    elif code == "GX3_OUTHS_UNAVAILABLE":
        citation = "SH-081266ENG-AF PDF pp. 174–175"
    elif code == "ST_SYNTAX" and not fix:
        fix = "从该位置检查 ST 语句、分号和成对的括号或结束关键字。"
    elif code in {"ST_LABEL_COVERAGE", "ST_BINDING", "ST_DEVICE_BINDING_COVERAGE"}:
        fix = "将 local_labels、global_labels、structs、new_pous 随正文预检，核对所属 POU、下标和类型。"
    diagnostic = dict(code=code, severity=row["severity"], line=row.get("line"), column=row.get("column"),
                      message=_short(row["message"], 170), manual_ref=citation,
                      suggestion=_short(fix or "核对该位置的类型、操作数或指令形式，再做原生编译。", 155))
    diagnostic.update({key: row[key] for key in ("offset", "end_offset", "access", "binding", "repair_scope", "pou")
                       if key in row})
    if row.get("device") in context.get("observed_devices", ()):
        diagnostic["observed_in_project"] = True
    return diagnostic


def _severity(row):
    return {"error": 0, "warning": 1, "unverified": 2}.get(row["severity"], 3)


def _write_review(writes, budget):
    if not writes:
        return {}
    targets = _part(writes, 32, lambda row: row, budget=budget)
    return dict(bit_write_review=dict(
        target_count=len(writes), targets=targets,
        truncated=len(targets) < len(writes) or any(row["count"] > len(row["lines"]) for row in targets),
        message="同一 ST 块内的 BOOL 多处赋值，按目标列出行号。[*] 汇总动态下标，请核对是否同一元素及写入顺序。"
                "这是静态线索，与原生警告分开统计。"))


def _summary(report, context, *, limit=30, budget=4300):
    rows = sorted(report["findings"], key=_severity)
    diagnostics = _part(rows, limit, lambda row: _diagnostic(row, report["plc_model"], context), budget=budget)
    return dict(plc_model=report["plc_model"], dialect=report["dialect"], language=report["evidence"]["language"],
                status=report["status"], syntax=report["syntax"], diagnostic_count=len(rows),
                diagnostics=diagnostics, truncated=len(diagnostics) < len(rows),
                **_write_review(report.get("repeated_bit_writes"), min(budget, 2600)),
                **{f"{key}_count": count for key, count in report["counts"].items()})


def _trim_arrays(result, arrays, *, max_bytes, keep_first=False):
    for owner, key in arrays:
        values = owner.get(key)
        while values and (not keep_first or len(values) > 1):
            if _size(result) <= max_bytes:
                return
            values.pop()
            if key in {"diagnostics", "rung_summaries", "targets", "source_corrections"}:
                owner["truncated"] = True
                if "static_summary" in result:
                    result["static_summary"]["details_truncated"] = True


def _edit_static_evidence(checks, ld_check):
    # The separately reported ladder plan counts as one check, regardless of rung count.
    all_checks = [*checks, ld_check] if ld_check is not None else checks
    errors = sum(check["error_count"] for check in all_checks)
    warnings = sum(check.get("warning_count", 0) for check in all_checks)
    unverified = sum(check.get("unverified_count", 0) for check in all_checks)

    def compact(check):
        # _part charges one extra byte per item and stops at the first that does not fit.
        arrays = [(check.get("bit_write_review", {}), "targets"), (check, "source_corrections"), (check, "diagnostics")]
        _trim_arrays(check, arrays, max_bytes=_EDIT_CHECK_BYTES - 1)
        return check

    visible = _part(checks, 30, compact, budget=_EDIT_CHECK_BYTES)
    omitted = len(visible) < len(checks)
    summary = dict(
        status="failed" if errors else "unverified" if unverified or not all_checks else "passed",
        errors=errors, warnings=warnings, unverified=unverified, checked_blocks=len(all_checks),
        details_truncated=omitted or any(check.get("truncated") or check.get("bit_write_review", {}).get("truncated")
                                         for check in all_checks))
    evidence = dict(static_checks=visible, static_check_count=len(checks), static_checks_truncated=omitted,
                    static_summary=summary)
    if ld_check is not None:
        evidence["ladder_static_check"] = ld_check
    return evidence


def _select_edit_source(entry, kind, selector=None):
    if selector is not None:
        source, summary = _select_source(entry, selector, kind)
        if kind in {"ld", "inline_st"} and selector.casefold() not in {
                source["name"].casefold(), source["member"].casefold(), summary["source_id"].casefold()}:
            raise ToolPreconditionError("GX3_SOURCE_NOT_FOUND", "请用梯形图来源的 source_id 或 POU 名称选定正文。")
        return source, summary
    language = "ST" if kind == "st" else "LD"
    matches = [(source, summary) for source, summary in zip(entry.project["sources"], entry.sources)
               if source["language"] == language]
    if len(matches) == 1:
        return matches[0]
    choices = _part([summary for _, summary in matches], 12,
                    lambda row: dict(source_id=row["source_id"], pou=row["pou"]))
    raise ToolPreconditionError("GX3_SOURCE_AMBIGUOUS" if matches else "GX3_SOURCE_NOT_FOUND",
                                "请从来源清单选择唯一的 source_id。",
                                details=dict(sources=choices, total_sources=len(matches)),
                                next_actions=(_action("inspect_gx3_project", {"path": str(entry.path)} if entry.path else {}),))


def _block_id(source, kind, selector=None):
    from gx3.metadata import normalize_guid

    if kind == "inline_st":
        ids = list(source.get("inline_st", {}))
    else:
        ids = [row["id"] for row in source.get("blocks", ()) if kind == "st" or row["kind"] == "rung"]
    wanted = normalize_guid(selector) if selector is not None else None
    if wanted in ids or wanted is None and len(ids) == 1:
        return wanted or ids[0]
    raise ToolPreconditionError("GX3_BLOCK_AMBIGUOUS" if wanted is None and ids else "GX3_BLOCK_NOT_FOUND",
                                "请指定来源中已有的 block_id。",
                                details=dict(block_ids=ids[:30], total_blocks=len(ids)))


def _pou_download_summary(download):
    return dict(status=download.status, code=download.code,
                definition_only=_part(download.definition_only, 20, lambda name: _short(name, 130), budget=650),
                definition_only_count=len(download.definition_only),
                missing=_part(download.missing, 20, lambda name: _short(name, 130), budget=650),
                missing_count=len(download.missing), required_count=len(download.required),
                method=download.call.method if download.call else None,
                hresult=download.call.hresult if download.call else None,
                return_code=download.call.return_code if download.call else None)


def _pou_download_message(download):
    if download.status == "unsupported":
        return "FB/FUN 下载列表布局尚未确认，下载文件未验证。"
    if download.missing:
        return "CPU 参数仍引用缺少可下载代码的 FB/FUN 文件。"
    return "GX Works3 无头适配器无法核对 CPU 参数引用的 FB/FUN 下载文件。"


def _compile_result(receipt):
    compile = {key: getattr(receipt.compile, key) for key in
               ("status", "compiled_before", "compiled_after", "errors", "warnings", "check_warnings")}
    compile["check_program_enabled"] = receipt.compile.check_program
    cold = receipt.cold_reopen
    pous = _part(list(cold.pous), 20, lambda value: _short(value, 130), budget=650)
    cold_reopen = dict(status=cold.status, compiled=cold.compiled, cpu=_short(cold.cpu, 100),
                       pous=pous, total_pous=len(cold.pous), comment_visibility=asdict(cold.comment_visibility))
    passed = receipt.status == compile["status"] == cold.status == "passed" and compile["errors"] == 0 and cold.compiled is True
    result = dict(status="passed" if passed else "failed", code=receipt.code or (None if passed else "cold_verification_failed"),
                  compile=compile, save=dict(status=receipt.save.status), cold_reopen=cold_reopen)
    if receipt.import_version is not None:
        result["import_version"] = asdict(receipt.import_version)
    if receipt.fb_conversion is not None:
        result["fb_conversion"] = receipt.fb_conversion
    if receipt.ladder_fb_calls is not None:
        result["ladder_fb_calls"] = receipt.ladder_fb_calls
    if receipt.readback_diff is not None:
        result["readback_diff"] = receipt.readback_diff
    download = receipt.pou_download
    if download.status != "skipped":
        result["pou_download"] = _pou_download_summary(download)
        if download.status == "failed" or (download.status == "unsupported" and passed):
            result["message"] = _pou_download_message(download)
    return result


def _resolve_fbd_capability(model):
    from gxworks3.finder import find_gxworks3

    cpu = _cpu(model)
    installation = find_gxworks3()
    version = installation.executable_version if installation else None
    capability = fbd_capability(cpu, version)
    if not capability["available"]:
        raise ToolPreconditionError("GX3_FBD_CPU_UNSUPPORTED", capability["message"], details={"capability": capability})
    return capability


def _fbd_target(entry, source, worksheet_id, canvas_index):
    from gx3.metadata import normalize_guid, pou_names

    if source is None:
        matches = [(row, summary) for row, summary in zip(entry.project["sources"], entry.sources)
                   if row["language"] == "FBD"]
        if len(matches) != 1:
            raise ToolPreconditionError(
                "GX3_FBD_SOURCE_REQUIRED", "请从工程清单指定一个 FBD/LD source_id。",
                details={"sources": _part([summary for _, summary in matches], 12, lambda row: row)},
                next_actions=(_action("inspect_gx3_project", {"path": str(entry.path)} if entry.path else {}),))
        body, summary = matches[0]
    else:
        body, summary = _select_source(entry, source, "fbd")
    sheets = body.get("worksheets")
    if sheets is None:
        raise ToolPreconditionError("GX3_FBD_SOURCE_UNREADABLE", "无法读取所选 FBD/LD 来源。")
    matches = [row for row in sheets if worksheet_id in (None, row["id"])]
    if len(matches) != 1 and (sheets or worksheet_id is not None):
        raise ToolPreconditionError("GX3_FBD_WORKSHEET_REQUIRED", "请指定该来源中唯一的 worksheet_id。",
                                    details={"worksheet_ids": [row["id"] for row in sheets[:30]]})
    sheet = matches[0] if matches else None
    if not 0 <= canvas_index < (len(sheet["canvases"]) if sheet is not None else 1):
        raise ToolPreconditionError("GX3_FBD_CANVAS_INVALID", "所选工作表没有该 canvas_index。")
    metadata = entry.project["metadata"]
    names = pou_names(metadata, (normalize_guid(sheet["id"]),)) if sheet is not None else []
    program = names[0] if len(names) == 1 else None
    return body, summary["source_id"], sheet, program


def _fbd_canvas(sheet, index):
    if sheet is None:
        return None
    return {field: [row for row in sheet[field] if row["canvas_index"] == index] for field in ("nodes", "wires")}


def _fbd_snapshot(source_id, sheet, program, canvas_index):
    canvas = _fbd_canvas(sheet, canvas_index)
    rows = canvas["nodes"] if canvas else []
    nodes = _part(rows, 30, _fbd_node, budget=1900)
    return dict(source_id=source_id, program=program, worksheet_id=sheet["id"] if sheet else None,
                canvas_index=canvas_index, nodes=nodes, total_nodes=len(rows), truncated=len(nodes) < len(rows))


def _fbd_cold_layout(canvas, layout, assigned_ids, symbol_edits, untouched_node_ids):
    nodes = {row["local_id"]: row for row in canvas["nodes"]}
    node_fields = ("kind", "position", "width", "height", "execution_order")
    geometry = all(ident in nodes and all(nodes[ident][field] == row[field] for field in node_fields)
                   for row in layout["nodes"] for ident in (assigned_ids[row["key"]],))
    resolved = {(row["source"], row["target"], row["source_anchor"], row["target_anchor"], tuple(row["positions"])): row
                for row in canvas["wires"] if row["resolved"]}
    wires = True
    for row in layout["wires"]:
        wire = resolved.get((assigned_ids[row["source"]], assigned_ids[row["target"]], row["source_anchor"],
                             row["target_anchor"], tuple(row["positions"])))
        if wire is None or any(row[field] is not None and wire[field] != row[field]
                               for field in ("source_port", "target_port")):
            wires = False
            break
    symbols = all(row["node"] in nodes and nodes[row["node"]].get("symbol") == row["symbol"] for row in symbol_edits)
    untouched = all(ident in nodes for ident in untouched_node_ids)
    return dict(node_geometry_matches=geometry, wire_routes_match=wires, symbol_edits_match=symbols,
                untouched_nodes_present=untouched, retained_node_count=len(untouched_node_ids),
                total_nodes=len(nodes), total_wires=len(canvas["wires"]))


class GX3Authoring:
    def __init__(self, inspection):
        self.inspection = inspection
        self.compile_requests = None

    def invoke(self, name, arguments):
        from gx3.models import GX3FormatError

        try:
            result = getattr(self, name)(**arguments)
        except GX3ProtectionError as error:
            raise ToolPreconditionError(error.code, str(error)) from None
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240)) from error
        except ToolPreconditionError as error:
            evidence = error.details
            if "static_summary" in evidence:
                # payload() flattens details. Keep the existing fields and expose the summary under error.details too.
                evidence["details"] = {"static_summary": evidence["static_summary"]}
                envelope = {"ok": False, "tool": name, "error": error.payload()}
                max_bytes = 7400 - (_size(envelope) - _size(evidence))
                self._trim_result(name, evidence, max_bytes=max_bytes)
                if "ladder_static_check" in evidence and _size(evidence) > max_bytes:
                    ladder = evidence["ladder_static_check"]
                    fields = ("plc_model", "status", "write_path", "rung_count", "error_count", "warning_count")
                    evidence["ladder_static_check"] = {key: ladder[key] for key in fields if key in ladder}
                    evidence["ladder_static_check"]["truncated"] = True
                    evidence["static_summary"]["details_truncated"] = True
            raise
        return self._trim_result(name, result, max_bytes=7399 if name == "edit_gx3_project" else 7400)

    @staticmethod
    def _trim_result(name, result, *, max_bytes):
        # Preserve handles, counts and stage outcomes while reducing optional detail.
        detail = (result.get("result") or {}) if name == "get_gx3_compile_status" else result
        if (name in {"compile_gx3_project", "get_gx3_compile_status"} and "compile" in detail
                and "native_summary" not in detail):
            # Previously recorded requests have the original native counters.
            detail["native_summary"] = _native_summary(detail)
        if _size(result) <= max_bytes:
            return result
        ladder = result.get("ladder_static_check", {})
        checks = result.get("static_checks", ())
        reviews = [result, result.get("static_check", {}), detail.get("static_diagnostics", {}), *reversed(checks)]
        arrays = [(check["bit_write_review"], "targets") for check in reviews if "bit_write_review" in check]
        arrays.extend((check, "source_corrections") for check in reviews if "source_corrections" in check)
        arrays.extend([(result, "rung_summaries"), (ladder, "rung_summaries")])
        _trim_arrays(result, arrays, max_bytes=max_bytes)
        diagnostics = [(result, "diagnostics"), (ladder, "diagnostics"),
                       (detail.get("static_diagnostics", {}), "diagnostics"),
                       (result.get("static_check", {}), "diagnostics")]
        diagnostics.extend((item, "diagnostics") for item in reversed(checks))
        if detail.get("next_actions") and (name in {"edit_gx3_project", "validate_gx3_ladder"}
                                           or name == "create_gx3_project" and detail.get("language") == "ladder"):
            _trim_arrays(result, diagnostics, max_bytes=max_bytes, keep_first=True)
        _trim_arrays(result, [(detail, "next_actions"), (result, "migration_findings"),
                              (result, "changed_members"), *diagnostics], max_bytes=max_bytes)
        goal = detail.get("engineering_delivery")
        if goal and name != "get_gx3_compile_status":
            # The keyed status reader retains the full failure locations and original observations.
            if _size(result) > max_bytes:
                goal["artifact"].pop("program", None)
            if goal["scenarios"] and _size(result) > max_bytes:
                goal["scenario_details_truncated"] = True
                goal["scenarios"] = [{k: row[k] for k in ("scenario_id", "status", "reason") if k in row}
                                     for row in goal["scenarios"]]
        while result.get("static_checks") and _size(result) > max_bytes:
            result["static_checks"].pop()
            result["static_checks_truncated"] = True
            if "static_summary" in result:
                result["static_summary"]["details_truncated"] = True
        return result

    @staticmethod
    def _readable(entry):
        from application.gx3_inspection import require_gx3_access

        require_gx3_access(entry)
        if isinstance(entry, dict):
            status = entry["status"]
            raise ToolPreconditionError("GX3_" + status.upper(),
                                        "工程容器受保护，请在 GX Works3 中打开并操作。" if status == "protected"
                                        else "无法读取 .gx3 工程。")
        return entry

    def _load(self, gx3_ref, path):
        if path is not None and Path(path).suffix.casefold() == ".gxw":
            raise ToolPreconditionError("GXW_PROJECT_USE_GXW_TOOL", "请使用 inspect_gxw_project 读取 .gxw。",
                                        next_actions=(_action("inspect_gxw_project", {"path": path}),))
        return self._readable(self.inspection.load(path=path, gx3_ref=gx3_ref))

    def _publish(self, raw, output, compile_state, *, verify_output=False, expected_comments=None,
                 compilation=None, source_id=None):
        entry = self._readable(self.inspection.preview(raw))
        receipt = dict(output_path=str(output), gx3_ref=entry.ref, compile_state=compile_state)
        receipt["engineering_delivery"] = gx3_delivery(
            entry.project["cpu"], source_id=source_id, output_id=gx3_file_id(output, raw),
            compilation=compilation, program=entry.project["metadata"]["programs"])
        if verify_output:
            lint = entry.lint
            check = dict(source_count=len(entry.sources), analysis_state=lint["analysis_state"].status,
                         reason_count=len(lint["analysis_state"].reasons),
                         finding_count=len(lint["findings"]), dirty_rung_count=len(entry.project["dirty_rungs"]))
            if expected_comments:
                actual = defaultdict(set)
                orphans = set(entry.project["non_native_comment_members"])
                for row in entry.project["comments"]:
                    if row["member"] not in orphans and row["text"]:
                        actual[row["device"]].add(row["text"])
                different = [address for address, text in expected_comments.items()
                             if actual[address] != ({text} if text else set())]
                check.update(comments_checked=len(expected_comments), comment_differences=len(different),
                             differing_devices=different[:12])
            receipt["output_check"] = check
        _publish_artifact(raw, output)
        self.inspection.register_output(entry, output, compile_state)
        return receipt, entry

    def _fbd_entry(self, cpu, gx3_ref, path):
        if gx3_ref is None and path is None:
            return None
        entry = self._load(gx3_ref, path)
        if entry.project["cpu"] != cpu:
            raise ToolPreconditionError("GX3_FBD_CPU_MISMATCH", "请求 CPU 与源工程 CPU 不一致。",
                                        details={"project_cpu": entry.project["cpu"]})
        if entry.archive_format != "zip":
            raise ToolPreconditionError("GX3_FBD_CONTAINER_UNSUPPORTED", "FBD/LD 编写需要可编辑的 GX3 ZIP 容器。")
        return entry

    def get_gx3_fbd_context(self, *, requirement, plc_model, gx3_ref=None, path=None, source=None,
                            worksheet_id=None, canvas_index=0, new_pous=(), block_offset=0, block_names=()):
        from application.gx3_fbd_context import build_gx3_fbd_context

        capability = _resolve_fbd_capability(plc_model)
        cpu, version = capability["cpu"], capability["version"]
        entry = self._fbd_entry(cpu, gx3_ref, path)
        if entry is not None:
            body, source_id, sheet, program = _fbd_target(entry, source, worksheet_id, canvas_index)
        else:
            if source is not None or worksheet_id is not None or canvas_index != 0:
                raise ToolPreconditionError("GX3_FBD_CANVAS_INVALID", "新工程应从默认的空白画布开始。")
            body, source_id, sheet, program = None, None, None, "ProgPou"
        target = _fbd_snapshot(source_id, sheet, program, canvas_index)
        context = build_gx3_fbd_context(cpu, version, requirement, entry.project if entry else None,
                                        new_pous=new_pous, member=body["member"] if body else None,
                                        worksheet_id=sheet["id"] if sheet else None)
        blocks = context.pop("blocks")
        if block_names:
            wanted = {name.strip().casefold(): name for name in block_names}
            blocks = [block for block in blocks if block["name"].casefold() in wanted]
            for block in blocks:
                wanted.pop(block["name"].casefold(), None)
            if wanted:
                context["missing_block_names"] = list(wanted.values())
        for key in ("local_labels", "global_labels"):
            rows = context[key]
            context[key] = _part(rows, 60, lambda row: row, budget=1100)
            if len(context[key]) < len(rows):
                context[f"total_{key}"] = len(rows)
        context.update(blocks=[], total_blocks=len(blocks), block_offset=block_offset, next_block_offset=None,
                       cpu_capability=capability)
        reply = dict(status="ready", cpu=cpu, version=version, gx3_ref=entry.ref if entry else None,
                     target=target, context=context, evidence_boundary=[_FBD_STATIC], next_actions=[])
        if entry is not None and sheet is not None:
            reply["next_actions"].append(_action("read_gx3_source", dict(gx3_ref=entry.ref, source=source_id, kind="fbd")))
        # Leave room for the MCP envelope and the next offset itself.
        page = _part(blocks[block_offset:], 100, lambda row: row, budget=7600 - _size(reply))
        end = block_offset + len(page)
        if not page and block_offset < len(blocks):
            raise ToolPreconditionError("GX3_FBD_CONTEXT_PAGE_TOO_LARGE", "当前需求和画布摘要过长，无法返回块接口。")
        context.update(blocks=page, next_block_offset=end if end < len(blocks) else None)
        return reply

    def author_gx3_fbd(self, *, requirement, candidate, plc_model, output_path, gx3_ref=None, path=None,
                       source=None, worksheet_id=None, canvas_index=0, timeout=90, verify_output=False):
        from application.gx3_fbd_context import build_gx3_fbd_context, lint_gx3_fbd_candidate, normalize_fbd_wiring
        from gx3.fbd_edits import _block_specs
        from gx3.fbd_layout import layout_fbddb
        from gx3.fbddb import fbd_project_interfaces, plan_fbddb_edits
        from gx3.models import GX3FormatError
        from gx3.writer import apply_fbddb_edits, validate_fbddb_edits
        from gxworks3.project_xml import preflight_declarations

        capability = _resolve_fbd_capability(plc_model)
        cpu, version = capability["cpu"], capability["version"]
        output = _output_path(output_path)
        entry = self._fbd_entry(cpu, gx3_ref, path)
        reply = dict(status="failed", code=None, cpu=cpu, version=version, output_path=None, gx3_ref=None,
                     compile_state=None, diagnostics=[], diagnostic_count=0,
                     previously_verified=capability["previously_verified"], evidence_boundary=[_FBD_STATIC], next_actions=[])
        new_pous = candidate.get("new_pous", ())
        local_labels = candidate.get("local_labels", ())
        global_labels = candidate.get("global_labels", ())
        symbol_edits = candidate.get("symbol_edits", ())
        context_args = dict(plc_model=cpu, requirement=requirement)
        if entry is not None:
            body, source_id, sheet, program = _fbd_target(entry, source, worksheet_id, canvas_index)
            context_args.update(gx3_ref=entry.ref, source=source_id, canvas_index=canvas_index)
            if sheet is not None:
                context_args["worksheet_id"] = sheet["id"]
        else:
            if source is not None or worksheet_id is not None or canvas_index != 0:
                raise ToolPreconditionError("GX3_FBD_CANVAS_INVALID", "新工程应从默认的空白画布开始。")
            body, sheet, program = None, None, None
        canvas = _fbd_canvas(sheet, canvas_index)

        def repair(code, diagnostics):
            def project(rows):
                return _part(rows, 20, lambda row: row, budget=3900)

            visible = project(diagnostics)
            truncated = len(visible) < len(diagnostics)
            if truncated and not any(row["severity"] == "error" for row in visible):
                # Keep lint order unless the visible prefix missed the reason for rejection.
                error = next(row for row in diagnostics if row["severity"] == "error")
                # A large list of symbols can appear in both evidence and repair.
                core = {key: error[key] for key in ("code", "severity", "path", "message", "repair")}
                visible = project([error, *visible]) or project([core, *visible])
                if not visible:
                    visible = [dict(core, message=_short(core["message"], 400), repair=_short(core["repair"], 400))]
            names = list(dict.fromkeys(row["evidence"]["block"] for row in diagnostics
                                       if row["code"] == "FBD_UNKNOWN_PORT"))
            if names:
                context_args["block_names"] = names
            return dict(reply, status="needs_repair", code=code, diagnostics=visible, diagnostic_count=len(diagnostics),
                        truncated=truncated, next_actions=[_action("get_gx3_fbd_context", context_args)])

        def reject(code, error, path, suggestion):
            return repair(code, [dict(code=code, severity="error", path=path, message=_short(str(error), 400),
                                      repair=suggestion)])

        context = build_gx3_fbd_context(cpu, version, requirement, entry.project if entry else None,
                                       new_pous=new_pous, member=body["member"] if body else None,
                                       worksheet_id=sheet["id"] if sheet else None)
        if canvas:
            context["target"] = dict(nodes=canvas["nodes"], connections=[
                dict(source=dict(node=wire["source"], port=wire["source_port"]),
                     target=dict(node=wire["target"], port=wire["target_port"]))
                for wire in canvas["wires"] if wire["resolved"]])
        candidate, changes = normalize_fbd_wiring(candidate, context)
        networks = candidate.get("networks", ())
        if changes:
            reply.update(local_repairs=_part(changes, 8, lambda row: row, budget=850), local_repair_count=len(changes))
        diagnostics = lint_gx3_fbd_candidate(candidate, context, reuse_requirements=candidate.get("reuse_requirements", ()))
        if any(row["severity"] == "error" for row in diagnostics):
            return repair("GX3_FBD_STATIC_ERRORS", diagnostics)
        reply.update(diagnostics=_part(diagnostics, 10, lambda row: row, budget=1450), diagnostic_count=len(diagnostics))
        if symbol_edits and (canvas is None or len({row["node"] for row in symbol_edits}) != len(symbol_edits)):
            return reject("GX3_FBD_SYMBOL_EDITS_INVALID", "操作数编辑需要存在且互不重复的画布节点。",
                          "symbol_edits", "请读取已选画布，并按已有 local_id 为每个节点提交一次修改。")
        saved_pous, _ = fbd_project_interfaces(entry.project, member=body["member"],
                                                worksheet_id=sheet["id"] if sheet else None) if entry else ((), ())
        try:
            preflight_declarations(cpu, local_labels=[dict(declarations=local_labels)],
                                   global_labels=global_labels, new_pous=new_pous)
        except (KeyError, TypeError, ValueError) as error:
            return reject("GX3_FBD_DECLARATIONS_INVALID", error, "candidate", "请校对标签和 ST 功能块声明，并按原始诊断修正名称或类型。")
        try:
            specs = _block_specs(new_pous, cpu=cpu, version=version, saved_pous=saved_pous)
            layout = layout_fbddb(networks, specs=specs, existing=canvas) if networks else dict(
                edits=[], nodes=[], wires=[], metrics={})
        except (GX3FormatError, ValueError) as error:
            return reject("GX3_FBD_LAYOUT_INVALID", error, "networks", "请根据请求上下文修正候选的块、引脚或逻辑连接。")
        edits = [dict(op="set_symbol", **row) for row in symbol_edits] + layout["edits"]
        if not edits:
            return reject("GX3_FBD_PLAN_EMPTY", "候选没有画布改动。", "candidate", "请提供连接图或已有节点操作数修改。")

        def plan(raw, body, sheet, program):
            return plan_fbddb_edits(raw, body["member"], sheet["id"] if sheet else None, edits, create=sheet is None,
                                   canvas_index=canvas_index, program=program, local_labels=local_labels,
                                   global_labels=global_labels, new_pous=new_pous, version=version)

        if entry is not None:
            raw = self.inspection.project_bytes(entry)
            try:
                edit_plan = plan(raw, body, sheet, program)
            except GX3ProtectionError:
                raise
            except GX3FormatError as error:
                return reject("GX3_FBD_PLAN_INVALID", error, "candidate", "请校对工作表、所属 Program 和图元修改。")
        with TemporaryDirectory(prefix="gx3-fbd-authoring-") as directory:
            work = Path(directory)
            saved = work / "verified.gx3"
            with _native_adapter() as adapter:
                if adapter._installation().executable_version != version:
                    raise ToolPreconditionError("GX3_FBD_VERSION_CHANGED", "GX Works3 版本已变化，请重新获取编写上下文。")
                if entry is None:
                    stage = work / "source.gx3"
                    creation = adapter.create_gx3_project(cpu, "fbd", stage)
                    if creation.status != "passed":
                        return dict(reply, code=creation.code or "create_failed", evidence_boundary=[_NATIVE])
                    raw = stage.read_bytes()
                    blank = self._readable(self.inspection.preview(raw))
                    if blank.project["cpu"] != cpu:
                        raise ToolPreconditionError("GX3_FBD_CPU_MISMATCH", "原生新建的工程 CPU 与请求不一致。")
                    body, _, sheet, _ = _fbd_target(blank, source, worksheet_id, canvas_index)
                    try:
                        edit_plan = plan(raw, body, sheet, "ProgPou")
                    except GX3ProtectionError:
                        raise
                    except GX3FormatError as error:
                        return reject("GX3_FBD_PLAN_INVALID", error, "candidate", "请校对声明和图元修改。")
                result = apply_fbddb_edits(raw, edit_plan, adapter=adapter)
                checked = validate_fbddb_edits(raw, result, output_path=saved, adapter=adapter, timeout=timeout)
            compiled = _compile_result(checked.native)
            native_workers = dict(compile=checked.native.worker, cold_reopen=checked.native.cold_reopen.worker)
            reply.update(compile=compiled, native_summary=_native_summary(compiled),
                         comparison=checked.comparison, evidence_boundary=[_NATIVE],
                         layout_metrics=layout["metrics"], worksheet_id=edit_plan.worksheet_id, program=edit_plan.program,
                         canvas_index=canvas_index,
                         worker_process_ids={key: worker.pid if worker else None for key, worker in native_workers.items()})
            if checked.status != "passed" or compiled["status"] != "passed":
                return dict(reply, code=compiled["code"] or "GX3_FBD_VALIDATION_FAILED",
                            engineering_delivery=gx3_delivery(cpu, compilation=compiled, program=edit_plan.program),
                            next_actions=[_action("author_gx3_fbd", {**context_args, "output_path": str(output)},
                                                  required=("candidate",))])
            cold = saved.read_bytes()
            _, cold_id, cold_sheet, _ = _fbd_target(self._readable(self.inspection.preview(cold)),
                                                  edit_plan.member, edit_plan.worksheet_id, canvas_index)
            topology = _fbd_cold_layout(_fbd_canvas(cold_sheet, canvas_index), layout, edit_plan.assigned_ids,
                                        symbol_edits, edit_plan.untouched_node_ids)
            reply.update(topology=topology, source_id=cold_id)
            if not all(value for key, value in topology.items() if key.endswith(("_matches", "_match", "_present"))):
                return dict(reply, code="GX3_FBD_COLD_LAYOUT_MISMATCH")
            published, _ = self._publish(cold, output, "compiled", verify_output=verify_output,
                                         compilation=compiled, source_id=gx3_file_id(entry.path, raw) if entry else None)
            published["engineering_delivery"]["artifact"].update(
                program=edit_plan.program, worksheet_id=edit_plan.worksheet_id, canvas_index=canvas_index)
        return reply | published | dict(
            status="passed", next_actions=[_action("read_gx3_source", dict(gx3_ref=published["gx3_ref"],
                                                                            source=cold_id, kind="fbd"))])

    def run_gx3_simulator_scenario(self, *, steps, gx3_ref=None, path=None, timeout=SIMULATOR_SCENARIO_TIMEOUT):
        entry = self._load(gx3_ref, path)
        action = _compile_action(entry)
        if path is not None:
            action["arguments"].pop("gx3_ref")
            action["arguments"]["path"] = str(entry.path)
        if entry.project["compile_state"] == "stale":
            raise ToolPreconditionError("GX3_SIMULATOR_REQUIRES_COMPILE", "工程含未编译的修改。", next_actions=(action,))
        minimum, maximum = SIMULATOR_SCENARIO_TIMEOUT_RANGE
        if type(timeout) is not int or not minimum <= timeout <= maximum:
            raise ToolPreconditionError("INVALID_ARGUMENTS", f"timeout 须为 {minimum} 到 {maximum} 秒的整数。")
        return self._simulate_scenario(entry, self.inspection.project_bytes(entry), steps, timeout, action)

    @staticmethod
    def _simulate_scenario(entry, source, steps, timeout, action=None):
        from gxworks3.adapter import validate_scenario_steps
        cpu = entry.project["cpu"]
        with _native_adapter() as adapter:
            plan = validate_scenario_steps(cpu, steps)
            result = adapter.simulate_scenario(source, steps, plc_model=cpu, timeout=timeout)
        if result.code == "uncompiled_project":
            raise ToolPreconditionError("GX3_SIMULATOR_REQUIRES_COMPILE", "GX Works3 确认该工程尚未编译。",
                                        next_actions=(action or _compile_action(entry),))
        simulation = result.simulation

        def diagnostics(row):
            return dict(asdict(row), sm0=bool(row.k4sm0 & 1), sm1=bool(row.k4sm0 & 2), sm403=row.sm403) if row else None

        last = simulation.diagnostics
        rows, written = [], set()
        for step in result.steps:
            requested = plan[step.index]
            writes = (result.completed_writes[step.index]
                      if step.index < len(result.completed_writes) else {})
            written.update(writes)
            rows.append(dict(asdict(step), diagnostics=diagnostics(step.diagnostics), writes=writes,
                             requested_wait_ms=requested.wait_ms, actual_elapsed_ms=step.milliseconds,
                             assertions=step_assertions(written, requested.expect, step.values)))
        coverage = _scenario_coverage(entry.project, entry.xref, result)
        coverage.update(assertion_coverage(written, (a for row in rows for a in row["assertions"]),
                                           warnings=coverage["coverage_warnings"]))
        outcome = scenario_outcome(result.status, result.code, coverage)
        reply = dict(cpu=cpu, **outcome, steps=rows,
                     failed_step=result.failed_step,
                     coverage=coverage,
                     simulation=dict(active=simulation.active, already_running=simulation.already_running,
                                     stopped=simulation.stopped, run_status=last.run_status if last else None,
                                     error_code=last.error_code if last else None, diagnostics=diagnostics(last)),
                     evidence_boundary=["写入和采样仅发生在本次独立 Simulator3 的工程副本中。",
                                        "DeviceWriteRun 批量写入未确认在同一扫描周期生效。"])
        worker = result.worker
        if worker is not None and result.code and result.code not in {"assertion_mismatch", "no_behavioral_assertions"}:
            failed = next((call for call in worker.calls if call.hresult < 0 or call.return_code not in {None, 0}), None)
            if failed is None and result.code in {"simulator_cpu_error", "simulator_plc_stopped"}:
                phase = "diagnostics" if result.failed_step is None else f"diagnostics:{result.failed_step}"
                failed = worker.call("ReadDeviceRandom", phase=phase)
            reply["native_diagnostic"] = dict(message=_short(worker.message, 240) or None,
                                              method=failed.method if failed else None,
                                              hresult=failed.hresult if failed else None,
                                              return_code=failed.return_code if failed else None)
        return reply

    def get_gx3_st_context(self, *, plc_model, requirement):
        from application.st_examples import example_guidance, process_examples
        from gx3.native_support import DECLARATION_CPUS, PROTECTED_DEFAULT_CPUS
        from plc.target_identity import is_parameter_only

        cpu = _cpu(plc_model)
        imports = cpu in DECLARATION_CPUS
        examples = process_examples(requirement, gx3=True) if imports else []
        guidance = example_guidance(examples, gx3=True) if examples else "没有匹配范例，按原工艺需求编写。"
        actions = [_action("validate_gx3_st", dict(plc_model=cpu), required=("st_text",))]
        if is_parameter_only(cpu):
            guidance = "该型号为参数专用头站，没有 ST 程序入口。"
            actions = []
        elif cpu in PROTECTED_DEFAULT_CPUS:
            guidance = "该型号新建工程使用受保护容器，源码、声明和编译需在 GX Works3 中操作。"
            actions = []
        elif not imports:
            guidance = "当前接口无法为该型号导入范例声明，按实际工程的标签和软元件编写。"
        return dict(status="ready", cpu=cpu, declaration_import=imports,
                    example_guidance=guidance, st_examples=examples,
                    evidence_boundary=["范例供编写参考，实际候选须单独预检和验证。"],
                    next_actions=actions)

    def validate_gx3_st(self, *, plc_model, st_text, language="st", source_plc_model=None, gx3_ref=None, path=None,
                        device_points=None, source=None, structs=None, global_labels=None, local_labels=None, new_pous=None):
        from bisect import bisect_right
        import re
        from plc.gx3_migration import check_gx3_migration

        cpu = _cpu(plc_model)
        entry = self._load(gx3_ref, path) if gx3_ref is not None or path is not None else None
        if entry is not None and _cpu(entry.project["cpu"]) != cpu:
            raise ToolPreconditionError("GX3_CPU_MISMATCH", f"工程 CPU 为 {_short(entry.project['cpu'], 100)}，请使用该型号预检。")
        if source is not None and entry is None:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "选择 source 需要提供 gx3_ref 或 path。")
        selected = summary = None
        if entry is not None and (source is not None or any(
                item["language"] == ("ST" if language == "st" else "LD") for item in entry.project["sources"])):
            selected, summary = _select_edit_source(entry, language, source)
        declarations = _declarations(structs, global_labels, local_labels, new_pous)
        _, _, context, result = _prepare_st(st_text, cpu, language, _context(entry, selected, device_points),
                                             declarations, fresh=entry is None and language == "st")
        if summary:
            result["source_id"] = summary["source_id"]
        if source_plc_model:
            findings = check_gx3_migration(st_text, source_cpu=source_plc_model, target_cpu=cpu,
                                           language=language, project_context=context)
            starts = [0, *(match.end() for match in re.finditer("\n", st_text))]
            for row in findings:
                line = bisect_right(starts, row["offset"])
                row.update(line=line, column=row["offset"] - starts[line - 1] + 1)
            result["migration_findings"] = _part(findings, 12, lambda row: _diagnostic(row, cpu, context), budget=1650)
            result["migration_finding_count"] = len(findings)
        if result["error_count"]:
            arguments = dict(plc_model=cpu, language=language)
            if summary:
                arguments["source"] = summary["source_id"]
            if entry is not None:
                arguments["gx3_ref"] = entry.ref
            if device_points is not None:
                arguments["device_points"] = device_points
            if source_plc_model is not None:
                arguments["source_plc_model"] = source_plc_model
            actions = [_action("validate_gx3_st", arguments, required=("st_text", *declarations))]
        elif entry is None:
            actions = [_action("create_gx3_project", dict(plc_model=cpu, language="st"),
                               required=("output_path", "st_text", *declarations))] if language == "st" else []
        else:
            actions = [_action("edit_gx3_project", dict(gx3_ref=entry.ref),
                               required=("output_path", "st_edits" if language == "st" else "inline_st_edits", *declarations))]
        return dict(result, evidence_boundary=[_STATIC], next_actions=actions)

    def validate_gx3_ladder(self, *, plc_model, rungs):
        from gx3.ld_mld import plan_ladder_rungs

        result, _ = plan_ladder_rungs(rungs, plc_model=plc_model)
        cpu = result["plc_model"]
        boundary = [_MLD_STATIC if result["write_path"] == "bodyMLD" else _LD_STATIC]
        if result["error_count"]:
            boundary.append(_KEEP_LANGUAGE)
            actions = [_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))]
        elif any("fb_call" in rung for rung in rungs):
            boundary.append(LD_CREATE_GUIDANCE)
            actions = _ld_create_actions(cpu, ("ld_rungs",))
        else:
            actions = [_action("create_gx3_project", dict(plc_model=cpu, language="ladder"),
                               required=("initial_rungs", "output_path"))]
        return dict(result, evidence_boundary=boundary, next_actions=actions)

    def create_gx3_project(self, *, plc_model, output_path, language="st", st_text=None, initial_st_text=None, initial_rungs=None,
                           device_comments=None, compile_after_create=False, verify_output=False,
                           structs=None, global_labels=None, local_labels=None, new_pous=None):
        from gx3.ld_mld import plan_ladder_rungs
        from gx3.models import GX3FormatError
        from gx3.native_support import PROTECTED_DEFAULT_CPUS
        from gx3.writer import edit_st_source, normalize_comment_changes, seed_empty_st_block, write_ld_rungs
        from plc.target_identity import is_parameter_only

        if st_text is not None and language == "st":
            if initial_st_text is not None:
                raise ToolPreconditionError("INVALID_ARGUMENTS", "st_text 和 initial_st_text 表示同一份正文，请只传一个。")
            initial_st_text = st_text
        cpu = _cpu(plc_model)
        output = _output_path(output_path)
        if is_parameter_only(cpu):
            return dict(status="failed", code="parameter_only_target", cpu=cpu, language=language,
                        output_path=None, gx3_ref=None, compile_state="unavailable",
                        evidence_boundary=["该远程头站项目仅包含参数。"], next_actions=[])
        if initial_rungs is not None and language != "ladder":
            raise ToolPreconditionError("INVALID_ARGUMENTS", "initial_rungs 仅用于 language=ladder。")
        if language == "sfc":
            return dict(status="failed", code="unsupported_headless_sfc", cpu=cpu, language=language,
                        output_path=None, gx3_ref=None, compile_state="unavailable", evidence_boundary=[_NATIVE], next_actions=[])
        declarations = _declarations(structs, global_labels, local_labels, new_pous)
        if language == "ladder" and declarations:
            raise _ld_create_error(cpu, declarations, has_rungs=initial_rungs is not None)
        if language != "st" and (st_text is not None or initial_st_text is not None):
            hint = "梯形图正文请用 initial_rungs。" if language == "ladder" else ""
            raise ToolPreconditionError(
                "INVALID_ARGUMENTS", "当前主程序不接受顶层 st_text 或 initial_st_text。" + hint + _KEEP_LANGUAGE,
                next_actions=[_action("create_gx3_project", dict(plc_model=cpu, language=language),
                                      required=("output_path",))])
        if declarations and language != "st":
            raise ToolPreconditionError("INVALID_ARGUMENTS", f"新建 {language} 工程时不能同时提交声明与 new_pous。" + _KEEP_LANGUAGE)
        if _has_ld_pou(declarations):
            raise ToolPreconditionError("INVALID_ARGUMENTS",
                '请按指定的主程序语言先建工程，再用 edit_gx3_project.new_pous 添加 language="ladder" 的 FB。' + _KEEP_LANGUAGE,
                next_actions=[_action("edit_gx3_project", required=("gx3_ref", "output_path", "new_pous"))])
        try:
            comments = {device: text for device, text in normalize_comment_changes(cpu, device_comments or {}).items()
                        if text is not None}
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240)) from error
        reply = dict(status="passed", code=None, cpu=cpu, language=language, output_path=None, gx3_ref=None,
                     compile_state="unavailable", evidence_boundary=[_NATIVE], next_actions=[])
        protected = cpu in PROTECTED_DEFAULT_CPUS
        protected_boundary = "该 CPU 新建工程使用受保护容器。请在 GX Works3 中打开、编辑和编译。"
        if protected and (initial_rungs is not None or initial_st_text is not None or declarations or comments or compile_after_create):
            return dict(reply, status="failed", code="GX3_PROTECTED", evidence_boundary=[protected_boundary],
                        next_actions=[_action("create_gx3_project", dict(plc_model=cpu, language=language,
                                                                         output_path=str(output)))])
        if language == "st" and (initial_st_text is not None or declarations):
            submitted = tuple(declarations)
            body, declarations, _, check = _prepare_st(initial_st_text or "", cpu, "st", _context(),
                                                        declarations, fresh=True, budget=2300)
            if initial_st_text is not None:
                initial_st_text = body
            reply["static_check"] = check
            if check["error_count"]:
                return dict(reply, status="failed", code="GX3_STATIC_ERRORS", evidence_boundary=[_STATIC],
                            next_actions=[_action("validate_gx3_st", dict(plc_model=cpu),
                                                  required=("st_text", *submitted))])
        ladder = None
        if initial_rungs is not None:
            check, ladder = plan_ladder_rungs(initial_rungs, plc_model=cpu, device_comments=comments)
            reply["ladder_static_check"] = check
            if check["error_count"]:
                return dict(reply, status="failed", code="GX3_STATIC_ERRORS",
                            evidence_boundary=[_MLD_STATIC if check["write_path"] == "bodyMLD" else _LD_STATIC, _KEEP_LANGUAGE],
                            next_actions=[_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))])
        with TemporaryDirectory(prefix="gx3-authoring-") as work:
            stage = Path(work) / "created.gx3"
            with _native_adapter() as adapter:
                options = {"device_comments": comments} if comments else {}
                receipt = adapter.create_gx3_project(cpu, language, stage, **options)
            if receipt.status != "passed":
                if language == "ladder" and receipt.code == "language_unavailable_for_cpu":
                    reply["evidence_boundary"] = [f"本机 GX Works3 的 {cpu} 新建菜单未提供 LD。", _KEEP_LANGUAGE]
                return dict(reply, status="failed", code=receipt.code or "create_failed")
            raw = stage.read_bytes()
            if protected:
                entry = self.inspection.preview(raw)
                if isinstance(entry, dict) and entry.get("code") == "GX3_PROTECTED":
                    _publish_artifact(raw, output)
                    return dict(reply, output_path=str(output), rung_comment_count=0, device_comment_count=0,
                                engineering_delivery=gx3_delivery(cpu, output_id=gx3_file_id(output, raw)),
                                evidence_boundary=[protected_boundary],
                                next_actions=[_action("inspect_gx3_project", dict(path=str(output)))])
                self._readable(entry)
            if language == "st":
                seeded, block_id = seed_empty_st_block(raw)
                raw = seeded.raw
                if initial_st_text is not None:
                    raw = edit_st_source(raw, block_id, initial_st_text, member=seeded.changed_member,
                                         allow_invalid_syntax=True).raw
                if declarations:
                    raw = _import_declarations(raw, cpu, declarations, reply)
                reply.update(st_member=seeded.changed_member, st_block_id=block_id)
            if initial_rungs is not None and ladder is None:
                edited = write_ld_rungs(raw, initial_rungs)
                raw = edited.raw
                reply["ld_member"] = edited.changed_member
            state = "stale" if language == "st" or initial_rungs is not None or comments else "unconfirmed_offline"
            if ladder is not None:
                compiled, compiled_raw = self._import_ladder(
                    stage, Path(work) / "compiled.gx3", ladder, plc_model=cpu,
                    expected_comments=dict(islice(comments.items(), _COMMENT_SAMPLE_SIZE)))
            elif compile_after_create:
                stage.write_bytes(raw)
                compiled, compiled_raw = self._compile(stage, Path(work) / "compiled.gx3", check_program=True,
                                                       expected_comments=dict(islice(comments.items(), _COMMENT_SAMPLE_SIZE)))
            if ladder is not None or compile_after_create:
                reply.update(status=compiled["status"], code=compiled["code"], compile=compiled,
                             native_summary=_native_summary(compiled))
                if compiled_raw is None:
                    reply["engineering_delivery"] = gx3_delivery(cpu, compilation=compiled)
                    reply["evidence_boundary"] = [_NATIVE, *_check_warning_evidence(compiled)]
                    if ladder is not None:
                        reply["evidence_boundary"].append(_KEEP_LANGUAGE)
                        reply["next_actions"] = [_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))]
                    return reply
                raw, state = compiled_raw, "compiled"
                if ladder is not None:
                    compiled_entry = self._readable(self.inspection.preview(raw))
                    reply["ld_member"] = _select_edit_source(compiled_entry, "ld")[0]["member"]
            published, entry = self._publish(raw, output, state, verify_output=verify_output, expected_comments=comments,
                                             compilation=reply.get("compile"))
        reply.update(_comment_receipt(entry.project, writes_source=bool(initial_rungs or initial_st_text or new_pous)))
        if comments:
            reply["comment_registration"] = "native_registered"
        actions = [_action("inspect_gx3_project", dict(path=str(output)))]
        if language == "st":
            actions.append(_action("edit_gx3_project", dict(gx3_ref=entry.ref, st_edits=[
                dict(source=reply["st_member"], block_id=reply["st_block_id"])]), required=("output_path", "st_edits[0].st_text")))
        if state != "compiled" and "compile" not in reply:
            actions.insert(0, _compile_action(entry))
        if language == "ladder" and initial_rungs is None:
            actions.insert(0, _action("edit_gx3_project", dict(gx3_ref=entry.ref), required=("output_path",)))
        boundary = [_NATIVE if state == "compiled" else _STALE if state == "stale" else _STATIC]
        if "compile" in reply:
            boundary.extend(_check_warning_evidence(reply["compile"]))
        return dict(reply, **published, next_actions=actions, evidence_boundary=boundary)

    def edit_gx3_project(self, *, output_path, gx3_ref=None, path=None, st_edits=None, inline_st_edits=None,
                         ld_operand_edits=None, ld_rungs=None, device_comments=None, allow_static_errors=False,
                         structs=None, global_labels=None, local_labels=None, new_pous=None,
                         compile_after_edit=False, verify_output=False):
        from gx3.container import read_container
        from gx3.ld_mld import plan_ladder_rungs
        from gx3.models import GX3FormatError
        from gx3.writer import (GX3NativeCommentImportRequired, edit_device_comments, edit_inline_st_source,
                                edit_ld_operand, edit_st_source, normalize_comment_changes, reconcile_comment_import,
                                write_ld_rungs)

        output = _output_path(output_path)
        entry = self._load(gx3_ref, path)
        operations, checks = [], []
        cpu = _cpu(entry.project["cpu"])
        pending = _declarations(structs, global_labels, local_labels, new_pous)
        if pending:
            try:
                draft_labels = _draft(cpu, _context(entry), pending)
            except ToolPreconditionError as error:
                if not _has_ld_pou(pending) and ld_rungs is None:
                    raise
                required = ["output_path", *pending]
                if ld_rungs is not None:
                    required.append("ld_rungs")
                raise ToolPreconditionError(error.code, f"{error} {_KEEP_LANGUAGE}",
                    next_actions=[_action("edit_gx3_project", dict(gx3_ref=entry.ref), required=required)]) from error
            for spec in new_pous or ():
                if spec.get("language") == "ladder":
                    continue
                pou_check = _summary(_inspect_new_pou(spec, cpu, draft_labels), draft_labels, budget=850)
                checks.append(dict(pou_check, source_id=spec["name"], block_id="new_pous"))
        st_count = len(st_edits or ()) + len(inline_st_edits or ())
        for kind, edits, writer in (("st", st_edits, edit_st_source), ("inline_st", inline_st_edits, edit_inline_st_source),
                                    ("ld", ld_operand_edits, edit_ld_operand)):
            for edit in edits or ():
                edit_source, edit_summary = _select_edit_source(entry, kind, edit.get("source"))
                if kind in ("ld", "inline_st") and (edit_source.get("kind") in {"FUNCTION_BLOCK", "FUNCTION"}
                        or edit_source.get("kind") != "PROGRAM"
                        and sum(s["language"] == "LD" for s in entry.project["sources"]) > 1):
                    raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", "请为普通梯形图 FB 指定明确的 ld_rungs 来源。")
                block = _block_id(edit_source, kind, edit.get("block_id"))
                if kind == "ld":
                    args = (edit["position"], edit["operand_index"], edit["replacement"])
                    kwargs = {}
                else:
                    args = (edit["st_text"],)
                    context = _context(entry, edit_source)
                    if pending:
                        context.update({key: draft_labels[key] for key in ("pous", "globals", "structures")})
                    from plc.st_references import STAnalysis, reference_impact
                    from plc.st_validation import inspect_analysis
                    original = (edit_source["inline_st"][block] if kind == "inline_st" else
                                next(item for item in edit_source["blocks"] if item["id"] == block))
                    draft = STAnalysis(args[0], cpu, language=kind, project_context=context,
                                       interfaces=entry.st_context.interfaces)
                    st_check = _summary(inspect_analysis(draft, native_block=True), context,
                                        budget=2950 if st_count == 1 else 850)
                    if pending:
                        st_check["reference_impact"] = dict(status="unverified", reason="pending_declaration_import")
                    else:
                        st_check["reference_impact"] = reference_impact(
                            entry.st_context.block(edit_source, original, kind), draft, limit=3)
                    checks.append(dict(st_check, source_id=edit_summary["source_id"], block_id=block))
                    kwargs = {"allow_invalid_syntax": True}
                operations.append((writer, (block, *args), {"member": edit_source["member"], **kwargs}))
        ld_source = None
        ld_check, ladder, pou, target = None, None, None, None
        if ld_rungs is not None:
            ld_source, ld_summary = _select_edit_source(entry, "ld", ld_rungs.get("source"))
            read_ld = _action("read_gx3_source", dict(gx3_ref=entry.ref, source=ld_summary["source_id"], kind="ld"))
            ld_member = ld_source["member"]
            mode = ld_rungs.get("mode", "replace")
            from gx3.lddb import bind_ladder_target
            from gx3.ld_mld import fb_contact_edit
            try:
                if "contact" in ld_rungs:
                    if set(ld_rungs) != {"source", "contact"}:
                        raise GX3FormatError("Use source and contact together without replacement rungs.")
                    ladder = fb_contact_edit(ld_source, ld_rungs["contact"])
                    # The bound edit checks one existing contact. It neither
                    # synthesizes an output nor resubmits the rest of the rung.
                    ld_check = dict(plc_model=cpu, status="passed", write_path="bodyMLD",
                                    error_count=0, warning_count=0, rung_count=1, truncated=False,
                                    diagnostics=[], rung_summaries=[],
                                    supported_ops=dict(conditions=["no", "nc"], outputs=[]))
                else:
                    ld_check, ladder = plan_ladder_rungs(ld_rungs["rungs"], plc_model=cpu,
                                                       device_comments=device_comments,
                                                       force_mld=ld_source.get("kind") == "FUNCTION_BLOCK")
                if (ladder is not None or ld_source.get("kind") == "FUNCTION_BLOCK"
                        or sum(s["language"] == "LD" for s in entry.project["sources"]) > 1):
                    target = bind_ladder_target(entry.project, ld_source, entry.fingerprint)
                    if target.pou_type == "functionBlock" and (
                            not ld_rungs.get("source") or pending or operations or device_comments
                            or ladder is None and not ld_check["error_count"]):
                        raise GX3FormatError("Select one LD FB source explicitly and edit its body separately.")
            except GX3FormatError as error:
                raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", f"{error} {_KEEP_LANGUAGE}",
                                            next_actions=[read_ld]) from error
            ld_check["source_id"] = ld_summary["source_id"]
            if mode == "replace" and any(options["member"] == ld_member for _, _, options in operations):
                raise ToolPreconditionError("INVALID_ARGUMENTS", "替换整个梯形图时，请把同一来源的操作数或 Inline ST 改动写入下一份工程。")
            if ladder is None:
                operations.append((write_ld_rungs, (ld_rungs["rungs"],), {"member": ld_member, "mode": mode}))
            elif ld_source["name"] != ld_member:
                pou = ld_source["name"]
        ld_locals = []
        other_locals = []
        for label_group in local_labels or ():
            if ladder is not None and pou and label_group["pou"].casefold() == pou.casefold():
                ld_locals.extend(label_group["declarations"])
            else:
                other_locals.append(label_group)
        declarations = _declarations(structs, global_labels, other_locals, new_pous)
        new_ld_fbs = tuple(spec for spec in new_pous or () if spec.get("language") == "ladder")
        if new_pous and ladder is not None:
            from gx3.ld_mld import LadderFbCall
            from gx3.st_context import check_draft_in_outs

            calls = [line for line in ladder.instructions if isinstance(line, LadderFbCall)]
            if calls and pou:
                try:
                    check_draft_in_outs(draft_labels, pou, calls, {s["name"].casefold() for s in new_pous})
                except ValueError as error:
                    raise ToolPreconditionError("invalid_ladder_import", f"{error} {_KEEP_LANGUAGE}",
                                                next_actions=[read_ld]) from error

            # A definition not yet called can export an empty bodyMLD. Keep that
            # intermediate save private and require both complete final exports.
            if new_ld_fbs and calls:
                declarations["stage_ladder_calls"] = True
        if ld_rungs is None and not operations and not device_comments and not declarations:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "请至少提供一项编辑。")
        checks.sort(key=lambda check: (-check["error_count"], -check["warning_count"],
                                       -check.get("unverified_count", 0)))
        rejected = any(check["error_count"] for check in checks) and not allow_static_errors
        evidence = _edit_static_evidence(checks, ld_check)
        if rejected or ld_check is not None and ld_check["error_count"]:
            action = (_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))
                      if ld_check is not None and ld_check["error_count"] else
                      _action("validate_gx3_st", dict(plc_model=cpu, gx3_ref=entry.ref,
                                                    language=checks[0]["language"]), required=("st_text",)))
            return dict(status="failed", code="GX3_STATIC_ERRORS", output_path=None, gx3_ref=None, compile_state=None,
                        applied_edits=0, changed_members=[], **evidence,
                        evidence_boundary=[_MLD_STATIC if ld_check["write_path"] == "bodyMLD" else _LD_STATIC,
                                           _KEEP_LANGUAGE] if ld_check is not None and ld_check["error_count"] else [_STATIC],
                        next_actions=[action])
        raw = self.inspection.project_bytes(entry)
        source_id = gx3_file_id(entry.path, raw)
        changed = []

        def record_changes(previous, updated):
            before, after = read_container(previous).members, read_container(updated).members
            changed.extend(name for name in sorted(before.keys() | after.keys())
                           if name not in changed and before.get(name) != after.get(name))

        comment_registration = None
        comments = {}
        try:
            if device_comments:
                comments = normalize_comment_changes(cpu, device_comments)
                try:
                    comment_edit = edit_device_comments(raw, comments)
                except GX3NativeCommentImportRequired:
                    additions = {device: text for device, text in comments.items() if text is not None}
                    if additions:
                        with TemporaryDirectory(prefix="gx3-comments-") as comment_work:
                            comment_source = Path(comment_work) / "source.gx3"
                            comment_saved = Path(comment_work) / "comments.gx3"
                            comment_source.write_bytes(raw)
                            with _native_adapter() as adapter:
                                adapter.import_device_comments(comment_source, comment_saved, plc_model=cpu,
                                                               device_comments=additions)
                            comment_raw = comment_saved.read_bytes()
                        raw, comment_changes = reconcile_comment_import(
                            raw, comment_raw,
                            original_orphans=entry.project["non_native_comment_members"],
                        )
                        changed.extend(comment_changes)
                        comment_registration = "native_registered"
                else:
                    if comment_edit.raw != raw:
                        changed.append(comment_edit.changed_member)
                    raw = comment_edit.raw
                    comment_registration = "existing_registered_dc"
            for apply_edit, edit_args, edit_options in operations:
                edited = apply_edit(raw, *edit_args, **edit_options)
                if edited.raw != raw and edited.changed_member not in changed:
                    changed.append(edited.changed_member)
                raw = edited.raw
            if declarations:
                declared_raw = _import_declarations(raw, cpu, declarations, evidence)
                record_changes(raw, declared_raw)
                raw = declared_raw
        except GX3ProtectionError:
            raise
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240), details=evidence) from error
        state = "stale"
        if ladder is not None:
            staged = self._readable(self.inspection.preview(raw))
            if staged.fingerprint != target.snapshot:
                candidates = [s for s in staged.project["sources"] if s["member"] == target.member]
                if (len(candidates) != 1 or candidates[0]["name"] != target.name
                        or candidates[0].get("kind") != ld_source.get("kind")):
                    raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", "声明导入后无法确认原梯形图来源。" + _KEEP_LANGUAGE,
                                                next_actions=[read_ld])
                try:
                    target = bind_ladder_target(staged.project, candidates[0], staged.fingerprint)
                except GX3FormatError as error:
                    raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", f"{error} {_KEEP_LANGUAGE}",
                                                next_actions=[read_ld]) from error
            with TemporaryDirectory(prefix="gx3-ladder-import-") as ld_work:
                ld_candidate = Path(ld_work) / "source.gx3"
                ld_saved = Path(ld_work) / "compiled.gx3"
                ld_candidate.write_bytes(raw)
                compiled, compiled_raw = self._import_ladder(
                    ld_candidate, ld_saved, ladder, plc_model=cpu, pou_name=pou, mode=mode, local_labels=ld_locals, target=target,
                    verify_fbs=new_ld_fbs,
                    expected_comments=_comment_sample(staged.project["comments"]))
        elif compile_after_edit:
            with TemporaryDirectory(prefix="gx3-edit-") as compile_work:
                compile_source = Path(compile_work) / "edited.gx3"
                compile_source.write_bytes(raw)
                compiled, compiled_raw = self._compile(compile_source, Path(compile_work) / "compiled.gx3", check_program=True,
                    expected_comments=dict(islice(((k, v) for k, v in comments.items() if v), _COMMENT_SAMPLE_SIZE)))
        if ladder is not None or compile_after_edit:
            evidence.update(compile=compiled, native_summary=_native_summary(compiled))
            if compiled_raw is None:
                return dict(status="failed", code=compiled["code"], output_path=None, gx3_ref=None, compile_state=None,
                            engineering_delivery=gx3_delivery(cpu, source_id=source_id, compilation=compiled),
                            applied_edits=0, changed_members=[], **evidence,
                            evidence_boundary=[_NATIVE, _KEEP_LANGUAGE] if ladder is not None else [_NATIVE],
                            next_actions=[read_ld] if ladder is not None else [])
            record_changes(raw, compiled_raw)
            raw, state = compiled_raw, "compiled"
        published, new_entry = self._publish(raw, output, state, verify_output=verify_output, expected_comments=comments,
                                             compilation=evidence.get("compile"), source_id=source_id)
        evidence.update(_comment_receipt(
            new_entry.project, writes_source=bool(st_edits or inline_st_edits or ld_operand_edits or ld_rungs or new_pous),
            old_statements=_statement_ids(entry.project),
        ))
        if comment_registration:
            evidence["comment_registration"] = comment_registration
        boundary = [_NATIVE if state == "compiled" else _STALE]
        if ladder is not None:
            if target.pou_type == "functionBlock" or new_ld_fbs:
                evidence["ladder_fb_readback"] = dict(compile="matched", cold_reopen="matched")
            if verified := compiled.get("ladder_fb_calls"):
                evidence["ladder_fb_calls"] = dict(verified, offline="partial/opaque")
            evidence["rung_comment_count"] = sum(isinstance(line, str) and line.startswith(";*")
                                                 for line in ladder.instructions)
        if state == "compiled":
            boundary.extend(_check_warning_evidence(evidence["compile"]))
        elif any(spec["pou_type"] in {"function", "function_block"} for spec in new_pous or ()):
            boundary.append("FB 定义可以先保存，实例化后再核对下载实体。请查看编译回执中的 pou_download 状态，"
                            "默认模式下下载文件保持未验证。")
        return dict(status="passed", code=None, **published, **evidence,
                    changed_members=_part(changed, 20, lambda name: _short(name, 150), budget=500),
                    changed_member_count=len(changed),
                    applied_edits=sum(len(edits or ()) for edits in
                                      (st_edits, inline_st_edits, ld_operand_edits, device_comments,
                                       structs, global_labels, local_labels, new_pous)) + (ld_rungs is not None),
                    evidence_boundary=boundary,
                    next_actions=[_action("inspect_gx3_project", dict(path=str(output)))] if state == "compiled" else
                    [_compile_action(new_entry)])

    @staticmethod
    def _import_ladder(source, saved, ladder, **options):
        from gxworks3.adapter import CompileAndReopenReceipt

        try:
            with _native_adapter() as adapter:
                receipt = adapter.import_ladder_and_reopen(source, saved, ladder, **options)
        except ToolPreconditionError as error:
            return dict(_compile_result(CompileAndReopenReceipt("failed", error.code)), message=str(error)), None
        result = _compile_result(receipt)
        if receipt.worker is not None and (call := receipt.worker.call("ImportProjectXml")) is not None:
            result["xml_import"] = dict(hresult=call.hresult, return_code=call.return_code, errors=call.data.get("errors"))
        if receipt.ladder_import_diagnostic is not None:
            result["ladder_import_diagnostic"] = receipt.ladder_import_diagnostic
        if receipt.worker is not None and (call := receipt.worker.call("GetFileListForDownload")) is not None:
            files = [dict(name=_short(row["name"], 100), bytes=row["bytes"]) for row in call.data.get("files", ())]
            result["warm_pou_download"] = dict(hresult=call.hresult, return_code=call.return_code,
                                               files=files[:12], file_count=len(files))
        result["xml_export"] = {phase: dict(status=item.status, code=item.code, bytes=item.bytes)
                                for phase, item in (("compile", receipt.xml_export.compile),
                                                    ("cold_reopen", receipt.xml_export.cold_reopen))}
        return result, saved.read_bytes() if result["status"] == "passed" else None

    @staticmethod
    def _compile(source, saved, *, export_xml=False, timeout=90, check_program=True,
                 expected_comments=None, comment_context="MAIN"):
        from gxworks3.adapter import CompileAndReopenReceipt

        try:
            with _native_adapter() as adapter:
                receipt = adapter.compile_and_reopen_gx3(source, save_output_path=saved, export_xml=export_xml, timeout=timeout,
                                                         check_program=check_program, expected_comments=expected_comments,
                                                         comment_context=comment_context)
        except ToolPreconditionError as error:
            return dict(_compile_result(CompileAndReopenReceipt("failed", error.code)), message=str(error)), None
        result = _compile_result(receipt)
        if export_xml:
            result["xml_export"] = {phase: dict(status=item.status, code=item.code, bytes=item.bytes) for phase, item in
                                    (("compile", receipt.xml_export.compile), ("cold_reopen", receipt.xml_export.cold_reopen))}
        raw = saved.read_bytes() if saved is not None and result["status"] == "passed" else None
        return result, raw

    @staticmethod
    def _project_diagnostics(entry):
        from plc.st_validation import inspect_analysis

        cpu = entry.project["cpu"]
        counts, diagnostics, count = Counter(error=0, warning=0, unverified=0), [], 0
        writes = []
        for source, summary in zip(entry.project["sources"], entry.sources):
            if source["language"] == "ST":
                language, blocks = "st", source.get("blocks", ())
            elif source["language"] == "LD":
                language, blocks = "inline_st", source.get("inline_st", {}).values()
            else:
                continue
            context = _context(entry, source)
            for block in blocks:
                if language == "inline_st" and not block["rung_ids"]:
                    continue
                count += 1
                report = inspect_analysis(entry.st_context.block(source, block, language))
                counts.update(report["counts"])
                writes.extend(dict(row, source_id=summary["source_id"], block_id=block["id"])
                              for row in report["repeated_bit_writes"])
                for row in report["findings"]:
                    if row["severity"] in {"error", "warning"}:
                        diagnostics.append(dict(_diagnostic(row, cpu, context), source_id=summary["source_id"],
                                                block_id=block["id"], language=language))
        rows = _part(sorted(diagnostics, key=_severity), 15, lambda row: row, budget=5400)
        return dict(dialect="gx3_strict", checked_blocks=count, diagnostics=rows, truncated=len(rows) < len(diagnostics),
                    **_write_review(writes, 4600),
                    **{f"{key}_count": value for key, value in counts.items()})

    def get_gx3_compile_status(self, *, request_key, scenario_id=None):
        if self.compile_requests is None:
            raise ToolPreconditionError("PERMISSION_DENIED", "查询编译回执需要本地 MCP 会话。")
        return self.compile_requests.status(request_key, scenario_id=scenario_id)

    def compile_gx3_project(self, *, gx3_ref=None, path=None, save_output_path=None, export_xml=False, timeout=90,
                            check_program=True, verify_output=False, request_key=None, scenarios=None, recheck_of=None):
        options = dict(export_xml=export_xml, timeout=timeout, check_program=check_program, verify_output=verify_output)
        if (scenarios is not None or recheck_of is not None) and request_key is None:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "场景验证需要 request_key 和 save_output_path。")
        if request_key is not None:
            if self.compile_requests is None:
                raise ToolPreconditionError("PERMISSION_DENIED", "持久编译回执需要本地 MCP 会话。")
            return self.compile_requests.submit(request_key, self, gx3_ref=gx3_ref, path=path,
                                                save_output_path=save_output_path, scenarios=scenarios,
                                                recheck_of=recheck_of, **options)
        return self.compile_prepared(*self.prepare_compile(gx3_ref, path, save_output_path), **options)

    def prepare_compile(self, gx3_ref, path, save_output_path):
        output = _output_path(save_output_path) if save_output_path is not None else None
        entry = self._load(gx3_ref, path)
        _cpu(entry.project["cpu"])
        return entry, self.inspection.project_bytes(entry), output

    def compile_prepared(self, entry, source, output, *, export_xml, timeout, check_program, verify_output,
                         on_return=None):
        comment_context = next((name for name in entry.project["metadata"]["programs"] if name.strip() and len(name) <= 256),
                               "MAIN")
        with TemporaryDirectory(prefix="gx3-authoring-") as work:
            stage = Path(work) / "input.gx3"
            stage.write_bytes(source)
            compiled, raw = self._compile(stage, Path(work) / "compiled.gx3" if output else None,
                                          export_xml=export_xml, timeout=timeout, check_program=check_program,
                                          expected_comments=_comment_sample(entry.project["comments"]),
                                          comment_context=comment_context)
            if on_return is not None:
                on_return(compiled)
        diagnostics = self._project_diagnostics(entry)
        receipt = dict(compiled, native_summary=_native_summary(compiled),
                       output_path=None, gx3_ref=None, static_diagnostics=diagnostics,
                       evidence_boundary=[_NATIVE, _STATIC, *_check_warning_evidence(compiled)], next_actions=[])
        source_id = gx3_file_id(entry.path, source)
        if raw is not None:
            published, _ = self._publish(raw, output, "compiled", verify_output=verify_output,
                                         compilation=compiled, source_id=source_id,
                                         expected_comments=_comment_sample(entry.project["comments"]))
            receipt.update(published, next_actions=[_action("inspect_gx3_project", dict(path=str(output)))])
        elif compiled["status"] == "passed":
            receipt["next_actions"] = [_compile_action(entry)]
        elif diagnostics["error_count"] or compiled["compile"]["errors"]:
            receipt["next_actions"] = [_action("edit_gx3_project", dict(gx3_ref=entry.ref), required=("output_path",))]
        if raw is None:
            receipt["engineering_delivery"] = gx3_delivery(
                entry.project["cpu"], source_id=source_id, compilation=compiled, publish=output is not None,
                program=entry.project["metadata"]["programs"])
        return receipt
