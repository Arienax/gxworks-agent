# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Changing ST expression availability must leave independent calls intact."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from knowledge.instruction_compiler import refresh_reviewed_structured_expression_admission as refresh
from knowledge.instruction_compiler import (
    refresh_reviewed_fbd_instruction_block_admission as refresh_block,
    refresh_reviewed_structured_call_admission as refresh_call,
    withdraw_native_call_admission,
)
from plc import structured_expression_contract


@pytest.fixture
def registry(monkeypatch):
    # Exercise the compiler's interface merge separately from the grammar resolver.
    contract = SimpleNamespace(
        representation="ST_expression", operator="OR", alternative_operator=None, owner_opcode="OR",
        operator_form="infix", minimum_operands=2, maximum_operands=28, variadic=True,
        operand_names=["s1", "s2"], operand_types=["ANY_BIT", "ANY_BIT"], result_type="ANY_BIT",
        operator_priority=1, same_priority_evaluation="leftmost_operator_first", associativity="left",
        comparison_chain_intermediate_result_type=None, comparison_operand_type_compatibility=None,
        fact_ids=["operator"], conditions=[], grammar_fact_id="grammar",
    )
    monkeypatch.setattr(structured_expression_contract, "resolve_structured_expression_contract",
        lambda facts, **kw: SimpleNamespace(accepted=bool(facts), contract=contract, refusal_reasons=["missing"]))
    spec = SimpleNamespace(supports_cpu=lambda cpu: cpu == "Q03UDV", replacement_for_cpu=lambda cpu: None,
        verified_fields=(), contract_sources=())
    return SimpleNamespace(resolve_catalog_form=lambda *args, **kw: SimpleNamespace(spec=spec),
                           language_feature=lambda *args, **kw: {})


def owner(status="existing_declared_scope", **details):
    return dict(opcode="OR", target_model="Q03UDV", registry_member=True,
                call_available=True, support_status=status, call_admission_details=details,
                facts=[{"dimension": "parameters.language_expression", "scope": {"languages": ["st"]}}])


@pytest.mark.parametrize("status", ["existing_declared_scope", "reviewed_native_signature"])
def test_expression_refresh_preserves_native_interface_and_its_own_evidence(registry, status):
    entry = owner(status, source_contract_fact_ids=["native"])
    assert refresh(entry, registry)
    after = deepcopy(entry)
    assert refresh(entry, registry) and entry == after
    details = entry["call_admission_details"]
    assert details["interfaces"] == ["ladder", "st"]
    assert details["source_contract_fact_ids"] == ["native"]
    assert details["structured_expression"]["source_contract_fact_ids"] == ["operator"]
    entry["facts"] = []
    assert not refresh(entry, registry)
    assert entry["call_available"] and entry["support_status"] == status
    assert entry["call_admission_details"]["interfaces"] == ["ladder"]
    assert "structured_expression" not in entry["call_admission_details"]


@pytest.mark.parametrize("change", [
    {"call_available": False}, {"registry_member": False}, {"target_model": "FX0"},
    {"call_admission_details": {"interfaces": []}}, {"support_status": "definition_only"},
])
def test_operator_alone_cannot_grant_a_ladder_interface(registry, change):
    entry = dict(owner(), **change)
    assert refresh(entry, registry)
    assert entry["call_admission_details"]["interfaces"] == ["st"]
    entry["facts"] = []
    assert not refresh(entry, registry)
    assert not entry["call_available"]


def test_expression_withdrawal_keeps_independent_st_signature(registry):
    entry = owner("reviewed_st_signature", interfaces=["st"], structured_call={"available": True})
    assert refresh(entry, registry)
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert entry["call_available"] and entry["support_status"] == "reviewed_st_signature"
    assert entry["call_admission_details"]["interfaces"] == ["st"]


def test_expression_refresh_preserves_only_verified_fbd_binding(registry):
    marker = dict(available=True, graphical_interface_verified=True, call_kind="instruction_block")
    entry = owner("reviewed_fbd_signature", interfaces=["fbd"], fbd_call=marker)
    assert refresh(entry, registry)
    assert entry["call_admission_details"]["interfaces"] == ["fbd", "st"]
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert entry["call_available"] and entry["support_status"] == "reviewed_fbd_signature"
    assert entry["call_admission_details"]["interfaces"] == ["fbd"]
    marker["graphical_interface_verified"] = False
    assert refresh(entry, registry) is False
    entry = owner("reviewed_fbd_signature", interfaces=["fbd"], fbd_call=marker)
    assert refresh(entry, registry)
    assert entry["call_admission_details"]["interfaces"] == ["st"]


@pytest.mark.parametrize("status", ["reviewed_native_signature", "existing_declared_scope"])
def test_declined_block_never_hides_a_preexisting_implicit_native_form(status, registry, monkeypatch):
    from plc import fbd_instruction_block_contract

    entry = owner(status)
    entry["facts"].append({"dimension": "parameters.fbd_signature"})
    previous = deepcopy(entry)
    monkeypatch.setattr(fbd_instruction_block_contract, "resolve_fbd_instruction_block_contract",
                        lambda *a, **kw: SimpleNamespace(contract=None, refusal_reasons=["missing"]))
    assert not refresh_block(entry, registry)
    assert entry == previous


def test_legacy_st_signature_remains_when_an_unrelated_marker_is_withdrawn(registry):
    entry = owner("reviewed_st_signature", interfaces=["st"])
    assert refresh(entry, registry)
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert entry["call_available"] and entry["support_status"] == "reviewed_st_signature"
    assert entry["call_admission_details"]["interfaces"] == ["st"]


def test_st_call_and_expression_can_be_withdrawn_separately(registry, monkeypatch):
    from plc import structured_call_contract

    entry = owner()
    assert refresh(entry, registry)
    call = SimpleNamespace(call_kind="function", fact_ids=["call"], conditions=[])
    result = SimpleNamespace(accepted=True, contract=call)
    monkeypatch.setattr(structured_call_contract, "resolve_structured_call_contract", lambda *a, **kw: result)
    assert refresh_call(entry, registry)
    assert entry["call_admission_details"]["structured_call"]["source_contract_fact_ids"] == ["call"]
    result.accepted = False
    result.refusal_reasons = ["unverified"]
    assert not refresh_call(entry, registry)
    details = entry["call_admission_details"]
    assert details["interfaces"] == ["ladder", "st"]
    assert "structured_call" not in details and "structured_expression" in details
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert entry["call_admission_details"]["interfaces"] == ["ladder"]


def test_refusing_an_only_expression_keeps_the_owner_unavailable_on_the_next_refresh(registry):
    entry = dict(owner(), call_available=False)
    assert refresh(entry, registry)
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert not refresh(entry, registry)
    assert entry["support_status"] == "definition_only"
    assert entry["call_admission_details"] == {"interfaces": [], "reasons": ["missing"]}
    assert not entry["call_available"]


def test_losing_native_review_keeps_an_expression_and_graphical_block(registry):
    entry = owner("reviewed_native_signature", interfaces=["ladder", "fbd"],
                  fbd_call=dict(available=True, graphical_interface_verified=True, call_kind="instruction_block"))
    assert refresh(entry, registry)
    assert withdraw_native_call_admission(entry)
    assert entry["support_status"] == "reviewed_st_expression"
    assert entry["call_admission_details"]["interfaces"] == ["st", "fbd"]
    entry["facts"].clear()
    assert not refresh(entry, registry)
    assert entry["support_status"] == "reviewed_fbd_signature"


def test_withdrawal_does_not_resurrect_a_stale_marker():
    entry = owner("definition_only", interfaces=["st"],
                  structured_expression=dict(available=True, call_kind="expression"))
    entry["call_available"] = False
    assert not withdraw_native_call_admission(entry)
    assert entry["call_available"] is False
    assert entry["call_admission_details"]["interfaces"] == []
