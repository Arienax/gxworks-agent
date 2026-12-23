# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Candidate and saved-version presentation over bounded application queries."""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path
from application.projects import contained, public, record_id
from application.workspace import ConflictError, canonical_hash, read_json


class CandidateViews:
    def __init__(self, projects, state_dir, jobs, proposals, lock):
        self.projects = projects
        self.state_dir = state_dir
        self.jobs = jobs
        self.proposals = proposals
        self.lock = lock

    def output(self, job_id):
        if not self.jobs:
            raise KeyError("No job outputs in read-only mode")
        self.jobs.get(job_id)
        path = contained(self.state_dir / "outputs" / (record_id(job_id) + ".json"), self.state_dir)
        if not path.is_file():
            raise KeyError("No output is available yet")
        output = read_json(path)
        if isinstance(output, dict) and isinstance(output.get("analysis"), dict):
            from plc.specification.confirmed import restore_review_choices
            if isinstance(output.get("spec_draft"), dict):
                output["spec_draft"] = restore_review_choices(output["spec_draft"], output["analysis"])
        return public(output, document="job_output")

    def render_ladder_preview(
        self, program, *, theme=None, confirmed_spec=None, validation_profile="strict"
    ):
        """Deterministic, in-memory view. Never trust an old rendered-file cache."""
        from plc.ir import ir_to_ladder, validate_plc_ir
        from rendering.ladder_svg import AdvancedSVGLadder

        validate_plc_ir(
            program, confirmed_spec=confirmed_spec,
            validate_ladder=(validation_profile != "generation_structural"),
        )
        ladder = ir_to_ladder(program)
        svg = AdvancedSVGLadder().generate_ladder(json.dumps(ladder, ensure_ascii=False))
        return {"target_mode": "ladder", "ladder": ladder, "program": public(program, document="program"),
                "svg": self.projects.themed_svg(svg, theme),
                "st": ""}

    def version_preview(self, project_id, version_id, *, theme=None):
        """Re-render a saved ladder from its verified IR without changing a version.

        A missing/corrupt SVG can be recovered as a display-only response. The
        original files, approval state, project history and GX state stay intact.
        """
        from plc.ir import canonical_sha256

        version = self.projects.raw_version(project_id, version_id)
        if version.get("target_mode") != "ladder":
            raise ValueError("Only a ladder version has a regenerable ladder preview")
        program = self.projects.program(project_id, version_id)
        if not program:
            raise KeyError("Canonical program is unavailable")
        if version.get("ir_sha256") and canonical_sha256(program) != version["ir_sha256"]:
            raise ConflictError("Version IR changed after validation")
        return {**self.render_ladder_preview(
                    program, theme=theme,
                    confirmed_spec=version.get("confirmed_spec_snapshot"),
                    validation_profile=version.get("validation_profile", "strict")),
                "version_id": version_id, "read_only": True}

    def generation_preview(self, job_id, *, theme=None):
        """Inspect a completed candidate, including explicitly blocked diagnostics.

        This is not an acceptance route. Legacy completed jobs retain their
        staged IR and can be inspected without paying for another generation.
        """
        from plc.ir import canonical_sha256

        if not self.jobs:
            raise KeyError("Generation jobs are unavailable")
        job = self.jobs.get(job_id)
        if job["kind"] not in {"generation", "direct_generation"} or job["status"] != "completed":
            raise KeyError("No completed generation is available")
        self.projects.raw_project(job["project_id"])
        output = self.output(job_id)
        if output.get("proposal_id"):
            proposal = self.proposals.get(output["proposal_id"])
            if proposal["project_id"] != job["project_id"]:
                raise ConflictError("Generation proposal belongs to another project")
            return {**self.proposal_preview(proposal["id"], theme=theme), "job_id": job_id,
                    "read_only": True, "proposal_id": proposal["id"]}
        metadata = output.get("generation") or {}
        mismatch = metadata.get("contract_mismatch")
        if not mismatch or output.get("status") != "contract_mismatch" or metadata.get("target_mode") != "ladder":
            raise KeyError("No inspectable generation candidate is available")
        root = contained(self.state_dir / "staging" / record_id(job_id), self.state_dir / "staging")
        path = contained(root / "program.ir.json", root)
        if not path.is_file():
            raise KeyError("Generated IR is unavailable")
        program = read_json(path)
        if canonical_sha256(program) != metadata.get("ir_sha256"):
            raise ConflictError("Generated IR changed after validation")
        # Display the known approach mismatch; do not waive it for acceptance.
        # Structural, instruction and IR consistency checks remain mandatory.
        return {**self.render_ladder_preview(program, theme=theme),
                "job_id": job_id, "read_only": True, "status": "contract_mismatch",
                "contract_mismatch": public(mismatch),
                "validation": public(metadata.get("validation") or {})}

    def candidate_diff(self, project_id, base_version_id, payload):
        """Review the proposal's bound version, never the UI's active selection."""
        from plc.core import PLCCore
        base_raw = None
        if base_version_id and 'gxw' in self.projects.raw_version(project_id, base_version_id).get('artifacts', {}):
            base_raw = self.projects.artifact(project_id, base_version_id, 'gxw').read_bytes()
        imported = payload.get('_gxw_import', False)
        before_source = None
        if imported and base_raw is not None:
            from gxw.models import GXWFormatError
            from gxw.offline_project import read_offline_project
            from gxw.protection import GXWProtectionError
            try:
                base_sources = read_offline_project(base_raw).sources()
            except GXWProtectionError:
                raise
            except GXWFormatError:
                base_sources = []
            metadata = payload['metadata']
            before_source = next((row for row in base_sources if row['readable']
                and row['source_name'] == metadata['program_name'] and row['language'] == payload['target_mode']), None)
        comparable_raw = base_raw if not imported or before_source else None
        if payload.get('target_mode') in ('fbd', 'sfc') and 'gxw' not in payload.get('artifacts', {}):
            from application.fbd import staged_bytes
            values = staged_bytes(payload, self.state_dir)
            text = values[payload['target_mode']].decode('utf-8')
            return {'kind': payload['target_mode'], 'has_changes': True, 'unified_diff': ''.join('+' + line + '\n' for line in text.splitlines()),
                    'summary': 'New structured source candidate; GXW delivery is prepared on save.'}
        if "_candidate_ir" in payload:
            from plc.core import PLCCore
            before = self.projects.program(project_id, base_version_id) if base_version_id else None
            expected = payload.get("base_ir_sha256")
            if expected and canonical_hash(before) != expected:
                raise ConflictError("The proposal's base program changed")
            result = dict(PLCCore().diff_programs(before, payload["_candidate_ir"]))
        elif payload.get('target_mode') == 'ladder' and 'ir' in (payload.get('artifacts') or {}):
            from application.fbd import staged_bytes
            artifacts = staged_bytes(payload, self.state_dir)
            after = json.loads(artifacts['ir'])
            if comparable_raw is not None:
                from gxw.offline_project import read_offline_project, read_ordered_program
                before = read_ordered_program(read_offline_project(base_raw), after['program_name'])['program_ir']
            elif base_version_id and (not imported or (base_raw is None and
                    self.projects.raw_version(project_id, base_version_id).get('target_mode') == 'ladder')):
                before = self.projects.program(project_id, base_version_id)
            else:
                before = None
            result = dict(PLCCore().diff_programs(before, after))
        elif payload.get("target_mode") == "fbd":
            from application.fbd import graph_diff, staged_bytes
            from gxw.object_model import read_project_context
            before = None
            artifacts = staged_bytes(payload, self.state_dir)
            after = json.loads(artifacts['fbd'])
            if comparable_raw is not None:
                from gxw.offline_project import read_offline_project
                base = read_offline_project(base_raw)
                program = after['program']
                programs = {row['source_name'] for row in base.sources() if row['language'] == 'fbd'}
                if program not in programs:
                    # Native save verifies Body/Program role normalization and
                    # records that mapping; never guess it from an FB name.
                    report = json.loads(artifacts['write_report'])
                    matches = [row['object'] for row in report.get('objects', [])
                               if row.get('saved_object') == program and row.get('object') in programs]
                    if len(matches) == 1:
                        program = matches[0]
                if program in programs:
                    before = read_project_context(base_raw, program).object_model()
            result = graph_diff(before, after)
            report = json.loads(artifacts['write_report'])
            if report.get('operation') == 'native_compilation_save':
                result['compilation_save'] = {'public_check':report['cold_validation']['public_check'],
                    'saved_code':report['cold_validation']['inspection']['saved_code'],
                    'gui_configuration':report.get('validation', {}).get('gui_configuration', 'not_verified'), 'execution':'not_run'}
                result['has_changes'] = True
                result['unified_diff'] += '\n+ 已保存原生编译结果；冷重开代码与重新编译一致，运行尚未验证。\n'
                if report.get('validation', {}).get('gui_configuration') != 'matched':
                    result['unified_diff'] += '+ GUI 自动分配配置尚未完整验证，不能视为可见原生会话通过。\n'
            if report.get('operation') == 'native_library_import':
                definition = report['library_import']
                result['library_changes'] = {'added': [definition['name']],
                    'definitions': [row['name'] for row in definition['definitions']],
                    'structures': [row['name'] for row in definition['structures']],
                    'global_tables': [row['name'] for row in definition['global_tables']]}
                result['has_changes'] = True
            if report.get('operation') == 'native_definition_authoring':
                from difflib import unified_diff
                previous, current = report['definition_before'], report['definition_after']
                result['definition_changes'] = {'before': previous, 'after': current}
                text = lambda value: json.dumps(value, ensure_ascii=False, indent=2).splitlines(True)
                result['unified_diff'] += ''.join(unified_diff(text(previous), text(current),
                    fromfile='base/definition', tofile='candidate/definition'))
                result['has_changes'] = result['has_changes'] or previous != current
        elif payload.get("target_mode") == "sfc":
            from application.sfc import read_snapshot, source_diff
            from application.fbd import staged_bytes
            artifacts = staged_bytes(payload, self.state_dir)
            after = json.loads(artifacts['sfc'])
            before = None
            if comparable_raw is not None:
                report = json.loads(artifacts['write_report'])
                originals = [row['object'] for row in report.get('objects', [])
                             if row.get('saved_object', row.get('object')) == after['program']]
                if len(originals) > 1:
                    raise ValueError('SFC 候选的原始源码名称不唯一。')
                before = read_snapshot(base_raw, originals[0] if originals else after['program'])['model']
            result = source_diff(before, after)
        elif payload.get("target_mode") == "st":
            from difflib import unified_diff
            before = ""
            if base_version_id:
                base = self.projects.raw_version(project_id, base_version_id)
                artifacts = base.get('artifacts') or {}
                binding = ((payload.get('metadata') or {}).get('validation') or {}).get('source_binding')
                if comparable_raw is not None and payload.get('metadata', {}).get('program_name'):
                    from .gxw_files import read_source
                    before = read_source(base_raw, payload['metadata']['program_name'])['model']['st_text']
                elif (not imported and isinstance(binding, dict) and binding.get('kind') == 'program'
                        and binding.get('language') == 'st' and 'gxw' in artifacts):
                    from gxw.fb_authoring import st_program_snapshot
                    saved = self.projects.artifact(project_id, base_version_id, 'gxw').read_bytes()
                    same_owner = [row for row in st_program_snapshot(saved)['programs']
                                  if row['name'].casefold() == binding['owner'].casefold()]
                    if len(same_owner) > 1:
                        raise ValueError('ST 候选在基础工程中的 Program 归属不唯一。')
                    before = same_owner[0]['st_text'] if same_owner else ''
                elif not imported or base_raw is None:
                    artifact_id = next((key for key in ('st', 'st_from_ir') if key in artifacts), None)
                    if artifact_id:
                        before = self.projects.artifact(project_id, base_version_id, artifact_id).read_text(encoding="utf-8")
            root = contained(Path(payload["staging_dir"]), self.state_dir)
            entry = payload["artifacts"]["st"]
            data = contained(root / entry["path"], root).read_bytes()
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise ConflictError("Staged candidate changed")
            after = data.decode("utf-8")
            lines = unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                fromfile=f"{base_version_id or 'empty'}/program.st", tofile="candidate/program.st")
            result = {"kind": "st", "has_changes": before != after, "before": before, "after": after,
                "unified_diff": "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)}
        else:
            raise ValueError("Candidate has no reviewable program")
        if 'gxw' in (payload.get('artifacts') or {}):
            from .fbd import staged_bytes
            from gxw.offline_project import project_comment_changes
            files = staged_bytes(payload, self.state_dir)
            from .gxw_files import project_source_changes
            original = base_raw
            sources = project_source_changes(original, files['gxw']) if original is not None else []
            if sources:
                result.update(source_changes=sources, has_changes=True)
            comments = project_comment_changes(original, files['gxw'])
            if comments:
                result['comment_changes'] = comments
                result['has_changes'] = True
                from difflib import unified_diff
                left = [{key: value for key, value in row.items() if key != 'after'} for row in comments]
                right = [{key: value for key, value in row.items() if key != 'before'} for row in comments]
                text = lambda value: json.dumps(value, ensure_ascii=False, indent=2).splitlines(True)
                result['unified_diff'] = result.get('unified_diff', '') + ''.join(unified_diff(
                    text(left), text(right), fromfile='base/device-comments', tofile='candidate/device-comments'))
            if 'definition' not in files:
                from gxw.offline_project import project_declaration_changes
                definitions = project_declaration_changes(original, files['gxw'])
                if definitions:
                    from difflib import unified_diff
                    result.update(definition_changed=True, has_changes=True)
                    if payload.get('target_mode') in {'ladder', 'st'}:
                        result['definition_changes'] = definitions
                    else:
                        result['declaration_changes'] = definitions
                    text = lambda value: json.dumps(value, ensure_ascii=False, indent=2).splitlines(True)
                    result['unified_diff'] = result.get('unified_diff', '') + ''.join(unified_diff(
                        text(definitions['before']), text(definitions['after']),
                        fromfile='base/declarations', tofile='candidate/declarations'))
        if 'definition' in (payload.get('artifacts') or {}) and 'definition_changes' not in result:
            from .fbd import staged_bytes
            files = staged_bytes(payload, self.state_dir)
            report = json.loads(files.get('offline_write_report', files['write_report']))
            if 'definition_before' in report and 'definition_after' in report:
                from difflib import unified_diff
                before, after = report['definition_before'], report['definition_after']
                result['definition_changes'] = {'before': before, 'after': after}
                result['definition_changed'] = before != after
                result['has_changes'] = result['has_changes'] or before != after
                text = lambda value: json.dumps(value, ensure_ascii=False, indent=2).splitlines(True)
                result['unified_diff'] = result.get('unified_diff', '') + ''.join(unified_diff(
                    text(before), text(after), fromfile='base/definition', tofile='candidate/definition'))
        result["base_version_id"] = base_version_id
        return result

    @staticmethod
    def diff_summary(diff):
        if diff["kind"] in ("fbd", "sfc"):
            return {key: value for key, value in diff.items() if key != "unified_diff"}
        if diff["kind"] == "st":
            return {"kind": "st", "modified": (["program.st"] if diff.get('before') != diff.get('after') else [])
                    + (['declarations'] if diff.get('definition_changed') else []),
                    **({'source_changes': diff['source_changes']} if diff.get('source_changes') else {}),
                    **({'comment_changes': diff['comment_changes']} if diff.get('comment_changes') else {})}
        summary = {key: diff[key] for key in ("kind", "added", "deleted", "modified", "device_comments_changed",
                    "before_network_count", "after_network_count")}
        summary["changes"] = [{key: change[key] for key in ("marker", "network", "comment", "instruction_count")}
                              for change in diff["changes"]]
        if diff.get('definition_changed'):
            summary['definition_changed'] = True
        if diff.get('comment_changes'):
            summary['comment_changes'] = diff['comment_changes']
        if diff.get('source_changes'):
            summary['source_changes'] = diff['source_changes']
        return summary

    def with_candidate_diff(self, project_id, base_version_id, payload):
        payload = copy.deepcopy(payload)
        # Freeze review data inside the hash-bound private payload. Reopening an
        # accepted or stale proposal therefore still displays its original base.
        payload["_preview_diff"] = self.candidate_diff(project_id, base_version_id, payload)
        return payload

    def proposal_preview(self, proposal_id, *, theme=None):
        record = self.proposals.get(proposal_id)
        payload = self.proposals.read_private(proposal_id)
        if payload.get('target_mode') == 'ladder' and 'ir' in (payload.get('artifacts') or {}):
            from application.fbd import staged_bytes
            program = json.loads(staged_bytes(payload, self.state_dir)['ir'])
            return {**self.render_ladder_preview(program, theme=theme,
                        confirmed_spec=payload.get('_confirmed_spec'),
                        validation_profile=payload.get('_validation_profile', 'strict')),
                    'diff': public(payload.get('_preview_diff'), document='preview_diff')}
        if payload.get('target_mode') in ('fbd', 'sfc') and 'gxw' not in payload.get('artifacts', {}):
            from application.fbd import staged_bytes
            mode = payload['target_mode']
            candidate = json.loads(staged_bytes(payload, self.state_dir)[mode])
            return {'target_mode': mode, 'program': {'kind': 'source_candidate', 'target_mode': mode,
                    'source': public(candidate, document='program')},
                    'validation': public(payload['metadata']['validation']),
                    'diff': public(payload['_preview_diff'], document='preview_diff')}
        if payload.get("target_mode") == "fbd":
            from application.fbd import editor_snapshot, staged_bytes
            artifacts = staged_bytes(payload, self.state_dir)
            model = json.loads(artifacts['fbd'])
            editor = public(editor_snapshot(artifacts['gxw'], model['program']), document="editor")
            # SVG is a verified engineering artifact, not metadata containing
            # host paths. Use the same bytes as the proposal's diagram.
            editor['source_svg'] = artifacts['svg'].decode('utf-8')
            return {"target_mode": "fbd", "program": public(json.loads(artifacts["fbd"]), document="program"),
                    "svg": artifacts["svg"].decode("utf-8"), "diff": public(payload["_preview_diff"], document="preview_diff"),
                    'editor': editor}
        if "_candidate_ir" in payload:
            # read_private verified the frozen payload hash. Re-render each read
            # instead of returning a stale/corrupt cache. No project writes occur.
            return {**self.render_ladder_preview(
                        payload["_candidate_ir"], theme=theme,
                        confirmed_spec=payload.get("_confirmed_spec"),
                        validation_profile=payload.get("_validation_profile", "strict")),
                    "diff": public(payload.get("_preview_diff") or self.candidate_diff(record["project_id"], record["base_version_id"], payload), document="preview_diff")}
        if payload.get("target_mode") == "sfc":
            from application.fbd import staged_bytes
            artifacts = staged_bytes(payload, self.state_dir)
            return {'target_mode': 'sfc', 'program': public(json.loads(artifacts['sfc']), document="program"),
                    'validation': public(payload['metadata']['validation']),
                    'diff': public(payload['_preview_diff'], document="preview_diff")}
        if payload.get("target_mode") == "st":
            entry = payload["artifacts"]["st"]
            path = contained(Path(payload["staging_dir"]) / entry["path"], self.state_dir)
            return {"target_mode": "st", "st": path.read_text(encoding="utf-8"),
                    "diff": public(payload.get("_preview_diff") or self.candidate_diff(record["project_id"], record["base_version_id"], payload))}
        version_id = record["base_version_id"]
        if not version_id or payload.get("version_id", version_id) != version_id:
            raise ConflictError("Execution proposal has no consistent bound version")
        with self.lock.thread_lock:
            project_id = record["project_id"]
            version = self.projects.version(project_id, version_id)
            artifacts = {item["id"] for item in version["artifacts"]}
            mode = version["target_mode"]
            program = self.projects.program(project_id, version_id) if mode in ("ladder", "fbd") else None
            if mode in ("ladder", "fbd") and program is None:
                raise ValueError("The execution proposal's program is unavailable")
            svg = self.projects.svg_preview(project_id, version_id, theme=theme) if "svg" in artifacts else None
            st_id = "st" if mode == "st" else "st_from_ir" if "st_from_ir" in artifacts else "st"
            st = self.projects.artifact(project_id, version_id, st_id).read_text(encoding="utf-8") if st_id in artifacts else None
            if mode == "st" and st is None:
                raise ValueError("The execution proposal's ST artifact is unavailable")
            return {"action": record["action"], "version_id": version_id, "version": version, "target_mode": mode,
                    "program": public(program, document="program"), "svg": svg, "st": st, "plan": public(payload.get("plan"), document="simulation")}
