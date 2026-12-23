// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { Json, Spec, ProgramDocument } from "../api/client";
import { activeJob, artifactUrl } from "../api/client";
import { Badge } from "../components/ui";
import { useGenerationResult } from "../features/GenerationResult";
import { clarificationSubmission } from "../features/clarificationAnswers";
import { conversationRoute } from "../features/conversationRouting";
import { statusText, statusTone } from "../i18n";
import { useCapabilities } from "../workbench/useCapabilities";
import { useComposer } from "../workbench/useComposer";
import { useJobFeed } from "../workbench/useJobFeed";
import { usePanelResize } from "../workbench/usePanelResize";
import { usePreferences } from "../workbench/usePreferences";
import { useProgramDocument } from "../workbench/useProgramDocument";
import { useWorkbenchConnection } from "../workbench/useWorkbenchConnection";
import { useSettings } from "../workbench/useSettings";

import { useCandidateReview } from "./useCandidateReview";
import { useFeedback, useGuardedAction } from "./useFeedback";
import { useGXSend } from "./useGXSend";
import { useInspectionSelection } from "./useInspectionSelection";
import { useJobCommands } from "./useJobCommands";
import { useProjectWorkspace } from "./useProjectWorkspace";
import { useGXWImport } from "./useGXWImport";
import { useGXWSource } from "./useGXWSource";
import { useSpecificationDraft } from "./useSpecificationDraft";
import { useWorkspaceBinding } from "./useWorkspaceBinding";
import { api } from "../api/client";
import type { WorkbenchConnection } from "../api/client";

export function useWorkbenchController() {
  const {
    locale,
    setLocale,
    t,
    theme,
    setTheme,
    constructionExamples,
    setConstructionExamples,
    freshConfirmedGeneration,
    setFreshConfirmedGeneration,
  } = usePreferences();

  const { connection, connecting, setConnection } = useWorkbenchConnection();

  const { error: feedbackError, setError, notice, setNotice } = useFeedback();

  const workspace = useProjectWorkspace(connection, setError);
  const workspaceBinding = useWorkspaceBinding(connection, rebindWorkspace);

  async function rebindWorkspace(projectId?: string) {
    const binding = await api<WorkbenchConnection>("/workspace");
    try {
      const snapshot = await workspace.readBinding(binding, projectId);
      workspace.adoptBinding(binding, snapshot);
    } catch (error) {
      workspace.adoptBinding(binding);
      throw error;
    } finally {
      setConnection(binding);
    }
  }

  const { projects, project, pid, vid, setVid, version, loading, hasSavedVersions, reloadProjectSilently } = workspace;

  const { busy: actionBusy, guarded } = useGuardedAction(workspace, setError);
  const busy = actionBusy || workspaceBinding.busy;

  const [refresh, setRefresh] = useState(0);

  const [tab, setTab] = useState("ladder"),
    [panel, storePanel] = useState("agent"),
    [leftOpen, setLeftOpen] = useState(window.innerWidth > 1100),
    [canvasOpen, setCanvasOpen] = useState(false);

  // Opening the same context view again must also reopen a collapsed canvas.
  const setPanel = useCallback<Dispatch<SetStateAction<string>>>((value) => {
    const next = typeof value === "function" ? value(panel) : value;
    storePanel(next);
    if (next !== "agent") setCanvasOpen(true);
  }, [panel]);

  const feed = useJobFeed(pid, connection, setError, workspaceBinding.busy);

  const { jobs, setJobs, jobId, setJobId, selectConversation, startNewTask, events, proposals, jobsPolling } = feed;

  const { rightWidth, setRightWidth, resizePanel } = usePanelResize(leftOpen);

  const gxwSource = useGXWSource(pid, vid, version, connection?.path);
  const error = feedbackError || gxwSource.error;
  const composer = useComposer(pid, vid, connection?.path, t, gxwSource.selected);

  const {
    scopeEnabled,
    setScopeEnabled,
    scopeNetworks,
    setScopeNetworks,
    scopeAddresses,
    setScopeAddresses,
    task,
    setTask,
    workflow,
    setWorkflow,
    editAction,
    setEditAction,
    reviewRequested,
    setReviewRequested,
    setDrafts,
    text,
    setText,
    analysisMode,
    setAnalysisMode,
    attachments,
    setAttachments,
    upload,
    syncComposerRoute,
    directAnswers, setDirectAnswers, ignoredClarification, setIgnoredClarification, } = composer;

  const [modal, setModal] = useState("");
  const gxwImport = useGXWImport({
    enabled: !!connection?.workspace_id && connection.selected && !connection.read_only && !busy && !loading,
    workspaceId: connection?.workspace_id,
    workspacePath: connection?.path,
    switchingWorkspace: workspaceBinding.busy,
    isWorkspaceChanging: workspaceBinding.isChanging,
    currentProject: project?.id === pid && pid ? {
      projectId: pid, versionId: version?.id || project.active_version_id || undefined, name: project.name,
    } : undefined,
    onOpen: () => setModal("gxw-import"),
    onClose: () => setModal(""),
    onImported: (result) => {
      clearPreview();
      workspace.adoptProject(result.project, result.version_id);
      setPanel("agent");
      setTab(result.project.versions?.find((item) => item.id === result.version_id)?.target_mode || result.project.target_mode);
      setCanvasOpen(true);
      setRefresh((value) => value + 1);
      setNotice(t("GXW 工程已导入。"));
    },
    t,
  });

  const {
    approvalSettings,
    setApprovalSettings,
    settingsTab,
    setSettingsTab,
    settingsError,
    setSettingsRetry,
    settings,
    setSettings,
    environment,
  } = useSettings(connection, modal, setError);

  const { creation, defaultOperations } = useCapabilities(connection, setError);

  const [outputRetry, setOutputRetry] = useState(0);

  const { program, st: savedST } = useProgramDocument(pid, vid, version, connection, setError);
  const st = savedST;

  const displayedVersionStatus =
    version?.validation?.status === "candidate_ready"
      ? "saved"
      : version?.validation?.status ||
      (version?.lifecycle_status === "accepted" ? "saved" : version?.target_mode);

  const currentJob = jobs.find((j) => j.id === jobId && j.project_id === pid);

  const generationResult = useGenerationResult(currentJob, outputRetry);

  const specification = useSpecificationDraft({ regenerationRequested: task === "edit" && editAction === "regenerate", workspace, currentJob, jobId, jobs, connection, outputRetry, setPanel, setError, setNotice, t });

  const { specDocument, refreshSpecDocument, saveSpecDraft, recordAnalysisRequest, spec, specIssues, specIsDirty, analysisOutput, changeSpec, clearSpecDirty, openAnalysisDraft, persistSpec } = specification;

  const inspection = useInspectionSelection(pid, vid);

  const { report, setReport, network, setNetwork, jumpAddress, setJumpAddress, jumpVersion, setJumpVersion, issueContext, setIssueContext } = inspection;

  const continuingDirect = generationResult.needsInput && currentJob?.id !== ignoredClarification;

  const taskRoute = conversationRoute({
    task,
    workflow,
    editAction,
    targetMode: task === "edit" ? gxwSource.view?.language || version?.target_mode || project?.target_mode || "ladder"
      : project?.target_mode || "ladder",
    hasVersions: !!hasSavedVersions,
    hasSpec: !!project?.confirmed_spec,
    hasImplementationPlan: !!project?.confirmed_spec?.implementation_items?.length,
    reviewRequested,
    continuingDirect: false,
  });
  const composerRoute = continuingDirect ? {
    ...taskRoute, requiresText: true, submitLabel: "补充并继续", placeholder: "补充上面的问题…",
  } : taskRoute;

  const intent = composerRoute.kind;

  const answeringDirect = continuingDirect;

  const directReply = clarificationSubmission(
    generationResult.questions,
    directAnswers[generationResult.id] || {},
  );

  const generationSaved =
    !!generationResult.versionId ||
    proposals.some(
      (proposal) =>
        proposal.id === generationResult.proposalId &&
        proposal.action === "accept_local" &&
        proposal.status === "accepted",
    );

  const displayedJobStatus =
    currentJob?.kind === "execution" &&
      currentJob.status === "completed" &&
      ["failed", "interrupted", "conflict"].includes(String(currentJob.result?.status || ""))
      ? "failed"
      : generationResult.needsInput
        ? "needs_input"
        : (currentJob?.kind === "generation" || currentJob?.kind === "direct_generation") &&
          currentJob.status === "completed"
          ? generationResult.behaviorMismatch || generationResult.blocked
            ? (generationResult.behaviorMismatch ? "behavior_mismatch" : "contract_mismatch")
            : generationSaved
              ? "saved"
              : generationResult.proposalId
                ? "candidate_ready"
                : generationResult.loading
                  ? "loading_result"
                  : "result_unavailable"
          : currentJob?.status;

  const pendingCount = proposals.filter((p) => p.status === "pending").length;

  const canWrite = !!connection?.selected && !connection.read_only && !busy && !loading && !gxwImport.busy;

  const canGenerate =
    !!project &&
    project.id === pid &&
    (!!project.confirmed_spec || hasSavedVersions) &&
    !specIsDirty &&
    !jobs.some(activeJob);

  const canSubmit =
    canWrite &&
    !!pid &&
    project?.id === pid &&
    !jobs.some(activeJob) &&
    (answeringDirect
      ? directReply.complete && (!!Object.keys(directReply.answers).length || !!text.trim())
      : !gxwSource.loading && (!gxwSource.programs.length || !!gxwSource.view) && composerRoute.available && (task !== "edit" || !!version) &&
        (intent !== "generation" || canGenerate) && (!composerRoute.requiresText || !!text.trim()));

  const operations = version?.capabilities?.operations || defaultOperations;

  const navigation = { setTab, setPanel, setModal };

  const candidates = useCandidateReview({ workspace, feed, generationResult, currentJob, connection, theme, specIsDirty, busy, guarded, setRefresh, setOutputRetry, setError, setNotice, t, ...navigation,
    onShowResult: () => setCanvasOpen(true) });

  const {
    selectedProposal,
    preview,
    diagnosticJobId,
    versionDrawing,
    refreshingDrawing,
    clearPreview,
    selectVersion,
    openGenerationResult,
    redrawVersion,
    refreshDrawing,
    showProposal,
    showFBDProposal,
    decide,
    proposeExecution,
  } = candidates;

  const { submitJob, submitMessage, repairFailedGeneration } = useJobCommands({ workspace, feed, composer, intent, continuingDirect, directReply, currentJob, composerRoute, locale, constructionExamples, freshConfirmedGeneration, clearSpecDirty, setPanel, t,
    recordAnalysisRequest, selectedGXWProgram: gxwSource.view?.source_name });

  const { gxSend, setGXSend, requestGXSend, confirmGXSend } = useGXSend({ workspace, feed, canWrite, preview, operations, clearPreview, setPanel, guarded, proposeExecution });

  const refreshAll = () => {
    setRefresh((n) => n + 1);
    jobsPolling.current?.refresh();
    void reloadProjectSilently(pid).catch((e) => {
      if (workspace.isProject(pid)) setError(e.message);
    });
  };

  useEffect(() => { if (project?.id === pid) syncComposerRoute(project); }, [project, pid]);

  useEffect(() => {
    if (version?.target_mode) setTab(version.target_mode);
    else if (project?.id === pid && !project.versions?.length && project.target_mode) setTab(project.target_mode);
  }, [version?.id, version?.target_mode, project?.id, project?.target_mode]);
  useEffect(() => {
    if (gxwSource.view) {
      setNetwork(null);
      setTab(gxwSource.view.language);
    }
  }, [gxwSource.view?.source_name, gxwSource.view?.language, setNetwork]);

  // The canvas opens for content the operator should see: a saved version on a
  // wide screen, a candidate/diagnostic preview, or an explicitly requested view.
  useEffect(() => { if (vid && window.innerWidth > 860) setCanvasOpen(true); }, [vid]);
  const previewing = !!preview;
  useEffect(() => { if (previewing) setCanvasOpen(true); }, [previewing, selectedProposal?.id, diagnosticJobId]);
  useEffect(() => {
    if (project?.id === pid && !project.versions?.length) setCanvasOpen(false);
  }, [project?.id, pid]);

  function newTask() {
    startNewTask();
    clearPreview();
    setDrafts({ create: "", edit: "", question: "" });
    setAttachments([]);
    setScopeEnabled(false);
    setScopeNetworks("");
    setScopeAddresses("");
    setReviewRequested(false);
    setPanel("agent");
    if (window.innerWidth <= 1100) setLeftOpen(false);
    if (window.innerWidth <= 860) setCanvasOpen(false);
    requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus());
  }

  function retryOutput() {
    setOutputRetry((value) => value + 1);
    void reloadProjectSilently(pid).catch((error: Error) => { if (workspace.isProject(pid)) setError(error.message); });
  }

  async function saveSpec(value: Spec) {
    const result = await persistSpec(value);
    if (!result) return;
    setTask(hasSavedVersions ? "edit" : "create"); setWorkflow("review");
    setEditAction(result.regenerateAfterSave ? "regenerate" : "edit"); setReviewRequested(false); setPanel("agent");
    if (result.generateAfterSave) await submitJob("generation", result.continuation);
    else await reloadProjectSilently(pid);
  }

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    if (selectedProposal) void guarded(() => showProposal(selectedProposal, next));
    else if (diagnosticJobId && diagnosticJobId === generationResult.id)
      void guarded(() => openGenerationResult(next));
    else if (versionDrawing && version?.target_mode === "ladder")
      void guarded(() => redrawVersion(vid, next));
  }

  const visibleProgram = preview ? preview.program : gxwSource.view
    ? gxwSource.view.language === "st" ? null : gxwSource.view.model as ProgramDocument : program;
  const editorVersion = version && gxwSource.view
    ? { ...version, target_mode: gxwSource.view.language, program_name: gxwSource.view.source_name } : version;

  const networks = visibleProgram && 'networks' in visibleProgram && Array.isArray(visibleProgram.networks)
    ? (visibleProgram.networks as Record<string, Json>[])
    : [];

  const freshVersionSvg =
    versionDrawing?.key === `${pid}:${vid}:${theme}` ? versionDrawing.svg : "";

  const svg = useMemo(
    () =>
      preview?.svg
        ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(String(preview.svg))}`
        : !preview && gxwSource.view?.svg
          ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(gxwSource.view.svg)}`
        : !preview && gxwSource.view && gxwSource.view.source_name !== version?.program_name ? ""
        : !preview && freshVersionSvg
          ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(freshVersionSvg)}`
          : !preview && version?.artifacts?.find((a) => a.id === "svg" && a.available)
            ? artifactUrl(pid, vid, "svg") + `?theme=${theme}`
            : "",
    [preview, freshVersionSvg, version?.id, pid, vid, theme, gxwSource.view],
  );

  const selectNetwork = useCallback(
    (id: string) => {
      setNetwork({ ...networks.find((n) => n.id === id), id, version_id: vid });
    },
    [visibleProgram, vid],
  );

  const status = (value?: string | null) => (
    <Badge tone={statusTone(value || "unknown")}>{statusText(locale, value || "unknown")}</Badge>
  );

  const latestMessage = useMemo(
    () => events.filter((e) => e.event_type === "progress").at(-1)?.payload,
    [events],
  );

  const eventText = (kind: string) =>
    events
      .filter((e) => e.event_type === kind)
      .map((e) => e.payload?.text || e.payload?.message || "")
      .join("");

  const editorProps = {
    loading,
    project,
    pid,
    t,
    canWrite,
    setModal,
    vid,
    selectedProposal,
    preview,
    version: editorVersion,
    gxwSource,
    onImport: gxwImport.show,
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
  };
  return {
    adoptProject: workspace.adoptProject,
    analysisMode,
    analysisOutput,
    answeringDirect,
    approvalSettings,
    attachments,
    busy,
    canSubmit,
    canWrite,
    canvasOpen,
    changeSpec,
    clearPreview,
    composerRoute,
    confirmGXSend,
    connecting,
    constructionExamples,
    continuingDirect,
    creation,
    currentJob,
    conversationId: feed.conversationId,
    draftingConversation: feed.draftingConversation,
    decide,
    deleteProject: async () => {
      await workspace.deleteProject();
      void workspaceBinding.refresh();
    },
    diagnosticJobId,
    directAnswers,
    displayedJobStatus,
    displayedVersionStatus,
    editAction,
    editorProps,
    environment,
    error,
    eventText,
    events,
    freshConfirmedGeneration,
    generationResult,
    guarded,
    gxSend,
    gxwImport,
    gxwSource,
    canScopeLadderEdit: version?.target_mode === "ladder" &&
      (!gxwSource.view || (gxwSource.view.language === "ladder" && gxwSource.view.source_name === version.program_name)),
    hasSavedVersions,
    intent,
    jobId,
    jobs,
    jobsPolling,
    latestMessage,
    leftOpen,
    loading,
    locale,
    modal,
    network,
    newTask,
    notice,
    openAnalysisDraft,
    openGenerationResult,
    operations,
    panel,
    pendingCount,
    pid,
    preview,
    project,
    projects,
    proposals,
    proposeExecution,
    refreshDrawing,
    refreshingDrawing,
    reloadProjectSilently,
    repairFailedGeneration,
    report,
    requestGXSend,
    resizePanel,
    retryOutput,
    reviewRequested,
    rightWidth,
    saveSpec,
    scopeAddresses,
    scopeEnabled,
    scopeNetworks,
    selectVersion,
    selectConversation,
    selectProject: workspace.selectProject,
    selectedProposal,
    connection,
    setAnalysisMode,
    setApprovalSettings,
    setAttachments,
    setCanvasOpen,
    setConstructionExamples,
    setDirectAnswers,
    setDrafts,
    setEditAction,
    setError,
    setFreshConfirmedGeneration,
    setGXSend,
    setIgnoredClarification,
    setIssueContext,
    setJobId,
    setJobs,
    setJumpAddress,
    setJumpVersion,
    setLeftOpen,
    setLocale,
    setModal,
    setNetwork,
    setNotice,
    setPanel,
    setReviewRequested,
    setRightWidth,
    setScopeAddresses,
    setScopeEnabled,
    setScopeNetworks,
    setSettings,
    setSettingsRetry,
    setSettingsTab,
    setTab,
    setTask,
    setText,
    setVid,
    setWorkflow,
    settings,
    settingsError,
    settingsTab,
    showFBDProposal,
    showProposal,
    specDocument,
    refreshSpecDocument,
    saveSpecDraft,
    spec,
    specIsDirty,
    specIssues,
    status,
    submitJob,
    submitMessage,
    t,
    tab,
    task,
    text,
    theme,
    toggleTheme,
    upload,
    version,
    vid,
    workflow,
    workspaceBinding,
  };
}
export type WorkbenchModel = ReturnType<typeof useWorkbenchController>;
