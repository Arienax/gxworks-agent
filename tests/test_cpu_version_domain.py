# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import pytest

from plc import runtime_semantics


@pytest.mark.parametrize(('model', 'version', 'section', 'pdf_page'), [
    ('FX3S', '1.00', 'A-3-3', 918),
    ('FX3G', '1.00', 'A-3-4', 918),
    ('FX3GC', '1.40', 'A-3-5', 919),
    ('FX3U', '2.20', 'A-3-6', 919),
    ('FX3UC', '1.00', 'A-3-7', 920),
])
def test_cpu_first_release_keeps_its_manual_binding(model, version, section, pdf_page):
    fact = runtime_semantics._control_facts()['cpu_version_domain'][model]
    assert fact['first_release'] == version
    assert fact['sources'] == [{
        'manual_id': 'fx3_programming_r', 'manual_number': 'JY997D16601', 'revision': 'R',
        'section': section, 'pdf_pages': [pdf_page], 'printed_pages': [pdf_page - 2],
    }]


def _release_applicability(op="DADD", cpu="FX3U", minimum="2.20", *,
                           dimension="identity.applicability", revision="R",
                           condition=None, context=None):
    from knowledge.fact_selection import _applicability

    guard = {"context": "cpu_version", "minimum_by_model": {cpu: minimum}}
    fact = {
        "dimension": dimension, "status": "source_verified", "verification": "source_checked",
        "scope": {"forms": [op], "models": [cpu], "languages": ["ladder"]},
        "value": {"available": True, "minimum_cpu_versions": {cpu: minimum}},
        "conditions": [{"context": "project_mode", "equals": "native_ladder_instruction"},
                       {**guard, **(condition or {})}],
        "sources": [{"manual_id": "fx3_programming_r", "revision": revision,
                     "pdf_pages": [338 if op == "FLT" else 273]}],
    }
    return _applicability(fact, opcode=op, model=cpu, language="ladder", version=None, context={
        "$PLC_MODEL": cpu, "project_mode": "native_ladder_instruction", **(context or {}),
    })


@pytest.mark.parametrize("cpu,minimum", [
    ("FX3S", "1.00"), ("FX3G", "1.00"), ("FX3GC", "1.40"),
    ("FX3U", "2.20"), ("FX3UC", "1.00"),
])
def test_first_release_identity_is_not_an_unknown_operand_precondition(cpu, minimum):
    assert _release_applicability(cpu=cpu, minimum=minimum) == "applicable"


@pytest.mark.parametrize("change", [
    {"op": "UNKNOWN"}, {"cpu": "FX2N", "minimum": "1.00"},
    {"op": "FLT", "cpu": "FX3G", "minimum": "1.10"},
    {"op": "FLT", "cpu": "FX3G", "minimum": "1.00"},
    {"minimum": "2.30"}, {"revision": "Q"},
    {"dimension": "effects.documented_processing"},
    {"condition": {"maximum_exclusive": "2.40"}},
    {"condition": {"minimum_by_model": {"FX3U": "2.20", "FX3S": "?"}}},
    {"context": {"cpu_version": "?"}}, {"context": {"check_cpu_version": True}},
])
def test_first_release_does_not_remove_qualification(change):
    assert _release_applicability(**change) == 'unverified'


def test_explicit_earlier_version_and_later_features_still_check_the_actual_version():
    assert _release_applicability(context={"cpu_version": "2.10"}) == 'not_applicable'
    assert _release_applicability("FLT", "FX3G", "1.10", context={"cpu_version": "1.10"}) == 'applicable'
    assert _release_applicability("FLT", "FX3G", "1.10", context={"cpu_version": "1.00"}) == 'not_applicable'
