# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Assertion provenance for Simulator2 and Simulator3, in execution order."""
from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from .device_identity import canonical_device


class FailureEvidence(NamedTuple):
    kind: str
    index: int
    item: Mapping
    self_written: bool


def self_written_invariants(checks):
    return {item["invariant_index"] for item in checks if isinstance(item, Mapping)
            and item.get("self_written") is True and type(item.get("invariant_index")) is int}


def failure_evidence(case, *, allow_self_written_fallback=False):
    """Yield independent assertions before invariants, preserving their original indexes.

    A delivery summary can still show the first loopback failure if it is the
    only evidence. Verification and repair never consume that fallback.
    """
    coverage = case.get("coverage")
    checks = coverage.get("invariant_checks") if isinstance(coverage, Mapping) else None
    direct = self_written_invariants(checks or ())
    fallback = None
    independent = False
    for kind, key in (("assertion", "assertions"), ("invariant", "invariant_violations")):
        for index, item in enumerate(case.get(key) or ()):
            if not isinstance(item, Mapping):
                continue
            if kind == "assertion":
                if item.get("passed") is not False:
                    continue
                self_written = item.get("self_written") is True
            else:
                self_written = item.get("invariant_index") in direct
            evidence = FailureEvidence(kind, index, item, self_written)
            if not self_written:
                independent = True
                yield evidence
            elif fallback is None:
                fallback = evidence
    if allow_self_written_fallback and not independent and fallback is not None:
        yield fallback


def assertion_origin(written, addresses):
    overlap = sorted({canonical_device(key) for key in addresses}.intersection(written))
    return dict(self_written=bool(overlap), written_devices=overlap)


def step_assertions(written, expected, values):
    """Call after acknowledged writes and a successful sample of the step."""
    return [dict(address=key, expected=value, actual=values[key], passed=values[key] == value,
                 **assertion_origin(written, [key])) for key, value in expected.items() if key in values]


def assertion_coverage(written, assertions, invariants=(), warnings=()):
    direct, independent = set(), set()
    count = direct_count = 0
    for item in assertions:
        count += 1
        if item["self_written"]:
            direct_count += 1
            direct.add(item["address"])
        else:
            independent.add(item["address"])
    outputs = sorted(address for address in written if address.startswith("Y"))
    messages = list(warnings)
    if outputs:
        messages.append("场景直接写入了输出 " + "、".join(outputs) + "，扫描程序可能覆盖写入。")
    if direct:
        messages.append("这些断言读取场景已写入的地址或重叠字，不能单独证明程序响应：" + "、".join(sorted(direct)))
    checks = list(invariants)
    overlap = sorted({key for check in checks for key in check["written_devices"]})
    if overlap:
        messages.append("不变量检查包含测试直接写入的地址：" + "、".join(overlap))
    if not count and not checks:
        messages.append("本次没有执行行为断言或不变量检查。")
    return dict(assertion_count=count, invariant_count=len(checks),
                **({"invariant_checks": checks} if checks else {}),
                self_written_assertion_count=direct_count, independent_assertion_count=count - direct_count,
                self_written_assertions=sorted(direct), independent_assertions=sorted(independent),
                written_outputs=outputs, coverage_warnings=messages)


def scenario_outcome(status, code, coverage):
    """Keep comparison results distinct from independent evidence of behavior."""
    if status == "passed" and not (coverage["assertion_count"] or coverage["invariant_count"]):
        status, code = "executed", "no_behavioral_assertions"
    verification = status
    if status == "executed":
        verification = "unverified"
    elif status == "passed" and not coverage["independent_assertion_count"] and all(
            check["self_written"] for check in coverage.get("invariant_checks", ())):
        verification = "self_written_only"
    elif status in {"error", "unavailable"}:
        verification = "blocked"
    return dict(status=status, code=code, passed=status == "passed", verification_status=verification,
                verified=verification == "passed")
