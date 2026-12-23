// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import type { ReactNode } from "react";
import { lazy, Suspense } from "react";
import { DataView } from "../workbench/ResultViews";
import type { WorkbenchModel } from "./useWorkbenchController";

const SpecEditor = lazy(() => import("../features/SpecEditor").then((module) => ({ default: module.SpecEditor })));

/** Canvas views that are not program documents: requirement, approvals and inspector. */
import type { canvasPanelFields } from "./dialogFields";
type Props = Pick<WorkbenchModel, typeof canvasPanelFields[number]> & { proposalsView: ReactNode };
export function CanvasPanels(props: Props) {
  const {
    canWrite,
    changeSpec,
    guarded,
    network,
    panel,
    pid,
    preview,
    proposalsView,
    saveSpec,
    specDocument, refreshSpecDocument, saveSpecDraft,
    spec,
    specIssues,
    t,
  } = props;

  if (panel === "spec")
    return (
      <div className="canvas-document">
        <Suspense fallback={<p role="status">{t("正在读取…")}</p>}><SpecEditor
          value={spec}
          document={specDocument}
          onRefresh={() => void guarded(async () => { await refreshSpecDocument(); })}
          onSaveDraft={(s) => void guarded(async () => { await saveSpecDraft(s); })}
          issues={specIssues}
          onChange={changeSpec}
          t={t}
          disabled={!canWrite || !pid}
          onSave={(s) => void guarded(() => saveSpec(s))}
        /></Suspense>
      </div>
    );
  if (panel === "proposals") return <div className="canvas-document">{proposalsView}</div>;
  return (
    <div className="canvas-document">
      <div className="inspector">
        <div className="section-label">{t("网络")}</div>
        {network ? (
          <>
            <h2 className="mono">{String(network.id)}</h2>
            <DataView value={network} />
          </>
        ) : (
          <p className="muted">{t("选择网络查看地址和引用。")}</p>
        )}
        {preview && !preview.program && <DataView value={preview} />}
      </div>
    </div>
  );
}
