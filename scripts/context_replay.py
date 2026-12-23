# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline replay of the real analysis/confirmation/generation boundaries.

Providers below return recorded/synthetic JSON. They never load a saved model
profile or send a model request. Haystack/SQLite and the application assemblers
are real. Passing demonstrates boundary behavior, not PLC behavioral correctness
or lower live-model latency. This CLI is serial and restores all test patches.
"""
from __future__ import annotations

import sys as _private_sys
from pathlib import Path as _PrivatePath
_private_sys.path.insert(0, str(_PrivatePath(__file__).resolve().parents[1]))
from tools.offline_inputs import private_path

import argparse
import copy
from contextlib import ExitStack, contextmanager, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import traceback
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
FIXTURES = private_path('evals/context-replay/cases.json')
REPLAY_MEMBER = "offline_replay.json"


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_cases():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


def archive_case(path):
    """Read bounded known members, not executable code or a model configuration."""
    wanted = {"job.json", "transcript.jsonl", "decision_receipt.json"}
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > 64 or len({m.filename for m in members}) != len(members):
            raise ValueError("Invalid or ambiguous diagnostic archive")
        chosen = {m.filename: m for m in members if m.filename in wanted}
        if not {"job.json", "transcript.jsonl"} <= chosen.keys():
            raise ValueError("Archive lacks job/transcript")
        if any(m.file_size > 16 * 1024 * 1024 for m in chosen.values()):
            raise ValueError("Diagnostic member exceeds offline replay limit")
        job = json.loads(archive.read("job.json"))
        transcript = [json.loads(line) for line in archive.read("transcript.jsonl").decode("utf-8-sig").splitlines() if line.strip()]
    snapshot = job.get("snapshot", {})
    project = snapshot.get("project", {})
    spec = project.get("confirmed_spec")
    if not isinstance(spec, dict):
        raise ValueError("Archive has no frozen confirmed specification")
    outputs = [row.get("content") for row in transcript if row.get("event") == "model_response" and isinstance(row.get("content"), str)]
    if not outputs:
        raise ValueError("Archive has no recorded model response")
    return {"case_id": "operator_archive", "confirmed_spec": spec,
            "plc_model": project.get("plc_model", "FX3U"), "completion": outputs[-1],
            "capture_scope": "generation_only_no_analysis_reconstruction"}


def attach_replay_result(path, report):
    """Atomically add/replace the replay report inside an operator export ZIP."""
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError("Replay archive is unavailable")
    payload = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > 16 * 1024 * 1024:
        raise ValueError("Replay report exceeds archive limit")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".replay.tmp", dir=path.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(path) as source:
            members = source.infolist()
            if len(members) > 64 or len({item.filename for item in members}) != len(members):
                raise ValueError("Invalid or ambiguous diagnostic archive")
            with zipfile.ZipFile(temporary, "w") as target:
                target.comment = source.comment
                for item in members:
                    if item.filename == REPLAY_MEMBER:
                        continue
                    with source.open(item, "r") as reader, target.open(item, "w") as writer:
                        shutil.copyfileobj(reader, writer, length=1024 * 1024)
                target.writestr(REPLAY_MEMBER, payload, compress_type=zipfile.ZIP_DEFLATED)
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return path


@contextmanager
def offline_environment():
    """Fail closed on networking or implicit provider/credential resolution."""
    attempted = []
    def denied(*args, **kwargs):
        attempted.append("blocked_network_or_provider_access")
        raise RuntimeError("Offline replay forbids network/provider resolution")
    with ExitStack() as stack:
        telemetry_key = "HAYSTACK_TELEMETRY_ENABLED"
        previous = os.environ.get(telemetry_key)
        # Rebuilding os.environ drops unrelated empty values in Windows child processes.
        if previous is None:
            stack.callback(os.environ.pop, telemetry_key, None)
        else:
            stack.callback(os.environ.__setitem__, telemetry_key, previous)
        os.environ[telemetry_key] = "false"
        for owner, names in (
            (socket, ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex")),
            (socket.socket, ("connect", "connect_ex", "sendto", "sendmsg")),
        ):
            for name in names:
                if hasattr(owner, name):  # sendmsg is absent on Windows.
                    stack.enter_context(patch.object(owner, name, denied))
        import application.model_api as api
        import model_runtime.provider as providers
        stack.enter_context(patch.object(api, "get_active_provider", denied))
        stack.enter_context(patch.object(providers, "get_active_provider", denied))
        stack.enter_context(patch.object(api, "load_full_config", lambda: {}))
        yield attempted


class RecordedProvider:
    """Transport fixture only. Responses pass the real application acceptance."""
    profile = {"id": "offline-replay", "adapter": "openai_compatible", "model": "offline-replay",
               "baseUrl": "https://offline.invalid/v1"}

    def __init__(self, completion):
        self.completion = completion if isinstance(completion, str) else json.dumps(completion, ensure_ascii=False)
        self.requests = []

    def stream(self, request):
        from model_runtime.provider import TextDelta
        self.requests.append(request)
        if len(self.requests) != 1:
            raise AssertionError("A replay stage must consume exactly one recorded completion")
        yield TextDelta(self.completion)


def _request_spec(request):
    from application.generation_wire import expand_context_document
    from model_runtime.provider import UserMessage

    prompt = "\n".join(str(getattr(message, "content", "")) for message in request.messages)
    for message in request.messages:
        if not isinstance(message, UserMessage) or not isinstance(message.content, str):
            continue
        try:
            payload = json.loads(message.content)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get("context_schema_version") == 3 and "confirmed_spec" in payload:
            spec = expand_context_document(payload)["confirmed_spec"]
            if isinstance(spec, dict):
                return spec, prompt
    raise ValueError("Real generation request has no confirmed specification in its user payload")


def run_case(case, *, include_content=False):
    """Run fixture or generation-only archive through the same production paths."""
    report = {"case_id": str(case.get("case_id", "fixture")), "checks": {},
              "real_model_calls": 0, "provider_fixture_calls": 0,
              "behavioral_verification": "not_performed", "live_latency_improvement": "not_measured",
              "capture_scope": case.get("capture_scope", "synthetic_analysis_and_generation")}
    before = digest(case)
    checks = report["checks"]
    attempts = []
    captured = {}
    analysis_provider = provider = None
    evidence = []
    stage = "runtime_setup"
    try:
        # Suppress application's ordinary progress prints; optional content is
        # returned only in the sanitized report, never leaked via CLI stdout.
        with offline_environment() as attempts, redirect_stdout(io.StringIO()):
            from knowledge.scope import retrieval_plan
            from knowledge.retriever import build_knowledge_context
            from application import model_api as api, generation_agent as agent
            from plc.specification.confirmed import build_review_draft, restore_review_choices
            from plc.specification.provenance import seal_confirmation
            from plc.hardware_profiles import build_hardware_profile
            from plc.validation import validate_ladder_candidate_structure
            from knowledge.evidence import context_manifest
            # Resolve the real dependency explicitly. A swallowed RAG import
            # error is not evidence of passing a retrieval-scope test.
            plan = retrieval_plan(case.get("request", "FX3U"), "analysis", case.get("mode") == "design")
            checks["real_haystack_router"] = plan["engine"] == "haystack.MetadataRouter"
            if "analysis" in case:
                stage = "analysis"
                analysis_provider = RecordedProvider(case["analysis"])
                with api.provider_scope(analysis_provider, model_name="offline-replay"):
                    analysis = api.analyze_requirement(case["request"], analysis_mode=case.get("mode", "direct"))
                if not isinstance(analysis, dict):
                    raise ValueError("Recorded analysis was not accepted")
                stage = "confirmation"
                if "review_draft" in case:
                    historical = case["review_draft"]
                    draft = restore_review_choices(historical, analysis)
                    old_rows = historical.get("parameters", [])
                    new_rows = draft.get("parameters", [])
                    checks["historical_notes_unchanged"] = len(old_rows) == len(new_rows) and all(
                        (old.get("note"), old.get("note_provenance")) ==
                        (new.get("note"), new.get("note_provenance"))
                        for old, new in zip(old_rows, new_rows)
                    )
                else:
                    draft = build_review_draft(analysis)
                selected_id = case.get("selected_approach_id")
                if selected_id:
                    draft["selected_approach"] = next(a for a in draft["approaches"] if a["approach_id"] == selected_id)
                for parameter in draft["parameters"]:
                    if parameter["id"] in case.get("answers", {}):
                        parameter.update(value=case["answers"][parameter["id"]], source="user")
                    if parameter["id"] in case.get("user_notes", {}):
                        parameter["note"] = case["user_notes"][parameter["id"]]
                if "user_summary" in case:
                    draft["summary"] = case["user_summary"]
                spec, receipt = seal_confirmation(draft)
                analysis_manifest = analysis.get("decision_receipt", {}).get("analysis_evidence", {})
                captured["analysis_evidence"] = analysis_manifest
                checks["analysis_no_debug_sources"] = all(r.get("manual_type") != "debug_cases" for r in analysis_manifest.get("records", []))
                checks["one_recorded_analysis"] = len(analysis_provider.requests) == 1
                checks["question_identity_preserved"] = set(case.get("answers", {})) <= {p["id"] for p in draft["parameters"]}
            else:
                # Keep unknown legacy text. Do not invent A's missing output,
                # or reinterpret already-corrupt historical question identities.
                spec = copy.deepcopy(case["confirmed_spec"])
                receipt = {}
            stage = "generation"
            captured.update(confirmed_spec=spec, decision_receipt=receipt, generation_evidence=evidence)
            original = agent._build_knowledge_context
            def observe(query, **kwargs):
                value = original(query, **kwargs)
                evidence.append(context_manifest(value))
                return value
            provider = RecordedProvider(case["completion"])
            with patch.object(agent, "_build_knowledge_context", observe), api.provider_scope(provider, model_name="offline-replay"):
                result = agent.generate_confirmed_ladder(spec, case.get("plc_model", "FX3U"), model_name="offline-replay", effort="high")
            projected, prompt = _request_spec(provider.requests[0])
            checks["one_recorded_generation"] = len(provider.requests) == 1
            checks["workflow_effort_omitted"] = "reasoning_effort" not in provider.requests[0].options
            checks["no_audit_envelope"] = not {"approaches", "engineering_context", "decision_receipt"} & projected.keys()
            checks["no_form_choices"] = all(not {"options", "suggested_default", "note_provenance"} & p.keys() for p in projected.get("parameters", []))
            checks["generation_no_debug_sources"] = all(r.get("manual_type") != "debug_cases" for m in evidence for r in m.get("records", []))
            if "analysis" in case:
                checks["selected_only"] = projected.get("selected_approach", {}).get("approach_id") == case["selected_approach_id"]
                checks["summary_view"] = projected.get("summary") == case.get("user_summary")
                checks["parameter_notes_view"] = all(p.get("note") == case.get("user_notes", {}).get(p["id"]) for p in projected.get("parameters", []))
            if case.get("no_drive_model"):
                checks["no_misbound_drive_model"] = not build_hardware_profile(spec, "FX3U").get("motion_drive_model")
            expected_labels = case.get("expected_labels")
            if expected_labels:
                checks["device_names_retained"] = all(result["ladder"]["device_comments"].get(k) == v for k, v in expected_labels.items())
            if case.get("requires_facts"):
                checks["current_facts_present"] = any(m.get("records") for m in evidence)
            # Exercise debug routing too; its cases must remain available for
            # actual troubleshooting, not be deleted from the knowledge base.
            if case.get("check_debug_lane"):
                debug = build_knowledge_context("FX3U M8336 zero return flag not positioning completion", task_type="debug", top_k=8, char_budget=20000)
                checks["debug_lane_available"] = "debug" in debug.manifest["retrieval_scope"]["source_lanes"]
            report["generation_prompt_chars"] = len(prompt)
            captured.update(confirmed_spec=spec, generation_spec=projected, generation_evidence=evidence,
                            generation_prompt=prompt, decision_receipt=receipt)
            stage = "candidate_validation"
            validate_ladder_candidate_structure(result["ladder"], plc_model=case.get("plc_model", "FX3U"))
    except Exception as error:
        checks["completed_replay"] = False
        report["error_type"] = type(error).__name__
        report["failure_stage"] = stage
        if include_content:
            captured["error_message"] = str(error)
        report["error_frames"] = [{"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                                  for frame in traceback.extract_tb(error.__traceback__)[-5:]]
    else:
        checks["completed_replay"] = True
    # A failed acceptance still consumed a recorded response and built context.
    # Do not present those observed stages as zero merely because a later stage failed.
    report["provider_fixture_calls"] = sum(len(p.requests) for p in (analysis_provider, provider) if p is not None)
    report["generation_evidence_count"] = sum(len(m.get("records", [])) for m in evidence)
    checks["no_network_attempts"] = not attempts
    checks["input_unchanged"] = digest(case) == before
    report["passed"] = all(checks.values())
    if include_content:
        from shared.tracing import sanitize
        report["content"] = sanitize(captured)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="One bundled case_id (otherwise run all)")
    parser.add_argument("--archive", type=Path, help="Private task interaction/diagnostic ZIP; without --output, attach offline_replay.json to this ZIP")
    parser.add_argument("--output", type=Path, help="Optional new standalone JSON report; never overwrite")
    parser.add_argument("--include-content", action="store_true", help="Include sanitized private inputs/prompts; review before sharing")
    args = parser.parse_args(argv)
    if args.case and args.archive:
        parser.error("Choose --case or --archive, not both")
    try:
        cases = [archive_case(args.archive)] if args.archive else load_cases()
        if args.case:
            cases = [case for case in cases if case["case_id"] == args.case]
        if not cases:
            raise ValueError("Unknown/empty replay selection")
        rows = [run_case(case, include_content=args.include_content) for case in cases]
        report = {"schema_version": 1, "mode": "offline", "results": rows,
                  "passed": all(r["passed"] for r in rows)}
        data = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            if args.archive and args.output.resolve() == args.archive.resolve():
                raise ValueError("Use --archive without --output to attach the replay result")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(data + "\n")
        elif args.archive:
            attach_replay_result(args.archive, report)
            print(json.dumps({"mode": "offline", "archive": str(args.archive),
                              "member": REPLAY_MEMBER, "passed": report["passed"]},
                             ensure_ascii=False))
        else:
            print(data)
        return 0 if report["passed"] else 1
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.error(type(error).__name__ + ": replay input/output unavailable")


if __name__ == "__main__":
    raise SystemExit(main())
