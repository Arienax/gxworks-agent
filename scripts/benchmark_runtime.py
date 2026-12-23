# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Compare actual Workbench direct-generation runtimes on isolated ladder projects."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_user_path import Journey, final_delivery_status, held_out_behavior, private_directory, write_new
from application.generation_runtime import DSH, GENERATION_RUNTIMES, canonical_runtime_name


DEFAULT_CASES = Path(__file__).with_name("runtime_cases.json")


def load_suite(path):
    from simulator.io_example import validate_acceptance_cases

    cases = json.loads(path.read_text(encoding="utf-8-sig"))["cases"]
    seen = set()
    if not cases:
        raise ValueError("At least one case is required")
    for case in cases:
        key = case["case_id"]
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("Expected unique, nonempty case IDs")
        seen.add(key)
        if not case["initial_request"].strip():
            raise ValueError(f"Missing requirement for {key}")
        for name in ("held_out_cases", "acceptance_cases"):
            if name == "acceptance_cases" and name not in case:
                continue
            _, reason = validate_acceptance_cases(case.get(name), case["plc_model"])
            if reason:
                raise ValueError(f"{key} {name}: {reason}")
    return cases


def first_verdict(record, projects, case):
    """Do not assign the final version's behavior to an earlier submission."""
    attempts = record["candidate_attempts"]
    if not attempts:
        return "no_candidate"
    first = attempts[0]
    if first["status"] in {"rejected", "diagnostic"}:
        return first["status"]
    version = first.get("version_id")
    if version and version != record.get("version_id"):
        project_id = record["job"]["project_id"]
        program = projects.verified_program(project_id, version)
        if program:
            return held_out_behavior(projects, program, project_id, case["held_out_cases"])["status"]
        return "unverified"
    if not version and (len(attempts) != 1 or record["repair_attempts"]):
        return "unverified"
    return record.get("held_out_behavior", {}).get("status", "unverified")


def evaluate(record, projects, case):
    job = record["job"]
    requested = canonical_runtime_name(record["requested_runtime"])
    runtime = canonical_runtime_name(record["runtime"])
    output = record.get("output") or {}
    behavior = record.get("held_out_behavior") or {}
    goal = record.get("engineering_delivery") or {}
    first = first_verdict(record, projects, case)
    delivery = "diagnostic_only" if record.get("activation_blocked") else final_delivery_status(record)
    if job["status"] != "completed":
        outcome = job["status"]
    elif runtime != requested:
        outcome = "runtime_mismatch"
    elif output.get("status") in {"needs_input", "behavior_mismatch"}:
        outcome = output["status"]
    elif delivery != "delivered":
        outcome = delivery
    elif goal and goal["goal_status"] != "passed":
        outcome = "mismatch" if behavior.get("status") == "mismatch" else goal["goal_status"]
    elif behavior.get("status") == "passed_in_cases":
        if record["repair_attempts"]:
            outcome = "passed_after_repair"
        elif len(record["candidate_attempts"]) == 1 and first == "passed_in_cases":
            outcome = "passed_first"
        else:
            outcome = "passed_other"
    else:
        outcome = behavior.get("status", "unverified")
    return {
        "case_id": record["case_id"], "repeat": record["repeat"],
        "requested_runtime": requested, "runtime": runtime,
        "knowledge_mode": record["knowledge_mode"], "model": record["model"],
        "project_id": job.get("project_id"), "job_id": job["id"], "job_status": job["status"],
        "error_code": job.get("error_code"),
        "version_id": record.get("version_id"), "delivery": delivery,
        "engineering_delivery": record.get("engineering_delivery"),
        "native_compile": record.get("native_compile"), "first_candidate": first,
        "candidate_attempts": record["candidate_attempts"], "repair_attempts": record["repair_attempts"],
        "held_out_behavior": behavior.get("status"), "outcome": outcome,
        "behavior_detail": {k: behavior[k] for k in ("reason", "case_id", "at_ms", "address", "expected", "actual")
                            if k in behavior},
        "model_calls": record["model_calls"], "tokens": (job.get("model_usage") or {}).get("tokens"),
        "job_ms": round(record["job_ms"]),
    }


def summarize(rows):
    groups = []
    for runtime in dict.fromkeys(row["requested_runtime"] for row in rows):
        group = [r for r in rows if r["requested_runtime"] == runtime]
        counts = Counter(row["outcome"] for row in group)
        passed = sum(counts[name] for name in ("passed_first", "passed_after_repair", "passed_other"))
        groups.append({"requested_runtime": runtime, "tasks": len(group), "outcomes": dict(counts),
                       "first_pass_rate": counts["passed_first"] / len(group),
                       "final_pass_rate": passed / len(group), "model_calls": sum(r["model_calls"] for r in group)})
    return {"groups": groups, "results": rows}


def run_suite(directory, cases, runtimes, repeats, provider, *, dsh_runtime_factory=None):
    """Keep the scorer outside the model's workspace and isolate every conversation."""
    runtimes = tuple(canonical_runtime_name(name) for name in runtimes)
    if not runtimes or any(name not in GENERATION_RUNTIMES for name in runtimes):
        raise ValueError(f"Expected runtime names from {GENERATION_RUNTIMES}")
    directory = private_directory(directory)
    if (directory / "summary.json").exists():
        raise FileExistsError("Choose a new output directory for this comparison")
    write_new(directory / "suite.json", {"cases": cases, "runtimes": runtimes, "repeats": repeats,
                                         "profile_id": provider.profile["id"], "model": provider.profile["model"]})
    rows = []
    for repeat in range(1, repeats + 1):
        for case in cases:
            for runtime in runtimes:
                folder = directory / f"{len(rows) + 1:04d}-{runtime}"
                folder.mkdir(parents=True, exist_ok=False)
                with Journey(folder, provider, cases=[case], generation_runtime=runtime,
                             dsh_runtime_factory=dsh_runtime_factory) as journey:
                    project = journey.service.create_project(name="Runtime comparison",
                        plc_model=case["plc_model"], target_mode="ladder")
                    record = journey.job({"kind": "direct_generation", "project_id": project["id"],
                        "text": case["initial_request"], "analysis_mode": "direct", "start_conversation": True},
                        case_id=case["case_id"], repeat=repeat)
                    row = evaluate(record, journey.service.projects, case)
                write_new(folder / "assessment.json", row)
                rows.append(row)
    report = summarize(rows)
    write_new(directory / "summary.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=canonical_runtime_name, choices=(*GENERATION_RUNTIMES, "both"), default=DSH)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--profile-id")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--live", action="store_true", help="Run the saved model and Workbench delivery workflow")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    if args.live and (not args.output or not args.profile_id):
        parser.error("--live requires --profile-id and --output")
    cases = load_suite(args.cases)
    runtimes = GENERATION_RUNTIMES if args.runtime == "both" else (args.runtime,)
    if not args.live:
        print(json.dumps({"runtimes": runtimes, "cases": [c["case_id"] for c in cases],
                          "tasks": len(cases) * len(runtimes) * args.repeats, "network_calls": 0}))
        return 0
    from model_runtime.provider import get_active_provider
    from storage.config import load_full_config
    provider = get_active_provider({**load_full_config(), "activeModelProfileId": args.profile_id})
    report = run_suite(args.output, cases, runtimes, args.repeats, provider)
    print(json.dumps(report["groups"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
