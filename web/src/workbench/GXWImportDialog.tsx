// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import type { GXWSourceSummary } from "../api/gxw";
import { Button, Modal } from "../components/ui";
import type { GXWImportModel } from "./useGXWImport";

export function GXWImportDialog({ open, model, enabled, t }: {
  open: boolean;
  model: GXWImportModel;
  enabled: boolean;
  t: (message: string) => string;
}) {
  const { inspection, program, phase } = model;
  const selected = inspection?.programs.find((source) => source.source_name === program);
  const current = selected?.language === "ladder" && inspection?.selected_source?.source_name === program
    ? inspection : null;
  const coverage = current?.coverage;
  const calls = current?.fb_calls ?? [];
  const label = (source: GXWSourceSummary) =>
    `${source.name} · ${source.language === "ladder" ? t("梯形图") : source.language?.toUpperCase() || t("未知语言")}${!source.readable && source.reason ? ` · ${source.reason}` : ""}`;
  const programs = inspection?.programs.filter((source) => source.unit_kind === "program") || [];
  const blocks = inspection?.programs.filter((source) => source.unit_kind === "function_block") || [];
  const functions = inspection?.programs.filter((source) => source.unit_kind === "function") || [];
  return <Modal open={open} onOpenChange={(value) => !value && model.close()} title={t("导入 GXW 工程")}
    description={t("读取工程文件并保存到本地项目，不需要启动 GX Works2。")}>
    <div className="form gxw-import">
      {model.currentProject && <label>{t("导入到")}
        <select value={model.destination ? "current" : "new"} disabled={model.busy || !enabled}
          onChange={(event) => model.selectDestination(event.target.value === "current")}>
          <option value="new">{t("新建项目")}</option>
          <option value="current">{model.currentProject.name}</option>
        </select>
      </label>}
      <label>{t("选择 GXW 工程")}
        <input type="file" accept=".gxw" disabled={phase === "importing" || !enabled}
          onChange={(event) => {
            const files = Array.from(event.target.files || []);
            event.target.value = "";
            void model.open(files, !!model.destination);
          }} />
      </label>
      {model.filename && <p className="gxw-filename">{model.filename}</p>}
      {model.busy && <p role="status">{t(phase === "importing" ? "正在导入工程…" : "正在检查工程…")}</p>}
      {inspection && <>
        <p className="muted">CPU：{inspection.cpu_menu}</p>
        {inspection.integrity.supported === false && <p role="alert">{String(inspection.integrity.message)}</p>}
        <label>{t("选择程序、功能块或函数")}
          <select aria-label={t("选择程序、功能块或函数")} value={program}
            disabled={model.busy || !enabled} onChange={(event) => void model.selectProgram(event.target.value)}>
            <option value="">{t("请选择要导入的对象")}</option>
            {programs.length > 0 && <optgroup label={t("程序")}>
              {programs.map((source) => <option key={source.source_name} value={source.source_name} disabled={!source.readable}>{label(source)}</option>)}
            </optgroup>}
            {blocks.length > 0 && <optgroup label={t("功能块")}>
              {blocks.map((source) => <option key={source.source_name} value={source.source_name} disabled={!source.readable}>{label(source)}</option>)}
            </optgroup>}
            {functions.length > 0 && <optgroup label={t("函数")}>
              {functions.map((source) => <option key={source.source_name} value={source.source_name} disabled={!source.readable}>{label(source)}</option>)}
            </optgroup>}
          </select>
        </label>
        {selected && <p className="muted">{t(selected.offline_editable ? "所选对象支持离线修改。" : "所选对象的修改能力受当前文件内容限制。")}</p>}
        {coverage && typeof coverage.partial_network_count === "number" && <div className="gxw-coverage">
          <p>{t("已解码指令")} {Number(coverage.decoded_instruction_count)} · {t("完整网络")} {Number(coverage.parsed_network_count)}
            {" · "}{t("部分解析网络")} {coverage.partial_network_count} · {t("未解析网络")} {Number(coverage.unparsed_network_count)}</p>
          {Array.isArray(coverage.unknown_instructions) && coverage.unknown_instructions.length > 0 &&
            <details><summary>{t("未解码记录")} · {coverage.unknown_instructions.length}</summary>
              <ul>{coverage.unknown_instructions.map(row =>
                <li key={row.record_index}>#{row.record_index} · {row.reason}</li>)}</ul>
            </details>}
          {calls.length > 0 && <details>
            <summary>{t("已绑定调用")} {Number(coverage.bound_fb_call_count)} / {calls.length}</summary>
            <ul>{calls.map((call, index) => <li key={index}>
              <strong>{String(call.instance ?? "—")}</strong> · {String(call.definition ?? "—")} · {t(
                call.binding_status === "bound" ? "绑定完整" : call.binding_status === "partial" ? "部分绑定" : "未解析")}
              {Array.isArray(call.bindings) && <div>{call.bindings.map(pin =>
                `${pin.formal} ${pin.direction === "input" ? "←" : "→"} ` +
                (pin.binding_kind === "unconnected" ? t("未接线") :
                  pin.binding_kind === "shared_in_out" ? `${pin.actual} (${t("共用实参")})` : pin.actual ?? "?")
              ).join(" · ")}</div>}
              {Array.isArray(call.issues) && call.issues.map(issue => <div className="muted" key={issue}>{issue}</div>)}
            </li>)}</ul>
          </details>}
        </div>}
        {selected?.reason && <details><summary>{t("读取与修改限制")}</summary><p>{selected.reason}</p></details>}
      </>}
      {model.error && <p role="alert" className="gxw-import-error">{model.error}</p>}
      <div className="proposal-actions">
        <Button disabled={phase === "importing"} onClick={model.close}>{t("取消")}</Button>
        <Button variant="primary" disabled={!enabled || model.busy || inspection?.integrity.supported === false || !selected?.readable}
          onClick={() => void model.save()}>{t("导入工程")}</Button>
      </div>
    </div>
  </Modal>;
}
