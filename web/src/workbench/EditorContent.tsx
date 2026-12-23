// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import {
  ArrowDownToLine,
  ChevronRight,
  FileCheck2,
  FileCode2,
  FolderOpen,
  GitBranch,
  LoaderCircle,
  Plus,
  ShieldCheck,
  Workflow,
} from "lucide-react";
import type { Dispatch, ReactNode, SetStateAction } from "react";
import { lazy } from "react";
import type { Job, JobKind, Json, Project, Proposal, PreviewDocument, ProgramDocument } from "../api/client";
import { activeJob, api, artifactUrl, isFBDModel, isSFCModel, isFBDEditorView } from "../api/client";
import { Badge, Button } from "../components/ui";
import { FirstProjectGuide } from "../features/FirstProjectGuide";
import { useGenerationResult } from "../features/GenerationResult";
import type { IssueContext } from "../features/ProgramExplorer";
import type { CreationWorkflow, TaskPurpose } from "../features/conversationRouting";
import type { GXWSourceView } from "../api/gxw";
import type { useGXWSource } from "./useGXWSource";
import type { CreationCapabilities } from "./useCapabilities";
import { DataView } from "./ResultViews";

const CapabilityReview = lazy(() =>
  import("../features/CapabilityReview").then((module) => ({ default: module.CapabilityReview })),
);
const DeliverySummary = lazy(() =>
  import("../features/DeliverySummary").then((module) => ({ default: module.DeliverySummary })),
);
const IssueCards = lazy(() =>
  import("../features/ProgramExplorer").then((module) => ({ default: module.IssueCards })),
);
const ProgramExplorer = lazy(() =>
  import("../features/ProgramExplorer").then((module) => ({ default: module.ProgramExplorer })),
);

const SimulationWorkbench = lazy(() =>
  import("../features/SimulationWorkbench").then((module) => ({
    default: module.SimulationWorkbench,
  })),
);
const FBDPanel = lazy(() =>
  import("../features/FBDPanel").then((module) => ({ default: module.FBDPanel })),
);
const SFCPanel = lazy(() =>
  import("../features/SFCPanel").then((module) => ({ default: module.SFCPanel })),
);

export type EditorContentProps = {
  visibleTab: string;
  loading: boolean;
  project: Project | null;
  pid: string;
  t: (s: string) => string;
  canWrite: boolean;
  setModal: Dispatch<SetStateAction<string>>;
  vid: string;
  selectedProposal: Proposal | null;
  preview: PreviewDocument | null;
  version: NonNullable<Project["versions"]>[number] | undefined;
  gxwSource: ReturnType<typeof useGXWSource>;
  onImport: () => void;
  visibleProgram: ProgramDocument | null | undefined;
  showFBDProposal: (value: Proposal) => Promise<void>;
  svg: string;
  generationResult: ReturnType<typeof useGenerationResult>;
  setPanel: Dispatch<SetStateAction<string>>;
  creation: CreationCapabilities | null;
  jobs: Job[];
  setDrafts: Dispatch<SetStateAction<Record<TaskPurpose, string>>>;
  setTask: Dispatch<SetStateAction<TaskPurpose>>;
  setWorkflow: Dispatch<SetStateAction<CreationWorkflow>>;
  setReviewRequested: Dispatch<SetStateAction<boolean>>;
  guarded: (action: () => Promise<void>) => Promise<void>;
  submitJob: (kind: JobKind, extra?: Record<string, unknown>) => Promise<void>;
  refresh: number;
  diagnosticJobId: string;
  versionDrawing: { key: string; svg: string } | null;
  proposals: Proposal[];
  theme: "light" | "dark";
  network: Record<string, Json> | null;
  jumpVersion: string;
  jumpAddress: string;
  selectNetwork: (id: string) => void;
  st: string | null;
  operations: { [key: string]: boolean };
  setNetwork: Dispatch<SetStateAction<Record<string, Json> | null>>;
  networks: Record<string, Json>[];
  setJumpAddress: Dispatch<SetStateAction<string>>;
  setJumpVersion: Dispatch<SetStateAction<string>>;
  setTab: Dispatch<SetStateAction<string>>;
  setIssueContext: Dispatch<SetStateAction<(IssueContext & { versionId: string }) | undefined>>;
  setReport: Dispatch<SetStateAction<Json>>;
  status: (value?: string | null) => ReactNode;
  refreshAll: () => void;
  issueContext: (IssueContext & { versionId: string }) | undefined;
  proposeExecution: (action: string, planId?: string, versionId?: string) => Promise<void>;
};

export function EditorContent({
  visibleTab,
  loading,
  project,
  pid,
  t,
  canWrite,
  setModal,
  vid,
  selectedProposal,
  preview,
  version,
  gxwSource,
  onImport,
  visibleProgram,
  showFBDProposal,
  svg,
  generationResult,
  setPanel,
  creation,
  jobs,
  setDrafts,
  setTask,
  setWorkflow,
  setReviewRequested,
  guarded,
  submitJob,
  refresh,
  diagnosticJobId,
  versionDrawing,
  proposals,
  theme,
  network,
  jumpVersion,
  jumpAddress,
  selectNetwork,
  st,
  operations,
  setNetwork,
  networks,
  setJumpAddress,
  setJumpVersion,
  setTab,
  setIssueContext,
  setReport,
  status,
  refreshAll,
  issueContext,
  proposeExecution,
}: EditorContentProps) {
  const source = !preview ? gxwSource?.view : null;
  return loading && project?.id !== pid ? (
    <div className="empty-state">
      <LoaderCircle size={28} className="spin" />
      <p>{t("正在读取工程")}</p>
    </div>
  ) : !project || project.id !== pid ? (
    <div className="empty-state">
      <FolderOpen size={42} />
      <h2>{t("打开本地工程")}</h2>
      <Button variant="primary" disabled={!canWrite} onClick={() => setModal("new")}>
        <Plus size={16} />
        {t("新建工程")}
      </Button>
    </div>
  ) : !preview && ["ladder", "st", "fbd", "sfc"].includes(visibleTab) &&
    gxwSource?.programs.length && !source ? (
    <p className="panel-empty">{t(gxwSource.loading ? "正在读取…" : "程序详情暂不可用。")}</p>
  ) : (visibleTab === 'fbd' || visibleTab === 'sfc') && visibleProgram && 'kind' in visibleProgram && visibleProgram.kind === 'source_candidate' ? (
    <div className="canvas-document"><DataView value={visibleProgram.source} /></div>
  ) : visibleTab === "sfc" ? (
    <SFCPanel
      key={`${pid}:${vid}:${selectedProposal?.id || source?.source_name || "version"}`}
      value={
        preview?.target_mode === "sfc" || (!preview && version?.target_mode === "sfc")
          ? (isSFCModel(visibleProgram) ? visibleProgram : null)
          : null
      }
      pid={pid}
      vid={vid}
      readOnly={!canWrite}
      preview={!!preview}
      t={t}
      onProposal={showFBDProposal}
      onImport={onImport}
    />
  ) : visibleTab === "fbd" &&
    (preview?.target_mode === "fbd" ||
      (!preview &&
        (version?.target_mode === "fbd" || (!version && project.target_mode === "fbd")))) ? (
    <FBDPanel
      key={`${pid}:${vid}:${selectedProposal?.id || source?.source_name || "version"}`}
      program={source?.source_name}
      value={isFBDModel(visibleProgram) ? visibleProgram : null}
      svg={svg}
      pid={pid}
      vid={vid}
      readOnly={!canWrite}
      preview={!!preview}
      previewEditor={
        preview?.target_mode === "fbd" && isFBDEditorView(preview.editor) ? preview.editor : undefined
      }
      t={t}
    />
  ) : visibleTab === "fbd" ? (
    <div className="empty-state">
      <GitBranch size={38} />
      <h2>{t("结构化梯形图/FBD")}</h2>
      <p>{t("导入 GXW 工程，或将当前梯形图转换为 FBD。也可以新建 FBD 工程直接生成。")}</p>
    </div>
  ) : !version && !preview ? (
    generationResult.id ? (
      <div className="empty-state">
        <Workflow size={44} />
        <h2>
          {t(
            generationResult.id
              ? generationResult.blocked
                ? "生成的程序与需求不一致"
                : generationResult.loading
                  ? "正在读取生成结果"
                  : generationResult.proposalId
                    ? "程序已保存，等待查看"
                    : "生成结果暂不可用"
              : "工程中还没有程序",
          )}
        </h2>
        {generationResult.id && (
          <Button onClick={() => setPanel("agent")}>{t("查看生成结果")}</Button>
        )}
        <Badge>
          {project.plc_model} · {project.target_mode.toUpperCase()}
        </Badge>
      </div>
    ) : (
      <FirstProjectGuide
        example={creation?.starter_requirement || ""}
        t={t}
        hasSpec={!!project.confirmed_spec}
        disabled={!canWrite || jobs.some(activeJob)}
        onExample={(value) => {
          setDrafts((before) => ({ ...before, create: value }));
          setTask("create");
          setWorkflow(project.target_mode === "ladder" ? "direct" : "review");
          setReviewRequested(false);
          setPanel("agent");
        }}
        onSpec={() => setPanel("spec")}
        onGenerate={() => void guarded(() => submitJob("generation"))}
      />
    )
  ) : visibleTab === "delivery" ? (
    <DeliverySummary
      key={`${pid}:${vid}`}
      pid={pid}
      vid={vid}
      t={t}
      refreshKey={refresh}
      readOnly={!canWrite}
    />
  ) : visibleTab === "ladder" ? (
    <ProgramExplorer
      key={`${pid}:${vid}:${selectedProposal?.id || diagnosticJobId || "version"}`}
      pid={pid}
      vid={vid}
      program={source?.language === "ladder" ? source.source_name : undefined}
      proposalId={preview ? selectedProposal?.id : undefined}
      jobId={preview && diagnosticJobId ? diagnosticJobId : undefined}
      refreshKey={`${refresh}:${versionDrawing?.key || ""}`}
      changeSummary={
        preview
          ? selectedProposal?.summary
          : proposals.find(
            (p) =>
              p.action === "accept_local" &&
              p.status === "accepted" &&
              p.result?.version_id === vid,
          )?.summary
      }
      theme={theme}
      selectedNetwork={String(network?.id || "")}
      initialAddress={jumpVersion === vid ? jumpAddress : ""}
      t={t}
      onNetwork={selectNetwork}
    />
  ) : visibleTab === "st" ? (
    source?.language === "st" ? <STSource source={source} t={t} /> : <div className="code-view">
      <header>
        <FileCode2 size={15} />
        {preview
          ? "candidate.st"
          : version?.artifacts?.find((a) => a.id === "st")?.filename || "ST"}
        <span className="spacer" />
        {!preview &&
          version?.artifacts
            ?.filter((a) => a.id === "st" && a.available)
            .map((a) => (
              <a key={a.id} href={artifactUrl(pid, vid, a.id, true)} download>
                <ArrowDownToLine size={14} />
                {t("下载")}
              </a>
            ))}
      </header>
      <pre>{preview ? preview.st ?? t("此版本没有该产物") : st ?? t("此版本没有该产物")}</pre>
    </div>
  ) : visibleTab === "diagnostics" ? (
    <div className="document-view">
      <div className="content-heading">
        <h2>{t("诊断")}</h2>
        <Button
          disabled={!canWrite || !operations.diagnose}
          onClick={() => void guarded(() => submitJob("review", { deep: false }))}
        >
          <ShieldCheck size={15} />
          {t("本地检查")}
        </Button>
      </div>
      <CapabilityReview metadata={version} t={t} />
      <IssueCards
        pid={pid}
        vid={vid}
        readOnly={!canWrite || !operations.simulation}
        t={t}
        refreshKey={refresh}
        onNetwork={(id, address) => {
          setNetwork({ ...networks.find((n) => n.id === id), id, version_id: vid });
          setJumpAddress(address || "");
          setJumpVersion(vid);
          setTab("ladder");
        }}
        onTest={(issue) => {
          setIssueContext({ ...issue, versionId: vid });
          setTab("simulation");
        }}
      />
    </div>
  ) : visibleTab === "reports" ? (
    <div className="document-view">
      <div className="content-heading">
        <h2>{t("检查报告")}</h2>
        <Button
          disabled={!canWrite || !operations.diagnose}
          onClick={() => void guarded(() => submitJob("review"))}
        >
          <FileCheck2 size={15} />
          {t("本地检查")} + AI
        </Button>
      </div>
      {project.reports?.length ? (
        project.reports.map((r) => (
          <button
            className="report-item"
            key={r.report_id}
            onClick={() =>
              void guarded(async () => {
                setReport(await api(`/projects/${pid}/reports/${r.report_id}`));
                setModal("report");
              })
            }
          >
            <FileCheck2 size={20} />
            <span>
              {r.summary || r.report_id}
              <small className="mono">
                {r.base_version_id} · {r.report_id}
              </small>
            </span>
            {status(r.status)}
            <ChevronRight size={16} />
          </button>
        ))
      ) : (
        <div className="panel-empty">{t("没有检查报告")}</div>
      )}
    </div>
  ) : (
    <div className="document-view">
      <div className="content-heading">
        <h2>{t("仿真记录")}</h2>
        <Button
          disabled={!canWrite || !!preview || !operations.simulation}
          onClick={() => void guarded(() => submitJob("test_plan"))}
        >
          <Plus size={15} />
          {t("生成测试方案")}
        </Button>
      </div>
      {operations.simulation ? (
        <SimulationWorkbench
          key={`${pid}:${vid}`}
          pid={pid}
          vid={vid}
          readOnly={!canWrite || !operations.simulation}
          t={t}
          refreshKey={refresh}
          onSaved={refreshAll}
          issueContext={issueContext}
          initialPlanId={issueContext?.planId}
          onExecute={(planId) => guarded(() => proposeExecution("simulation", planId))}
          onDebug={(runId) => guarded(() => submitJob("debug_plan", { run_id: runId }))}
        />
      ) : (
        <p>{t("此程序形式尚未接通仿真。")}</p>
      )}
    </div>
  );
}


function STSource({ source, t }: { source: GXWSourceView; t: (message: string) => string }) {
  const fields = [
    ["name", "名称"], ["data_type", "数据类型"], ["class_name", "类别"],
    ["initial_value", "初始值"], ["device", "软元件"], ["iec_address", "IEC 地址"], ["comment", "注释"],
  ];
  const kind = source.unit_kind === "function_block" ? "功能块" :
    source.unit_kind === "function" ? "函数" : "程序";
  return <div className="code-view">
    <header><FileCode2 size={15} />{source.source_name} · {t(kind)}</header>
    <pre>{String(source.model.st_text ?? "")}</pre>
    {source.declaration_tables.map((table) => (
      <details className="gxw-declaration-table" key={String(table.source_name)} open={table.scope !== "global"}>
        <summary>{String(table.source_name)}</summary>
        {Array.isArray(table.rows) && table.rows.length > 0 ? <table className="gxw-declarations">
          <thead><tr>{fields.map(([field, label]) => <th key={field}>{t(label)}</th>)}</tr></thead>
          <tbody>{table.rows.map((entry, index) => {
            const row = entry as Record<string, Json>;
            return <tr key={index}>{fields.map(([field]) => <td key={field}>{String(row[field] ?? "")}</td>)}</tr>;
          })}</tbody>
        </table> : <p>{String(table.reason ?? t("无声明"))}</p>}
      </details>
    ))}
  </div>;
}
