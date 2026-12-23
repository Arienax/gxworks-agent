// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const require = createRequire(import.meta.url);
const root = fileURLToPath(new URL("../", import.meta.url));
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const deferred = () => {
  let resolve;
  const promise = new Promise((complete) => { resolve = complete; });
  return { promise, resolve };
};
const source = (name, kind = "program", language = "ladder") => ({
  source_name: name + (kind === "program" ? ".Program.pou" : ".pou"), name, language,
  unit_kind: kind, readable: true, offline_editable: true, reason: null, program_kind: 1,
});
const main = source("MAIN"), second = source("SECOND"), fb = source("FB1", "function_block", "fbd");
const info = (programs) => ({
  programs, cpu_menu: "FX3U/FX3UC", codepage: 936, selected_source: null,
  integrity: { supported: true }, device_comments: {}, issues: [], comment_tables: [], write_backend: "offline", native_required: false,
});
const file = { name: "warehouse.gxw", size: 100, data: "Z3h3" };
const imported = {
  status: "imported", project_id: "p-import", version_id: "v2", proposal_id: "proposal-1",
  project: { id: "p-import", target_mode: "ladder", active_version_id: "v2", versions: [{ id: "v2" }] },
};

// The browser APIs and transport are isolated. Execute the actual hooks and
// JSX event handlers, while retaining explicit control over render/effect and
// response ordering; no project, model, native adapter, or server is started.
class FileReaderStub {
  readAsDataURL(value) {
    queueMicrotask(() => {
      if (this.aborted) return;
      this.result = "data:application/octet-stream;base64," + value.data;
      this.onload?.();
    });
  }
  abort() { this.aborted = true; this.onabort?.(); }
}
const originalReader = globalThis.FileReader;
test.before(() => { globalThis.FileReader = FileReaderStub; });
test.after(() => {
  if (originalReader === undefined) delete globalThis.FileReader;
  else globalThis.FileReader = originalReader;
});

function sandbox() {
  let currentHost, sequence = 0, transport;
  const calls = [], modules = new Map();
  const react = {
    ...React,
    useState(initial) {
      const host = currentHost, index = host.cursor++;
      if (!(index in host.slots)) host.slots[index] = typeof initial === "function" ? initial() : initial;
      return [host.slots[index], (value) => {
        host.slots[index] = typeof value === "function" ? value(host.slots[index]) : value;
      }];
    },
    useMemo(make) { return make(); },
    useCallback(fn) { return fn; },
    useLayoutEffect() {},
    useRef(initial) {
      const host = currentHost, index = host.cursor++;
      if (!(index in host.slots)) host.slots[index] = { current: initial };
      return host.slots[index];
    },
    useEffect(effect, deps) {
      const host = currentHost, index = host.cursor++, previous = host.slots[index];
      if (!previous || !deps || deps.some((value, i) => !Object.is(value, previous.deps?.[i]))) {
        host.slots[index] = { deps, cleanup: previous?.cleanup };
        host.effects.push(() => { previous?.cleanup?.(); host.slots[index].cleanup = effect(); });
      }
    },
  };
  const client = {
    api: async (...args) => { calls.push(args); return transport(...args); },
    key: () => `gxw-request-${++sequence}`, activeJob: () => false, isFBDModel: (value) => value?.nodes !== undefined,
    isSFCModel: (value) => value?.graph !== undefined, artifactUrl: (...parts) => parts.join("/"),
    projectReviewUrl: (pid, vid) => `/api/projects/${pid}/versions/${vid}/exports/review.zip`,
  };
  function load(relative) {
    const filename = path.resolve(root, relative);
    if (modules.has(filename)) return modules.get(filename).exports;
    const code = ts.transpileModule(fs.readFileSync(filename, "utf8"), {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    }).outputText;
    const module = { exports: {} };
    modules.set(filename, module);
    const localRequire = (specifier) => {
      if (specifier === "react") return react;
      if (specifier.endsWith(".css")) return {};
      if (specifier === "./visibility") return { usePanelVisible: () => true };
      if (specifier.endsWith("/api/client") || specifier === "./client") return client;
      if (specifier.endsWith("/components/ui")) return {
        Button: (props) => React.createElement("button", props),
        Modal: (props) => props.open ? React.createElement("section", {}, props.children) : null,
      };
      if (specifier === "../features/ConversationControls") return { ConversationControls: () => null };
      if (specifier.startsWith(".")) {
        const stem = path.resolve(path.dirname(filename), specifier);
        const target = [stem, stem + ".ts", stem + ".tsx"].find((candidate) => fs.existsSync(candidate) && fs.statSync(candidate).isFile());
        if (target) return load(target);
      }
      return require(specifier);
    };
    new Function("require", "module", "exports", code)(localRequire, module, module.exports);
    return module.exports;
  }
  function host(hook, options) {
    const instance = {
      slots: [], cursor: 0, effects: [], options,
      render() { currentHost = this; this.cursor = 0; this.value = hook(this.options); currentHost = null; return this.value; },
      flush() { for (const effect of this.effects.splice(0)) effect(); },
    };
    instance.render(); instance.flush();
    return instance;
  }
  function flow(programs = [main]) {
    const events = [];
    transport = async (route) => route === "/gxw/inspect" ? info(programs) : imported;
    const instance = host(load("src/workbench/useGXWImport.ts").useGXWImport, {
      enabled: true, t: (text) => text,
      onOpen: () => events.push("open"), onClose: () => events.push("close"), onImported: (value) => events.push(value),
    });
    return { instance, events };
  }
  return { load, host, flow, calls, setTransport: (value) => { transport = value; } };
}

test("GXW defaults to one program and never implicitly chooses a function block", () => {
  const { defaultGXWProgram } = sandbox().load("src/api/gxw.ts");
  assert.equal(defaultGXWProgram([main, fb]), main.source_name);
  assert.equal(defaultGXWProgram([main, second]), "");
  const unreadable = { ...second, language: "st", readable: false, reason: "Invalid UTF-16" };
  assert.equal(defaultGXWProgram([{ ...main, language: "st" }, unreadable]), "");
  assert.equal(defaultGXWProgram([unreadable]), "");
  assert.equal(defaultGXWProgram([fb]), "");
});


test("saved-source selection is read-only and discards responses from the previous version", async () => {
  const s = sandbox(), slow = deferred();
  s.setTransport(async (route) => {
    const query = new URLSearchParams(route.split("?")[1]);
    const name = query.get("program") || main.source_name;
    if (name === second.source_name && query.get("version_id") === "v1") return slow.promise;
    return { source_name: name, language: name === fb.source_name ? "fbd" : "ladder", model: {}, programs: [main, second, fb] };
  });
  const hook = s.load("src/workbench/useGXWSource.ts").useGXWSource;
  const h = s.host((options) => hook(options.pid, options.vid, options.version, "workbench"), {
    pid: "project", vid: "v1", version: { program_name: main.source_name, artifacts: [{ id: "gxw", available: true }] },
  });
  await tick(); h.render(); h.flush();
  assert.equal(h.value.view.source_name, main.source_name);
  h.value.select(second.source_name); h.render(); h.flush();
  h.options = { ...h.options, vid: "v2", version: { ...h.options.version, program_name: fb.source_name } };
  h.render(); h.flush(); await tick(); h.render(); h.flush();
  assert.equal(h.value.view.source_name, fb.source_name);
  slow.resolve({ source_name: second.source_name, language: "ladder", model: {}, programs: [main, second, fb] });
  await tick(); h.render(); h.flush();
  assert.equal(h.value.view.source_name, fb.source_name);
  assert.ok(s.calls.every(([route, method]) => route.startsWith("/gxw/source?") && method === "GET"));
});


test("a joint proposal shows the source identity and difference of every changed language", () => {
  const { DiffView } = sandbox().load("src/workbench/ResultViews.tsx");
  const markup = renderToStaticMarkup(React.createElement(DiffView, { t: (text) => text, value: {
    kind: "st", has_changes: true, unified_diff: "active program",
    source_changes: [
      { source_name: "Program1.Program.pou", language: "st", unit_kind: "program", unified_diff: "-Counter := ;\n+Counter := 8;" },
      { source_name: "Calc.Program\\Lib.lnb", language: "fbd", unit_kind: "function_block", unified_diff: "+new connection" },
    ],
  } }));
  assert.ok(markup.includes("Program1.Program.pou") && markup.includes("Calc.Program\\Lib.lnb"));
  assert.ok(markup.includes("Counter := 8;") && markup.includes("new connection"));
});

test("an empty workspace can import, adopt, and explicitly import the same file again", async () => {
  const s = sandbox(), { instance: h, events } = s.flow();
  await h.value.open([file]); h.render();
  assert.equal(h.value.program, main.source_name);
  assert.equal(h.value.busy, false);
  await h.value.save(); h.render();
  assert.equal(events.filter((event) => typeof event === "object").length, 1);
  assert.equal(h.value.upload, null);
  const firstId = s.calls.find(([route]) => route === "/gxw/import")[2].request_id;
  await h.value.open([file]); h.render(); await h.value.save();
  const imports = s.calls.filter(([route]) => route === "/gxw/import");
  assert.equal(imports.length, 2);
  assert.notEqual(imports[1][2].request_id, firstId);
  assert.ok(imports.every(([, method, body]) => method === "POST" && !Object.hasOwn(body, "project_id")));
});

test("multiple programs require a checked explicit selection before importing", async () => {
  const s = sandbox(), { instance: h } = s.flow([main, second, fb]);
  await h.value.open([file]); h.render();
  assert.equal(h.value.program, "");
  await h.value.save();
  assert.equal(s.calls.filter(([route]) => route === "/gxw/import").length, 0);
  await h.value.selectProgram(second.source_name); h.render();
  assert.equal(s.calls.at(-1)[0], "/gxw/inspect");
  assert.equal(s.calls.at(-1)[2].program, second.source_name);
  await h.value.save();
  assert.equal(s.calls.at(-1)[2].program, second.source_name);
});

test("a function block remains selectable when explicitly chosen", async () => {
  const s = sandbox(), { instance: h } = s.flow([fb]);
  await h.value.open([file]); h.render();
  assert.equal(h.value.program, "");
  await h.value.selectProgram(fb.source_name); h.render(); await h.value.save();
  assert.equal(s.calls.at(-1)[2].program, fb.source_name);
});

test("mixed files and oversized projects are rejected before any transport", async () => {
  for (const files of [[file, { name: "diagram.png", size: 1 }], [{ ...file, size: 31 * 1024 * 1024 }]]) {
    const s = sandbox(), { instance: h } = s.flow();
    await h.value.open(files); h.render();
    assert.ok(h.value.error);
    assert.equal(h.value.busy, false);
    assert.equal(s.calls.length, 0);
  }
});

test("an uncertain import response keeps its idempotency key for explicit retry", async () => {
  const s = sandbox(), { instance: h, events } = s.flow();
  let attempts = 0;
  s.setTransport(async (route) => {
    if (route === "/gxw/inspect") return info([main]);
    if (++attempts === 1) throw new Error("response lost");
    return imported;
  });
  await h.value.open([file]); h.render(); await h.value.save(); h.render();
  assert.match(h.value.error, /response lost/);
  const failedId = s.calls.at(-1)[2].request_id;
  await h.value.save();
  assert.equal(s.calls.at(-1)[2].request_id, failedId);
  assert.equal(events.filter((event) => typeof event === "object").length, 1);
});

test("changing the selected source starts a different import request", async () => {
  const s = sandbox(), { instance: h } = s.flow([main, second]);
  await h.value.open([file]); h.render(); await h.value.selectProgram(main.source_name); h.render();
  s.setTransport(async (route) => { if (route === "/gxw/import") throw new Error("response lost"); return info([main, second]); });
  await h.value.save(); const previousId = s.calls.at(-1)[2].request_id; h.render();
  await h.value.selectProgram(second.source_name); h.render();
  s.setTransport(async () => imported); await h.value.save();
  assert.notEqual(s.calls.at(-1)[2].request_id, previousId);
});

test("closed inspections discard late responses", async () => {
  const s = sandbox(), { instance: h } = s.flow(), pending = deferred();
  s.setTransport(() => pending.promise);
  const operation = h.value.open([file]); await tick(); h.render(); h.value.close();
  pending.resolve(info([main])); await operation; h.render();
  assert.equal(h.value.inspection, null);
  assert.equal(h.value.filename, "");
});

test("a source inspection blocks stale import handlers before the next render", async () => {
  const s = sandbox(), { instance: h } = s.flow([main, second]);
  await h.value.open([file]); h.render(); await h.value.selectProgram(main.source_name); h.render();
  const staleSave = h.value.save, pending = deferred();
  s.setTransport(() => pending.promise);
  const inspecting = h.value.selectProgram(second.source_name);
  await staleSave();
  assert.equal(s.calls.filter(([route]) => route === "/gxw/import").length, 0);
  pending.resolve(info([main, second])); await inspecting;
});

test("read-only sessions cannot inspect or import GXW files", async () => {
  const s = sandbox(), { instance: h } = s.flow();
  h.options.enabled = false; h.render(); await h.value.open([file]);
  assert.equal(s.calls.length, 0);
});

test("GXW projects never enter image attachment transport or composer state", async () => {
  const s = sandbox();
  const composer = s.host(() => s.load("src/workbench/useComposer.ts").useComposer("p", "v", (text) => text));
  await assert.rejects(() => composer.value.upload([file]), /GXW/);
  assert.equal(s.calls.length, 0);
  assert.deepEqual(composer.value.attachments, []);
});

function find(element, predicate) {
  if (!element || typeof element !== "object") return null;
  if (predicate(element)) return element;
  for (const child of React.Children.toArray(element.props?.children)) {
    const found = find(child, predicate);
    if (found) return found;
  }
  return null;
}

test("the empty-project picker resets identical filenames and drop events use GXW import", () => {
  const s = sandbox(), opened = [];
  const props = {
    analysisMode: "direct", attachments: [], canSubmit: false, canWrite: true,
    composerRoute: { requiresText: true, placeholder: "需求", submitLabel: "生成" }, editAction: "edit",
    guarded: (action) => action(), gxwImport: { open: (files) => opened.push(files) },
    gxwSource: { available: false },
    hasSavedVersions: false, intent: "direct_generation", jobs: [], locale: "zh-CN", network: null,
    pid: "", project: null, scopeAddresses: "", scopeEnabled: false, scopeNetworks: "", t: (text) => text,
    task: "create", text: "", workflow: "direct", setModal() {}, setText() {},
  };
  const panel = s.host(() => s.load("src/workbench/ComposerPanel.tsx").ComposerPanel(props)).value;
  const input = find(panel, (element) => element.type === "input" && element.props.accept === ".gxw");
  const event = { target: { files: [file], value: "same-file.gxw" } };
  input.props.onChange(event); assert.equal(event.target.value, ""); input.props.onChange(event);
  assert.equal(opened.length, 2);
  assert.equal(find(panel, (element) => element.props?.["aria-label"] === "导入 GXW").props.disabled, false);
  const area = find(panel, (element) => element.type === "div" && String(element.props.className).startsWith("composer"));
  let prevented = false;
  area.props.onDrop({ preventDefault() { prevented = true; }, dataTransfer: { files: [file] } });
  assert.equal(prevented, true); assert.equal(opened.length, 3);
});

test("the import dialog separates Ladder coverage from FB wiring and hides stale call details", () => {
  const { GXWImportDialog } = sandbox().load("src/workbench/GXWImportDialog.tsx");
  const inspection = { ...info([main, second]), selected_source: main,
    coverage: { decoded_instruction_count: 15, parsed_network_count: 2, partial_network_count: 1,
      unparsed_network_count: 0, bound_fb_call_count: 0, unknown_instructions: [{ record_index: 9, reason: "gap" }] },
    fb_calls: [{ instance: "InstB", definition: "RunCtrl", binding_status: "partial",
      bindings: [{ formal: "RequestBit", direction: "input", actual: "X1" },
        { formal: "RunBit", direction: "output", actual: null }] },
      { instance: "Inline", definition: "STB", binding_status: "bound", bindings: [
        { formal: "__IST_EN_OUT", direction: "output", binding_kind: "unconnected", actual: null },
        { formal: "Value", direction: "output", binding_kind: "shared_in_out", actual: "'Value" }] }] };
  const render = program => renderToStaticMarkup(React.createElement(GXWImportDialog, {
    open: true, enabled: true, t: text => text, model: { inspection, program, phase: "" },
  }));
  const markup = render(main.source_name);
  assert.match(markup, /完整网络 2 · 部分解析网络 1/);
  assert.match(markup, /#9 · gap/);
  assert.match(markup, /InstB.*RunCtrl.*部分绑定/);
  assert.match(markup, /RequestBit ← X1 · RunBit → \?/);
  assert.match(markup, /__IST_EN_OUT → 未接线 · Value → &#x27;Value \(共用实参\)/);
  assert.doesNotMatch(render(second.source_name), /InstB|部分解析网络/);
});

test("the import dialog preserves program, FB and FUNCTION identities in separate groups", () => {
  const s = sandbox(), { GXWImportDialog } = s.load("src/workbench/GXWImportDialog.tsx");
  const markup = renderToStaticMarkup(React.createElement(GXWImportDialog, {
    open: true, enabled: true, t: (text) => text,
    model: { inspection: info([main, second, fb, source("Function1", "function", "st")]), filename: file.name, program: "", phase: "", busy: false, selectProgram() {}, close() {}, save() {} },
  }));
  assert.match(markup, /optgroup label="程序"/);
  assert.match(markup, /optgroup label="功能块"/);
  assert.match(markup, /optgroup label="函数"/);
  assert.match(markup, /Function1.pou/);
  assert.match(markup, /selected=""[^>]*>请选择要导入的对象/);
  assert.match(markup, /disabled=""[^>]*>导入工程/);
});

test("instruction and comment edits remain visible together, including table identity and empty rows", () => {
  const { DiffView } = sandbox().load("src/workbench/ResultViews.tsx");
  const markup = renderToStaticMarkup(React.createElement(DiffView, { t: (text) => text, value: {
    kind: "ladder", has_changes: true, before_network_count: 9, after_network_count: 9,
    changes: [{ marker: "~", network: 2, before: "AND< D1 K55", after: "AND< D1 K54" }],
    unified_diff: "comment-only supplemental text",
    device_comment_changes: [{ address: "S0", before: "legacy projection", after: "stale projection" }],
    comment_changes: [
      { table: "Comment.qcd", address: "S0", before: "Runing", after: "离线写回验收：完整保留其余程序与注释" },
      { table: "Comment.qcd", address: "S1", before: "", after: null },
    ],
  } }));
  assert.ok(markup.includes("AND&lt; D1 K55") && markup.includes("AND&lt; D1 K54"));
  assert.ok(markup.includes("comment-only supplemental text"));
  assert.ok(markup.includes("Comment.qcd") && markup.includes("完整保留其余程序与注释"));
  assert.ok(markup.includes("空注释") && markup.includes("—"));
  assert.ok(!markup.includes("stale projection"));
});

test("comment-only ST, FBD and SFC changes have a visible comment table", () => {
  const { DiffView } = sandbox().load("src/workbench/ResultViews.tsx");
  for (const kind of ["st", "fbd", "sfc"]) {
    const markup = renderToStaticMarkup(React.createElement(DiffView, { t: (text) => text, value: {
      kind, has_changes: true, unified_diff: "source comments",
      comment_changes: [{ table: "Existing.qcd", address: "D0", before: "", after: "full text" }],
    } }));
    assert.match(markup, /<summary>软元件注释变化<\/summary>/);
    assert.ok(markup.includes("Existing.qcd") && markup.includes("full text") && markup.includes("空注释"));
  }
});

test("adopting an imported project keeps its returned version through selection effects", async () => {
  const s = sandbox(), session = { read_only: false };
  const previousLocation = globalThis.location, previousHistory = globalThis.history;
  globalThis.location = { search: "" }; globalThis.history = { replaceState() {} };
  try {
    let projects = [];
    s.setTransport(async (route) => route === "/projects" ? { projects } : projects.find((project) => route === "/projects/" + project.id));
    const workspace = s.host(() => s.load("src/workbench/useProjectWorkspace.ts").useProjectWorkspace(session, assert.fail));
    await tick(); workspace.render(); workspace.flush();
    const fresh = { id: "new-project", name: "new", target_mode: "ladder", active_version_id: "v1", versions: [{ id: "v1" }, { id: "v2" }] };
    projects = [fresh]; workspace.value.adoptProject(fresh, "v2"); workspace.render(); workspace.flush();
    await tick(); workspace.render(); workspace.flush();
    assert.equal(workspace.value.pid, "new-project"); assert.equal(workspace.value.vid, "v2");
    assert.equal(workspace.value.project.id, "new-project");
  } finally {
    if (previousLocation === undefined) delete globalThis.location; else globalThis.location = previousLocation;
    if (previousHistory === undefined) delete globalThis.history; else globalThis.history = previousHistory;
  }
});

test("a project list started before GXW import cannot replace the imported selection", async () => {
  const s = sandbox(), session = { read_only: false }, oldRead = deferred();
  const previousLocation = globalThis.location, previousHistory = globalThis.history;
  globalThis.location = { search: "" }; globalThis.history = { replaceState() {} };
  try {
    const old = { id: "old-project", versions: [{ id: "v1" }], active_version_id: "v1" };
    const fresh = { id: "imported-project", versions: [{ id: "v2" }], active_version_id: "v2" };
    let calls = 0;
    s.setTransport(async (route) => route === "/projects" ? ++calls === 1 ? oldRead.promise : { projects: [fresh, old] } : fresh);
    const workspace = s.host(() => s.load("src/workbench/useProjectWorkspace.ts").useProjectWorkspace(session, assert.fail));
    workspace.value.adoptProject(fresh, "v2");
    oldRead.resolve({ projects: [old] });
    await tick(); workspace.render(); workspace.flush();
    await tick(); workspace.render(); workspace.flush();
    assert.equal(workspace.value.pid, "imported-project");
    assert.equal(workspace.value.vid, "v2");
    assert.equal(workspace.value.project.id, "imported-project");
    assert.ok(workspace.value.projects.some((row) => row.id === "imported-project"));
  } finally {
    if (previousLocation === undefined) delete globalThis.location; else globalThis.location = previousLocation;
    if (previousHistory === undefined) delete globalThis.history; else globalThis.history = previousHistory;
  }
});


test("toolbar and dialog use the same GXW import flow and bind the chosen existing version", async () => {
  const s = sandbox(), { instance: h } = s.flow();
  const workspace = s.load("src/workbench/ProgramWorkspace.tsx");
  const destination = { projectId: "existing", versionId: "v3", name: "Existing project" };
  h.options.currentProject = destination; h.render();
  const makeProps = () => ({
    busy: false, canWrite: true, editorProps: {}, gxwImport: h.value, gxwSource: { programs: [] },
    operations: {}, jobs: [], panel: "agent", project: { id: destination.projectId, name: destination.name },
    pid: destination.projectId, vid: destination.versionId, t: (text) => text,
  });
  const panel = s.host(workspace.ProgramWorkspace, makeProps()).value;
  const toolbar = find(panel, (element) => !!element.props?.more);
  const importButton = find(toolbar.props.more, (element) => React.Children.toArray(element.props?.children).includes("导入 GXW"));
  importButton.props.onClick(); h.render();
  assert.deepEqual(h.value.destination, destination);
  const { GXWImportDialog } = s.load("src/workbench/GXWImportDialog.tsx");
  const dialog = GXWImportDialog({ open: true, enabled: true, model: h.value, t: (text) => text });
  const input = find(dialog, (element) => element.type === "input" && element.props.accept === ".gxw");
  input.props.onChange({ target: { files: [file], value: file.name } });
  await tick(); h.render(); await h.value.save();
  assert.deepEqual(s.calls.map(([route]) => route), ["/gxw/inspect", "/gxw/import"]);
  assert.deepEqual({ ...s.calls[1][2], request_id: "key" },
    { filename: file.name, data_base64: file.data, program: main.source_name,
      project_id: "existing", version_id: "v3", request_id: "key" });
});

test("the canvas lists cross-language POUs in read-only mode and renders the selected source", () => {
  const s = sandbox();
  const fbd = source("MainFBD", "program", "fbd");
  const stFB = source("FB_AlarmLatch", "function_block", "st");
  const stFunction = source("F_Count", "function", "st");
  const stProgram = source("Counter", "program", "st");
  const sfc = source("Sequence", "program", "sfc");
  const programs = [fbd, stFB, stFunction, stProgram, main, sfc];
  const selected = [];
  const { ProgramWorkspace } = s.load("src/workbench/ProgramWorkspace.tsx");
  const { EditorContent } = s.load("src/workbench/EditorContent.tsx");
  const project = { id: "p", target_mode: "fbd", name: "Mixed" };
  let current = fbd;
  const getProps = () => {
    const view = { ...current, programs, model: current.language === "st" ? { st_text: "" } : {},
      declaration_tables: [{ source_name: current.name + ".Labels.lh", scope: "local", rows: [
        { name: "Flag", class_name: "VAR", data_type: "BOOL", comment: "Bound flag" },
      ] }] };
    const version = { target_mode: current.language, program_name: current.source_name };
    return { project, pid: "p", vid: "v1", version, preview: null, canWrite: false,
      gxwSource: { view, programs, selected: current.source_name, select(name) {
        selected.push(name);
        current = programs.find((row) => row.source_name === name);
      } }, t: (text) => text };
  };
  for (const next of [stFB, stFunction, main, sfc, stProgram, fbd]) {
    const picker = find(s.host(ProgramWorkspace, {
      ...getProps(), editorProps: getProps(), busy: false, operations: {}, jobs: [], panel: "agent",
      gxwImport: { show() {} }, setPanel() {}, setTab() {}, status: () => null,
    }).value, (element) => element.type === "select" && element.props["aria-label"] === "所选 POU");
    assert.equal(picker.props.value, current.source_name);
    assert.equal(picker.props.disabled, undefined);
    assert.ok(React.Children.toArray(picker.props.children).some((item) => item.props.value === next.source_name));
    picker.props.onChange({ target: { value: next.source_name } });
    const props = { ...getProps(), visibleTab: next.language, proposals: [], visibleProgram: next === sfc ? { graph: {} } : null };
    const content = EditorContent(props);
    if (next.language === "st") {
      const markup = renderToStaticMarkup(content);
      assert.ok(markup.includes(next.source_name) && markup.includes(next.name + ".Labels.lh"));
      assert.match(markup, /<pre><\/pre>/);
      assert.match(markup, /Flag/);
      assert.doesNotMatch(markup, /此版本没有该产物/);
    } else if (next.language === "sfc") {
      assert.deepEqual(content.props.value, { graph: {} });
    } else {
      assert.equal(content.props.program, next.source_name);
    }
  }
  assert.deepEqual(selected, [stFB, stFunction, main, sfc, stProgram, fbd].map((row) => row.source_name));
});

test("the FBD editor request explicitly binds the selected POU even in an ST version", async () => {
  const s = sandbox(), logical = "FB_Graph.Body\\Library.lnb";
  const { FBDPanel } = s.load("src/features/FBDPanel.tsx");
  s.setTransport(async () => ({ model: { program: logical, nodes: [], issues: [] },
    presentation: { blocks: [], nodes: [], tables: [], rows: {} } }));
  const panel = s.host(FBDPanel, { program: logical, pid: "p", vid: "st-version", value: null,
    preview: false, readOnly: false, t: (text) => text });
  await tick();
  assert.deepEqual(s.calls[0], ["/fbd/editor", "POST", { project_id: "p", version_id: "st-version", program: logical }]);
  assert.match(renderToStaticMarkup(panel.render()), /FB_Graph/);
});


test("import cancels a stale project or workspace binding before submission", async () => {
  for (const switchWorkspace of [false, true]) {
    const s = sandbox(), { instance: h } = s.flow();
    h.options.workspaceId = "workspace-a";
    h.options.workspacePath = "A";
    h.options.currentProject = { projectId: "a", versionId: "a1", name: "Project A" };
    h.render(); h.flush();
    h.value.show(); h.render();
    await h.value.open([file], true); h.render();
    const oldSave = h.value.save;
    const { GXWImportDialog } = s.load("src/workbench/GXWImportDialog.tsx");
    assert.match(renderToStaticMarkup(GXWImportDialog({ open: true, model: h.value, enabled: true, t: x => x })), /Project A/);

    if (switchWorkspace) {
      h.options.workspaceId = "workspace-b";
      h.options.workspacePath = "B";
    }
    h.options.currentProject = { projectId: "b", versionId: "b1", name: "Project B" };
    h.render();
    assert.equal(h.value.destination, undefined);
    assert.equal(h.value.currentProject, undefined);
    await oldSave();
    assert.deepEqual(s.calls.map(([route]) => route), ["/gxw/inspect"]);
    h.flush(); h.render();
    h.value.show(); h.render();
    assert.match(renderToStaticMarkup(GXWImportDialog({ open: true, model: h.value, enabled: true, t: x => x })), /Project B/);
    await h.value.open([file], true); h.render(); await h.value.save();
    assert.deepEqual(s.calls.at(-1)[2], {
      filename: file.name, data_base64: file.data, program: main.source_name, request_id: "gxw-request-1",
      workspace_id: switchWorkspace ? "workspace-b" : "workspace-a", project_id: "b", version_id: "b1",
    });
  }
});

test("changing the binding discards an in-flight import completion", async () => {
  const s = sandbox(), { instance: h, events } = s.flow();
  const delayed = deferred();
  s.setTransport(async (route) => route === "/gxw/inspect" ? info([main]) : delayed.promise);
  h.options.workspaceId = "workspace-a";
  h.options.currentProject = { projectId: "a", versionId: "a1", name: "Project A" };
  h.render(); h.flush();
  await h.value.open([file], true); h.render();
  const pending = h.value.save();
  const request = s.calls.at(-1);
  h.options.workspaceId = "workspace-b";
  h.options.currentProject = { projectId: "b", versionId: "b1", name: "Project B" };
  h.render(); h.flush(); h.render();
  assert.equal(request[3].signal.aborted, true);
  delayed.resolve(imported);
  await pending;
  assert.ok(!events.includes(imported));
  assert.equal(h.value.inspection, null);
});

test("an undecodable ST sibling leaves the readable program unselected", async () => {
  const opaque = { ...second, language: "st", readable: false, reason: "Invalid UTF-16" };
  const s = sandbox(), { instance: h } = s.flow([{ ...main, language: "st" }, opaque]);
  await h.value.open([file]); h.render();
  assert.equal(h.value.program, "");
  const { GXWImportDialog } = s.load("src/workbench/GXWImportDialog.tsx");
  const modal = GXWImportDialog({ open: true, model: h.value, enabled: true, t: x => x });
  const disabled = find(modal, (el) => el.type === "option" && el.props.value === opaque.source_name);
  assert.equal(disabled.props.disabled, true);
  assert.match(renderToStaticMarkup(modal), /Invalid UTF-16/);
  await h.value.save();
  assert.deepEqual(s.calls.map(([route]) => route), ["/gxw/inspect"]);
});

test("changing POU isolates edit text and both scope fields before effects run", () => {
  const s = sandbox(), { useComposer } = s.load("src/workbench/useComposer.ts");
  const h = s.host((args) => useComposer("project", "version", "workspace", x => x, args.program), { program: "A" });
  h.value.setTask("edit"); h.render();
  h.value.setText("edit A");
  h.value.setScopeEnabled(true);
  h.value.setScopeNetworks("N0003");
  h.value.setScopeAddresses("M17");
  h.render();
  assert.equal(h.value.text, "edit A");
  assert.equal(h.value.scopeNetworks, "N0003");
  h.options.program = "B";
  h.render();
  assert.deepEqual([h.value.text, h.value.scopeEnabled, h.value.scopeNetworks, h.value.scopeAddresses], ["", false, "", ""]);
  h.flush(); h.render();
  h.value.setText("edit B"); h.render();
  assert.equal(h.value.text, "edit B");
});

test("the selected POU owns its read error and discards an obsolete response", async () => {
  const s = sandbox(), { useGXWSource } = s.load("src/workbench/useGXWSource.ts");
  const slow = deferred();
  const late = source("LATE");
  const view = { ...main, programs: [main, second, late] };
  s.setTransport(async route => {
    const logical = new URLSearchParams(route.split("?")[1]).get("program");
    if (logical === second.source_name) throw Error("unreadable second");
    if (logical === late.source_name) return slow.promise;
    return view;
  });
  const h = s.host(() => useGXWSource("p", "v", {
    program_name: main.source_name, artifacts: [{ id: "gxw", available: true }],
  }, "workspace"), {});
  await tick(); h.render(); h.flush();
  h.value.select(second.source_name); h.render(); h.flush(); await tick(); h.render();
  assert.equal(h.value.error, "unreadable second");
  h.value.select(late.source_name); h.render(); h.flush();
  assert.equal(h.value.error, "");
  h.value.select(main.source_name); h.render(); h.flush();
  slow.resolve({ ...late, programs: view.programs });
  await tick(); h.render();
  assert.equal(h.value.error, "");
  assert.equal(h.value.view.source_name, main.source_name);
});

test("Version History shows a change of source language and added and removed POUs", async () => {
  const s = sandbox(), { VersionHistory } = s.load("src/workbench/VersionHistory.tsx");
  s.setTransport(async () => ({
    kind: "gxw", has_changes: true, before_mode: "fbd", after_mode: "st",
    source_changes: [
      { source_name: main.source_name, language: "st", change: "language_changed", before_language: "fbd", after_language: "st" },
      { source_name: second.source_name, language: "st", change: "added" },
      { source_name: fb.source_name, language: "fbd", change: "removed" },
    ],
  }));
  const h = s.host(VersionHistory, {
    project: { id: "p", versions: [{ id: "v1" }, { id: "v2", parent_version_id: "v1",
      artifacts: [{ id: "gxw", available: true }] }] },
    viewedId: "v2", t: x => x,
  });
  assert.equal(find(h.value, el => el.props?.download)?.props.href, "/api/projects/p/versions/v2/exports/review.zip");
  find(h.value, el => el.props?.children === "查看差异").props.onClick();
  const comparison = find(h.render(), el => el.props?.baseId === "v1");
  const comparisonHost = s.host(comparison.type, comparison.props);
  await tick();
  const markup = renderToStaticMarkup(comparisonHost.render());
  assert.match(markup, /FBD → ST/);
  assert.match(markup, /POU 语言已变更/);
  assert.match(markup, /新增 POU/);
  assert.match(markup, /移除 POU/);
  assert.doesNotMatch(markup, /暂无可比较的程序/);
});
