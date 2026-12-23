# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Portable handoff summaries built from the selected version and stored evidence."""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone

from application.projects import public
from application.engineering_delivery import evaluate_gx2_version
from application.generation_support import public_generation_value


def delivery_summary(workbench, project_id, version_id, *, run_ids=None, required_checks=None):
    projects = workbench.projects
    project = projects.raw_project(project_id)
    version = projects.raw_version(project_id, version_id)
    program = projects.verified_program(project_id, version_id)
    artifacts = []
    for artifact in projects.artifacts(project_id, version_id):
        item = dict(artifact)
        if item["available"]:
            item["sha256"] = hashlib.sha256(projects.artifact(project_id, version_id, item["id"]).read_bytes()).hexdigest()
        artifacts.append(item)
    runs = []
    evaluation = evaluate_gx2_version(projects, project_id, version, run_ids=run_ids,
                                      required_checks=required_checks, history=runs)
    native = None
    if version.get("target_mode") == "fbd" and 'gxw' in version.get('artifacts', {}):
        from application.native_validation import NativeValidationService
        native = NativeValidationService(workbench).list(project_id, version_id)
    requirements = []
    if version.get("target_mode") == "ladder" and program:
        from application.simulation_workbench import SimulationWorkbenchService
        requirements = SimulationWorkbenchService(workbench).read(project_id, version_id)["requirements"]
    diff = None
    if version.get("target_mode") == "ladder" and version.get("parent_version_id"):
        from plc.core import PLCCore
        parent = projects.verified_program(project_id, version["parent_version_id"])
        if parent:
            detail = PLCCore().diff_programs(parent, program)
            diff = {k: detail[k] for k in ("added", "deleted", "modified", "device_comment_changes", "network_order_changed", "property_changes")}
    from plc.specification.provenance import decision_context
    handoff = version.get("generation_handoff") or {}
    receipt_id = handoff.get("decision_receipt_id") if isinstance(handoff, dict) else None
    receipt = projects.store.get_decision_receipt(project_id, receipt_id)
    if receipt is None and isinstance(version.get("confirmed_spec_snapshot"), dict):
        # Old versions are read as archived; do not update their hashes/files.
        receipt = decision_context(version["confirmed_spec_snapshot"]) or None
    result = public({"project_id": project_id, "project_name": project["name"], "version_id": version_id,
        "is_active_version": project.get("active_version_id") == version_id,
        "created_at": datetime.now(timezone.utc).isoformat(), "plc_model": version.get("plc_model"),
        "target_mode": version.get("target_mode"), "summary": version.get("summary"),
        "confirmed_spec": version.get("confirmed_spec_snapshot"), "confirmed_spec_hash": version.get("confirmed_spec_hash"),
        "ir_sha256": version.get("ir_sha256"), "artifacts": artifacts, "changes": diff,
        "validation_profile": version.get("validation_profile", "strict"),
        "generation_handoff": version.get("generation_handoff"),
        "decision_receipt_id": receipt_id, "decision_receipt": receipt,
        "decision_receipt_status": "available" if receipt else "not_recorded",
        "delivery": version.get("delivery"), "engineering_delivery": evaluation,
        "static_validation": version.get("validation"), "simulation_runs": runs,
        "behavior_check": version.get('behavior_check'), "activation_blocked": version.get('activation_blocked', False),
        "construction_binding": (version.get('generation_metadata') or {}).get('construction_binding'),
        "requirements": requirements, "native_validation": native,
        "reports": [r for r in projects.reports(project_id) if r.get("base_version_id") == version_id],
        "device_io": (program or {}).get("devices", {}),
        "fbd_objects": (program or {}).get("nodes", []) if version.get("target_mode") == "fbd" else [],
        "fbd_declarations": (program or {}).get("labels", {}) if version.get("target_mode") == "fbd" else {},
        "limitations": ["原生编译和运行结果按版本绑定的记录核对。",
                         "需求覆盖按关联测试的实际执行结果逐条核对。",
                         "内存后端的观测范围为软件流程；设备结果使用对应原生记录。"]}, document="delivery")
    # generation_handoff is an application-authored bounded receipt. Generic
    # metadata filtering treats every key containing "token" as a credential,
    # but ContextCompiler telemetry uses token counts. Re-project this one known
    # envelope with the generation privacy scrubber so counts survive delivery.
    result["generation_handoff"] = public_generation_value(copy.deepcopy(version.get("generation_handoff")))
    result["markdown"] = render_delivery(result)
    return result


def render_delivery(value):
    def text(v):
        # Operator/model text is literal report content, not executable Markdown
        # (images, HTML and invented headings must not be introduced by evidence).
        return re.sub(r"([\\`*_{}\[\]()#+.!<>|~-])", r"\\\1", str(v if v is not None else "未记录"))

    def cell(v):
        return text(v).replace("\n", " ").replace("\r", " ")

    def readable(v):
        if v is None or v == "":
            return "待确认"
        if isinstance(v, bool):
            return "是" if v else "否"
        if isinstance(v, list):
            return "、".join(readable(item) for item in v)
        if isinstance(v, dict):
            for key in ("label", "name", "text", "value"):
                if key in v and not isinstance(v[key], (list, dict)):
                    return readable(v[key])
            return "已记录结构化配置"
        return str(v)
    lines = [f"# 工程交付摘要 · {cell(value['project_name'])}", "",
             f"版本：{value['version_id']} · {value['plc_model']} · {value['target_mode']}",
             f"导出时间：{value['created_at']}", "",
             f"程序指纹：{value.get('ir_sha256') or '未记录 / 使用产物指纹'}",
             f"规格指纹：{value.get('confirmed_spec_hash') or '未记录'}", "",
             text(value.get("summary") or "此版本没有工程说明。"), ""]
    goal = value.get("engineering_delivery")
    if goal:
        labels = {"save": "版本保存", "native_save": "原生保存", "compile": "原生编译",
                  "cold_reopen": "冷重开", "scenarios": "测试用例", "simulator2": "Simulator2 实际执行"}
        states = {"passed": "通过", "failed": "失败", "blocked": "受阻", "unverified": "待核实",
                  "not_run": "未执行", "pending": "待执行", "running": "执行中"}
        lines += ["## 本次交付目标", "", f"目标判定为{states[goal['goal_status']]}。",
                  "", "| 检查 | 本次要求 | 结果 |", "| --- | --- | --- |"]
        for key, state in goal["checks"].items():
            required = "是" if key in goal["required_checks"] else "否"
            lines.append(f"| {labels[key]} | {required} | {cell(states.get(state, state))} |")
        if goal["activation_blocked"]:
            lines.append("当前版本包含阻止启用的诊断。")
        for row in goal["scenarios"]:
            environment = "、".join(row.get("environment", [])) or "环境未确认"
            lines.append(f"- {cell(row['scenario_id'])} · {cell(row['run_id'])} · {cell(environment)} · {states[row['status']]}")
            if row.get("reason"):
                lines.append(f"  原因 {cell(row['reason'])}")
            failure = row.get("failure")
            if failure:
                writers = "、".join(w["network"] for w in failure["writers"]) or "尚未定位"
                lines.append(f"  步骤 {cell(failure.get('step_id', failure['kind']))} · {cell(failure.get('address'))}"
                             f" · 期望 {cell(failure.get('expected'))} · 实际 {cell(failure.get('actual'))}"
                             f" · 写入网络 {cell(writers)}")
        lines.append("")
    lines += ["## I/O 与引用", "", "| 地址 | 说明 | 读取网络 | 写入网络 |", "| --- | --- | --- | --- |"]
    for address, device in value["device_io"].items():
        lines.append(f"| {cell(address)} | {cell(device.get('comment', ''))} | {cell(', '.join(device.get('read_by', [])))} | {cell(', '.join(device.get('written_by', [])))} |")
    if not value["device_io"]:
        lines.append("| 未提供梯形图地址引用表 | FBD 对象及声明见下方 | — | — |")
    if value.get("fbd_objects"):
        lines += ["", "## FBD 对象与声明", "", "| 对象 | 类型 | 设备或实例符号 |", "| --- | --- | --- |"]
        for node in value["fbd_objects"]:
            lines.append(f"| {cell(node['id'])} | {cell(node['template'])} | {cell(node['symbol'])} |")
        for name, rows in value.get("fbd_declarations", {}).items():
            lines += ["", f"声明表：{cell(name)}", "", "| 名称 | 类型 | 设备 | 注释 |", "| --- | --- | --- | --- |"]
            for row in rows:
                lines.append(f"| {cell(row.get('name'))} | {cell(row.get('data_type'))} | {cell(row.get('device', ''))} | {cell(row.get('comment', ''))} |")
    lines += ["", "## 已确认规格", ""]
    spec = value.get("confirmed_spec")
    if isinstance(spec, dict) and spec:
        lines.append(text(spec.get("summary") or spec.get("text") or "已保存规格；需求细节见以下约定。"))
        approach = spec.get("selected_approach")
        if approach:
            lines += ["", "### 选定方案", ""]
            if isinstance(approach, dict):
                lines.append(text(approach.get("name") or approach.get("title") or "已选方案"))
                if approach.get("description"):
                    lines += ["", text(approach["description"])]
            else:
                lines.append(text(readable(approach)))
        io_rows = [row for row in (spec.get("io_table") or []) if isinstance(row, dict)]
        if io_rows:
            lines += ["", "### 约定 I/O", "", "| 地址 | 用途 | 类型 |", "| --- | --- | --- |"]
            for row in io_rows:
                lines.append(f"| {cell(readable(row.get('address')))} | {cell(readable(row.get('label') or row.get('comment')))} | {cell(readable(row.get('kind')))} |")
        parameters = [row for row in (spec.get("parameters") or []) if isinstance(row, dict)]
        if parameters:
            lines += ["", "### 参数与确认事项", "", "| 事项 | 已确认值 |", "| --- | --- |"]
            for row in parameters:
                lines.append(f"| {cell(readable(row.get('name') or row.get('label') or row.get('id')))} | {cell(readable(row.get('value')))} |")
        if spec.get("user_notes"):
            lines += ["", "### 工程备注", "", text(readable(spec["user_notes"]))]
    else:
        lines.append("此版本未保存已确认规格快照。")
    lines += ["", "## 需求、方案与证据来源", ""]
    from plc.specification.provenance import intent_context
    intent = intent_context(spec)
    lineage = value.get("decision_receipt") or {}
    lineage = lineage if isinstance(lineage, dict) else {}
    requests = intent.get("requests") or []
    for row in requests:
        if isinstance(row, dict):
            lines.append(f"- 用户请求 {cell(row.get('id'))}：{cell(row.get('text'))}")
    confirmation = lineage.get("confirmation") or {}
    lines.append(f"确认来源：{cell(confirmation.get('source', '历史记录未提供来源'))}；所选方案来源：{cell(confirmation.get('selected_origin', '未记录'))}。")
    receipt = value.get("generation_handoff") or {}
    receipt = receipt if isinstance(receipt, dict) else {}
    stages = [("需求分析", lineage.get("analysis_evidence") or {})]
    selected_id = ((spec or {}).get("selected_approach") or {}).get("approach_id") if isinstance(spec, dict) else None
    stages.extend(("历史候选补查（模型使用状态未观测）", row.get("evidence") or {})
                  for row in lineage.get("proposals", []) if isinstance(row, dict)
                  and row.get("approach_id") == selected_id and row.get("evidence"))
    stages.append(("该版本生成", receipt.get("generation_evidence") or {}))
    for label, manifest in stages:
        manifest = manifest if isinstance(manifest, dict) else {}
        lines.append(f"- {label}检索状态：{cell(manifest.get('status', '未记录'))}。")
        for record in (manifest.get("records") or []):
            if not isinstance(record, dict):
                continue
            lines.append(f"  - 来源 {cell(record.get('id'))} · {cell(record.get('source'))} · 页 {cell(record.get('page'))} · {cell(record.get('role'))}；内容 SHA256：{cell(record.get('content_sha256'))}")
        if manifest.get("query_truncated") or manifest.get("omitted_ids"):
            lines.append("  - 检索预算造成省略；缺失项按检索回执检查。")
    if not requests:
        lines.append("此版本未保存原始请求来源。")
    lines.append("需求实现情况见该版本绑定的评审与测试结果。")
    lines += ["", "## 结构与静态检查", ""]
    validation = value.get("static_validation") or {}
    if value.get("validation_profile") == "generation_structural":
        lines.append("保存时检查层级：生成结构校验；未将全部语义及策略检查作为保存门槛。请结合下方评审与运行证据复核。")
    lines.append(f"记录状态：{cell(validation.get('status'))}；检查范围：结构与静态检查。")
    lines.extend(f"- {cell(message)}" for message in validation.get("messages") or [])
    for report in value.get("reports") or []:
        lines.append(f"- 评审 {cell(report.get('report_id'))}：{cell(report.get('status'))}；{cell(report.get('summary'))}")
    behavior = value.get('behavior_check') or {}
    if behavior and behavior.get('status') != 'not_applied':
        labels = {'violated':'找到违反', 'no_violation_found_in_tested_scope':'受测范围内未发现违反',
                  'unverified':'未验证'}
        lines += ["", "## 有界行为检查", "",
                  f"结果：{cell(labels.get(behavior.get('status'), '未验证'))}；"
                  f"激活受阻：{readable(bool(value.get('activation_blocked')))}。",
                  "检查提供短轨迹执行证据，范围及初值、输入、时间假设以本版本检查记录为准。"]
        coverage = behavior.get('coverage') or {}
        if 'traces_tested' in coverage:
            lines.append(f"实际检查 {cell(coverage.get('traces_tested'))} 条轨迹，最长 {cell(coverage.get('maximum_scans'))} 扫描。")
        for violation in behavior.get('violations') or []:
            detail = violation.get('reason') or (
                f"{violation.get('device') or '条件'} 预期 {readable(violation.get('expected'))}，"
                f"实际 {readable(violation.get('actual'))}")
            locations = []
            for write in violation.get('writes') or []:
                position = write.get('location') or {}
                label = f"梯级 {position.get('rung_id', position.get('rung'))}，指令 {position.get('instruction_index', position.get('instruction'))}"
                if label not in locations: locations.append(label)
            lines.append(f"- 要求 {cell(violation.get('requirement_id'))}：{cell(detail)}；"
                         f"扫描 {cell(violation.get('scan'))}；构造组 {cell(violation.get('construct_group') or violation.get('instance_id'))}。"
                         + ("写入位置：" + cell('；'.join(locations)) + "。" if locations else ''))
        gaps = [(check.get('requirement_id'), reason) for check in behavior.get('checks') or []
                if check.get('status') == 'unverified' for reason in check.get('reasons') or []]
        gaps.extend((None,gap.get('reason')) for gap in behavior.get('unsupported_or_missing') or [] if gap.get('reason'))
        gaps.extend((gap.get('requirement_id') or gap.get('id'),gap.get('reason'))
                    for gap in behavior.get('construction_gaps') or [] if gap.get('reason'))
        for requirement, reason in dict.fromkeys(gaps):
            lines.append(f"- 未验证{('：要求 ' + cell(requirement)) if requirement else ''}：{cell(reason)}。")
        for violation in behavior.get('construction_violations') or []:
            lines.append(f"- 构造引用 {cell(violation.get('instance_id'))}：{cell(violation.get('reason'))}；"
                         f"输出位置 {cell(violation.get('position'))}。")
    lines += ["", "## 本版变更", ""]
    diff = value.get("changes")
    if diff:
        for label, key in (("新增网络", "added"), ("删除网络", "deleted"), ("修改网络", "modified")):
            lines.append(f"- {label}：{', '.join(diff[key]) or '无'}")
        for change in diff.get("device_comment_changes") or []:
            lines.append(f"- 地址注释 {cell(change['address'])}：{cell(change.get('before'))} → {cell(change.get('after'))}")
        if diff.get("network_order_changed"):
            lines.append("- 网络顺序已变化。")
        if diff.get("property_changes"):
            lines.append("- 其他程序属性变化：" + cell(", ".join(diff["property_changes"])))
    else:
        lines.append("此摘要未提供与父版本的梯形图比较。")
    lines += ["", "## 需求与测试关联", ""]
    for requirement in value["requirements"]:
        tests = ", ".join(f"{r['plan_id']}/{r['test_name']}" for r in requirement["tests"])
        lines.append(f"- {cell(requirement['id'])}：{cell(requirement['text'])}；关联测试：{cell(tests or '未关联')}")
    if not value["requirements"]:
        lines.append("没有可列出的结构化需求条款。")
    lines += ["", "## 仿真证据", ""]
    for run in value["simulation_runs"]:
        lines.append(f"- {cell(run['run_id'])}：{cell(run['status'])}；后端：{cell(', '.join(run.get('backend_kinds') or []) or '未提供后端证据')}")
        if run.get("binding"):
            lines.append(f"  程序 SHA256：{cell(run['binding'].get('ir_sha256'))}；测试 SHA256：{cell(run['binding'].get('suite_sha256'))}；结果 SHA256：{cell(run['binding'].get('result_sha256'))}")
        if (run.get("verification") or {}).get("category"):
            lines.append(f"  证据说明：{cell(run['verification']['category'])}；{cell(run['verification'].get('detail', ''))}")
    if not value["simulation_runs"]:
        lines.append("尚无保存的仿真执行证据。")
    lines += ["", "## 原生验证", ""]
    records = (value.get("native_validation") or {}).get("records", [])
    if not goal or goal["checks"]["compile"] != "passed":
        lines.append("自动原生验证：未提供通过证明。")
    else:
        lines.append("该版本原生编译通过。原生保存和冷重开的结果见本次交付目标。")
    for record in records:
        outcome = {"passed": "报告通过", "failed": "报告失败", "inconclusive": "报告待确认"}.get(record["outcome"], record["outcome"])
        lines.append(f"- 操作员记录 {cell(record['id'])}：{cell(outcome)}；绑定当前文件：{readable(record['binding_current'])}；来源：操作员报告。")
        lines.append(f"  操作员：{cell(record['operator'])}；工具：{cell(record['tool_version'])}；源 GXW SHA256：{record['source_gxw_sha256']}")
        lines.extend("> " + text(line) for line in record["report"].splitlines())
        attachment = record.get("native_gxw")
        if attachment:
            lines.append(f"  原生附件：{cell(attachment['filename'])}；SHA256：{attachment['sha256']}；附件完整：{attachment['integrity_verified']}；与源文件字节一致：{attachment['matches_source_bytes']}；所选程序对象及声明一致：{attachment['selected_program_matches']}")
    lines += ["", "## 交付产物指纹", "", "| 文件 | 可用 | SHA256 |", "| --- | --- | --- |"]
    for artifact in value["artifacts"]:
        lines.append(f"| {cell(artifact.get('filename', artifact['id']))} | {'是' if artifact['available'] else '否'} | {artifact.get('sha256', '未提供')} |")
    lines += ["", "## 交付检查", ""] + [f"- {text}" for text in value["limitations"]]
    return "\n".join(lines) + "\n"
