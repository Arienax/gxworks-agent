// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import { useEffect, useRef, useState } from "react";
import { key } from "../api/client";
import type { GXWImportResult, GXWInspection } from "../api/gxw";
import { defaultGXWProgram, importGXW, inspectGXW } from "../api/gxw";
import { LatestRead } from "../lifecycle/requests";

type Upload = { filename: string; data_base64: string };
type Destination = { projectId: string; versionId?: string; name: string };
type Phase = "" | "reading" | "inspecting" | "importing";
type Options = {
  enabled: boolean;
  workspaceId?: string | null;
  workspacePath?: string | null;
  switchingWorkspace?: boolean;
  isWorkspaceChanging?: () => boolean;
  currentProject?: Destination;
  onOpen: () => void;
  onClose: () => void;
  onImported: (result: GXWImportResult) => void;
  t: (message: string) => string;
};

function readFile(file: File, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    const abort = () => reader.abort();
    const cleanup = () => signal.removeEventListener("abort", abort);
    reader.onload = () => {
      cleanup();
      const result = typeof reader.result === "string" ? reader.result.split(",")[1] : undefined;
      if (result) resolve(result);
      else reject(new Error("无法读取 GXW 文件。"));
    };
    reader.onerror = () => { cleanup(); reject(reader.error || new Error("无法读取 GXW 文件。")); };
    reader.onabort = () => { cleanup(); reject(new DOMException("Aborted", "AbortError")); };
    signal.addEventListener("abort", abort, { once: true });
    reader.readAsDataURL(file);
  });
}

export function useGXWImport({
  enabled, workspaceId, workspacePath, switchingWorkspace, isWorkspaceChanging, currentProject, onOpen, onClose, onImported, t,
}: Options) {
  const bindingKey = JSON.stringify([workspaceId, workspacePath, switchingWorkspace, currentProject?.projectId,
    currentProject?.name, currentProject?.versionId]);
  const binding = useRef({ key: bindingKey });
  if (binding.current.key !== bindingKey) binding.current = { key: bindingKey };
  const renderBinding = binding.current;
  const form = useRef<{ binding: typeof binding.current; workspaceId?: string; project?: Destination } | null>(null);
  const [upload, setUpload] = useState<Upload | null>(null);
  const [destination, setDestination] = useState<Destination>();
  const [filename, setFilename] = useState("");
  const [inspection, setInspection] = useState<GXWInspection | null>(null);
  const [program, setProgram] = useState("");
  const [phase, setPhaseState] = useState<Phase>("");
  const [error, setError] = useState("");
  const reads = useRef(new LatestRead());
  const importing = useRef(false);
  const activePhase = useRef<Phase>("");
  const importRequest = useRef({ id: "", program: "" });
  useEffect(() => () => reads.current.cancel(), []);

  function setPhase(value: Phase) {
    activePhase.current = value;
    setPhaseState(value);
  }

  function resetForm() {
    reads.current.cancel();
    form.current = null;
    importing.current = false;
    setUpload(null);
    setDestination(undefined);
    setFilename("");
    setInspection(null);
    setProgram("");
    setPhase("");
    setError("");
    importRequest.current = { id: "", program: "" };
    onClose();
  }

  useEffect(() => {
    if (form.current && form.current.binding !== binding.current) resetForm();
  }, [bindingKey]);

  function close() {
    if (!importing.current) resetForm();
  }

  function bindForm() {
    const snapshot = { binding: renderBinding, workspaceId: workspaceId || undefined, project: currentProject };
    form.current = snapshot;
    return snapshot;
  }

  function show() {
    if (!enabled || importing.current || renderBinding !== binding.current || isWorkspaceChanging?.()) return;
    const snapshot = bindForm();
    setDestination(snapshot.project);
    onOpen();
  }

  function selectDestination(intoCurrent: boolean) {
    const snapshot = form.current;
    if (!snapshot || snapshot.binding !== binding.current || importing.current) return;
    setDestination(intoCurrent ? snapshot.project : undefined);
    importRequest.current = { id: "", program };
  }

  async function open(files: FileList | readonly File[] | null, intoCurrent = false) {
    if (!enabled || importing.current || !files?.length || renderBinding !== binding.current || isWorkspaceChanging?.()) return;
    const active = form.current;
    if (active && active.binding !== binding.current) return;
    const snapshot = active || bindForm();
    const read = reads.current.begin();
    const current = () => read.current() && snapshot.binding === binding.current && snapshot === form.current && !isWorkspaceChanging?.();
    setDestination(intoCurrent ? snapshot.project : undefined);
    setUpload(null);
    setInspection(null);
    setProgram("");
    setFilename("");
    setError("");
    importRequest.current = { id: "", program: "" };
    onOpen();
    try {
      if (files.length !== 1 || !/\.gxw$/i.test(files[0].name))
        throw new Error(t("请单独选择或拖入一个 GXW 工程。"));
      const file = files[0];
      setFilename(file.name);
      if (file.size > 30 * 1024 * 1024) throw new Error(t("GXW 文件不能超过 30 MiB。"));
      setPhase("reading");
      const data_base64 = await readFile(file, read.signal);
      if (!current()) return;
      setPhase("inspecting");
      const value = { filename: file.name, data_base64 };
      const info = await inspectGXW({ ...value, ...(snapshot.workspaceId ? { workspace_id: snapshot.workspaceId } : {}) }, read.signal);
      if (!current()) return;
      if (!info.programs.length) throw new Error(t("工程中没有可读取的程序、功能块或函数。"));
      setUpload(value);
      setInspection(info);
      setProgram(defaultGXWProgram(info.programs));
    } catch (failure) {
      if (current()) setError(t(failure instanceof Error ? failure.message : String(failure)));
    } finally {
      if (current()) setPhase("");
    }
  }

  async function selectProgram(value: string) {
    const snapshot = form.current;
    if (!snapshot || snapshot.binding !== binding.current || !upload || importing.current) return;
    const read = reads.current.begin();
    const current = () => read.current() && snapshot.binding === binding.current && snapshot === form.current && !isWorkspaceChanging?.();
    setProgram(value);
    setError("");
    importRequest.current = { id: "", program: value };
    if (!value) { setPhase(""); return; }
    setPhase("inspecting");
    try {
      const info = await inspectGXW({ ...upload, program: value, ...(snapshot.workspaceId ? { workspace_id: snapshot.workspaceId } : {}) }, read.signal);
      if (current()) setInspection(info);
    } catch (failure) {
      if (current()) {
        setProgram("");
        setError(t(failure instanceof Error ? failure.message : String(failure)));
      }
    } finally {
      if (current()) setPhase("");
    }
  }

  async function save() {
    const snapshot = form.current;
    const source = inspection?.programs.find((item) => item.source_name === program);
    if (!snapshot || snapshot.binding !== binding.current || !enabled || importing.current || activePhase.current || isWorkspaceChanging?.()
      || !upload || inspection?.integrity.supported === false || !source?.readable) return;
    const request = reads.current.begin();
    const current = () => request.current() && snapshot.binding === binding.current && snapshot === form.current && !isWorkspaceChanging?.();
    // A failed response can follow a completed save. Keep this request id for
    // an explicit retry; changing the selected source starts a new request.
    if (!importRequest.current.id || importRequest.current.program !== program)
      importRequest.current = { id: key(), program };
    importing.current = true;
    setPhase("importing");
    setError("");
    try {
      const result = await importGXW({ ...upload, program, request_id: importRequest.current.id,
        ...(snapshot.workspaceId ? { workspace_id: snapshot.workspaceId } : {}),
        ...(destination ? { project_id: destination.projectId, version_id: destination.versionId } : {}),
      }, request.signal);
      if (!current()) return;
      if (!result.version_id) throw new Error(t("GXW 导入未生成可查看的版本。"));
      onImported(result);
      resetForm();
    } catch (failure) {
      if (current()) setError(t(failure instanceof Error ? failure.message : String(failure)));
    } finally {
      if (current()) {
        importing.current = false;
        setPhase("");
      }
    }
  }

  const active = form.current?.binding === binding.current;
  return {
    upload: active ? upload : null, filename: active ? filename : "", inspection: active ? inspection : null,
    program: active ? program : "", phase: active ? phase : "", error: active ? error : "",
    open, show, close, selectProgram, save, selectDestination,
    currentProject: active ? form.current?.project : undefined,
    destination: active ? destination : undefined,
    busy: active && phase !== "",
  };
}
export type GXWImportModel = ReturnType<typeof useGXWImport>;
