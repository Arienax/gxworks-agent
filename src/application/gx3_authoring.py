# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Coordinate static checks, isolated GX3 writes, and headless native receipts."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from itertools import islice
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from agent_runtime.tool_errors import ToolPreconditionError
from application.gx3_inspection import _part, _select_source, _short
from plc.gx3_support import SIMULATOR_SCENARIO_TIMEOUT, SIMULATOR_SCENARIO_TIMEOUT_RANGE


_NATIVE_LOCK = Lock()
_STATIC = "gx3_strict 静态预检用于定位问题。交付前请用 GX Works3 原生编译并冷重开。"
_LD_STATIC = "静态检查覆盖梯形图 JSON 和 LDDB 回读。原生结果需编译和冷重开确认。"
_MLD_STATIC = "扩展梯级按 bodyMLD 指令流预检。助记符、标签绑定和操作数适用性由 GX Works3 原生编译确认。"
_STALE = "离线修改后编译态为 stale。请调用 compile_gx3_project 编译并冷重开。"
_NATIVE = "原生编译与冷重开依据回执中的阶段状态。PLC 现场运行尚未验证。"
_COMMENT_SAMPLE_SIZE = 16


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


def _check_warning_evidence(compiled):
    count = compiled["compile"]["check_warnings"]
    if count:
        return [f"GX Works3 原生程序检查报告了 {count} 条 check_warnings；当前原生接口只返回计数不返回逐行文本，"
                "请结合 static_diagnostics 或在 GX Works3 中复核。"]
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
    from filelock import FileLock, Timeout
    from gxworks3.adapter import GxWorks3Adapter, GxWorks3Error
    from shared.paths import local_data_dir

    try:
        with _NATIVE_LOCK:
            directory = local_data_dir() / "gxworks3-adapter"
            directory.mkdir(parents=True, exist_ok=True)
            with FileLock(str(directory / "authoring.lock"), timeout=180):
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


def _output_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or path.suffix.casefold() != ".gx3":
        raise ToolPreconditionError("GX3_OUTPUT_PATH_INVALID", "请指定一个新的 .gx3 绝对路径。")
    path = path.parent.resolve() / path.name
    if path.exists() or path.is_symlink():
        raise ToolPreconditionError("GX3_OUTPUT_EXISTS", "输出已存在，请换一个新的 .gx3 路径。")
    return path


def _publish_artifact(raw, output):
    from gxworks3.adapter import publish_new_gx3

    try:
        publish_new_gx3(raw, output)
    except FileExistsError as error:
        raise ToolPreconditionError("GX3_OUTPUT_EXISTS", "输出已存在，请换一个新的 .gx3 路径。") from error


def _action(tool, arguments=None, *, required=()):
    action = dict(tool=tool, arguments=arguments or {})
    if required:
        action["required_arguments"] = list(required)
    return action


def _compile_action(entry, path=None):
    path = path or entry.path
    arguments = dict(gx3_ref=entry.ref)
    if path is not None:
        destination = path.with_name(path.stem + ".compiled.gx3")
        if destination.exists() or destination.is_symlink() or len(destination.name) > 240:
            destination = path.with_name("compiled-" + uuid4().hex + ".gx3")
        arguments["save_output_path"] = str(destination)
    return _action("compile_gx3_project", arguments, required=() if path else ("save_output_path",))


def _context(entry=None, source=None, device_points=None):
    context = dict(device_points=device_points or {})
    if entry is not None:
        context.update(entry.st_context)
        # A sighting in the source, device memory, or comments is evidence of use.
        # It does not establish valid addresses or extend the CPU allocation.
        context["observed_devices"] = entry.observed_devices
        if source is not None:
            context["selected_source"] = dict(program=source["member"], name=source["name"])
    return context


def _inspect(text, cpu, language, context):
    from plc.st_validation import inspect_st_program

    return inspect_st_program(text, plc_model=cpu, language=language, project_context=context)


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
    elif code == "ST_SYNTAX":
        fix = "从该位置检查 ST 语句、分号和成对的括号或结束关键字。"
    elif code in {"ST_LABEL_COVERAGE", "ST_BINDING"}:
        fix = "核对 LabelData.db 中的声明、作用域和类型，再做原生编译。"
    diagnostic = dict(code=code, severity=row["severity"], line=row.get("line"), column=row.get("column"),
                      message=_short(row["message"], 170), manual_ref=citation,
                      suggestion=_short(fix or "核对该位置的类型、操作数或指令形式，再做原生编译。", 155))
    if row.get("device") in context.get("observed_devices", ()):
        diagnostic["observed_in_project"] = True
    return diagnostic


def _severity(row):
    return {"error": 0, "warning": 1, "unverified": 2}.get(row["severity"], 3)


def _summary(report, context, *, limit=30, budget=4300):
    rows = sorted(report["findings"], key=_severity)
    diagnostics = _part(rows, limit, lambda row: _diagnostic(row, report["plc_model"], context), budget=budget)
    return dict(plc_model=report["plc_model"], dialect=report["dialect"], language=report["evidence"]["language"],
                status=report["status"], syntax=report["syntax"], diagnostic_count=len(rows),
                diagnostics=diagnostics, truncated=len(diagnostics) < len(rows),
                **{f"{key}_count": count for key, count in report["counts"].items()})


def _select_edit_source(entry, kind, selector=None):
    if selector is not None:
        return _select_source(entry, selector, kind)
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
                  compile=compile, cold_reopen=cold_reopen)
    download = receipt.pou_download
    if download.status != "skipped":
        result["pou_download"] = _pou_download_summary(download)
        if download.status == "failed" or (download.status == "unsupported" and passed):
            result["message"] = _pou_download_message(download)
    return result


class GX3Authoring:
    def __init__(self, inspection):
        self.inspection = inspection

    def invoke(self, name, arguments):
        from gx3.models import GX3FormatError

        try:
            result = getattr(self, name)(**arguments)
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240)) from error
        # Preserve handles, counts and stage outcomes while reducing optional detail.
        arrays = [(result, "next_actions"), (result, "migration_findings"), (result, "diagnostics"),
                  (result, "rung_summaries"), (result.get("ladder_static_check", {}), "rung_summaries"),
                  (result.get("ladder_static_check", {}), "diagnostics"),
                  (result, "changed_members"), (result.get("static_diagnostics", {}), "diagnostics"),
                  (result.get("static_check", {}), "diagnostics")]
        arrays.extend((item, "diagnostics") for item in reversed(result.get("static_checks", ())))
        for owner, key in arrays:
            values = owner.get(key)
            while values and len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 7400:
                values.pop()
                if key in {"diagnostics", "rung_summaries"}:
                    owner["truncated"] = True
        return result

    @staticmethod
    def _readable(entry):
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

    def _publish(self, raw, output, compile_state):
        entry = self._readable(self.inspection.preview(raw))
        _publish_artifact(raw, output)
        self.inspection.register_output(entry, output, compile_state)
        return dict(output_path=str(output), gx3_ref=entry.ref, compile_state=compile_state), entry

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
        cpu = entry.project["cpu"]
        source = self.inspection.project_bytes(entry)
        with _native_adapter() as adapter:
            result = adapter.simulate_scenario(source, steps, plc_model=cpu, timeout=timeout)
        if result.code == "uncompiled_project":
            raise ToolPreconditionError("GX3_SIMULATOR_REQUIRES_COMPILE", "GX Works3 确认该工程尚未编译。",
                                        next_actions=(action,))
        simulation = result.simulation

        def diagnostics(row):
            return dict(asdict(row), sm0=bool(row.k4sm0 & 1), sm1=bool(row.k4sm0 & 2), sm403=row.sm403) if row else None

        last = simulation.diagnostics
        reply = dict(cpu=cpu, status=result.status, code=result.code, passed=result.status == "passed",
                     steps=[dict(asdict(step), diagnostics=diagnostics(step.diagnostics)) for step in result.steps],
                     failed_step=result.failed_step,
                     coverage=_scenario_coverage(entry.project, entry.xref, result),
                     simulation=dict(active=simulation.active, already_running=simulation.already_running,
                                     stopped=simulation.stopped, run_status=last.run_status if last else None,
                                     error_code=last.error_code if last else None, diagnostics=diagnostics(last)),
                     evidence_boundary=["写入和采样仅发生在本次独立 Simulator3 的工程副本中。"])
        worker = result.worker
        if worker is not None and result.code and result.code != "assertion_mismatch":
            failed = next((call for call in worker.calls if call.hresult < 0 or call.return_code not in {None, 0}), None)
            if failed is None and result.code in {"simulator_cpu_error", "simulator_plc_stopped"}:
                phase = "diagnostics" if result.failed_step is None else f"diagnostics:{result.failed_step}"
                failed = worker.call("ReadDeviceRandom", phase=phase)
            reply["native_diagnostic"] = dict(message=_short(worker.message, 240) or None,
                                              method=failed.method if failed else None,
                                              hresult=failed.hresult if failed else None,
                                              return_code=failed.return_code if failed else None)
        return reply

    def validate_gx3_st(self, *, plc_model, st_text, language="st", source_plc_model=None, gx3_ref=None, path=None,
                        device_points=None):
        from bisect import bisect_right
        import re
        from plc.gx3_migration import check_gx3_migration

        cpu = _cpu(plc_model)
        entry = self._load(gx3_ref, path) if gx3_ref is not None or path is not None else None
        if entry is not None and _cpu(entry.project["cpu"]) != cpu:
            raise ToolPreconditionError("GX3_CPU_MISMATCH", f"工程 CPU 为 {_short(entry.project['cpu'], 100)}，请使用该型号预检。")
        matched = [] if entry is None else [source for source in entry.project["sources"]
                                            if source["language"] == ("ST" if language == "st" else "LD")]
        context = _context(entry, matched[0] if len(matched) == 1 else None, device_points)
        result = _summary(_inspect(st_text, cpu, language, context), context)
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
            if entry is not None:
                arguments["gx3_ref"] = entry.ref
            if device_points is not None:
                arguments["device_points"] = device_points
            if source_plc_model is not None:
                arguments["source_plc_model"] = source_plc_model
            actions = [_action("validate_gx3_st", arguments, required=("st_text",))]
        elif entry is None:
            actions = [_action("create_gx3_project", dict(plc_model=cpu, language="st"), required=("output_path",))] if language == "st" else []
        else:
            actions = [_action("edit_gx3_project", dict(gx3_ref=entry.ref),
                               required=("output_path", "st_edits" if language == "st" else "inline_st_edits"))]
        return dict(result, evidence_boundary=[_STATIC], next_actions=actions)

    def validate_gx3_ladder(self, *, plc_model, rungs):
        from gx3.ld_mld import plan_ladder_rungs

        result, _ = plan_ladder_rungs(rungs, plc_model=plc_model)
        cpu = result["plc_model"]
        action = (_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))
                  if result["error_count"] else
                  _action("create_gx3_project", dict(plc_model=cpu, language="ladder"),
                          required=("initial_rungs", "output_path")))
        return dict(result, evidence_boundary=[_MLD_STATIC if result["write_path"] == "bodyMLD" else _LD_STATIC],
                    next_actions=[action])

    def create_gx3_project(self, *, plc_model, output_path, language="st", initial_st_text=None, initial_rungs=None,
                           device_comments=None, compile_after_create=False):
        from gx3.ld_mld import plan_ladder_rungs
        from gx3.models import GX3FormatError
        from gx3.native_support import PROTECTED_DEFAULT_CPUS
        from gx3.writer import edit_st_source, normalize_comment_changes, seed_empty_st_block, write_ld_rungs
        from plc.target_identity import is_parameter_only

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
        if initial_st_text is not None and language != "st":
            raise ToolPreconditionError("INVALID_ARGUMENTS", "initial_st_text 仅用于 language=st。")
        try:
            comments = {device: text for device, text in normalize_comment_changes(cpu, device_comments or {}).items()
                        if text is not None}
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240)) from error
        reply = dict(status="passed", code=None, cpu=cpu, language=language, output_path=None, gx3_ref=None,
                     compile_state="unavailable", evidence_boundary=[_NATIVE], next_actions=[])
        protected = cpu in PROTECTED_DEFAULT_CPUS
        protected_boundary = "该 CPU 新建工程使用受保护容器。请在 GX Works3 中打开、编辑和编译。"
        if protected and (initial_rungs is not None or initial_st_text is not None or comments or compile_after_create):
            return dict(reply, status="failed", code="GX3_PROTECTED", evidence_boundary=[protected_boundary],
                        next_actions=[_action("create_gx3_project", dict(plc_model=cpu, language=language,
                                                                         output_path=str(output)))])
        ladder = None
        if initial_rungs is not None:
            check, ladder = plan_ladder_rungs(initial_rungs, plc_model=cpu)
            reply["ladder_static_check"] = check
            if check["error_count"]:
                return dict(reply, status="failed", code="GX3_STATIC_ERRORS",
                            evidence_boundary=[_MLD_STATIC if check["write_path"] == "bodyMLD" else _LD_STATIC],
                            next_actions=[_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))])
        with TemporaryDirectory(prefix="gx3-authoring-") as work:
            stage = Path(work) / "created.gx3"
            with _native_adapter() as adapter:
                options = {"device_comments": comments} if comments else {}
                receipt = adapter.create_gx3_project(cpu, language, stage, **options)
            if receipt.status != "passed":
                return dict(reply, status="failed", code=receipt.code or "create_failed")
            raw = stage.read_bytes()
            if protected:
                entry = self.inspection.preview(raw)
                if isinstance(entry, dict) and entry["status"] == "protected":
                    _publish_artifact(raw, output)
                    return dict(reply, output_path=str(output), rung_comment_count=0, device_comment_count=0,
                                evidence_boundary=[protected_boundary],
                                next_actions=[_action("inspect_gx3_project", dict(path=str(output)))])
            if language == "st":
                seeded, block_id = seed_empty_st_block(raw)
                raw = seeded.raw
                if initial_st_text is not None:
                    entry = self._readable(self.inspection.preview(raw))
                    source, _ = _select_edit_source(entry, "st", seeded.changed_member)
                    context = _context(entry, source)
                    check = _summary(_inspect(initial_st_text, cpu, "st", context), context, budget=2300)
                    reply["static_check"] = check
                    if check["error_count"]:
                        return dict(reply, status="failed", code="GX3_STATIC_ERRORS", evidence_boundary=[_STATIC],
                                    next_actions=[_action("validate_gx3_st", dict(plc_model=cpu), required=("st_text",))])
                    raw = edit_st_source(raw, block_id, initial_st_text, member=seeded.changed_member,
                                         allow_invalid_syntax=True).raw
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
                reply.update(status=compiled["status"], code=compiled["code"], compile=compiled)
                if compiled_raw is None:
                    return reply
                raw, state = compiled_raw, "compiled"
                compiled_entry = self._readable(self.inspection.preview(raw))
                reply["ld_member"] = _select_edit_source(compiled_entry, "ld")[0]["member"]
            elif compile_after_create:
                stage.write_bytes(raw)
                compiled, compiled_raw = self._compile(stage, Path(work) / "compiled.gx3", check_program=True,
                                                       expected_comments=dict(islice(comments.items(), _COMMENT_SAMPLE_SIZE)))
                reply.update(status=compiled["status"], code=compiled["code"], compile=compiled)
                if compiled_raw is not None:
                    raw, state = compiled_raw, "compiled"
            published, entry = self._publish(raw, output, state)
        reply.update(_comment_receipt(entry.project, writes_source=bool(initial_rungs or initial_st_text)))
        if comments:
            reply["comment_registration"] = "native_registered"
        actions = [_action("inspect_gx3_project", dict(path=str(output)))]
        if state != "compiled":
            actions.insert(0, _compile_action(entry))
        if language == "st":
            actions.insert(0, _action("edit_gx3_project", dict(gx3_ref=entry.ref, st_edits=[
                dict(block_id=reply["st_block_id"])]), required=("output_path", "st_edits[0].st_text")))
        boundary = [_NATIVE if state == "compiled" else _STALE if state == "stale" else _STATIC]
        if "compile" in reply:
            boundary.extend(_check_warning_evidence(reply["compile"]))
        return dict(reply, **published, next_actions=actions, evidence_boundary=boundary)

    def edit_gx3_project(self, *, output_path, gx3_ref=None, path=None, st_edits=None, inline_st_edits=None,
                         ld_operand_edits=None, ld_rungs=None, device_comments=None, allow_static_errors=False,
                         structs=None, global_labels=None, local_labels=None, new_pous=None):
        from gx3.ld_mld import plan_ladder_rungs
        from gx3.models import GX3FormatError
        from gx3.writer import (GX3NativeCommentImportRequired, edit_device_comments, edit_inline_st_source,
                                edit_ld_operand, edit_st_source, normalize_comment_changes, reconcile_comment_import,
                                write_ld_rungs)

        output = _output_path(output_path)
        entry = self._load(gx3_ref, path)
        operations, checks = [], []
        cpu = _cpu(entry.project["cpu"])
        if any((structs, global_labels, local_labels, new_pous)):
            from gxworks3.project_xml import preflight_declarations

            try:
                preflight_declarations(cpu, structs=structs or (), global_labels=global_labels or (),
                                       local_labels=local_labels or (), new_pous=new_pous or ())
            except (KeyError, TypeError, ValueError) as error:
                raise ToolPreconditionError("invalid_declarations", _short(str(error), 220)) from error
        st_count = len(st_edits or ()) + len(inline_st_edits or ())
        for kind, edits, writer in (("st", st_edits, edit_st_source), ("inline_st", inline_st_edits, edit_inline_st_source),
                                    ("ld", ld_operand_edits, edit_ld_operand)):
            for edit in edits or ():
                source, summary = _select_edit_source(entry, kind, edit.get("source"))
                block = _block_id(source, kind, edit.get("block_id"))
                if kind == "ld":
                    args = (edit["position"], edit["operand_index"], edit["replacement"])
                    kwargs = {}
                else:
                    args = (edit["st_text"],)
                    context = _context(entry, source)
                    check = _summary(_inspect(args[0], cpu, kind, context), context, budget=4000 if st_count == 1 else 1050)
                    checks.append(dict(check, source_id=summary["source_id"], block_id=block))
                    kwargs = {"allow_invalid_syntax": True}
                operations.append((writer, (block, *args), {"member": source["member"], **kwargs}))
        ld_check, ladder, pou = None, None, None
        if ld_rungs is not None:
            source, summary = _select_edit_source(entry, "ld", ld_rungs.get("source"))
            member = source["member"]
            mode = ld_rungs.get("mode", "replace")
            ld_check, ladder = plan_ladder_rungs(ld_rungs["rungs"], plc_model=cpu)
            ld_check["source_id"] = summary["source_id"]
            if mode == "replace" and any(kwargs["member"] == member for _, _, kwargs in operations):
                raise ToolPreconditionError("INVALID_ARGUMENTS", "替换整个梯形图时，请把同一来源的操作数或 Inline ST 改动写入下一份工程。")
            if ladder is None:
                operations.append((write_ld_rungs, (ld_rungs["rungs"],), {"member": member, "mode": mode}))
            elif source["name"] != member:
                pou = source["name"]
        ld_locals = []
        other_locals = []
        for label_group in local_labels or ():
            if ladder is not None and pou and label_group["pou"].casefold() == pou.casefold():
                ld_locals.extend(label_group["declarations"])
            else:
                other_locals.append(label_group)
        declarations = {key: value for key, value in (
            ("structs", structs), ("global_labels", global_labels), ("local_labels", other_locals), ("new_pous", new_pous)
        ) if value}
        if ld_rungs is None and not operations and not device_comments and not declarations:
            raise ToolPreconditionError("INVALID_ARGUMENTS", "请至少提供一项编辑。")
        rejected = any(check["error_count"] for check in checks) and not allow_static_errors
        visible = _part(sorted(checks, key=lambda check: (-check["error_count"], -check["warning_count"])),
                        30, lambda check: check, budget=4650)
        evidence = dict(static_checks=visible, static_check_count=len(checks), static_checks_truncated=len(visible) < len(checks))
        if ld_check is not None:
            evidence["ladder_static_check"] = ld_check
        if rejected or ld_check is not None and ld_check["error_count"]:
            action = (_action("validate_gx3_ladder", dict(plc_model=cpu), required=("rungs",))
                      if ld_check is not None and ld_check["error_count"] else
                      _action("validate_gx3_st", dict(plc_model=cpu, gx3_ref=entry.ref,
                                                    language=visible[0]["language"]), required=("st_text",)))
            return dict(status="failed", code="GX3_STATIC_ERRORS", output_path=None, gx3_ref=None, compile_state=None,
                        applied_edits=0, changed_members=[], **evidence,
                        evidence_boundary=[(_MLD_STATIC if ld_check["write_path"] == "bodyMLD" else _LD_STATIC)
                                           if ld_check is not None and ld_check["error_count"] else _STATIC],
                        next_actions=[action])
        raw = self.inspection.project_bytes(entry)
        changed = []
        comment_registration = None
        try:
            if device_comments:
                comments = normalize_comment_changes(cpu, device_comments)
                try:
                    edited = edit_device_comments(raw, comments)
                except GX3NativeCommentImportRequired:
                    additions = {device: text for device, text in comments.items() if text is not None}
                    if additions:
                        with TemporaryDirectory(prefix="gx3-comments-") as work:
                            source = Path(work) / "source.gx3"
                            saved = Path(work) / "comments.gx3"
                            source.write_bytes(raw)
                            with _native_adapter() as adapter:
                                adapter.import_device_comments(source, saved, plc_model=cpu, device_comments=additions)
                            imported = saved.read_bytes()
                        raw, comment_changes = reconcile_comment_import(
                            raw, imported,
                            original_orphans=entry.project["non_native_comment_members"],
                        )
                        changed.extend(comment_changes)
                        comment_registration = "native_registered"
                else:
                    if edited.raw != raw:
                        changed.append(edited.changed_member)
                    raw = edited.raw
                    comment_registration = "existing_registered_dc"
            for writer, args, kwargs in operations:
                edited = writer(raw, *args, **kwargs)
                if edited.raw != raw and edited.changed_member not in changed:
                    changed.append(edited.changed_member)
                raw = edited.raw
            if declarations:
                from gx3.container import read_container

                with TemporaryDirectory(prefix="gx3-declarations-") as work:
                    source, saved = Path(work) / "source.gx3", Path(work) / "declarations.gx3"
                    source.write_bytes(raw)
                    with _native_adapter() as adapter:
                        adapter.import_project_declarations(source, saved, plc_model=cpu, **declarations)
                    imported = saved.read_bytes()
                before, after = read_container(raw).members, read_container(imported).members
                changed.extend(name for name in sorted(before.keys() | after.keys())
                               if name not in changed and before.get(name) != after.get(name))
                raw = imported
        except GX3FormatError as error:
            raise ToolPreconditionError("GX3_EDIT_UNSUPPORTED", _short(str(error), 240), details=evidence) from error
        state = "stale"
        if ladder is not None:
            from gx3.container import read_container

            staged = self._readable(self.inspection.preview(raw))
            with TemporaryDirectory(prefix="gx3-ladder-import-") as work:
                candidate, saved = Path(work) / "source.gx3", Path(work) / "compiled.gx3"
                candidate.write_bytes(raw)
                compiled, imported = self._import_ladder(
                    candidate, saved, ladder, plc_model=cpu, pou_name=pou, mode=mode, local_labels=ld_locals,
                    expected_comments=_comment_sample(staged.project["comments"]))
            evidence["compile"] = compiled
            if imported is None:
                return dict(status="failed", code=compiled["code"], output_path=None, gx3_ref=None, compile_state=None,
                            applied_edits=0, changed_members=[], **evidence, evidence_boundary=[_NATIVE], next_actions=[])
            before, after = read_container(raw).members, read_container(imported).members
            changed.extend(name for name in sorted(before.keys() | after.keys())
                           if name not in changed and before.get(name) != after.get(name))
            raw, state = imported, "compiled"
        published, new_entry = self._publish(raw, output, state)
        evidence.update(_comment_receipt(
            new_entry.project, writes_source=bool(st_edits or inline_st_edits or ld_operand_edits or ld_rungs or new_pous),
            old_statements=_statement_ids(entry.project),
        ))
        if comment_registration:
            evidence["comment_registration"] = comment_registration
        boundary = [_NATIVE if ladder is not None else _STALE]
        if ladder is not None:
            evidence["rung_comment_count"] = sum(isinstance(line, str) and line.startswith(";*")
                                                 for line in ladder.instructions)
            boundary.extend(_check_warning_evidence(evidence["compile"]))
        elif any(spec["pou_type"] in {"function", "function_block"} for spec in new_pous or ()):
            boundary.append("新增 FB/FUN 须由扫描程序调用。请核对编译回执中的 pou_download 状态，"
                            "默认模式下下载文件保持未验证。")
        return dict(status="passed", code=None, **published, **evidence,
                    changed_members=_part(changed, 20, lambda name: _short(name, 150), budget=500),
                    changed_member_count=len(changed),
                    applied_edits=sum(len(edits or ()) for edits in
                                      (st_edits, inline_st_edits, ld_operand_edits, device_comments,
                                       structs, global_labels, local_labels, new_pous)) + (ld_rungs is not None),
                    evidence_boundary=boundary,
                    next_actions=[_action("inspect_gx3_project", dict(path=str(output)))] if ladder is not None else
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
        if receipt.readback_diff is not None:
            result["readback_diff"] = receipt.readback_diff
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
        cpu = entry.project["cpu"]
        counts, diagnostics, count = Counter(error=0, warning=0, unverified=0), [], 0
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
                report = _inspect(block["source"], cpu, language, context)
                counts.update(report["counts"])
                for row in report["findings"]:
                    if row["severity"] in {"error", "warning"}:
                        diagnostics.append(dict(_diagnostic(row, cpu, context), source_id=summary["source_id"],
                                                block_id=block["id"], language=language))
        rows = _part(sorted(diagnostics, key=_severity), 15, lambda row: row, budget=5400)
        return dict(dialect="gx3_strict", checked_blocks=count, diagnostics=rows, truncated=len(rows) < len(diagnostics),
                    **{f"{key}_count": value for key, value in counts.items()})

    def compile_gx3_project(self, *, gx3_ref=None, path=None, save_output_path=None, export_xml=False, timeout=90,
                            check_program=True):
        output = _output_path(save_output_path) if save_output_path is not None else None
        entry = self._load(gx3_ref, path)
        _cpu(entry.project["cpu"])
        comment_context = next((name for name in entry.project["metadata"]["programs"] if name.strip() and len(name) <= 256),
                               "MAIN")
        with TemporaryDirectory(prefix="gx3-authoring-") as work:
            stage = Path(work) / "input.gx3"
            stage.write_bytes(self.inspection.project_bytes(entry))
            compiled, raw = self._compile(stage, Path(work) / "compiled.gx3" if output else None,
                                          export_xml=export_xml, timeout=timeout, check_program=check_program,
                                          expected_comments=_comment_sample(entry.project["comments"]),
                                          comment_context=comment_context)
        diagnostics = self._project_diagnostics(entry)
        receipt = dict(compiled, output_path=None, gx3_ref=None, static_diagnostics=diagnostics,
                       evidence_boundary=[_NATIVE, _STATIC, *_check_warning_evidence(compiled)], next_actions=[])
        if raw is not None:
            published, _ = self._publish(raw, output, "compiled")
            receipt.update(published, next_actions=[_action("inspect_gx3_project", dict(path=str(output)))])
        elif compiled["status"] == "passed":
            receipt["next_actions"] = [_compile_action(entry)]
        elif diagnostics["error_count"] or compiled["compile"]["errors"]:
            receipt["next_actions"] = [_action("edit_gx3_project", dict(gx3_ref=entry.ref), required=("output_path",))]
        return receipt
