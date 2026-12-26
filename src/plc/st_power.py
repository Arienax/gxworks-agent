# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Core ST exponentiation guards when the separate instruction store is absent.

The language feature owns the exact model list and references. These checks
do not make EXPT a callable form, select a CPU, or register an executor.
"""
from __future__ import annotations

import sys

_BOOL = {'kind': 'bool'}
_REAL = {'kind': 'real', 'bits': 64}


def _param(name):
    return {'op': 'parameter', 'name': name, 'type': _REAL}


def _op(operation, *args):
    return {'op': operation, 'type': _BOOL, 'args': [
        {'op': 'constant', 'type': _REAL, 'value': arg} if isinstance(arg, float) else arg
        for arg in args]}


def _bounds(parameter, low, high, *, upper='lt', lower='ge'):
    return _op('and', _op(lower, _param(parameter), low), _op(upper, _param(parameter), high))


def _manual(ident, number, rev, *pages):
    return dict(manual_id=ident, manual_number=number, revision=rev, pdf_pages=list(pages))


def bundled_expt_constraints(registry, opcode, model, language):
    if opcode not in ('EXPT', 'EXPT_E') or language != 'st' or registry.has_selected_owner_store:
        return ()
    feature = registry.language_feature('ST.OPERATOR.POWER', language='st', cpu=model) or {}
    bindings = [ref for ref in feature.get('references', [])
                if model in ref.get('models', ()) and ref.get('opcode') == 'EXPT']
    if len(bindings) != 1:
        return ()
    profiles = [f for f in feature.get('facts', []) if f.get('dimension') == 'parameters.numeric_evaluation'
                and model in f.get('scope', {}).get('models', ()) and f.get('status') == 'source_verified'
                and f.get('verification') == 'source_checked']
    refs = {(s.get('manual_id'), s.get('revision')) for f in profiles for s in f.get('sources', ())}
    fx = ('fxcpu_application_k', 'K') in refs
    ql = {('sh080784engn', 'N'), ('sh080783engp', 'P')} <= refs
    if fx == ql or fx and model not in ('FX3U', 'FX3UC'):
        return ()
    base, other = ('IN1', 'IN2') if fx else ('S1', 'S2')
    params = {k.upper(): v for k, v in bindings[0].get('parameters', {}).items()}
    if params.get(base) != 'LEFT' or params.get(other) != 'RIGHT' or params.get('RESULT') != 'RESULT':
        return ()
    enable = ([{'predicate': {'op': 'parameter', 'type': _BOOL, 'name': 'EN'}}]
              if opcode == 'EXPT_E' else [])
    result = []

    def add(identity, sources, dimension='predicate', conditions=(), *, requires=(), **value):
        result.append(dict(id=identity, dimension='constraints.' + dimension, value=value,
                           status='source_verified', verification='source_checked', sources=sources,
                           conditions=[*enable, *conditions], depends_on=list(requires),
                           scope=dict(forms=[opcode], languages=['st'], models=[model])))

    def predicate(identity, sources, phase, code, reason, expression, *conditions):
        add(identity, sources, phase=phase, rule=reason, predicate=expression,
            code='ST_NUMERIC_DOMAIN' if phase == 'input' else 'ST_NUMERIC_RANGE',
            error_domain='runtime', error_code=code, conditions=conditions)

    def signature(sources, number_type):
        inputs = [dict(name=base, type=number_type, direction='input'),
                  dict(name=other, type='ANY_NUM', direction='input')]
        if opcode == 'EXPT_E':
            inputs = [dict(name='EN', type='BOOL', direction='input'), *inputs,
                      dict(name='Output_label' if fx else 'd', type=number_type, direction='output')]
        result.append(dict(id='st:expt_parameters', dimension='parameters.st_signature',
                           value=dict(parameters=inputs, returns='BOOL' if enable else number_type, enable=bool(enable)),
                           scope=dict(forms=[opcode], languages=['st'], models=[model]),
                           status='source_verified', verification='source_checked', sources=sources))

    if fx:
        source = [_manual('fxcpu_application_k', 'JY997D34801', 'K', 173, 174, 270)]
        signature(source, 'REAL')
        predicate('source:positive_base', source, 'input', 'K6706', 'power_base_must_be_positive',
                  _op('gt', _param(base), 0.0))
        add('st:expt_types', source, 'base_type', base='REAL', exponent='ANY_NUM', result='REAL')
        predicate('source:power_result', source, 'result', 'K6706', 'power_result_outside_normal_REAL_range',
                  _bounds('RESULT', 2.0**-126, 2.0**128), dict(context='numeric_engine', equals='cpu_manual'))
        # Preserve the version of the observed FX simulator profile. It is
        # distinct from the CPU manual's minimum normal result above.
        witnesses = [s for f in feature.get('facts', []) if f.get('id') == 'st:power_numeric_engine'
                     and model in f.get('scope', {}).get('models', ()) and f.get('status') == 'source_verified'
                     and f.get('verification') == 'source_checked' for s in f.get('sources', [])
                     if s.get('manual_id') == 'gx_simulator2_fx' and s.get('revision') == '11.60.0.0']
        add('st:expt_engine', source + witnesses, 'context_domain', path='numeric_engine', phase='both',
            allowed=['cpu_manual'] + (['gx_simulator2_fx'] if witnesses else []),
            rule='numeric_execution_target_not_bound', code='ST_NUMERIC_ENGINE')
        if witnesses:
            engine = dict(context='numeric_engine', equals='gx_simulator2_fx')
            version = dict(context='simulator_version', equals='11.60.0.0')
            add('st:expt_version', witnesses, 'context_domain', [engine], path='simulator_version',
                allowed=['11.60.0.0'], phase='both', rule='simulator_engine_version_not_reviewed',
                code='ST_NUMERIC_ENGINE')
            predicate('st:expt_exp', witnesses, 'result', 'K6706', 'simulator_EXP_result_outside_observed_range',
                      _op('or', _op('eq', _param('EXP_RESULT'), 0.0),
                          _bounds('EXP_RESULT', 1.1749999727240737e-38, 3.4020000005553803e38, lower='gt')),
                      engine, version)
            add('st:expt_stored', witnesses, conditions=[engine, version], phase='result',
                requires=['st:expt_exp'], code='ST_NUMERIC_RESULT',
                rule='simulator_stored_result_differs_from_numeric_pipeline',
                predicate=_op('eq', _param('RESULT'), _param('EVALUATED_RESULT')))
    else:
        source = [_manual('sh080784engn', 'SH080784ENG', 'N', 138, 139, 214)]
        signature(source, 'ANY_REAL')
        logs = [_manual('sh080783engp', 'SH080783ENG', 'P', 615, 616, 618, 619)]
        predicate('source:positive_base', source + logs, 'input', '4100', 'power_base_must_be_positive',
                  _op('gt', _param(base), 0.0))
        add('st:expt_types', source, 'error_rule_references', rule='error_rules_of_selected_common_instructions_apply',
            selection=[dict(s1_type=x, s2_type=y) for x in ('REAL', 'LREAL')
                       for y in ('INT', 'DINT', 'REAL', 'LREAL')])
        add('st:expt_precision', source, 'context_domain', path='numeric_precision',
            allowed=[32, 64], phase='result', rule='numeric_precision_not_bound')
        for bits, p, high, upper in ((32, 609, 2.0**128, 'lt'), (64, 612, sys.float_info.max, 'le')):
            exp = [_manual('sh080783engp', 'SH080783ENG', 'P', p, p + 1)]
            predicate(f'source:power_result_{bits}', source + exp, 'result', '4141', 'power_result_overflow',
                      _bounds('RESULT', 0.0, high, upper=upper), dict(context='numeric_precision', equals=bits))
    return result
