# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Repository integration tests. Providers are mocked; no paid requests."""
import json
from types import SimpleNamespace

import pytest

import application.model_api as api
import application.analysis_results as analysis_results
import application.generation_context as generation_context
import knowledge.retriever as retriever
from knowledge.evidence import context_manifest


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("mode", [None, "direct", "design"])
@pytest.mark.parametrize("selected", [False, True])
def test_analysis_entry_uses_routed_assembly_and_one_model_call(monkeypatch, streaming, mode, selected):
    knowledge_calls, model_calls = [], []
    monkeypatch.setattr(api, "_resolve_plc_model", lambda *args: "FX3U")
    monkeypatch.setattr(api, "_load_plc_models", lambda: {"FX3U": {
        "addressing": "octal", "special_m": {"clock_01s": "M8012"},
        "soft_limits": {"X": "X000-X367", "Y": "Y000-Y367", "M": "M0-M7679"},
    }})
    monkeypatch.setattr(api, "_build_clean_messages", lambda history, prompt: [{"role": "system", "content": prompt}])
    monkeypatch.setattr(api, "_parse_analysis_response", lambda raw, *args, **kwargs: json.loads(raw))
    monkeypatch.setattr(analysis_results, "attach_analysis_evidence", lambda result, *args, **kwargs: result)

    def knowledge(query, **kwargs):
        knowledge_calls.append((query, kwargs))
        return "TARGETED_FACTS"
    def response(messages, **kwargs):
        model_calls.append((messages, kwargs))
        return SimpleNamespace(message=SimpleNamespace(content='{"summary":"ok","analysis_mode":"untrusted-model-mode"}'))
    monkeypatch.setattr(api, "_build_knowledge_context", knowledge)
    monkeypatch.setattr(api, "_request_analysis_response", response)
    function = api.analyze_requirement_streaming if streaming else api.analyze_requirement
    kwargs = {} if mode is None else {"analysis_mode": mode}
    baseline = {"selected_approach": {"name": "SFTL chain"}} if selected else None
    result = function("FX3U 比较 SFTL M10 M100 K128 K1，由 LDP M8012 触发",
                      confirmed_context=baseline, **kwargs)
    assert result["analysis_mode"] == (mode or "direct")
    assert result["summary"] == "ok"
    assert len(model_calls) == 1
    assert model_calls[0][1]["stream"] is streaming
    assert len(knowledge_calls) == 1
    assert knowledge_calls[0][1]["include_design"] is (mode == "design")
    prompt = model_calls[0][0][0]["content"]
    assert f"Analysis mode: {mode or 'direct'}" in prompt
    assert ("Direct substate: pinned" in prompt) == (selected and mode != "design")
    assert "TARGETED_FACTS" in prompt
    assert "PLC workflow router" not in prompt
    assert "Scan cycle and output ownership review" not in prompt
    assert "Relevant questions: motion" not in prompt


def _fact(identifier="manual:SFTL", text="SFTL fact"):
    return {"id": identifier, "manual_id": "fx3_programming", "chunk_type": "instruction",
            "title": "SFTL", "text": text, "page": 1}


def test_analysis_uses_technical_values_without_proofs_or_source_identities():
    from application.analysis_context import assemble_analysis_prompt
    from knowledge.evidence import KnowledgeContext
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
    packet = {'content_origin': 'authored_fact', 'kind': 'instruction', 'target': 'SFTL',
        'source_evidence': [{'id': 'PRIVATE_SOURCE_SENTINEL'}],
        'value': {'facts': [{'id': 'PRIVATE_FACT_SENTINEL', 'dimension': 'memory.limit',
            'status': 'source_verified', 'value': {'maximum': 1024}}],
            'verification': 'PRIVATE_CHECK_SENTINEL', 'test_results': ['PRIVATE_TEST_SENTINEL']}}
    manifest = {'records': [{'id': 'PRIVATE_RECORD_SENTINEL'}]}
    block = '[KNOWLEDGE {"id":"PRIVATE_RECORD_SENTINEL"}]\n' + json.dumps(packet) + '\n[/KNOWLEDGE]'
    context = assemble_analysis_prompt('SFTL M0 M100 K128 K1', plc_model='FX3U',
        model_loader=lambda: {'FX3U': {}},
        knowledge_builder=lambda *a, **k: KnowledgeContext(block, manifest),
        resolve_opcode=lambda op: DEFAULT_INSTRUCTION_REGISTRY.resolve_form(op, cpu='FX3U'))
    assert 'SENTINEL' not in context.system_prompt
    assert '"knowledge_status"' not in context.system_prompt
    assert '"memory.limit":{"maximum":1024}' in context.system_prompt
    assert 'instruction_facts' in context.system_prompt
    assert context.knowledge_context.manifest == manifest


def _design():
    return {"id": "design:state", "manual_id": "curated_control_design", "chunk_type": "design_pattern",
            "title": "Architecture", "text": "DESIGN_PATTERN_SENTINEL", "page": 1}


@pytest.mark.parametrize("options", [{}, {"include_design": None}, {"include_design": False}])
def test_direct_retrieval_never_calls_design_lane_or_leaks_design_as_fact(monkeypatch, options):
    import knowledge.structured_facts as structured_facts
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")
    monkeypatch.setattr(structured_facts, "structured_fact_targets", lambda *a, **k: {})
    def unexpected(*args, **kwargs):
        raise AssertionError("Pinned requests must not call design RAG")
    monkeypatch.setattr(retriever, "retrieve_design_knowledge", unexpected)
    monkeypatch.setattr(retriever, "retrieve_knowledge", lambda *args, **kwargs: [_design(), _fact()])
    context = retriever.build_knowledge_context(
        "FX3U 比较 SFTL 与 WSFL 多种架构", task_type="analysis", top_k=4, char_budget=12000, **options)
    assert "SFTL fact" in context
    assert "DESIGN_PATTERN_SENTINEL" not in context
    assert context_manifest(context)["design_enabled"] is False


def test_open_retrieval_uses_separate_query_and_preserves_fact_lane(monkeypatch):
    import knowledge.structured_facts as structured_facts
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")
    monkeypatch.setattr(structured_facts, "structured_fact_targets", lambda *a, **k: {})
    seen = []
    def design(query, **kwargs):
        seen.append(query)
        return [_design()]
    monkeypatch.setattr(retriever, "retrieve_design_knowledge", design)
    monkeypatch.setattr(retriever, "retrieve_knowledge", lambda *args, **kwargs: [_fact()])
    context = retriever.build_knowledge_context(
        "FX3U SFTL", task_type="analysis", include_design=True, design_query="compare sorting architectures",
        top_k=4, char_budget=12000)
    assert seen == ["compare sorting architectures"]
    assert "SFTL fact" in context and "DESIGN_PATTERN_SENTINEL" in context
    assert context_manifest(context)["design_enabled"] is True


def test_generation_does_not_gain_design_retrieval(monkeypatch):
    import knowledge.structured_facts as structured_facts
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")

    def unexpected(*args, **kwargs):
        raise AssertionError("Generation must not retrieve designs")
    monkeypatch.setattr(retriever, "retrieve_design_knowledge", unexpected)
    monkeypatch.setattr(retriever, "retrieve_knowledge", lambda *args, **kwargs: [_fact()])
    monkeypatch.setattr(
        structured_facts, "structured_fact_targets",
        lambda *args, **kwargs: {"version": "test", "instructions": [], "devices": [], "errors": []},
    )
    assert "SFTL fact" in retriever.build_knowledge_context(
        "generic generation fact", task_type="generate", include_design=True)


def test_application_passes_analysis_policy_to_retriever(monkeypatch):
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")
    seen = []
    def capture(query, **kwargs):
        seen.append(kwargs)
        return "FACT_EVIDENCE"
    monkeypatch.setattr(retriever, "build_knowledge_context", capture)
    context = generation_context._build_knowledge_context(
        "FX3U SFTL M8012", task_type="analysis", include_design=False)
    assert "FACT_EVIDENCE" in context
    assert seen[0]["include_design"] is False
    assert seen[0]["design_query"] is None


@pytest.mark.parametrize("options", [{}, {"include_design": None}, {"include_design": False}])
def test_analysis_knowledge_defaults_never_infer_design(monkeypatch, options):
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")
    seen = []
    def capture(query, **kwargs):
        seen.append(kwargs)
        return "FACT_EVIDENCE"
    monkeypatch.setattr(retriever, "build_knowledge_context", capture)
    generation_context._build_knowledge_context(
        "FX3U 比较 SFTL 和 WSFL，其他结构由你设计", task_type="analysis", **options)
    assert seen[0]["include_design"] is False
