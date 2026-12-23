// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import type { SetStateAction } from "react";
import { useEffect, useRef, useState } from "react";
import type { Project } from "../api/client";
import { api } from "../api/client";
import type { AnalysisMode } from "../features/AnalysisModePicker";
import type {
  CreationWorkflow,
  GenerationAction,
  TaskPurpose,
} from "../features/conversationRouting";

const emptyDrafts: Record<TaskPurpose, string> = { create: "", edit: "", question: "" };
const emptyRange = { enabled: false, networks: "", addresses: "" };

export function useComposer(pid: string, vid: string, workspacePath: string | null | undefined,
  t: (value: string) => string = (value) => value, logicalPOU = "") {
  const [directAnswers, setDirectAnswers] = useState<Record<string, Record<string, string>>>({});
  const [ignoredClarification, setIgnoredClarification] = useState("");
  const scope = JSON.stringify([workspacePath, pid]);
  const activeProjectRef = useRef(scope);
  activeProjectRef.current = scope;
  const editScope = JSON.stringify([scope, vid, logicalPOU]);
  const [range, setRange] = useState({ scope: editScope, ...emptyRange });
  const activeRange = range.scope === editScope ? range : emptyRange;
  const setScopeEnabled = (enabled: boolean) =>
    setRange((before) => ({ ...(before.scope === editScope ? before : emptyRange), scope: editScope, enabled }));
  const setScopeNetworks = (networks: string) =>
    setRange((before) => ({ ...(before.scope === editScope ? before : emptyRange), scope: editScope, networks }));
  const setScopeAddresses = (addresses: string) =>
    setRange((before) => ({ ...(before.scope === editScope ? before : emptyRange), scope: editScope, addresses }));
  const [task, setTask] = useState<TaskPurpose>("create");
  const [workflow, setWorkflow] = useState<CreationWorkflow>("review");
  const [editAction, setEditAction] = useState<GenerationAction>("edit");
  const [reviewRequested, setReviewRequested] = useState(false);
  const [draftState, setDraftState] = useState({ scope, editScope, values: emptyDrafts });
  function visibleDrafts(state: typeof draftState) {
    if (state.scope !== scope) return emptyDrafts;
    return state.editScope === editScope ? state.values : { ...state.values, edit: "" };
  }
  const drafts = visibleDrafts(draftState);
  function setDrafts(value: SetStateAction<Record<TaskPurpose, string>>) {
    setDraftState((before) => ({
      scope, editScope, values: typeof value === "function" ? value(visibleDrafts(before)) : value,
    }));
  }
  const text = drafts[task];
  const setText = (value: SetStateAction<string>) =>
    setDrafts((before) => ({
      ...before,
      [task]: typeof value === "function" ? value(before[task]) : value,
    }));
  const [analysisMode, setAnalysisMode] = useState<AnalysisMode>("direct");
  useEffect(() => {
    setAnalysisMode("direct");
  }, [scope]);
  const [attachments, setAttachments] = useState<{ attachment_id: string; filename: string }[]>([]);
  const composerProjectRef = useRef("");
  function syncComposerRoute(value: Project) {
    const editRegenerate = (value.version_count || 0) > 0 || (value.versions?.length || 0) > 0;
    const routeKey = `${scope}:${editRegenerate ? "edit-regenerate" : value.confirmed_spec ? "confirmed" : "new-requirement"}`;
    if (composerProjectRef.current === routeKey) return;
    composerProjectRef.current = routeKey;
    setTask(editRegenerate ? "edit" : "create");
    setWorkflow("review");
    setEditAction("edit");
    setReviewRequested(false);
  }
  async function upload(files: FileList | null) {
    if (!files) return;
    if (Array.from(files).some((file) => /\.gxw$/i.test(file.name)))
      throw new Error(t("GXW 工程请使用“导入 GXW”，不能作为图片附件发送。"));
    for (const file of Array.from(files)) {
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      if (activeProjectRef.current !== scope) return;
      const added = await api<{ attachment_id: string; filename: string }>(
        `/projects/${pid}/attachments`,
        "POST",
        { filename: file.name, data_base64: encoded },
      );
      if (activeProjectRef.current === scope) setAttachments((old) => [...old, added]);
    }
  }

  useEffect(() => {
    setDirectAnswers({});
    setIgnoredClarification("");
    setDrafts({ create: "", edit: "", question: "" });
    setAttachments([]);
  }, [scope]);
  useEffect(() => {
    setRange((before) => before.scope === editScope ? before : { scope: editScope, ...emptyRange });
    setDraftState((before) => before.editScope === editScope ? before :
      { scope, editScope, values: visibleDrafts(before) });
  }, [scope, editScope]);
  return {
    directAnswers, setDirectAnswers, ignoredClarification, setIgnoredClarification,
    scopeEnabled: activeRange.enabled,
    setScopeEnabled,
    scopeNetworks: activeRange.networks,
    setScopeNetworks,
    scopeAddresses: activeRange.addresses,
    setScopeAddresses,
    task,
    setTask,
    workflow,
    setWorkflow,
    editAction,
    setEditAction,
    reviewRequested,
    setReviewRequested,
    drafts,
    setDrafts,
    text,
    setText,
    analysisMode,
    setAnalysisMode,
    attachments,
    setAttachments,
    upload,
    syncComposerRoute,
  };
}
