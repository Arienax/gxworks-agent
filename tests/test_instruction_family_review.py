# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Literal family composition after a published owner was reviewed separately."""

import copy
import json

import pytest

from plc.instruction_knowledge import compose_programming_facts
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY


def _registry(*rows):
    reg = copy.copy(DEFAULT_INSTRUCTION_REGISTRY)
    reg._family_knowledge = (dict(vendor='mitsubishi', base_opcode='SFTL', facts=list(rows)),)
    reg._knowledge_profiles = ()
    return reg


def _row():
    return dict(id='family:SFTL:count', dimension='parameters.arity', value=dict(minimum=4, maximum=4),
                status='source_verified', verification='source_checked',
                scope=dict(models=['Q03UDV'], forms=['SFTL'], languages=['ladder']),
                sources=[dict(manual_id='section', revision='X', pdf_pages=[1])],
                conditions=[dict(context='project_mode', equals='native_ladder_instruction')])


def _compose(reg, current, history):
    facts, _ = compose_programming_facts(reg, 'SFTL', cpu='Q03UDV', existing=current, superseded=history)
    return {f['id']: f for f in facts}


def test_reviewed_owner_declares_an_exact_refinement_of_a_superseded_shared_fact():
    old = _row()
    template = dict(old, scope=dict(old['scope'], models=['Q03UDV', 'L02']), replaces=['other:fact'])
    new = dict(old, id=old['id'] + ':specific', conditions=[*old['conditions'], dict(context='cpu_version', minimum='2.20')])
    dependant = dict(old, id='owner:order', dimension='parameters.order',
                     value=dict(order=['S', 'D', 'N1', 'N2']), depends_on=[new['id']])
    reg = _registry(template)
    current = [new, dependant]
    original = copy.deepcopy(current)
    facts = _compose(reg, current, [old])
    assert facts[new['id']] == new and facts[dependant['id']] == dependant
    assert old['id'] not in facts
    assert _compose(reg, list(facts.values()), [old]) == facts
    assert current == original
    with pytest.raises(ValueError, match='retired family scope'):
        _compose(reg, current, [])


@pytest.mark.parametrize('mismatch', ['model', 'form', 'language', 'evidence', 'status', 'value', 'narrowed'])
def test_a_different_or_unreviewed_row_cannot_resurrect_a_retired_scope(mismatch):
    old = _row()
    new = copy.deepcopy(dict(old, id=old['id'] + ':specific'))
    if mismatch in {'model', 'form', 'language'}:
        new['scope'][mismatch + 's'] = [dict(model='L02', form='SFTLP', language='st')[mismatch]]
    elif mismatch == 'evidence':
        new['sources'][0]['revision'] = 'Y'
    elif mismatch == 'status':
        new['status'] = 'candidate_evidence'
    elif mismatch == 'value':
        new['value']['maximum'] = 5
    rows = [old]
    if mismatch == 'narrowed':
        rows.append(dict(new, scope=dict(new['scope'], models=['L02'])))
    consumer = dict(old, id='owner:dependent', depends_on=[new['id']])
    with pytest.raises(ValueError, match='retired family scope'):
        _compose(_registry(*rows), [new, consumer], [old])


@pytest.mark.parametrize('identity', ['family:SFTL:count', 'authored:source:count'])
def test_an_updated_template_reusing_the_id_still_applies(identity):
    old = dict(_row(), id=identity)
    reviewed = dict(old, value=dict(minimum=3, maximum=4))
    latest = dict(old, sources=[dict(old['sources'][0], revision='Y')])
    assert _compose(_registry(old), [reviewed], [old])[old['id']] == reviewed
    assert _compose(_registry(latest), [reviewed], [old])[old['id']] == latest


def test_presentation_does_not_reapply_a_conflict_replaced_by_a_scoped_decision(monkeypatch):
    from knowledge.instruction_presentation import enrich_instruction_records
    from plc import instructions

    old = dict(_row(), status='conflict', dimension='effects.source_example', value=dict(example='value'))
    new = dict(old, id=old['id'] + ':review', status='source_verified',
               value=dict(old['value'], source_resolution=dict(result='resolved')))
    entry = dict(kind='instruction', target='SFTL',
                 value=dict(target_model='Q03UDV', facts=[new], superseded_facts=[old]))
    monkeypatch.setattr(instructions, 'DEFAULT_INSTRUCTION_REGISTRY', _registry(old))
    result, = enrich_instruction_records([dict(text=json.dumps(entry))], plc_model='Q03UDV')
    value = json.loads(result['text'])['value']
    assert new in value['facts'] and old not in value['facts']
    assert value['superseded_facts'] == [old]


@pytest.mark.parametrize('model,minimum', [('FX3U', '2.20'), ('FX3UC', '1.00')])
@pytest.mark.parametrize('form', ['DLIMIT', 'DLIMITP', 'LIMITP', 'ZONEP', 'DZONE', 'DZONEP'])
def test_published_fx_ladder_keeps_the_reviewed_minimum_and_native_bounds(model, minimum, form):
    reg = DEFAULT_INSTRUCTION_REGISTRY
    entry = reg.definition_entry(form, cpu=model)
    if not entry or not entry.get('superseded_facts'):
        pytest.skip('requires reviewed FX instruction definitions')
    facts, _ = compose_programming_facts(reg, form, cpu=model, existing=entry['facts'],
                                         superseded=entry['superseded_facts'])
    native = [f for f in facts if dict(context='project_mode', equals='native_ladder_instruction')
              in f.get('conditions', [])]
    for dimension in ['parameters.typed_operands', 'parameters.usage', 'effects.documented_operation']:
        exact = [f for f in native if f['dimension'] == dimension and f['id'].startswith('family:')]
        assert exact and all(dict(context='cpu_version', minimum=minimum) in f['conditions'] for f in exact)
    if form.startswith('DLIMIT'):
        assert any(f['dimension'] == 'constraints.parameter_relations' and f['status'] == 'source_verified'
                   for f in native)
        assert not any(f['dimension'] == 'constraints.source_conflict' for f in native)


def _typed(identity, pins, **kwargs):
    return dict(_row(), id=identity, dimension='parameters.typed_operands',
                value=dict(operand_count=len(pins), operands=pins), **kwargs)


def test_binding_retains_an_exact_published_pin_when_the_catalogue_uses_a_source_row_number():
    old = _typed('authored:operands', [dict(name='D', type='ANY16', direction='output')])
    old['sources'][0]['id'] = '144'
    pin = dict(name='D', type='ANY16', direction='in_out', semantic_access='read_write')
    own = _typed(old['id'], [pin])
    own['sources'][0].update(pdf_pages=[1, 2], source_ref='section:X:pages=1,2', opcode='SFTL', target_model='Q03UDV')
    assert _compose(_registry(old), [own], [])[own['id']] == own
    # Compilation of a fresh source still applies the template.
    fresh, _ = compose_programming_facts(_registry(old), 'SFTL', cpu='Q03UDV', existing=[own])
    assert old in fresh


def test_one_declaration_cannot_replace_two_exclusive_input_modes():
    pins = [dict(name='S', type='ANY32', direction='input')]
    a = _typed('authored:bin', pins)
    b = _typed('authored:real', [dict(pins[0], type='REAL')])
    a['conditions'].append(dict(context='device_state', device='M10', equals=False))
    b['conditions'].append(dict(context='device_state', device='M10', equals=True))
    generic = _typed('family:SFTL:common', pins, replaces=[a['id'], b['id']])
    sibling = dict(_row(), replaces=generic['replaces'])
    result = _compose(_registry(generic, sibling), [a, b], [])
    assert sibling['id'] in result
    assert generic['id'] not in result
    assert result[a['id']] == a and result[b['id']] == b


@pytest.mark.parametrize('revision,expect_detail', [('X', True), ('Y', False)])
def test_replacement_preserves_reviewed_encoding_only_for_the_same_section(revision, expect_detail):
    source = dict(name='S', type='ANY16', direction='input')
    original = _typed('authored:input', [dict(source, encoding='BCD')])
    new = _typed('family:SFTL:parameters', [dict(source, passing='device_reference')], replaces=[original['id']])
    new['sources'][0]['revision'] = revision
    merged = _compose(_registry(new), [original], [])
    assert original['id'] not in merged
    pin = merged[new['id']]['value']['operands'][0]
    assert (pin.get('encoding') == 'BCD') == expect_detail
    assert pin['passing'] == 'device_reference'


def test_replacement_preserves_a_whole_multiword_result():
    projected = dict(name='D', type='ANY32', direction='output')
    detailed = dict(projected, type='ANY64', word_device_layout=dict(word_count=4, device_unit_bits=16),
                    components=[dict(offset_words=0, purpose='quotient'), dict(offset_words=2, purpose='remainder')])
    original = _typed('authored:pair', [detailed])
    new = _typed('family:SFTL:parameters', [projected], replaces=[original['id']])
    merged = _compose(_registry(new), [original], [])
    assert merged[new['id']]['value']['operands'] == [detailed]


def test_replacement_cannot_relax_an_explicit_hardware_resolution():
    common = dict(hardware_context=dict(adapter_used=True), source_claims=[dict(manual_number='table')])
    disputed = dict(_row(), id='family:SFTL:disagreement', status='conflict',
                    dimension='resources.hardware_source_disagreement', value=common)
    verified = dict(_row(), id='family:SFTL:hardware', dimension='resources.hardware_requirement',
                    value=dict(common, resolution='transistor_only'))
    result = _compose(_registry(disputed), [verified], [disputed])
    assert result[verified['id']] == verified and disputed['id'] not in result
    other = dict(verified, value=dict(common, hardware_context=dict(adapter_used=False)))
    assert other['id'] not in _compose(_registry(disputed), [other], [disputed])


@pytest.mark.parametrize('selected', [False, True])
def test_recompiling_published_owners_uses_their_history(monkeypatch, tmp_path, selected):
    from contextlib import closing
    from knowledge.fact_corpus import CORPUS_KIND
    from knowledge.runtime_fact_publication import OwnerStoreWriter
    from plc import instructions
    from plc.instruction_owner_store import OwnerDefinitionStore, MANIFEST_NAME
    from scripts.compile_instruction_semantics import compile_semantics

    old = _row()
    updated = dict(old, id=old['id'] + ':specific',
                   conditions=[*old['conditions'], dict(context='cpu_version', minimum='2.20')])
    consumer = dict(old, id='owner:dependent', depends_on=[updated['id']])
    monkeypatch.setattr(instructions, 'DEFAULT_INSTRUCTION_REGISTRY', _registry(old))
    meta = dict(schema_version=1, method='instruction-material-compiler-v1',
                corpus_kind=CORPUS_KIND, fact_bundle_version='reviewed')
    manifest = tmp_path / MANIFEST_NAME
    with closing(OwnerStoreWriter(tmp_path / 'plc_facts.sqlite', meta, field_pooling=True,
                                  search_pooling=True, fact_rows=True)) as writer:
        writer.add_entry(dict(vendor='mitsubishi', target_model='Q03UDV', opcode='SFTL',
                              facts=[updated, consumer], superseded_facts=[old]))
        writer.finalize(manifest)
    result = compile_semantics(manifest, tmp_path / 'rebuilt', version='new',
                               source_owners_only=selected,
                               source_batches={('Q03UDV', 'SFTL'): []} if selected else None)
    assert result['changed_owners'] == 1
    with closing(OwnerDefinitionStore(result['manifest'])) as store:
        item = store.get_entry('SFTL', cpu='Q03UDV', vendor='mitsubishi')
        assert item['facts'] == [updated, consumer] and item['superseded_facts'] == [old]


@pytest.mark.parametrize('change', ['same', 'signature', 'source', 'rule'])
def test_same_derived_id_is_not_enough_to_inherit_a_published_rule(change):
    from plc.instruction_knowledge import _reviewed_assemblies
    signature = _typed('authored:input', [dict(name='S', type='ANY16', direction='input')])
    old = dict(_row(), id='assembly:definition:result', dimension='effects.documented_processing',
               depends_on=[signature['id']], value=dict(operation='mean', rounding='truncated'))
    reviewed = dict(old, value=dict(operation='mean', rounding='not_resolved'))
    incoming = copy.deepcopy([signature, old])
    if change == 'signature':
        incoming[0]['value']['operands'][0]['type'] = 'ANY32'
    elif change == 'source':
        incoming[1]['sources'][0]['revision'] = 'Y'
    elif change == 'rule':
        incoming[1]['value']['rounding'] = 'nearest'
    _reviewed_assemblies(incoming, [signature, reviewed], [old], cpu='Q03UDV', opcode='SFTL')
    assert (incoming[1] == reviewed) == (change == 'same')


@pytest.mark.parametrize('same', [True, False])
def test_shared_replacement_list_accepts_corroborating_port_rows_but_not_disagreement(same):
    plain = dict(name='D', type='ANY16', direction='output')
    left = _typed('from:list', [dict(plain, encoding='BCD')])
    right = _typed('from:chapter', [dict(plain, encoding='BCD' if same else 'binary')])
    sibling = dict(_row(), replaces=[left['id'], right['id']])
    unified = _typed('family:SFTL:output', [plain])
    result = _compose(_registry(sibling, unified), [left, right], [])
    assert result[unified['id']]['value']['operands'][0].get('encoding') == ('BCD' if same else None)


@pytest.mark.parametrize('difference', ['none', 'model', 'opcode', 'dependency', 'source', 'condition', 'status'])
def test_authored_signature_has_an_independent_documented_call(difference):
    signature = dict(_row(), id='authored:signature', dimension='parameters.st_signature',
                     value=dict(call_form='SFTL', parameters=[dict(name='s', type='ANY16', direction='input')]),
                     conditions=[], scope=dict(models=['Q03UDV'], forms=['SFTL'], languages=['st']))
    signature['sources'][0].update(source_ref='section:X:pages=1')
    scope = copy.deepcopy(dict(signature, id='authored:call', dimension='identity.call_scope',
                               value=dict(source_documented_call=True), depends_on=[signature['id']]))
    other = dict(signature, scope=dict(signature['scope'], models=['L02']))
    if difference == 'model':
        scope['scope']['models'] = ['L02']
    elif difference == 'opcode':
        signature['value']['call_form'] = 'SFTLP'
    elif difference == 'source':
        scope['sources'][0]['revision'] = 'Y'
    elif difference == 'dependency':
        scope.pop('depends_on')
    elif difference == 'condition':
        scope['conditions'] = [dict(context='software_version', minimum='2.00')]
    elif difference == 'status':
        scope['status'] = 'declared_unverified'
    if difference == 'none':
        result = _compose(_registry(other), [signature, scope], [])
        assert result[signature['id']] == signature
    elif difference == 'dependency':
        assert signature['id'] not in _compose(_registry(other), [signature, scope], [])
    else:
        with pytest.raises(ValueError, match='retired family scope'):
            _compose(_registry(other), [signature, scope], [])


@pytest.mark.parametrize('model,op', [
    ('FX2N', 'PWM'), ('FX2C', 'PWM'), ('FX1NC', 'DRVI'), ('FX1N', 'DDRVA'), ('FX1S', 'PLSV')])
def test_publication_keeps_the_st_call_under_the_older_fx_models(model, op):
    reg = DEFAULT_INSTRUCTION_REGISTRY
    entry = reg.definition_entry(op, cpu=model)
    if not entry:
        pytest.skip('requires the FX structured instruction book')
    facts, _ = compose_programming_facts(reg, op, cpu=model, existing=entry['facts'],
                                         superseded=entry.get('superseded_facts', ()))
    signatures = [r for r in facts if r['dimension'] == 'parameters.st_signature'
                  and r.get('value', {}).get('call_form') == op]
    assert signatures and all(r['scope']['models'] == [model] for r in signatures)
    assert all(k in {r['id'] for r in facts} for f in facts for k in f.get('depends_on', ()))


def test_unresolved_cpu_does_not_erase_checked_storage_or_raise_the_review_status():
    source = dict(name='S', type='ANY16', direction='output')
    base = _typed('authored:fifo', [source], status='declared_unverified')
    current = _typed(base['id'], [dict(source, semantic_access='read_write', direction='in_out')],
                     status='declared_unverified')
    merged = _compose(_registry(base), [current], [])[base['id']]
    assert merged == current and merged['status'] == 'declared_unverified'
    better = dict(base, status='source_verified')
    assert _compose(_registry(better), [current], [])[base['id']] == better


@pytest.mark.parametrize('already_narrowed', [False, True])
def test_narrowing_to_fbd_does_not_attach_fbd_prerequisites_to_st(already_narrowed):
    base = _row()
    def languages(*keys):
        return dict(base['scope'], languages=list(keys))
    forms = dict(base, id='family:SFTL:variants', dimension='parameters.variant_family',
                 scope=languages('ladder', 'fbd', 'st'), value=dict(section_variants=['SFTL']))
    narrowed = dict(forms, scope=languages('ladder', 'fbd'))
    cpu = dict(base, id='authored:st:cpu', dimension='constraints.cpu_availability',
               scope=languages('st'), value=dict(available=True))
    signature = dict(base, id='family:SFTL:declaration', dimension='parameters.st_signature',
                     scope=languages('st'), value=dict(available=False), depends_on=[cpu['id']])
    replacement = dict(signature, depends_on=[forms['id']])
    parent = narrowed if already_narrowed else forms
    records = _compose(_registry(parent, replacement), [narrowed, cpu, signature], [forms])
    assert records[forms['id']] == narrowed and records[signature['id']] == signature


@pytest.mark.parametrize('different', ['none', 'signature', 'scope', 'value', 'status', 'source', 'unrelated'])
def test_assembly_cannot_revert_a_scoped_variant_to_an_unknown_one(different):
    from plc.instruction_knowledge import _reviewed_assemblies
    guard = dict(context='cpu_version', minimum='3.07')
    old = dict(_row(), id='variants', dimension='parameters.variant_family', status='unknown',
               value=dict(section_variants=['SFTL', 'SFTLP']))
    limits = dict(_row(), id='range', dimension='constraints.cpu_availability', value=dict(available=True))
    scoped = copy.deepcopy(dict(old, id='qualified', conditions=old['conditions'] + [guard],
                                depends_on=['range'], status='source_verified'))
    signature = _typed('pins', [dict(name='S', direction='input')])
    old_rule = dict(_row(), id='assembly:definition:fill', dimension='effects.documented_processing',
                    depends_on=['variants', 'pins'], conditions=old['conditions'] + [guard])
    reviewed = dict(old_rule, depends_on=['qualified', 'pins'])
    incoming = copy.deepcopy([old_rule, signature])
    if different == 'signature':
        incoming[1]['value']['operands'][0]['direction'] = 'output'
    if different == 'scope':
        scoped['scope']['forms'] = ['SFTLP']
    if different == 'value':
        scoped['value']['section_variants'].pop()
    if different == 'status':
        scoped['status'] = 'unknown'
    if different == 'source':
        scoped['sources'][0]['revision'] = 'P'
    if different == 'unrelated':
        scoped['dimension'] = 'parameters.order'
    _reviewed_assemblies(incoming, [old, limits, scoped, signature, reviewed], [old_rule],
                         cpu='Q03UDV', opcode='SFTL')
    assert incoming[0] == (reviewed if different == 'none' else old_rule)
