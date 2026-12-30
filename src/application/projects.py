# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Headless, non-migrating project queries and one bounded file boundary."""
from __future__ import annotations

import copy
import json
import logging
import mimetypes
import re
import uuid
from pathlib import Path
from typing import Any, Mapping

from application.session import ProjectSession
from agent_runtime.messages import ToolCall
from agent_runtime.runtime import build_default_tool_runtime, public_tool_result_data
from shared.records import contained as checked_contained, record_id as checked_record_id
from shared.public_results import public_result_field
from shared.privacy import credential_field, filesystem_field, redact_paths
from .workspace import artifact_relative_path


class ProjectError(ValueError):
    pass


class ProjectNotFoundError(KeyError):
    """An indexed project record is absent, rather than invalid or unreadable."""


def record_id(value: str) -> str:
    return checked_record_id(value, message="Invalid resource ID", error_type=ProjectError)


def contained(path: Path, root: Path) -> Path:
    return checked_contained(path, root, allow_root=False,
                             message="Resource escapes its storage directory", error_type=ProjectError)


def public(value: Any, *, document: str | None = None) -> Any:
    """Defense in depth for metadata; resource schemas remain allowlisted."""
    if document is not None:
        from shared.engineering_documents import project_document
        return project_document(value, kind=document, project_text=redact_paths,
            field_allowed=lambda k: public_result_field(k) and not filesystem_field(k)
                and not credential_field(k, fragments=True, any_token=True) and "staging_dir" not in str(k).lower())
    if isinstance(value, Mapping):
        from application.capability_context import public_discovery
        return {str(k): public_discovery(v) if k == "capability_discovery" else public(v) for k, v in value.items()
                if public_result_field(k) and not filesystem_field(k)
                and not credential_field(k, fragments=True, any_token=True) and "staging_dir" not in str(k).lower()}
    if isinstance(value, (list, tuple)):
        return [public(v) for v in value]
    if isinstance(value, str):
        return redact_paths(value)
    return copy.deepcopy(value)


class ProjectService:
    def __init__(self, workspace: Path, *, receipt_store=None):
        self.workspace = Path(workspace).expanduser().resolve()
        self.store = ProjectSession(base_dir=self.workspace, create=False)
        self.runtime = build_default_tool_runtime(receipt_store=receipt_store)
        self.read_revision = uuid.uuid4().hex
        from application.program_inspection import ProgramInspectionService
        self.inspection = ProgramInspectionService()

    def raw_project(self, project_id: str) -> dict:
        record_id(project_id)
        contained(self.store.project_path(project_id), self.workspace)
        project = self.store.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError("Project not found")
        if not isinstance(project, dict) or project.get("id") != project_id:
            raise KeyError("Project not found")
        return project

    def list_projects(self) -> list[dict]:
        contained(self.store.index_path, self.workspace)
        index = self.store._load_index()
        result = []
        for project_id in index.get("projects", []):
            try:
                result.append(self.project(project_id, detail=False))
            except ProjectNotFoundError:
                logging.getLogger(__name__).warning("Indexed project record is missing: %s", project_id)
        return sorted(result, key=lambda p: p.get("updated_at", ""), reverse=True)

    def project(self, project_id: str, *, detail=True) -> dict:
        project = self.raw_project(project_id)
        keys = ("id", "name", "created_at", "updated_at", "plc_model", "target_mode", "native_project_type", "use_labels", "effort", "active_version_id")
        result = {k: project.get(k) for k in keys}
        result["effort"] = None  # retired project field; preserve stored history
        result["version_count"] = len(project["versions"])
        if detail:
            result["confirmed_spec"] = public(project.get("confirmed_spec"), document="spec")
            result["versions"] = [self.version(project_id, v["id"]) for v in project["versions"]]
            result["messages"] = [{k: public(m.get(k)) for k in ("id", "role", "kind", "content", "created_at")}
                                  for m in project.get("messages", []) if isinstance(m, dict)]
            result["reports"] = self.reports(project_id)
        return result

    def raw_version(self, project_id: str, version_id: str) -> dict:
        project = self.raw_project(project_id)
        record_id(version_id)
        contained(self.store.version_dir(project_id, version_id), self.store.project_dir(project_id))
        version = next((v for v in project["versions"] if v.get("id") == version_id), None)
        if version is None:
            raise KeyError("Version not found")
        return version

    def version(self, project_id: str, version_id: str) -> dict:
        version = self.raw_version(project_id, version_id)
        keys = ("id", "created_at", "target_mode", "plc_model", "program_name", "summary", "validation", "lifecycle_status",
                "parent_version_id", "ir_sha256", "confirmed_spec_hash", "confirmed_spec_snapshot",
                "gx_sync", "simulator_runs", "simulator_test_plans", "debug_attempts")
        result = {k: public(version.get(k)) for k in keys}
        result["confirmed_spec_snapshot"] = public(version.get("confirmed_spec_snapshot"), document="spec")
        for key in ("generation_handoff", "maintainability_review", "delivery"):
            if key in version:
                result[key] = public(version[key])
        result["artifacts"] = self.artifacts(project_id, version_id)
        result["capabilities"] = self.capabilities(version)
        return result

    @staticmethod
    def capabilities(version=None) -> dict:
        from plc.project_capabilities import project_capabilities
        return project_capabilities(version)

    def artifact(self, project_id: str, version_id: str, artifact_id: str) -> Path:
        version = self.raw_version(project_id, version_id)
        record_id(artifact_id)
        artifacts = version.get("artifacts") or {}
        if artifact_id not in artifacts or not isinstance(artifacts[artifact_id], str):
            raise KeyError("Artifact not found")
        try:
            relative = artifact_relative_path(artifacts[artifact_id])
        except ValueError:
            raise ProjectError("Invalid artifact manifest: resource escapes its storage directory or uses an unsupported path") from None
        root = self.store.version_dir(project_id, version_id)
        path = contained(root / relative, root)
        if path.suffix.lower() not in (".svg", ".st", ".txt", ".json", ".csv", ".html", ".md", ".png", ".pdf", ".gxw", ".asc"):
            raise ProjectError("Unsupported artifact type")
        if not path.is_file():
            raise KeyError("Artifact file not found")
        return path

    def _gxw_snapshot(self, project_id: str, version: dict) -> bytes | None:
        """Check current protection before using any saved derivative of a GXW."""
        if "gxw" not in (version.get("artifacts") or {}):
            return None
        from gxw.protection import check_project_access
        return check_project_access(self.artifact(project_id, version["id"], "gxw"))

    def download_artifact(self, project_id: str, version_id: str, artifact_id: str) -> tuple[Path, bytes | None]:
        path = self.artifact(project_id, version_id, artifact_id)
        if artifact_id != "gxw":
            self._gxw_snapshot(project_id, self.raw_version(project_id, version_id))
        if artifact_id == "gxw" or path.suffix.lower() == ".gxw":
            from gxw.protection import check_project_access
            return path, check_project_access(path)
        return path, None

    @staticmethod
    def themed_svg(svg_text: str, theme: str | None = None) -> str:
        """Transform display colors in memory, preserving canonical artifacts."""
        if theme is None:
            return svg_text
        if theme not in ("light", "dark"):
            raise ProjectError("Unsupported SVG theme")
        from rendering.ladder_svg import normalize_svg_for_preview
        return normalize_svg_for_preview(svg_text, theme)

    def svg_preview(self, project_id: str, version_id: str, artifact_id="svg", *, theme=None) -> str:
        path = self.artifact(project_id, version_id, artifact_id)
        if path.suffix.lower() != ".svg":
            raise ProjectError("Artifact is not an SVG")
        text = path.read_text(encoding="utf-8")
        # FBD has its own stylesheet. The legacy ladder recoloring changes its
        # background without changing class-based text, making labels unreadable.
        if self.raw_version(project_id, version_id).get("target_mode") == "fbd":
            return self._fbd_context(project_id, version_id).svg()
        return self.themed_svg(text, theme)

    def artifacts(self, project_id: str, version_id: str) -> list[dict]:
        version = self.raw_version(project_id, version_id)
        result = []
        for artifact_id in (version.get("artifacts") or {}):
            try:
                path = self.artifact(project_id, version_id, artifact_id)
            except KeyError:
                result.append({"id": artifact_id, "available": False})
                continue
            result.append({"id": artifact_id, "filename": path.name, "available": True,
                           "size": path.stat().st_size, "media_type": media_type(path)})
        return result

    def program(self, project_id: str, version_id: str) -> dict | None:
        version = self.raw_version(project_id, version_id)
        if version.get('target_mode') in ('fbd', 'sfc') and 'gxw' not in version.get('artifacts', {}):
            key = version['target_mode']
            return {'kind': 'source_candidate', 'target_mode': key,
                    'source': json.loads(self.artifact(project_id, version_id, key).read_bytes())}
        if version.get("target_mode") == "fbd":
            return self._fbd_context(project_id, version_id).object_model()
        if version.get('target_mode') == 'sfc':
            from .sfc import read_snapshot
            return read_snapshot(self.artifact(project_id, version_id, 'gxw').read_bytes(),
                                 version.get('program_name'), native_graph=self.sfc_graph(project_id, version_id))['model']
        self._gxw_snapshot(project_id, version)
        return self._saved_program_ir(project_id, version)

    def _saved_program_ir(self, project_id, version):
        version_id = version["id"]
        for key in ("ir", "json"):
            if (version.get("artifacts") or {}).get(key):
                self.artifact(project_id, version_id, key)
        return self.store.load_program_ir(project_id, version_id, persist_legacy=False)

    def sfc_graph(self, project_id, version_id, program=None):
        version = self.raw_version(project_id, version_id)
        from .workspace import read_json
        cache = self.store.version_dir(project_id, version_id) / 'native-validation' / 'sfc-graphs.json'
        if cache.is_file():
            from gxw.sfc_pou import read_sfc_project_context
            context = read_sfc_project_context(self.artifact(project_id, version_id, 'gxw').read_bytes(),
                program or (version.get('program_name') if version.get('target_mode') == 'sfc' else None))
            graph = read_json(cache).get(context.program_name)
            if graph is not None and context.native_graph(graph) is not None:
                return graph
        if 'write_report' not in (version.get('artifacts') or {}):
            return None
        return json.loads(self.artifact(project_id, version_id, 'write_report').read_bytes()).get('sfc_graph')

    def record_sfc_graph(self, project_id, version_id, program, graph):
        """Retain a source-bound getter result without changing the saved version."""
        from gxw.sfc_pou import read_sfc_project_context
        from .workspace import atomic_json, read_json
        self.raw_version(project_id, version_id)
        context = read_sfc_project_context(self.artifact(project_id, version_id, 'gxw').read_bytes(), program)
        if context.native_graph(graph) is None:
            raise ProjectError('Native SFC graph does not match the selected version source.')
        cache = self.store.version_dir(project_id, version_id) / 'native-validation' / 'sfc-graphs.json'
        values = read_json(cache) if cache.is_file() else {}
        values[context.program_name] = copy.deepcopy(graph)
        atomic_json(cache, values)

    def _fbd_context(self, project_id, version_id):
        from gxw.object_model import read_project_context
        version = self.raw_version(project_id, version_id)
        selected = version.get('program_name')
        if not selected:
            selected = json.loads(self.artifact(project_id, version_id, 'fbd').read_bytes())['program']
        return read_project_context(self.artifact(project_id, version_id, 'gxw').read_bytes(), selected)

    def tool_context(self, project_id: str, version_id: str | None = None, *, requirement=None):
        from agent_runtime.plc_tools import build_tool_context
        from plc.ir import ir_to_ladder
        project = self.raw_project(project_id)
        selected = version_id or project.get("active_version_id")
        version = self.raw_version(project_id, selected) if selected else None
        if requirement == 'model':
            if version is None:
                # Manual receipts for a new program must bind to the same editable
                # specification snapshot as generation, without loading program IR.
                from application.spec_document import read_document
                project = {**project, "_spec_document": read_document(self.store, project, None)}
            return build_tool_context(project, version=version, inspection=self.inspection,
                                      read_revision=self.read_revision)
        native_snapshot = self._gxw_snapshot(project_id, version) if version else None
        program = self._saved_program_ir(project_id, version) if version and version.get("target_mode") == "ladder" else None
        if version and version.get("target_mode") == "ladder" and program is None:
            raise ProjectError("Selected ladder version has no readable program.")
        fbd_baseline = native_snapshot if version and version.get('target_mode') == 'fbd' else None
        if version and version.get('target_mode') == 'fbd' and native_snapshot is None and not (version.get('delivery') or {}).get('degraded'):
            raise ProjectError('Selected FBD version has no GXW artifact.')
        st_text = self.artifact(project_id, selected, 'st').read_text(encoding='utf-8') if version and version.get('target_mode') == 'st' and 'st' in (version.get('artifacts') or {}) else None
        st_declarations = None
        if st_text is not None and native_snapshot is None and 'source_candidate' in version['artifacts']:
            candidate = json.loads(self.artifact(project_id, selected, 'source_candidate').read_bytes())
            local_names = {name.casefold() for name in candidate.get('inline_locals', ())}
            st_declarations = [row for row in candidate.get('declarations', ()) if row['name'].casefold() not in local_names]
        sfc_graph = self.sfc_graph(project_id, selected) if version and version.get('target_mode') == 'sfc' and native_snapshot is not None else None
        if self.raw_project(project_id) != project:
            raise ProjectError("Project changed during read; retry")
        from application.spec_document import read_document
        project = {**project, "_spec_document": read_document(self.store, project, version)}
        return build_tool_context(project, version=version, program_ir=program,
                                  read_revision=self.read_revision,
                                  ladder=ir_to_ladder(program) if program else None, fbd_baseline=fbd_baseline,
                                  native_snapshot=native_snapshot,
                                  st_text=st_text, st_declarations=st_declarations, sfc_graph=sfc_graph, inspection=self.inspection)

    def verified_program(self, project_id: str, version_id: str) -> dict | None:
        """Bind navigation and evidence to the saved IR without semantic revalidation."""
        from plc.ir import canonical_sha256
        from .workspace import ConflictError
        version = self.raw_version(project_id, version_id)
        program = self.program(project_id, version_id)
        if version.get("target_mode") == "ladder" and version.get("ir_sha256"):
            if not program or canonical_sha256(program) != version["ir_sha256"]:
                from plc.ordered_source import same_ordered_source_inputs
                try:
                    stored = json.loads(self.artifact(project_id, version_id, 'ir').read_bytes())
                except (KeyError, ValueError, OSError):
                    stored = None
                if (stored is None or canonical_sha256(stored) != version['ir_sha256']
                        or not same_ordered_source_inputs(stored, program)):
                    raise ConflictError("Version IR changed after validation")
        return program

    def version_diff(self, project_id: str, version_id: str, base_version_id: str) -> dict | None:
        """Compare saved programs within one project without creating a job."""
        before = self.raw_version(project_id, base_version_id)
        after = self.raw_version(project_id, version_id)
        mode = after.get("target_mode")
        before_mode = before.get("target_mode")
        if {before_mode, mode} - {"ladder", "st", "fbd", "sfc"}:
            return None

        def saved_gxw(version):
            if "gxw" in (version.get("artifacts") or {}):
                return self.artifact(project_id, version["id"], "gxw").read_bytes()
            return None

        from .gxw_files import project_source_changes
        before_gxw, after_gxw = saved_gxw(before), saved_gxw(after)
        sources = project_source_changes(before_gxw, after_gxw)
        gxw_diff = (public(dict(kind='gxw', base_version_id=base_version_id, has_changes=True,
                           before_mode=before_mode, after_mode=mode, source_changes=sources), document="preview_diff")
                    if before_mode != mode or sources else None)
        if before_mode != mode:
            return gxw_diff
        if mode == "st":
            from difflib import unified_diff

            def saved_source(version):
                artifacts = version.get("artifacts") or {}
                if "st" in artifacts:
                    return self.artifact(project_id, version["id"], "st").read_text(encoding="utf-8-sig")
                if "gxw" in artifacts:
                    from .gxw_files import read_source
                    raw = self.artifact(project_id, version["id"], "gxw").read_bytes()
                    return read_source(raw, version.get("program_name"))["model"]["st_text"]
                return None

            left, right = saved_source(before), saved_source(after)
            if left is None or right is None:
                return gxw_diff
            lines = unified_diff(left.splitlines(keepends=True), right.splitlines(keepends=True),
                                 fromfile=base_version_id, tofile=version_id)
            diff = {"kind": "st", "has_changes": left != right, "before": left, "after": right,
                    "unified_diff": "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                                            for line in lines)}
        else:
            left = self.verified_program(project_id, base_version_id)
            right = self.verified_program(project_id, version_id)
            if left is None or right is None:
                return gxw_diff
            if mode == "ladder":
                from plc.core import PLCCore
                diff = PLCCore().diff_programs(left, right)
            elif mode == "fbd":
                from .fbd import graph_diff
                diff = graph_diff(left.get("source", left), right.get("source", right))
            else:
                from .sfc import source_diff
                diff = source_diff(left.get("source", left), right.get("source", right))
        if sources:
            diff = {**diff, "source_changes": sources, "has_changes": True}
        return public({**diff, "base_version_id": base_version_id}, document="preview_diff")

    def invoke(self, project_id: str, version_id: str | None, call_id: str, name: str, arguments: dict):
        return self.runtime.invoke(ToolCall(call_id, name, arguments), self.invocation_context(project_id, version_id, name))

    def invocation_context(self, project_id, version_id, name):
        definition = self.runtime.registry._tools.get(name)
        if definition is not None and definition.context_requirement == 'model':
            return self.tool_context(project_id, version_id, requirement='model')
        return self.tool_context(project_id, version_id)

    def diagnostics(self, project_id: str, version_id: str) -> dict:
        return public_tool_result_data(self.invoke(project_id, version_id, "diagnostics", "get_diagnostics", {}))

    def reports(self, project_id: str) -> list[dict]:
        project = self.raw_project(project_id)
        return [{k: public(r.get(k)) for k in ("report_id", "report_type", "status", "summary", "created_at", "base_version_id")}
                for r in project.get("reports", []) if isinstance(r, dict)]

    def report(self, project_id: str, report_id: str) -> dict:
        self.raw_project(project_id)
        record_id(report_id)
        contained(self.store.report_path(project_id, report_id), self.store.project_dir(project_id))
        report = self.store.get_report(project_id, report_id)
        if not report:
            raise KeyError("Report not found")
        return public(report)

    def plan(self, project_id: str, version_id: str, plan_id: str, kind="simulation") -> dict:
        """Load a managed executable plan without migration or device access.

        This backend method retains the private candidate needed by approval.
        Transport readers must use their existing public preview projection.
        """
        if kind not in ("simulation", "debug"):
            raise ProjectError("Unsupported plan kind")
        version = self.raw_version(project_id, version_id)
        record_id(plan_id)
        for artifact_id in version.get("artifacts") or {}:
            self.artifact(project_id, version_id, artifact_id)
        root = self.store.version_dir(project_id, version_id)
        if kind == "simulation":
            entry = next((item for item in version.get("simulator_test_plans", [])
                          if isinstance(item, dict) and item.get("plan_id") == plan_id), None)
            if entry is None:
                raise KeyError("Plan not found")
            filename = entry.get("plan_artifact")
            if not isinstance(filename, str):
                raise ProjectError("Invalid plan artifact manifest")
            relative = filename.replace("\\", "/")
            if not relative or ":" in relative or relative.startswith("/") or ".." in relative.split("/"):
                raise ProjectError("Invalid plan artifact manifest")
            path = contained(root / filename, root)
            if path.suffix.lower() != ".json" or not path.is_file():
                raise ProjectError("Plan artifact is missing or invalid")
            plan = self.store.load_simulator_test_plan(project_id, version_id, plan_id, persist_legacy=False)
            if not isinstance(plan, dict) or plan.get("schema_version") != 1:
                raise ProjectError("Invalid saved simulator plan")
            from simulator.planning import normalize_generated_test_suite
            program = self.program(project_id, version_id)
            normalized = normalize_generated_test_suite(plan.get("suite"), program)
            return {"schema_version": 1, "binding": copy.deepcopy(plan["binding"]),
                    "source": str(plan.get("source") or ""), "suite": normalized}

        project_root = self.store.project_dir(project_id)
        path = contained(project_root / "debug" / "plans" / (plan_id + ".json"), project_root)
        if not path.is_file():
            raise KeyError("Plan not found")
        plan = self.store.load_debug_plan(project_id, plan_id)
        from application.debug_loop import (DEBUG_LOOP_SCHEMA_VERSION, build_failure_evidence,
                                    normalize_debug_diagnosis, normalize_and_apply_debug_patch)
        from plc.ir import canonical_sha256
        if (not isinstance(plan, dict) or plan.get("schema_version") != DEBUG_LOOP_SCHEMA_VERSION
                or plan.get("plan_id") != plan_id or plan.get("project_id") != project_id
                or plan.get("base_version_id") != version_id):
            raise ProjectError("Debug plan belongs to a different project or version")
        run_id = record_id(plan.get("source_run_id"))
        # The public query checks every managed path and the evidence integrity.
        # Re-read its private envelope for hashes; redacted text cannot replace
        # the bytes that were bound to the original simulator evidence.
        self.simulator_run(project_id, version_id, run_id)
        run = self.store.load_simulator_run(project_id, version_id, run_id)
        program = self.program(project_id, version_id)
        evidence = build_failure_evidence(program, run, project_id=project_id, version_id=version_id,
            retriever=lambda *_args, **_kwargs: copy.deepcopy((plan.get("evidence") or {}).get("knowledge") or []))
        diagnosis = normalize_debug_diagnosis(plan.get("diagnosis"), evidence)
        candidate, patch = normalize_and_apply_debug_patch(program, plan.get("patch"), evidence, diagnosis)
        if (canonical_sha256(candidate) != canonical_sha256(plan.get("candidate_ir"))
                or canonical_sha256(run["suite"]) != canonical_sha256(plan.get("regression_suite"))):
            raise ProjectError("Debug candidate or regression suite changed after planning")
        return {"schema_version": DEBUG_LOOP_SCHEMA_VERSION, "plan_id": plan_id,
                "project_id": project_id, "base_version_id": version_id,
                "created_at": plan.get("created_at"), "source_run_id": run_id,
                "evidence": evidence, "diagnosis": diagnosis, "patch": patch,
                "candidate_ir": candidate, "regression_suite": copy.deepcopy(run["suite"])}

    def simulator_run(self, project_id: str, version_id: str, run_id: str) -> dict:
        version = self.raw_version(project_id, version_id)
        record_id(run_id)
        # Saved indexes may contain paths; validate each before calling the store.
        root = self.store.version_dir(project_id, version_id)
        entry = next((r for r in version.get("simulator_runs", [])
                      if isinstance(r, dict) and r.get("run_id") == run_id), None)
        if not entry:
            raise KeyError("Run not found")
        for artifact_id in version.get("artifacts") or {}:
            self.artifact(project_id, version_id, artifact_id)
        for key, value in entry.items():
            if key.endswith("artifact"):
                if not isinstance(value, str) or not value or ":" in value:
                    raise ProjectError("Invalid simulator artifact manifest")
                relative = Path(value)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ProjectError("Invalid simulator artifact manifest")
                path = contained(root / relative, root)
                if path.suffix.lower() != ".json" or not path.is_file():
                    raise ProjectError("Simulator evidence file is missing or invalid")
        # ProjectSession reads compatibility views without persisting them.
        result = self.store.load_simulator_run(project_id, version_id, run_id)
        if result is None:
            raise KeyError("Run evidence not found")
        return public(result, document="simulation")


def media_type(path: Path) -> str:
    return {".st": "text/plain", ".md": "text/plain", ".json": "application/json",
            ".svg": "image/svg+xml"}.get(path.suffix.lower(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")


def public_spec_hash(spec):
    from plc.ir import canonical_sha256
    return canonical_sha256(spec) if spec is not None else None
