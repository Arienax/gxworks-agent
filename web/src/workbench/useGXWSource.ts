// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { useEffect, useState } from "react";
import type { Version } from "../api/client";
import { readGXWSource } from "../api/gxw";
import type { GXWSourceView } from "../api/gxw";

export function useGXWSource(pid: string, vid: string, version: Version | undefined,
  workspacePath: string | null | undefined) {
  const key = JSON.stringify([workspacePath, pid, vid]);
  const available = !!version?.artifacts?.some((artifact) => artifact.id === "gxw" && artifact.available);
  const [selection, setSelection] = useState({ key: "", program: "" });
  const [result, setResult] = useState<{ key: string; request: string; view: GXWSourceView } | null>(null);
  const [reading, setReading] = useState<{ request: string; error: string | null } | null>(null);
  const program = selection.key === key ? selection.program : version?.program_name || "";
  const request = JSON.stringify([key, program]);
  const enabled = !!(workspacePath && available && pid && vid);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setReading({ request, error: null });
    void readGXWSource(pid, vid, program || undefined, controller.signal)
      .then((view) => {
        if (controller.signal.aborted) return;
        setResult({ key, request: program, view });
        setReading({ request, error: "" });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setReading({ request, error: error.message });
      });
    return () => controller.abort();
  }, [pid, vid, key, program, enabled, request]);
  const snapshot = result?.key === key ? result : null;
  const view = snapshot?.request === program ? snapshot.view : null;
  const currentRead = enabled && reading?.request === request ? reading : null;
  const loading = enabled && (!currentRead || currentRead.error === null);
  return { available, loading, error: currentRead?.error || "", view, programs: snapshot?.view.programs || [],
    selected: view?.source_name || program,
    select: (name: string) => setSelection({ key, program: name }) };
}
